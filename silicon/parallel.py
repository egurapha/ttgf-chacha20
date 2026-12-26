"""Parallel bus capture. Runs on the RP2350B after board.py."""


@rp2.asm_pio(sideset_init=rp2.PIO.OUT_LOW, out_init=(rp2.PIO.OUT_LOW,) * 9,
             autopull=True, pull_thresh=27, out_shiftdir=rp2.PIO.SHIFT_RIGHT,
             autopush=True, push_thresh=32, in_shiftdir=rp2.PIO.SHIFT_RIGHT)
def bus():
    wrap_target()
    out(pins, 9).side(0)  # present UI and WR on the falling edge
    in_(pins, 16).side(1)  # sample VALID, BUSY, ERR and UO
    wrap()


@rp2.asm_pio(autopush=True, push_thresh=32, in_shiftdir=rp2.PIO.SHIFT_RIGHT,
             fifo_join=rp2.PIO.JOIN_RX)
def monitor_clock():
    wait(1, pin, 0)
    wrap_target()
    in_(pins, 1)
    wrap()


def run_bus(data, hold, mhz, probe=None):
    ratio = clock_ratio(mhz)
    reset(hold)
    n = len(data)
    # Pack three 9-bit writes per word and two 16-bit reads per word.
    assert n % 6 == 0
    tx = array("I", (data[i] | (data[i + 1] << 9) | (data[i + 2] << 18)
                     for i in range(0, n, 3)))
    rx = array("H", bytearray(2 * n))
    if probe is None:
        capture = bytearray((n * ratio + 127) // 32 * 4)
        probe, base = monitor_clock, CLOCK
    else:
        capture = bytearray((n * ratio + 64) * 2)
        base = WR
    driver = rp2.StateMachine(8, bus, freq=mhz * 2000000, out_base=Pin(17),
                              sideset_base=Pin(CLOCK), in_base=Pin(VALID))
    monitor = rp2.StateMachine(9, probe, freq=-1, in_base=Pin(base))
    channels = []
    try:
        channels.append(transfer(driver, 0, rx, True, 2))
        channels.append(transfer(driver, 0, tx, False, 4))
        channels.append(transfer(monitor, 1, capture, True))
        monitor.active(1)
        driver.active(1)
        wait_dma(channels)
    finally:
        driver.active(0)
        monitor.active(0)
        stop_dma(channels)
    return rx, capture


def pattern(frames, cmd):
    data = [0] * 12
    for group in frames + [cmd]:
        for x in group:
            data.extend((256 + x, x))
        data.extend([0] * 4)
    return data


def measure(mhz, hold, op, seed, n, lag=0, ciphertext=None):
    gc.collect()
    frames, payload = vector(seed, n)
    if ciphertext is not None:
        payload = ciphertext
    data = pattern(frames, [5, n & 255, n >> 8] if op else [4, n // 64])
    start = len(data) - 6  # cycle of last command payload write

    # Predict when to supply CRYPT input. Measure actual output from VALID.
    gap = max(hold, lag) + 3
    predicted = start + 88
    next_write = start + 2
    data.extend([0] * (6 * ((predicted + n * gap + (n // 64) * 86 + 54) // 6) - len(data)))
    if op:
        for i, x in enumerate(payload):
            data[next_write] = 256 + x
            data[next_write + 1] = x
            next_write = predicted + lag
            predicted += 86 if i % 64 == 63 else gap

    rx, clock = run_bus(data, hold, mhz)
    on, off = [], []
    last_busy = -1
    errors = prev = 0
    for i, x in enumerate(rx):
        if (prev ^ x) & 1:
            (on if x & 1 else off).append(i)
        if prev & 2 and not x & 2:
            last_busy = i - start
        if x & 32:
            errors += 1
        prev = x
    if not on or len(on) != len(off):
        raise RuntimeError("Missing or incomplete VALID pulses")
    ratio = machine.freq() // (mhz * 1000000)
    ref = clock[:ratio]  # eight clock periods
    bad = sum(clock[i:i + ratio] != ref for i in range(0, len(clock) - ratio - 16, ratio))
    widths = sorted(set(y - x for x, y in zip(on, off)))
    gaps = sorted(set(y - x for x, y in zip(on, on[1:])))
    samples = bytes((rx[i] >> 7) & 255 for i in on)
    unstable = sum(1 for x, y in zip(on, off) for i in range(x + 1, y)
                   if (rx[i] ^ rx[x]) & 0x7f80)
    print("P", mhz, hold, op, seed, n, lag, len(on), on[0] - start, last_busy,
          errors, bad, unstable, ref.hex(), str(widths).replace(" ", ""),
          str(gaps).replace(" ", ""), samples.hex())
    return samples


def put(x):
    tt.ui_in.value = x
    wr(1)
    step(1)
    wr(0)
    step(1)


def check_protocol():
    reset()
    for frame in vector(0, 0)[0]:
        for x in frame:
            put(x)
        step(3)
    put(4)
    put(1)
    cycles = 1  # put() already stepped once after the accepting edge
    while not valid() and cycles < 200:
        step(1)
        cycles += 1
    print("LATENCY", cycles)
    reset()
    put(255)
    print("BAD_CMD", err(), busy())
    step(5)
    print("STICKY", err())
    reset()
    print("CLEAR", err())
    for cmd in ([4, 0], [5, 0, 0]):
        for x in cmd:
            put(x)
        step(4)
        print("ZERO", cmd[0], busy(), err(), valid())


def parallel():
    check_protocol()
    for mhz in (5, 10, 15, 20, 25, 30, 32, 33, 35):
        for hold in range(4):
            for op in (GEN, ENCRYPT):
                for seed in (0, 7):
                    measure(mhz, hold, op, seed, 256)
    for hold in range(4):
        for seed in range(10, 18):
            for op in (GEN, ENCRYPT):
                measure(35, hold, op, seed, 512)
        for n in (1, 63, 64, 65, 129, 257):
            enc = measure(35, hold, ENCRYPT, 23, n)
            if len(enc) != n:
                raise RuntimeError("Incomplete CRYPT response")
            dec = measure(35, hold, DECRYPT, 23, n, ciphertext=enc)
            print("ROUNDTRIP", hold, n, dec == vector(23, n)[1])
        measure(35, hold, ENCRYPT, 9, 256, lag=3)
