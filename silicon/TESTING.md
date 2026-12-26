# Hardware test procedure

Use a TTGF26b ASIC breakout and a TTDBv3 demo board in `ASIC_RP_CONTROL`
mode. The [reference measurements](README.md) used firmware 3.1.2. Connect
the board by USB with the factory test selected. Close other serial sessions
and leave PIO2 and the project GPIO pins available.

## Run the tests

From the repository root, use Python 3.10 or later. Replace `/dev/ttyACM0`
with the port reported by `mpremote`.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r silicon/requirements.txt
python -m mpremote connect list
python silicon/run_tests.py --port /dev/ttyACM0
```

The runner loads MicroPython scripts into RAM, selects project 39 and
tests clock frequencies from 5 to 35 MHz. Each suite restores the factory
test on completion. If USB disconnects mid-test, power cycle the board
before retrying.

| Suite | Coverage |
| --- | --- |
| `parallel` | 260 transactions, four hold settings, first-byte latency, error handling and 24 round trips |
| `phases` | 32 captures at 140 MS/s, 16,384 bytes at four sampling offsets |
| `uart` | 17 captures, including a 512-byte keystream and two 129-byte round trips |
| `guard` | 120 UART startup trials at 10, 20 and 35 MHz |

Use `--suite uart` to run a single suite. A successful full run prints
four PASS lines. Failures return a nonzero exit code.

## Verify the results

The runner writes logs and CSVs to a new directory under `silicon/runs/`.
Use `--output` to specify a new directory elsewhere. To verify saved logs
without hardware, supply the original run directory.

```sh
python silicon/run_tests.py --replay silicon/runs/YYYYMMDD-HHMMSS
```

The runner checks case coverage against the [reference CSVs](results/)
and computes expected bytes with the [Python model](../test/chacha20_ref.py).
Seed zero selects the RFC 8439 block vector with counter 1. Other seeds
produce deterministic test inputs. Round trips use ciphertext captured
from the ASIC.

The phase test records errors at the first sample with VALID high. This
count can vary between runs. All three later offsets must be error-free.

The sampler and project clock share a timebase. Parallel throughput uses
the interval between the first bytes of consecutive blocks. UART throughput
uses the interval between TX start bits. The `elapsed_us` field includes
the idle time at the end of the capture.
