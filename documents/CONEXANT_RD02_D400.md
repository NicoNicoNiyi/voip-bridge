# Conexant CX930xx manual and the RD02-D400

Reference: [CX930xx-2x / CX93040-1x AT Command Reference, REM-201692C](https://sgcdn.startech.com/005329/media/sets/USB56KEMH2_Manual/AT%20Commands%20for%20USB56KEMH2.pdf). The PDF covers a family of chips, not an explicit guarantee for the installed `CX93001-EIS_V0.2002-V92` / `F10574` firmware. Feature support and behavior need to be verified on this modem.

## Incoming call detection

- `+VDR` controls distinctive-ring cadence reporting (manual 6-20, PDF page 212). When enabled, DRON/DROF reports describe ringing cadence. `<report>=0` suppresses ordinary RING codes; nonzero values specify a delayed RING report. A real inbound/hangup test must verify whether the installed firmware reports cadence and what format it uses before enabling it in the bridge. A read-only query on the installed modem returned `0,0` for `AT+VDR?` and `(0-1),(0-6)` for `AT+VDR=?`, followed by OK in both cases. This proves the query interface accepts those commands, not that enabled cadence reporting will be usable.
- `AT-TRV` reads the voltage seen across Tip/Ring (manual 3-51, PDF page 77). The manual says an unconnected line may report 1.4 V; a 1.4 V reading is not a definitive ring or hangup event. Multiple user tests on this CPE found 49.68 V idle and 49.21 V often during an incoming call; this 0.47 V difference is device-specific observational evidence, not a manual-specified standard.
- `S1` counts ring indications and clears after eight seconds without a ring (manual 3-96, PDF page 122). It is not a reliable replacement for a missing explicit incoming-call end event in the observed 30-second RING gaps.
- The manual describes `+IBC` in-band RI transitions (manual 3-32, PDF page 58). This capability is unverified on the installed firmware. Enabling it changes modem reporting and needs a separately controlled test.

## Outgoing calls and audio

- `ATD` processes a dial string. The trailing semicolon returns to command mode while remaining off-hook; the manual describes a subsequent ATD without semicolon for entering call-progress processing (manual 3-33–3-34, PDF pages 59–60). This does **not** prove that `ATD<number>;` never transmits the digits. The currently deployed bridge runs `ATD<number>;` while in FCLASS 0, then switches to voice mode and starts VTR. We have no RD02 serial TX/RX trace or proof of actual DTMF at the CPE, so the reason the destination phone does not ring remains unconfirmed. Do not send a blind second dial command in production.
- `+VRA` and `+VRN` describe ringback-based call-progress timing (manual 6-15–6-16, PDF pages 207–208). Ringback disappearance is an inference, not definitive answer supervision; F10574 and H168 behavior must be tested.
- `AT+VTR` returns `CONNECT` when entering voice duplex, not when the called mobile endpoint has answered (manual 6-6, PDF page 198). It explicitly does not provide acoustic or line echo cancellation.
- In the manual, `+VSD` is listed as a compatibility command with no effect (manual 6-17, PDF page 209). The existing `AT+VSD=128,0` success alone does not prove silence detection was disabled on this firmware.
- In VTR state, the serial stream contains DLE-framed voice data (manual 6-6, PDF page 198). The existing `Line.send_dtmf()` writes ASCII `AT+VTS` during this stream. Whether that reaches the modem as a command rather than audio requires verification; do not assume DTMF is transmitted on the physical line.

## Serial transaction safety

- Actual read-only capability test: `AT+VDR?` returned `0,0` and `AT+VDR=?` returned `(0-1),(0-6)`, each followed by OK. Three `AT-TRV` queries, sent about 0.3 seconds apart, each produced `49.68` then `OK`; the fourth did not produce a terminal reply within five seconds. A later controlled repeat sent ten voltage queries at three-second intervals; all returned `49.68` then `OK`, with the probe showing about 100 ms for each (including its serial read timeout). This is useful preliminary framing evidence, not a guarantee or maximum response time.
- All commands share a serial connection and replies have no transaction IDs. Late terminal replies can be consumed by a different AT command. In voice data mode, sending command bytes can be interpreted as audio. Any production polling must serialize complete transactions, preserve RING/CID URCs, prevent commands in voice streaming, and handle missing/late terminal responses without misattributing them. A local implementation needs regression tests and real-device validation; never infer remote hangup solely from missing telemetry.
- The initial `rd02_capability_probe.sh` suppressed bare VDR result values; the corrected query printed them without recording Caller ID. `AT+VDR=...` is a setting command and was not part of these read-only queries.

## Current priorities

1. Characterize VDR events and TRV response framing under incoming calls, fragmentation, and failure. The VDR values and ten idle TRV queries have been observed; neither establishes behavior under ringing.
2. Compare any observed ring cadence against CPE call timing, while preserving the ability to restore the modem's original reporting configuration if a controlled VDR setting test is later performed.
3. Resolve AT transaction ownership before applying the user-requested CPE-specific voltage bands to production call state.
4. Capture a redacted outbound AT transcript and verify with a receiving phone before changing call-progress handling or reporting a successful call.
5. Validate inbound answer, caller/callee hangup and both audio directions on the actual hardware.
