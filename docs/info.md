<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

This is a hardware implementation of the **ChaCha20 stream cipher** as specified
in [RFC 8439](https://www.rfc-editor.org/rfc/rfc8439): a 256-bit key, a 96-bit
nonce, and a 32-bit block counter. ChaCha20 produces a keystream that is XORed
with the data, so encryption and decryption are the same operation.

The design is a command-driven peripheral. A host loads the key, nonce, and
counter, then issues one of two operations:

- **GEN**: emit raw keystream bytes.
- **CRYPT**: XOR a stream of data bytes with the keystream (encrypt or decrypt).

It has three blocks:

- **`chacha20_core`** computes the ChaCha20 block function. It holds the 16-word
  (512-bit) state, runs the 20 rounds through four parallel quarter-round units
  (one Add-Rotate-XOR step per clock), then adds the original state in. The
  controller reads the result one 32-bit word at a time, so no wide keystream
  bus is materialised.
- **`chacha20_controller`** is the command FSM. It decodes the command byte,
  collects the payload, drives the core, and streams keystream/ciphertext bytes
  back out. It speaks a transport-agnostic byte interface (one byte in with a
  valid strobe, one byte out with a busy/send handshake).
- **A host front-end**, selected at runtime by the **MODE** pin (`uio[3]`):
  - `MODE = 0`: a **UART** (8N1) at baud = clock / 200.
  - `MODE = 1`: a synchronous **parallel byte bus** with a configurable output hold time.

Both front-ends present the identical byte interface to the controller, so the
core and protocol are the same regardless of which one is used.

### Performance at 35 MHz

Measurements on one TTGF26b ASIC include block boundaries and exclude
configuration and USB transfer time.

| Interface | Conditions | Sustained throughput |
| --- | --- | ---: |
| Parallel `GEN` and `CRYPT` | `HOLD_SEL = 0` | 8.15 MB/s |
| Parallel `GEN` and `CRYPT` | `HOLD_SEL = 1` | 6.63 MB/s |
| Parallel `GEN` and `CRYPT` | `HOLD_SEL = 2` | 5.59 MB/s |
| Parallel `GEN` and `CRYPT` | `HOLD_SEL = 3` | 4.83 MB/s |
| UART `GEN` | 175,000 baud, 8N1 | 17.48 kB/s |
| UART `CRYPT` | 20 bit periods between input frames | 8.75 kB/s |
| UART `CRYPT` | 11 bit periods between input frames, full duplex | 15.91 kB/s |

In parallel mode, `GEN` asserts VALID 88 clocks after accepting the block
count. At `HOLD_SEL = 0`, consecutive VALID rising edges are three clocks
apart within a block and 86 clocks apart across block boundaries. To match
the `GEN` rate, the test host scheduled each subsequent `CRYPT` write on
the same clock edge as the previous output.

The core alone has a theoretical throughput of about 27 MB/s at 84 clocks
per block. The [silicon report](https://github.com/egurapha/ttgf-chacha20/tree/main/silicon)
covers interface timing and test conditions.

### Command protocol

Each command starts with one byte followed by its payload. Collect all
expected output and wait for **BUSY** to go low before issuing another
command. BUSY can drop before the last output byte arrives.

| Command      | Byte | Payload                                   | Effect                                              |
|--------------|------|-------------------------------------------|-----------------------------------------------------|
| `LOAD_KEY`   | 0x01 | 32 bytes                                  | Load the 256-bit key.                               |
| `LOAD_NONCE` | 0x02 | 12 bytes                                  | Load the 96-bit nonce.                              |
| `LOAD_CTR`   | 0x03 | 4 bytes (little-endian)                   | Load the 32-bit block counter.                      |
| `GEN`        | 0x04 | 1 byte `N`                                | Emit `N` × 64 keystream bytes.                      |
| `CRYPT`      | 0x05 | 2 bytes length `L` (little-endian) + data | For each of `L` data bytes in, return one XORed byte. |

Key and nonce bytes are sent in natural order (byte 0 first); they map directly
onto the RFC 8439 little-endian state layout. The block counter advances
automatically across multiple 64-byte blocks within one `GEN` or `CRYPT`.

For byte-at-a-time `CRYPT`, enable the receiver before sending each byte
and read the result before sending the next. To decrypt, reload the initial
counter and process the ciphertext with the same key and nonce.

### Status outputs

- **BUSY**: high while the controller is not idle.
- **ERR**: latches high if an unrecognised command byte is received; clears on
  reset.

## How to test

Set MODE and hold `rst_n` low while starting the project clock. On the
TTDBv3, allow 1 ms for the PWM clock to start, release reset, then wait
2 ms before sending the first command.

A minimal `GEN` run (using a known key/nonce/counter) is:

1. `LOAD_KEY`: send `0x01` then the 32 key bytes.
2. `LOAD_NONCE`: send `0x02` then the 12 nonce bytes.
3. `LOAD_CTR`: send `0x03` then the 4 counter bytes (little-endian).
4. `GEN`: send `0x04` then `0x01` to request one block.
5. Read the 64 keystream bytes that stream back.

The output matches the ChaCha20 keystream for that key/nonce/counter (see the
RFC 8439 test vectors, or `test/chacha20_ref.py` in the repository, which is the bit-exact
reference the test suite checks against). To encrypt, use `CRYPT` (`0x05`, the
2-byte length, then the data); to decrypt, run `CRYPT` again on the ciphertext.

### UART mode (MODE = 0)

UART uses 8N1 framing at the project clock frequency divided by 200
(175,000 baud at 35 MHz). Enable reception before transmitting. The
response can start during the final stop bit of the input frame.

- **RX** = `ui[3]` (host → chip)
- **TX** = `uo[4]` (chip → host)
- **BUSY** = `uo[0]`, **ERR** = `uo[1]`

### Parallel mode (MODE = 1)

A faster byte-at-a-time interface for a host that shares the chip's clock.

- **Data in** = `ui[7:0]`; pulse **WR** (`uio[0]`) high for one cycle to write a
  byte. Gaps between bytes are fine: only WR-high cycles capture data.
- **Data out** = `uo[7:0]`; read it while **VALID** (`uio[1]`) is high.
- **BUSY** = `uio[2]`, **ERR** = `uio[6]`.
- **HOLD_SEL** (`uio[5:4]`) sets how long each output byte is held: `HOLD_SEL + 1`
  clock cycles (1–4). Sample near the midpoint of the VALID pulse.
  At 35 MHz with `HOLD_SEL = 0`, this is about 14 ns after the rising edge.

The controller buffers one input byte while computing the next keystream
block. Allow for the 86-clock gap at block boundaries when scheduling writes.

## External hardware

The silicon tests used the TTGF26b ASIC breakout, a TTDBv3 demo board
running firmware 3.1.2 and a USB host. The RP2350B generated the project
clock and drove both interfaces. A separate synchronous host such as an
FPGA can also drive the parallel bus.
