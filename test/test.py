import os
# test.py — cocotb tests for Tiqora-Serial.
#
# These drive the chip the way the demo board does: a serial line into
# ui_in[3] and a serial line out of uo_out[4], plus the capture pins. No
# hierarchy peeking except one probe of the timebase, which is the only
# way to check a tick-exact claim from outside.
#
# Positional time units, not units=/unit=, because the keyword was renamed
# in cocotb 2.0 and the positional form works on both 1.x and 2.x.

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, FallingEdge, ClockCycles, Timer, First, ReadOnly
try:  # cocotb 2.x exposes these only from the private module
    from cocotb._bridge import bridge, resume
except ImportError:  # pragma: no cover - older cocotb
    from cocotb import bridge, resume

CLK_NS = 20                 # 50 MHz
DIV    = 434                # clocks per serial bit, fixed in the silicon
BIT_NS = DIV * CLK_NS       # 8.68 us -> 115200 baud

RX_BIT = 3                  # ui_in[3]
TX_BIT = 4                  # uo_out[4]

CMD_WRITE, CMD_READ, CMD_PING = 0x01, 0x02, 0x03
RSP_ACK, RSP_NAK, RSP_MAGIC = 0x06, 0x15, 0x5A
REG_TIME, REG_EVENT, REG_STAT, REG_CFG = 0, 1, 2, 3
REG_CMP0, REG_PW, REG_PULSE = 4, 7, 10


def set_rx(dut, level):
    v = int(dut.ui_in.value)
    dut.ui_in.value = (v | (1 << RX_BIT)) if level else (v & ~(1 << RX_BIT))


def get_tx(dut):
    return (int(dut.uo_out.value) >> TX_BIT) & 1


async def reset(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, "ns").start())
    dut.ena.value = 1
    dut.uio_in.value = 0
    dut.ui_in.value = 1 << RX_BIT          # serial idles high
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 10)


async def send_byte(dut, b):
    set_rx(dut, 0)                          # start bit
    await Timer(BIT_NS, "ns")
    for i in range(8):
        set_rx(dut, (b >> i) & 1)           # least significant bit first
        await Timer(BIT_NS, "ns")
    set_rx(dut, 1)                          # stop bit
    await Timer(BIT_NS, "ns")


async def recv_byte(dut, timeout_bits=40):
    """Wait for a start bit and collect one byte."""
    waited = 0.0
    while get_tx(dut) == 1:
        await Timer(BIT_NS / 8, "ns")
        waited += 0.125
        if waited > timeout_bits:
            raise TimeoutError("no serial reply from the chip")
    await Timer(BIT_NS * 1.5, "ns")         # into the centre of bit 0
    b = 0
    for i in range(8):
        b |= get_tx(dut) << i
        await Timer(BIT_NS, "ns")
    return b


async def host_read(dut, addr):
    await send_byte(dut, CMD_READ)
    await send_byte(dut, addr)
    v = 0
    for i in range(4):
        v |= (await recv_byte(dut)) << (8 * i)
    return v


async def host_write(dut, addr, value):
    await send_byte(dut, CMD_WRITE)
    await send_byte(dut, addr)
    for i in range(4):
        await send_byte(dut, (value >> (8 * i)) & 0xFF)
    ack = await recv_byte(dut)
    assert ack == RSP_ACK, f"write to {addr} not acknowledged: 0x{ack:02X}"


GL = os.environ.get("GATES") == "yes"   # no internal hierarchy after hardening


@cocotb.test()
async def test_ping(dut):
    """The link answers and identifies itself."""
    await reset(dut)
    await send_byte(dut, CMD_PING)
    assert await recv_byte(dut) == RSP_MAGIC, "wrong magic byte"
    assert await recv_byte(dut) == 0x01, "wrong protocol version"


@cocotb.test()
async def test_bad_command_nak(dut):
    """Garbage is refused rather than misinterpreted."""
    await reset(dut)
    await send_byte(dut, 0xFF)
    assert await recv_byte(dut) == RSP_NAK


@cocotb.test()
async def test_timebase_runs(dut):
    """The timebase advances, and reads decode little endian."""
    await reset(dut)
    a = await host_read(dut, REG_TIME)
    await ClockCycles(dut.clk, 2000)
    b = await host_read(dut, REG_TIME)
    assert b > a, f"timebase did not advance: {a} then {b}"


@cocotb.test()
async def test_capture_over_serial(dut):
    """An edge on a capture pin comes back as a decoded event."""
    await reset(dut)
    await host_write(dut, REG_CFG, 0x0000_00FF)     # all channels, rising

    dut.ui_in.value = int(dut.ui_in.value) | (1 << 0)   # CAP0 rises
    await ClockCycles(dut.clk, 20)

    st = await host_read(dut, REG_STAT)
    assert (st & 0xF) >= 1, f"no event queued, status 0x{st:08X}"

    ev = await host_read(dut, REG_EVENT)
    assert (ev >> 31) == 0, "event should be a hardware capture"
    assert ((ev >> 28) & 7) == 0, "event should be on channel 0"
    assert ((ev >> 27) & 1) == 1, "event should be a rising edge"

    st = await host_read(dut, REG_STAT)
    assert (st >> 4) & 1, "reading the event register should have popped it"


FRAME_TIMEOUT_CLOCKS = 434 << 11    # tp_host_uart TOW = 11: 2^11 bit times of 434 clocks, 17.78 ms at 50 MHz


@cocotb.test()
async def test_cut_frame_timeout(dut):
    """A host dies mid-frame and the next host's first command is still a
    command: the chip drops the cut frame after 2^11 silent bit times
    (888,832 clocks)."""
    await reset(dut)
    for b in (CMD_WRITE, REG_CFG, 0xAA):             # a write to CFG cut after 1 data byte
        await send_byte(dut, b)
    await Timer(FRAME_TIMEOUT_CLOCKS // 2 * CLK_NS, "ns")
    await send_byte(dut, CMD_PING)                   # too soon: eaten as a data byte
    try:
        await recv_byte(dut)
        answered = True
    except TimeoutError:
        answered = False
    assert not answered, "a ping half a timeout after a cut frame should be its data"
    await Timer((FRAME_TIMEOUT_CLOCKS + 1000) * CLK_NS, "ns")   # the host is gone
    await send_byte(dut, CMD_PING)                   # the next host
    r = [await recv_byte(dut), await recv_byte(dut)]
    assert r == [RSP_MAGIC, 0x01], f"ping after the timeout answered {r}"
    await host_write(dut, REG_CFG, 0x0000_0001)      # a whole write lands: CAP0 rising
    dut.ui_in.value = int(dut.ui_in.value) | (1 << 0)
    await ClockCycles(dut.clk, 20)
    ev = await host_read(dut, REG_EVENT)
    assert (ev >> 27) & 0x1F == 0b0_000_1, f"CAP0 rising should be queued, EVENT 0x{ev:08X}"


@cocotb.test()
async def test_resync_after_cut_frame(dut):
    """tpctl.resync(), unmodified, on the RTL: after a dead host's cut frame
    it idles past the frame timeout and the link answers."""
    await reset(dut)
    for b in (CMD_WRITE, REG_PW, 0x11, 0x22):        # a write cut after 2 data bytes
        await send_byte(dut, b)
    v = await bridge(lambda: _host(dut).resync())()
    assert v == 0x01, f"resync() returned version {v}"


@cocotb.test(skip=GL)   # reads the internal timebase; pins-only in GL runs
async def test_trigger_lands_on_exact_tick(dut):
    """The claim the chip exists for, driven entirely over serial.

    The deadline has to be far enough ahead that the six-byte serial write
    that arms it completes first: one byte is ten bits of 434 clocks, so
    arming costs about 26,000 clocks. A deadline 20,000 ticks out has
    already passed by the time the chip receives it.
    """
    await reset(dut)
    await host_write(dut, REG_PW, 200)

    now = await host_read(dut, REG_TIME)
    deadline = (now + 400_000) & 0xFFFFFFFF          # ~8 ms at 50 MHz
    await host_write(dut, REG_CMP0, deadline)

    tb = dut.user_project.u_soc.u_sync.now
    prev = int(dut.uo_out.value) & 1
    fired_at = None

    # uo_out is static while we wait, so waiting on any change is far
    # cheaper than stepping the clock 400,000 times
    for _ in range(64):
        await First(dut.uo_out.value_change, Timer(1, "ms"))
        await ReadOnly()
        cur = int(dut.uo_out.value) & 1
        if cur and not prev:
            fired_at = int(tb.value)
            break
        prev = cur
        await RisingEdge(dut.clk)

    assert fired_at is not None, "trigger never fired"
    assert fired_at == deadline, \
        f"fired at tick {fired_at}, programmed for {deadline}"


# --- the host-side wave meter (sw/tpctl.py) on the real RTL ---------------
import sys as _sys
_sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sw"))
import tpctl  # noqa: E402

REG_CFG_BOTH = 1 << 16


async def _square_wave(dut, high, low, state):
    """Drive CAP0 (ui_in[0]) high `high` clocks, low `low` clocks, until
    state['run'] goes False. Edges sit 0.5 ns off the integer-ns grid the
    serial helpers use, so the two never write ui_in in the same step."""
    await Timer(500, "ps")
    while state["run"]:
        dut.ui_in.value = int(dut.ui_in.value) | 1
        await Timer(high * CLK_NS, "ns")
        dut.ui_in.value = int(dut.ui_in.value) & ~1
        await Timer(low * CLK_NS, "ns")


class _SimSerial:
    """tpctl's transport (write(bytes), read(n)) on the bench's serial pins,
    so the unmodified host library runs against the RTL: tpctl runs in a
    cocotb.bridge thread and every byte goes through cocotb.resume."""

    def __init__(self, dut):
        self.dut = dut

    async def _send(self, data):
        for b in data:
            await send_byte(self.dut, b)

    async def _recv(self, n):
        out = bytearray()
        try:
            for _ in range(n):
                out.append(await recv_byte(self.dut))
        except TimeoutError:
            pass
        return bytes(out)

    async def _idle(self, seconds):
        await Timer(round(seconds * 1e9), "ns")

    def write(self, data):
        resume(self._send)(bytes(data))

    def idle(self, seconds):
        """tpctl.resync(): the line stays silent for `seconds` of sim time."""
        resume(self._idle)(seconds)

    def read(self, n):
        return resume(self._recv)(n)


def _host(dut):
    return tpctl.Tiqora(transport=_SimSerial(dut))


@cocotb.test()
async def test_board_qualify_loopback(dut):
    """tpctl's qualify(loop=True), unmodified, with the bench's jumper from
    TRIG0 (uo_out[0]) to CAP0 (ui_in[0]): `tpctl.py qualify --loopback` on a
    real board. The chip stamps its own pulses, and the wave meter must read
    back exactly the period and width the deadlines asked for."""
    from cocotb.utils import get_sim_time
    await reset(dut)

    async def jumper():
        # a wire: TRIG0 changes on a rising edge and reaches CAP0 before the
        # next one; written half a nanosecond off the serial helpers' grid
        while True:
            await FallingEdge(dut.clk)
            await Timer(500, "ps")
            v = int(dut.uo_out.value) & 1
            dut.ui_in.value = (int(dut.ui_in.value) & ~1) | v
    cocotb.start_soon(jumper())
    save = _pin_log(dut, "LOOP_TRACE", trig=True)

    async def _wait(s):
        await Timer(int(s * 1e9), "ns")

    def run():
        tp = _host(dut)
        passed, results = tpctl.qualify(tp, seconds=0.002, clock=lambda: get_sim_time("sec"),
                                        sleep=resume(_wait), host_latency=0.0, loop=True)
        return passed, results, tp
    passed, results, tp = await bridge(run)()
    save()
    for name, ok, detail in results:
        dut._log.info("%s  %s  (%s)", "PASS" if ok else "FAIL", name, detail)
    assert passed, [r for r in results if not r[1]]
    assert [r[0].split(":")[0] for r in results] == list(tpctl.QUALIFY_STEPS)
    # in simulation the jumper is ideal: exact to the tick, no tolerance used
    period = tpctl.LOOP_WIDTH + 3 * tp.min_train_period(0.0)
    want = f"{tpctl.LOOP_PERIODS} periods: {period:.1f} ticks each (min {period}, max {period})"
    assert want in results[-1][2], results[-1][2]
    assert f"high total {tpctl.LOOP_PERIODS * tpctl.LOOP_WIDTH}" in results[-1][2], results[-1][2]


def _pin_log(dut, var, trig=False):
    """With the environment variable `var` naming a file, log every change of
    the host line (RX), the reply line (TX) and CAP0 (and TRIG0 with `trig`),
    by clock, for docs/tools/meter_wave.py and loop_wave.py. Returns a
    function that writes the file."""
    path = os.environ.get(var)
    if not path:
        return lambda: None
    trace = []

    async def run():
        n, last = 0, None
        while True:
            await RisingEdge(dut.clk)
            await ReadOnly()
            ui = int(dut.ui_in.value)
            now = ((ui >> RX_BIT) & 1, get_tx(dut), ui & 1) + ((int(dut.uo_out.value) & 1,) if trig else ())
            for name, a, b in zip(("rx", "tx", "cap", "trig"), last or (None,) * 4, now):
                if a != b:
                    trace.append(f"n {n} {name} {b}")
            last = now
            n += 1
    cocotb.start_soon(run())

    def save():
        with open(path, "w") as f:
            f.write("\n".join(trace) + "\n")
    return save


@cocotb.test()
async def test_wave_meter(dut):
    """tpctl's Tiqora.measure_wave, unmodified, over the bench's serial line:
    a 120,000-clock wave, 40,000 high (417 Hz, 33.3% duty at 50 MHz),
    measured exactly from the chip's timestamps."""
    await reset(dut)
    save = _pin_log(dut, "METER_TRACE")
    state = {"run": True}
    cocotb.start_soon(_square_wave(dut, 40_000, 80_000, state))
    w = await bridge(lambda: _host(dut).measure_wave(0, 3, timeout=3600))()
    state["run"] = False
    save()
    dut._log.info("wave: %s, %.3f Hz", w, w.frequency())
    assert w.periods == 3
    assert w.period_sum == 3 * 120_000, f"period sum {w.period_sum}"
    assert w.high_sum == 3 * 40_000, f"high sum {w.high_sum}"
    assert w.period_min == w.period_max == 120_000


@cocotb.test()
async def test_wave_meter_too_fast(dut):
    """A wave faster than the serial link can drain the two-event queue is
    reported as lost edges (LostEdge), never as a wrong frequency."""
    await reset(dut)
    save = _pin_log(dut, "METER_FAST_TRACE")
    state = {"run": True}
    cocotb.start_soon(_square_wave(dut, 5_000, 5_000, state))

    def run():
        try:
            _host(dut).measure_wave(0, 3, timeout=3600)
            return False
        except tpctl.LostEdge:
            return True
    raised = await bridge(run)()
    state["run"] = False
    save()
    assert raised, "a 10,000-clock wave should overrun the queue"


@cocotb.test()
async def test_pulse_train(dut):
    """tpctl's Tiqora.pulse_train, unmodified: 4 pulses on TRIG0 at the
    shortest period this 115,200-baud link allows, every rising edge exactly
    one period after the last and every pulse the programmed width, seen at
    the pin; then a too-short period is refused before anything is armed."""
    await reset(dut)
    rises, widths = [], []
    # With PULSE_TRACE=<file>, also log every change of the host line (RX),
    # the reply line (TX) and TRIG0, by clock, for docs/tools/train_wave.py
    trace = [] if os.environ.get("PULSE_TRACE") else None

    async def scope():
        n = 0
        prev = 0
        high = 0
        last = None
        while True:
            await RisingEdge(dut.clk)
            await ReadOnly()
            cur = int(dut.uo_out.value) & 1
            if trace is not None:
                now = ((int(dut.ui_in.value) >> RX_BIT) & 1, get_tx(dut), cur)
                for name, a, b in zip(("rx", "tx", "trig"), last or (None,) * 3, now):
                    if a != b:
                        trace.append(f"n {n} {name} {b}")
                last = now
            if cur and not prev:
                rises.append(n)
                high = 0
            if cur:
                high += 1
            elif prev:
                widths.append(high)
            prev = cur
            n += 1
    cocotb.start_soon(scope())

    def run():
        tp = _host(dut)
        period = tp.min_train_period()
        tp.pulse_train(0, period, 4, width=150)
        try:
            tp.pulse_train(0, period - 1, 2)
            refused = False
        except ValueError:
            refused = True
        return period, refused
    period, refused = await bridge(run)()
    await ClockCycles(dut.clk, 400)
    dut._log.info("period %d, rises %s, widths %s", period, rises, widths)
    if trace is not None:
        with open(os.environ["PULSE_TRACE"], "w") as f:
            f.write(f"period {period}\n" + "\n".join(trace) + "\n")
    assert len(rises) == 4, f"{len(rises)} pulses"
    assert [b - a for a, b in zip(rises, rises[1:])] == [period] * 3
    assert widths == [150] * 4, f"widths {widths}"
    assert refused, "a period under min_train_period() must be refused"


@cocotb.test()
async def test_board_qualify(dut):
    """tpctl's qualify(), unmodified, against the RTL through the pins: the
    same four steps `tpctl.py qualify` runs on a real board (link, clock,
    ADJ step, pulse train), with simulation time standing in for the host's
    clock. Three TRIG0 pulses must appear at the pin."""
    from cocotb.utils import get_sim_time
    await reset(dut)
    rises = []

    async def scope():
        prev = 0
        while True:
            await RisingEdge(dut.clk)
            await ReadOnly()
            cur = int(dut.uo_out.value) & 1
            if cur and not prev:
                rises.append(1)
            prev = cur
    cocotb.start_soon(scope())

    async def _wait(s):
        await Timer(int(s * 1e9), "ns")

    def run():
        tp = _host(dut)
        return tpctl.qualify(tp, seconds=0.002, clock=lambda: get_sim_time("sec"),
                             sleep=resume(_wait), host_latency=0.0)
    passed, results = await bridge(run)()
    for name, ok, detail in results:
        dut._log.info("%s  %s  (%s)", "PASS" if ok else "FAIL", name, detail)
    assert passed, [r for r in results if not r[1]]
    assert len(results) == 4
    assert len(rises) == 3, f"{len(rises)} TRIG0 pulses"
