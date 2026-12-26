"""UART waveform and clock-startup tests. Runs after board.py."""


@rp2.asm_pio(out_init=rp2.PIO.OUT_HIGH, autopull=True, pull_thresh=32,
             out_shiftdir=rp2.PIO.SHIFT_RIGHT)
def send_bits():
    out(pins, 1)[31]


@rp2.asm_pio(autopush=True, push_thresh=32, in_shiftdir=rp2.PIO.SHIFT_RIGHT,
             fifo_join=rp2.PIO.JOIN_RX)
def sample_bits():
    label("idle")
    jmp(pin, "idle")  # wait for the first RX start bit
    wrap_target()
    in_(pins, 1)  # sample TX once per project clock
    wrap()


def stimulus(frames, op, n, data, spacing):
    bits = []

    def frame(x):
        bits.append(0)
        for i in range(8):
            bits.append((x >> i) & 1)
        bits.append(1)

    for group in frames:
        for x in group:
            frame(x)
    if op == GEN:
        frame(4)
        frame(n // 64)
    else:
        for x in (5, n & 255, n >> 8):
            frame(x)
        for x in data:
            frame(x)
            bits.extend([1] * (spacing - 10))
    # Capture the response and a short idle tail. Pad the DMA source high.
    clocks = len(bits) * 200 + 5000
    if op == GEN:
        clocks += n * 2002
    bits.extend([1] * (64 - len(bits) % 32))
    tx = bytearray(len(bits) // 8)
    for i, x in enumerate(bits):
        tx[i // 8] |= x << (i % 8)
    return tx, clocks


CHUNK = 32768


def arm_capture(reader, chunks, channels):
    """Chain PIO2 SM3 RX transfers so the heap needn't hold one large array."""
    target = None
    for i in reversed(range(len(chunks))):
        dma = rp2.DMA()
        channels.append(dma)
        # A channel chained to itself stops when its transfer completes.
        ctrl = dma.pack_ctrl(inc_read=False, inc_write=True, treq_sel=23,
                             chain_to=dma.channel if target is None else target)
        dma.config(read=reader, write=chunks[i], count=len(chunks[i]) // 4,
                   ctrl=ctrl, trigger=(i == 0))
        target = dma.channel
    # Poll in transfer order so a handoff cannot look like an idle chain.
    channels.reverse()


def unpack_response(chunks, n, gap):
    # Compact readback for the startup trials and feeding back ciphertext.
    first = next((8 * i + j for i, x in enumerate(chunks[0]) if x != 255
                  for j in range(8) if not (x >> j) & 1), -1)
    if first < 0 or first + (n - 1) * gap + 1900 >= sum(map(len, chunks)) * 8:
        raise RuntimeError("Missing or incomplete UART response")

    def sample(i):
        chunk, pos = divmod(i // 8, CHUNK)
        return (chunks[chunk][pos] >> (i % 8)) & 1

    data = bytes(sum(sample(i + 300 + j * 200) << j for j in range(8))
                 for i in range(first, first + gap * n, gap))
    return first, data


def capture_uart(mhz, op, n, seed=0, spacing=20, ciphertext=None, compact=False):
    gc.collect()
    clock_ratio(mhz)
    reset(0, False)
    rst(0)
    frames, payload = vector(seed, n)
    if ciphertext is not None:
        payload = ciphertext
    tx, clocks = stimulus(frames, op, n, payload, spacing)
    gc.collect()
    size = (clocks + 31) // 32 * 4
    chunks = [bytearray(min(CHUNK, size - i)) for i in range(0, size, CHUNK)]
    # 32 PIO cycles per bit, 200 project clocks per bit.
    sender = rp2.StateMachine(10, send_bits, freq=mhz * 160000, out_base=Pin(RX))
    reader = rp2.StateMachine(11, sample_bits, freq=mhz * 1000000,
                              in_base=Pin(TX), jmp_pin=Pin(RX))
    channels = []
    pwm = PWM(Pin(CLOCK), freq=mhz * 1000000, duty_u16=32768)
    try:
        actual = pwm.freq()
        if actual != mhz * 1000000:
            raise RuntimeError("Unexpected PWM frequency")
        arm_capture(reader, chunks, channels)
        channels.append(transfer(sender, 2, tx, False))
        # The first PWM edge can be delayed after changing the clock.
        time.sleep_us(1000)
        rst(1)
        time.sleep_us(2000)
        reader.active(1)
        sender.active(1)
        duration = wait_dma(channels)
        status = int(tt.uo_out.value)
    finally:
        pwm.deinit()
        sender.active(0)
        reader.active(0)
        stop_dma(channels)

    if compact or op == ENCRYPT:
        first, data = unpack_response(chunks, n, 2002 if op == GEN else spacing * 200)
    if compact:
        print("V", 1, mhz, op, seed, n, first, status, data.hex())
    else:
        print("U", mhz, op, n, seed, spacing, actual, duration, status, size, end=" ")
        for chunk in chunks:
            for i in range(0, len(chunk), 1024):
                print(chunk[i:i + 1024].hex(), end="")
        print()
    if op == ENCRYPT:
        return data


def uart():
    for mhz in (5, 10, 20, 25, 30, 35):
        capture_uart(mhz, GEN, 128)
        capture_uart(mhz, ENCRYPT, 80, 7)
    for spacing in (20, 11):
        enc = capture_uart(35, ENCRYPT, 129, 7, spacing)
        capture_uart(35, DECRYPT, 129, 7, spacing, enc)
    capture_uart(35, GEN, 512, 15)


def guard():
    for seed in range(20):
        for mhz in (10, 20, 35):
            capture_uart(mhz, GEN, 128, compact=True)
            capture_uart(mhz, ENCRYPT, 80, seed, compact=True)
