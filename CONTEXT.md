# FLIC optogenetics

PyMCU runs experiments on DFMs, feeding monitors with twelve wells. Each well's signal can trigger a light on the OptoLid according to a Program. These terms are shared by Program files, PyMCU, the DFM firmware and the data files.

## Hardware

**DFM**:
A feeding monitor board with twelve Wells and an OptoLid, identified by the number set on its two ID dials.
_Avoid_: Board, slave

**MCU**:
The Raspberry Pi running PyMCU, which runs the Program, polls the DFMs and writes the data files.
_Avoid_: Master, host (in user-facing text)

**Well**:
One of a DFM's twelve feeding sites, named in row-major order 1A, 1B, 2A, 2B, and so on, each with its own LED on the OptoLid.
_Avoid_: Channel

**Environmental Monitor**:
The board with ID 99 that records temperature, humidity and light and switches relays and output pins.
_Avoid_: EnvMon, EVM (in user-facing text)

**Dual-mode firmware**:
DFM firmware 4.0.2 and later, which starts in 1.0.5 mode and runs Paradigms only once PyMCU has switched it.

**1.0.5 mode**:
The state a dual-mode DFM starts in. On the bus it can't be told from a 1.0.5 board, except that it answers the version request with `1.9.0`.
_Avoid_: Legacy mode, compatibility mode

**Paradigm mode**:
The state PyMCU 4.0.2 switches a dual-mode DFM to, in which it takes the Paradigm instruction and sends 127-byte Status records.
_Avoid_: v4 mode

## Programs

**Program**:
A text file that defines an experiment: when it starts, how long it runs, and the Intervals each DFM steps through.

**Interval**:
A timed step of a DFM's Program that sets dark running, the Thresholds, the Paradigm and the Paradigm's parameters for all twelve Wells.

**Dark running**:
An Interval setting that turns off the DFM's four indicator LEDs. It does not affect the OptoLid.
_Avoid_: Dark mode, dark state

**Cycle**:
One pass through all of a Repeating Program's Intervals; the first pass is Cycle 1.

**Paradigm**:
A named, configured recipe in a Program that decides when a Well's LED turns on. It has a Paradigm type, the light settings and the type's settings, for example "PR10". One Paradigm applies to all Wells of a DFM during an Interval.
_Avoid_: Mode, behavior, inferring the paradigm from which settings are zero

**Paradigm type**:
The rule a Paradigm follows: OpenLoop, ClosedLoop, FixedInterval, NonFeeding, ProgressiveRatio or FixedRatio.
_Avoid_: Schedule (overloaded)

**Threshold**:
The signal level above which a Well counts as in contact with the food. Instead of a Threshold, a Well can be set On or Off for an Interval, whatever the Paradigm.

**Linkage**:
A grouping of Wells whose LEDs turn on together when any Well in the group is turned on.

## Fly behavior

**Contact time**:
The time a Well's signal spends above its Threshold, measured in milliseconds.
_Avoid_: Licks (the DFM does not detect individual licks)

**Event**:
One feeding bout at a Well. It starts when the Well's signal rises above its Threshold, unless an Activation is in progress, and it ends once the signal has stayed below the Threshold for the Event gap. A bout that starts during an Activation is not an Event, even if it carries on after the Activation ends. Progressive ratio and fixed ratio count Events when their Counter is Events; Acclimation counts Activations.
_Avoid_: Lick, interaction, signal

**Event gap**:
How long a Well's signal must stay below its Threshold before the current Event ends, so a flickering signal is not counted as several Events.

## Optogenetic response

**Activation**:
One LED on-period that a Paradigm starts at a Well. It is not necessarily a reward, because the stimulus can be aversive.
_Avoid_: Reward, trigger, light event

**Hold**:
How long a closed-loop Activation continues after contact ends.
_Avoid_: Decay

**Lockout**:
Under FixedInterval, the time from the start of an Activation during which no new Activation can start.
_Avoid_: Delay, interval (Interval means a Program step)

**Requirement**:
What a Well must produce for its next Activation under progressive ratio or fixed ratio: milliseconds of Contact, or, with the Events Counter, a number of Events.
_Avoid_: Lick threshold, ratio threshold

**Counter**:
What a ratio Paradigm's Requirement counts: Contact (the default from PyMCU 4.0.1), the milliseconds of Contact outside the Well's own Activations, added up across bouts (DFM firmware 4.0.2; the rule of the old progressive ratio); or Events.
_Avoid_: Licks, lick-based (the DFM does not detect licks; what it counted then was milliseconds of Contact)

**Series**:
How a progressive ratio's Requirement grows: Arithmetic (a fixed step each time) or Exponential (the Richardson–Roberts series).
_Avoid_: Schedule

**Progressive ratio**:
A Paradigm whose Requirement grows after every Activation, following an arithmetic or exponential series.
_Avoid_: Increasing licks

**Fixed ratio**:
A Paradigm whose Requirement stays the same for every Activation.

**Acclimation**:
A Phase that can precede any Paradigm, during which a Well's LED follows simple closed-loop rules so the fly learns the association. It ends for each Well separately once that Well has had a set number of Activations.
_Avoid_: Training, pre-training

**Phase**:
Where a Well is in its Interval's sequence: Acclimation or Main.

## Data

**Status record**:
The snapshot a DFM reports for every 200 ms: Well signals, LED state and the Paradigm state of each Well.
_Avoid_: Packet (that is the transport unit)

**Scan**:
One pass of the DFM's converter over every Well, giving one reading per Well. The DFM compares the Threshold against the sum of a Well's recent Scans, so a Scan is the finest signal the DFM has.
_Avoid_: Sample, reading (ambiguous with the data file's rows)

**Tick**:
One millisecond of the DFM's clock, in which it decides once for every Well. Ticks are numbered from 0 within each Status record's 200 ms.
_Avoid_: Step (a progressive ratio setting, and the firmware's word for advancing a state machine), ms index

**Decision word**:
What the DFM concluded for every Well after a Tick: whether it is in contact, whether its own Paradigm lights it (before Linkage), and whether an Event is in progress.
_Avoid_: State bits, flags

**Fine block**:
What a Status record becomes in Fine mode: the record plus every Scan and every change of the Decision word during its 200 ms.
_Avoid_: Fine packet, big record

**Fine mode**:
A DFM state that PyMCU sets for one DFM per bus for the length of a recording, in which the DFM reports Fine blocks instead of Status records. The Program file asks for it with `FineData`.
_Avoid_: High-rate mode, streaming, debug mode

**Baseline**:
The resting signal a Well's Threshold is measured from. PyMCU adds it to the Program's Threshold before sending an instruction; the DFM never sees it. With `Baseline: Yes` it is the Starting baseline for the whole recording, with `Baseline: Adaptive` it follows the Tracked baseline, and with `Baseline: No` it is 0.
_Avoid_: Offset, zero, resting level (pyflic's per-minute median)

**Starting baseline**:
The mean of a Well's first 10 Status records after the buffer reset that starts a recording, rounded to the nearest count.

**Floor**:
The 10th percentile of a Well's Status records in one minute of a recording. It ignores licks and feeding bouts unless contact fills more than 90% of the minute.
_Avoid_: Minimum, resting level

**Tracked baseline**:
PyMCU's running estimate of a Well's Baseline under `Baseline: Adaptive`. Each minute it moves towards that minute's Floor by at most the Program's rate, up or down, and stays within its cap of the Starting baseline.
_Avoid_: Adaptive threshold, drift correction

**Baseline in force**:
The Baseline behind the Thresholds of the instruction a DFM is running. It changes only when PyMCU sends an instruction. The data file's `BaselineSet` column names it, and the live plot shows it.

**Baseline set**:
The 12 Baselines of one DFM that PyMCU sent together, numbered from 1 for each DFM and recording: one row of the recording's `Baselines.csv`. A new set is made only when the Baselines change: the Starting baseline, a new Interval or Cycle under `Baseline: Adaptive`, or an adaptive update.
_Avoid_: Baseline columns, baseline row
