#!/usr/bin/env python3
"""fuzz.py — random host traffic for the serial port, and its referee.

    python3 fuzz.py gen SEED FRAMES fuzz_in.txt fuzz_expect.txt
    python3 fuzz.py check fuzz_expect.txt fuzz_out.txt

`gen` writes a random byte stream: well-formed writes, reads and pings,
frames cut short (the next bytes, sent at once, complete them), frames cut
short and followed by a silence longer than the frame timeout (dropped: the
next byte is a command), writes sent slowly with gaps under the timeout, and
random bytes in command position. Some read and ping replies also get a byte
sent while the chip is still replying, which the protocol drops. Each line of
fuzz_in.txt is one byte for tb_fuzz.sv to send:

    <byte hex> <reply bytes to wait for> <late byte hex, or -1> <quiet bits>

`quiet bits` is extra silence on the line after the byte (and its reply), in
bit times. The bench builds the port with TOW = 6, a frame timeout of 2^6
bit times = 1024 clocks at its 16 clocks per bit; the generator only uses
silences far from that boundary (SLOW_BITS well under it, QUIET_BITS well
over it), so the model needs no clock-exact timing.

The expected replies and register-port accesses come from the protocol
model below, written from the wire-protocol table in tp_host_uart.sv's
header and docs/DATASHEET.md, not from the RTL:

    0x01 addr d0 d1 d2 d3  -> write register addr&15 = d3d2d1d0, reply 06
    0x02 addr              -> read register addr&15, reply its 4 bytes, LSB first
    0x03                   -> reply 5A 01 (magic, version)
    anything else          -> reply 15
    64+ bit times of silence inside a frame -> the frame is dropped, no reply

Read values are predictable for every register but TIME (moving) and STAT
(depends on armed deadlines): those are left unchecked ('xx'). EVENT reads
0 because no capture pin ever changes in this bench (cap held at 0), and
the write-only offsets read 0.

`check` compares tb_fuzz.sv's log with the expectation, prints one line per
kind of check and a count, and exits non-zero on any mismatch.
"""
import random
import sys

VERSION = 0x01
TIMEOUT_BITS = 1 << 6           # tb_fuzz.sv: TOW = 6 (2^TOW bit times), DIV = 16
SLOW_BITS = 24                   # plus the bench's own ~15-bit gap: well under the timeout
QUIET_BITS = 2 * TIMEOUT_BITS    # well over it
SR_TIME, SR_EVENT, SR_STAT = 0, 1, 2


class Port:
    """The host protocol, one byte at a time."""

    def __init__(self):
        self.state, self.write, self.addr, self.data, self.n = "CMD", False, 0, 0, 0

    def byte(self, b):
        """Feed one received byte; return (reply bytes, access or None).
        A reply byte is an int or None (any value)."""
        if self.state == "CMD":
            if b in (1, 2):
                self.write, self.state = (b == 1), "ADDR"
                return [], None
            if b == 3:
                return [0x5A, VERSION], None
            return [0x15], None
        if self.state == "ADDR":
            self.addr = b & 15
            if self.write:
                self.state, self.data, self.n = "DATA", 0, 0
                return [], None
            self.state = "CMD"
            if self.addr in (SR_TIME, SR_STAT):
                return [None] * 4, ("R", self.addr, None)
            return [0, 0, 0, 0], ("R", self.addr, None)   # EVENT empty; others read 0
        # DATA
        self.data |= b << (8 * self.n)
        self.n += 1
        if self.n < 4:
            return [], None
        self.state = "CMD"
        return [0x06], ("W", self.addr, self.data)

    def quiet(self, bits):
        """The line stays idle for `bits` bit times after a byte."""
        assert bits < TIMEOUT_BITS // 2 or bits >= 2 * TIMEOUT_BITS, "too near the timeout to model"
        if bits >= TIMEOUT_BITS and self.state in ("ADDR", "DATA"):
            self.state = "CMD"           # frame timeout: the cut frame is dropped


def gen(seed, frames, inf, expf):
    rnd = random.Random(seed)
    port = Port()
    lines, replies, accesses = [], [], []
    kinds = {"write": 0, "read": 0, "ping": 0, "junk": 0, "cut": 0, "timed out": 0, "slow": 0, "late": 0}

    def send(b, late_ok=True, quiet=0):
        rep, acc = port.byte(b)
        late = -1
        if len(rep) >= 2 and late_ok and rnd.random() < 0.3:
            late = rnd.randrange(256)          # dropped: the port is replying
            kinds["late"] += 1
        port.quiet(quiet)
        lines.append(f"{b:02x} {len(rep)} {late} {quiet}")
        replies.extend(rep)
        if acc:
            accesses.append(acc)

    for _ in range(frames):
        k = rnd.random()
        gap = 0                                # quiet bits after each byte
        last_gap = 0                           # and after the last one
        if k < 0.35:
            kinds["write"] += 1
            addr = rnd.randrange(256)
            frame = [1, addr] + [rnd.randrange(256) for _ in range(4)]
            if rnd.random() < 0.15:            # a slow host: gaps under the timeout
                kinds["slow"] += 1
                gap = SLOW_BITS
        elif k < 0.65:
            kinds["read"] += 1
            frame = [2, rnd.randrange(256)]
        elif k < 0.75:
            kinds["ping"] += 1
            frame = [3]
        elif k < 0.85:
            kinds["junk"] += 1
            frame = [rnd.randrange(256)]
        else:
            # a frame cut short: the bytes that follow at once complete it;
            # after a silence past the timeout it is dropped instead
            full = [1, rnd.randrange(256)] + [rnd.randrange(256) for _ in range(4)] \
                if rnd.random() < 0.7 else [2, rnd.randrange(256)]
            frame = full[:rnd.randrange(1, len(full))]
            if rnd.random() < 0.5:
                kinds["timed out"] += 1
                last_gap = QUIET_BITS
            else:
                kinds["cut"] += 1
        for i, b in enumerate(frame):
            send(b, quiet=last_gap if i == len(frame) - 1 else gap)
    # finish any open frame with pings until the port is back at a command
    while port.state != "CMD":
        send(3)
    send(3, late_ok=False)                     # a last ping: the port answers

    with open(inf, "w") as f:
        f.write("\n".join(lines) + "\n")
    with open(expf, "w") as f:
        f.write("R " + " ".join("xx" if r is None else f"{r:02x}" for r in replies) + "\n")
        for kind, addr, data in accesses:
            f.write(f"A {kind} {addr} {'-' if data is None else f'{data:08x}'}\n")
    print(f"fuzz seed {seed}: {len(lines)} bytes sent, {len(replies)} reply bytes and "
          f"{len(accesses)} register accesses expected; " +
          ", ".join(f"{v} {k}" for k, v in kinds.items()))


def check(expf, outf):
    exp_r, exp_a = [], []
    for line in open(expf):
        t = line.split()
        if t and t[0] == "R":
            exp_r = t[1:]
        elif t and t[0] == "A":
            exp_a.append((t[1], int(t[2]), t[3]))
    got_r, got_a, done = [], [], False
    for line in open(outf):
        t = line.split()
        if not t:
            continue
        if t[0] == "R":
            got_r.append(t[1])
        elif t[0] == "A":
            got_a.append((t[1], int(t[2]), t[3]))
        elif t[0] == "END":
            done = True

    results = []
    results.append((done, "the bench sent every byte and the port went quiet after each reply"))
    results.append((len(got_r) == len(exp_r),
                    f"reply bytes: {len(got_r)} received, {len(exp_r)} expected"))
    bad = [i for i, (e, g) in enumerate(zip(exp_r, got_r)) if e != "xx" and e != g]
    n_val = sum(e != "xx" for e in exp_r)
    results.append((not bad, f"reply byte values: {n_val - len(bad)} of {n_val} match "
                             f"({len(exp_r) - n_val} TIME/STAT bytes not predictable)"
                    + (f"; first mismatch at byte {bad[0]}: got {got_r[bad[0]]} want {exp_r[bad[0]]}" if bad else "")))
    results.append((len(got_a) == len(exp_a),
                    f"register accesses: {len(got_a)} seen, {len(exp_a)} expected"))
    bad = [i for i, (e, g) in enumerate(zip(exp_a, got_a)) if e != g]
    results.append((not bad, f"register accesses match in order, address and write data: "
                             f"{len(exp_a) - len(bad) if len(got_a) >= len(exp_a) else len(got_a) - len(bad)} of {len(exp_a)}"
                    + (f"; first mismatch at access {bad[0]}: got {got_a[bad[0]]} want {exp_a[bad[0]]}" if bad else "")))
    for ok, name in results:
        print(("  ok    " if ok else "  FAIL  ") + name)
    fails = sum(not ok for ok, _ in results)
    print(f"{len(results)} checks, {fails} failures")
    return fails == 0


if __name__ == "__main__":
    if sys.argv[1] == "gen":
        gen(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5])
    else:
        sys.exit(0 if check(sys.argv[2], sys.argv[3]) else 1)
