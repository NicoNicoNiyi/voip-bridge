# Project: pstnxsip (Python3) (01/01/2023)
# Module: pstnxsip.py 
# Description: Main handler of pstnxsip. Controls PSTN line and IP Phone calls. 
# Author: Aydin Parin

from ip_phone import IPPhone
from line import Line, SerialLinkFault
import common
import serial
import time
import atexit
import wave
from pathlib import Path
import math

debug = common.debug

FROM_IP = 1
FROM_PSTN = 2

cross_connected = False
call_from = None
dial_timer = 0
session_timer = 0
resp_timer = 0
line_number = ''
ip_number = ''
play_started = False
play_file = None
total_chunk = 0
chunk_counter = 0
rec_started = False
rec_file = None
pstn_call_pending = False
cid_wait_timer = 0
queued_dial_number = ''
bridge_wait_timer = 0.0
ip_phone: IPPhone = None
line: Line = None


class PCMWindowStats:
	"""Aggregate unsigned 8-bit PCM into fixed sample-count windows; retain no audio."""

	def __init__(self, window_samples=common.SAMPLE_FREQ * 5):
		if window_samples <= 0:
			raise ValueError('window_samples must be positive')
		self.window_samples = window_samples
		self.reset()

	def reset(self) -> None:
		self.count = 0
		self.total = 0
		self.total_squares = 0
		self.minimum = 255
		self.maximum = 0
		self.clip_count = 0

	def feed(self, pcm: bytes):
		"""Consume unsigned linear PCM and return summaries for complete windows."""
		view = memoryview(pcm).cast('B')
		completed = []
		offset = 0
		while offset < len(view):
			amount = min(self.window_samples - self.count, len(view) - offset)
			end = offset + amount
			for sample in view[offset:end]:
				self.count += 1
				self.total += sample
				self.total_squares += sample * sample
				if sample < self.minimum:
					self.minimum = sample
				if sample > self.maximum:
					self.maximum = sample
				if sample == 0 or sample == 255:
					self.clip_count += 1
			offset = end
			if self.count == self.window_samples:
				mean = self.total / self.count
				variance = max(0.0, self.total_squares / self.count - mean * mean)
				peak_from_128 = max(abs(self.minimum - 128), abs(self.maximum - 128))
				completed.append((self.count, mean, math.sqrt(variance), peak_from_128, self.clip_count))
				self.reset()
		return completed


pcm_rx_stats = PCMWindowStats()


def _emit_pcm_rx_stats(pcm: bytes) -> None:
	if not common.PCM_RX_DIAGNOSTICS or not cross_connected or not pcm:
		return
	for samples, mean, rms_dc, peak128, clips in pcm_rx_stats.feed(pcm):
		# Deliberately emit aggregates only: never retain or log PCM or call identity.
		common.error(
			f':pcm.rx: samples={samples} mean={mean:.6f} rms_dc={rms_dc:.6f} '
			f'peak128={peak128} rail_0_255={clips}/{samples} ({clips / samples:.8f})'
		)

def start_cross_conn() -> None:
	global cross_connected, ip_phone, line, line_number, ip_number, session_timer, dial_timer, resp_timer
	if (cross_connected):  # if modem already in Voice Mode
		return True
	if getattr(line, 'at_transaction_busy', False):
		return False
	if not line.start_voice_mode():
		common.error(':main: modem failed to enter voice mode; call not bridged.')
		if ip_phone.state in (common.PS_CONNECTED, common.PS_HANGINGUP):
			ip_phone.hangup()
		return False
	stop_play_file()
	if (common.RECORDING_ENABLED):
		start_record_file(line_number, ip_number)
	pcm_rx_stats.reset()
	audio_data = ip_phone.read_audio()  # empty IP call receive buffer
	audio_data = line.read_audio()  # empty modem receive buffer
	session_timer = time.monotonic() + common.MAX_SESSION_DURATION if common.MAX_SESSION_DURATION > 0 else 0
	dial_timer = 0
	resp_timer = 0
	cross_connected = True
	return True

def stop_cross_conn(reason='call ended', *, release_line=True) -> None:
	global cross_connected, ip_phone, line, line_number, ip_number, session_timer, dial_timer, resp_timer, call_from, pstn_call_pending, cid_wait_timer, queued_dial_number, bridge_wait_timer
	debug(f':main: stopping call ({reason}).')
	pstn_call_pending = False
	cid_wait_timer = 0
	queued_dial_number = ''
	bridge_wait_timer = 0.0
	pcm_rx_stats.reset()
	if ip_phone is not None and ip_phone.state not in (common.PS_IDLE, common.PS_INACTIVE):
		ip_phone.hangup()
	stop_play_file()
	if (common.RECORDING_ENABLED):
		stop_record_file()
	if release_line and line is not None and not getattr(line, 'at_transaction_busy', False) and line.state != common.PS_INACTIVE:
		line.stop_voice_mode()
	line_number = ''
	ip_number = ''
	session_timer = 0
	dial_timer = 0
	resp_timer = 0
	call_from = None
	cross_connected = False

def start_play_file(file_name: str) -> None:
	global play_started, play_file, total_chunk, chunk_counter
	if (not play_started):
		play_file = wave.open(str(Path(__file__).resolve().parent / file_name),'rb')
		total_chunk = play_file.getnframes() / common.CHUNK_SIZE
		chunk_counter = 0
		play_started = True

def play_handler() -> None:
	global play_started, play_file, total_chunk, chunk_counter, call_from, ip_phone, line
	if (play_started):
		if (chunk_counter < total_chunk):
			if (call_from == FROM_PSTN):
				line.write_audio(play_file.readframes(common.CHUNK_SIZE))
			elif (call_from == FROM_IP):
				ip_phone.write_audio(play_file.readframes(common.CHUNK_SIZE))
			chunk_counter += 1
		else:
			stop_play_file()

def stop_play_file() -> None:
	global play_started, play_file
	if (play_started):
		play_file.close()
		play_started = False

def start_record_file(line_num: str, ip_num: str) -> None:
	global rec_started, rec_file
	line_num = ''.join(char for char in str(line_num) if char.isdigit() or char == '+')[:32] or 'X'
	ip_num = ''.join(char for char in str(ip_num) if char.isdigit() or char == '+')[:32] or 'X'
	if (not rec_started):
		if (call_from == FROM_PSTN):
			file_name = time.strftime('%Y%m%d-%H%M%S') + '_' + line_num + '_to_' + ip_num + '.wav'
		elif (call_from == FROM_IP):
			file_name = time.strftime('%Y%m%d-%H%M%S') + '_' + ip_num + '_to_' + line_num + '.wav'
		rec_file = wave.open(file_name, 'wb')
		rec_file.setnchannels(1)
		rec_file.setsampwidth(1)
		rec_file.setframerate(common.SAMPLE_FREQ)
		rec_started = True

def record_handler(audio_data: bytes = []) -> None:
	global rec_started, rec_file
	if (rec_started):
		rec_file.writeframes(audio_data)

def stop_record_file() -> None:
	global rec_started, rec_file
	if (rec_started):
		rec_file.close()
		rec_started = False

def close_connections() -> None:
	global ip_phone, line
	try:
		if ip_phone is not None and getattr(ip_phone, 'active', False):
			try:
				ip_phone.stop()
			finally:
				ip_phone.inactivate()
	finally:
		if line is not None:
			try:
				if cross_connected and line.state != common.PS_INACTIVE:
					line.stop_voice_mode()
			finally:
				line.stop()
		if common.DEBUGFILE and hasattr(common, 'debug_log') and not common.debug_log.closed:
			common.debug_log.close()

def main_handler() -> None:
	global session_timer, resp_timer, dial_timer, cross_connected, call_from, ip_phone, line, line_number, ip_number, pstn_call_pending, cid_wait_timer, queued_dial_number, bridge_wait_timer
	if line.state == common.PS_INACTIVE and getattr(line, 'voltage_probe_fault', False):
		common.error(':main: analogue line voltage transaction failed; clearing SIP call and exiting fail-closed.')
		stop_cross_conn('analogue AT-TRV transaction failed')
		return
	if not cross_connected and pstn_call_pending:
		if line.state == common.PS_IDLE:
			pstn_call_pending = False
			cid_wait_timer = 0
			return
		line_number = line.read_caller_id()
		if line_number or time.monotonic() >= cid_wait_timer:
			pstn_call_pending = False
			cid_wait_timer = 0
			line_number = line_number or 'Unknown'
			call_from = FROM_PSTN
			resp_timer = time.time() + common.ANSWER_TIMEOUT
			ip_number = common.CALL_FORWARD_TO
			ip_phone.call(line_number, ip_number)
		return

	if (cross_connected):  # if modem in 'Voice Mode'
		if (session_timer and time.monotonic() > session_timer):
			stop_cross_conn('maximum session duration reached')
		elif (ip_phone.state == common.PS_IDLE):
			stop_cross_conn('SIP dialog entered idle state')
		elif (line.state != common.PS_CONNECTED):
			line_status = getattr(line, 'status', None)
			status_text = 'absent' if line_status is None else str(line_status)
			stop_cross_conn(
				f'analogue line left connected state: state={line.state}, DLE status={status_text}'
			)
		else:
			line_read = line.read_audio()  # handle modem receive buffer, read modem receive buffer
			if (line_read != None):
				try:
					_emit_pcm_rx_stats(line_read)
				except Exception:
					# Diagnostics must never interrupt or mutate the voice stream.
					pass
				if (common.RECORDING_ENABLED):
					record_handler(line_read)
				if (line.echo_cancel != 0):
					ip_phone.write_audio(b'\x80' * len(line_read))  # send 'silence' to IP phone (audioop routines can be used for suppression)
				else:
					ip_phone.write_audio(line_read)  # send audio to IP phone
			ip_read = ip_phone.read_audio()  # handle IP call receive buffer, read IP call receive buffer
			if (ip_read != None):
				line.write_audio(ip_read)  # write data to modem buffer
			dtmf = line.read_dtmf()	# handle DTMF from PSTN, last pressed key
			if ((dtmf != '') and (dtmf in common.DTMF_DIGITS)):  # DTMF tone from PSTN, send DTMF code to IP phone
				ip_phone.send_dtmf(dtmf)
			dtmf = ip_phone.read_dtmf()	# handle DTMF from IP, last pressed key
			if ((dtmf != '') and (dtmf in common.DTMF_DIGITS)):  # DTMF tone from IP phone, send DTMF code to PSTN
				line.send_dtmf(dtmf)
	elif (call_from == FROM_IP):  # handle call initiated from IP
		# audio_data = line.read_audio()  # empty line receive buffer
		if (ip_phone.state == common.PS_IDLE):  # call hanged-up
			stop_cross_conn()
			return
		if (ip_phone.state == common.PS_CONNECTED):  #  call connected
			audio_data = ip_phone.read_audio()  # empty IP phone receive buffer
			if (dial_timer == 0):  # IP call connected, will be waiting for IP phone to dial a number
				resp_timer = 0
				line_number = ''
				dial_timer =  time.time() + common.DIAL_TIMEOUT
				start_play_file('dial.wav')
				return
			if (time.time() > dial_timer and not queued_dial_number):  # pending AT transaction must not expire an already collected number
				stop_cross_conn()  # even if not started (initializes all parameters)
				return
			if queued_dial_number:
				if getattr(line, 'at_transaction_busy', False):
					return
				if line.dial(queued_dial_number):
					queued_dial_number = ''
					start_cross_conn()
				else:
					stop_cross_conn('analogue line rejected the dial command')
				return
			dtmf = ip_phone.read_dtmf()	# last pressed key
			if ((dtmf != '') and (dtmf in common.DTMF_DIGITS)):  # get digits
				if dtmf == '#':
					if common.validate_outbound_number(line_number):
						queued_dial_number = line_number
					else:
						stop_cross_conn('incomplete or disallowed outbound number')
						return
					if getattr(line, 'at_transaction_busy', False):
						return
					if line.dial(queued_dial_number):
						queued_dial_number = ''
						start_cross_conn()
					else:
						stop_cross_conn('analogue line rejected the dial command')
					return
				line_number += dtmf
				if not common.is_outbound_number_prefix(line_number):
					stop_cross_conn()  # even if not started (initializes all parameters)
					return
				if (common.validate_outbound_number(line_number) and
						common.should_autodial_outbound_number(line_number)):
					queued_dial_number = line_number
					if getattr(line, 'at_transaction_busy', False):
						return
					if line.dial(queued_dial_number):
						queued_dial_number = ''
						start_cross_conn()
					else:
						stop_cross_conn()
					return
		if (resp_timer != 0):
			if (time.time() > resp_timer):
				resp_timer = 0
				ip_phone.hangup()
	elif (call_from == FROM_PSTN):  # handle call initiated from PSTN
		if line.state == common.PS_IDLE:
			diagnostic_active = getattr(line, '_voltage_diagnostic_active', lambda: False)()
			reason = ('voltage-confirmed analogue release' if diagnostic_active
				else 'analogue ring quiet timeout')
			stop_cross_conn(reason)
			return
		# audio_data = ip_phone.read_audio()  # empty IP phone receive buffer
		if (line.state == common.PS_CONNECTED):  # if PSTN line in voice mode
			audio_data = line.read_audio()  # empty line receive buffer
		if (ip_phone.state == common.PS_CONNECTED):  # Call answered
			if start_cross_conn():
				bridge_wait_timer = 0.0
			elif getattr(line, 'at_transaction_busy', False):
				if bridge_wait_timer == 0.0:
					bridge_wait_timer = time.monotonic() + common.LINE_VOLTAGE_BRIDGE_WAIT_TIMEOUT
				elif time.monotonic() >= bridge_wait_timer:
					stop_cross_conn('SIP answered but modem AT transaction did not resynchronize before bridge deadline')
			return
		if (resp_timer != 0):
			if (time.time() > resp_timer):  # Call not answered
				stop_cross_conn('answer timeout')
				return
			elif (line.state == common.PS_IDLE):  # PSTN line session disconnected
				stop_cross_conn()
				return
			elif (ip_phone.state == common.PS_IDLE):  # Call rejected/busy
				stop_cross_conn('SIP call ended before answer')
				return
		if (dial_timer != 0):  # IP call connected, will be waiting for PSTN phone to dial a number (if can dial)
			if (time.time() > dial_timer):  # if Line not dialed a number (timeout)
				stop_cross_conn()  # even if not started (initializes all parameters)
				return
			if (line.state != common.PS_CONNECTED):  # PSTN line session disconnected
				stop_cross_conn()
				return
			dtmf = line.read_dtmf()	# last pressed key
			if ((dtmf != '') and (dtmf in common.DTMF_DIGITS)):  # get digits
				ip_number += dtmf
				# modify this lines when LINE_CAN_DIAL = True; can create an IVR menu or a dial plan or restrict dialing numbers (for inbound calls)
				num_digit = 4
				if (ip_number[0] == '1'):  # if number starts with 1
					if ((len(ip_number) == num_digit) and (ip_phone.state == common.PS_IDLE)):  # if n digit pressed
						ip_number = f'{ip_number}@{common.IP_PBX_DOMAIN}'
						dial_timer = 0
						resp_timer = time.time() + common.ANSWER_TIMEOUT
						start_play_file('ringback.wav')
						ip_phone.call(line_number, ip_number)	 # call IP phone
				else:
					stop_cross_conn()  # even if not started (initializes all parameters)
	elif (ip_phone.state == common.PS_RINGING):  # wait for a call initiated from IP, ringing started from IP
		resp_timer = time.time() + common.RESPONSE_TIMEOUT
		call_from = FROM_IP
		ip_phone.answer()
	elif (line.state == common.PS_RINGING):  # wait for a call initiated from line
		if ((common.LOCAL_PBX) and (common.LINE_CAN_DIAL)):  # inbound PSTN calls can dial only when LOCAL_PBX and LINE_CAN_DIAL are True
			if (line.ring_counter == common.ANSWER_AFTER_RINGS):
				if getattr(line, 'at_transaction_busy', False):
					return
				if not line.start_voice_mode():
					return
				call_from = FROM_PSTN
				ip_number = ''
				dial_timer =  time.time() + common.DIAL_TIMEOUT
				start_play_file('dial.wav')
		else:
			if not pstn_call_pending:
				pstn_call_pending = True
			cid_wait_timer = time.monotonic() + common.LINE_CALLER_ID_WAIT

def main() -> int:
	"""Run the bridge. Safe to import; this function owns resource lifecycle."""
	global line, ip_phone
	atexit.register(close_connections)
	try:
		try:
			password = common.sip_password()
		except (OSError, ValueError):
			common.error(':main: unable to load SIP password; check the configured secret file.')
			return 1
		line = Line(common.MODEM_PORT)
		if not line.start():
			return 1
		ip_phone = IPPhone(common.IP_PBX_USER, common.IP_PBX_DOMAIN, password, common.IP_PHONE_IP, common.IP_PHONE_PORT,
			common.RTP_LOW, common.RTP_HIGH, common.IP_PBX_PROXY_ADDRESS, common.IP_PBX_PROXY_PORT)
		ip_phone.start()
		registration_deadline = time.monotonic() + common.REGISTRATION_TIMEOUT
		while ip_phone.state == common.PS_REGISTERING and time.monotonic() < registration_deadline:
			if line.release_disconnected_port():
				return 1
			ip_phone.handler()
			time.sleep(0.1)
		if ip_phone.state != common.PS_IDLE:
			common.error(':main: SIP registration failed or timed out.')
			return 1
		while ip_phone.state != common.PS_INACTIVE:
			if line.state == common.PS_INACTIVE:
				common.error(':main: modem failed or could not restore on-hook state.')
				return 1
			started = time.monotonic()
			try:
				if line.release_disconnected_port():
					return 1
				line.handler()
			except SerialLinkFault:
				# The old stream may contain partial responses or PCM. End the
				# current call and reinitialize without replaying any AT command.
				common.error(':main: persistent serial fault; attempting modem recovery.')
				stop_cross_conn('persistent serial I/O fault', release_line=False)
				# Establish command mode before reinitialization. Let the
				# supervisor recover if the previous stream cannot be drained.
				if line.at_transaction_busy or not line.stop_voice_mode():
					return 1
				if not line.initialize_serial_link():
					return 1
				common.error(':main: modem communication restored.')
				continue
			ip_phone.handler()
			main_handler()
			play_handler()
			remaining = common.LOOP_TIME - (time.monotonic() - started)
			if remaining > 0:
				time.sleep(remaining)
		common.error('Error!: IP PBX deregistered ip_phone.')
		return 1
	except KeyboardInterrupt:
		return 0
	except (OSError, serial.SerialException) as error:
		common.error(f':main: runtime I/O error: {error}')
		return 1
	finally:
		close_connections()


if __name__ == '__main__':
	raise SystemExit(main())
