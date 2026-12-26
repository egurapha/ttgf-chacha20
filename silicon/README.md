# ChaCha20 silicon measurements

One TTGF26b ASIC (project 39) passed the RFC 8439 block test and multi-block
encryption and decryption at 35 MHz. Testing stopped at the design target.
The maximum operating frequency was not measured.

The TTDBv3 demo board ran firmware 3.1.2. Its RP2350B generated the project
clock and captured pin transitions using PIO and DMA. The rates below
include block boundaries and exclude configuration and USB transfers.

## Parallel interface

All 75,288 output bytes matched the [Python reference](../test/chacha20_ref.py)
across nine clock frequencies from 5 to 35 MHz.

| HOLD_SEL | VALID width at 35 MHz | Clocks per 64-byte block | Throughput at 35 MHz |
| ---: | ---: | ---: | ---: |
| 0 | 28.57 ns | 275 | 8.15 MB/s |
| 1 | 57.14 ns | 338 | 6.63 MB/s |
| 2 | 85.71 ns | 401 | 5.59 MB/s |
| 3 | 114.29 ns | 464 | 4.83 MB/s |

The first `GEN` byte appeared 88 clocks after the ASIC accepted the block
count. With `HOLD_SEL = 0`, each block took 63 intervals of three clocks
plus an 86-clock gap to the next block. `CRYPT` matched this rate when
the host scheduled each subsequent write on the same clock edge as the
previous output.

A separate 140 MS/s capture at 35 MHz tested `HOLD_SEL` settings 0 and 1.
Reading on the first sample with VALID high produced 252 errors in 16,384
bytes. Delays of 7.14, 14.29 and 21.43 ns each yielded zero errors.
For `HOLD_SEL = 0`, sample near the midpoint of VALID, about 14 ns after
the rising edge.

## UART

All 2,276 bytes captured at six frequencies from 5 to 35 MHz matched the
reference. No framing errors occurred.

| Operation at 175,000 baud (8N1) | Clocks between TX frames | Throughput |
| --- | ---: | ---: |
| `GEN` | 2,002 | 17.48 kB/s |
| `CRYPT`, 20 bit periods between input frames | 4,000 | 8.75 kB/s |
| `CRYPT`, 11 bit periods between input frames, full duplex | 2,200 | 15.91 kB/s |

After frequency changes, the demo board sometimes transmitted before the
project clock started. All 120 startup trials passed with reset held for
1 ms after clock configuration and a 2 ms delay before transmission.

## Test data

[Hardware test procedure](TESTING.md) · [Parallel](results/parallel.csv) ·
[Sampling offsets](results/phases.csv) · [UART](results/uart.csv) ·
[Startup](results/guard.csv)

UART operation IDs 0, 1 and 2 denote keystream generation, encryption and
decryption. Parallel sample indices include the receiver's input latency.
