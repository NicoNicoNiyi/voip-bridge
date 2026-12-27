# Project: pstnxsip (Python3) (01/01/2023)
# Module: line.py
# Description: PSTN Line handler of pstnxsip. Controls USB modem connected to PSTN line.
# Author: Aydin Parin (Code inspired/altered from https://github.com/pradeesi/ play_audio_over_phone_line, record_audio_from_phone_line)

from ip_phone import IPPhone
import common
import serial
import time
import atexit
import re
import select
from datetime import datetime

debug = common.debug

# Modem / Phone line handler parameters
RING_TIMEOUT = common.LINE_RING_TIMEOUT
MODEM_BAUD = 115200

# Modem reply strings
CRLF_STR = '\r\n'.encode('ascii')
OK_STR = 'OK\r\n'.encode('ascii')
ERROR_STR = 'ERROR\r\n'.encode('ascii')
CONNECT_STR = 'CONNECT\r\n'.encode('ascii')
RING_STR = 'RING\r\n'.encode('ascii')
CALLER_ID_PATTERN = re.compile(rb'NMBR[ \t]*=[ \t]*(\+?[0-9]{5,20})')
# MFI_CONEXANT = 'CONEXANT'.encode('ascii')
# MFI_USR = 'U.S. Robotics'.encode('ascii')

# Modem AT Command Set
# FACTORY_RESET = 'ATZ\r\n'.encode('ascii')
FACTORY_RESET = 'AT&F0\r\n'.encode('ascii')
# REPORT_MFI = 'AT+GMI\r\n'.encode('ascii')  # Manufacturer Identification
SET_COUNTRY = ('AT+GCI=' + common.MODEM_COUNTRY_CODE + '\r\n').encode('ascii')  # set country to TR
ECHO_OFF = 'ATE0\r\n'.encode('ascii')
ENABLE_FORMATTED_CID = 'AT+VCID=1\r\n'.encode('ascii')
REPORT_CID = 'AT+VRID=0\r\n'.encode('ascii')
READ_LINE_VOLTAGE = b'AT-TRV\r'
VOLTAGE_RESPONSE_PATTERN = re.compile(rb'[+-]?[0-9]{1,3}(?:\.[0-9]{1,3})?')
DISABLE_AUTO_ANSWER = b'ATS0=0\r\n'
RD02_D400_FIRMWARE = (b'CX93001-EIS_V0.2002-V92', b'F10574')
RD02_D400_CID_PATCH = (b'AT!4886=00\r\n', b'AT!4892=FF\r\n')
ENABLE_VERBOSE_CODES = 'ATV1\r\n'.encode('ascii')
ENTER_DATA_MODE = 'AT+FCLASS=0\r\n'.encode('ascii')
ENTER_VOICE_MODE = 'AT+FCLASS=8\r\n'.encode('ascii')
SEND_DTMF = 'AT+VTS='
DISABLE_SILENCE_DETECTION = 'AT+VSD=128,0\r\n'.encode('ascii')
LINE_ON_HOOK = 'AT+VLS=0\r\n'.encode('ascii')   # DCE on-hook
LINE_OFF_HOOK = 'AT+VLS=1\r\n'.encode('ascii')  # DCE off-hook, connected to telco
DTMF_DURATION = 'AT+VTD=30\r\n'.encode('ascii')  # DTMF duration set to 300 ms
TERMINATE_CALL = 'ATH\r\n'.encode('ascii')
TRANSMIT_GAIN = 'AT+VGT=128\r\n'.encode('ascii') # Gain Transmit (Playback Volume)
ENTER_VOICE_TRANSMIT_RECIEVE_STATE = 'AT+VTR\r\n'.encode('ascii')	# Start Voice Transmission and Reception (Voice Duplex)
if (common.MODEM_MFG == common.MM_CONEXANT):
	SET_VOICE_COMPRESSION = 'AT+VSM=1,8000,0,0\r\n'.encode('ascii')  # 1 = 8-bit unsigned pcm, 8.0 kHz
	RECEIVE_GAIN = f'AT+VGR={common.MODEM_RECEIVE_GAIN}\r\n'.encode('ascii') # Gain Receive (Record Gain)
elif (common.MODEM_MFG == common.MM_USR):
	SET_VOICE_COMPRESSION = 'AT+VSM=128,8000\r\n'.encode('ascii')  # 1 = 8-bit unsigned pcm, 8.0 kHz
	RECEIVE_GAIN = 'AT+VGR=128\r\n'.encode('ascii') # Gain Receive (Record Gain)

# Modem DLE shielded codes - DCE to DTE modem data
DLE_CHAR = 16					# <DLE>
DLE_ERASER = 17					# to erase <DLE> from buffer
DCE_BUSY_TONE = 98				# <DLE>-b
DCE_DIAL_TONE = 100				# <DLE>-d
DCE_SILENCE_DETECTED = 115		# <DLE>-s
DCE_TX_BUFFER_UNDERRUN = 117	# <DLE>-u
DCE_RX_BUFFER_OVERRUN = 111		# <DLE>-o
DCE_END_VOICE_DATA_TX = 3		# <DLE><ETX>

# Supported <DLE> Shielded Codes Sent to the Modem (DCE) (not in the table, from pdf)
if (common.MODEM_MFG == common.MM_CONEXANT):
	DTE_END_VOICE_DATA_TX_RX = (chr(16) + chr(94)).encode('ascii')	# <DLE>^
	DCE_END_VOICE_DATA_TX_RESP = (chr(16) + chr(3)).encode('ascii')
elif (common.MODEM_MFG == common.MM_USR):
	DTE_END_VOICE_DATA_TX_RX = (chr(16) + chr(3)).encode('ascii')  # <DLE><ETX>
	DCE_END_VOICE_DATA_TX_RESP = OK_STR

class SerialLinkFault(OSError):
	pass


class Line:
	def __init__(self, usb_port: str):
		# Modem / serial port itial values
		self.modem = serial.Serial()
		self.modem.port = usb_port
		self.modem.baudrate = MODEM_BAUD
		self.modem.bytesize = serial.EIGHTBITS	#number of bits per bytes
		self.modem.parity = serial.PARITY_NONE	#set parity check: no parity
		self.modem.stopbits = serial.STOPBITS_ONE	#number of stop bits
		self.modem.timeout = 0					#non-block read
		self.modem.xonxoff = False				#disable software flow control
		self.modem.rtscts = False					#disable hardware (RTS/CTS) flow control
		self.modem.dsrdtr = False					#disable hardware (DSR/DTR) flow control
		self.modem.writeTimeout = 0				#timeout for write
		self.state = common.PS_INACTIVE
		# self.mfi = common.MM_CONEXANT  # not used
		self.modem_response = bytes('', 'ascii')
		self.caller_id = ''
		self.dtmf = ''
		self.m_val = 128
		self.echo_cancel = 0
		self.ring_counter = 0
		self.ring_timer = 0
		self.status = None
		self.dle_pending = False
		self.line_buffer = bytearray()
		self.cid_requested = False
		self.ring_suppressed = False
		self.voltage_probe_pending = False
		self.voltage_probe_fault = False
		self.voltage_probe_disabled = False
		self.voltage_probe_timed_out = False
		self.voltage_probe_deadline = 0.0
		self.voltage_probe_next = 0.0
		self.voltage_probe_value = None
		self.ring_generation = 0
		self.voltage_probe_ring_generation = 0
		self.voltage_idle_sample_count = 0
		self.voltage_idle_since = None
		self.voltage_call_seen = False
		self.voltage_samples = []

	def start(self) -> bool:
		self.state = common.PS_INACTIVE
		if (self.modem.is_open):
			self.modem.close()
			time.sleep(1)
		self.modem.open()  # Open Serial Port
		return self.initialize_serial_link()

	def initialize_serial_link(self) -> bool:
		"""Initialize an open tty after reaching modem command mode."""
		self.state = common.PS_INACTIVE
		self._reset_cid()
		self.ring_suppressed = False
		self.dle_pending = False
		self.dtmf = ''
		self.voltage_idle_sample_count = 0
		self.voltage_idle_since = None
		self.voltage_call_seen = False
		self.serial_read_failures = 0
		self.modem.reset_input_buffer()
		self.modem.reset_output_buffer()
		self.command(TERMINATE_CALL, OK_STR)  # idle modems may reject ATH
		commands = (FACTORY_RESET, ECHO_OFF, SET_COUNTRY, ENABLE_VERBOSE_CODES, ENTER_DATA_MODE)
		for command in commands:
			if not self.command(command, OK_STR):
				common.error(':line.start: modem initialization failed; leaving line inactive.')
				self.stop()
				return False
		if common.RD02_D400_F10574_CID_FIX:
			if not (self._check_cid_patch_firmware() and self.command(DISABLE_AUTO_ANSWER, OK_STR)):
				self.stop()
				return False
		if not self._enable_cid():
			self.stop()
			return False
		# self.command(REPORT_MFI, OK_STR)  # Request Manufacturer Identification
		# if (MFI_CONEXANT in self.modem_response):
		# 	self.mfi = common.MM_CONEXANT
		# elif (MFI_USR in self.modem_response):
		# 	self.mfi = common.MM_USR
		self.state = common.PS_IDLE
		return True

	def _check_cid_patch_firmware(self) -> bool:
		for command, expected in zip((b'ATI3\r\n', b'AT-PV\r\n'), RD02_D400_FIRMWARE):
			if not self.command(command, OK_STR) or expected not in self.modem_response.splitlines():
				common.error(':line: RD02-D400 firmware does not match the verified CID patch; refusing RAM writes.')
				return False
		return True

	def _enable_cid(self) -> bool:
		if common.RD02_D400_F10574_CID_FIX:
			for command in RD02_D400_CID_PATCH:
				if not self.command(command, OK_STR):
					common.error(':line: RD02-D400 CID patch failed.')
					return False
		return self.command(ENABLE_FORMATTED_CID, OK_STR)

	def _reset_cid(self) -> None:
		self.caller_id = ''
		self.ring_counter = 0
		self.ring_timer = 0
		self.cid_requested = False
		self.line_buffer.clear()

	def stop(self) -> None:
		if (self.modem.is_open):
			self.modem.close()
		self.state = common.PS_INACTIVE

	def release_disconnected_port(self) -> bool:
		"""Release only an invalid tty, or one with a persistent I/O fault."""
		if not self.modem.is_open or not hasattr(select, 'poll'):
			return False
		invalid = select.POLLHUP | select.POLLNVAL
		events = invalid | select.POLLERR
		poller = select.poll()
		poller.register(self.modem.fileno(), events)
		for attempt in range(3):
			flags = 0
			for _, reported in poller.poll(0):
				flags |= reported
			if flags & invalid:
				self.stop()
				common.error(':line: serial descriptor hung up or became invalid; released modem port.')
				return True
			if not flags & select.POLLERR:
				return False
			if attempt < 2:
				# Preserve the current call and AT transaction during brief faults.
				time.sleep(0.05)
		raise SerialLinkFault('serial I/O fault persisted across three checks')

	@property
	def at_transaction_busy(self) -> bool:
		return bool(getattr(self, 'voltage_probe_pending', False) or getattr(self, 'voltage_probe_fault', False))

	def command(self, cmd, resp='') -> bool:
		if self.at_transaction_busy:
			common.error(':line.command: hardware AT operation deferred; AT-TRV transaction is not synchronized.')
			return False
		result = False
		self.modem_response = bytes('', 'ascii')
		try:
			self.modem.write(cmd)  # Send command to the Modem
		except OSError as error:
			common.error(f':line.command: Unable to write to modem: {error}')
			return False
		self.status = None  # clear status
		if (resp == ''):
			return True
		deadline = time.monotonic() + common.RESPONSE_TIMEOUT
		while time.monotonic() < deadline:
			try:
				waiting = self.modem.in_waiting
			except OSError as error:
				common.error(f':line.command: Unable to read from modem: {error}')
				break
			if waiting:
				try:
					chunk = self.modem.read(waiting)
				except OSError as error:
					common.error(f':line.command: Unable to read modem response: {error}')
					break
				self.modem_response += chunk
				self._consume_line_events(chunk)
				if (resp in self.modem_response):
					result = True
					break
				elif (ERROR_STR in self.modem_response):
					break
			time.sleep(0.01)
		if (result == False):  # Failed command execution
			label = 'ATD<number>;' if cmd.startswith(b'ATD') else repr(cmd)
			common.error(f':line.command: {label}: modem error or timeout.')
		return result

	def start_voice_mode(self) -> bool:
		if self.at_transaction_busy:
			return False
		if (self.state != common.PS_CONNECTED):
			commands = (
				(ENTER_VOICE_MODE, OK_STR),
				(DISABLE_SILENCE_DETECTION, OK_STR),
				(DTMF_DURATION, OK_STR),
				(RECEIVE_GAIN, OK_STR),
				(TRANSMIT_GAIN, OK_STR),
				(SET_VOICE_COMPRESSION, OK_STR),
				(LINE_OFF_HOOK, OK_STR),
				(ENTER_VOICE_TRANSMIT_RECIEVE_STATE, CONNECT_STR),
			)
			for command, expected in commands:
				if not self.command(command, expected):
					self.state = common.PS_HANGINGUP
					cleanup_ok = self.command(DTE_END_VOICE_DATA_TX_RX, DCE_END_VOICE_DATA_TX_RESP)
					cleanup_ok = self.command(LINE_ON_HOOK, OK_STR) and cleanup_ok
					cleanup_ok = self.command(TERMINATE_CALL, OK_STR) and cleanup_ok
					data_mode_ok = self.command(ENTER_DATA_MODE, OK_STR)
					cleanup_ok = data_mode_ok and self._enable_cid() and cleanup_ok
					self._reset_cid()
					self.state = common.PS_IDLE if cleanup_ok else common.PS_INACTIVE
					return False
		self._reset_cid()
		self.dtmf = ''
		self.m_val = 128
		self.echo_cancel = 0
		self.state = common.PS_CONNECTED
		return True

	def stop_voice_mode(self) -> bool:
		# A forwarded, unanswered call is still on-hook in FCLASS=0. VLS is a
		# voice-class command and can return ERROR here, killing a healthy bridge.
		if self.state in (common.PS_IDLE, common.PS_RINGING):
			self.ring_suppressed = self.state == common.PS_RINGING
			self.caller_id = ''
			self.dtmf = ''
			self.cid_requested = False
			self.state = common.PS_IDLE
			return True
		if self.at_transaction_busy:
			common.error(':line.stop_voice_mode: skipped modem cleanup because the AT response stream is unsynchronized.')
			return False
		self.modem.reset_input_buffer()
		self.modem.reset_output_buffer()
		if ((self.state == common.PS_CONNECTED) or (self.state == common.PS_HANGINGUP)):
			self.command(DTE_END_VOICE_DATA_TX_RX, DCE_END_VOICE_DATA_TX_RESP)  # best-effort voice data terminator
		if self.state == common.PS_DIALING:
			# ATD can seize the line even when its final result is an error.
			# Select voice class before using the voice hook control during recovery.
			self.command(ENTER_VOICE_MODE, OK_STR)
		hook_ok = self.command(LINE_ON_HOOK, OK_STR)
		self.command(TERMINATE_CALL, OK_STR)  # idle lines can reject ATH
		data_mode_ok = self.command(ENTER_DATA_MODE, OK_STR)
		cid_mode_ok = data_mode_ok and self._enable_cid()
		cleanup_ok = hook_ok and data_mode_ok and cid_mode_ok
		self._reset_cid()
		self.dtmf = ''
		self.m_val = 128
		self.echo_cancel = 0
		self.state = common.PS_IDLE if cleanup_ok else common.PS_INACTIVE
		self.dle_pending = False
		self.ring_suppressed = False
		if not cleanup_ok:
			common.error(':line.stop_voice_mode: unable to confirm modem on-hook/data mode; line marked inactive.')
		return cleanup_ok

	def _consume_line_events(self, data: bytes) -> None:
		if self.state not in (common.PS_IDLE, common.PS_RINGING):
			return
		self.line_buffer.extend(data)
		if len(self.line_buffer) > 4096 and b'\n' not in self.line_buffer:
			self.line_buffer.clear()
		while b'\n' in self.line_buffer:
			line, _, remaining = self.line_buffer.partition(b'\n')
			self.line_buffer = bytearray(remaining)
			line = line.strip(b'\r \t')
			if line == b'RING':
				now = time.time()
				self.ring_generation += 1
				self.voltage_idle_sample_count = 0
				self.voltage_idle_since = None
				if self.state == common.PS_IDLE and not self.ring_suppressed:
					self.voltage_call_seen = False
				if getattr(self, 'ring_suppressed', False):
					self.ring_timer = now + RING_TIMEOUT
					continue
				debug(':line: ring event received.')
				if common.RD02_D400_F10574_CID_FIX and (
						self.state == common.PS_IDLE or
						(not self._voltage_diagnostic_active() and self.ring_timer and now > self.ring_timer)):
					self.caller_id = ''
					self.ring_counter = 0
				self.ring_timer = now + RING_TIMEOUT
				self.ring_counter += 1
				self.state = common.PS_RINGING
			elif self.voltage_probe_pending and VOLTAGE_RESPONSE_PATTERN.fullmatch(line):
				# Parse a voltage value before the generic caller-ID branch, which
				# intentionally consumes unrelated lines while waiting for CID.
				try:
					self.voltage_probe_value = float(line.decode('ascii'))
				except (UnicodeDecodeError, ValueError):
					self.voltage_probe_value = None
			elif self.voltage_probe_pending and line == b'ERROR':
				self._finish_voltage_transaction(success=False)
				self.voltage_probe_disabled = True
				self.voltage_probe_fault = True
				self.state = common.PS_INACTIVE
				common.error(':line.voltage: AT-TRV returned ERROR; line marked inactive for supervisor recovery.')
			elif self.voltage_probe_pending and line == b'OK':
				self._finish_voltage_transaction(success=True)
			elif not self.caller_id and (self.state == common.PS_RINGING or not common.RD02_D400_F10574_CID_FIX):
				match = CALLER_ID_PATTERN.fullmatch(line)
				if match:
					self.caller_id = match.group(1).decode('ascii')

	def handler(self) -> None:
		if self.state == common.PS_CONNECTED:
			return
		try:
			waiting = self.modem.in_waiting
			if waiting:
				chunk = self.modem.read(waiting)
				self._consume_line_events(chunk)
				# Keep only a possible partial modem line; don't retain idle serial traffic.
				self.modem_response = bytes(self.line_buffer)
			self.serial_read_failures = 0
		except OSError as error:
			common.error(f':line.handler: Modem read failed: {error}')
			# Keep a pending transaction's deadline enforceable even when the
			# serial read itself fails. Do not start a new query on this path.
			if self.voltage_probe_pending:
				self._service_voltage_diagnostic()
			elif self.state != common.PS_INACTIVE:
				self.serial_read_failures = getattr(self, 'serial_read_failures', 0) + 1
				if self.serial_read_failures >= 3:
					raise SerialLinkFault('repeated serial read failures') from error
			return
		if (self.state == common.PS_RINGING and not common.RD02_D400_F10574_CID_FIX
				and not self.caller_id and not self.cid_requested):
			self.cid_requested = True
			time.sleep(0.5)
			self.command(REPORT_CID, OK_STR)
			self.modem_response = b''
		if self.ring_timer and time.time() > self.ring_timer:
			if self._voltage_diagnostic_active():
				# The configured ring quiet timer is only a sampling checkpoint in
				# diagnostic mode. Missing/non-idle voltage is not proof of hangup.
				debug(':line: ring quiet interval elapsed; waiting for confirmed idle voltage.')
				self.ring_timer = 0
			else:
				debug(':line: no RING within quiet interval; returning to idle.')
				self.state = common.PS_IDLE
				self._reset_cid()
				self.ring_suppressed = False
				self.voltage_idle_sample_count = 0
		self._service_voltage_diagnostic()

	def _voltage_diagnostic_active(self) -> bool:
		return bool(getattr(common, 'LINE_VOLTAGE_DIAGNOSTIC', False) and
			getattr(common, 'RD02_D400_F10574_CID_FIX', False))

	def _finish_voltage_transaction(self, success: bool) -> None:
		value = self.voltage_probe_value
		timed_out = self.voltage_probe_timed_out
		stale_ring_generation = self.voltage_probe_ring_generation != self.ring_generation
		self.voltage_probe_pending = False
		self.voltage_probe_timed_out = False
		self.voltage_probe_fault = False
		self.voltage_probe_deadline = 0.0
		self.voltage_probe_next = time.monotonic() + common.LINE_VOLTAGE_POLL_INTERVAL
		self.voltage_probe_value = None
		if not success or value is None or timed_out or stale_ring_generation:
			self.voltage_idle_sample_count = 0
			self.voltage_idle_since = None
			if timed_out:
				common.error(':line.voltage: late AT-TRV terminal received; discarded stale sample and resynchronized.')
			elif stale_ring_generation:
				common.error(':line.voltage: discarded AT-TRV sample from an earlier ring generation.')
			return
		observed_at = datetime.now().astimezone().isoformat(timespec='milliseconds')
		self.voltage_samples.append((observed_at, value))
		if len(self.voltage_samples) > 256:
			del self.voltage_samples[:-256]
		delta = common.LINE_VOLTAGE_IDLE_DELTA + 1e-9
		if abs(value - common.LINE_VOLTAGE_IDLE_BASELINE) <= delta:
			classification = 'idle'
		elif abs(value - common.LINE_VOLTAGE_CALL_BASELINE) <= delta:
			classification = 'call'
		else:
			classification = 'other'
		common.error(f':line.voltage: at={observed_at} voltage={value:.2f}V class={classification}')
		can_confirm_idle = (self.state == common.PS_RINGING or
			(self.state == common.PS_IDLE and self.ring_suppressed))
		if not can_confirm_idle:
			self.voltage_idle_sample_count = 0
			self.voltage_idle_since = None
			return
		if classification != 'idle':
			if classification == 'call':
				self.voltage_call_seen = True
			self.voltage_idle_sample_count = 0
			self.voltage_idle_since = None
			return

		# A RING can precede the CPE's call-level voltage. An initial idle
		# reading cannot establish release. Confirm a later return to idle.
		now = time.monotonic()
		if self.voltage_idle_since is None:
			self.voltage_idle_since = now
			self.voltage_idle_sample_count = 1
			if self.voltage_call_seen:
				self.voltage_probe_next = now + common.LINE_VOLTAGE_IDLE_CONFIRM_INTERVAL
			return
		if now - self.voltage_idle_since < common.LINE_VOLTAGE_IDLE_CONFIRM_INTERVAL:
			return
		self.voltage_idle_sample_count += 1
		if self.voltage_call_seen:
			self.voltage_probe_next = now + common.LINE_VOLTAGE_IDLE_CONFIRM_INTERVAL
		elif now - self.voltage_idle_since < common.LINE_VOLTAGE_UNARMED_IDLE_SECONDS:
			# A short call may end before a call-level sample is collected.
			# Keep sampling at the normal rate until idle persists.
			return
		if self.voltage_idle_sample_count < common.LINE_VOLTAGE_IDLE_CONFIRM_SAMPLES:
			return
		common.error(':line.voltage: confirmed line release; clearing ring suppression.')
		self.caller_id = ''
		self.ring_counter = 0
		self.ring_timer = 0
		self.cid_requested = False
		self.ring_suppressed = False
		self.voltage_idle_sample_count = 0
		self.voltage_idle_since = None
		self.voltage_call_seen = False
		self.state = common.PS_IDLE

	def _service_voltage_diagnostic(self) -> None:
		if not self._voltage_diagnostic_active() or self.voltage_probe_disabled:
			return
		now = time.monotonic()
		if self.voltage_probe_pending:
			if now >= self.voltage_probe_deadline and not self.voltage_probe_timed_out:
				self.voltage_probe_fault = True
				self.voltage_probe_timed_out = True
				self.voltage_idle_sample_count = 0
				self.state = common.PS_INACTIVE
				common.error(':line.voltage: AT-TRV response missing; line marked inactive, SIP must be cleared, hardware AT blocked.')
			return
		# Only inspect the analogue voltage while a call is ringing or after a
		# rejected call is suppressed. Do not continuously query an idle line.
		if not (self.state == common.PS_RINGING or
			(self.state == common.PS_IDLE and self.ring_suppressed)):
			return
		if self.voltage_probe_fault or now < self.voltage_probe_next:
			return
		try:
			self.modem.write(READ_LINE_VOLTAGE)
		except OSError as error:
			self.voltage_probe_fault = True
			self.voltage_probe_pending = True
			self.voltage_probe_timed_out = True
			self.voltage_probe_deadline = now
			self.state = common.PS_INACTIVE
			common.error(f':line.voltage: AT-TRV write failed; hardware AT blocked ({error}).')
			return
		self.voltage_probe_pending = True
		self.voltage_probe_timed_out = False
		self.voltage_probe_value = None
		self.voltage_probe_ring_generation = self.ring_generation
		self.voltage_probe_deadline = now + common.LINE_VOLTAGE_RESPONSE_TIMEOUT
		self.voltage_probe_next = now + common.LINE_VOLTAGE_POLL_INTERVAL

	def read_audio(self) -> bytes:  # Modem Receive
		if self.state != common.PS_CONNECTED or not self.modem.in_waiting:
			return None
		incoming = self.modem.read(self.modem.in_waiting)
		audio = bytearray()
		for value in incoming:
			if self.dle_pending:
				self.dle_pending = False
				if value == DLE_CHAR:
					audio.append(DLE_CHAR)
				elif value == DCE_DIAL_TONE and common.RD02_D400_F10574_CID_FIX:
					# On the verified TS466C profile, CX930xx event 100 ('d')
					# reports detected dial tone. Log it without treating it as a
					# disconnect or changing the call status.
					common.debug(f':line.read_audio: modem reports DLE dial tone event {value}.')
				elif value in (DCE_BUSY_TONE, DCE_DIAL_TONE, DCE_SILENCE_DETECTED, DCE_END_VOICE_DATA_TX):
					self.state = common.PS_HANGINGUP
					self.status = value
				elif value == DCE_TX_BUFFER_UNDERRUN:
					self.status = value
				elif value == DCE_RX_BUFFER_OVERRUN:
					common.error(':line.read_audio: Modem receive buffer overrun.')
				elif chr(value) in common.DTMF_DIGITS:
					if len(self.dtmf) < 64:
						self.dtmf += chr(value)
				else:
					common.error(f':line.read_audio: Unhandled DLE event {value:#x}.')
			elif value == DLE_CHAR:
				self.dle_pending = True
			else:
				audio.append(value)
		return bytes(audio) if audio else None

	def write_audio(self, packet: bytes) -> None:  #Modem Transmit
		if (self.state == common.PS_CONNECTED):  # if modem in voice mode
			if (self.modem.out_waiting < 6401):  # if modem transmit buffer has space (out_waiting returns wrong numbers, sometimes multiplied by 8 sometimes 16)
				data = bytearray(packet)  # read IP call receive buffer
				data_len = len(data)
				if (data_len != 0):  # if data received and modem buffer has space (out_waiting parameter returns wrong numbers)
					data = bytearray(data.replace(bytes([DLE_CHAR]), bytes([DLE_CHAR, DLE_CHAR])))
					if (common.ECHO_CANCEL_DELTA != 0):  # 'echo cancellation' handling
						i = j = m = 0
						while (i < data_len):
							v = data[i]
							if (v > 128):  # only positive values (audio packets consist: 8 bit, unsigned, 0x80 biased)
								m += int(v)  # m: sum of ip_read bytes
								j += 1
								if (j == 10):  # 10 sample to detect sound changes
									break
							i += 1
						if (j > 0):  # if sound detected
							m = m / j  # calculate mean value of samples
							if (abs(self.m_val - m) > common.ECHO_CANCEL_DELTA):  # if mean value changes above limit
								self.echo_cancel = time.time() + common.ECHO_CANCEL_TIME  # (re)trigger echo cancellation timer
							self.m_val = int((self.m_val + m) / 2)  # calculate long term mean value
							if (self.m_val > (128 + common.ECHO_CANCEL_DELTA)):  # if mean value is high enough
								self.echo_cancel = time.time() + common.ECHO_CANCEL_TIME  # (re)trigger echo cancellation timer
						if (self.echo_cancel != 0):  # during echo cancellation time
							if (time.time() > self.echo_cancel):  # timeout occured
								self.echo_cancel = 0  # end echo cancellation
					self.modem.write(data)  # send packet
					if (self.status == DCE_TX_BUFFER_UNDERRUN):
						self.status = None  # clear status

	def read_dtmf(self) -> str:
		if not self.dtmf:
			return ''
		dtmf, self.dtmf = self.dtmf[0], self.dtmf[1:]
		return dtmf

	def send_dtmf(self, dtmf: str) -> None:
		self.modem.write((SEND_DTMF + dtmf + '\r\n').encode('ascii'))  # Send DTMF tone to line
		
	def dial(self, number: str) -> bool:
		if not common.validate_outbound_number(number):
			return False
		if self.at_transaction_busy:
			return False
		if self.state != common.PS_IDLE or getattr(self, 'ring_suppressed', False):
			return False
		self.state = common.PS_DIALING
		return self.command(('ATD' + number + ';\r\n').encode('ascii'), OK_STR)

	def read_caller_id(self) -> str:
		return self.caller_id
