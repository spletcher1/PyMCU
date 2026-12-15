# One DFM firmware for old and new MCUs; PyMCU drives only 1.0.5 and 4.0.2

As of December 2026, every DFM in the field runs firmware 1.0.5 (DFMV3). Firmware 2.0.0 to 4.0.1 (DFMV3_V2) runs only on test boards. Every MCU in the field runs a PyMCU release up to the `Pi4Dev` branch (October 2024); later releases ran only on test MCUs.

Firmware 4.0.0 and 4.0.1 don't work with any of those PyMCU releases: they NACK the old instruction, and send 127-byte Status records where those releases expect 56 bytes. So a lab could not reflash its DFMs before updating its MCU.

DFM firmware 4.0.2 is dual-mode. It starts every power-up in 1.0.5 mode, which on the bus can't be told from a 1.0.5 board. It answers the version request with `1.9.0`. The 1.x releases never ask for the version, and `Pi4Dev` handles that reply exactly as it handles a 1.0.5 board's silence. PyMCU 4.0.2 switches it to Paradigm mode with a new request (0xF6), and only then sends Paradigm instructions. The plan is [v4-0-2-plan.md](../v4-0-2-plan.md).

At the same time, PyMCU 4.0.2 drops firmware 2.0.0 to 4.0.1, and refuses such boards with a message to reflash them.

## Considered and rejected

- **The DFM detects an old PyMCU because it never asks for the version.** `Pi4Dev` does ask. And the DFM has to answer status requests in one record size before it could know that a request isn't coming.
- **Store 127-byte records and convert them to 56 bytes when sending.** The 127-byte record has no frequency, pulse width or dark fields, and it carries averages, not the 128-scan sums 1.0.5 sends.
- **Keep the 3.5.2 light rules as a second engine.** The older MCUs only ever drove 1.0.5 boards, which have four reachable light rules. All four translate exactly into ClosedLoop and FixedInterval Paradigms, so one engine is enough.

## Consequences

- A DFM moved from a PyMCU 4.0.2 MCU to an older one must be switched off and on first.
- In 1.0.5 mode, a 4.0.2 board stays strict about ACKs and, like 1.0.5, doesn't report a ring overflow. It holds 1,768 records instead of 1,500. Everything else an older PyMCU can see matches 1.0.5.
- PyMCU loses its 47-byte instruction, the partial-ACK and error-bit branching for 3.5.x, the training flag, and the 4.0.0 Contact-counter refusal. The 1.0.5 path stays.
- The fine-mode plan (ADR 0003) builds on 4.0.2. Its request (0xF5) is an unknown command in 1.0.5 mode.
- Earlier ADRs stay as written; where they say "firmware before 4.0.0", read "1.0.5".
