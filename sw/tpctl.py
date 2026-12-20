#!/usr/bin/env python3
"""tpctl.py — host library and command-line tool for Tiqora-Serial.

Talks to the chip over any serial port: the Tiny Tapeout demo board's USB-C
connection, or a 3.3 V USB-to-UART adapter wired to two pins.

As a library:

    from tpctl import Tiqora
    tp = Tiqora("/dev/ttyACM0")
    tp.ping()
    tp.configure_capture(enable=0xFF)
    tp.arm(channel=0, at=tp.time() + 50_000)
    for ev in tp.events():
        print(ev)

As a tool:

    python3 tpctl.py --port /dev/ttyACM0 ping
    python3 tpctl.py --port /dev/ttyACM0 status
    python3 tpctl.py --port /dev/ttyACM0 watch
    python3 tpctl.py --port /dev/ttyACM0 pulse 0b001

Requires pyserial (`pip install pyserial`) for real hardware. The protocol
encoding and decoding work without it, which is what selftest exercises.
"""

from __future__ import annotations

import argparse
import struct
import sys
import time as _time
from dataclasses import dataclass

# ---------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------

CMD_WRITE = 0x01
CMD_READ  = 0x02
CMD_PING  = 0x03
RSP_ACK   = 0x06
RSP_NAK   = 0x15
RSP_MAGIC = 0x5A

# Register offsets. Identical to the full Tiqora chip.
REG_TIME  = 0    # R   32-bit timebase
REG_EVENT = 1    # R   oldest queued event; reading POPS it
REG_STAT  = 2    # R   status word
REG_CFG   = 3    # W   capture enable and edge selection
REG_CMP0  = 4    # W   arm trigger 0 at this timebase value
REG_CMP1  = 5    # W   arm trigger 1 at this timebase value
REG_PW    = 7    # W   trigger pulse width, in ticks
REG_ADJ   = 8    # W   step the timebase by a signed amount
REG_RATE  = 9    # W   fractional rate trim
REG_PULSE = 10   # W   fire trigger channels now

DEFAULT_BAUD = 115200          # clk_hz / 434, i.e. 50 MHz / 434
DEFAULT_CLOCK_HZ = 50_000_000

# Frame timeout (tp_host_uart.sv, TOW = 11): a command cut short is dropped
# once the line has been silent this many chip clocks: 2^11 bit times of
# 434 clocks, 888,832 clocks, 17.78 ms at 50 MHz.
# A byte sent sooner still counts as the rest of the cut frame, so a host
# that does not know where the chip's parser is (a previous host died
# mid-frame, or a write of ours timed out) stays silent longer than this
# before its next command: Tiqora.resync().
FRAME_TIMEOUT_CLOCKS = 434 << 11


class TiqoraError(RuntimeError):
    pass


# ---------------------------------------------------------------------
# Decoded event
# ---------------------------------------------------------------------

@dataclass
class Event:
    """One entry from the chip's event queue."""
    software: bool      # True = a software mark, False = a hardware capture
    channel: int        # capture channel 0-7, or the software tag
    rising: bool        # edge polarity
    timestamp: int      # low 27 bits of the timebase, in ticks

    @classmethod
    def decode(cls, word: int) -> "Event":
        return cls(
            software=bool((word >> 31) & 1),
            channel=(word >> 28) & 0x7,
            rising=bool((word >> 27) & 1),
            timestamp=word & 0x07FF_FFFF,
        )

    def seconds(self, clock_hz: int = DEFAULT_CLOCK_HZ) -> float:
        """Timestamp in seconds since the last 27-bit rollover."""
        return self.timestamp / clock_hz

    def __str__(self) -> str:
        kind = "mark" if self.software else "CAP%d" % self.channel
        edge = "rising" if self.rising else "falling"
        return f"{kind:>6}  {edge:<7}  t={self.timestamp}"


@dataclass
class Status:
    """The decoded status word."""
    count: int          # events currently queued
    empty: bool
    full: bool
    overflow: bool      # an event was lost. Sticky.
    late: bool          # a deadline fired after its tick. Sticky.
    armed: int          # bit per compare channel
    triggers: int       # bit per compare channel, high while pulsing
    levels: int         # live state of the eight capture pins

    @classmethod
    def decode(cls, word: int) -> "Status":
        return cls(
            count=word & 0xF,
            empty=bool((word >> 4) & 1),
            full=bool((word >> 5) & 1),
            overflow=bool((word >> 6) & 1),
            late=bool((word >> 7) & 1),
            armed=(word >> 8) & 0xF,
            triggers=(word >> 12) & 0xF,
            levels=(word >> 16) & 0xFF,
        )

    def __str__(self) -> str:
        return (f"queue {self.count}"
                f"{' EMPTY' if self.empty else ''}"
                f"{' FULL' if self.full else ''}"
                f"{'  OVERFLOW' if self.overflow else ''}"
                f"{'  LATE' if self.late else ''}"
                f"   armed 0b{self.armed:04b}"
                f"   trig 0b{self.triggers:04b}"
                f"   pins 0b{self.levels:08b}")


# ---------------------------------------------------------------------
# Wave meter: period, high time and spread of a square wave on one pin,
# from hardware timestamps. The same algorithm and error cases as
# tp_wave_from_edges() in the full Tiqora's sw/tp_apps.h.
# ---------------------------------------------------------------------

TS_MASK = 0x07FF_FFFF           # event timestamps are 27 bits


class LostEdge(TiqoraError):
    """Two edges of one pin in the same direction: one was dropped."""


@dataclass
class Wave:
    periods: int        # full periods, rising edge to rising edge
    period_sum: int     # ticks
    high_sum: int       # ticks
    period_min: int
    period_max: int

    def frequency(self, clock_hz: int = DEFAULT_CLOCK_HZ) -> float:
        return self.periods * clock_hz / self.period_sum

    def duty(self) -> float:
        return self.high_sum / self.period_sum

    def __str__(self) -> str:
        return (f"{self.periods} periods: {self.period_sum / self.periods:.1f} ticks each "
                f"(min {self.period_min}, max {self.period_max}), "
                f"duty {100 * self.duty():.2f}%")


def ts_diff(later: int, earlier: int) -> int:
    """Ticks between two event timestamps, across the 27-bit wrap."""
    return (later - earlier) & TS_MASK


def wave_from_events(events, channel: int, periods: int) -> Wave:
    """Up to `periods` full periods of pin `channel` from captured events.

    Software marks and other channels are skipped. Raises LostEdge when two
    edges in a row go the same way, and ValueError when the events hold
    fewer periods than asked for.
    """
    w = Wave(0, 0, 0, 0xFFFF_FFFF, 0)
    last_rise = last_fall = 0
    prev = None
    have_rise = False
    for ev in events:
        if w.periods >= periods:
            break
        if ev.software or ev.channel != channel:
            continue
        if ev.rising == prev:
            raise LostEdge(f"two {'rising' if ev.rising else 'falling'} edges in a row "
                           f"on pin {channel}: the wave is too fast to follow")
        prev = ev.rising
        if not ev.rising:
            last_fall = ev.timestamp
            continue
        if have_rise:
            p = ts_diff(ev.timestamp, last_rise)
            w.period_sum += p
            w.high_sum += ts_diff(last_fall, last_rise)
            w.period_min = min(w.period_min, p)
            w.period_max = max(w.period_max, p)
            w.periods += 1
        last_rise = ev.timestamp
        have_rise = True
    if w.periods < periods:
        raise ValueError(f"only {w.periods} of {periods} periods in the events")
    return w


# ---------------------------------------------------------------------
# Frame encoding and decoding, kept free of any serial dependency so it
# can be tested without hardware
# ---------------------------------------------------------------------

def encode_write(addr: int, value: int) -> bytes:
    if not 0 <= addr <= 15:
        raise ValueError("register address must be 0-15")
    return bytes([CMD_WRITE, addr]) + struct.pack("<I", value & 0xFFFF_FFFF)


def encode_read(addr: int) -> bytes:
    if not 0 <= addr <= 15:
        raise ValueError("register address must be 0-15")
    return bytes([CMD_READ, addr])


def encode_ping() -> bytes:
    return bytes([CMD_PING])


def decode_word(data: bytes) -> int:
    if len(data) != 4:
        raise TiqoraError(f"expected 4 bytes, got {len(data)}")
    return struct.unpack("<I", data)[0]


# ---------------------------------------------------------------------
# The chip
# ---------------------------------------------------------------------

class Tiqora:
    """A Tiqora-Serial chip on a serial port.

    `transport` lets you substitute anything with read(n) and write(b)
    methods, which is how the self-test runs without hardware.
    """

    def __init__(self, port: str | None = None, baud: int = DEFAULT_BAUD,
                 clock_hz: int = DEFAULT_CLOCK_HZ, timeout: float = 1.0,
                 transport=None):
        self.clock_hz = clock_hz
        self.baud = baud
        if transport is not None:
            self._io = transport
        else:
            try:
                import serial
            except ImportError:
                raise TiqoraError(
                    "pyserial is not installed. pip install pyserial") from None
            if port is None:
                raise TiqoraError("no serial port given")
            self._io = serial.Serial(port, baud, timeout=timeout)

    # -- raw access ---------------------------------------------------

    def _exchange(self, out: bytes, nreply: int) -> bytes:
        self._io.write(out)
        got = self._io.read(nreply)
        if len(got) != nreply:
            raise TiqoraError(
                f"timed out: wanted {nreply} bytes, got {len(got)}. "
                "Check the baud rate, the wiring, and that TX and RX are "
                "not swapped; then resync() before the next command.")
        return got

    def frame_timeout(self) -> float:
        """Seconds of silence after which the chip drops a cut frame."""
        return FRAME_TIMEOUT_CLOCKS / self.clock_hz

    def resync(self) -> int:
        """Put the chip's parser back at a command boundary, wherever an
        earlier host left it: stay silent for 1.5 frame timeouts (the chip
        then drops any half-received frame), discard anything the chip sent,
        and ping. Returns the protocol version. A transport with an
        idle(seconds) method (the cocotb bench) is asked to idle instead of
        the host sleeping."""
        wait = 1.5 * self.frame_timeout()
        idle = getattr(self._io, "idle", None)
        if idle is not None:
            idle(wait)
        else:
            _time.sleep(wait)
        flush = getattr(self._io, "reset_input_buffer", None)
        if flush is not None:
            flush()
        return self.ping()

    def ping(self) -> int:
        """Check the link. Returns the protocol version."""
        r = self._exchange(encode_ping(), 2)
        if r[0] != RSP_MAGIC:
            raise TiqoraError(
                f"bad ping reply 0x{r[0]:02X}, expected 0x{RSP_MAGIC:02X}")
        return r[1]

    def read_reg(self, addr: int) -> int:
        return decode_word(self._exchange(encode_read(addr), 4))

    def write_reg(self, addr: int, value: int) -> None:
        r = self._exchange(encode_write(addr, value), 1)
        if r[0] == RSP_NAK:
            raise TiqoraError(f"chip refused the write to register {addr}")
        if r[0] != RSP_ACK:
            raise TiqoraError(f"unexpected reply 0x{r[0]:02X} to a write")

    # -- timebase -----------------------------------------------------

    def time(self) -> int:
        """Current timebase, in ticks. One tick is one chip clock."""
        return self.read_reg(REG_TIME)

    def ticks(self, seconds: float) -> int:
        """Convert seconds to ticks at the configured clock."""
        return int(round(seconds * self.clock_hz))

    def step(self, delta_ticks: int) -> None:
        """Jump the timebase by a signed amount, in one clock.

        Coarse. Use once at startup. A step can make a timestamp appear to
        go backwards, so prefer `trim` once you are close.
        """
        self.write_reg(REG_ADJ, delta_ticks & 0xFFFF_FFFF)

    def trim(self, ppm: float) -> None:
        """Slew the timebase by `ppm` parts per million.

        Positive runs the clock fast. Resolution is about 0.06 ppm and the
        range is roughly +/- 1e6 ppm, so anything a crystal can drift by.
        Slewing never makes a timestamp go backwards, which stepping can.
        """
        mag = int(round(abs(ppm) * 1e-6 * (1 << 24)))
        if mag > 0xFF_FFFF:
            raise ValueError("trim out of range")
        word = mag | (0x8000_0000 if ppm < 0 else 0)
        self.write_reg(REG_RATE, word)

    # -- capture ------------------------------------------------------

    def configure_capture(self, enable: int = 0xFF, falling: int = 0x00,
                          both_edges: bool = False) -> None:
        """Enable capture channels and choose which edge each one captures.

        enable      bit per channel, 1 = this channel produces events
        falling     bit per channel, 1 = capture the falling edge instead
        both_edges  capture both edges on every enabled channel
        """
        word = (enable & 0xFF) | ((falling & 0xFF) << 8)
        if both_edges:
            word |= 1 << 16
        self.write_reg(REG_CFG, word)

    def status(self) -> Status:
        return Status.decode(self.read_reg(REG_STAT))

    def pop(self) -> Event | None:
        """Take the oldest event off the queue, or None if it is empty."""
        if self.status().empty:
            return None
        return Event.decode(self.read_reg(REG_EVENT))

    def drain(self) -> list[Event]:
        """Take every queued event."""
        out = []
        while True:
            st = self.status()
            if st.empty:
                return out
            out.append(Event.decode(self.read_reg(REG_EVENT)))

    def measure_wave(self, channel: int, periods: int = 8,
                     timeout: float = 5.0) -> Wave:
        """Measure `periods` full periods of the square wave on pin `channel`.

        Captures both edges of that pin (every other capture channel is
        switched off), drops older events, collects 2 * periods + 2 edges and
        returns their Wave. Every edge is timestamped by the chip, so the
        result is exact to the tick however slow the serial link is, as long
        as the host keeps up: the queue holds two events and each one is a
        serial round trip, so at 115200 baud edges must be about 1 ms apart
        or more (see TESTING.md, make cocotb test_wave_meter). LostEdge says
        it did not keep up; it never returns a wrong frequency for that.
        """
        self.configure_capture(enable=0)       # stop capturing, drop older
        self.drain()                           # events, then capture this pin
        self.configure_capture(enable=1 << channel, both_edges=True)
        ovf0 = self.status().overflow
        evs = []
        deadline = _time.monotonic() + timeout
        while len(evs) < 2 * periods + 2:
            st = self.status()
            if not ovf0 and st.overflow:
                raise LostEdge("the event queue overflowed while measuring")
            if st.empty:
                if _time.monotonic() > deadline:
                    raise TiqoraError(f"timed out after {len(evs)} edges on pin {channel}")
                continue
            evs.append(Event.decode(self.read_reg(REG_EVENT)))
        return wave_from_events(evs, channel, periods)

    def events(self, poll: float = 0.001):
        """Yield events forever, polling the queue.

        Each read is a serial round trip, so the sustainable rate is a few
        hundred events per second at 115200 baud. For faster capture, watch
        the EVTP pin with a logic analyser and use the queue for the
        timestamps you actually need.
        """
        while True:
            st = self.status()
            if st.overflow:
                print("warning: the event queue overflowed; events were lost",
                      file=sys.stderr)
            if st.empty:
                _time.sleep(poll)
                continue
            yield Event.decode(self.read_reg(REG_EVENT))

    # -- triggers -----------------------------------------------------

    def set_pulse_width(self, ticks: int) -> None:
        """Trigger output pulse width, shared by all channels."""
        self.write_reg(REG_PW, ticks)

    def arm(self, channel: int, at: int) -> None:
        """Fire trigger `channel` when the timebase reaches `at`.

        The output edge lands on that exact tick, whatever else is going
        on. Channels 0 and 1 only; channel 2 is reachable by `pulse`.
        """
        if channel == 0:
            self.write_reg(REG_CMP0, at & 0xFFFF_FFFF)
        elif channel == 1:
            self.write_reg(REG_CMP1, at & 0xFFFF_FFFF)
        else:
            raise ValueError("only channels 0 and 1 can be armed by register; "
                             "use pulse() for channel 2")

    def pulse(self, mask: int) -> None:
        """Fire the trigger channels in `mask` immediately."""
        self.write_reg(REG_PULSE, mask & 0x7)

    # Serial bytes on the critical path of one pulse-train step, worst case:
    # two status reads to see the last deadline fire (the first may be sampled
    # just before it), one arm write with its ACK, one time read to confirm.
    TRAIN_STEP_BYTES = 6 + 6 + 7 + 6

    def min_train_period(self, host_latency: float = 0.0) -> int:
        """Shortest pulse_train() period, in ticks, at this baud rate.

        host_latency is the extra delay of one round trip on your link, in
        seconds: a USB serial adapter typically adds a millisecond or more
        per round trip, and a step makes four of them.
        """
        byte_ticks = 10 * self.clock_hz / self.baud
        return int(self.TRAIN_STEP_BYTES * byte_ticks + 4 * host_latency * self.clock_hz) + 1

    def pulse_train(self, channel: int, period: int, n: int,
                    width: int | None = None, start: int | None = None,
                    host_latency: float = 0.0) -> int:
        """Fire trigger `channel` (0 or 1) n times, `period` ticks apart.

        Every edge lands on its exact tick: each one is a deadline in the
        chip. The chip holds one deadline per channel, so the host arms the
        next edge only after the previous one has fired, then reads the
        timebase to confirm the new deadline was still ahead of it. If it
        was not (the link was slower than `period` allows), this raises
        TiqoraError instead of letting an edge land late unnoticed.
        Returns the tick of the first edge.
        """
        if channel not in (0, 1):
            raise ValueError("only channels 0 and 1 take deadlines")
        need = self.min_train_period(host_latency)
        if period < need:
            raise ValueError(f"period {period} is under {need} ticks, "
                             "the shortest this link can keep exact")
        if width is not None:
            self.set_pulse_width(width)
        first = (self.time() + need if start is None else start) & 0xFFFF_FFFF
        for k in range(n):
            at = (first + k * period) & 0xFFFF_FFFF
            if k:
                while (self.status().armed >> channel) & 1:
                    pass
            self.arm(channel, at)
            ahead = (at - self.time()) & 0xFFFF_FFFF
            if ahead == 0 or ahead >= 1 << 31:
                raise TiqoraError(f"edge {k} at tick {at} was armed too late; "
                                  f"use a longer period than {period}")
        while (self.status().armed >> channel) & 1:
            pass
        return first


# ---------------------------------------------------------------------
# Self-test: exercises the protocol against a model of the chip, so it
# runs with no hardware and no pyserial
# ---------------------------------------------------------------------

# ---------------------------------------------------------------------
# Board qualification: `tpctl.py -p PORT qualify`
# ---------------------------------------------------------------------

# The steps, in the order they run, and the likely cause when one fails: bring-up
# climbs them bottom up, so the first failure is the one to chase.
QUALIFY_STEPS = ("link", "clock", "step", "train", "loop")
QUALIFY_HINTS = {
    "link":  "no reply or a wrong one: check the TX/RX pins are not swapped, the baud rate "
             "(115,200 at 50 MHz), that this project is selected, and that reset was released",
    "clock": "the chip is not clocked at --clock: check the clock source and divider; a wrong "
             "clock also shifts the baud rate, so the link may work only by luck",
    "step":  "the timebase ignores ADJ: check the register map and protocol version of the "
             "loaded design",
    "train": "a trigger was armed too late or the queue overflowed: raise --latency to the "
             "link's real round trip (USB adapters add milliseconds)",
    "loop":  "no edges or the wrong ones on CAP0: check the jumper runs from TRIG0 (uo_out[0]) "
             "to CAP0 (ui_in[0]) and that nothing else drives CAP0; stamps a tick off point "
             "to a slow or noisy jumper",
}

# The loopback step (qualify --loopback): a jumper from TRIG0 to CAP0 lets the
# chip time its own pulses, so capture and the wave meter run on the real pins
# with no signal source. The pulses are deadlines, so their period and width
# are exact; the stamps may differ from them by LOOP_TOL ticks, for a jumper
# edge landing next to a clock edge.
LOOP_PIN, LOOP_PERIODS, LOOP_WIDTH, LOOP_TOL = 0, 3, 1000, 1


def loopback(tp: "Tiqora", periods: int = LOOP_PERIODS, width: int = LOOP_WIDTH,
             host_latency: float = 0.0, timeout_ticks: int | None = None):
    """Fire periods + 1 pulses on TRIG0, each a deadline `period` ticks after
    the last, and read both edges of each back from CAP0 before arming the
    next (the queue holds two events). Returns (wave, period): the Wave that
    wave_from_events makes of the stamps, and the period that was asked for.
    Raises TiqoraError when CAP0 sees nothing or loses an edge."""
    need = tp.min_train_period(host_latency)
    period = width + 3 * need                  # both edges read back before the next arm
    limit = timeout_ticks or 4 * period
    tp.configure_capture(enable=0)
    tp.drain()
    tp.configure_capture(enable=1 << LOOP_PIN, both_edges=True)
    tp.set_pulse_width(width)
    first = (tp.time() + need) & 0xFFFF_FFFF
    evs = []
    for k in range(periods + 1):
        at = (first + k * period) & 0xFFFF_FFFF
        tp.arm(0, at)
        ahead = (at - tp.time()) & 0xFFFF_FFFF
        if ahead == 0 or ahead >= 1 << 31:
            raise TiqoraError(f"pulse {k} at tick {at} was armed too late; raise --latency")
        got = 0
        while got < 2:
            st = tp.status()
            if st.overflow:
                raise LostEdge("the event queue overflowed during the loopback")
            if st.empty:
                late = (tp.time() - at) & 0xFFFF_FFFF    # ticks since the deadline
                if limit < late < 1 << 31:
                    raise TiqoraError(f"pulse {k}: {got} of 2 edges came back on CAP0")
                continue
            evs.append(Event.decode(tp.read_reg(REG_EVENT)))
            got += 1
    tp.configure_capture(enable=0)
    return wave_from_events(evs, LOOP_PIN, periods), period


def likely_cause(results):
    """(step, hint) for the first failed qualify step, or None if every step passed."""
    for name, ok, _ in results:
        if not ok:
            step = name.split(":")[0]
            return step, QUALIFY_HINTS.get(step, "")
    return None


def qualify(tp: "Tiqora", seconds: float = 5.0, tol: float = 0.01,
            clock=None, sleep=None, host_latency: float = 0.002, loop: bool = False):
    """Qualify a chip or board through its serial port alone.

    Returns (passed, results), results a list of (step, ok, detail):
      link   ping answers with protocol version 1
      clock  two TIME reads `seconds` apart, timed by this computer's
             clock: the timebase runs at clock_hz within `tol`
      step   a +1,000,000-tick ADJ step shows up in the timebase, and
             a -1,000,000 step puts it back
      train  three pulses on TRIG0 at twice the link's minimum period:
             each armed on time, none left armed, the queue never
             overflowed
      loop   only with `loop` (a jumper from TRIG0 to CAP0): CAP0 stamps
             every edge of its own pulse train, and the wave meter reads
             their exact period and width back, within LOOP_TOL ticks
    `clock` and `sleep` default to time.monotonic and time.sleep; the
    cocotb test passes simulation-time versions.
    """
    import time as _t
    clock = clock or _t.monotonic
    sleep = sleep or _t.sleep
    res = []
    try:
        v = tp.ping()
        res.append(("link: ping answers, protocol version 1", v == 1, f"version {v}"))
    except TiqoraError as e:
        res.append(("link: ping answers, protocol version 1", False, str(e)))
        return False, res

    h0 = clock(); t0 = tp.time()
    sleep(seconds)
    h1 = clock(); t1 = tp.time()
    ticks = (t1 - t0) & 0xFFFF_FFFF
    rate = ticks / (h1 - h0)
    res.append((f"clock: timebase at {tp.clock_hz / 1e6:g} MHz within {tol * 100:g}%",
                abs(rate / tp.clock_hz - 1) <= tol,
                f"{rate / 1e6:.4f} MHz over {h1 - h0:.3f} s ({ticks} ticks)"))

    big = 1_000_000
    slack = tp.ticks(0.05)               # a read round trip at any sane baud
    a = tp.time(); tp.step(big); b = tp.time()
    up = (b - a) & 0xFFFF_FFFF
    tp.step(-big); c = tp.time()
    back = (c - b) & 0xFFFF_FFFF         # -big plus a round trip, mod 2^32
    ok = big <= up < big + slack and ((back + big) & 0xFFFF_FFFF) < slack
    res.append(("step: ADJ moves the timebase by exactly what was asked", ok,
                f"+{big} read as +{up}, then -{big} read as {back - (1 << 32) if back >= 1 << 31 else back}"))

    try:
        period = 2 * tp.min_train_period(host_latency)
        tp.pulse_train(0, period, 3, width=100, host_latency=host_latency)
        st = tp.status()
        ok = st.armed == 0 and not st.overflow and not st.late
        res.append(("train: 3 pulses on TRIG0, each armed in time", ok, str(st)))
    except TiqoraError as e:
        res.append(("train: 3 pulses on TRIG0, each armed in time", False, str(e)))

    if loop:
        name = "loop: CAP0 times TRIG0's pulses through a jumper, to the tick"
        try:
            w, period = loopback(tp, host_latency=host_latency)
            ok = (w.periods == LOOP_PERIODS and abs(w.period_min - period) <= LOOP_TOL
                  and abs(w.period_max - period) <= LOOP_TOL
                  and abs(w.high_sum - LOOP_PERIODS * LOOP_WIDTH) <= LOOP_PERIODS * LOOP_TOL)
            res.append((name, ok, f"asked {period} ticks, {LOOP_WIDTH} high; read {w}; "
                                  f"high total {w.high_sum}"))
        except (TiqoraError, ValueError) as e:
            res.append((name, False, str(e)))
    return all(r[1] for r in res), res


def write_qualify_report(path, passed, results, port, note=""):
    import datetime
    lines = ["# Tiqora-Serial: board qualification", "",
             f"- Date: {datetime.datetime.now().astimezone().isoformat(timespec='seconds')}",
             f"- Port: {port}", "- Source: measured on this board by `tpctl.py qualify`"]
    if note:
        lines.append(f"- {note}")
    lines += ["", "| Step | Result | Detail |", "|---|---|---|"]
    lines += [f"| {n} | {'PASS' if ok else 'FAIL'} | {d} |" for n, ok, d in results]
    cause = likely_cause(results)
    if cause:
        lines += ["", f"Likely cause ({cause[0]} failed first): {cause[1]}"]
    lines += ["", f"**{'QUALIFICATION PASSED' if passed else 'QUALIFICATION FAILED'}**", ""]
    with open(path, "w") as f:
        f.write("\n".join(lines))


class _FakeChip:
    """Enough of the chip to check the host side end to end."""

    def __init__(self):
        self.regs = {REG_TIME: 1000, REG_STAT: 1 << 4, REG_EVENT: 0}
        self.writes = []
        self._out = bytearray()
        self._in = bytearray()
        self.idled = []

    def idle(self, seconds: float):
        """The line stays silent: past the frame timeout (at 50 MHz) a
        half-received frame is dropped, as tp_host_uart.sv does."""
        self.idled.append(seconds)
        if seconds * 50_000_000 >= FRAME_TIMEOUT_CLOCKS:
            self._in.clear()

    def write(self, data: bytes):
        self._in += data
        while self._in:
            cmd = self._in[0]
            if cmd == CMD_PING:
                del self._in[0]
                self._out += bytes([RSP_MAGIC, 0x01])
            elif cmd == CMD_READ and len(self._in) >= 2:
                addr = self._in[1]
                del self._in[0:2]
                self._out += struct.pack("<I", self.regs.get(addr, 0))
                if addr == REG_TIME:
                    self.regs[REG_TIME] += 37      # the clock runs
            elif cmd == CMD_WRITE and len(self._in) >= 6:
                addr = self._in[1]
                val = struct.unpack("<I", bytes(self._in[2:6]))[0]
                del self._in[0:6]
                self.writes.append((addr, val))
                self._out += bytes([RSP_ACK])
            elif cmd not in (CMD_READ, CMD_WRITE, CMD_PING):
                del self._in[0]
                self._out += bytes([RSP_NAK])
            else:
                break                               # wait for more bytes

    def read(self, n: int) -> bytes:
        take = bytes(self._out[:n])
        del self._out[:n]
        return take


class _FakeBoard(_FakeChip):
    """_FakeChip whose timebase follows a fake host clock, with knobs to break it."""

    def __init__(self, clk, hz=DEFAULT_CLOCK_HZ, version=1, adj_works=True, overflow=False,
                 jumper=None):
        super().__init__()
        self.clk, self.hz, self.version = clk, hz, version
        self.adj, self.adj_works = 0, adj_works
        self.ovf = overflow
        if overflow:
            self.regs[REG_STAT] |= 1 << 6
        # jumper: None (no wire, CAP0 stays low), "good", or "slow" (the falling
        # edge reaches CAP0 two ticks late, as a long noisy wire might)
        self.jumper, self.queue, self.armed_at, self.pw, self.cfg = jumper, [], None, 16, 0

    def _loop(self, now):
        if self.armed_at is not None and ((now - self.armed_at - self.pw) & 0xFFFF_FFFF) < 1 << 31:
            at, self.armed_at = self.armed_at, None
            if self.jumper and (self.cfg & 1) and (self.cfg >> 16) & 1:
                for rising, t in ((True, at + 3), (False, at + 3 + self.pw + (2 if self.jumper == "slow" else 0))):
                    if len(self.queue) < 2:
                        self.queue.append((rising << 27) | (t & TS_MASK))
                    else:
                        self.ovf = True
        self.regs[REG_STAT] = ((len(self.queue) & 0xF) | ((not self.queue) << 4) | (self.ovf << 6)
                               | ((self.armed_at is not None) << 8))
        self.regs[REG_EVENT] = self.queue[0] if self.queue else 0

    def write(self, data: bytes):
        now = (int(self.clk.t * self.hz) + self.adj) & 0xFFFF_FFFF
        self.regs[REG_TIME] = now
        self._loop(now)
        pop = bytes(data[:2]) == bytes([CMD_READ, REG_EVENT]) and self.queue
        seen = len(self.writes)
        super().write(data)
        if pop:
            self.queue.pop(0)
        for addr, v in self.writes[seen:]:
            if addr == REG_CMP0:
                self.armed_at = v
            elif addr == REG_PW:
                self.pw = v
            elif addr == REG_CFG:
                self.cfg = v
        if self._out[:1] == bytes([RSP_MAGIC]):
            self._out[1] = self.version
        if self.writes and self.writes[-1][0] == REG_ADJ and self.adj_works:
            v = self.writes.pop()[1]
            self.adj += v - (1 << 32) if v >= 1 << 31 else v
        self.clk.t += 0.0002                # every exchange costs 0.2 ms


class _FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def qualify_selftest() -> int:
    fails = 0

    def case(name, want_pass, step=None, loop=False, **knobs):
        nonlocal fails
        clk = _FakeClock()
        tp = Tiqora(transport=_FakeBoard(clk, **knobs))
        ok, res = qualify(tp, 5.0, clock=clk, sleep=clk.sleep, loop=loop)
        cause = likely_cause(res)
        good = (ok == want_pass and (step is None or any(not r[1] and r[0].startswith(step) for r in res))
                and (cause is None if want_pass else cause is not None and cause[0] == step and cause[1]))
        fails += not good
        print(f"  {'ok  ' if good else 'FAIL'}  {name}")

    print("\n=== tpctl qualify self-test (simulated board) ===\n")
    case("a good board passes", True)
    case("a wrong protocol version fails the link step", False, "link", version=2)
    case("an undivided 100 MHz clock fails the clock step", False, "clock", hz=100_000_000)
    case("a clock 2% fast fails the clock step", False, "clock", hz=51_000_000)
    case("a clock 0.2% off passes", True, hz=50_100_000)
    case("an ADJ register that does nothing fails the step step", False, "step", adj_works=False)
    case("an overflowed queue fails the train step", False, "train", overflow=True)
    case("a wrong clock and an overflowed queue: the clock step is the likely cause", False, "clock",
         hz=100_000_000, overflow=True)
    case("--loopback with the jumper fitted passes", True, loop=True, jumper="good")
    case("--loopback with no jumper fails the loop step", False, "loop", loop=True)
    case("--loopback with falling edges stamped two ticks late fails the loop step", False, "loop",
         loop=True, jumper="slow")
    # every step the checker runs has a hint, and runs in QUALIFY_STEPS order
    clk = _FakeClock()
    names = [r[0].split(":")[0] for r in qualify(Tiqora(transport=_FakeBoard(clk, jumper="good")), 5.0,
                                                 clock=clk, sleep=clk.sleep, loop=True)[1]]
    good = names == list(QUALIFY_STEPS) and all(QUALIFY_HINTS.get(n) for n in names)
    fails += not good
    print(f"  {'ok  ' if good else 'FAIL'}  the steps run in QUALIFY_STEPS order, each with a hint ({', '.join(names)})")
    print(f"\n{12 - fails} of 12 cases right")
    print("QUALIFY SELF-TEST PASSED" if fails == 0 else "QUALIFY SELF-TEST FAILED")
    return 1 if fails else 0


def selftest() -> int:
    fake = _FakeChip()
    tp = Tiqora(transport=fake, clock_hz=50_000_000)
    checks = failures = 0

    def chk(cond, name):
        nonlocal checks, failures
        checks += 1
        if cond:
            print(f"  ok    {name}")
        else:
            failures += 1
            print(f"  FAIL  {name}")

    print("\n=== tpctl self-test (no hardware) ===\n")

    chk(tp.ping() == 1, "ping returns the protocol version")

    t = tp.time()
    chk(t == 1000, "reading the timebase decodes little endian")
    chk(tp.time() > t, "successive reads see the clock advance")

    tp.configure_capture(enable=0xFF)
    chk(fake.writes[-1] == (REG_CFG, 0x0000_00FF), "capture enable encodes")

    tp.configure_capture(enable=0x0F, falling=0xF0, both_edges=True)
    chk(fake.writes[-1] == (REG_CFG, 0x0001_F00F),
        "edge selection and both-edges encode")

    tp.arm(0, 0x1234_5678)
    chk(fake.writes[-1] == (REG_CMP0, 0x1234_5678), "arming channel 0 encodes")

    tp.pulse(0b101)
    chk(fake.writes[-1] == (REG_PULSE, 0b101), "pulse mask encodes")

    tp.step(-1000)
    chk(fake.writes[-1] == (REG_ADJ, (-1000) & 0xFFFF_FFFF),
        "a negative step encodes as two's complement")

    tp.trim(1.0)
    addr, val = fake.writes[-1]
    chk(addr == REG_RATE and val == round(1e-6 * (1 << 24)),
        "a +1 ppm trim encodes to the fractional rate")
    tp.trim(-1.0)
    chk(fake.writes[-1][1] & 0x8000_0000 != 0, "a negative trim sets the sign")

    chk(tp.ticks(0.001) == 50_000, "one millisecond is 50,000 ticks at 50 MHz")

    ev = Event.decode(0x1800_0101)
    chk(not ev.software and ev.channel == 1 and ev.rising
        and ev.timestamp == 0x101, "a hardware event word decodes")
    ev = Event.decode(0xD800_0277)
    chk(ev.software and ev.channel == 5, "a software mark decodes")

    st = Status.decode((1 << 4) | (0b0001 << 8) | (0xA5 << 16))
    chk(st.empty and st.armed == 1 and st.levels == 0xA5,
        "the status word decodes")
    st = Status.decode((1 << 6) | 2)
    chk(st.overflow and st.count == 2, "overflow and queue count decode")
    st = Status.decode(1 << 7)
    chk(st.late and not st.overflow and "LATE" in str(st),
        "the sticky LATE bit decodes and prints")

    fake.regs[REG_STAT] = 0
    fake.regs[REG_EVENT] = 0x1800_0101
    got = tp.pop()
    chk(got is not None and got.channel == 1, "pop returns a decoded event")
    fake.regs[REG_STAT] = 1 << 4
    chk(tp.pop() is None, "pop returns None on an empty queue")

    def edges(*pairs):     # (rising, timestamp) on channel 2
        return [Event(False, 2, r, t & TS_MASK) for r, t in pairs]
    w = wave_from_events(edges((0, 50), (1, 100), (0, 400), (1, 1100), (0, 1400),
                               (1, 2101), (0, 2400)), 2, 2)
    chk(w.periods == 2 and w.period_sum == 2001 and w.high_sum == 600
        and w.period_min == 1000 and w.period_max == 1001,
        "wave_from_events: period, high time and spread from a falling-edge start")
    w = wave_from_events(edges((1, TS_MASK - 99), (0, 200), (1, 900)), 2, 1)
    chk(w.period_sum == 1000 and w.high_sum == 300,
        "wave_from_events: correct across the 27-bit timestamp wrap")
    w = wave_from_events([Event(True, 2, True, 5)] + edges((1, 0), (0, 10))
                         + [Event(False, 3, True, 12)] + edges((1, 40)), 2, 1)
    chk(w.period_sum == 40 and w.high_sum == 10,
        "wave_from_events: skips software marks and other pins")
    try:
        wave_from_events(edges((1, 0), (0, 10), (0, 20), (1, 40)), 2, 1)
        chk(False, "wave_from_events: two falling edges in a row raise LostEdge")
    except LostEdge:
        chk(True, "wave_from_events: two falling edges in a row raise LostEdge")
    try:
        wave_from_events(edges((1, 0), (0, 10)), 2, 1)
        chk(False, "wave_from_events: too few edges raise ValueError")
    except ValueError:
        chk(True, "wave_from_events: too few edges raise ValueError")
    chk(abs(Wave(4, 4000, 1200, 1000, 1000).frequency(50_000_000) - 50_000.0) < 1e-6
        and Wave(4, 4000, 1200, 1000, 1000).duty() == 0.3,
        "frequency and duty from the sums")

    chk(tp.min_train_period() == 25 * 10 * 50_000_000 // 115_200 + 1,
        "pulse_train limit: 25 bytes of 10 bits per step at 115200 baud")
    n_writes = len(fake.writes)
    try:
        tp.pulse_train(0, tp.min_train_period() - 1, 3)
        chk(False, "pulse_train refuses a period below the limit, writing nothing")
    except ValueError:
        chk(len(fake.writes) == n_writes,
            "pulse_train refuses a period below the limit, writing nothing")

    try:
        tp.write_reg(99, 0)
        chk(False, "an out-of-range register is rejected")
    except ValueError:
        chk(True, "an out-of-range register is rejected")

    # a host that died mid-frame: a write cut after its address and one byte
    chk(abs(tp.frame_timeout() - 888_832 / 50e6) < 1e-12 and 0.0156 < tp.frame_timeout() < 1.0,
        "frame timeout is 2^11 bit times, 888,832 clocks (17.78 ms at 50 MHz): over a 15.6 ms host gap, under the 1 s reply timeout")
    n_writes = len(fake.writes)
    fake.write(bytes([CMD_WRITE, REG_PW, 0xAA]))
    try:
        tp.ping()
        chk(False, "a ping straight after a cut frame is eaten as its data")
    except TiqoraError:
        chk(True, "a ping straight after a cut frame is eaten as its data")
    chk(tp.resync() == 1 and len(fake.writes) == n_writes and fake.idled[-1] >= tp.frame_timeout(),
        "resync() stays silent past the frame timeout, then pings: nothing written")
    chk(tp.ping() == 1, "and the link answers normally afterwards")

    print(f"\n{checks} checks, {failures} failures")
    print("SELF-TEST PASSED\n" if failures == 0 else "SELF-TEST FAILED\n")
    return 1 if failures else 0


# ---------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Control a Tiqora-Serial chip")
    ap.add_argument("--port", "-p", help="serial port, e.g. /dev/ttyACM0 or COM3")
    ap.add_argument("--baud", "-b", type=int, default=DEFAULT_BAUD)
    ap.add_argument("--clock", type=int, default=DEFAULT_CLOCK_HZ,
                    help="chip clock in Hz, for tick/second conversion")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("selftest", help="check the host code with no hardware")
    sub.add_parser("ping",   help="check the link")
    sub.add_parser("time",   help="read the timebase")
    sub.add_parser("status", help="read and decode the status word")
    sub.add_parser("drain",  help="print every queued event")
    sub.add_parser("watch",  help="print events as they arrive, until Ctrl-C")

    p = sub.add_parser("read", help="read a register"); p.add_argument("addr", type=int)
    p = sub.add_parser("write", help="write a register")
    p.add_argument("addr", type=int); p.add_argument("value")
    p = sub.add_parser("pulse", help="fire trigger channels now")
    p.add_argument("mask")
    p = sub.add_parser("arm", help="arm a trigger this many seconds from now")
    p.add_argument("channel", type=int); p.add_argument("seconds", type=float)
    p = sub.add_parser("train", help="n trigger pulses, each on an exact tick")
    p.add_argument("channel", type=int); p.add_argument("hz", type=float); p.add_argument("n", type=int)
    p.add_argument("--width", type=int, default=None, help="pulse width in ticks")
    p.add_argument("--latency", type=float, default=0.002, help="link round-trip latency, s")
    p = sub.add_parser("qualify", help="qualify a board: link, clock, ADJ step, pulse train")
    p.add_argument("--seconds", type=float, default=5.0, help="clock check duration")
    p.add_argument("--tol", type=float, default=0.01, help="clock tolerance (0.01 = 1%%)")
    p.add_argument("--latency", type=float, default=0.002, help="link round-trip latency, s")
    p.add_argument("--report", default="qualify_report.md")
    p.add_argument("--loopback", action="store_true",
                   help="also run the loop step: needs a jumper from TRIG0 (uo_out[0]) to CAP0 (ui_in[0])")
    p.add_argument("--bit", help="the bitstream on the board, for the report's hash")
    sub.add_parser("qualify-selftest", help="the qualify checker against a simulated board")
    p = sub.add_parser("freq", help="measure frequency and duty cycle on a capture pin")
    p.add_argument("channel", type=int); p.add_argument("--periods", type=int, default=8)
    p = sub.add_parser("capture", help="enable capture channels")
    p.add_argument("enable", help="bit mask, e.g. 0xFF")

    a = ap.parse_args(argv)

    if a.cmd == "selftest":
        return selftest()
    if a.cmd == "qualify-selftest":
        return qualify_selftest()

    tp = Tiqora(a.port, a.baud, a.clock)

    if a.cmd == "ping":
        print(f"Tiqora-Serial, protocol version {tp.ping()}")
    elif a.cmd == "time":
        t = tp.time()
        print(f"{t} ticks  ({t / a.clock:.6f} s at {a.clock/1e6:g} MHz)")
    elif a.cmd == "status":
        print(tp.status())
    elif a.cmd == "read":
        print(f"0x{tp.read_reg(a.addr):08X}")
    elif a.cmd == "write":
        tp.write_reg(a.addr, int(a.value, 0)); print("ok")
    elif a.cmd == "pulse":
        tp.pulse(int(a.mask, 0)); print("ok")
    elif a.cmd == "arm":
        at = tp.time() + tp.ticks(a.seconds)
        tp.arm(a.channel, at); print(f"trigger {a.channel} armed for tick {at}")
    elif a.cmd == "capture":
        tp.configure_capture(enable=int(a.enable, 0)); print("ok")
    elif a.cmd == "train":
        period = int(round(a.clock / a.hz))
        t0 = tp.pulse_train(a.channel, period, a.n, a.width, host_latency=a.latency)
        print(f"{a.n} pulses on trigger {a.channel}, {period} ticks apart, first at tick {t0}")
    elif a.cmd == "qualify":
        passed, results = qualify(tp, a.seconds, a.tol, host_latency=a.latency, loop=a.loopback)
        for n, ok, d in results:
            print(f"  {'PASS' if ok else 'FAIL'}  {n}  ({d})")
        cause = likely_cause(results)
        if cause:
            print(f"\nlikely cause ({cause[0]} failed first): {cause[1]}")
        note = ""
        if a.bit:
            import hashlib
            note = f"Bitstream: {a.bit} (SHA-256 {hashlib.sha256(open(a.bit, 'rb').read()).hexdigest()})"
        write_qualify_report(a.report, passed, results, a.port, note)
        print(f"\nreport: {a.report}")
        print("QUALIFICATION PASSED" if passed else "QUALIFICATION FAILED")
        return 0 if passed else 1
    elif a.cmd == "freq":
        w = tp.measure_wave(a.channel, a.periods)
        print(f"pin {a.channel}: {w.frequency(a.clock):.3f} Hz, {w}")
    elif a.cmd == "drain":
        evs = tp.drain()
        print(f"{len(evs)} event(s)")
        for e in evs:
            print("  " + str(e))
    elif a.cmd == "watch":
        print("watching for events, Ctrl-C to stop")
        try:
            for e in tp.events():
                print("  " + str(e))
        except KeyboardInterrupt:
            print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
