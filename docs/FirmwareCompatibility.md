# DFM firmware and what PyMCU can run on it

Last updated: 2026-12-20 (PyMCU 4.0.2, DFM firmware 4.0.2)

PyMCU 4.0.2 drives two DFM firmwares: the 1.0.5 boards from 2021, and 4.0.2 or later. The DFM page shows each board's firmware. What a board can run depends on that firmware, so PyMCU checks a Program against every connected board when the file loads and again when Run Program is pressed, and names anything a board can't run. The test firmware 2.0.0 to 4.0.1 is refused ([below](#refused-firmware)). What the same DFMs do on an MCU with an older PyMCU is in [Which MCU drives which DFM](#which-mcu-drives-which-dfm). The Program file itself is described in [ProgramFormat.md](ProgramFormat.md); the protocol detail is in the `DFMV3_V2` firmware repo: `README.md` and `FIRMWARE_REFERENCE.md` for 4.0.2 and its two modes, and `FIRMWARE_VERSIONS.md` for how it differs from 1.0.5. For using the MCU from start to finish, see [UserGuide.md](UserGuide.md).

## Which MCU drives which DFM

Whether a DFM works depends on its firmware and on the PyMCU version of the MCU it is plugged into. This table covers DFM firmware 1.0.5 and 4.0.2 on PyMCU 1.0.6 and 1.0.7, the 2024 builds, 3.5.0 to 3.5.2, 4.0.0 and 4.0.1, and 4.0.2.

| PyMCU on the MCU | Firmware 1.0.5 | Firmware 4.0.2 |
| --- | --- | --- |
| 1.0.6 and 1.0.7 | Works | Works, as a 1.0.5 board |
| 2024 builds (About box: `Version: 2.0.0`) | Works | Works, as a 1.0.5 board |
| 3.5.0 to 3.5.2 | Works | Works, as a 1.0.5 board |
| 4.0.0 and 4.0.1 | Works | Works, as a 1.0.5 board |
| 4.0.2 | Works, with the Paradigm types 1.0.5 can run | Works, with every Paradigm type |

- **Firmware 1.0.5** works on every MCU. The name covers every DFM that doesn't answer the version request: firmware 1.0.5 and the later builds from the same `DFMV3` repo (1.0.6 onwards), which changed only the ID-dial settings. PyMCU shows them all as `1.0.5`.
- **Firmware 4.0.2** works on every MCU. On an MCU older than PyMCU 4.0.2 it does what a 1.0.5 board does; on PyMCU 4.0.2 it runs Paradigms. Switch it off and on when you move it from PyMCU 4.0.2 to an older MCU.
- **PyMCU 1.0.6 and 1.0.7** talk to DFMs in the same way, as did 1.0.5. 1.0.6 is the release whose About box reads `1.0.6b` or `1.0.61` (2022 to 2024); 1.0.7 followed it in May 2024.
- **The 2024 builds** are the Raspberry Pi 4 and 5 builds of late 2024 (branches `Pi4Dev`, `tmpPI5` and `PI4Pulser`), whose About box reads `Version: 2.0.0`. They send their newer 47-byte instruction only to a DFM that answers exactly `2.0.0`, so a 4.0.2 board, which answers `1.9.0`, gets the 41-byte instruction of 1.0.5.
- **PyMCU 4.0.0 and 4.0.1** were never tagged, but were packaged and installed on some MCUs. They ask for the version once when they find a DFM (again only if the reply is garbled) and take silence as 1.0.5. They read `1.9.0` as below 4.0.0, so they drive a 4.0.2 board in 1.0.5 mode as a 1.0.5 board.

What each PyMCU version does on the bus:

| | PyMCU 1.0.6 and 1.0.7 | PyMCU 3.5.0 to 3.5.2 | PyMCU 4.0.2 |
| --- | --- | --- | --- |
| Asks for the version | Never | Once, when it finds the DFM | Up to 3 times, when it finds the DFM |
| Instruction it sends | 41 bytes | 41 bytes to firmware below 2.0.0 | 41 bytes to 1.0.5; the 63-byte Paradigm instruction in Paradigm mode |
| Records it reads | 56 bytes | 56 bytes | 56 bytes from 1.0.5; 127 bytes in Paradigm mode |
| Firmware on the DFM page | Not shown | `1.0.5` or `1.9.0` | `1.0.5` or `4.0.2` |
| Data file | 27 columns | 27 columns | 91 columns ([below](#data-files-from-earlier-versions)) |

What the two that ask make of the answer:

| Answer to the version request | PyMCU 3.5.0 to 3.5.2 | PyMCU 4.0.2 |
| --- | --- | --- |
| None (firmware 1.0.5) | Firmware 1.0.5 | Firmware 1.0.5, once 2 requests in a row go unanswered. Asked again when Run Program is pressed |
| `1.9.0` (4.0.2 in 1.0.5 mode) | Below 2.0.0, so driven as 1.0.5 | Sent the mode request, then asked again |
| `4.0.2` (4.0.2 in Paradigm mode) | 3.5.1 and 3.5.2 refuse it; 3.5.0 has no check and can't read it | Driven in Paradigm mode |

Both ask again when a DFM doesn't acknowledge an instruction, and PyMCU 4.0.2 also when a DFM's records arrive in the other size.

These pairings were checked against the code of each PyMCU release and of firmware 4.0.2, and by the unit tests of both ([Checking a build](#checking-a-build)). The bench checks that run a 4.0.2 board on older MCUs (B1 to B5 in [v4-0-2-plan.md](v4-0-2-plan.md)) have no results recorded yet.

### Firmware 1.0.5 on each MCU

- **On PyMCU 1.0.6 and 1.0.7.** The pairing both were written for. The MCU sends the 41-byte instruction with the Interval's dark setting, frequency, pulse width, decay, delay, max time on and Thresholds, reads 56-byte records (up to 60 per reply), and acknowledges a reply when every record in it passes its checksum.
- **On PyMCU 3.5.0 to 3.5.2.** The DFM doesn't answer the version request, and the MCU takes that as 1.0.5. From there it is driven as on 1.0.6. The request makes the DFM report an unknown command (P Type) in its next record; PyMCU 3.5.1 and 3.5.2 keep that one report off the DFM page, and 3.5.0 shows it.
- **On PyMCU 4.0.2.** The DFM doesn't answer two version requests in a row, and the MCU takes that as 1.0.5. It gets the 41-byte instruction, built from the old settings PyMCU derives from each Paradigm, and plain acknowledgements. The mode request and the Paradigm instruction go only to a DFM that has answered `1.9.0` or `4.0.2`, which a 1.0.5 board never does. It runs OpenLoop, ClosedLoop and FixedInterval; the rest is refused ([Which firmware runs what](#which-firmware-runs-what)). Its data file has the 91 columns, with `NA` in the Paradigm columns.

### Firmware 4.0.2 on each MCU

- **On PyMCU 1.0.6 and 1.0.7.** The MCU never asks for the version and can't send the mode request, so the DFM stays in 1.0.5 mode. It takes the 41-byte instruction and sends 56-byte records, and the MCU can't tell it from a 1.0.5 board. The data file is the same.
- **On PyMCU 3.5.0 to 3.5.2.** The DFM answers the version request with `1.9.0`. That is below 2.0.0, so the MCU sends the 41-byte instruction and the DFM stays in 1.0.5 mode. The DFM page and the MCU's messages show firmware `1.9.0`. Everything else is as for a 1.0.5 board, without the P Type report, as this DFM knows the request.
- **On PyMCU 4.0.2.** The MCU switches the DFM to Paradigm mode when it finds it, and then sends Paradigm instructions and reads 127-byte records. The detail is in [Firmware 4.0.2 on old and new MCUs](#firmware-402-on-old-and-new-mcus).
- **Moved from PyMCU 4.0.2 to an older MCU without switching it off and on,** the DFM is still in Paradigm mode, which no older MCU can drive:
    - PyMCU 1.0.6 and 1.0.7 list it at Find DFM, as it acknowledges the buffer reset, but it sends 127-byte records where they expect 56. Every read fails (`Packet size mismatch`), so its status is Error and it runs no instruction. With `Baseline: Yes`, which is the default, the Program then never starts: these releases wait for every DFM's baseline before they record, so nothing is recorded from any DFM while this one is connected.
    - The 2024 builds also expect 56-byte records, so every read of the DFM fails with `Packet size mismatch`.
    - PyMCU 3.5.1 and 3.5.2 refuse it: one Error, `DFM 5 runs firmware 4.0.2, which needs PyMCU 4.0.0 or later`, and then they neither read it nor send it anything.
    - PyMCU 3.5.0 has no such check: its reads of the DFM fail with `Packet size mismatch`. With `Baseline: Yes` this blocks every recording, as on PyMCU 1.0.6 and 1.0.7.
    - PyMCU 4.0.0 and 4.0.1 drive it in Paradigm mode, as they drove their own test firmware. If it restarts, though, it comes back in 1.0.5 mode, which these releases can't switch, so it runs as a 1.0.5 board until it is switched off and on.

    Switch the DFM off and on, then run **Find DFM** again.

## Which firmware runs what

Under PyMCU 4.0.2:

| Paradigm type or setting | 1.0.5 | 4.0.2 |
| --- | --- | --- |
| OpenLoop, ClosedLoop, FixedInterval | Runs | Runs |
| NonFeeding | **Refused** | Runs |
| Acclimation | **Refused** | Runs |
| ProgressiveRatio, FixedRatio (counting contact or Events) | **Refused** | Runs |
| Times above 65,535 ms | **Refused** | Runs |
| FixedInterval with `ActivationMs` 0, `LockoutMs` 0, or `ActivationMs` above `LockoutMs` | **Refused** | Runs |
| EventGapMs | Ignored | Used |

Firmware 1.0.5 runs its own version of the rules it supports, from the old decay, delay, max-time-on and pulse-width settings that PyMCU derives from each Paradigm. It doesn't know the non-feeding encoding and would run fixed interval instead, with no warning, and its times are two bytes, which is why PyMCU refuses those for that board rather than sending them. For the same reason it refuses the FixedInterval settings 1.0.5 would run as something else: `LockoutMs` 0 runs as closed loop, `ActivationMs` 0 as 1000 ms, and an `ActivationMs` above `LockoutMs` is cut to the lockout. Under OpenLoop, 1.0.5 gets every threshold but `Off` as `On`, as OpenLoop ignores signal levels; sent as a level, 1.0.5 would light the LED only during contact. Old-style Interval lines are translated to Paradigms when the file loads; the old progressive-ratio and training encodings of firmware 2.0.0 are refused at load (ADR 0001), and ProgramFormat.md shows how to rewrite them with the contact counter, which reproduces them on 4.0.2.

A V2 (I2C) DFM gets the same old settings, OpenLoop's `On` included, and is refused only the ratio types and Acclimation.

In Paradigm mode a board sends at most 27 records per reply, so that 1.0.5 boards on the same bus, which hear every reply, aren't overrun.

## Firmware 4.0.2 on old and new MCUs

Firmware 4.0.2 is dual-mode: one build works with every MCU. Why it was done this way is in [adr/0007](adr/0007-one-firmware-for-old-and-new-mcus.md).

- **1.0.5 mode.** The board starts every power-up in 1.0.5 mode. It answers the version request with `1.9.0`, takes the 41-byte instruction of firmware 1.0.5, sends 56-byte records (up to 60 per reply) and replies 15 ms after a request. It runs the old instruction as the equivalent ClosedLoop or FixedInterval Paradigm, which lights the LEDs exactly as 1.0.5 does.
- **On an older MCU.** PyMCU releases before 4.0.2 drive a board in 1.0.5 mode as a 1.0.5 board: the oldest never ask for the version, and the later ones read `1.9.0` as 1.0.5 ([Firmware 4.0.2 on each MCU](#firmware-402-on-each-mcu)). Apart from that answer, the differences an MCU can notice are small (the firmware repo's `FIRMWARE_VERSIONS.md` lists them all): it releases records only when the next request is an ACK, and it holds 1,768 records (5.9 min) instead of 1,500. Like 1.0.5, it doesn't report a full record store.
- **Paradigm mode.** PyMCU 4.0.2 sends a board that answers `1.9.0` the mode request (0xF6) when it reads the board's version: at Find DFM, between reads when the board has restarted, and at Run Program for a board it took for 1.0.5 because its replies were lost. The board drops the records it hasn't sent yet, at most one read's worth, and carries on its record counter. From then on it answers `4.0.2`, takes the Paradigm instruction, sends 127-byte records (up to 27 per reply), replies after 5 ms and holds 780 records (2.6 min).
- **Until it switches,** PyMCU sends the board no instruction, and tries the switch again at each version read. After 3 tries (or 10 s) it posts one Error, `DFM 4 hasn't acknowledged its switch to Paradigm mode (3 tries over N s). Still trying.`, and a Notice when it succeeds, `DFM 4 acknowledged its switch to Paradigm mode after N s.`
- **Back to 1.0.5 mode** only by switching the board off and on. **Moving a DFM from an MCU with PyMCU 4.0.2 to an older one, switch it off and on first:** an older MCU can't read Paradigm-mode records.
- **A restart during a recording** puts the board back in 1.0.5 mode. PyMCU then gets 56-byte records from a board it read as 4.0.2, and posts a Notice: `DFM 4 sent 1.0.5 records, but its firmware was read as 4.0.2. Reading its version again.` It keeps the records, however early in the recording the restart comes, the version read switches the board back, and PyMCU sends it its instruction and Linkage again. If the board holds more records than one reply takes, PyMCU reads them all before it switches it. The restart is reported as for any board. Records the DFM captured between the last acknowledgement and the switch are lost and show as a gap in `Index`; usually that is one record or none.

## Refused firmware

The test firmware 2.0.0, 2.0.1, 3.5.0 to 3.5.2, 4.0.0 and 4.0.1 ran only on lab test boards, and PyMCU 4.0.2 doesn't drive it, nor any other version it doesn't know. Such a board gets one Error message, `DFM 5 runs firmware 4.0.1, which this PyMCU doesn't drive. Reflash it with DFM firmware 4.0.2, then run Find DFM again.`, and is then sent nothing and not read. The version reply has no checksum, so PyMCU refuses a board only once the same answer has come twice. The Compatibility Check lists it, `DFM 5 (firmware 4.0.1): reflash it with DFM firmware 4.0.2, then run Find DFM again`, so no Program starts while it is connected. Reflash it with 4.0.2, or unplug it, and run **Find DFM** again.

## What PyMCU refuses, and where you see it

- **When the file loads.** A problem stops the load and names the line, for example `Line 12: PulseWidth must be shorter than one period (25 ms at 40 Hz)`, in a message box and on the Messages page.
- **After it loads.** A Compatibility Check box lists each connected board that can't run the Program, with the reason and the firmware it needs, for example `DFM 7 (firmware 1.0.5) can't run: the NonFeeding Paradigm type needs DFM firmware 4.0.2; times above 65535 ms need DFM firmware 4.0.2`. It also lists refused boards, a 4.0.2 board that hasn't switched yet, `DFM 2 (firmware 1.9.0) hasn't switched to Paradigm mode yet: try again shortly, or switch it off and on`, and a board whose version couldn't be read at Find DFM, `DFM 3: its firmware version hasn't been read yet: try again shortly, or run Find DFM again`. PyMCU asks such a board again about once a second.
- **Run Program.** PyMCU first asks every board shown as `1.0.5` for its version again: a 4.0.2 board whose version replies were lost at Find DFM would otherwise run the Program in 1.0.5 mode, with nothing to show it. One that answers now is switched to Paradigm mode, with a Notice, `DFM 4 answered as firmware 4.0.2. It had been taken for firmware 1.0.5, as its version replies were lost.` Then the same check runs again, because a board may have been swapped, and the Program doesn't start while the list isn't empty.
- **While a Program runs.** If a board turns out only then to be unable to run an Interval, the Interval isn't sent: the board keeps its last instruction and an Error message says why, for example `DFM 7 (firmware 1.0.5) can't run this Interval: Acclimation needs DFM firmware 4.0.2`.

## Testing the opto rules

Each `OptoTest` program in `FLICPrograms` runs one Paradigm type on every connected DFM for 10 minutes, with thresholds of 50 above baseline (`On` for open loop). They are written in the Paradigm format, and the comment at the top of each file explains the rule, its settings, what to do and what to see. Updates don't install `FLICPrograms`; copy the files to an MCU with **Programs → Custom → Get (USB)**. The baseline is the average of each Well's first 10 readings after the recording starts (about 2 s), and a DFM gets its instruction only once its baseline is done, so the LEDs stay off for the first few seconds of every run, open loop included.

| Program | Paradigm | Touch one Well and expect | Firmware |
| --- | --- | --- | --- |
| `OptoTest1_OpenLoop` | OpenLoop, all Wells On | All LEDs on a few seconds after the start, and staying on whatever you do | Any |
| `OptoTest2_ClosedLoop` | ClosedLoop, HoldMs 1000, MaxOnMs 5000 | On while touched and 1 s after; a hold goes off after 5 s | Any |
| `OptoTest3_FixedInterval` | FixedInterval, ActivationMs 2000, LockoutMs 10000 | 2 s on at a touch, then no new Activation for 10 s from its start | Any |
| `OptoTest4_NonFeeding` | NonFeeding, OnDelayMs 10000, MaxOnMs 2000 | Untouched Wells: 2 s on, 10 s off, repeating. A touched Well stays dark and lights 10 s after the touch ends | 4.0.2 |
| `OptoTest5_ProgressiveRatio` | ProgressiveRatio, Counter Events, ActivationMs 1000, Step 2, Cap 20 | Separate bouts: 1 s of light after the 1st, then after 3 more, 5 more, 7 more... | 4.0.2 |
| `OptoTest6_TrainingFirst` | FixedRatio 1, Counter Events, with Acclimation 3, ActivationMs 1000 | The first 3 bouts light while touched and 1 s after; from the 4th, 1 s per bout | 4.0.2 |
| `OptoTest7_ContactRatio` | ProgressiveRatio, Counter Contact, ActivationMs 1000, FirstRequirement and Step 1000, Cap 10000 | Hold a Well: 1 s of light after 1 s of contact, then after 2 s more, 3 s more ... up to 10 s; contact while lit doesn't count | 4.0.2 |
| `OptoLidOutputTest` | OpenLoop, one Well On per Interval | Each LED alone for 1.2 s in Well order, then all off, then all on, repeating | Any |

None of these Programs has yet been checked on the bench with firmware 4.0.2. The 3.x versions of programs 1 to 4 were checked with test firmware 3.5.1 on 2026-10-16, and OptoTest 7's timing was checked against the firmware's own code (`LEDControl.c`) on a PC. The DFM's own record of its LEDs is in the data file's `OptoCol1` (Wells 1 to 12 as bits 0 to 11) and `OptoCol2`. Records are 200 ms snapshots, so an on-period shorter than that may not show.

## What the DFM page shows for each firmware

- **Firmware.** `1.0.5` for a board that doesn't answer the version request twice in a row (none of that generation do; one lost reply doesn't count), `4.0.2` for a board in Paradigm mode, and `1.9.0` for a 4.0.2 board that hasn't switched yet.
- **Error boxes.** Firmware 1.0.5 reports a missed acknowledgement on bit 1, and has no Overflow bit: its page shows No Ack for bit 1 and hides bit 0. A 4.0.2 board in 1.0.5 mode shows the same, and doesn't report a full record store either. In Paradigm mode No Ack is bit 0 and Overflow bit 1. The other six boxes mean the same on both firmwares. On a 1.0.5 board the version requests themselves raise P Type (PyMCU asks twice before it takes a silent board for 1.0.5); PyMCU clears those reports from the page and from Messages (at most 3 records, read within 30 s of the requests), so a ticked P Type box is a real unknown command, with one exception: a 1.0.5 board with ID 49 or 52 can show P Type when another board on the bus answers the version request, as the answer (`1.9.0` or `4.0.2`) starts with the byte 49 or 52, which that board takes for a request addressed to it. That report is harmless, and PyMCU doesn't clear it. The data file's `Error` column keeps the byte as the DFM sent it, so a record made just after a version request can show 4 there. From 4.0.2, DMA Rx also reports a receive overrun, after which the DFM recovers.
- **Data file.** The same columns for both firmwares. The Paradigm columns (Interval, Cycle, Paradigm, phases, Activations, requirements) are filled only for records from 4.0.2 boards, and are `NA` for 1.0.5 boards.

## Data files from earlier versions

[DataFileColumns.md](DataFileColumns.md) describes the files PyMCU 4.0.2 writes, which are the same as PyMCU 4.0.1's. Earlier files differ as follows; pyflic reads them all.

| Header | Written by | New columns |
|---|---|---|
| 27 columns, ending `Index` | PyMCU 3.x | Absent. Wells in Acclimation under firmware 2.0.0 and later had 65,536 added to their `W` value. Subtract it if `W` > 1023. |
| 91 columns, ending `BaselineSet`, with `NA` throughout the 63 Paradigm columns | PyMCU 4.0.1 and later with firmware 1.0.5; PyMCU 4.0.1 with firmware 2.0.0 to 3.5.2 | Paradigm columns `NA`; `BaselineSet` filled, with `Baselines.csv`. `W` values are clean. |
| 91 columns with values | PyMCU 4.0.1 with firmware 4.0.0 or 4.0.1; PyMCU 4.0.2 with firmware 4.0.2 | Present, with `Baselines.csv`. |
| 102 columns, ending `Baseline12` | Development builds of PyMCU 4.0.0, 1 to 15 November 2026 | Each row's 12 Baselines in `Baseline1`–`Baseline12` instead of `BaselineSet`; no `Baselines.csv`. |
| 90 columns, ending `OnMs12` | PyMCU 4.0.0 | No `Baseline` columns. With `Baseline: Yes` the baseline was the mean of each Well's first 10 records. |

- Files written by PyMCU 4.0.0 before 10/16/2026 23:30 (development builds only) wrote missing values as empty fields instead of `NA`, and baseline records with an empty `Interval` instead of 0. Treat empty and `NA` the same, and treat an empty `Interval` at the start of a recording as 0.
- PyMCU before 4.0.1 truncated a running mean at every record for the Starting baseline, instead of rounding the mean of the first 10 records, so a baseline could come out up to 4 counts low.
- With firmware 1.0.5, a record doesn't carry the number of the instruction it ran, so `BaselineSet` takes the set of the last instruction the DFM acknowledged, which can be one read (up to 4 s) late. Its `Dark`, `OptoFreq` and `OptoPW` come from the record itself, as the DFM sent them.

`Program.txt` from earlier versions:

- Before PyMCU 4.0.1, a ratio Paradigm's line has no `Counter`: those Paradigms counted Events.
- Before PyMCU 4.0.1, a recording started again with a Program already used by an earlier one has baseline + threshold in its Interval lines instead of the Program's thresholds.
- Before PyMCU 4.0.1, Circadian Intervals were listed like Linear ones, so a Circadian `Program.txt` from those builds can leave out the Intervals that start later in the day than the recording lasted, even one that was running, and its times count from the Start Time instead of midnight.
- Recordings made before PyMCU wrote the Paradigm first have `Dark` or `Lit` before the Paradigm name. pyflic reads both orders; a parser of your own should too.

## Checking a build

`python -m unittest discover -s tests` on a PC runs the tests that pin the 41-byte (1.0.5) and 63-byte (Paradigm) instruction frames, the mode request, the version handling (which versions are driven, switched or refused), the 56- and 127-byte records, the refusals above and the Program file checks. They need no hardware.
