"""Run the TTGF26b board suites or verify a previous capture directory."""

import argparse
import csv
import subprocess
import sys
from collections import Counter
from datetime import datetime
from itertools import groupby
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "test"))
from chacha20_ref import chacha20_crypt

# Load in order into one MicroPython namespace without copying files to flash.
MODULES = {
    "parallel": ["parallel"],
    "phases": ["parallel", "sampling"],
    "uart": ["uart"],
    "guard": ["uart"],
}


def expected(seed, n, op):
    if seed == 0:
        key = bytes(range(32))
        nonce = bytes.fromhex("000000090000004a00000000")
        counter = 1
        data = bytes(i % 256 for i in range(n))
    else:
        buf = bytearray()
        for _ in range(48 + n):
            seed = (25173 * seed + 13849) % 65536
            buf.append(seed >> 8)
        key, nonce = buf[:32], buf[32:44]
        counter = int.from_bytes(buf[44:48], "little")
        data = buf[48:]
    if op == 2:
        return data  # the board fed the encrypted bytes back to the ASIC
    return chacha20_crypt(key, counter, nonce, data if op else bytes(n))


def differences(actual, reference):
    return abs(len(actual) - len(reference)) + sum(a != b for a, b in zip(actual, reference))


def parallel_row(z):
    mhz, hold, op, seed, n, lag, count, first, fall, err, bad, unstable = map(int, z[1:13])
    widths, gaps = z[14:16]
    data = bytes.fromhex(z[16])
    errors = differences(data, expected(seed, n, op))
    stride = max(hold, lag) + 3
    intervals = [] if n == 1 else [stride]
    if n > 64:
        intervals.append(86)
    last = first + (n - 1) * stride + (n - 1) // 64 * (86 - stride)
    ok = (count == n and not (errors or err or bad or unstable)
          and first in (89, 90) and fall == last - int(op != 0)
          and widths == str([hold + 1]) and gaps == str(intervals).replace(" ", ""))
    return [mhz, hold, ("GEN", "CRYPT", "DECRYPT")[op], seed, n, lag, count,
            first, fall, err, bad, unstable, widths, gaps, errors], ok


def phase_row(z):
    hold, seed, n, err = map(int, z[1:5])
    reference = expected(seed, 512, 0)
    counts = [differences(bytes.fromhex(v), reference) for v in z[5:]]
    # The first sample deliberately probes the edge. Check the later samples.
    ok = n == 512 and not err and len(counts) == 4 and not any(counts[1:])
    return [hold, seed, n, err, *counts], ok


def uart_row(z):
    mhz, op, n, seed, spacing, hz, us, status, size = map(int, z[1:10])
    raw = bytes.fromhex(z[10])
    bits = "".join(f"{x:08b}"[::-1] for x in raw)
    starts, data = [], bytearray()
    i = framing = 0
    while (i := bits.find("0", i)) >= 0:
        if i + 1900 >= len(bits):
            raise ValueError("Truncated UART frame")
        starts.append(i)
        data.append(sum(int(bits[i + 300 + j * 200]) << j for j in range(8)))
        framing += bits[i + 1900] != "1"
        i += 1901
    gaps = [y - x for x, y in zip(starts, starts[1:])]
    if not gaps:
        raise ValueError("Insufficient UART frames")
    widths = Counter(sum(1 for _ in group) for bit, group in groupby(bits) if bit == "0")
    errors = differences(data, expected(seed, n, op))
    ok = (len(raw) == size and hz == mhz * 1000000 and status == 16
          and not (errors or framing) and min(widths) == 200
          and min(gaps) == max(gaps) == (spacing * 200 if op else 2002))
    return [mhz, op, n, seed, spacing, hz, us, status, size, len(data), errors,
            framing, starts[0], starts[-1], min(gaps), median(gaps), max(gaps),
            min(widths), widths[200]], ok


def guard_row(z):
    held, mhz, op, seed, n, first, status = map(int, z[1:8])
    errors = differences(bytes.fromhex(z[8]), expected(seed, n, op))
    ok = held == 1 and not errors and status == 16 and abs(first - (109906 if op else 105991)) <= 3
    return [held, mhz, op, seed, n, first, status, errors, int(ok)], ok


# The published CSVs define the test cases and column names. Byte checks use
# the Python model independently of every recorded result.
SCHEMA = {
    "parallel": ("P", parallel_row, 6),
    "phases": ("E", phase_row, 2),
    "uart": ("U", uart_row, 5),
    "guard": ("V", guard_row, 5),
}


def verify(suite, log, out):
    prefix, decode, fields = SCHEMA[suite]
    with (HERE / "results" / (suite + ".csv")).open(newline="") as src:
        reader = csv.reader(src)
        header = next(reader)
        cases = Counter(tuple(row[:fields]) for row in reader)
    lines = log.read_text().splitlines()
    if not lines or not lines[-1].startswith("END"):
        raise ValueError(f"Incomplete capture in {log}")
    if suite == "parallel":
        required = {"BAD_CMD 1 0", "STICKY 1", "CLEAR 0", "ZERO 4 0 0 0", "ZERO 5 0 0 0"}
        required.update(f"ROUNDTRIP {h} {n} True" for h in range(4)
                        for n in (1, 63, 64, 65, 129, 257))
        if lines[0].startswith("BOARD "):
            required.add("LATENCY 88")
        if required.difference(lines):
            raise ValueError(f"Failed protocol or latency check in {log}")
    failures = 0
    total = 0
    with (out / (suite + ".csv")).open("w", newline="") as dest:
        writer = csv.writer(dest, lineterminator="\n")
        writer.writerow(header)
        for line in lines:
            if not line.startswith(prefix + " "):
                continue
            row, ok = decode(line.split())
            writer.writerow(row)
            cases[tuple(map(str, row[:fields]))] -= 1
            total += 1
            if not ok:
                print("Failed", suite, row)
                failures += 1
    if any(cases.values()):
        raise ValueError(f"Missing or unexpected {suite} test cases")
    if failures:
        raise ValueError(f"{failures} failures in {suite}")
    print(f"PASS {suite} ({total} cases)", flush=True)


def capture(port, suite, log):
    cmd = [sys.executable, "-m", "mpremote", "connect", port, "resume"]
    for module in ["board", *MODULES[suite]]:
        cmd.extend(["run", str(HERE / (module + ".py")), "+"])
    cmd.extend(["exec", f"run_suite({suite})"])
    with log.open("wb") as output:
        proc = subprocess.run(cmd, stdout=output)
    if proc.returncode:
        raise RuntimeError(f"mpremote failed. Check {log} for board diagnostics.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--port", help="TTDBv3 serial port, e.g. /dev/ttyACM0")
    source.add_argument("--replay", type=Path, help="read a previous run instead of using USB")
    parser.add_argument("--suite", choices=MODULES, help="default runs all four suites")
    parser.add_argument("--output", type=Path, help="new directory for captures and CSVs")
    args = parser.parse_args()
    out = args.output or HERE / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=False)
    print(f"Results in {out}", flush=True)
    for suite in ([args.suite] if args.suite else MODULES):
        log = (args.replay or out) / (suite + ".log")
        if args.port:
            print(f"Running {suite} on {args.port}", flush=True)
            capture(args.port, suite, log)
        verify(suite, log, out)


if __name__ == "__main__":
    main()
