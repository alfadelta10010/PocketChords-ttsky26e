# Adversarial tests for tt_um_alfadelta10010_pocketchords.
#
# Expected values are derived from docs/info.md and the header comment of
# src/project.v (equal temperament at 971 kHz, the chord table, the tempo
# list, the button rules), not from the RTL tables. Pin-level, so they run on
# RTL and on the gate-level netlist; white-box reads of semi/oct/tempo are
# extra checks on RTL only.
#
#   make -B COCOTB_TEST_MODULES=test_adv            (RTL, about 30 minutes)
#   make -B COCOTB_TEST_MODULES=test_adv GATES=yes  (GL)
#   ADV_ONLY=<regex> selects tests by name; ADV_SEED=<n> reseeds the random ones.
#
# Tests marked expect_fail reproduce known, documented limits (docs/info.md):
# adv_00 is a LATCH before the serial clock has ever run (the pad shift
# register has no reset).

import os
import random

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb.types import LogicArray
from cocotb.utils import get_sim_time

from test import BUTTONS, CLK_NS, LATCH, PCLK, PDATA, SEG, Bench

# uo[6:0] is the 7-segment display: blank or one of the seven letters.
# Which letter, and when, is checked by test.py; here it must never be
# anything else.
GLYPHS = {0} | set(SEG.values())
# The segments are combinational from flops, so on the gate-level netlist
# (unit gate delays) they pass through other patterns for a few ns while a
# letter changes. A pattern counts only if it lasts longer than this; real
# changes happen at most once per 1030 ns clock.
GLITCH_NS = 200

GL = os.environ.get("GATES") == "yes"
ONLY = os.environ.get("ADV_ONLY", "")  # regex on the test name; others are skipped


def adv_test(**kw):
    def deco(f):
        import re

        skip = bool(ONLY) and not re.search(ONLY, f.__name__)
        return cocotb.test(skip=skip, **kw)(f)

    return deco


SEED = int(os.environ.get("ADV_SEED", "20261128"))

# ----------------------------------------------------------------------------
# Reference model, from the spec
# ----------------------------------------------------------------------------
F_SPEC = 971000.0
TICK = 1 << 14


def et_freq(note, octave):
    """Equal temperament, A4 = 440 Hz; note 0..11 = C..B."""
    midi = 12 * (octave + 1) + note
    return 440.0 * 2 ** ((midi - 69) / 12)


# clocks per half period in octave 7: the nearest integer divider at 971 kHz
HP7 = [round(F_SPEC / (2 * et_freq(n, 7))) for n in range(12)]
CHORD = {0: [0, 4, 7, 12], 1: [0, 3, 7, 12], 2: [0, 4, 7, 10], 3: [0, 5, 7, 12]}
NOTES_PER_S = [1.85, 2.12, 2.47, 2.96, 3.70, 4.94, 7.41, 14.8]
HP_MAX = HP7[0] << 4  # C3: the longest legal half period, in clocks
SIX = {"UP", "DOWN", "LEFT", "RIGHT", "L", "R"}
DPAD = ["UP", "DOWN", "LEFT", "RIGHT"]
LAST8 = ["UP", "DOWN", "LEFT", "RIGHT", "A", "X", "L", "R"]


def hp(note, noct):
    """Clocks per half period; noct 0..4 = octave 3..7."""
    return HP7[note] << (4 - noct)


HP_DECODE = {hp(n, o): (n, o) for n in range(12) for o in range(5)}
assert len(HP_DECODE) == 60


def tone(root, oct_, ivl):
    s = root + ivl
    return s % 12, oct_ + s // 12


def step_clk(tempo):
    """Clocks per step: the doc's notes/s list is fclk / (2 (16 - 2 t) 2^14)."""
    return 2 * (16 - 2 * tempo) * TICK


def move(root, oct_, d):
    if d == "UP":
        return root, min(oct_ + 1, 3)
    if d == "DOWN":
        return root, max(oct_ - 1, 0)
    if d == "RIGHT":
        if root < 11:
            return root + 1, oct_
        return (0, oct_ + 1) if oct_ < 3 else (root, oct_)
    if d == "LEFT":
        if root > 0:
            return root - 1, oct_
        return (11, oct_ - 1) if oct_ > 0 else (root, oct_)
    raise ValueError(d)


def retempo(t, s):
    return min(t + 1, 7) if s == "R" else max(t - 1, 0)


class Adv(Bench):
    """Bench + an always-on output monitor and a segment scoreboard."""

    def __init__(self, dut):
        super().__init__(dut)
        self.edges = []
        self.errors = []
        self.xpins = 0
        self.mon = None
        self.t_rel = 0

    def _drive(self):
        if self.xpins:
            s = "".join(
                "x" if (self.xpins >> i) & 1 else str((self.ui >> i) & 1)
                for i in range(7, -1, -1)
            )
            self.dut.ui_in.value = LogicArray(s)
        else:
            self.dut.ui_in.value = self.ui

    async def _monitor(self):
        v0 = self.dut.uo_out.value
        prev = int(v0) >> 7 if v0.is_resolvable else None
        bad = None  # (time, pattern) of a non-letter not yet replaced
        while True:
            await self.dut.uo_out.value_change
            v = self.dut.uo_out.value
            t = get_sim_time("ns")
            if bad is not None and t - bad[0] > GLITCH_NS:
                self.errors.append(f"uo_out[6:0] = {bad[1]:#x} from {bad[0]} ns to {t} ns")
            if not v.is_resolvable:
                self.errors.append(f"uo_out = {v} at {t} ns")
                return
            seg = int(v) & 0x7F
            bad = (t, seg) if seg not in GLYPHS else None
            audio = int(v) >> 7
            if prev is not None and audio != prev:
                self.edges.append(t)
            prev = audio

    def mark_reset(self, t_rel):
        if self.mon is not None:
            self.mon.cancel()
        self.t_rel = t_rel
        self.edges = []
        self.root, self.oct, self.tempo = 0, 1, 4
        self.mon = cocotb.start_soon(self._monitor())

    async def start(self, chord=0):
        if self.mon is not None:
            self.mon.cancel()
            self.mon = None
        t = await super().start(chord)
        self.mark_reset(t)
        return t

    def finish(self):
        """End-of-test checks: no X, uo[6:0] blank or a letter, and the tone never stalled:
        no gap between audio edges longer than the C3 half period."""
        assert not self.errors, self.errors
        v = self.dut.uo_out.value
        assert v.is_resolvable and int(v) & 0x7F in GLYPHS, v
        pts = [self.t_rel] + self.edges + [get_sim_time("ns")]
        worst = max(b - a for a, b in zip(pts, pts[1:]))
        assert worst <= (HP_MAX + 9) * CLK_NS, f"audio stalled for {worst / CLK_NS:.0f} clocks"

    def check_segs(self, segs, w=48):
        """segs: (t_start_ns, t_end_ns, half period, label). Every half period
        that starts >= w clocks after t_start and ends >= w clocks before
        t_end must be exact, and the segment must be filled with them."""
        assert not self.errors, self.errors
        pairs = list(zip(self.edges, self.edges[1:]))
        for ta, tb, h, label in segs:
            lo, hi = ta + w * CLK_NS, tb - w * CLK_NS
            iv = [round((b - a) / CLK_NS) for a, b in pairs if a >= lo and b <= hi]
            bad = [x for x in iv if x != h]
            assert not bad, f"{label}: half periods {sorted(set(bad))}, want {h} ({len(bad)}/{len(iv)})"
            need = int(((hi - lo) / CLK_NS - HP_MAX) // h) - 1
            assert len(iv) >= max(need, 1), f"{label}: {len(iv)} half periods of {h}, want >= {need}"

    def pattern_segs(self, t0, chord, first, last, tempo=None, root=None, label=""):
        """Segments for steps first..last-1 of a pattern restarted at t0."""
        tempo = self.tempo if tempo is None else tempo
        r, o = (self.root, self.oct) if root is None else root
        s = step_clk(tempo) * CLK_NS
        return [
            (t0 + k * s, t0 + (k + 1) * s, hp(*tone(r, o, CHORD[chord][k % 4])), f"{label} step {k}")
            for k in range(first, last)
        ]

    async def send(self, pressed, prefix=None, gap_us=50, **kw):
        """One report; prefix = the bits before the pad's 12 (default: an
        absent first controller). Returns the time LATCH rose."""
        pad = [1 if b in pressed else 0 for b in BUTTONS]
        bits = ([1] * 12 if prefix is None else list(prefix)) + pad
        await self.frame(bits, **kw)
        t = get_sim_time("ns") - round(kw.get("latch_us", 10) * 1000)
        await Timer(gap_us, unit="us")
        return t

    async def frame_at(self, pressed, phase_ns, width_ns):
        """A 24-bit report whose LATCH rises phase_ns after a rising clk edge
        and stays high for width_ns."""
        pad = [1 if b in pressed else 0 for b in BUTTONS]
        for bit in [1] * 12 + pad:
            self.set_pin(PDATA, bit)
            await Timer(2, unit="us")
            self.set_pin(PCLK, 1)
            await Timer(4, unit="us")
            self.set_pin(PCLK, 0)
            await Timer(4, unit="us")
        now = get_sim_time("ns")
        wait = (515 + phase_ns - now) % CLK_NS  # tb.v: rising edges at 515 + 1030 k
        if wait:
            await Timer(wait, unit="ns")
        self.set_pin(LATCH, 1)
        await Timer(width_ns, unit="ns")
        self.set_pin(LATCH, 0)
        self.set_pin(PDATA, 0)
        await Timer(50, unit="us")

    async def steady(self):
        """Settled half period; retries if a step boundary fell in the window."""
        for _ in range(3):
            h = await self.half_periods(3)
            if h[1] == h[2]:
                return h[2]
        raise AssertionError(f"unsteady tone: {h}")

    async def root_now(self):
        """Decode a settled pitch to (note, noct)."""
        h = await self.steady()
        assert h in HP_DECODE, f"half period {h} is no note"
        return HP_DECODE[h]

    def wb(self):
        u = self.dut.user_project
        return int(u.semi.value), int(u.oct.value), int(u.tempo.value)


# ----------------------------------------------------------------------------
# 0. Must run first: gsh has never been clocked. A documented limit (docs/info.md).
# ----------------------------------------------------------------------------
@adv_test(expect_fail=True, timeout_time=3, timeout_unit="sec")
async def adv_00_latch_before_first_serial_clock(dut):
    """Known limit. LATCH goes high after reset before the serial clock has ever
    run (the shift register has no reset). Want: the pattern keeps running
    (C4, then E4 one step later) with a known output. RTL: the sequencer
    freezes on X; GL: uo_out goes X."""
    b = Adv(dut)
    t0 = await b.start(chord=0)
    await Timer(100, unit="us")
    b.set_pin(LATCH, 1)
    await Timer(10, unit="us")
    b.set_pin(LATCH, 0)
    s = step_clk(4) * CLK_NS
    await b.wait_until(t0 + 1.3 * s)
    # any of the 256 power-up values of the register acts at most once
    assert not b.errors, b.errors
    h = HP_DECODE.get(await b.steady())
    assert h is not None
    await b.wait_until(get_sim_time("ns") + 1.0 * s)
    h2 = HP_DECODE.get(await b.steady())
    assert h2 is not None and h2 != h, f"sequencer stuck on {h}"
    b.finish()


# ----------------------------------------------------------------------------
# 1. Spec arithmetic
# ----------------------------------------------------------------------------
@adv_test()
async def adv_01_spec_numbers(dut):
    """docs/info.md numbers: 2.9 cent, A4, the tempo list, the range."""
    import math

    worst = max(abs(1200 * math.log2(F_SPEC / (2 * HP7[n]) / et_freq(n, 7))) for n in range(12))
    dut._log.info(f"worst pitch error at 971 kHz: {worst:.3f} cent; HP7 = {HP7}")
    assert worst <= 2.9
    for t, want in enumerate(NOTES_PER_S):
        got = F_SPEC / step_clk(t)
        assert abs(got - want) <= 0.005 * want + 0.005, (t, got, want)
    lo = F_SPEC / (2 * hp(0, 0))
    hi = F_SPEC / (2 * hp(11, 4))
    dut._log.info(f"range {lo:.2f} Hz .. {hi:.2f} Hz (doc: 130.8 .. 3951)")
    assert abs(lo - 130.8) < 0.05
    # B7 is 3947 Hz from the divider (the ideal is 3951 Hz); docs/info.md says 3947.
    assert abs(hi - 3951) < 5
    await Timer(1, unit="us")


# ----------------------------------------------------------------------------
# 2. Exhaustive pitch: 48 roots x 4 chords x 4 steps
# ----------------------------------------------------------------------------
async def pitch_octave(dut, oct_):
    b = Adv(dut)
    await b.start(chord=0)
    tempo = 6 if oct_ == 0 else 7
    await b.set_tempo(tempo)
    s = step_clk(tempo) * CLK_NS
    await b.go_to(0, oct_)
    seen = set()
    for root in range(12):
        if root:
            t0 = await b.press("RIGHT")
            b.root += 1
        else:
            t0 = await b.go_to(0, oct_)
        for k in range(4):
            await b.wait_until(t0 + k * s + 64 * CLK_NS)
            for chord in ((0, 1, 2, 3) if (root + k) % 2 else (3, 2, 1, 0)):
                b.set_chord(chord)
                want = tone(root, oct_, CHORD[chord][k])
                got = await b.pitch()
                assert got == hp(*want), (
                    f"root {root} oct {oct_} chord {chord} step {k}: half period {got}, "
                    f"want {hp(*want)} {want}"
                )
                seen.add((root, chord, k))
            assert get_sim_time("ns") < t0 + (k + 1) * s - 64 * CLK_NS, "bench overran the step"
    assert len(seen) == 12 * 4 * 4
    b.finish()


@adv_test(timeout_time=12, timeout_unit="sec")
async def adv_02_pitch_exhaustive_oct3(dut):
    """Every root C3..B3, every chord, every step."""
    await pitch_octave(dut, 0)


@adv_test(timeout_time=8, timeout_unit="sec")
async def adv_02_pitch_exhaustive_oct4(dut):
    await pitch_octave(dut, 1)


@adv_test(timeout_time=8, timeout_unit="sec")
async def adv_02_pitch_exhaustive_oct5(dut):
    await pitch_octave(dut, 2)


@adv_test(timeout_time=8, timeout_unit="sec")
async def adv_02_pitch_exhaustive_oct6(dut):
    """Includes the octave-carry tones up to B6 + 12 = B7."""
    await pitch_octave(dut, 3)


# ----------------------------------------------------------------------------
# 3. Tempo: every step boundary, and the wrap back to step 0
# ----------------------------------------------------------------------------
async def tempo_steps(dut, cases):
    b = Adv(dut)
    await b.start(chord=0)
    for tempo, nb in cases:
        await b.set_tempo(tempo)
        t0 = await b.go_to(11, 3)  # B6: four distinct tones, short half periods
        s = step_clk(tempo) * CLK_NS
        await b.wait_until(t0 + nb * s + 0.05 * s + 4000 * CLK_NS)
        segs = b.pattern_segs(t0, 0, 0, nb, label=f"tempo {tempo}")
        segs.append((t0 + nb * s, get_sim_time("ns"), hp(*tone(11, 3, CHORD[0][nb % 4])), f"tempo {tempo} step {nb}"))
        b.check_segs(segs)
    b.finish()


@adv_test(timeout_time=6, timeout_unit="sec")
async def adv_03_tempo_steps_fast(dut):
    """Tempos 7..4: five consecutive boundaries each (through the wrap)."""
    await tempo_steps(dut, [(7, 5), (6, 5), (5, 5), (4, 5)])


@adv_test(timeout_time=6, timeout_unit="sec")
async def adv_03_tempo_steps_mid(dut):
    await tempo_steps(dut, [(3, 2), (2, 2), (1, 2)])


@adv_test(timeout_time=6, timeout_unit="sec")
async def adv_03_tempo_steps_slowest(dut):
    await tempo_steps(dut, [(0, 5)])


@adv_test(timeout_time=4, timeout_unit="sec")
async def adv_04_tempo_change_mid_step(dut):
    """R mid-step past the new step length: the step ends on the next tick
    (the >= compare; with == it would run to the counter's wrap). L mid-step:
    the step runs to the new length. Neither restarts the pattern."""
    b = Adv(dut)
    await b.start(chord=0)
    t0 = await b.go_to(11, 3)
    tk = TICK * CLK_NS
    r = lambda k: hp(*tone(11, 3, CHORD[0][k % 4]))
    await b.wait_until(t0 + 10.5 * tk)
    for _ in range(3):
        await b.press("R")
    b.tempo = 7
    assert get_sim_time("ns") < t0 + 10.9 * tk
    await b.wait_until(t0 + 27.5 * tk)
    b.check_segs([
        (t0, t0 + 11 * tk, r(0), "step 0 cut at tick 11"),
        (t0 + 11 * tk, t0 + 15 * tk, r(1), "step 1"),
        (t0 + 15 * tk, t0 + 19 * tk, r(2), "step 2"),
        (t0 + 19 * tk, t0 + 23 * tk, r(3), "step 3"),
        (t0 + 23 * tk, t0 + 27 * tk, r(0), "step 0 again"),
    ])
    t1 = await b.go_to(11, 3)
    await b.wait_until(t1 + 2.5 * tk)
    for _ in range(3):
        await b.press("L")
    b.tempo = 4
    assert get_sim_time("ns") < t1 + 2.9 * tk
    await b.wait_until(t1 + 33 * tk)
    b.check_segs([
        (t1, t1 + 16 * tk, r(0), "slowed step 0"),
        (t1 + 16 * tk, t1 + 32 * tk, r(1), "slowed step 1"),
    ])
    b.finish()


# ----------------------------------------------------------------------------
# 4. Restart: the four D-pad buttons restart, nothing else does
# ----------------------------------------------------------------------------
@adv_test(timeout_time=4, timeout_unit="sec")
async def adv_05_restart(dut):
    b = Adv(dut)
    await b.start(chord=0)
    await b.set_tempo(6)
    s = step_clk(6) * CLK_NS
    t = await b.go_to(5, 1)
    segs = []
    for btn in DPAD + [None]:
        await b.wait_until(t + 2.4 * s)
        if btn is None:
            break
        t_new = await b.press(btn)
        segs += b.pattern_segs(t, 0, 0, 2, label=f"before {btn}")
        segs.append((t + 2 * s, t_new, hp(*tone(b.root, b.oct, 7)), f"step 2 before {btn}"))
        b.root, b.oct = move(b.root, b.oct, btn)
        t = t_new
    assert (b.root, b.oct) == (5, 1)
    # in step 2: buttons that must not restart (L then R: tempo back to 6)
    await b.press("A", "B", "X", "Y", "START", "SELECT")
    await b.press("L")
    await b.press("R")
    assert get_sim_time("ns") < t + 2.9 * s
    await b.wait_until(t + 5.3 * s)
    segs += b.pattern_segs(t, 0, 0, 5, label="no restart")
    b.check_segs(segs)
    b.finish()


# ----------------------------------------------------------------------------
# 5. ui[2], ui[3], ui[7] have no effect; idle pad pins
# ----------------------------------------------------------------------------
@adv_test(timeout_time=3, timeout_unit="sec")
async def adv_06_unused_inputs(dut):
    """The same script three times: quiet, with ui[2], ui[3], ui[7] toggling
    at random (also on clock edges), and with X on them. The audio edges must
    be identical to the nanosecond."""
    rng = random.Random(SEED)

    async def noise(b):
        while True:
            await Timer(rng.choice([1, 7, 100, 515, 1030, rng.randint(50, 3000)]), unit="ns")
            b.ui ^= 1 << rng.choice([2, 3, 7])
            b._drive()

    runs = []
    for mode in ("quiet", "noise", "x"):
        b = Adv(dut)
        if mode == "x":
            b.xpins = 0b10001100
        await b.start(chord=2)
        task = cocotb.start_soon(noise(b)) if mode == "noise" else None
        await b.set_tempo(7)
        t0 = await b.go_to(9, 2)
        await b.wait_until(t0 + 5.2 * step_clk(7) * CLK_NS)
        b.check_segs(b.pattern_segs(t0, 2, 0, 5, label=mode))
        b.finish()
        if task:
            task.cancel()
        runs.append([e - b.t_rel for e in b.edges])
    n = min(len(r) for r in runs)
    assert n > 500 and max(len(r) for r in runs) - n <= 1
    assert runs[0][:n] == runs[1][:n], "ui[2]/ui[3]/ui[7] toggling changed the output"
    assert runs[0][:n] == runs[2][:n], "X on ui[2]/ui[3]/ui[7] changed the output"


@adv_test(timeout_time=4, timeout_unit="sec")
async def adv_07_no_pmod_idle(dut):
    """Pad pins idle at 0 (no Pmod): nine steps of C4 major at 3.7 notes/s,
    cycle-exact from reset, through two wraps."""
    b = Adv(dut)
    t0 = await b.start(chord=0)
    await b.wait_until(t0 + 9.05 * step_clk(4) * CLK_NS)
    b.check_segs(b.pattern_segs(t0, 0, 0, 9, label="idle"), w=4)
    b.finish()


# ----------------------------------------------------------------------------
# 6. Buttons: all 256 values of the 8 bits the chip keeps
# ----------------------------------------------------------------------------
@adv_test(timeout_time=8, timeout_unit="sec")
async def adv_08_buttons_exhaustive(dut):
    """Every UP DOWN LEFT RIGHT A X L R combination as a first press, with
    random B/Y/SELECT/START and a random first controller. Where the spec
    defines the outcome it is checked exactly; where it does not (two D-pad
    directions other than UP+DOWN, L+R) the outcome must be one pressed
    button's action. A second, different report without a release in between
    must never act."""
    rng = random.Random(SEED + 1)
    b = Adv(dut)
    await b.start(chord=0)
    home = (6, 2)
    await b.go_to(*home)
    order = list(range(256))
    rng.shuffle(order)
    seen_ambiguous = {}
    for v in order:
        pressed = {n for i, n in enumerate(LAST8) if (v >> (7 - i)) & 1}
        extra = {n for n in ("B", "Y", "SELECT", "START") if rng.random() < 0.5}
        prefix = [rng.randint(0, 1) for _ in range(12)]
        assert (b.root, b.oct, b.tempo) == (home[0], home[1], 4)
        await b.send(pressed | extra, prefix=prefix)
        six = pressed & SIX
        d = [x for x in DPAD if x in pressed]
        sh = [x for x in ("L", "R") if x in pressed]
        acts = bool(six) and not {"UP", "DOWN"} <= pressed
        roots = {home} if not (acts and d) else {move(*home, x) for x in d}
        tempos = {4} if not (acts and sh) else {retempo(4, x) for x in sh}
        if not GL:
            semi, oct_, tempo = b.wb()
            assert (semi, oct_) in roots and tempo in tempos, (sorted(pressed), semi, oct_, tempo)
        if six:  # disarmed: nothing may act until a report shows all six released
            other = {n for n in SIX if rng.random() < 0.5} or {"RIGHT"}
            await b.send(other | extra)
            if not GL:
                assert b.wb() == (semi, oct_, tempo), (sorted(pressed), sorted(other))
        await b.send(set())
        # pin-level: restart on the root (RIGHT, LEFT nets zero away from the ends) and read it
        await b.press("RIGHT")
        await b.press("LEFT")
        got = await b.root_now()
        assert got in roots, f"{sorted(pressed)}: root {got}, want one of {sorted(roots)}"
        if len(roots) > 1 or len(tempos) > 1:
            key = (tuple(d) if len(d) > 1 else (), tuple(sh) if len(sh) > 1 else ())
            seen_ambiguous.setdefault(key, set()).add((got, b.wb()[2] if not GL else None))
        b.root, b.oct = got
        if len(tempos) > 1:
            if GL:  # unknown: saturate, then come back
                for _ in range(8):
                    await b.press("R")
                b.tempo = 7
            else:
                b.tempo = b.wb()[2]
        else:
            b.tempo = next(iter(tempos))
        await b.set_tempo(4)
        if (b.root, b.oct) != home:
            await b.go_to(*home)
    for key, res in sorted(seen_ambiguous.items()):
        dut._log.info(f"spec-undefined combination {key}: outcomes {sorted(res, key=str)}")
    # the tempo, from the pins
    t0 = await b.go_to(*home)
    await b.wait_until(t0 + 1.1 * step_clk(4) * CLK_NS)
    b.check_segs(b.pattern_segs(t0, 0, 0, 1, label="final tempo"))
    b.finish()


# ----------------------------------------------------------------------------
# 7. Random reports against the model, with legal variations of the frame
# ----------------------------------------------------------------------------
def random_report(rng, held):
    r = rng.random()
    if r < 0.25:
        return {n for n in ("A", "B", "X", "Y", "START", "SELECT") if rng.random() < 0.2}
    if r < 0.32:
        return set(BUTTONS)
    if r < 0.38:
        return {"UP", "DOWN"} | {n for n in BUTTONS if rng.random() < 0.3}
    if r < 0.75:
        new = {rng.choice(sorted(SIX))}
        if new & set(DPAD) and rng.random() < 0.3:
            new.add(rng.choice(["L", "R"]))
        return new | {n for n in ("A", "B", "X", "Y", "START", "SELECT") if rng.random() < 0.2}
    new = set(held)
    new ^= {rng.choice(BUTTONS)}
    return new


@adv_test(timeout_time=12, timeout_unit="sec")
async def adv_09_random_reports(dut):
    """Constrained-random report sequences (presses, holds, overlapping
    presses, unplugged pad, UP+DOWN garbage) with 12/24/36-bit frames, serial
    clocks from 1 us to 40 us, LATCH from 2.5 us to 25 us and 2 us to 1.5 ms
    between reports."""
    for seed in (SEED + 10, SEED + 11, SEED + 12):
        rng = random.Random(seed)
        dut._log.info(f"seed {seed}")
        b = Adv(dut)
        await b.start(chord=rng.randint(0, 3))
        root, oct_, tempo, armed = 0, 1, 4, True
        held = set()
        acted = 0
        for i in range(350):
            while True:
                new = random_report(rng, held)
                six = new & SIX
                acts = armed and bool(six) and not {"UP", "DOWN"} <= new
                d = [x for x in DPAD if x in new]
                sh = [x for x in ("L", "R") if x in new]
                if not acts or (len(d) <= 1 and len(sh) <= 1):
                    break
            held = new
            if acts:
                acted += 1
                if d:
                    root, oct_ = move(root, oct_, d[0])
                if sh:
                    tempo = retempo(tempo, sh[0])
            armed = not six
            fmt = rng.choice(["12", "24", "24", "24r", "36r"])
            prefix = {"12": [], "24": None, "24r": [rng.randint(0, 1) for _ in range(12)],
                      "36r": [rng.randint(0, 1) for _ in range(24)]}[fmt]
            bit_us = rng.choice([1, 2, 8, 8, 16, 40])
            await b.send(
                new, prefix=prefix, bit_us=bit_us,
                setup_us=rng.choice([0.5, 2, 2, 10]),
                latch_us=rng.choice([2.5, 4, 10, 10, 25]),
                gap_us=rng.choice([2, 10, 200, 200, 1500]),
            )
            if not GL:
                assert b.wb() == (root, oct_, tempo), (seed, i, sorted(new), b.wb(), (root, oct_, tempo))
            if i % 50 == 49 or i == 349:
                # pins: release, restart on the root, read it
                await b.send(set())
                armed, held = True, set()
                b.root, b.oct, b.tempo = root, oct_, tempo
                await b.go_to(root, oct_)
                assert await b.root_now() == (root, oct_), (seed, i)
        dut._log.info(f"seed {seed}: {acted} actions, ends at root {root} oct {oct_} tempo {tempo}")
        assert acted > 30
        t0 = await b.go_to(root, oct_)
        s = step_clk(tempo) * CLK_NS
        await b.wait_until(t0 + s + 0.02 * s + 4200 * CLK_NS)
        segs = b.pattern_segs(t0, int(b.ui & 3), 0, 1, label=f"seed {seed}")
        segs.append((t0 + s, get_sim_time("ns"), hp(*tone(root, oct_, CHORD[b.ui & 3][1])), "step 1"))
        b.check_segs(segs)
        b.finish()


# ----------------------------------------------------------------------------
# 8. The LATCH synchroniser: phase and width
# ----------------------------------------------------------------------------
@adv_test(timeout_time=4, timeout_unit="sec")
async def adv_10_latch_phase_sweep(dut):
    """LATCH rising at every 10 ns of the clock period (and on the edge): a
    press acts exactly once, a held report after it does not."""
    b = Adv(dut)
    await b.start(chord=0)
    await b.go_to(6, 2)
    phases = sorted(set(range(0, CLK_NS, 10)) | {1, 2, 513, 514, 515, 516, 1028, 1029})
    for i, ph in enumerate(phases):
        btn = "RIGHT" if i % 2 == 0 else "LEFT"
        await b.frame_at({btn}, ph, 10000)
        await b.frame_at({btn}, ph, 10000)
        await b.frame_at(set(), (ph * 7) % CLK_NS, 10000)
        b.root, b.oct = move(b.root, b.oct, btn)
        got = await b.root_now()
        assert got == (b.root, b.oct), f"phase {ph}: {btn} gave {got}, want {(b.root, b.oct)}"
    b.finish()


@adv_test(timeout_time=4, timeout_unit="sec")
async def adv_11_short_latch(dut):
    """A LATCH from 0.2 to 2.1 clock periods at ten phases. A narrow LATCH may
    be missed, but it may never act twice: narrow LATCH + a normal report of
    the same held button = exactly one action. A LATCH of 1.07 periods or more
    is always seen."""
    b = Adv(dut)
    await b.start(chord=0)
    await b.go_to(6, 2)
    i = 0
    missed = {}
    for width in (200, 515, 1000, 1029, 1030, 1031, 1100, 1600, 2100):
        for ph in range(0, CLK_NS, 103):
            btn = "RIGHT" if i % 2 == 0 else "LEFT"
            i += 1
            before = (b.root, b.oct)
            after = move(*before, btn)
            await b.frame_at({btn}, ph, width)
            # a D-pad action restarts on the new root; otherwise some chord tone of the old root
            h = await b.steady()
            seen = h == hp(after[0], after[1])
            if width >= 1100:
                assert seen, f"width {width} phase {ph}: LATCH not seen"
            if not seen:
                missed[width] = missed.get(width, 0) + 1
            await b.frame_at({btn}, 300, 10000)
            await b.frame_at(set(), 300, 10000)
            if not seen:
                assert await b.root_now() == after, f"width {width} phase {ph}: press lost"
            else:
                await b.press("UP")
                await b.press("DOWN")
                assert await b.root_now() == after, f"width {width} phase {ph}: acted twice"
            b.root, b.oct = after
    dut._log.info(f"narrow LATCH pulses missed, by width in ns: {missed}")
    b.finish()


# ----------------------------------------------------------------------------
# 9. Reset
# ----------------------------------------------------------------------------
@adv_test(timeout_time=4, timeout_unit="sec")
async def adv_12_reset_one_clock(dut):
    """From the far corner of the state space (B6, tempo 0, disarmed, a
    non-zero step), a reset of exactly one clock edge restores everything:
    C4 major, 3.7 notes/s, cycle-exact; and the chip is armed."""
    b = Adv(dut)
    await b.start(chord=0)
    await b.set_tempo(0)
    await b.go_to(11, 3)
    await b.send({"RIGHT"})  # held: disarmed
    await ClockCycles(dut.clk, 3 * TICK)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 0
    await Timer(CLK_NS, unit="ns")
    dut.rst_n.value = 1
    t0 = get_sim_time("ns") - 515
    b.mark_reset(t0)
    s = step_clk(4) * CLK_NS
    await b.wait_until(t0 + 2.05 * s)
    b.check_segs(b.pattern_segs(t0, 0, 0, 2, label="after 1-clock reset"), w=4)
    await b.send({"RIGHT"})  # the pad still reports RIGHT: armed out of reset, so it acts
    assert await b.root_now() == (1, 1)
    b.finish()


@adv_test(timeout_time=3, timeout_unit="sec")
async def adv_13_reset_long_with_traffic(dut):
    """Reset held for 60000 clocks while the pad sends presses and the DIPs
    flip: the audio stays 0 and the display shows the reset note 'C', and
    afterwards the chip is in the reset state."""
    b = Adv(dut)
    await b.start(chord=0)
    await b.set_tempo(7)
    await b.go_to(3, 3)
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 2)
    b.mark_reset(get_sim_time("ns"))
    t_end = get_sim_time("ns") + 60000 * CLK_NS
    k = 0
    while get_sim_time("ns") < t_end - 2000 * CLK_NS:
        await b.send({["UP", "R", "LEFT", "L", "DOWN", "RIGHT"][k % 6]}, gap_us=300)
        await b.send(set(), gap_us=300)
        b.set_chord(k % 4)
        k += 1
    await b.wait_until(t_end)
    assert b.edges == [], f"audio moved during reset: {len(b.edges)} edges"
    assert int(dut.uo_out.value) == SEG["C"]
    b.set_chord(0)
    await ClockCycles(dut.clk, 1)
    dut.rst_n.value = 1
    t0 = get_sim_time("ns")
    b.mark_reset(t0)
    s = step_clk(4) * CLK_NS
    await b.wait_until(t0 + 1.05 * s)
    assert b.edges[0] - t0 <= 9 * CLK_NS, "the arpeggio does not start immediately"
    b.check_segs(b.pattern_segs(t0, 0, 0, 1, label="after long reset"), w=4)
    await b.press("R")  # armed, tempo 4 -> 5: step 1 ends 12 ticks after it began
    await b.wait_until(t0 + s + 12.5 * TICK * CLK_NS)
    b.check_segs([(t0 + s, t0 + s + 12 * TICK * CLK_NS, hp(4, 1), "step 1 at tempo 5")])
    b.finish()


@adv_test(timeout_time=3, timeout_unit="sec")
async def adv_14_reset_released_under_latch(dut):
    """Reset is released while LATCH is high on a report with RIGHT down.
    The spec (armed out of reset; a press acts on the report that first shows
    it) allows C4 or C#4; nothing else, and no X."""
    b = Adv(dut)
    await b.start(chord=0)
    dut.rst_n.value = 0
    pad = [1] * 12 + [1 if n == "RIGHT" else 0 for n in BUTTONS]
    for bit in pad:
        b.set_pin(PDATA, bit)
        await Timer(2, unit="us")
        b.set_pin(PCLK, 1)
        await Timer(4, unit="us")
        b.set_pin(PCLK, 0)
        await Timer(4, unit="us")
    b.set_pin(LATCH, 1)
    await Timer(4, unit="us")
    await ClockCycles(dut.clk, 1)
    dut.rst_n.value = 1
    b.mark_reset(get_sim_time("ns"))
    await Timer(5, unit="us")
    b.set_pin(LATCH, 0)
    b.set_pin(PDATA, 0)
    got = await b.root_now()
    dut._log.info(f"reset released under LATCH with RIGHT down: root {got}")
    assert got in {(0, 1), (1, 1)}
    await b.send({"RIGHT"})  # still held: acts now if it did not act at the release
    await b.send(set())
    await b.press("UP")
    assert await b.root_now() == (1, 2), "RIGHT held across the reset release did not act exactly once"
    b.finish()
