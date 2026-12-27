"""No-network regressions for the SIP and analogue line state machines.

Run from the repository root with:
    python -m unittest discover -v
"""

from __future__ import annotations

import ast
import hashlib
import importlib
import importlib.util
import math
import os
import random
import re
import runpy
import socket
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]


def load_serial_stub():
    """Provide pyserial names so importing the hardware module needs no device."""
    serial = types.ModuleType("serial")
    serial.EIGHTBITS = 8
    serial.PARITY_NONE = "N"
    serial.STOPBITS_ONE = 1
    serial.Serial = Mock
    sys.modules.setdefault("serial", serial)


load_serial_stub()
sys.path.insert(0, str(ROOT))

import common
import ip_phone
import line


def make_phone():
    phone = ip_phone.IPPhone(
        "gateway",
        "example.invalid",
        "unit-test-password",
        "127.0.0.1",
        5060,
        10000,
        20000,
        "127.0.0.1",
        5060,
    )
    phone.sip_send = Mock()
    phone.create_rtp_clients = Mock()
    phone.rtp_start = Mock()
    phone.rtp_stop = Mock()
    return phone


def sip_response(status, call_id, *, min_expires=None, www_authenticate=None):
    lines = [
        f"SIP/2.0 {status} Response",
        "Via: SIP/2.0/UDP 127.0.0.1:5060;branch=z9hG4bKunit",
        f"Call-ID: {call_id}",
        "From: <sip:gateway@example.invalid>;tag=local",
        "To: <sip:gateway@example.invalid>;tag=remote",
        "CSeq: 1 REGISTER",
        "Content-Length: 0",
    ]
    if min_expires is not None:
        lines.insert(-1, f"Min-Expires: {min_expires}")
    if www_authenticate is not None:
        lines.insert(-1, f"WWW-Authenticate: {www_authenticate}")
    return ip_phone.SIPMessage(("\r\n".join(lines) + "\r\n\r\n").encode())


def sip_request(method, call_id, *, route=None):
    lines = [
        f"{method} sip:gateway@example.invalid SIP/2.0",
        "Via: SIP/2.0/UDP 127.0.0.1:5060;branch=z9hG4bKunit",
        "From: <sip:caller@example.invalid>;tag=remote",
        "To: <sip:gateway@example.invalid>",
        f"Call-ID: {call_id}",
        f"CSeq: 1 {method}",
        "Content-Length: 0",
    ]
    if route:
        lines.insert(1, f"Route: {route}")
    return ip_phone.SIPMessage(("\r\n".join(lines) + "\r\n\r\n").encode())


def sip_invite_ok(call_id):
    response = sip_response(200, call_id)
    response.headers["CSeq"] = {"check": "1", "method": "INVITE"}
    response.headers["To"] = {
        "raw": "<sip:gateway@example.invalid>",
        "tag": "remote",
        "cid": "",
        "address": "gateway@example.invalid",
        "user": "gateway",
        "host": "example.invalid",
    }
    response.headers["Contact"] = "<sip:caller@127.0.0.1:5070>"
    response.body = {
        "m": {"type": "audio", "port": 12000, "methods": ["0", "101"]},
        "c": {"address": "127.0.0.1"},
    }
    return response


def make_line(state=common.PS_IDLE):
    modem_line = line.Line.__new__(line.Line)
    modem_line.state = state
    modem_line.modem = Mock()
    modem_line.modem.in_waiting = 0
    modem_line.modem_response = b""
    modem_line.caller_id = ""
    modem_line.dtmf = ""
    modem_line.ring_counter = 0
    modem_line.ring_timer = 0
    modem_line.status = None
    modem_line.dle_pending = False
    modem_line.line_buffer = bytearray()
    modem_line.last_command_ok = False
    modem_line.cid_requested = False
    modem_line.ring_suppressed = False
    modem_line.voltage_probe_pending = False
    modem_line.voltage_probe_fault = False
    modem_line.voltage_probe_disabled = False
    modem_line.voltage_probe_timed_out = False
    modem_line.voltage_probe_deadline = 0.0
    modem_line.voltage_probe_next = 0.0
    modem_line.voltage_probe_value = None
    modem_line.ring_generation = 0
    modem_line.voltage_probe_ring_generation = 0
    modem_line.voltage_idle_sample_count = 0
    modem_line.voltage_idle_since = None
    modem_line.voltage_call_seen = False
    modem_line.voltage_samples = []
    return modem_line


class ScriptedModem:
    """Small serial double that returns a response for each AT command."""

    def __init__(self, reject_first_ath=False, replies=None):
        self.is_open = False
        self.pending = bytearray()
        self.commands = []
        self.reject_first_ath = reject_first_ath
        self.rejected_ath = False
        self.replies = replies or {}

    @property
    def in_waiting(self):
        return len(self.pending)

    def open(self):
        self.is_open = True

    def close(self):
        self.is_open = False

    def reset_input_buffer(self):
        self.pending.clear()

    def reset_output_buffer(self):
        pass

    def write(self, command):
        self.commands.append(command)
        if command in self.replies:
            self.pending.extend(self.replies[command])
        elif command == line.TERMINATE_CALL and self.reject_first_ath and not self.rejected_ath:
            self.pending.extend(line.ERROR_STR)
            self.rejected_ath = True
        elif command == line.ENTER_VOICE_TRANSMIT_RECIEVE_STATE:
            self.pending.extend(line.CONNECT_STR)
        elif command == line.DTE_END_VOICE_DATA_TX_RX:
            self.pending.extend(line.DCE_END_VOICE_DATA_TX_RESP)
        else:
            self.pending.extend(line.OK_STR)

    def read(self, length):
        chunk = bytes(self.pending[:length])
        del self.pending[:length]
        return chunk


class RegistrationTests(unittest.TestCase):
    def test_sip_response_fixture_is_parsed_as_a_response(self):
        message = sip_response(100, "reg-parse")

        self.assertEqual(message.msg_type, ip_phone.SIP_RESPONSE)
        self.assertEqual(message.status, 100)
        self.assertEqual(message.headers["CSeq"]["method"], "REGISTER")
        self.assertTrue(message.headers["Via"])

    def test_register_provisional_response_keeps_timer_until_200(self):
        phone = make_phone()
        phone.register_call_id = "reg-provisional"
        phone.register_expires = common.REGISTER_EXPIRES
        phone.register_timer = 100
        phone.state = common.PS_REGISTERING
        phone.sip_receive = Mock(
            side_effect=[
                sip_response(100, phone.register_call_id),
                sip_response(200, phone.register_call_id),
            ]
        )

        with patch.object(ip_phone.time, "time", return_value=10):
            phone.handler()

        self.assertEqual(phone.state, common.PS_REGISTERING)
        self.assertEqual(phone.register_timer, 100)

        with patch.object(ip_phone.time, "time", return_value=20):
            phone.handler()

        self.assertEqual(phone.state, common.PS_IDLE)
        self.assertEqual(phone.register_timer, 0)
        self.assertGreater(phone.reregister_timer, 20)

    def test_register_401_without_realm_or_nonce_fails_closed(self):
        phone = make_phone()
        phone.register_call_id = "reg-no-digest"
        phone.register_expires = common.REGISTER_EXPIRES
        phone.register_retry = 2
        phone.register_timer = 100
        phone.state = common.PS_REGISTERING
        phone.sip_receive = Mock(
            return_value=sip_response(
                401,
                phone.register_call_id,
                www_authenticate="Digest algorithm=MD5",
            )
        )

        phone.handler()

        self.assertEqual(phone.state, common.PS_INACTIVE)
        phone.sip_send.assert_not_called()

    def test_423_does_not_leave_registration_waiting_forever(self):
        phone = make_phone()
        phone.register_call_id = "reg-423"
        phone.register_expires = common.REGISTER_EXPIRES
        phone.register_timer = 100
        phone.state = common.PS_REGISTERING
        phone.sip_receive = Mock(return_value=sip_response(423, "reg-423", min_expires=120))

        with patch.object(ip_phone.time, "time", return_value=10):
            phone.handler()

        self.assertFalse(
            phone.state == common.PS_REGISTERING and phone.register_timer == 0,
            "423 must schedule a bounded retry or leave the registering state",
        )

    def test_non_2xx_registration_error_is_terminal_or_retryable(self):
        phone = make_phone()
        phone.register_call_id = "reg-error"
        phone.register_expires = common.REGISTER_EXPIRES
        phone.register_timer = 100
        phone.state = common.PS_REGISTERING
        phone.sip_receive = Mock(return_value=sip_response(500, "reg-error"))

        with patch.object(ip_phone.time, "time", return_value=10):
            phone.handler()

        self.assertFalse(
            phone.state == common.PS_REGISTERING and phone.register_timer == 0,
            "unexpected REGISTER response must not strand the startup state machine",
        )

    def test_malformed_sip_packets_are_rejected_without_uncaught_exceptions(self):
        malformed = (
            b"",
            b"not a SIP message\r\n\r\n",
            b"INVITE sip:gw@example.invalid SIP/2.0\r\nBroken-Header\r\n\r\n",
            b"SIP/2.0 nope Invalid\r\nCall-ID: x\r\n\r\n",
        )
        for packet in malformed:
            with self.subTest(packet=packet):
                try:
                    message = ip_phone.SIPMessage(packet)
                except (KeyError, IndexError, TypeError, ValueError) as error:
                    self.fail(f"malformed packet raised {type(error).__name__}: {error}")
                self.assertIsNone(message.msg_type)


class TS466CDeploymentTests(unittest.TestCase):
    def assert_digest_matches_request(self, packet, method, uri, nonce):
        request = packet.decode()
        self.assertEqual(request.splitlines()[0], f"{method} {uri} SIP/2.0")
        auth = next(row for row in request.splitlines() if row.startswith("Authorization: Digest"))
        self.assertIn(f'uri="{uri}"', auth)
        self.assertIn(f'nonce="{nonce}"', auth)
        nc = re.search(r"\bnc=([0-9a-f]+)", auth)[1]
        md5 = lambda text: hashlib.md5(text.encode()).hexdigest()
        ha1 = md5("gateway:asterisk:unit-test-password")
        ha2 = md5(f"{method}:{uri}")
        self.assertIn(f'response="{md5(f"{ha1}:{nonce}:{nc}:test-cnonce:auth:{ha2}")}"', auth)

    def test_asterisk_digest_uses_register_and_invite_request_uris(self):
        phone = make_phone()
        phone.gen_cnonce = Mock(return_value="test-cnonce")
        phone.state = common.PS_REGISTERING
        phone.register(60)
        register_challenge = sip_response(401, phone.register_call_id,
            www_authenticate='Digest realm="asterisk", nonce="reg-nonce", qop="auth"')
        phone.sip_receive = Mock(return_value=register_challenge)
        phone.handler()
        self.assert_digest_matches_request(phone.sip_send.call_args[0][0], "REGISTER",
                                           "sip:example.invalid", "reg-nonce")
        phone.sip_receive.return_value = sip_response(200, phone.register_call_id)
        phone.handler()
        self.assertEqual(phone.state, common.PS_IDLE)

        phone.request_port = Mock(return_value=22000)
        phone.call("5550100", "1002@example.invalid:15060")
        initial_branch = phone.branch
        invite_challenge = sip_response(401, phone.call_id,
            www_authenticate='Digest realm="asterisk", nonce="call-nonce", qop="auth"')
        invite_challenge.headers['CSeq']['method'] = 'INVITE'
        invite_challenge.headers['Contact'] = '<sip:peer@127.0.0.1:5070>'
        phone.sip_receive.return_value = invite_challenge
        phone.handler()
        ack, retry = [item[0][0] for item in phone.sip_send.call_args_list[-2:]]
        self.assertTrue(ack.startswith(b"ACK sip:1002@example.invalid:15060 SIP/2.0\r\n"))
        self.assertIn(f"branch={initial_branch}".encode(), ack)
        self.assert_digest_matches_request(retry, "INVITE", "sip:1002@example.invalid:15060", "call-nonce")

        phone.hangup()
        cancel = phone.sip_send.call_args[0][0]
        self.assertTrue(cancel.startswith(b"CANCEL sip:1002@example.invalid:15060 SIP/2.0\r\n"))
        self.assertIn(f"branch={phone.branch}".encode(), cancel)

    def test_explicit_outbound_disable_rejects_sip_invite(self):
        phone = make_phone()
        phone.state = common.PS_IDLE
        phone.sip_receive = Mock(return_value=sip_request('INVITE', 'blocked-outbound'))
        with patch.object(common, 'ALLOW_PSTN_OUTBOUND', False):
            phone.handler()
        self.assertEqual(phone.state, common.PS_IDLE)
        self.assertFalse(phone.call_id)
        self.assertTrue(phone.sip_send.call_args[0][0].startswith(b'SIP/2.0 403 '))

    def test_outbound_enable_accepts_pbx_invite_for_number_collection(self):
        phone = make_phone()
        phone.state = common.PS_IDLE
        phone.request_port = Mock(return_value=22000)
        phone.sip_receive = Mock(return_value=sip_request('INVITE', 'ipad-outbound'))
        with patch.multiple(common, ALLOW_PSTN_OUTBOUND=True, LOCAL_PBX=True):
            phone.handler()
        self.assertEqual(phone.state, common.PS_RINGING)
        self.assertEqual(phone.call_id, 'ipad-outbound')
        self.assertTrue(phone.sip_send.call_args.args[0].startswith(b'SIP/2.0 180 '))

    def test_ts466c_profile_reads_credentials_from_separate_file(self):
        with tempfile.TemporaryDirectory() as folder:
            secret = Path(folder) / 'fxo.secret'
            env = {'PSTNXSIP_PROFILE': 'ts466c', 'PSTNXSIP_NAS_IP': '192.168.110.88',
                   'PSTNXSIP_SECRET_FILE': str(secret)}
            with patch.dict(os.environ, env):
                cfg = runpy.run_path(str(ROOT / 'common.py'))
            self.assertEqual(cfg['IP_PBX_DOMAIN'], '192.168.110.88')
            self.assertEqual(cfg['IP_PBX_PROXY_ADDRESS'], '192.168.110.88')
            self.assertEqual(cfg['IP_PHONE_IP'], '192.168.110.88')
            self.assertEqual(cfg['CALL_FORWARD_TO'], '1002@192.168.110.88:15060')
            self.assertEqual(cfg['LINE_CALLER_ID_WAIT'], 3)
            self.assertTrue(cfg['RD02_D400_F10574_CID_FIX'])
            self.assertTrue(cfg['LINE_VOLTAGE_DIAGNOSTIC'])
            self.assertTrue(cfg['ALLOW_PSTN_OUTBOUND'])
            self.assertEqual(cfg['ANSWER_TIMEOUT'], 90)
            self.assertEqual(cfg['LINE_RING_TIMEOUT'], 12)
            self.assertEqual(cfg['MODEM_RECEIVE_GAIN'], 128)
            with self.assertRaises(FileNotFoundError):
                cfg['sip_password']()
            secret.write_bytes(b'fake-local-sip-password\r\n')
            self.assertEqual(cfg['sip_password'](), 'fake-local-sip-password')

    def test_ts466c_explicit_nas_ip_environment_override_is_honored(self):
        with tempfile.TemporaryDirectory() as folder:
            secret = Path(folder) / 'fxo.secret'
            env = {
                'PSTNXSIP_PROFILE': 'ts466c',
                'PSTNXSIP_NAS_IP': '203.0.113.77',
                'PSTNXSIP_SECRET_FILE': str(secret),
            }
            with patch.dict(os.environ, env):
                cfg = runpy.run_path(str(ROOT / 'common.py'))

        self.assertEqual(cfg['IP_PBX_DOMAIN'], '203.0.113.77')
        self.assertEqual(cfg['IP_PBX_PROXY_ADDRESS'], '203.0.113.77')
        self.assertEqual(cfg['IP_PHONE_IP'], '203.0.113.77')
        self.assertEqual(cfg['CALL_FORWARD_TO'], '1002@203.0.113.77:15060')

    def test_ts466c_receive_gain_override_is_bounded(self):
        with patch.dict(os.environ, {'PSTNXSIP_PROFILE': 'ts466c',
                                     'PSTNXSIP_MODEM_RECEIVE_GAIN': '201'}):
            cfg = runpy.run_path(str(ROOT / 'common.py'))
        self.assertEqual(cfg['MODEM_RECEIVE_GAIN'], 201)

        for value in ('-1', '256', 'not-a-number'):
            with self.subTest(value=value), patch.dict(
                os.environ,
                {'PSTNXSIP_PROFILE': 'ts466c', 'PSTNXSIP_MODEM_RECEIVE_GAIN': value},
            ):
                with self.assertRaises((ValueError, TypeError)):
                    runpy.run_path(str(ROOT / 'common.py'))

    def test_configured_receive_gain_is_used_by_voice_mode_command(self):
        original_gain = common.MODEM_RECEIVE_GAIN
        try:
            common.MODEM_RECEIVE_GAIN = 177
            importlib.reload(line)
            self.assertEqual(line.RECEIVE_GAIN, b'AT+VGR=177\r\n')
            modem_line = make_line(common.PS_IDLE)
            modem_line.modem = ScriptedModem()
            self.assertTrue(modem_line.start_voice_mode())
            self.assertIn(line.RECEIVE_GAIN, modem_line.modem.commands)
        finally:
            common.MODEM_RECEIVE_GAIN = original_gain
            importlib.reload(line)

    def test_existing_container_can_select_profile_without_changing_its_environment(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            common_source = path / 'common.py'
            common_source.write_bytes((ROOT / 'common.py').read_bytes())
            (path / '.pstnxsip-profile').write_text('ts466c\n', encoding='utf-8')
            with patch.dict(os.environ, {}, clear=True):
                cfg = runpy.run_path(str(common_source))
                self.assertEqual(cfg['PROFILE'], 'ts466c')
                self.assertTrue(cfg['LINE_VOLTAGE_DIAGNOSTIC'])
                self.assertEqual(cfg['SIP_SECRET_FILE'], path / 'fxo.secret')
                os.environ['PSTNXSIP_PROFILE'] = 'default'
                self.assertEqual(runpy.run_path(str(common_source))['PROFILE'], 'default')

    @staticmethod
    def modem_replies(patch_level=b'F10574'):
        return {b'ATI3\r\n': b'\r\nCX93001-EIS_V0.2002-V92\r\n\r\nOK\r\n',
                b'AT-PV\r\n': b'\r\n' + patch_level + b'\r\nOK\r\n'}

    def test_verified_firmware_gets_cid_patch_at_startup_and_after_hangup(self):
        modem_line = make_line(common.PS_INACTIVE)
        modem_line.modem = ScriptedModem(replies=self.modem_replies())
        with patch.object(common, 'RD02_D400_F10574_CID_FIX', True):
            self.assertTrue(modem_line.start())
            expected = [*line.RD02_D400_CID_PATCH, line.ENABLE_FORMATTED_CID]
            self.assertEqual(modem_line.modem.commands[-3:], expected)
            self.assertTrue(modem_line.start_voice_mode())
            self.assertTrue(modem_line.stop_voice_mode())
            self.assertEqual(modem_line.modem.commands[-4:], [line.ENTER_DATA_MODE, *expected])

    def test_different_modem_firmware_prevents_private_ram_writes(self):
        modem_line = make_line(common.PS_INACTIVE)
        modem_line.modem = ScriptedModem(replies=self.modem_replies(b'F10575'))
        with patch.object(common, 'RD02_D400_F10574_CID_FIX', True), patch.object(common, 'error'):
            self.assertFalse(modem_line.start())
        self.assertTrue(set(line.RD02_D400_CID_PATCH).isdisjoint(modem_line.modem.commands))
        self.assertFalse(modem_line.modem.is_open)

    def test_cid_patch_at_error_prevents_reporting_the_line_ready(self):
        replies = self.modem_replies()
        replies[line.RD02_D400_CID_PATCH[0]] = line.ERROR_STR
        modem_line = make_line(common.PS_INACTIVE)
        modem_line.modem = ScriptedModem(replies=replies)
        with patch.object(common, 'RD02_D400_F10574_CID_FIX', True), patch.object(common, 'error'):
            self.assertFalse(modem_line.start())
        self.assertNotIn(line.ENABLE_FORMATTED_CID, modem_line.modem.commands)
        self.assertEqual(modem_line.state, common.PS_INACTIVE)

    def test_cid_fragments_binary_name_and_consecutive_rings(self):
        modem_line = make_line(common.PS_IDLE)
        modem = modem_line.modem = ScriptedModem()
        with patch.object(common, 'RD02_D400_F10574_CID_FIX', True), patch.object(line.time, 'time', return_value=5) as clock:
            modem.pending.extend(b"NMBR = 5551111\r\n\r\nRI")  # stale number before ringing
            modem_line.handler()
            modem.pending.extend(b"NG\r\nNMBR = bad\r\nNMBR = +86138")
            modem_line.handler()
            self.assertEqual(modem_line.read_caller_id(), '')
            # Fragmented number, followed by the binary NAME observed on this modem.
            modem.pending.extend(b"00138000\r\nNAME = r\x00\x02\n\xff\r\n\r\nRING\r\n")
            modem_line.handler()
            self.assertEqual(modem_line.read_caller_id(), '+8613800138000')
            clock.return_value = 5 + line.RING_TIMEOUT + 1
            modem.pending.extend(b'\r\nRING\r\n')
            modem_line.handler()
            self.assertEqual(modem_line.read_caller_id(), '')
            self.assertEqual(modem_line.ring_counter, 1)
            modem.pending.extend(b'NMBR = 5550200\r\n')
            modem_line.handler()
            self.assertEqual(modem_line.read_caller_id(), '5550200')
        self.assertEqual(modem.commands, [], 'ts466c waits for unsolicited CID without querying or blocking SIP')


class CallStateTests(unittest.TestCase):
    def test_unanswered_call_cleanup_allows_next_analogue_call_without_restart(self):
        bridge = importlib.import_module('pstnxsip')
        analogue = make_line(common.PS_RINGING)
        analogue.ring_timer = 90
        analogue.caller_id = '5550100'
        analogue.command = Mock(return_value=False)
        phone = make_phone()
        phone.state = common.PS_DIALING
        phone.call_id = 'previous-inbound'
        phone.other_user = phone.other_contact = '1002@example.invalid'
        phone.request_port = Mock(return_value=22000)
        with patch.multiple(bridge, line=analogue, ip_phone=phone,
                            cross_connected=False, call_from=bridge.FROM_PSTN,
                            line_number='5550100', ip_number='', session_timer=0,
                            resp_timer=100, dial_timer=0, pstn_call_pending=False,
                            cid_wait_timer=0, play_started=False):
            with patch.object(bridge.time, 'time', return_value=101):
                bridge.main_handler()
            self.assertEqual(analogue.state, common.PS_IDLE)
            analogue.command.assert_not_called()
            self.assertIsNone(bridge.call_from)
            phone.delete_call()  # completed CANCEL/487, covered separately by SIP tests
            with patch.object(line.time, 'time', return_value=120):
                analogue.handler()
                analogue._consume_line_events(b'RING\r\nNMBR = 5550101\r\n')
            with patch.object(bridge.time, 'monotonic', return_value=121):
                bridge.main_handler()
                bridge.main_handler()
            self.assertEqual(phone.state, common.PS_DIALING)
            self.assertEqual(phone.line_cid, '5550101')
            self.assertNotEqual(phone.call_id, 'previous-inbound')

    def test_lost_bye_response_releases_call(self):
        phone = make_phone()
        phone.state = common.PS_HANGINGUP
        phone.call_id = "bye-timeout"
        phone.response_timer = 10
        phone.sip_receive = Mock(return_value=None)

        with patch.object(ip_phone.time, "time", return_value=11):
            phone.handler()

        self.assertEqual(phone.state, common.PS_IDLE)
        self.assertEqual(phone.call_id, "")

    def test_lost_cancel_responses_release_call(self):
        phone = make_phone()
        phone.state = common.PS_CANCELING
        phone.call_id = "cancel-timeout"
        phone.response_timer = 10
        phone.sip_receive = Mock(return_value=None)

        with patch.object(ip_phone.time, "time", return_value=11):
            phone.handler()

        self.assertEqual(phone.state, common.PS_IDLE)
        self.assertEqual(phone.call_id, "")

    def test_cancel_200_keeps_invite_pending_until_invite_487(self):
        phone = make_phone()
        phone.state = common.PS_CANCELING
        phone.call_id = "cancel-cseq"
        phone.response_timer = 20
        phone.build_req = Mock(return_value=b"ACK sip:gateway@example.invalid SIP/2.0\r\n\r\n")
        cancel_ok = sip_response(200, phone.call_id)
        cancel_ok.headers["CSeq"]["method"] = "CANCEL"
        invite_terminated = sip_response(487, phone.call_id)
        invite_terminated.headers["CSeq"]["method"] = "INVITE"
        phone.sip_receive = Mock(side_effect=[cancel_ok, invite_terminated])

        with patch.object(ip_phone.time, "time", return_value=10):
            phone.handler()

        self.assertEqual(phone.state, common.PS_CANCELING)
        self.assertEqual(phone.call_id, "cancel-cseq")
        self.assertEqual(phone.response_timer, 10 + common.RESPONSE_TIMEOUT)

        phone.handler()

        self.assertEqual(phone.state, common.PS_IDLE)
        self.assertEqual(phone.call_id, "")
        packets = [call.args[0] for call in phone.sip_send.call_args_list]
        self.assertTrue(any(packet.startswith(b"ACK ") for packet in packets))

    def test_inbound_cancel_without_followup_response_expires_boundedly(self):
        phone = make_phone()
        phone.state = common.PS_RINGING
        phone.call_id = "inbound-cancel-timeout"
        phone.sip_receive = Mock(
            side_effect=[sip_request("CANCEL", phone.call_id), None]
        )

        with patch.object(ip_phone.time, "time", return_value=10):
            phone.handler()

        self.assertEqual(phone.state, common.PS_CANCELING)
        self.assertEqual(phone.response_timer, 10 + common.RESPONSE_TIMEOUT)

        with patch.object(ip_phone.time, "time", return_value=16):
            phone.handler()

        self.assertEqual(phone.state, common.PS_IDLE)
        self.assertEqual(phone.call_id, "")

    def test_retransmitted_200_is_acked_again(self):
        phone = make_phone()
        phone.state = common.PS_DIALING
        phone.call_id = "invite-200"
        message = sip_invite_ok(phone.call_id)
        phone.sip_receive = Mock(side_effect=[message, message])

        phone.handler()
        first_ack_count = phone.sip_send.call_count
        phone.handler()

        sent = [call.args[0] for call in phone.sip_send.call_args_list]
        self.assertGreaterEqual(first_ack_count, 1)
        self.assertGreaterEqual(
            sum(packet.startswith(b"ACK ") for packet in sent),
            2,
            "each retransmitted 2xx needs an ACK",
        )

    def test_busy_second_invite_does_not_replace_active_dialog(self):
        phone = make_phone()
        phone.state = common.PS_CONNECTED
        phone.call_id = "active-call"
        phone.other_contact = "active@127.0.0.1:5080"
        active = sip_request("INVITE", "active-call", route="<sip:active-route;lr>")
        phone.msg = active
        phone.sip_receive = Mock(
            return_value=sip_request("INVITE", "second-call", route="<sip:second-route;lr>")
        )
        phone.build_resp = Mock(return_value=b"SIP/2.0 486 Busy Here\r\n\r\n")

        phone.handler()

        self.assertEqual(phone.call_id, "active-call")
        self.assertEqual(phone.other_contact, "active@127.0.0.1:5080")
        phone.build_resp.assert_called_once()

    def test_cancelled_analogue_ring_cannot_be_answered_by_late_sip_200(self):
        pstnxsip = importlib.import_module("pstnxsip")
        with patch.multiple(
            pstnxsip,
            call_from=pstnxsip.FROM_PSTN,
            cross_connected=False,
            line=SimpleNamespace(state=common.PS_IDLE),
            ip_phone=SimpleNamespace(state=common.PS_CONNECTED),
            resp_timer=1,
            dial_timer=0,
            session_timer=0,
            start_cross_conn=Mock(),
            stop_cross_conn=Mock(),
        ):
            start_cross_conn = pstnxsip.start_cross_conn
            stop_cross_conn = pstnxsip.stop_cross_conn
            with patch.object(pstnxsip.time, "time", return_value=2):
                pstnxsip.main_handler()

            start_cross_conn.assert_not_called()
            stop_cross_conn.assert_called_once()

    def test_analogue_idle_cleanup_reason_matches_detection_mode(self):
        pstnxsip = importlib.import_module("pstnxsip")
        for diagnostic_active, expected_reason in (
            (False, "analogue ring quiet timeout"),
            (True, "voltage-confirmed analogue release"),
        ):
            with self.subTest(diagnostic_active=diagnostic_active):
                stop_call = Mock()
                analogue = SimpleNamespace(
                    state=common.PS_IDLE,
                    _voltage_diagnostic_active=Mock(return_value=diagnostic_active),
                )
                with patch.multiple(
                    pstnxsip,
                    line=analogue,
                    ip_phone=SimpleNamespace(state=common.PS_IDLE),
                    call_from=pstnxsip.FROM_PSTN,
                    cross_connected=False,
                    pstn_call_pending=False,
                    stop_cross_conn=stop_call,
                ):
                    pstnxsip.main_handler()

                stop_call.assert_called_once_with(expected_reason)

    def test_late_analogue_caller_id_is_forwarded_to_sip(self):
        pstnxsip = importlib.import_module("pstnxsip")
        sip_call = Mock()
        with patch.multiple(
            pstnxsip,
            call_from=pstnxsip.FROM_PSTN,
            cross_connected=False,
            line=SimpleNamespace(
                state=common.PS_RINGING,
                ring_counter=1,
                read_caller_id=Mock(return_value="5550100"),
            ),
            ip_phone=SimpleNamespace(state=common.PS_IDLE, call=sip_call),
            resp_timer=0,
            dial_timer=0,
            session_timer=0,
            line_number="",
            ip_number="",
            pstn_call_pending=True,
            cid_wait_timer=10,
        ):
            with patch.object(pstnxsip.time, "monotonic", return_value=1):
                pstnxsip.main_handler()

        sip_call.assert_called_once_with("5550100", common.CALL_FORWARD_TO)

    def test_missing_caller_id_uses_bounded_unknown_fallback(self):
        pstnxsip = importlib.import_module("pstnxsip")
        sip_call = Mock()
        with patch.multiple(
            pstnxsip,
            call_from=pstnxsip.FROM_PSTN,
            cross_connected=False,
            line=SimpleNamespace(state=common.PS_RINGING, read_caller_id=Mock(return_value="")),
            ip_phone=SimpleNamespace(state=common.PS_IDLE, call=sip_call),
            resp_timer=0,
            dial_timer=0,
            session_timer=0,
            line_number="",
            ip_number="",
            pstn_call_pending=True,
            cid_wait_timer=10,
        ):
            with patch.object(pstnxsip.time, "monotonic", return_value=11):
                pstnxsip.main_handler()

        sip_call.assert_called_once_with("Unknown", common.CALL_FORWARD_TO)
        self.assertFalse(pstnxsip.pstn_call_pending)

    def test_eleven_digit_mobile_dtmf_is_dialed_from_ip_phone(self):
        pstnxsip = importlib.import_module("pstnxsip")
        digits = "13800138000"
        sip_phone = SimpleNamespace(
            state=common.PS_CONNECTED,
            read_audio=Mock(return_value=None),
            read_dtmf=Mock(side_effect=list(digits)),
        )
        analogue = SimpleNamespace(
            state=common.PS_IDLE,
            dial=Mock(),
            read_audio=Mock(return_value=None),
            read_dtmf=Mock(return_value=""),
        )
        with patch.multiple(
            pstnxsip,
            call_from=pstnxsip.FROM_IP,
            cross_connected=False,
            ip_phone=sip_phone,
            line=analogue,
            line_number="",
            ip_number="",
            dial_timer=1000,
            resp_timer=0,
            session_timer=0,
            start_cross_conn=Mock(),
            stop_cross_conn=Mock(),
        ):
            with patch.object(pstnxsip.time, "time", return_value=1):
                for _ in digits:
                    pstnxsip.main_handler()

        analogue.dial.assert_called_once_with(digits)

    def test_short_code_and_fixed_line_dial_only_after_hash_terminator(self):
        pstnxsip = importlib.import_module("pstnxsip")
        for digits in ("10086", "01012345678", "2345678"):
            with self.subTest(digits=digits):
                sip_phone = SimpleNamespace(
                    state=common.PS_CONNECTED,
                    read_audio=Mock(return_value=None),
                    read_dtmf=Mock(side_effect=list(digits + "#")),
                )
                analogue = SimpleNamespace(
                    state=common.PS_IDLE,
                    dial=Mock(return_value=True),
                    read_audio=Mock(return_value=None),
                    read_dtmf=Mock(return_value=""),
                )
                with patch.multiple(
                    pstnxsip,
                    call_from=pstnxsip.FROM_IP,
                    cross_connected=False,
                    ip_phone=sip_phone,
                    line=analogue,
                    line_number="",
                    ip_number="",
                    dial_timer=1000,
                    resp_timer=0,
                    session_timer=0,
                    start_cross_conn=Mock(),
                    stop_cross_conn=Mock(),
                ):
                    with patch.object(pstnxsip.time, "time", return_value=1):
                        for _ in digits:
                            pstnxsip.main_handler()
                        analogue.dial.assert_not_called()
                        pstnxsip.main_handler()

                analogue.dial.assert_called_once_with(digits)

    def test_unlimited_default_session_survives_past_three_minutes(self):
        pstnxsip = importlib.import_module("pstnxsip")
        self.assertEqual(common.MAX_SESSION_DURATION, 0)
        stop_call = Mock()
        with patch.multiple(
            pstnxsip,
            cross_connected=True,
            session_timer=0,
            ip_phone=SimpleNamespace(
                state=common.PS_CONNECTED,
                read_audio=Mock(return_value=None),
                read_dtmf=Mock(return_value=""),
                write_audio=Mock(),
                send_dtmf=Mock(),
            ),
            line=SimpleNamespace(
                state=common.PS_CONNECTED,
                read_audio=Mock(return_value=None),
                read_dtmf=Mock(return_value=""),
                write_audio=Mock(),
                send_dtmf=Mock(),
                echo_cancel=0,
            ),
            stop_cross_conn=stop_call,
        ):
            with patch.object(pstnxsip.time, "monotonic", return_value=181):
                pstnxsip.main_handler()

        stop_call.assert_not_called()

    def test_configured_positive_session_limit_stops_call_at_deadline(self):
        pstnxsip = importlib.import_module("pstnxsip")
        stop_call = Mock()
        with patch.multiple(
            pstnxsip,
            cross_connected=True,
            session_timer=110,
            ip_phone=SimpleNamespace(state=common.PS_CONNECTED),
            line=SimpleNamespace(state=common.PS_CONNECTED),
            stop_cross_conn=stop_call,
        ):
            with patch.object(pstnxsip.time, "monotonic", return_value=111):
                pstnxsip.main_handler()

        stop_call.assert_called_once()

    def test_bridge_teardown_reason_identifies_session_sip_and_line_state(self):
        pstnxsip = importlib.import_module("pstnxsip")
        cases = (
            ("session", common.PS_CONNECTED, common.PS_CONNECTED, None, 110, 111,
             "maximum session duration reached"),
            ("sip-idle", common.PS_IDLE, common.PS_CONNECTED, None, 0, 111,
             "SIP dialog entered idle state"),
            ("line-with-dle", common.PS_CONNECTED, common.PS_HANGINGUP, line.DCE_BUSY_TONE, 0, 111,
             f"analogue line left connected state: state={common.PS_HANGINGUP}, DLE status={line.DCE_BUSY_TONE}"),
            ("line-without-dle", common.PS_CONNECTED, common.PS_HANGINGUP, None, 0, 111,
             f"analogue line left connected state: state={common.PS_HANGINGUP}, DLE status=absent"),
        )
        for name, sip_state, line_state, line_status, deadline, now, expected_reason in cases:
            with self.subTest(name=name):
                stop_call = Mock()
                with patch.multiple(
                    pstnxsip,
                    cross_connected=True,
                    session_timer=deadline,
                    ip_phone=SimpleNamespace(state=sip_state),
                    line=SimpleNamespace(state=line_state, status=line_status),
                    stop_cross_conn=stop_call,
                ), patch.object(pstnxsip.time, "monotonic", return_value=now):
                    pstnxsip.main_handler()

                stop_call.assert_called_once_with(expected_reason)


class AnalogueLineTests(unittest.TestCase):
    def test_multiple_analogue_dtmf_events_are_queued(self):
        modem_line = make_line(common.PS_CONNECTED)
        events = bytes((
            line.DLE_CHAR, ord("1"), line.DLE_CHAR, ord("0"),
            line.DLE_CHAR, ord("0"), line.DLE_CHAR, ord("8"),
            line.DLE_CHAR, ord("6"),
        ))
        modem_line.modem.in_waiting = len(events)
        modem_line.modem.read.return_value = events

        modem_line.read_audio()

        self.assertEqual("".join(modem_line.read_dtmf() for _ in range(5)), "10086")
        self.assertEqual(modem_line.read_dtmf(), "")

    def test_ts466c_dle_dial_tone_inside_audio_does_not_end_call_or_corrupt_pcm(self):
        modem_line = make_line(common.PS_CONNECTED)
        modem_line.modem.in_waiting = 8
        modem_line.modem.read.return_value = bytes((
            line.DLE_CHAR, line.DCE_DIAL_TONE,
            0x80, 0x81, line.DLE_CHAR, line.DLE_CHAR, 0x7F,
        ))

        with patch.object(common, "RD02_D400_F10574_CID_FIX", True), patch.object(common, "debug") as debug:
            pcm = modem_line.read_audio()

        self.assertEqual(modem_line.state, common.PS_CONNECTED)
        self.assertIsNone(modem_line.status)
        self.assertEqual(pcm, bytes((0x80, 0x81, line.DLE_CHAR, 0x7F)))
        debug.assert_called_once()

    def test_split_ts466c_dle_dial_tone_event_preserves_voice_state(self):
        modem_line = make_line(common.PS_CONNECTED)
        with patch.object(common, "RD02_D400_F10574_CID_FIX", True), patch.object(common, "debug"):
            modem_line.modem.in_waiting = 1
            modem_line.modem.read.return_value = bytes((line.DLE_CHAR,))
            self.assertIsNone(modem_line.read_audio())
            self.assertTrue(modem_line.dle_pending)
            self.assertEqual(modem_line.state, common.PS_CONNECTED)

            modem_line.modem.in_waiting = 3
            modem_line.modem.read.return_value = bytes((line.DCE_DIAL_TONE, 0x88, 0x90))
            self.assertEqual(modem_line.read_audio(), bytes((0x88, 0x90)))

        self.assertFalse(modem_line.dle_pending)
        self.assertEqual(modem_line.state, common.PS_CONNECTED)
        self.assertIsNone(modem_line.status)

    def test_ts466c_dial_tone_does_not_make_bridge_drop_audio(self):
        bridge = importlib.import_module("pstnxsip")
        modem_line = make_line(common.PS_CONNECTED)
        modem_line.echo_cancel = 0
        modem_line.modem.in_waiting = 6
        modem_line.modem.read.return_value = bytes((
            line.DLE_CHAR, line.DCE_DIAL_TONE, 0x80, 0x81, 0x82, 0x83,
        ))
        sip = SimpleNamespace(
            state=common.PS_CONNECTED,
            read_audio=Mock(return_value=None),
            write_audio=Mock(),
            read_dtmf=Mock(return_value=""),
            send_dtmf=Mock(),
        )
        stop = Mock()

        with patch.object(common, "RD02_D400_F10574_CID_FIX", True), patch.object(common, "PCM_RX_DIAGNOSTICS", False), patch.object(
            common, "RECORDING_ENABLED", False
        ), patch.multiple(
            bridge,
            cross_connected=True,
            session_timer=0,
            line=modem_line,
            ip_phone=sip,
            stop_cross_conn=stop,
        ):
            bridge.main_handler()

        stop.assert_not_called()
        sip.write_audio.assert_called_once_with(bytes((0x80, 0x81, 0x82, 0x83)))
        self.assertEqual(modem_line.state, common.PS_CONNECTED)

    def test_busy_silence_and_voice_etx_events_keep_hangup_semantics(self):
        for event in (line.DCE_BUSY_TONE, line.DCE_SILENCE_DETECTED, line.DCE_END_VOICE_DATA_TX):
            with self.subTest(event=event):
                modem_line = make_line(common.PS_CONNECTED)
                modem_line.modem.in_waiting = 2
                modem_line.modem.read.return_value = bytes((line.DLE_CHAR, event))

                with patch.object(common, "RD02_D400_F10574_CID_FIX", True):
                    self.assertIsNone(modem_line.read_audio())

                self.assertEqual(modem_line.state, common.PS_HANGINGUP)
                self.assertEqual(modem_line.status, event)

    def test_non_ts466c_dial_tone_keeps_existing_hangup_behavior(self):
        modem_line = make_line(common.PS_CONNECTED)
        modem_line.modem.in_waiting = 2
        modem_line.modem.read.return_value = bytes((line.DLE_CHAR, line.DCE_DIAL_TONE))

        with patch.object(common, "RD02_D400_F10574_CID_FIX", False):
            self.assertIsNone(modem_line.read_audio())

        self.assertEqual(modem_line.state, common.PS_HANGINGUP)
        self.assertEqual(modem_line.status, line.DCE_DIAL_TONE)

    def test_ts466c_dial_tone_state_does_not_leak_into_next_voice_call(self):
        modem_line = make_line(common.PS_CONNECTED)
        modem_line.modem = ScriptedModem()
        modem_line.modem.pending.extend(bytes((line.DLE_CHAR, line.DCE_DIAL_TONE)))

        with patch.object(common, "RD02_D400_F10574_CID_FIX", True):
            self.assertIsNone(modem_line.read_audio())
            self.assertEqual(modem_line.state, common.PS_CONNECTED)
            self.assertIsNone(modem_line.status)
            self.assertTrue(modem_line.stop_voice_mode())
            self.assertEqual(modem_line.state, common.PS_IDLE)
            self.assertTrue(modem_line.start_voice_mode())

        self.assertEqual(modem_line.state, common.PS_CONNECTED)
        self.assertIsNone(modem_line.status)
        self.assertFalse(modem_line.dle_pending)


class VoltageDiagnosticTests(unittest.TestCase):
    def enable_diagnostic(self):
        return patch.multiple(
            common,
            LINE_VOLTAGE_DIAGNOSTIC=True,
            RD02_D400_F10574_CID_FIX=True,
        )

    def finish_probe(self, modem_line, response):
        modem_line.voltage_probe_pending = True
        modem_line.voltage_probe_deadline = 100.0
        modem_line.voltage_probe_value = None
        modem_line.voltage_probe_ring_generation = modem_line.ring_generation
        modem_line._consume_line_events(response + b"\r\nOK\r\n")

    def confirm_release(self, modem_line):
        with patch.object(line.time, "monotonic", return_value=10.0):
            self.finish_probe(modem_line, b"49.21")
            self.finish_probe(modem_line, b"49.68")
        with patch.object(line.time, "monotonic", return_value=11.0):
            self.finish_probe(modem_line, b"49.68")

    def test_diagnostic_is_disabled_by_default_and_only_writes_during_ringing(self):
        modem_line = make_line(common.PS_IDLE)
        modem_line.handler()
        modem_line.modem.write.assert_not_called()

        with self.enable_diagnostic(), patch.object(line.time, "monotonic", return_value=10):
            modem_line.handler()
            modem_line.modem.write.assert_not_called()

            modem_line.state = common.PS_RINGING
            modem_line.handler()
            self.assertEqual(modem_line.modem.write.call_args.args[0], line.READ_LINE_VOLTAGE)
            self.assertTrue(modem_line.voltage_probe_pending)
            self.assertEqual(modem_line.state, common.PS_RINGING)

            modem_line.state = common.PS_CONNECTED
            modem_line.voltage_probe_pending = False
            modem_line.modem.write.reset_mock()
            modem_line.handler()
            modem_line.modem.write.assert_not_called()

    def test_unsuppressed_idle_never_starts_voltage_transaction(self):
        modem_line = make_line(common.PS_IDLE)
        with self.enable_diagnostic(), patch.object(line.time, "monotonic", return_value=100):
            for _ in range(5):
                modem_line.handler()

        modem_line.modem.write.assert_not_called()
        self.assertFalse(modem_line.voltage_probe_pending)

    def test_voltage_response_is_associated_and_preserves_ring_and_caller_id(self):
        modem_line = make_line(common.PS_IDLE)
        with self.enable_diagnostic(), patch.object(line.common, "error") as log:
            modem_line._consume_line_events(b"RING\r\n")
            modem_line.voltage_probe_pending = True
            modem_line.voltage_probe_ring_generation = modem_line.ring_generation
            modem_line._consume_line_events(
                b"NMBR = +8613800138000\r\n49.21\r\nOK\r\n"
            )

            self.assertEqual(modem_line.state, common.PS_RINGING)
            self.assertEqual(modem_line.ring_counter, 1)
            self.assertEqual(modem_line.read_caller_id(), "+8613800138000")
            self.assertEqual(modem_line.voltage_idle_sample_count, 0)
            self.assertFalse(modem_line.voltage_probe_pending)
            self.assertTrue(modem_line.voltage_samples)
            self.assertNotIn("13800138000", " ".join(str(call.args) for call in log.call_args_list))

    def test_initial_idle_sample_during_ring_does_not_release_call(self):
        modem_line = make_line(common.PS_RINGING)
        modem_line.ring_counter = 1
        modem_line.ring_generation = 1
        modem_line.caller_id = "5550100"
        with self.enable_diagnostic(), patch.object(line.common, "error"):
            self.finish_probe(modem_line, b"49.68")
            self.assertEqual(modem_line.state, common.PS_RINGING)
            self.assertFalse(modem_line.ring_suppressed)
            self.assertEqual(modem_line.read_caller_id(), "5550100")
            self.assertEqual(modem_line.voltage_idle_sample_count, 1)

    def test_release_requires_call_level_and_separated_idle_samples(self):
        modem_line = make_line(common.PS_RINGING)
        with self.enable_diagnostic(), patch.object(line.common, "error"):
            with patch.object(line.time, "monotonic", return_value=10):
                self.finish_probe(modem_line, b"49.68")
                self.finish_probe(modem_line, b"49.21")
                self.finish_probe(modem_line, b"49.68")
            with patch.object(line.time, "monotonic", return_value=10.2):
                self.finish_probe(modem_line, b"49.68")
            self.assertEqual(modem_line.state, common.PS_RINGING)
            with patch.object(line.time, "monotonic", return_value=11):
                self.finish_probe(modem_line, b"1.40")
                self.finish_probe(modem_line, b"49.68")
            self.assertEqual(modem_line.state, common.PS_RINGING)
            with patch.object(line.time, "monotonic", return_value=12):
                self.finish_probe(modem_line, b"49.68")
            self.assertEqual(modem_line.state, common.PS_IDLE)

    def test_unobserved_short_call_requires_sustained_idle(self):
        modem_line = make_line(common.PS_RINGING)
        with self.enable_diagnostic(), patch.object(line.common, "error"):
            with patch.object(line.time, "monotonic", return_value=10):
                self.finish_probe(modem_line, b"49.68")
            with patch.object(line.time, "monotonic", return_value=20):
                self.finish_probe(modem_line, b"49.68")
            self.assertEqual(modem_line.state, common.PS_RINGING)
            with patch.object(line.time, "monotonic", return_value=55):
                self.finish_probe(modem_line, b"49.68")
            self.assertEqual(modem_line.state, common.PS_IDLE)

    def test_current_idle_sample_can_create_unknown_invite_then_cancel(self):
        pstnxsip = importlib.import_module("pstnxsip")
        modem_line = make_line(common.PS_RINGING)
        modem_line.ring_counter = 1
        modem_line.ring_generation = 1
        modem_line.caller_id = ""
        modem_line.stop_voice_mode = Mock()
        phone = make_phone()
        phone.request_port = Mock(return_value=22000)
        phone.active = True

        with self.enable_diagnostic(), patch.object(line.common, "error"), patch.multiple(
            pstnxsip,
            line=modem_line,
            ip_phone=phone,
            call_from=None,
            cross_connected=False,
            pstn_call_pending=True,
            cid_wait_timer=5,
            resp_timer=0,
            dial_timer=0,
            session_timer=0,
            bridge_wait_timer=0.0,
            line_number="",
            ip_number="",
            queued_dial_number="",
            play_started=False,
        ):
            with patch.object(pstnxsip.time, "monotonic", return_value=10), patch.object(
                pstnxsip.time, "time", return_value=10
            ):
                pstnxsip.main_handler()  # CID deadline expires before any CID.

            self.assertEqual(phone.state, common.PS_DIALING)
            invite = phone.sip_send.call_args.args[0]
            self.assertTrue(invite.startswith(b"INVITE "))
            self.assertIn(b'"Unknown"', invite)

            # Model a late caller-ID URC arriving during a ring cadence gap;
            # then complete a valid current-generation idle-voltage query.
            modem_line._consume_line_events(b"NMBR = 5550100\r\n")
            self.assertEqual(modem_line.read_caller_id(), "5550100")
            self.confirm_release(modem_line)
            self.assertEqual(modem_line.state, common.PS_IDLE)
            self.assertEqual(modem_line.read_caller_id(), "")

            pstnxsip.main_handler()

        packets = [call.args[0] for call in phone.sip_send.call_args_list]
        self.assertTrue(any(packet.startswith(b"INVITE ") and b'"Unknown"' in packet for packet in packets))
        self.assertTrue(any(packet.startswith(b"CANCEL ") for packet in packets))
        self.assertEqual(phone.state, common.PS_CANCELING)

    def test_voltage_thresholds_include_exact_edges_and_reject_adjacent_values(self):
        with self.enable_diagnostic(), patch.object(line.common, "error") as log:
            for value in (b"49.53", b"49.83"):
                with self.subTest(value=value):
                    modem_line = make_line(common.PS_RINGING)
                    log.reset_mock()
                    self.finish_probe(modem_line, value)
                    self.assertEqual(modem_line.state, common.PS_RINGING)
                    self.assertEqual(modem_line.voltage_idle_sample_count, 1)
                    self.assertTrue(any("class=idle" in call.args[0] for call in log.call_args_list))

            for value in (b"49.529", b"49.831"):
                with self.subTest(value=value):
                    modem_line = make_line(common.PS_RINGING)
                    log.reset_mock()
                    self.finish_probe(modem_line, value)
                    self.assertEqual(modem_line.state, common.PS_RINGING)
                    self.assertEqual(modem_line.voltage_idle_sample_count, 0)
                    self.assertTrue(any("class=other" in call.args[0] for call in log.call_args_list))

            for value in (b"49.06", b"49.36"):
                with self.subTest(value=value):
                    modem_line = make_line(common.PS_RINGING)
                    log.reset_mock()
                    self.finish_probe(modem_line, value)
                    self.assertEqual(modem_line.state, common.PS_RINGING)
                    self.assertEqual(modem_line.voltage_idle_sample_count, 0)
                    self.assertIn("class=call", log.call_args.args[0])

    def test_ring_arriving_during_voltage_transaction_discards_sample(self):
        modem_line = make_line(common.PS_RINGING)
        modem_line.ring_generation = 1
        modem_line.ring_counter = 1
        modem_line.voltage_probe_pending = True
        modem_line.voltage_probe_deadline = 100.0
        modem_line.voltage_probe_ring_generation = modem_line.ring_generation

        with self.enable_diagnostic(), patch.object(line.common, "error"):
            modem_line._consume_line_events(b"RING\r\n49.68\r\nOK\r\n")

        self.assertEqual(modem_line.state, common.PS_RINGING)
        self.assertEqual(modem_line.ring_generation, 2)
        self.assertEqual(modem_line.ring_counter, 2)
        self.assertFalse(modem_line.voltage_probe_pending)
        self.assertEqual(modem_line.voltage_idle_sample_count, 0)
        self.assertEqual(modem_line.voltage_samples, [])

    def test_idle_confirmation_wins_race_with_sip_answer_and_hangs_up_sip(self):
        bridge = importlib.import_module("pstnxsip")
        modem_line = make_line(common.PS_RINGING)
        modem_line._consume_line_events(b"RING\r\n")
        sip_phone = SimpleNamespace(state=common.PS_CONNECTED, hangup=Mock())

        with self.enable_diagnostic(), patch.object(line.common, "error"):
            self.confirm_release(modem_line)
            self.assertEqual(modem_line.state, common.PS_IDLE)
            with patch.multiple(
                bridge,
                line=modem_line,
                ip_phone=sip_phone,
                call_from=bridge.FROM_PSTN,
                cross_connected=False,
                resp_timer=100.0,
                bridge_wait_timer=0.0,
                pstn_call_pending=False,
                play_started=False,
                line_number="5550100",
                ip_number="1002",
                session_timer=0.0,
                dial_timer=0.0,
                queued_dial_number="",
            ):
                with patch.object(bridge.time, "monotonic", return_value=10.0):
                    bridge.main_handler()
                self.assertFalse(bridge.cross_connected)
                sip_phone.hangup.assert_called_once()

        sip_phone.hangup.assert_called_once()
        self.assertFalse(bridge.cross_connected)
        self.assertIsNone(bridge.call_from)
        modem_line.modem.write.assert_not_called()

    def test_missing_terminal_blocks_at_commands_and_late_reply_is_discarded(self):
        modem_line = make_line(common.PS_RINGING)
        modem_line.voltage_probe_pending = True
        modem_line.voltage_probe_deadline = 100.0
        modem_line.modem.write.reset_mock()
        with self.enable_diagnostic(), patch.object(line.time, "monotonic", return_value=101.1), patch.object(line.common, "error"):
            modem_line._service_voltage_diagnostic()
            self.assertTrue(modem_line.at_transaction_busy)
            self.assertEqual(modem_line.state, common.PS_INACTIVE)
            self.assertNotEqual(modem_line.state, common.PS_IDLE)
            self.assertFalse(modem_line.dial("13800138000"))
            self.assertFalse(modem_line.start_voice_mode())
            modem_line.modem.write.assert_not_called()

            with patch.object(line.time, "monotonic", return_value=105.0):
                modem_line._consume_line_events(b"49.68\r\nOK\r\n")

            self.assertTrue(modem_line.at_transaction_busy)
            self.assertEqual(modem_line.state, common.PS_INACTIVE)
            self.assertEqual(modem_line.voltage_idle_sample_count, 0)
            self.assertEqual(modem_line.voltage_samples, [])

    def test_at_trv_error_marks_line_fault_for_recovery(self):
        modem_line = make_line(common.PS_RINGING)
        modem_line.voltage_probe_pending = True
        modem_line.voltage_probe_ring_generation = modem_line.ring_generation
        with self.enable_diagnostic(), patch.object(line.common, "error"):
            modem_line._consume_line_events(b"ERROR\r\n")

        self.assertEqual(modem_line.state, common.PS_INACTIVE)
        self.assertTrue(modem_line.voltage_probe_fault)
        self.assertTrue(modem_line.at_transaction_busy)

    def test_ok_without_voltage_value_does_not_release_ring_or_count_idle(self):
        modem_line = make_line(common.PS_RINGING)
        modem_line.voltage_probe_pending = True
        modem_line.voltage_probe_ring_generation = modem_line.ring_generation
        modem_line.voltage_idle_sample_count = 1
        with self.enable_diagnostic(), patch.object(line.time, "monotonic", return_value=10), patch.object(
            line.common, "error"
        ):
            modem_line._consume_line_events(b"OK\r\n")

        self.assertEqual(modem_line.state, common.PS_RINGING)
        self.assertEqual(modem_line.voltage_idle_sample_count, 0)
        self.assertEqual(modem_line.voltage_samples, [])
        self.assertFalse(modem_line.voltage_probe_pending)
        self.assertFalse(modem_line.voltage_probe_fault)

    def test_read_oserror_does_not_skip_pending_transaction_timeout(self):
        modem_line = make_line(common.PS_RINGING)
        modem_line.voltage_probe_pending = True
        modem_line.voltage_probe_deadline = 10
        modem_line.modem.in_waiting = 1
        modem_line.modem.read.side_effect = OSError("mock serial read failure")
        with self.enable_diagnostic(), patch.object(line.time, "monotonic", return_value=11), patch.object(
            line.common, "error"
        ):
            modem_line.handler()

        self.assertEqual(modem_line.state, common.PS_INACTIVE)
        self.assertTrue(modem_line.at_transaction_busy)
        modem_line.modem.write.assert_not_called()

    def test_usb_poll_hangup_closes_serial_and_marks_line_inactive(self):
        modem_line = make_line(common.PS_CONNECTED)
        modem_line.modem.is_open = True
        modem_line.modem.fileno.return_value = 12
        poller = Mock()
        poller.poll.side_effect = [[], [(12, 16)]]
        with patch.object(line.select, 'poll', return_value=poller, create=True), \
                patch.object(line.select, 'POLLHUP', 16, create=True), \
                patch.object(line.select, 'POLLERR', 8, create=True), \
                patch.object(line.select, 'POLLNVAL', 32, create=True), \
                patch.object(line.common, 'error'):
            self.assertFalse(modem_line.release_disconnected_port())
            modem_line.modem.close.assert_not_called()
            self.assertTrue(modem_line.release_disconnected_port())
        modem_line.modem.close.assert_called_once()
        self.assertEqual(modem_line.state, common.PS_INACTIVE)

    def test_serial_poll_io_error_rechecks_without_closing_live_call(self):
        for reports, persists in (([[(12, 8)], []], False), ([[(12, 8)]] * 3, True)):
            with self.subTest(persists=persists):
                modem_line = make_line(common.PS_CONNECTED)
                modem_line.modem.is_open = True
                modem_line.modem.fileno.return_value = 12
                poller = Mock()
                poller.poll.side_effect = reports
                with patch.multiple(line.select, create=True, poll=Mock(return_value=poller),
                                    POLLHUP=16, POLLERR=8, POLLNVAL=32), patch.object(line.time, 'sleep'):
                    if persists:
                        with self.assertRaises(line.SerialLinkFault):
                            modem_line.release_disconnected_port()
                    else:
                        self.assertFalse(modem_line.release_disconnected_port())
                modem_line.modem.close.assert_not_called()
                self.assertEqual(modem_line.state, common.PS_CONNECTED)

    def test_idle_read_failure_counter_resets_after_successful_read(self):
        modem_line = make_line(common.PS_IDLE)
        modem_line.modem.in_waiting = 1
        modem_line.modem.read.side_effect = [OSError(), b'', OSError(), OSError(), OSError()]
        with patch.object(line.common, 'error'):
            for _ in range(4):
                modem_line.handler()
            with self.assertRaises(line.SerialLinkFault):
                modem_line.handler()
        modem_line.modem.close.assert_not_called()

    def test_long_ring_gap_in_voltage_mode_keeps_caller_id(self):
        modem_line = make_line(common.PS_RINGING)
        modem_line.caller_id = "5550100"
        modem_line.ring_counter = 1
        modem_line.ring_timer = 100
        with self.enable_diagnostic(), patch.object(line.time, "time", return_value=200):
            modem_line._consume_line_events(b"RING\r\n")

        self.assertEqual(modem_line.state, common.PS_RINGING)
        self.assertEqual(modem_line.caller_id, "5550100")
        self.assertEqual(modem_line.ring_counter, 2)

    def test_fourth_fast_poll_timeout_fails_closed_after_three_valid_transactions(self):
        modem_line = make_line(common.PS_RINGING)
        modem_line.modem.write.reset_mock()
        with self.enable_diagnostic(), patch.object(common, "LINE_VOLTAGE_POLL_INTERVAL", 0.3), patch.object(
            common, "LINE_VOLTAGE_RESPONSE_TIMEOUT", 1.0
        ), patch.object(line.common, "error"):
            for sample_time in (0.0, 0.3, 0.6):
                with patch.object(line.time, "monotonic", return_value=sample_time):
                    modem_line._service_voltage_diagnostic()
                    self.assertTrue(modem_line.voltage_probe_pending)
                    modem_line._consume_line_events(b"49.21\r\nOK\r\n")
                    self.assertFalse(modem_line.voltage_probe_pending)
                self.assertEqual(modem_line.state, common.PS_RINGING)

            with patch.object(line.time, "monotonic", return_value=0.9):
                modem_line._service_voltage_diagnostic()
                self.assertTrue(modem_line.voltage_probe_pending)
            with patch.object(line.time, "monotonic", return_value=1.91):
                modem_line._service_voltage_diagnostic()

            self.assertTrue(modem_line.at_transaction_busy)
            self.assertEqual(modem_line.state, common.PS_INACTIVE)
            self.assertFalse(modem_line.command(line.LINE_ON_HOOK, line.OK_STR))
            writes_before_late_reply = modem_line.modem.write.call_count
            with patch.object(line.time, "monotonic", return_value=2.0):
                modem_line._consume_line_events(b"49.68\r\nOK\r\n")

            self.assertTrue(modem_line.at_transaction_busy)
            self.assertEqual(modem_line.state, common.PS_INACTIVE)
            self.assertEqual(len(modem_line.voltage_samples), 3)
            self.assertEqual(modem_line.modem.write.call_count, writes_before_late_reply)

    def test_missing_response_never_uses_ring_quiet_timeout_as_hangup(self):
        modem_line = make_line(common.PS_RINGING)
        modem_line.ring_timer = 10
        modem_line.voltage_probe_pending = True
        modem_line.voltage_probe_deadline = 0
        with self.enable_diagnostic(), patch.object(line.time, "time", return_value=100), patch.object(
            line.time, "monotonic", return_value=2
        ), patch.object(line.common, "error"):
            modem_line.handler()

        self.assertEqual(modem_line.state, common.PS_INACTIVE)
        self.assertNotEqual(modem_line.state, common.PS_IDLE)
        self.assertTrue(modem_line.at_transaction_busy)

    def test_pre_ring_voltage_sample_is_discarded_by_ring_generation(self):
        modem_line = make_line(common.PS_IDLE)
        modem_line.voltage_probe_pending = True
        modem_line.voltage_probe_ring_generation = 0
        with self.enable_diagnostic(), patch.object(line.time, "monotonic", return_value=10), patch.object(
            line.common, "error"
        ):
            modem_line._consume_line_events(b"RING\r\n")
            modem_line._consume_line_events(b"49.68\r\nOK\r\n")

        self.assertEqual(modem_line.state, common.PS_RINGING)
        self.assertEqual(modem_line.ring_generation, 1)
        self.assertEqual(modem_line.voltage_idle_sample_count, 0)
        self.assertEqual(modem_line.voltage_samples, [])

    def test_confirmed_idle_voltage_releases_suppression_for_next_call(self):
        modem_line = make_line(common.PS_RINGING)
        modem_line.stop_voice_mode()
        self.assertEqual(modem_line.state, common.PS_IDLE)
        self.assertTrue(modem_line.ring_suppressed)

        with self.enable_diagnostic(), patch.object(line.common, "error"):
            self.confirm_release(modem_line)
            self.assertFalse(modem_line.ring_suppressed)
            modem_line._consume_line_events(b"RING\r\nNMBR = 5550102\r\n")

        self.assertEqual(modem_line.state, common.PS_RINGING)
        self.assertEqual(modem_line.caller_id, "5550102")

    def test_unbridged_answer_is_bounded_and_never_sends_at(self):
        pstnxsip = importlib.import_module("pstnxsip")
        modem_line = SimpleNamespace(state=common.PS_RINGING, at_transaction_busy=True)
        sip_phone = SimpleNamespace(state=common.PS_CONNECTED, hangup=Mock())
        with patch.multiple(
            pstnxsip,
            line=modem_line,
            ip_phone=sip_phone,
            call_from=pstnxsip.FROM_PSTN,
            cross_connected=False,
            resp_timer=100,
            bridge_wait_timer=0.0,
            pstn_call_pending=False,
            play_started=False,
            line_number="5550100",
            ip_number="1002",
            session_timer=0,
            dial_timer=0,
        ):
            with patch.object(pstnxsip.time, "monotonic", return_value=10):
                pstnxsip.main_handler()
            self.assertTrue(sip_phone.hangup.called is False)
            with patch.object(pstnxsip.time, "monotonic", return_value=12):
                pstnxsip.main_handler()

        sip_phone.hangup.assert_called_once()
        self.assertFalse(pstnxsip.cross_connected)
        self.assertIsNone(pstnxsip.call_from)

    def test_voltage_fault_clears_active_sip_without_modem_commands(self):
        pstnxsip = importlib.import_module("pstnxsip")
        modem_line = SimpleNamespace(
            state=common.PS_INACTIVE,
            voltage_probe_fault=True,
            at_transaction_busy=True,
        )
        sip_phone = SimpleNamespace(state=common.PS_CONNECTED, hangup=Mock())
        with patch.multiple(
            pstnxsip,
            line=modem_line,
            ip_phone=sip_phone,
            call_from=pstnxsip.FROM_PSTN,
            cross_connected=False,
            resp_timer=100,
            bridge_wait_timer=20,
            pstn_call_pending=False,
            play_started=False,
            line_number="5550100",
            ip_number="1002",
            session_timer=0,
            dial_timer=0,
        ), patch.object(pstnxsip.common, "error"):
            pstnxsip.main_handler()

        sip_phone.hangup.assert_called_once()
        self.assertIsNone(pstnxsip.call_from)

    def test_start_cross_connection_defers_while_voltage_transaction_is_open(self):
        pstnxsip = importlib.import_module("pstnxsip")
        modem_line = SimpleNamespace(at_transaction_busy=True, start_voice_mode=Mock())
        sip_phone = SimpleNamespace(state=common.PS_CONNECTED, hangup=Mock())
        with patch.multiple(pstnxsip, line=modem_line, ip_phone=sip_phone, cross_connected=False):
            self.assertFalse(pstnxsip.start_cross_conn())
        modem_line.start_voice_mode.assert_not_called()
        sip_phone.hangup.assert_not_called()

    def test_unanswered_call_cleanup_uses_no_voice_at_commands(self):
        for state in (common.PS_RINGING, common.PS_IDLE):
            with self.subTest(state=state):
                modem_line = make_line(state)
                modem_line.command = Mock(return_value=False)
                self.assertTrue(modem_line.stop_voice_mode())
                self.assertEqual(modem_line.state, common.PS_IDLE)
                modem_line.command.assert_not_called()
                modem_line.modem.reset_input_buffer.assert_not_called()

    def test_unanswered_call_does_not_rering_until_analogue_quiet_then_next_call_rings(self):
        modem_line = make_line(common.PS_RINGING)
        modem_line.ring_timer = 107
        modem_line.stop_voice_mode()
        with patch.object(line.time, 'time', return_value=102):
            modem_line._consume_line_events(b'RING\r\n')
            self.assertEqual(modem_line.state, common.PS_IDLE)
            self.assertTrue(modem_line.ring_suppressed)
        with patch.object(line.time, 'time', return_value=103 + line.RING_TIMEOUT):
            modem_line.handler()
            self.assertFalse(modem_line.ring_suppressed)
            modem_line._consume_line_events(b'RING\r\nNMBR = 5550101\r\n')
        self.assertEqual(modem_line.state, common.PS_RINGING)
        self.assertEqual(modem_line.caller_id, '5550101')

    def test_ts466c_ring_gap_longer_than_old_seven_second_limit_survives(self):
        modem_line = make_line(common.PS_IDLE)
        with patch.object(line, 'RING_TIMEOUT', 12), patch.object(common, 'RD02_D400_F10574_CID_FIX', True):
            with patch.object(line.time, 'time', return_value=100):
                modem_line._consume_line_events(b'RING\r\n')
            with patch.object(line.time, 'time', return_value=108):
                modem_line.handler()
                self.assertEqual(modem_line.state, common.PS_RINGING)
                modem_line._consume_line_events(b'RING\r\n')
            with patch.object(line.time, 'time', return_value=116):
                modem_line.handler()
                self.assertEqual(modem_line.state, common.PS_RINGING)

    def test_failed_outbound_dial_still_restores_the_physical_line(self):
        modem_line = make_line()
        modem_line.command = Mock(return_value=False)
        self.assertFalse(modem_line.dial('13800138000'))
        self.assertEqual(modem_line.state, common.PS_DIALING)
        modem_line.command = Mock(return_value=True)
        self.assertTrue(modem_line.stop_voice_mode())
        commands = [call.args[0] for call in modem_line.command.call_args_list]
        self.assertLess(commands.index(line.ENTER_VOICE_MODE), commands.index(line.LINE_ON_HOOK))
        self.assertEqual(modem_line.state, common.PS_IDLE)

    def test_device_start_and_stop_follow_serial_lifecycle(self):
        modem_line = make_line(common.PS_INACTIVE)
        modem_line.modem.is_open = False
        modem_line.modem.open.side_effect = lambda: setattr(modem_line.modem, "is_open", True)
        modem_line.modem.close.side_effect = lambda: setattr(modem_line.modem, "is_open", False)
        modem_line.command = Mock(return_value=True)

        modem_line.start()
        self.assertEqual(modem_line.state, common.PS_IDLE)
        modem_line.modem.open.assert_called_once()
        modem_line.modem.reset_input_buffer.assert_called_once()
        self.assertGreaterEqual(modem_line.command.call_count, 1)

        modem_line.stop()

        self.assertEqual(modem_line.state, common.PS_INACTIVE)
        modem_line.modem.close.assert_called_once()

    def test_failed_device_initialization_does_not_claim_idle(self):
        modem_line = make_line(common.PS_INACTIVE)
        modem_line.modem.is_open = False
        modem_line.command = Mock(return_value=False)

        modem_line.start()

        self.assertNotEqual(modem_line.state, common.PS_IDLE)

    def test_initial_ath_error_does_not_block_start_or_immediate_redial(self):
        modem_line = make_line(common.PS_INACTIVE)
        modem_line.modem = ScriptedModem(reject_first_ath=True)

        self.assertTrue(modem_line.start())
        self.assertEqual(modem_line.state, common.PS_IDLE)
        self.assertTrue(modem_line.modem.rejected_ath)

        self.assertTrue(modem_line.start_voice_mode())
        self.assertEqual(modem_line.state, common.PS_CONNECTED)
        self.assertTrue(modem_line.stop_voice_mode())
        self.assertEqual(modem_line.state, common.PS_IDLE)

        self.assertTrue(modem_line.start_voice_mode())
        self.assertEqual(modem_line.state, common.PS_CONNECTED)

    def test_at_error_prevents_voice_connected_state(self):
        modem_line = make_line()
        modem_line.modem.in_waiting = len(line.ERROR_STR)
        modem_line.modem.read.return_value = line.ERROR_STR

        with patch.object(line.common, "error"), patch.object(
            line.common, "RESPONSE_TIMEOUT", 0.01
        ):
            modem_line.start_voice_mode()

        self.assertNotEqual(
            modem_line.state,
            common.PS_CONNECTED,
            "voice setup must fail closed when the modem rejects setup commands",
        )

    def test_command_retains_error_response_for_fail_closed_decision(self):
        modem_line = make_line()
        modem_line.modem.in_waiting = len(line.ERROR_STR)
        modem_line.modem.read.return_value = line.ERROR_STR

        with patch.object(line.time, "monotonic", side_effect=(0, 0, 6)):
            succeeded = modem_line.command(b"AT+VOICE", line.OK_STR)

        self.assertFalse(succeeded)
        self.assertIn(line.ERROR_STR, modem_line.modem_response)

    def test_split_dle_busy_event_is_preserved_between_reads(self):
        modem_line = make_line(common.PS_CONNECTED)
        first = b"\x80" * (common.RTP_LEN - 1) + b"\x10"
        second = b"b" + b"\x80" * (common.RTP_LEN - 1)
        modem_line.modem.in_waiting = common.RTP_LEN
        modem_line.modem.read.side_effect = [first, second]

        modem_line.read_audio()
        modem_line.read_audio()

        self.assertEqual(modem_line.state, common.PS_HANGINGUP)

    def test_caller_id_arriving_after_first_ring_is_not_discarded(self):
        modem_line = make_line(common.PS_RINGING)
        caller_id = b"NMBR = 5550100\r\n"
        modem_line.modem.in_waiting = len(caller_id)
        modem_line.modem.read.return_value = caller_id
        modem_line.command = Mock(return_value=True)

        modem_line.handler()

        self.assertEqual(modem_line.read_caller_id(), "5550100")

    def test_missing_caller_id_times_out_and_releases_ringing_state(self):
        modem_line = make_line(common.PS_IDLE)
        modem_line.modem.in_waiting = len(line.RING_STR)
        modem_line.modem.read.side_effect = [line.RING_STR, b""]
        modem_line.command = Mock(return_value=False)
        with patch.object(line.time, "sleep"), patch.object(
            line.time, "time", side_effect=[0, 0, line.RING_TIMEOUT + 1]
        ):
            modem_line.handler()
            modem_line.handler()

        self.assertEqual(modem_line.state, common.PS_IDLE)
        self.assertEqual(modem_line.read_caller_id(), "")
        self.assertFalse(modem_line.cid_requested)


class DialPlanTests(unittest.TestCase):
    @staticmethod
    def ts466c_section(name):
        source = (ROOT / "asterisk" / "extensions.ts466c.conf").read_text(encoding="utf-8")
        match = re.search(rf"(?ms)^\[{re.escape(name)}\]\s*$(.*?)(?=^\[|\Z)", source)
        if match is None:
            raise AssertionError(f"Missing [{name}] dialplan context")
        return match.group(1)

    def test_domestic_mobile_and_existing_dial_forms_are_accepted(self):
        validate = common.validate_outbound_number
        for number in ("13800138000", "05552345678", "*12"):
            with self.subTest(number=number):
                self.assertTrue(validate(number))

    def test_carrier_codes_and_domestic_fixed_lines_are_accepted(self):
        validate = common.validate_outbound_number
        for number in (
            "10000", "10010", "10086", "01012345678", "075512345678",
            "2345678", "87654321", "+8613800138000",
        ):
            with self.subTest(number=number):
                self.assertTrue(validate(number))
        for number in ("10087", "010123456", "0755123456789", "123456", "123456789"):
            with self.subTest(number=number):
                self.assertFalse(validate(number))

    def test_ambiguous_numbers_wait_for_terminator(self):
        self.assertTrue(common.should_autodial_outbound_number("13800138000"))
        self.assertTrue(common.should_autodial_outbound_number("*12"))
        for number in ("10086", "01012345678", "2345678"):
            with self.subTest(number=number):
                self.assertFalse(common.should_autodial_outbound_number(number))

    def test_malformed_or_unapproved_numbers_are_rejected(self):
        validate = common.validate_outbound_number
        for number in ("", "1380013800", "138001380000", "19912345678x", "00"):
            with self.subTest(number=number):
                self.assertFalse(validate(number))

    def test_asterisk_strips_country_prefix_before_gateway_dtmf_routing(self):
        validate = common.validate_outbound_number
        international = "+8613800138000"
        # asterisk/extensions.conf matches _+861XXXXXXXXXX and uses ${EXTEN:3}
        gateway_digits = international[3:]
        self.assertEqual(gateway_digits, "13800138000")
        self.assertTrue(validate(gateway_digits))
        self.assertFalse(validate(international[3:-1]))
        self.assertFalse(validate(international[3:] + "0"))

    def test_ts466c_routes_variable_length_and_carrier_calls_with_terminator(self):
        dialplan = (ROOT / "asterisk" / "extensions.ts466c.conf").read_text(encoding="utf-8")
        for code in ("10000", "10010", "10086"):
            self.assertIn(f"exten => {code},1,Gosub(pstn-out-common,s,1(${{EXTEN}},#))", dialplan)
        for pattern in ("_0XXXXXXXXX", "_0XXXXXXXXXX", "_0XXXXXXXXXXX", "_NXXXXXX", "_NXXXXXXX"):
            self.assertIn(f"exten => {pattern},1,Gosub(pstn-out-common,s,1(${{EXTEN}},#))", dialplan)
        self.assertIn("Dial(PJSIP/8001,30,D(w${ARG1}${ARG2}))", dialplan)

    def test_ts466c_emergency_rollback_removes_denoise_and_preserves_route_guards(self):
        incoming = self.ts466c_section("from-fxo")
        self.assertIn("Dial(PJSIP/1002,85)", incoming)
        self.assertNotIn("DENOISE", incoming)
        self.assertNotIn("fxo-noise", incoming)

        for context, dtmf_expr in (
            ("pstn-out", "D(w${EXTEN})"),
            ("pstn-out-common", "D(w${ARG1}${ARG2})"),
        ):
            with self.subTest(context=context):
                section = self.ts466c_section(context)
                self.assertIn('CHANNEL(endpoint)}" = "1002"', section)
                self.assertLess(section.index("GotoIf("), section.index("Dial(PJSIP/8001"))
                self.assertIn(dtmf_expr, section)
                self.assertIn("denied),Hangup(21)", section)
                self.assertNotIn("DENOISE", section)

        dialplan = (ROOT / "asterisk" / "extensions.ts466c.conf").read_text(encoding="utf-8")
        self.assertNotIn("DENOISE", dialplan)
        self.assertNotIn("fxo-noise", dialplan)

    def test_legacy_asterisk_route_terminates_variable_length_collection(self):
        dialplan = (ROOT / "asterisk" / "extensions.conf").read_text(encoding="utf-8")
        self.assertIn("exten = 10086,1,Goto(Outbound-Dial-Terminated,${EXTEN},1)", dialplan)
        self.assertIn("exten = _0XXXXXXXXX,1,Goto(Outbound-Dial-Terminated,${EXTEN},1)", dialplan)
        self.assertIn("Dial(SIP/1001${INTERNAL_DIAL_OPT},D(${EXTEN}#))", dialplan)


class RtpTests(unittest.TestCase):
    @staticmethod
    def packet(payload_type=0, payload=b"\x80" * 160, *, marker=False,
               extension=b"", padding=0, csrcs=()):
        first = 0x80 | len(csrcs)
        body = b"".join(csrcs)
        if extension:
            first |= 0x10
            body += struct.pack("!HH", 0xBEDE, len(extension) // 4) + extension
        if padding:
            first |= 0x20
            payload += b"\x00" * (padding - 1) + bytes([padding])
        second = (0x80 if marker else 0) | payload_type
        header = struct.pack("!BBHII", first, second, 7, 160, 9)
        return header + body + payload

    def test_extension_csrc_and_padding_are_removed_before_audio(self):
        parse = ip_phone.parse_rtp_packet
        extension = b"\xBE\xDE\x00\x00"
        packet = self.packet(
            payload_type=8,
            payload=b"\x55" * 80,
            marker=True,
            extension=extension,
            csrcs=(b"\x00\x00\x00\x01",),
            padding=4,
        )

        parsed = parse(packet)

        self.assertEqual(parsed, (8, True, b"\x55" * 80))

    def test_short_and_invalid_packets_are_rejected_without_exception(self):
        parse = ip_phone.parse_rtp_packet
        invalid_extension = b"\x90\x00" + b"\x00" * 10 + b"\xBE\xDE\x00\x20"
        invalid_padding = b"\xA0\x00" + b"\x00" * 10 + b"\x00"
        for packet in (
            b"",
            b"\x80",
            b"\x80\x00" + b"\x00" * 8,
            b"\x00" * 12,
            invalid_extension,
            invalid_padding,
        ):
            with self.subTest(packet=packet):
                self.assertIsNone(parse(packet))

    def test_sdp_codec_negotiation_selects_a_codec_offered_by_peer(self):
        phone = make_phone()
        phone.msg = sip_invite_ok("codec-call")
        phone.msg.body["m"]["methods"] = ["8", "101"]

        phone.create_rtp_clients = ip_phone.IPPhone.create_rtp_clients.__get__(
            phone, ip_phone.IPPhone
        )
        self.assertTrue(phone.create_rtp_clients())

        self.assertEqual(phone.rtp_audio_payload, ip_phone.PCMA)

    def test_codec_answer_is_used_for_the_actual_rtp_audio_payload(self):
        phone = make_phone()
        phone.msg = sip_invite_ok("codec-wire")
        phone.msg.body["m"]["methods"] = ["8", "101"]
        phone.create_rtp_clients = ip_phone.IPPhone.create_rtp_clients.__get__(
            phone, ip_phone.IPPhone
        )
        self.assertTrue(phone.create_rtp_clients())
        phone.rtp_active = True
        phone.rtp_remote_ip = "127.0.0.1"
        phone.rtp_remote_port = 12000
        phone.rtp_outSequence = 1
        phone.rtp_outTimestamp = 1
        phone.rtp_outSSRC = 1
        phone.rtp_sckt = Mock()

        phone.write_audio(b"\x80" * 160)

        payload = phone.rtp_sckt.sendto.call_args.args[0]
        self.assertEqual(payload[1] & 0x7F, ip_phone.PCMA)

    def test_unsigned_pcm_uses_golden_g711_codewords_without_dc_offset(self):
        # Conexant +VSM=1 supplies unsigned PCM: 0x80 is silence, 0x00 is
        # full negative and 0xFF is full positive. These fixed G.711 vectors
        # catch a missing or doubled unsigned/signed bias independently of
        # the production conversion call.
        source = bytes((0x00, 0x40, 0x7F, 0x80, 0x81, 0xC0, 0xFF))
        vectors = (
            ('PCMU', ip_phone.PCMU, bytes((0x00, 0x0F, 0x67, 0xFF, 0xE7, 0x8F, 0x80))),
            ('PCMA', ip_phone.PCMA, bytes((0x2A, 0x3A, 0x5A, 0xD5, 0xC5, 0xA5, 0xAA))),
        )
        for codec, payload_type, expected in vectors:
            with self.subTest(codec=codec):
                phone = make_phone()
                phone.rtp_active = True
                phone.rtp_audio_payload = payload_type
                phone.rtp_audio_codec = codec
                phone.rtp_remote_ip = '127.0.0.1'
                phone.rtp_remote_port = 12000
                phone.rtp_outSequence = 1
                phone.rtp_outTimestamp = 0
                phone.rtp_outSSRC = 23
                phone.rtp_sckt = Mock()

                phone.write_audio(source)

                packet = phone.rtp_sckt.sendto.call_args.args[0]
                self.assertEqual(packet[12:], expected)

    def test_g711_receive_vectors_return_unsigned_pcm_with_silence_at_128(self):
        vectors = (
            # The μ-law codeword for digital silence is 0xFF.
            ('PCMU', ip_phone.PCMU, bytes((0xFF, 0x00, 0x7F)), bytes((0x80, 0x02, 0x80))),
            # The A-law codeword for digital silence is 0xD5.
            ('PCMA', ip_phone.PCMA, bytes((0xD5, 0x55, 0x2A)), bytes((0x80, 0x7F, 0x02))),
        )
        for codec, payload_type, encoded, expected_pcm in vectors:
            with self.subTest(codec=codec):
                phone = make_phone()
                phone.rtp_active = True
                phone.rtp_audio_payload = payload_type
                phone.rtp_audio_codec = codec
                phone.rtp_event_payload = None
                phone.rtp_sckt = Mock()
                phone.rtp_sckt.recv.return_value = self.packet(
                    payload_type=payload_type, payload=encoded
                )

                with patch.object(ip_phone.select, 'select', return_value=([phone.rtp_sckt], [], [])):
                    decoded = phone.read_audio()

                self.assertEqual(decoded, expected_pcm)

    def test_consecutive_inbound_rtp_audio_frames_are_each_returned_in_order(self):
        phone = make_phone()
        phone.rtp_active = True
        phone.rtp_audio_payload = ip_phone.PCMU
        phone.rtp_audio_codec = "PCMU"
        phone.rtp_event_payload = 101
        phone.rtp_sckt = Mock()
        first = self.packet(payload_type=ip_phone.PCMU, payload=b"\xff" * 160)
        second = self.packet(payload_type=ip_phone.PCMU, payload=b"\x00" * 80)
        phone.rtp_sckt.recv.side_effect = [first, second]

        with patch.object(ip_phone.select, "select", return_value=([phone.rtp_sckt], [], [])) as select_ready:
            audio_frames = [phone.read_audio(), phone.read_audio()]

        self.assertEqual(audio_frames, [b"\x80" * 160, b"\x02" * 80])
        self.assertEqual(phone.rtp_sckt.recv.call_count, 2)
        self.assertEqual(select_ready.call_count, 2)

    def test_write_audio_splits_large_input_with_short_tail_and_wraps_rtp_counters(self):
        phone = make_phone()
        phone.rtp_active = True
        phone.rtp_audio_payload = ip_phone.PCMU
        phone.rtp_audio_codec = 'PCMU'
        phone.rtp_remote_ip = '127.0.0.1'
        phone.rtp_remote_port = 12000
        phone.rtp_outSequence = 0xFFFC
        phone.rtp_outTimestamp = 0xFFFFFF00
        phone.rtp_outSSRC = 17
        phone.rtp_sckt = Mock()
        source = bytes((index * 31 + 7) & 0xFF for index in range(1501))

        phone.write_audio(source)

        packets = [call.args[0] for call in phone.rtp_sckt.sendto.call_args_list]
        parsed = [ip_phone.parse_rtp_packet(packet) for packet in packets]
        self.assertEqual([len(item[2]) for item in parsed], [160] * 9 + [61])
        self.assertEqual([item[0] for item in parsed], [ip_phone.PCMU] * 10)
        self.assertEqual(
            [int.from_bytes(packet[2:4], 'big') for packet in packets],
            [0xFFFC, 0xFFFD, 0xFFFE, 0xFFFF, 0, 1, 2, 3, 4, 5],
        )
        expected_timestamps = []
        timestamp = 0xFFFFFF00
        for _, _, chunk in parsed:
            # Packet start timestamps move by source PCM samples, independent
            # of G.711's one-byte-per-sample encoded payload size.
            expected_timestamps.append(timestamp)
            timestamp = (timestamp + len(chunk)) & 0xFFFFFFFF
        self.assertEqual(
            [int.from_bytes(packet[4:8], 'big') for packet in packets],
            expected_timestamps,
        )
        self.assertEqual(phone.rtp_outSequence, 6)
        self.assertEqual(phone.rtp_outTimestamp, (0xFFFFFF00 + len(source)) & 0xFFFFFFFF)

    def test_write_audio_pcma_and_pcmu_preserve_g711_conversion_per_chunk(self):
        source = bytes((index * 73 + 29) & 0xFF for index in range(337))
        audioop = ip_phone.audioop
        for codec, payload_type, encode, decode in (
            ('PCMU', ip_phone.PCMU, audioop.lin2ulaw, audioop.ulaw2lin),
            ('PCMA', ip_phone.PCMA, audioop.lin2alaw, audioop.alaw2lin),
        ):
            with self.subTest(codec=codec):
                phone = make_phone()
                phone.rtp_active = True
                phone.rtp_audio_payload = payload_type
                phone.rtp_audio_codec = codec
                phone.rtp_remote_ip = '127.0.0.1'
                phone.rtp_remote_port = 12000
                phone.rtp_outSequence = 10
                phone.rtp_outTimestamp = 1000
                phone.rtp_outSSRC = 23
                phone.rtp_sckt = Mock()

                phone.write_audio(source)

                packets = [call.args[0] for call in phone.rtp_sckt.sendto.call_args_list]
                chunks = [source[:160], source[160:320], source[320:]]
                self.assertEqual([len(packet[12:]) for packet in packets], [160, 160, 17])
                self.assertEqual([packet[1] & 0x7F for packet in packets], [payload_type] * 3)
                expected_encoded = b''.join(
                    encode(audioop.bias(chunk, 1, -128), 1) for chunk in chunks
                )
                actual_encoded = b''.join(packet[12:] for packet in packets)
                self.assertEqual(actual_encoded, expected_encoded)
                expected_decoded = b''.join(
                    audioop.bias(decode(piece, 1), 1, 128)
                    for piece in (encode(audioop.bias(chunk, 1, -128), 1) for chunk in chunks)
                )
                actual_decoded = b''.join(
                    audioop.bias(decode(packet[12:], 1), 1, 128) for packet in packets
                )
                self.assertEqual(actual_decoded, expected_decoded)

    def test_rtp_send_short_datagram_fails_without_committing_unsent_chunk(self):
        phone = make_phone()
        phone.rtp_active = True
        phone.rtp_audio_payload = ip_phone.PCMU
        phone.rtp_audio_codec = 'PCMU'
        phone.rtp_remote_ip = '127.0.0.1'
        phone.rtp_remote_port = 12000
        phone.rtp_outSequence = 80
        phone.rtp_outTimestamp = 0xFFFFFFF0
        phone.rtp_outSSRC = 31

        sends = []

        def sendto(packet, address):
            sends.append(packet)
            if len(sends) == 1:
                return len(packet)
            return len(packet) - 1

        phone.rtp_sckt = SimpleNamespace(sendto=Mock(side_effect=sendto))
        with self.assertRaises(OSError):
            phone.write_audio(b'\x80' * 400)

        self.assertEqual(len(sends), 2, 'stop after the failed datagram')
        self.assertEqual(phone.rtp_outSequence, 81)
        self.assertEqual(phone.rtp_outTimestamp, (0xFFFFFFF0 + 160) & 0xFFFFFFFF)

    def test_rtp_socket_error_propagates_without_advancing_counters(self):
        phone = make_phone()
        phone.rtp_active = True
        phone.rtp_audio_payload = ip_phone.PCMA
        phone.rtp_audio_codec = 'PCMA'
        phone.rtp_remote_ip = '127.0.0.1'
        phone.rtp_remote_port = 12000
        phone.rtp_outSequence = 90
        phone.rtp_outTimestamp = 500
        phone.rtp_outSSRC = 32
        phone.rtp_sckt = Mock()
        phone.rtp_sckt.sendto.side_effect = OSError('mock UDP send failure')

        with self.assertRaises(OSError):
            phone.write_audio(b'\x80' * 160)

        self.assertEqual(phone.rtp_outSequence, 90)
        self.assertEqual(phone.rtp_outTimestamp, 500)

    def test_telephone_event_without_audio_codec_is_rejected(self):
        phone = make_phone()
        phone.msg = sip_invite_ok("codec-event-only")
        phone.msg.body["m"]["methods"] = ["101"]
        phone.create_rtp_clients = ip_phone.IPPhone.create_rtp_clients.__get__(
            phone, ip_phone.IPPhone
        )

        self.assertFalse(phone.create_rtp_clients())

        self.assertFalse(phone.rtp_active)
        self.assertIsNone(phone.rtp_event_payload)

    def test_dtmf_is_sent_with_end_marker(self):
        phone = make_phone()
        phone.rtp_active = True
        phone.rtp_remote_ip = "127.0.0.1"
        phone.rtp_remote_port = 12000
        phone.rtp_outSequence = 1
        phone.rtp_outTimestamp = 1
        phone.rtp_outSSRC = 1
        phone.rtp_event_payload = ip_phone.EVENT
        phone.rtp_event_supported = set(range(16))
        phone.rtp_sckt = Mock()

        phone.send_dtmf("5")

        packets = [call.args[0] for call in phone.rtp_sckt.sendto.call_args_list]
        self.assertGreaterEqual(len(packets), 2)
        self.assertTrue(any(packet[13] & 0x80 for packet in packets))
        self.assertEqual(len({int.from_bytes(packet[4:8], "big") for packet in packets}), 1)
        self.assertTrue(
            any(
                int.from_bytes(packet[2:4], "big")
                != int.from_bytes(packets[0][2:4], "big")
                for packet in packets[1:]
            ),
            "end-of-event repetitions need distinct sequence numbers",
        )

    def test_repeated_received_dtmf_end_packets_emit_one_digit(self):
        phone = make_phone()
        phone.rtp_active = True
        phone.rtp_event_payload = ip_phone.EVENT
        phone.rtp_event_supported = set(range(16))
        phone.rtp_sckt = Mock()
        dtmf_packet = self.packet(
            payload_type=ip_phone.EVENT,
            payload=bytes((5, 0x8A, 0, 160)),
            marker=True,
        )
        phone.rtp_sckt.recv.side_effect = [dtmf_packet, dtmf_packet]

        with patch.object(ip_phone.select, "select", return_value=([phone.rtp_sckt], [], [])):
            phone.read_audio()
            phone.read_audio()

        self.assertEqual(phone.read_dtmf(), "5")
        self.assertEqual(phone.read_dtmf(), "")


class PCMWindowStatsTests(unittest.TestCase):
    def setUp(self):
        self.bridge = importlib.import_module("pstnxsip")

    def test_silence_and_constant_dc_offset_have_expected_summary(self):
        stats = self.bridge.PCMWindowStats(window_samples=8)

        silence = stats.feed(b"\x80" * 8)
        self.assertEqual(silence, [(8, 128.0, 0.0, 0, 0)])

        dc_offset = stats.feed(b"\xA0" * 8)
        self.assertEqual(dc_offset, [(8, 160.0, 0.0, 32, 0)])

    def test_sine_and_seeded_noise_match_unsigned_pcm_statistics(self):
        window = 256
        stats = self.bridge.PCMWindowStats(window_samples=window)
        sine = bytes(
            max(0, min(255, round(128 + 72 * math.sin(2 * math.pi * index / window))))
            for index in range(window)
        )
        noise_rng = random.Random(1907)
        noise = bytes(noise_rng.randrange(32, 225) for _ in range(window))

        for pcm in (sine, noise):
            with self.subTest(kind="sine" if pcm is sine else "noise"):
                result = stats.feed(pcm)
                self.assertEqual(len(result), 1)
                count, mean, rms_dc, peak, clips = result[0]
                values = list(pcm)
                expected_mean = sum(values) / len(values)
                expected_rms_dc = math.sqrt(
                    sum((value - expected_mean) ** 2 for value in values) / len(values)
                )
                self.assertEqual(count, window)
                self.assertAlmostEqual(mean, expected_mean, places=12)
                self.assertAlmostEqual(rms_dc, expected_rms_dc, places=12)
                self.assertEqual(peak, max(abs(value - 128) for value in values))
                self.assertEqual(clips, sum(value in (0, 255) for value in values))

    def test_feed_splits_windows_exactly_and_keeps_only_partial_window(self):
        stats = self.bridge.PCMWindowStats(window_samples=4)

        self.assertEqual(stats.feed(bytes((10, 20, 30))), [])
        completed = stats.feed(bytes((40, 50, 60, 70, 80, 90)))
        self.assertEqual([row[0] for row in completed], [4, 4])
        self.assertEqual([row[1] for row in completed], [25.0, 65.0])
        self.assertEqual(stats.count, 1)

        final = stats.feed(bytes((100, 110, 120)))
        self.assertEqual(final[0][0], 4)
        self.assertEqual(final[0][1], 105.0)
        self.assertEqual(stats.count, 0)

    def test_clipping_counts_only_exact_unsigned_rails(self):
        stats = self.bridge.PCMWindowStats(window_samples=6)

        result = stats.feed(bytes((0, 1, 127, 128, 254, 255)))

        self.assertEqual(result[0][3:], (128, 2))

    def test_reset_discards_partial_samples_between_calls(self):
        stats = self.bridge.PCMWindowStats(window_samples=4)
        self.assertEqual(stats.feed(b"\xff\xff"), [])

        stats.reset()
        result = stats.feed(b"\x80" * 4)

        self.assertEqual(result, [(4, 128.0, 0.0, 0, 0)])

    def test_stats_retain_only_scalar_aggregates_not_pcm_buffers(self):
        stats = self.bridge.PCMWindowStats(window_samples=100)
        stats.feed(bytes(range(64)))

        self.assertTrue(vars(stats))
        self.assertFalse(
            any(isinstance(value, (bytes, bytearray, memoryview, list, tuple))
                for value in vars(stats).values())
        )

    def test_disabled_diagnostic_does_not_call_stats_feed(self):
        stats = self.bridge.PCMWindowStats(window_samples=4)
        stats.feed = Mock(side_effect=AssertionError("disabled diagnostic called feed"))
        analogue = SimpleNamespace(
            state=common.PS_CONNECTED,
            echo_cancel=0,
            read_audio=Mock(return_value=b"\x80" * 8),
            write_audio=Mock(),
            read_dtmf=Mock(return_value=""),
            send_dtmf=Mock(),
        )
        sip = SimpleNamespace(
            state=common.PS_CONNECTED,
            read_audio=Mock(return_value=None),
            write_audio=Mock(),
            read_dtmf=Mock(return_value=""),
            send_dtmf=Mock(),
        )

        with patch.multiple(
            self.bridge,
            cross_connected=True,
            session_timer=0,
            line=analogue,
            ip_phone=sip,
            pcm_rx_stats=stats,
        ), patch.object(common, "PCM_RX_DIAGNOSTICS", False):
            self.bridge.main_handler()

        self.assertEqual(analogue.read_audio.call_count, 1)
        sip.write_audio.assert_called_once_with(b"\x80" * 8)

    def test_summary_log_contains_no_pcm_payload_or_phone_number(self):
        stats = self.bridge.PCMWindowStats(window_samples=4)
        captured = []
        payload = bytes((0x91, 0x92, 0x93, 0x94))

        with patch.multiple(
            self.bridge,
            cross_connected=True,
            pcm_rx_stats=stats,
            line_number="5550123",
        ), patch.object(common, "PCM_RX_DIAGNOSTICS", True), patch.object(
            common, "error", side_effect=captured.append
        ):
            self.bridge._emit_pcm_rx_stats(payload)

        self.assertEqual(len(captured), 1)
        message = captured[0]
        self.assertIn(":pcm.rx: samples=4", message)
        self.assertNotIn("5550123", message)
        self.assertNotIn(payload.hex(), message)
        self.assertNotIn(repr(payload), message)

    def test_start_and_stop_bridge_reset_window_state_between_calls(self):
        stats = self.bridge.PCMWindowStats(window_samples=4)
        stats.feed(b"\x80\x80")
        analogue = SimpleNamespace(
            at_transaction_busy=False,
            state=common.PS_CONNECTED,
            start_voice_mode=Mock(return_value=True),
            stop_voice_mode=Mock(),
            read_audio=Mock(return_value=None),
        )
        sip = SimpleNamespace(
            state=common.PS_CONNECTED,
            read_audio=Mock(return_value=None),
            hangup=Mock(),
        )

        with patch.multiple(
            self.bridge,
            cross_connected=False,
            line=analogue,
            ip_phone=sip,
            pcm_rx_stats=stats,
        ), patch.object(self.bridge, "stop_play_file"), patch.object(
            common, "RECORDING_ENABLED", False
        ):
            self.assertTrue(self.bridge.start_cross_conn())
            self.assertTrue(self.bridge.cross_connected)
            self.assertEqual(stats.count, 0)

            stats.feed(b"\xff\xff")
            self.bridge.stop_cross_conn("test end")
            self.assertFalse(self.bridge.cross_connected)
            self.assertEqual(stats.count, 0)


class EntryPointTests(unittest.TestCase):
    def test_runtime_loop_is_owned_by_entry_point(self):
        tree = ast.parse((ROOT / "pstnxsip.py").read_text(encoding="utf-8"))
        top_level_loops = [
            node for node in tree.body
            if isinstance(node, (ast.For, ast.AsyncFor, ast.While))
        ]
        self.assertEqual(top_level_loops, [], "importing pstnxsip must never start devices or the loop")
        module = importlib.import_module("pstnxsip")
        self.assertTrue(callable(module.main))


if __name__ == "__main__":
    unittest.main()
