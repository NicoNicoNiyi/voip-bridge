# Project: pstnxsip (Python3) (01/01/2023)
# Module: common.py
# Description: Project configuration file.
# Author: Aydin Parin

import os
import time
from pathlib import Path

DEBUGPRINT = False  # print debug messages to default output. (when in service mode in linux systems, system uses service's log file)
# when you use 'undebug.bat' and cleaned all debug lines from code, only errors will be printed to related output even DEBUGPRINT is true.
DEBUGFILE = False  # print debug messages to debug.log file too. (when in service mode in linux systems, system uses service's log file. So, this will be duplicate)
WITHTIME = False  # add time ticker to debug messages  (when in service mode in linux systems, system uses service's log file. So, this will be duplicate)

if (DEBUGFILE):
	debug_log = open(('debug-' + time.strftime('%Y%m%d-%H%M%S') + '.log'), 'w')

def debug(s):
	if (DEBUGPRINT):
		if (WITHTIME):
			print('({: f}) {}'.format(time.time(), s))
		else:
			print(s)
	if (DEBUGFILE):
		if (WITHTIME):
			debug_log.write('({: f}) {}\r\n'.format(time.time(), s))
		else:
			debug_log.write(f'{s}\r\n')
		
def error(s):
	if (WITHTIME):
		print('({: f}) {}'.format(time.time(), s))
	else:
		print(s)
	if (DEBUGFILE):
		if (WITHTIME):
			debug_log.write('({: f}) {}\r\n'.format(time.time(), s))
		else:
			debug_log.write(f'{s}\r\n')

# PhoneState Enum
PS_INACTIVE = 0
PS_REGISTERING = 1
PS_IDLE = 2
PS_DIALING = 3
PS_RINGING = 4
PS_CONNECTED = 5
PS_CANCELING = 6
PS_HANGINGUP = 7
PS_DELETING = 8

# Phone call parameters
RESPONSE_TIMEOUT = 5  # SIP message response and modem AT command response timeout
REGISTRATION_TIMEOUT = 60  # maximum initial SIP registration time
ANSWER_TIMEOUT = 28  # less than 30 sec, before end points timedout
MAX_SESSION_DURATION = 0  # 0 disables the session limit. Set a positive value to enforce one.
DIAL_TIMEOUT = 30  # when LINE_CAN_DIAL true or an IP Phone dialed pstnxsip internal number directly
ANSWER_AFTER_RINGS = 1  # if pstnxsip is using as a parallel phone and first priority is the hand set, set this parameter accordingly
LINE_CALLER_ID_WAIT = 0.8  # seconds to wait for a late caller ID before forwarding
LINE_RING_TIMEOUT = 7  # seconds without a new RING before assuming caller cancellation
ALLOW_PSTN_OUTBOUND = True  # allow the SIP side to dial through the analog line

# IP Phone parameters
REGISTER_EXPIRES = 60

# PSTN Line parameters
MM_CONEXANT = 1
MM_USR = 2  # USR 5637 MAY NOT BE SUPPORT VOICE MODE AND/OR FULL-DUPLEX VOICE
MODEM_MFG = MM_CONEXANT
MODEM_RECEIVE_GAIN = 255  # historical default for non-TS-466C Conexant setups
MODEM_PORT = '/dev/ttyACM0'  # Modem port for 'serial' module (in Line object)
# when pstnxsip running on linux you can find it in /dev folder using command: ls /dev/ttyA*
# when pstnxsip running on windows you can find it in Device Manager/Com Ports as 'COMX' form
MODEM_COUNTRY_CODE = 'AE'  # country code: 'B5' for US, 'AE' for TR
RD02_D400_F10574_CID_FIX = False  # opt in only for the TS-466C hardware profile below
LINE_VOLTAGE_DIAGNOSTIC = os.environ.get('PSTNXSIP_LINE_VOLTAGE_DIAGNOSTIC', '0').strip().lower() in ('1', 'true', 'yes')
LINE_VOLTAGE_POLL_INTERVAL = 3.0
LINE_VOLTAGE_RESPONSE_TIMEOUT = 1.0
LINE_VOLTAGE_BRIDGE_WAIT_TIMEOUT = 2.0
LINE_VOLTAGE_IDLE_BASELINE = 49.68
LINE_VOLTAGE_CALL_BASELINE = 49.21
LINE_VOLTAGE_IDLE_DELTA = 0.15
LINE_VOLTAGE_IDLE_CONFIRM_SAMPLES = 2
LINE_VOLTAGE_IDLE_CONFIRM_INTERVAL = 0.75  # seconds between release confirmation samples
LINE_VOLTAGE_UNARMED_IDLE_SECONDS = 45.0  # fallback when no call-level sample was observed
PCM_RX_DIAGNOSTICS = False
ECHO_CANCEL_DELTA = 0	# use this two parameters for echo cancellation; 0 disables the echo cancellation (can be deleted all unnecessary codes when disabled)
ECHO_CANCEL_TIME = 0.2  # suppresses audio transmission to IP phone while audio detected from IP Phone

# PSTN_CONNECTOR parameters
LOCAL_PBX = False
if (LOCAL_PBX):
	IP_PBX_USER = '1001'  # PSTNxSIP IP phone (internal) number/user
	IP_PBX_DOMAIN = '192.168.1.110'  # IP address or DNS name (if all clients can resolve DNS name) of IP PBX
	IP_PBX_PASS = '1001'  # PSTNxSIP IP phone password/secret
	IP_PBX_PROXY_ADDRESS = '192.168.1.110'  # Use the same IP_PBX_DOMAIN when no proxy
	IP_PBX_PROXY_PORT = 5060  # SIP port of IP PBX
	CALL_FORWARD_TO = '1000@192.168.1.110'  # used pbx's hunt group option to ring more than one number (see Asterisk's extensions.config)
	# DO NOT USE Playback() routine to anounce dialed number status when using hunt group, because Playback() answers all calls even will not be answered.
	# or DO NOT USE hunt group, use only one number to ring i.e. 1002@192.168.1.110
	LINE_CAN_DIAL = False  # caller from PSTN line can dial an extension when True, redirects call to CALL_FORWARD_TO when False
	IP_PHONE_CID_IS_NUMBER = False  # If you create entries in your phone book like "05552345678" <sip:IP_PBX_USER@IP_PBX_ADDRESS> code will dial out 05552345678 on PSTN line
	IP_PHONE_IP = '192.168.1.111'  # IP address or DNS name of the PSTNxSIP IP phone
	IP_PHONE_PORT = 5060  #  SIP port of the PSTNxSIP IP phone
else:
	IP_PBX_USER = 'your-voip-account-1'  # IP phone username for PSTNxSIP service (account got from VoIP provider, i.e. bob for bob@atlanta.net)
	IP_PBX_DOMAIN = 'your-voip-provider-domain-1'  # IP address or DNS name of VoIP provider's IP PBX (atlanta.net for bob@atlanta.net)
	IP_PBX_PASS = 'password-of-your-voip-account-1'  # IP phone password/secret PSTNxSIP service (account got from VoIP provider)
	IP_PBX_PROXY_ADDRESS = 'your-voip-provider-sip-proxy'  # Use IP_PBX_DOMAIN when no proxy (Use the same proxy for all VoIP clients using same domain)
	IP_PBX_PROXY_PORT = 5060  # SIP port of VoIP provider's Proxy/IP PBX
	CALL_FORWARD_TO = 'your-voip-account-using-in-your-mobile'  # User for Mobile phone's IP Phone App
	LINE_CAN_DIAL = False  # caller from PSTN line can dial an extension when True, redirects call to CALL_FORWARD_TO when False (should be False in this config)
	IP_PHONE_CID_IS_NUMBER = False  # If you create entries in your phone book like "05552345678" <sip:IP_PBX_USER@IP_PBX_ADDRESS> code will dial out 05552345678 on PSTN line
	IP_PHONE_IP = '192.168.1.111'  # IP address or DNS name of the PSTNxSIP IP phone
	IP_PHONE_PORT = 51611  #  SIP port of the PSTNxSIP IP phone
RTP_LOW = 10000
RTP_HIGH = 20000
RTP_LEN = 160  # RTP packet length using when read modem receive buffer in voice mode
RECORDING_ENABLED = False  # if enabled voice records of sessions can be found at the folder where the pstnxsip script running

PROFILE = os.environ.get('PSTNXSIP_PROFILE')
if PROFILE is None:
	profile_file = Path(__file__).with_name('.pstnxsip-profile')
	try:
		PROFILE = profile_file.read_text(encoding='utf-8').strip()
	except FileNotFoundError:
		PROFILE = 'default'
SIP_SECRET_FILE = None
if PROFILE == 'ts466c':
	# Mirror the LAN deployment while keeping credentials outside the repository.
	LOCAL_PBX = True
	MODEM_MFG = MM_CONEXANT
	# The previously used maximum can amplify line noise; start at the
	# manufacturer's documented default and permit on-site adjustment.
	MODEM_RECEIVE_GAIN = int(os.environ.get('PSTNXSIP_MODEM_RECEIVE_GAIN', '128'))
	if not 0 <= MODEM_RECEIVE_GAIN <= 255:
		raise ValueError('PSTNXSIP_MODEM_RECEIVE_GAIN must be between 0 and 255')
	MODEM_PORT = '/dev/ttyACM0'
	MODEM_COUNTRY_CODE = '26'
	RD02_D400_F10574_CID_FIX = True
	# Enable the user-requested voltage rule for this profile. The voltage
	# baseline was observed on hardware, but the full state detector is not yet
	# validated on a live call; an explicit environment value can disable it.
	LINE_VOLTAGE_DIAGNOSTIC = (
		os.environ.get('PSTNXSIP_LINE_VOLTAGE_DIAGNOSTIC', '1').strip().lower() in ('1', 'true', 'yes')
	)
	PCM_RX_DIAGNOSTICS = (
		os.environ.get('PSTNXSIP_PCM_RX_DIAGNOSTICS', '1').strip().lower() in ('1', 'true', 'yes')
	)
	IP_PBX_USER = '8001'
	IP_PBX_DOMAIN = IP_PBX_PROXY_ADDRESS = IP_PHONE_IP = os.environ.get('PSTNXSIP_NAS_IP', '192.168.110.88')
	IP_PBX_PROXY_PORT = 15060
	IP_PHONE_PORT = 15061
	CALL_FORWARD_TO = f'1002@{IP_PBX_DOMAIN}:{IP_PBX_PROXY_PORT}'
	RTP_LOW, RTP_HIGH = 22000, 22100
	MAX_SESSION_DURATION = 3600
	LINE_CAN_DIAL = False
	ALLOW_PSTN_OUTBOUND = True
	ANSWER_TIMEOUT = 90
	LINE_RING_TIMEOUT = 12
	IP_PHONE_CID_IS_NUMBER = False
	LINE_CALLER_ID_WAIT = 3.0
	DEBUGPRINT = True
	SIP_SECRET_FILE = Path(os.environ.get('PSTNXSIP_SECRET_FILE', str(Path(__file__).with_name('fxo.secret'))))
elif PROFILE != 'default':
	raise ValueError(f'Unknown PSTNXSIP_PROFILE: {PROFILE!r}')


def sip_password() -> str:
	if SIP_SECRET_FILE is None:
		return IP_PBX_PASS
	secret = SIP_SECRET_FILE.read_text(encoding='utf-8').rstrip('\r\n')
	if not secret.strip() or '\r' in secret or '\n' in secret:
		raise ValueError('SIP secret file must contain a nonempty single line.')
	return secret

# loop timing
SAMPLE_FREQ = 8000  # PCMU and PCMA codecs sample frequency, 8000 samples (1 byte -8 bit- per sample) per second
LOOP_TIME = 0.01  # for main loop (10 ms)
CHUNK_SIZE = int(SAMPLE_FREQ * LOOP_TIME)  # file read chunk length depends on loop time and sample rate (8000)

DTMF_DIGITS = '0123456789*#ABCD'

# Outbound dialing rules are the DTMF numbers accepted by the analogue line.
# Variable-length plans are collected until #; only unambiguous forms in
# OUTBOUND_AUTODIAL_RULES start immediately.
OUTBOUND_NUMBER_RULES = (
	('1', 11, 11),
	('0', 10, 12),
	('*', 3, 3),
	('+86', 14, 14),
	('10000', 5, 5),
	('10001', 5, 5),
	('10010', 5, 5),
	('10011', 5, 5),
	('10016', 5, 5),
	('10086', 5, 5),
	('2', 7, 8),
	('3', 7, 8),
	('4', 7, 8),
	('5', 7, 8),
	('6', 7, 8),
	('7', 7, 8),
	('8', 7, 8),
	('9', 7, 8),
)
OUTBOUND_AUTODIAL_RULES = (
	('1', 11, 11),
	('*', 3, 3),
)


def validate_outbound_number(number: str) -> bool:
	if not number or any(digit not in DTMF_DIGITS and digit != '+' for digit in number):
		return False
	return not ('+' in number and not number.startswith('+')) and any(
		number.startswith(prefix) and minimum <= len(number) <= maximum
		for prefix, minimum, maximum in OUTBOUND_NUMBER_RULES
	)


def should_autodial_outbound_number(number: str) -> bool:
	return any(number.startswith(prefix) and minimum <= len(number) <= maximum
		for prefix, minimum, maximum in OUTBOUND_AUTODIAL_RULES)


def is_outbound_number_prefix(number: str) -> bool:
	"""Whether more DTMF digits could turn this prefix into an allowed number."""
	if not number or any(digit not in DTMF_DIGITS and digit != '+' for digit in number):
		return False
	return any(prefix.startswith(number) or (number.startswith(prefix) and len(number) <= maximum)
		for prefix, minimum, maximum in OUTBOUND_NUMBER_RULES)
