# pstnxsip

PSTN-to-SIP bridge using a Conexant CX93010 voice modem such as the RD02-D400. It sends and receives audio through the modem's USB serial interface, registers a SIP endpoint, and bridges one analog line to one SIP call.

## Improvements over the upstream project

This TS-466C / RD02-D400 deployment adds and adapts the upstream gateway in several areas:

- **Incoming caller ID:** enables formatted modem caller-ID reports and applies the verified RD02-D400 F10574 RAM patch so the calling number can be forwarded to the iPad SIP client.
- **Ring and caller-release detection:** after a ring, samples the CPE line with `AT-TRV`. On the TS-466C profile, the bridge first observes the call level near `49.21 V`, then requires two idle readings within `49.68 V ± 0.15 V` at least 0.75 seconds apart to release the call. An intervening ring or non-idle reading resets the idle confirmation. If no call-level reading was observed, release requires 45 seconds of sustained idle readings. These thresholds and timings are specific to the tested setup and need live validation.
- **USB hotplug recovery:** a host-side service watches the RD02 USB identity and enumeration. On removal it stops the existing `voice-fxo` container to release the stale serial handle, then starts it when the same modem returns on `/dev/ttyACM0`. The gateway re-registers with Asterisk after startup.
- **Call and serial fault fixes:** separates root runtime modules from the legacy debug launcher, synchronizes modem AT transactions with PCM and ring events, recovers from persistent serial I/O faults, and cleans up SIP and modem call state on call termination. The TS-466C dialplan adds outbound mobile and terminated short or fixed-line number handling.

## Call path

When the RD02-D400 is connected to a router's RJ11 telephone port, the router handles the mobile network and analog telephone interface. The modem handles hook state, caller ID and audio. `pstnxsip.py` coordinates the line and SIP call.

The project does not provide an iPad application or APNs push service. Foreground and lock-screen call alerts depend on the SIP client and SIP service used with the gateway. Check the iPad client's PushKit/CallKit support and the provider's push relay.

## Requirements

- Linux host that can expose the RD02-D400 USB serial device to the Python process. The published project was tested on an Armbian H96 Mini. On TS-466C, validate USB passthrough/device mapping and the NAS CPU architecture.
- A CX93010 voice modem. A modem that lacks voice mode support (`+FCLASS=8`) cannot carry audio through this project.
- Python 3.6 or later, `pyserial` and `audioop`. The source syntax supports Python 3.6; local compilation and dependency installation were checked with Python 3.12. Python 3.13 removed the standard-library `audioop` module. `requirements.txt` installs the maintained `audioop-lts` package on Python 3.13 and later.
- A SIP server or PBX and an iPad SIP client. The gateway implements one SIP registration and one analog line.
- The original Asterisk examples use the legacy `chan_sip` driver. The [TS-466C deployment notes](documents/TS466C.md) cover the running PJSIP setup and link to its example files.

Install Python dependencies in a virtual environment:

~~~sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
~~~

On Debian-based Linux, ensure the service user can access the modem's serial device. Find the device after connecting the modem with `ls -l /dev/serial/by-id/` and `ls -l /dev/ttyACM*`. Stable `/dev/serial/by-id/` names are preferable where available.

## Configure and run

`common.py` contains the runtime settings. Keep its existing copy and protect SIP passwords when backing up or sharing it. Set the modem device path, SIP credentials and addresses, PBX forwarding destination and dialing policy for your installation.

For the verified H168-383 / RD02-D400 / TS-466C setup, use the `ts466c` profile and an existing `fxo.secret` file. The profile enables outbound dialing. The [TS-466C dialplan](asterisk/extensions.ts466c.conf) routes mainland mobile numbers from iPad endpoint `1002` through gateway `8001`. See the [deployment notes](documents/TS466C.md) for the settings, in-place upgrade and acceptance checks.

From the project root, run the service in the foreground first:

~~~sh
.venv/bin/python -u pstnxsip.py
~~~

To keep older service definitions that invoke `debug/pstnxsip.py`, the file remains as a compatibility launcher for the root implementation. It does not contain a second copy of the call logic.

`undebug.bat` is retained as a safe compatibility notice. It no longer overwrites production Python files. Use the `DEBUGPRINT` setting in `common.py` and the service log to diagnose issues. Full debug output can contain SIP messages, caller IDs and modem audio bytes. Review and redact logs before sharing them.

## Upgrade on an existing host

Back up the deployed project, `common.py`, Asterisk configuration and service/container definition before copying an update. If an older installation runs `debug/pstnxsip.py`, its settings may be in `debug/common.py`. Back up both files. Use the new root `common.py` as the base and migrate the old device, SIP and timeout settings into it, keeping all new settings and functions. The compatibility launcher uses the root `common.py`. Preserve the existing PBX configuration. The updated default `MAX_SESSION_DURATION = 0` disables the session duration limit. An older `common.py` may set it to `180` seconds. Retain that limit only if desired by carrying `180` into the new config. The new config also defines `REGISTRATION_TIMEOUT`, `OUTBOUND_NUMBER_RULES` and `validate_outbound_number`, which the application imports. Update the application modules and prompt audio files. Install the updated Python dependencies into the same virtual environment, verify the serial device path and permissions, and restart the service.

Confirm the deployed Python version with `python3 --version` and validate dependencies with `python -m pip check`. The project code supports a foreground run from its directory. The legacy debug launcher resolves the root source files itself.

For systemd deployments, keep the service working directory at the project root, run the same virtual-environment Python used during installation, and use `Restart=on-failure` with a short restart delay. Check service output using `journalctl -u pstnxsip.service`.

Example systemd unit for a dedicated Linux host. Change the paths and service user to match the installation. Add the service user to the group that owns the modem serial device.

~~~ini
[Unit]
Description=pstnxsip PSTN to SIP bridge
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=pstnxsip
SupplementaryGroups=dialout
WorkingDirectory=/opt/pstnxsip
ExecStart=/opt/pstnxsip/.venv/bin/python -u /opt/pstnxsip/pstnxsip.py
Restart=on-failure
RestartSec=5
KillSignal=SIGINT

[Install]
WantedBy=multi-user.target
~~~

Copy the unit to `/etc/systemd/system/pstnxsip.service`, then run `sudo systemctl daemon-reload`, `sudo systemctl enable --now pstnxsip`, `sudo systemctl status pstnxsip`, and `sudo journalctl -u pstnxsip -f`. The application handles `SIGINT` for graceful shutdown. QNAP deployments may use Container Station or another service manager instead. Configure the container to send `SIGINT` during stop, or verify the service manager's stop signal and shutdown behavior.

For TS-466C deployments, record the exact container image or Python environment, USB device mapping, SIP bind address, media port range, and service restart policy. NAS models and QTS/QuTS hero versions can expose serial devices differently. Verify that a container can open the correct `/dev/tty*` path after reboot and after replugging the RD02-D400.

## First-call checks

1. Verify the modem initializes and registers with the SIP server.
2. Place one outbound call and check number collection, caller ID, DTMF and two-way audio.
3. Place one inbound call and check caller ID, iPad alerting, answer, reject, and hang-up.
4. Repeat with the iPad locked and after changing Wi-Fi/mobile network. This checks the SIP client's push path as well as the gateway.
5. Hang up each direction and place a second call. Restart the SIP service and replug the modem, then repeat.
6. Leave a connected call running longer than any configured session limit.

The iPad lock-screen result depends on the installed SIP client and service. A running SIP registration on the gateway alone does not wake a suspended iOS app. Direct single-dial outbound calling from the iPad also depends on the PBX's digit collection, routing and DTMF plan.

## Automated checks

Run the regression suite from the project root after installing the requirements:

~~~sh
python -m unittest discover -s tests -v
~~~

## Configuration reference

`common.py` controls:

- SIP endpoint, registrar/proxy, credentials and call forwarding.
- Modem serial path, country profile and vendor selection.
- RTP port range, codec/audio settings, DTMF and logging.
- Ring, answer, dial and session timeouts.

Recording is disabled by default. If enabled, confirm local consent and retention requirements, restrict access to recording files, and include both directions only if the implementation and storage policy are configured to do so.

## Asterisk examples

The `asterisk/` directory contains legacy sample `chan_sip` configuration for Asterisk 16, plus distinct `*.ts466c.conf.example` files for the TS-466C PJSIP setup. Deploying the gateway does not require replacing a PBX already in use. Recreate required accounts, call routing, outbound restrictions and digit collection in the existing PBX.

## Source layout

- `pstnxsip.py` coordinates call states, line audio and SIP audio.
- `line.py` controls the USB voice modem and its PCM/DTMF stream.
- `ip_phone.py` implements the SIP and RTP endpoint.
- `common.py` holds runtime configuration and logging.
- `debug/pstnxsip.py` preserves a compatible start path while using the root modules.

## Credits and upstream setup

This project is based on [ebrooly/pstnxsip](https://github.com/ebrooly/pstnxsip), originally authored by Aydin Parin. It retains the upstream GNU General Public License v3.0. Thanks to Aydin Parin and the upstream contributors for the original PSTN-to-SIP gateway.

- Armbian images for Amlogic devices: [ophub/amlogic-s9xxx-armbian](https://github.com/ophub/amlogic-s9xxx-armbian/releases).
- Original Asterisk installer reference: [kolosek/asterisk.sh](https://gist.github.com/kolosek/d014b4a4c3b1917e61c40f70067796ec).
- Related SIP implementation: [tayler6000/pyVoIP](https://github.com/tayler6000/pyVoIP).
- Earlier modem audio examples: [pradeesi/play_audio_over_phone_line](https://github.com/pradeesi/play_audio_over_phone_line) and [record_audio_from_phone_line](https://github.com/pradeesi/record_audio_from_phone_line).
- Asterisk background-service reference: [Unix & Linux Stack Exchange](https://unix.stackexchange.com/questions/233646/run-a-python-script-in-the-background-on-boot).
- SIP reference: [VoIP-Info](https://www.voip-info.org/).

The historical H96 Mini setup and Armbian 23.02/Bullseye 5.15 image notes remain available in the [upstream README at the tested project revision](https://github.com/ebrooly/pstnxsip/blob/8270770c64f8d015508aecac38b59f3b6958061b/README.md). That procedure targets the H96 Mini and is not a TS-466C installation guide.
