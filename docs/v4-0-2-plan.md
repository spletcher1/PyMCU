# Firmware 4.0.2 and PyMCU 4.0.2: one DFM firmware for old and new MCUs

DFM firmware 4.0.2 (DFMV3_V2) and PyMCU 4.0.2 (this repo). Planned 14 December 2026; implementation not started in either repo. Decided with the user on 14 December 2026:
- The PyMCU releases in the field are those up to the `Pi4Dev` branch; everything after it, 3.5.x included, ran only on test MCUs.
- `1.9.0` is the 1.0.5-mode version.
- The firmware builds on `LickBasedPR`, and PyMCU on `v4_Dev`. Why this design: [adr/0007](adr/0007-one-firmware-for-old-and-new-mcus.md). Terms are in [../CONTEXT.md](../CONTEXT.md); the new ones are under [Terms](#terms). Firmware line numbers are from DFMV3_V2 `LickBasedPR` at `e044764` (4.0.1) and DFMV3 tag `v1.0.5` (`1d31e9a`).

This document is the whole specification. An implementer needs nothing else beyond PyMCU, DFMV3_V2 and DFMV3.

- [Goal](#goal)
- [Situation](#situation)
- [Decisions](#decisions)
- [Terms](#terms)
- [Contract](#contract)
- [Delivery stages](#delivery-stages)
- [Firmware reference](#firmware-reference)
- [PyMCU reference: dual-mode boards](#pymcu-reference-dual-mode-boards)
- [PyMCU reference: removing 2.0.0 to 4.0.1](#pymcu-reference-removing-200-to-401)
- [Docs](#docs)
- [Tests](#tests)
- [Bench checks](#bench-checks)
- [Numbers](#numbers)
- [Out of scope](#out-of-scope)

## Goal

A DFM flashed with 4.0.2 works on every MCU in the field.

- **On an MCU running PyMCU 4.0.2:** it runs Paradigms as 4.0.1 does.
- **On an MCU running any older PyMCU:** it behaves on the bus exactly as a 1.0.5 board does, and runs the old instruction with 1.0.5's light rules.

The DFM needs no setting to choose between these. Labs can then reflash DFMs before they update their MCUs.

PyMCU 4.0.2 also drops support for the firmware that only test boards run, 2.0.0 to 4.0.1. It refuses such a board, with a message to reflash it, as PyMCU 3.5.2 refused 4.x boards.

## Situation

| | In the field | Test boards and test MCUs only |
|---|---|---|
| DFM firmware | 1.0.5 (DFMV3) | 2.0.0, 2.0.1, 3.5.0 to 3.5.2, 4.0.0, 4.0.1 (DFMV3_V2) |
| PyMCU | v1.0.5 up to the `Pi4Dev` branch (October 2024) | 3.5.0 to 3.5.2, 4.0.0, 4.0.1 |

Firmware 4.0.0 and 4.0.1 don't work with any PyMCU in the field: they NACK the old instruction (0xFD), and send 127-byte Status records where those PyMCU releases expect 56 bytes. On the bus, the field releases fall into two groups, from their code:

| PyMCU | Version request (0xEB) | Instruction it sends | Records it expects |
|---|---|---|---|
| v1.0.5, V1.0.7, V1.61, `master` (2024-05) | Never | 41 bytes | 56 bytes, up to 60 per reply |
| `Pi4Dev` (2024-10) | Yes, on every pass until it accepts a reply | 47 bytes if the reply is exactly `2.0.0`, otherwise 41 | 56 bytes, up to 60 per reply |

- V1.0.7, V1.61 and `master` have the same `COMM.py` and `StatusPacket.py`. v1.0.5 differs only in a 1 s serial timeout, against 2 s.
- `Pi4Dev`'s `GetVersion` returns the reply's bytes, or `b'1.0.5'` when nothing comes back. Its `DFM.py` then accepts the reply only if the ID that `DataGetter` returns with it equals the DFM's ID. A reply such as `1.9.0` starts with '1', exactly as `b'1.0.5'` does. So `Pi4Dev` treats a 1.0.5-mode board exactly as it treats a real 1.0.5 board, and keeps the 41-byte instruction for both.
- Both groups read a 56-byte record's Well field as the 128-scan sum shifted right by 7.

The test-only PyMCU 3.5.x also sends 41 bytes to a board whose reply parses below `(2, 0, 0)`, and refuses `(4, 0, 0)` and later. So a 4.0.2 board in 1.0.5 mode works with it too, though nothing depends on that.

## Decisions

| Question | Decision | Why |
|---|---|---|
| How the DFM tells old PyMCU from new | It doesn't detect the old one. It starts every power-up in **1.0.5 mode**. PyMCU 4.0.2 switches it to **Paradigm mode** with a new request. | No request tells the old PyMCU apart in time. The first status request needs a record size before the DFM could know a version request is never coming. `Pi4Dev` asks for the version too, so asking doesn't mark a new PyMCU. |
| What the DFM says in 1.0.5 mode | Answers the version request with `1.9.0` (agreed 14 December 2026) | The 1.x releases never ask. `Pi4Dev` handles the reply as it handles a 1.0.5 board's silence ([Situation](#situation)). PyMCU 4.0.2 then switches only boards that answer `1.9.0`, so a real 1.0.5 board never receives a command it doesn't know. `1.0.5` and `1.0.6` are real DFMV3 tags, so they aren't reused. |
| The mode request | New command 0xF6, `[ID, 0xF6, 'P', 'D', 'G', 'M', checksum]`, ACKed | 0xF6 is free in every firmware and in PyMCU. 0xF5 is taken by the fine-mode plan. The key and checksum were added after review: 0xFE differs from 0xF6 in one bit, so a short request would let noise on an older MCU's buffer reset switch the board, which that MCU could then no longer read. |
| Going back to 1.0.5 mode | Only by power-up | Keeps both sides simple. Moving a DFM from a PyMCU 4.0.2 MCU to an older one means switching it off and on, and the user docs say so. |
| Light rules in 1.0.5 mode | The 0xFD instruction is translated into the equivalent ClosedLoop or FixedInterval Paradigm, and runs on the 4.x engine | 1.0.5 has only four reachable rules, and each one maps exactly (see [Translation](#translating-the-41-byte-instruction)). One engine to maintain. A PC test runs the 1.0.5 code beside the translation and compares every millisecond. |
| Records in 1.0.5 mode | Built in the 56-byte 1.0.5 layout when captured, and stored in the same ring | The 127-byte record has no frequency, pulse width or dark fields, and holds averages, not sums, so it can't be converted when sent. The ring's 99,060 bytes hold 1,768 56-byte records (5.9 min), more than 1.0.5's 1,500. |
| What the switch does to the ring | Drops records not yet sent; the record counter carries on | The ring can't mix record sizes. PyMCU sends the switch when it reads the version: at Find DFM, when nothing is recorded, or between reads, so at most one read's records are lost, and the index gap reports it. |
| Bus behaviour in 1.0.5 mode | Matches 1.0.5: | Old PyMCU was only ever tested against 1.0.5. |
| | - reply after 15 ms; | |
| | - up to 60 records per reply; | |
| | - No Ack on error bit 0x02; | |
| | - 0xF7, 0xF9 and 0xF5 are unknown commands (0x04); | |
| | - a buffer reset leaves the light rules alone. | |
| ACK rules in 1.0.5 mode | 4.x rules: only an ACK as the next request releases records | They release a subset of what 1.0.5 releases. The only possible difference is a resend with the No Ack bit, which 1.0.5 also produces. Bench check B1 looks for duplicates. |
| Ring overflow in 1.0.5 mode | Not reported | As on 1.0.5. First planned on 0x02; changed after review, because an MCU that only asks for the latest record (older PyMCU while not recording) would see 0x02 once, about 6 minutes after a buffer reset. While recording, lost records show as an index gap. |
| Firmware PyMCU 4.0.2 supports | 1.0.5, and 4.0.2 or later in Paradigm mode | 2.0.0 to 4.0.1 are on test boards only, and those get reflashed. Dropping them removes three instruction formats' worth of branching. |
| Older versions on PyMCU 4.0.2 | Refused, with one ERROR per board and a line in the Compatibility Check: "reflash with 4.0.2". The reader skips them. | PyMCU 3.5.2 did the same for 4.x boards. |
| Where the firmware is built | On `LickBasedPR` (4.0.1), agreed 14 December 2026 | 4.0.2 is 4.0.1 plus the modes. |

## Terms

To add to [../CONTEXT.md](../CONTEXT.md) under Hardware:

- **Dual-mode firmware**: DFM firmware 4.0.2 and later, which starts in 1.0.5 mode and runs Paradigms only once PyMCU has switched it.
- **1.0.5 mode**: the state a dual-mode DFM starts in. On the bus it can't be told from a 1.0.5 board, except that it answers the version request with `1.9.0`. _Avoid_: legacy mode, compatibility mode.
- **Paradigm mode**: the state PyMCU 4.0.2 switches a dual-mode DFM to, in which it takes the Paradigm instruction and sends 127-byte Status records. _Avoid_: v4 mode.

## Contract

What the two sides promise each other:

1. **A dual-mode DFM starts in 1.0.5 mode after every power-up and every reset.**
2. **In 1.0.5 mode, the DFM's answers on the bus match 1.0.5's,** except that:
   - it answers the version request with `1.9.0`;
   - only an ACK sent as the next request releases records;
   - it doesn't report a ring overflow, as 1.0.5 doesn't;
   - it holds 1,768 records rather than 1,500.
3. **Only the mode request (0xF6) switches a DFM to Paradigm mode.** That lasts until power-up. In Paradigm mode, the DFM behaves exactly as 4.0.1 does, except that it reports `4.0.2` and ACKs a repeated 0xF6 without doing anything.
4. **The switch drops records not yet sent, and carries on the index.** The first Paradigm-mode record's index is one more than the last record captured in 1.0.5 mode.
5. **PyMCU 4.0.2 sends 0xF6 only to a DFM that answered `1.9.0`,** and only when it reads that DFM's version: at Find DFM, or between reads.
6. **PyMCU 4.0.2 sends no instruction to a DFM that answers `1.9.0`.** It switches the DFM first, then sends the instruction and Linkage again.
7. **PyMCU 4.0.2 drives these boards:**
   - no answer to two version requests in a row: a 1.0.5 board (one lost reply mustn't make a 1.0.5-mode board pass for one, as its records match);
   - `4.0.2` or later: a dual-mode board in Paradigm mode.

   It refuses every other version.

## Delivery stages

Each stage ends when its criterion holds. Bench checks need real boards; everything else runs on a PC. F stages are DFMV3_V2, built on `LickBasedPR`; P stages are PyMCU `v4_Dev`. F1 and P2 can run in parallel.

**F1 – Translation, tested against the 1.0.5 code.**
- Work: a new hardware-free `src/Mode105.c` and `src/Mode105.h` ([Translation](#translating-the-41-byte-instruction)), and `tests/test_mode105.c`, built by `tests/run_tests.py`.
- Done when: the test passes. It drives the 1.0.5 rule code and the translated Paradigm with the same signals and finds the same LED mask on every millisecond, and the golden 41-byte frame parses to the expected `ParadigmInstruction`.

**F2 – The 56-byte record and the ring.**
- Work: the ring becomes bytes, with a record size per mode ([The ring](#the-ring)). A hardware-free `FillRecord105()` is tested against a golden record that PyMCU's `test_protocol.py` decodes too.
- Done when: `run_tests.py` passes, and the build's data use doesn't grow by more than 200 bytes over 4.0.1's 121,746.

**F3 – The modes on the bus.**
- Work: the mode flag, the 0xEB reply per mode, 0xF6, 0xFD in 1.0.5 mode, the commands that are unknown in 1.0.5 mode, the 15 ms delay, 60 records per reply, the error-bit mapping, 0xFE without a Paradigm reset in 1.0.5 mode, and version `4.0.2`. Firmware docs.
- Done when: on one DFM, with `COMM.py`'s module test or a short script:
  - at power-up, the version request answers `1.9.0`, a status request returns 56-byte records, and a 41-byte instruction is ACKed;
  - after 0xF6, the version request answers `4.0.2`, records are 127 bytes, and 0xF7 is ACKed.

**P1 – PyMCU drives dual-mode boards.** [PyMCU reference: dual-mode boards](#pymcu-reference-dual-mode-boards).
- Done when: `python -m unittest discover -s tests` passes, including the new tests in [Tests, PyMCU](#pymcu).

**P2 – PyMCU drops 2.0.0 to 4.0.1.** [PyMCU reference: removing 2.0.0 to 4.0.1](#pymcu-reference-removing-200-to-401).
- Done when: the tests pass, `git grep` finds no `DFMSUBTYPE`, `SendInstructionDFMV2_0`, `INSTRUCTION_V2`, `PARTIAL_ACK_FIRMWARE`, `OVERFLOW_BIT_FIRMWARE`, `CONTACT_COUNTER_FIRMWARE` or `UsesV2Instructions`, and a 2.0.1, 3.5.2, 4.0.0 or 4.0.1 version reply is refused.

**P3 – Docs, programs and version.** [Docs](#docs).
- Work: ADR 0007, the CONTEXT terms, `APP_VERSION`, `pyproject.toml`, `uv.lock`, the package.
- Done when: the docs name only 1.0.5 and 4.0.2 outside their history sections, and the PDFs are regenerated.

**B – Bench.** [Bench checks](#bench-checks), all passed, with the results noted at the top of this document.

## Firmware reference

### Version and modes

- `static uint8_t paradigmMode` in `src/PacketManager.c`, which owns the ring it decides, is 0 at start-up. Nothing in flash or EEPROM keeps it. `IsParadigmMode()` exposes it to `UART2.c` and `WaitTimer.c`; `SwitchToParadigmMode()` sets it.
- `VersionToUART2()` (`UART2.c:135-142`) sends `1.9.0` in 1.0.5 mode and `4.0.2` in Paradigm mode.
- Define both strings in one place each: `FIRMWARE_VERSION` in `UART2.c` and `MODE105_VERSION` in `Mode105.h`. `1.9.0` stays the 1.0.5-mode answer in every later dual-mode release, so PyMCU never needs to know more than one.

### Requests by mode

`ProcessPacket()` (`UART2.c:265-415`) branches on `packetBuffer[2]`. The length checks, the ID checks, the `'.'` filter and the ACK-tracking line (308-310) are unchanged.

| Byte | 1.0.5 mode | Paradigm mode |
|---|---|---|
| 0xFC status | Up to 60 56-byte records | Up to 27 127-byte records, as now |
| 0xEA latest | The newest 56-byte record | As now |
| 0xEB version | `1.9.0` | `4.0.2` |
| 0xFE buffer reset | `InitializeStatusPacketBuffer()` only. 1.0.5 left its light rules running through a reset. | As now, with `ResetParadigmState()` |
| 0xFD old instruction | Decoded length must be 41 and the checksum good, otherwise NACK. Then [translated](#translating-the-41-byte-instruction) and run through `ExecuteParadigmInstruction()`'s three calls. ACK. | NACK, as now |
| 0xF7 Paradigm instruction | Unknown command: 0x04, no reply | As now |
| 0xF6 mode request (new) | Decoded length 10, key `PDGM` at [2..5], checksum as the instructions. Switches ([below](#the-switch)), then ACK. A damaged request: no reply, 0x04, as 1.0.5. | ACK, nothing else |
| 0xFB Linkage | As now | As now |
| 0xFA ACK | As now | As now |
| 0xF9 partial ACK | Unknown command: 0x04 | As now |
| 0xF5 fine mode (planned) | Unknown command: 0x04 | As the fine-mode plan says |

### Translating the 41-byte instruction

`Mode105.c` holds `uint8_t ParseInstruction105(const uint8_t *decoded, uint16_t length, ParadigmInstruction *out)`, with `ErrorsFor105()`, `FillRecord105()` and `Checksum32()`. The parser returns 0 for a decoded length other than 41. The module is hardware-free, so the PC test links it with `LEDControl.c`.

The frame, decoded and big-endian (DFMV3 `UART2.c:224-254` at `v1.0.5`):

| Bytes | Field |
|---|---|
| [0] | ID |
| [1] | 0xFD |
| [2] | Dark (non-zero = on) |
| [3-4] | Frequency |
| [5-6] | Pulse width |
| [7-8] | Decay D |
| [9-10] | Delay L |
| [11-12] | Max on M |
| [13-36] | 12 thresholds |
| [37-40] | Checksum |

1.0.5's `SetLEDParams()` (DFMV3 `LEDControl.c:235-271`) first sets M to 0 and, if D is 0, D to 1000 whenever L > 0. Then:

| 1.0.5 case | 1.0.5 rule | Paradigm sent to `ApplyParadigmInstruction()` |
|---|---|---|
| L = 0, M = 0 | `UpdateLEDSimplest` (D = 0) or `UpdateLEDWithDecay`: on in contact and for D ms after | ClosedLoop: HoldMs = D, MaxOnMs = 0, EventGapMs = D + 1 |
| L = 0, M > 0 | `UpdateLEDWithDecayAndMaxTime`: as above, at most M lit ms. The count resets on the (D + 1)th ms in a row without contact. | ClosedLoop: HoldMs = D, MaxOnMs = M, EventGapMs = D + 1. The cut-off then lasts until the bout ends after D + 1 ms without contact (4.0.1 `LEDControl.c:193-216, 322-326`). |
| L > 0 | `UpdateLEDFixedInterval`: a contact lights that ms and min(D, L) more, and the next can start L + 1 ms after it | FixedInterval: ActivationMs = min(D, L) + 1, LockoutMs = L + 1 (4.0.1 `LEDControl.c:220-233`) |

The rest of the Paradigm instruction:

- Number 0, flags 0, Acclimation 0.
- Dark, Frequency and PulseWidth as sent. `SetOptoParameters()` already clamps them as 1.0.5 did: frequency 1 to 500 on the new port, and a pulse width above 1000/Hz becomes 1000/Hz − 1.
- EventGapMs above 65,535 (D = 65,535) is sent as 65,535. That makes the max-on reset 1 ms early at that one setting.
- Thresholds: 0 becomes `THRESHOLD_ON` (0xFFFE), anything above 1050 becomes `THRESHOLD_OFF` (0xFFFF), and 1 to 1050 is sent unchanged. 4.0.1 compares the sum with threshold × 128, as 1.0.5 did (`LEDControl.c:313`). A 4.0.1 threshold of 0 means "signal above 0", not On, so the mapping is needed.

The Linkage (0xFB) is untouched by an instruction in both firmwares.

### The ring

- `statusBuffer` becomes `unsigned char ringBytes[RING_BYTES]` with `RING_BYTES` = 780 × 127 = 99,060. The fine-mode plan makes the same change with 99,072; use whichever lands first.
- `GetRecordSize()` returns 56 in 1.0.5 mode and 127 in Paradigm mode. `GetRingCapacity()` returns `RING_BYTES / GetRecordSize()`: 1,768 or 780. `GetMaxPacketsPerReply()` returns 60 or 27.
- `head`, `tail`, the overflow rule, `ResetTail()`, `SetTailPlaceHolder()` and `AckStatusPacketsThrough()` index slots by `GetRecordSize()`. The record index is at byte 48 of a 56-byte record and byte 119 of a 127-byte one.
- `AddCurrentStatus()` (`PacketManager.c:146-201`) calls `FillRecord105()` in 1.0.5 mode. That fills:

| Bytes | Field |
|---|---|
| [0] | ID |
| [1] | Error byte, mapped ([below](#error-bits-in-105-mode)) |
| [2-37] | 12 Wells, each the 24-bit sum from `CurrentValues[i]` |
| [38-40] | `CurrentValues[12]` |
| [41-42] | LED state |
| [43-44] | Hz |
| [45-46] | Pulse width, as clamped |
| [47] | Dark |
| [48-51] | Index |
| [52-55] | Checksum of bytes 0 to 51 |

  This is DFMV3 `PacketManager.h:15-72` and `AnalogInputs.c:16-21`. The sums are exact, not average × 128.
- The empty reply in 1.0.5 mode is a 56-byte record of the ID and zeros. `CurrentStatusPacketSetToUART2()` and `LatestStatusPacketToUART2()` copy `GetRecordSize()` bytes per record. 60 × 56 bytes fits `COBSBUFFERSIZE`; `LegacyReplyFitsPacketBuffer` (`UART2.c:34-36`) already checks it.

### The switch

On a valid 0xF6 in 1.0.5 mode:

1. Empty the ring: `head = tail = tailPlaceHolder`, no records. Clear `isStatusSetAwaitingAck`, and set `isAckReceived = 1`.
2. Leave the record counter, the error byte, the light rules and the Linkage as they are.
3. Set `paradigmMode = 1`.
4. ACK after the usual delay.

The next record captured is 127 bytes, with the next index.

### Reply delay

`StartWaiting()` loads PR4 for 15 ms in 1.0.5 mode (74,999 at 1:8, against 24,999 for 5 ms) and for 5 ms in Paradigm mode. The driver timing around the reply is unchanged. 1.0.5 replied after 15 to 16 ms (DFMV3 `UART2.c:361-375`).

### Error bits in 1.0.5 mode

`FillRecord105()` maps the captured error byte as follows:

- 0x01 (status requested before an ACK) moves to 0x02.
- 0x02 (overflow) is dropped, as 1.0.5 never reported one.
- 0x01 is never set.
- 0x04 to 0x80 are unchanged.

1.0.5 reported a missed ACK on 0x02 and never used 0x01 (DFMV3 `GlobalIncludes.h:19-31`, `UART2.c:153`).

### Firmware tests

`tests/run_tests.py` also builds `tests/test_mode105.c` with `src/Mode105.c`, `src/LEDControl.c` and `tests/ref_ledcontrol_105.c`.

`tests/ref_ledcontrol_105.c` is DFMV3 `v1.0.5` `LEDControl.c`'s four `UpdateLED…` functions and `SetLEDParams()`, copied with as few changes as possible. Its globals are shimmed so it reads the same `CurrentValues` and reports a 12-bit mask per millisecond. Name the source commit in the file.

The test feeds both sides the same per-millisecond sums and compares the masks:

- Every rule: D = 0 and D > 0; L = 0, L < 1000 with D = 0, and L > 1000 with D = 0; M = 0 and M > 0; D = 65,535.
- Thresholds 0, 1050 and 1051.
- Linked Wells.
- Contact on the millisecond a hold or a lockout runs out.
- 10 minutes of random bouts, from a fixed seed, for each rule.

It passes when every millisecond agrees. If a disagreement turns up that can't be fixed in the translation, write the case into the test as a known difference, and list it in `FIRMWARE_VERSIONS.md`.

It also:

- parses PyMCU's `GOLDEN_1_0_5` frame (`tests/test_protocol.py`) into the expected `ParadigmInstruction`;
- checks that `FillRecord105()` on fixed inputs gives the golden 56-byte record, whose hex PyMCU's test decodes too.

`UART2.c` and the ring stay untested on the PC, as today. F3's bench criterion covers them.

### Firmware docs

- `README.md`: 4.0.2, the two modes, and that a 4.0.2 board works on any MCU.
- `FIRMWARE_REFERENCE.md`: a "Modes" section with the request table above, 0xF6, the 56-byte record and the ring capacities.
- `CHANGELOG.md`: a 4.0.2 entry.
- `FIRMWARE_VERSIONS.md`: becomes 1.0.5 against 4.0.2, with the older generations kept as history under one heading. Fix what the code contradicts:
  - 1.0.5 `CVBOARD` builds use the new opto port (DFMV3 `BoardFunctions.c:31-32`), not the legacy one.
  - 1.0.5 checks the instruction's checksum, not its exact length.
  - 1.0.5's fixed interval lights 1 + min(decay, delay) ms, with a lockout of delay + 1.
  - The pulse-width clamp is half a period on the legacy port.
  - 4.x compares the 128-scan sum with threshold × 128, not the average with the threshold. `FIRMWARE_REFERENCE.md:112` says the same wrong thing.

## PyMCU reference: dual-mode boards

### COMM.py

- `MODE_1_0_5_VERSION = b"1.9.0"`; `PARADIGM_FIRMWARE = (4, 0, 2)`; `MODE_REQUEST = 0xF6`; `MODE_REQUEST_KEY = b"PDGM"`.
- `SendModeRequest(ID)`: `_SendChecksummedRequest(ID, MODE_REQUEST, MODE_REQUEST_KEY)`, then waits for the ACK as `SendLinkage` does. Returns True if ACKed.
- `FirmwareSupport(version)` returns one of:
  - `V1_0_5` for `LEGACY_VERSION`;
  - `SWITCH_NEEDED` for `MODE_1_0_5_VERSION`;
  - `PARADIGM` for `(4, 0, 2)` or later;
  - `UNSUPPORTED` for anything else, garbled replies included.

  It replaces the version tests scattered over `DFM.py`, `DataGetter.py` and `DFMErrors.py`. `UsesParadigmFirmware()` becomes `FirmwareSupport(v) == PARADIGM`.

### DataGetter.py

- `_ReadVersion(ID, switch=True)` (now 285-297): if the answer is `1.9.0` and `switch` is True:
  1. send `SendModeRequest`;
  2. read the version again;
  3. store that one.

  If the request isn't ACKed, it stores and returns `1.9.0`, and the next version read tries again.
- `_RecheckRecordSize` (299-311) calls `_ReadVersion(ID, switch=False)`. A board that restarted into 1.0.5 mode has just sent 56-byte records, and they must be parsed and ACKed before the switch drops the ring. The switch then happens on the DFM's own version read, after this read's ACK.
- `_RecordSize` (392-396): 127 for `PARADIGM`, otherwise 56.
- `_Acknowledge` (379-390): a partial ACK only for `PARADIGM`.
- `ReadValues` (343-377) skips `UNSUPPORTED` boards, as PyMCU 3.5.2 did.

### DFM.py

- `ReadFirmwareVersion` (662-677):

  | `FirmwareSupport` | Action |
  |---|---|
  | `SWITCH_NEEDED` | The switch failed. Leave `isVersionGetNeeded` set so the read is tried again, and hold instructions. After three failures, post one ERROR: "DFM n didn't switch to Paradigm mode". |
  | `UNSUPPORTED` | Set `isSupported = False`, and post one ERROR: "DFM n runs firmware x, which PyMCU 4.0.2 doesn't drive. Reflash it with DFM firmware 4.0.2, then run Find DFM again." |
  | `V1_0_5` or `PARADIGM` | As now, without the `DFMSubType` lines. |

  When the version read differs from the one held before, set `isInstructionUpdateNeeded` and `isLinkageSetNeeded`. A DFM that comes back from a restart has lost both.
- `CheckStatusV3` returns early when `not isSupported`.
- `SendCommands` (697-766) sends no instruction while `FirmwareSupport` is `SWITCH_NEEDED`. That guard already exists, because `isVersionGetNeeded` stays set.
- The restart path needs nothing new:
  1. `_RecheckRecordSize` sees 56-byte records and reads `1.9.0` without switching.
  2. The records are parsed and ACKed.
  3. `_AcceptPacket` (423-430) sees non-V4 records against a Paradigm version, and sets `isVersionGetNeeded`.
  4. `ReadFirmwareVersion` switches, reads `4.0.2`, and the version-change rule resends the instruction and Linkage.
  5. If the restart happened while recording, `_StartRestart` reports it.

  Records captured between the ACK and the switch are lost and show as an index gap, usually none and at most a read period's worth.

### DFMGroup.py

- `CheckProgramCompatibility` (494-512) lists an `UNSUPPORTED` board: "DFM n (firmware x): reflash with DFM firmware 4.0.2".
- Find DFM (121-125) needs no change. Its version read switches a dual-mode board, right after the buffer reset that `PollSlave` sends.

## PyMCU reference: removing 2.0.0 to 4.0.1

Line numbers are from `v4_Dev` at `6775d14`. Keep everything that 1.0.5 still needs; the list after this section names it.

| File | Remove | Simplify | Keep |
|---|---|---|---|
| `COMM.py` | `PARTIAL_ACK_FIRMWARE` (52-53); `SendInstructionDFMV2_0` (282-284) | Module docstring (1-22), kept: 1.0.5 replies after 15 ms. `SupportsPartialAck` (106-108) → `FirmwareSupport`. `InstructionPayload` (117-131) always uses 2-byte times. The comment at 176-180 on the 49-byte frame. The `ModuleTest` record size (346-370). | `LEGACY_VERSION`, `FirmwareVersionTuple`, `GetVersion`, `SendInstructionDFMV1_0_5`, `SendParadigmInstruction`, `SendPartialAck`, `MAX_STATUS_PACKETS` (60) and `_V4` (27) |
| `DFM.py` | `UsesV2Instructions` (35-37); `DFMSubType` (79-81, 670-673, 751-754); in `SendCommands`, the 4.0.0 Contact-counter check (725-731) | `ReadFirmwareVersion` ([above](#dfmpy)). The older-firmware instruction branch (742-756) always sends the 41-byte frame, after the `FirmwareNeeded` refusal. Comments naming 4.0.0 or 3.5.0 (110-112, 272-280, 334-340, 423-430). Gate the overflow masking (323-326) to Paradigm mode, so it no longer hides a 1.0.5 No Ack. | `maskProbeError`, `ackedBaseline`, `_OlderFirmwareInstructionAcked`, `_CheckRunningInstruction`, `_SendTrackedBaseline`'s gate, `ResendWindow` |
| `DFMErrors.py` | `OVERFLOW_BIT_FIRMWARE` (35) | `V3ErrorDisplay` (50-52) chooses by `FirmwareSupport`. Rename `V3_ERROR_DISPLAY_BEFORE_3_5_0` to `ERROR_DISPLAY_1_0_5`, with No Ack on bit 1 only. Rename `V3_ERROR_DISPLAY` to `ERROR_DISPLAY_PARADIGM`. The P Type and DMA Rx texts (13-22) name 1.0.5 and 4.0.2. | `P_TYPE_MASK`, `OVERFLOW_MASK` |
| `Enums.py` | `COMMANDTYPE.INSTRUCTION_V2` (26); `DFMSUBTYPE` (90-94) | | `INSTRUCTION_V1_0_5`, `INSTRUCTION_PARADIGM` |
| `DataGetter.py` | `SendInstructionDFMV2_0` (112-113); the `INSTRUCTION_V2` dispatch (257-258) | Docstrings naming 4.0.0 (299-311, 392-396). `SendParadigmInstruction`'s comment (117-118). | All else |
| `StatusPacket.py` | | The training-flag comment (186-188). The `& 0xFFFF` mask stays: harmless, and old data never comes through here. Comments naming 4.0.0. | Both record parsers |
| `Paradigm.py` | `CONTACT_COUNTER_FIRMWARE` (55) | `FirmwareNeeded` (330-350) becomes one rule. For 1.0.5: ratio types, Acclimation and NonFeeding are refused, and so are times above 65,535 ms. For Paradigm mode, nothing. Messages say "needs DFM firmware 4.0.2". Docstrings (4-6, 39-40, 187-189, 300-328). | `LegacyFields`, `MAX_MS_1_0_5`, `NONFEEDING_PW_FLAG` (the I2C OptoLid uses it), `Paradigm.Legacy` (old Program files, not firmware) |
| `InstructionSet.py`, `Program.py`, `Instruction.py` | | Docstrings naming 4.0.0 (156-165, 415-419, 28-48) | |
| `MainViewModel.py` | | `APP_VERSION` → `4.0.2` (29). The comment at 766. | Compatibility checks, Firmware label, error boxes, Paradigm table |
| `scripts/simulate_recording.py` | `DFMSUBTYPE.V2` (471) | Version `4.0.2` (7, 16, 419) | |
| `pyproject.toml`, `uv.lock`, `PyMCU_4.0.1.mcu`, `docs/Packaging.md` | The 4.0.1 package | Version 4.0.2 | |

**1.0.5 support depends on these; don't remove them:**

- `LEGACY_VERSION`, and `GetVersion` treating no answer as 1.0.5.
- `maskProbeError` with `P_TYPE_MASK`.
- The 41-byte frame: `InstructionPayload` with 2-byte times, `SendInstructionDFMV1_0_5`, `INSTRUCTION_V1_0_5`.
- `Paradigm.LegacyFields` and the 1.0.5 refusals in `FirmwareNeeded`.
- The 56-byte parser, 60 records per reply, and `ResendWindow` 120.
- Plain ACKs only.
- The 1.0.5 error display.
- The `ackedBaseline` path, and 1.0.5's exclusion from `_SendTrackedBaseline`.
- NA Paradigm columns for 56-byte records.

## Docs

Written for the audiences [UserGuide.md](UserGuide.md) and the references already serve.

- **[FirmwareCompatibility.md](FirmwareCompatibility.md):** rewrite.
  - The table becomes two columns, 1.0.5 and 4.0.2.
  - A section on dual-mode boards: what an older MCU sees (`1.9.0`, 1.0.5 rules), and the power cycle when moving a DFM from a PyMCU 4.0.2 MCU to an older one.
  - A section on refused versions.
  - The development-build notes for 4.0.0 go.
  - "Data files from earlier versions" stays.
  - Fix line 69: records from 1.0.5 carry `Dark`, `OptoFreq` and `OptoPW` (`StatusPacket.py:169, 190-193`); they don't come from the schedule. `DataFileColumns.md:101` says the same wrong thing.
- **[ProgramFormat.md](ProgramFormat.md):** "Which DFMs can run what" (458-467) becomes 1.0.5 against 4.0.2. The historical rule descriptions for rewriting old Programs (322, 516-518, 560, 568) stay.
- **[UserGuide.md](UserGuide.md):** distinguish 1.0.5 from 4.0.2 and later only.
  - The footnotes on 2.0.0 to 4.0.0 (`[^fw]`, `[^boxes]`, `[^welldetails]`, `[^types]`, `[^na]`) go, or shrink to "earlier test firmware is refused: reflash".
  - Add a short note under the DFM page: a 4.0.2 board also works on older MCUs, and needs switching off and on when moved to one.
  - Message texts (384) change.
- **[DataFileColumns.md](DataFileColumns.md):** 3, 97, 101, 107, 195, 243-244, 289-291.
- **[../CONTEXT.md](../CONTEXT.md):**
  - Add the three [Terms](#terms).
  - The Counter definition (84) says firmware 4.0.2.
- **[Updating.md](Updating.md):** 4.0.2 release notes. Say that test boards on 2.0.0 to 4.0.1 must be reflashed.
- **[adr/0007](adr/0007-one-firmware-for-old-and-new-mcus.md):** new. Earlier ADRs are records and stay as written.
- **[v4-fine-mode-plan.md](v4-fine-mode-plan.md):**
  - It builds on 4.0.2, not 4.0.0.
  - The byte ring is done here.
  - 0xF5 is an unknown command in 1.0.5 mode.
  - Its Compatibility Check refuses "before 4.1.0".
- **[adaptive-baseline-plan.md](adaptive-baseline-plan.md):** its "older than 4.0.0" notices now mean 1.0.5 only; no behaviour change.
- **`FLICPrograms` comments:**
  - `OptoTest4_NonFeeding` (12), `OptoTest5` (19), `OptoTest6` (18), `OptoTest7` (2, 16), `ParadigmExamples` (1, 5-7, 46, 81), `ScheduleExamples` (1-2, 21-22) and `Training10_BreakPt_24hrs_LBPR` (2, 13, 19, 21): change "2.0.0 or later", "4.0.0" and "4.0.1" to "4.0.2".
  - "Any firmware" stays.
- **History, unchanged:** `docs/pre-4.0/` and `docs/v1.05/`. `v1.05/ProgramFormat.md`'s message texts (305-319) change only if the refusal wording does.

## Tests

### Firmware

See [Firmware tests](#firmware-tests).

### PyMCU

`python -m unittest discover -s tests` (106 tests at `6775d14`).

**`test_protocol.py`:**
- **Remove:**
  - `GOLDEN_2_0_0` and its half of `test_golden_old_frames`;
  - `test_old_firmware_gets_old_settings`;
  - `test_firmware_needed_per_generation`;
  - `test_contact_counter_needs_4_0_1`;
  - `test_firmware_versions`;
  - `test_partial_ack_from_3_5_0`;
  - `test_error_labels_per_firmware`;
  - `test_v3_training_flag_dropped`.
- **Change versions to 1.0.5 or 4.0.2:**
  - `test_v3_record`;
  - `test_reader_uses_the_firmware_record_size`;
  - `test_record_size_gives_away_a_misread_version`;
  - `test_version_request_asked_again_only_when_garbled`;
  - `test_known_version_kept_when_unanswered`;
  - `test_acks`;
  - `test_commands_go_out_between_reads`.
- **Add:**
  - `FirmwareSupport` for no answer, `1.9.0`, `4.0.2`, `4.1.0`, and for `2.0.0`, `2.0.1`, `3.5.2`, `4.0.0`, `4.0.1`, `1.0.6` and garbage.
  - The golden 56-byte record from the firmware test decodes to its inputs.
  - A reader whose `_ReadVersion` gets `1.9.0` sends the mode request and stores the second answer.
  - With `switch=False`, it sends nothing.
  - A 56-byte reply from a board known as `4.0.2` is parsed and ACKed before any mode request goes out.

**`test_dfm.py`:**
- **Change the defaults:** `MakeDFM(version="4.0.2")` and `MakeProbedDFM`.
- **Remove:**
  - `test_old_firmware`;
  - `test_contact_counter_not_sent_to_4_0_0`;
  - `test_2_0_1_board`;
  - `test_contact_counter_needs_4_0_1`.
- **Rewrite:**
  - `test_3_5_0_and_4_0_0_boards` → a 4.0.2 board, plus a refused-board test (no commands, one ERROR, listed by the Compatibility Check, skipped by the reader);
  - `test_old_firmware_refused`;
  - `test_1_0_5_board_listed_with_each_reason`;
  - `test_older_firmware_only_at_interval_changes` → a 1.0.5 board.
- **Edit:**
  - `test_1_0_5_board` (drop the `DFMSubType` assert);
  - `test_1_0_5_board_refuses_what_it_would_misread`;
  - `test_probe_error_masked_once_on_1_0_5`;
  - `test_v4_records_from_a_board_read_as_older`;
  - `test_error_bits_named_once…`.
- **Add:**
  - A board answering `1.9.0` gets no instruction, and after three failed switches one ERROR.
  - A version change from `1.9.0` to `4.0.2` resends the instruction and Linkage.
  - A recording board that sends 56-byte records keeps them, switches, and resends.
  - A 1.0.5 No Ack is reported while not recording.

**`test_program.py`:** the expected "needs firmware" texts (247-248, 356-363), `test_firmware_needed` (325-338), and the `MakeDFM` default (418).

## Bench checks

Boards:

- one 1.0.5 board;
- two DFMs flashed with 4.0.2;
- one test board left on 3.5.2 or 4.0.1;
- a test signal or a finger on at least two Wells.

**B1 – Older MCUs.** Run it twice, once for each group in [Situation](#situation): V1.61 (which also stands for V1.0.7 and `master`), then `Pi4Dev`. If a lab still runs v1.0.5, repeat the V1.61 run with it; only its serial timeout differs. On one bus, a 1.0.5 board and a 4.0.2 board:
- Find DFM shows both.
- Under `Pi4Dev`, the 4.0.2 board's records show no P Type bit. It answers the version request that a 1.0.5 board logs as an unknown command.
- A 30-minute recording with the open-loop, closed-loop with hold and max-on, and fixed-interval Programs that release used on 1.0.5 boards:
  - both boards' LEDs behave the same to the same touch;
  - the data files hold the same columns;
  - the 4.0.2 board's file has no duplicate or missing indices, and no No Ack error bit in steady state.

**B2 – PyMCU 4.0.2, mixed bus.** The 1.0.5 board, both 4.0.2 boards and the 3.5.2/4.0.1 board:
- Find DFM shows `1.0.5`, `4.0.2`, `4.0.2`, and an ERROR for the test board.
- The Compatibility Check lists the test board, so Run Program refuses until it is unplugged.
- With it unplugged, OptoTest 1 to 7 behave as [FirmwareCompatibility.md](FirmwareCompatibility.md) describes. OptoTest 4 to 7 are refused for the 1.0.5 board only.
- The 1.0.5 board's P Type box is never ticked.

**B3 – Restart.** Power-cycle a 4.0.2 board 10 minutes into a recording:
- one restart ERROR;
- the board answers `4.0.2` again within two read rounds;
- its instruction is resent, and its records carry the instruction number again;
- the gap in its index is at most a few records and is reported.

**B4 – Timing.** On a scope, the request-to-reply time:
- 15 to 16 ms in 1.0.5 mode;
- 5 to 6 ms in Paradigm mode.

**B5 – Moved without a power cycle.** Move a 4.0.2 board that a PyMCU 4.0.2 MCU has switched straight to an older MCU, without switching it off and on.
- Expected: the older PyMCU fails to drive it, as with any 4.x board.
- After a power cycle it works.
- Record what each older release shows, for the user docs.

## Numbers

| Figure | Value |
|---|---|
| Ring | 99,060 bytes |
| 1.0.5-mode capacity | 1,768 records, 5.9 min (1.0.5: 1,500) |
| Paradigm-mode capacity | 780 records, 2.6 min |
| Largest 1.0.5-mode reply | 60 × 56 = 3,360 bytes, within `COBSBUFFERSIZE` 3,693 |
| Firmware data use, 4.0.1 | 121,746 of 131,072 bytes |
| Reply delay | 15 ms in 1.0.5 mode; 5 ms in Paradigm mode |
| Records lost at a switch | Those captured since the last ACK: none at Find DFM; usually 0 to 1 after a restart |

## Out of scope

- pyflic. It reads every data file PyMCU has written, and the files don't change.
- The Environmental Monitor (ID 99).
- The I2C (V2) DFM and the OptoLid's own legacy fields.
- Fine mode (4.1.0), apart from the notes above.
- Turning a board back to 1.0.5 mode without a power cycle.
