"""Oversample the parallel pins at 140 MS/s. Load after board.py and parallel.py."""


@rp2.asm_pio(autopush=True, push_thresh=32, in_shiftdir=rp2.PIO.SHIFT_RIGHT,
             fifo_join=rp2.PIO.JOIN_RX)
def sample_bus():
    wait(1, pin, 0)  # WR starts the capture
    wrap_target()
    in_(pins, 16)
    wrap()


def phases():
    for hold in (0, 1):
        for seed in range(16):
            gc.collect()
            data = pattern(vector(seed, 0)[0], [4, 8])
            data.extend([0] * (3000 - len(data)))
            rx, snap = run_bus(data, hold, 35, sample_bus)
            # GPIO25..40 in little-endian halfwords. VALID is bit 1,
            # and the eight data pins occupy the high byte.
            edges = [i for i in range(2, len(snap), 2)
                     if snap[i] & 2 and not snap[i - 2] & 2]
            print("E", hold, seed, len(edges), sum(1 for x in rx if x & 32), end=" ")
            for delta in range(4):
                print(bytes(snap[i + 1 + 2 * delta] for i in edges).hex(), end=" ")
            print()
