"""MicroPython support for the TTDBv3. mpremote loads each suite into this namespace."""

import gc
import os
import time
from array import array

import machine
import rp2
from machine import Pin, PWM
from ttboard.demoboard import DemoBoard

tt = DemoBoard.get()
pio = rp2.PIO(2)
GEN, ENCRYPT, DECRYPT = range(3)
CLOCK = 16
RX = 20
TX = 37
WR = 25
VALID = 26


def setup():
    """Return PIO and PWM pins to software control, with reset asserted."""
    global clk, wr, rst, valid, busy, err, mode, hold0, hold1
    rst = Pin(14, Pin.OUT, value=0)
    clk = Pin(CLOCK, Pin.OUT, value=0)
    wr = Pin(WR, Pin.OUT, value=0)
    valid = Pin(VALID, Pin.IN)
    busy = Pin(27, Pin.IN)
    err = Pin(31, Pin.IN)
    mode = Pin(28, Pin.OUT, value=1)
    hold0 = Pin(29, Pin.OUT, value=0)
    hold1 = Pin(30, Pin.OUT, value=0)
    for i in range(17, 25):
        Pin(i, Pin.OUT, value=0)


def step(n):
    for _ in range(n):
        clk(1)
        clk(0)


def reset(hold=0, parallel=True):
    rst(0)
    wr(0)
    mode(int(parallel))
    hold0(hold & 1)
    hold1(hold >> 1)
    tt.ui_in.value = 0 if parallel else 8
    step(8)
    rst(1)
    step(5)


def run_suite(suite):
    if ("RP2350B" not in os.uname().machine or tt.chip_ROM.shuttle != "ttgf26b"
            or tt.mode_str != "ASIC_RP_CONTROL"):
        raise RuntimeError("Requires TTDBv3 in ASIC_RP_CONTROL with TTGF26b")
    if getattr(tt.shuttle.enabled, "name", None) != "tt_um_factory_test":
        raise RuntimeError("Start with the factory test selected")
    if any(rp2.StateMachine(i).active() for i in range(8, 12)):
        raise RuntimeError("PIO2 is busy")
    print("BOARD", tt.version, tt.chip_ROM.shuttle, suite.__name__)
    old_base = pio.gpio_base()
    old_ui = int(tt.ui_in.value)
    pio.gpio_base(16)
    try:
        tt.shuttle.tt_um_egurapha_chacha20.enable()
        tt.clock_project_stop()
        tt.uio_oe_pico.value = 0
        tt.uio_in.value = 0
        tt.uio_oe_pico.value = 0x39  # WR, MODE, HOLD_SEL only
        setup()
        suite()
    finally:
        tt.uio_oe_pico.value = 0
        tt.ui_in.value = old_ui
        pio.remove_program()
        pio.gpio_base(old_base)
        tt.shuttle.tt_um_factory_test.enable()
    print("END")


def clock_ratio(mhz):
    """Use integral dividers for both halves of a project clock."""
    if mhz not in (5, 10, 15, 20, 25, 30, 32, 33, 35):
        raise ValueError(mhz)
    system = 4 * mhz if mhz >= 25 else (120 if mhz in (15, 20) else 140)
    if machine.freq() != system * 1000000:
        machine.freq(system * 1000000)
    if machine.freq() != system * 1000000:
        raise RuntimeError("Unexpected system clock")
    return system // mhz


def vector(seed, n):
    """Public test inputs. Seed zero selects the RFC 8439 block vector."""
    if seed == 0:
        key = bytes(range(32))
        nonce = bytes.fromhex("000000090000004a00000000")
        counter = b"\x01\0\0\0"
        data = bytes(i & 255 for i in range(n))
    else:
        buf = bytearray()
        for _ in range(48 + n):
            seed = (25173 * seed + 13849) & 65535
            buf.append(seed >> 8)
        key, nonce, counter, data = buf[:32], buf[32:44], buf[44:48], buf[48:]
    return [b"\x01" + key, b"\x02" + nonce, b"\x03" + counter], data


def transfer(sm, index, buf, receive, itemsize=1):
    """PIO2 DREQ numbers are 16..19 for TX and 20..23 for RX."""
    dma = rp2.DMA()
    ctrl = dma.pack_ctrl(inc_read=not receive, inc_write=receive,
                         treq_sel=(20 if receive else 16) + index)
    dma.config(read=sm if receive else buf, write=buf if receive else sm,
               count=len(buf) * itemsize // 4,
               ctrl=ctrl, trigger=True)
    return dma


def wait_dma(channels):
    start = time.ticks_us()
    while any(d.active() for d in channels):
        if time.ticks_diff(time.ticks_us(), start) > 500000:
            raise RuntimeError("DMA timeout")
    return time.ticks_diff(time.ticks_us(), start)


def stop_dma(channels):
    for dma in channels:
        dma.active(0)
        dma.close()
    setup()
