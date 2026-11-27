# SPDX-FileCopyrightText: © 2026 Abhiram Dasika
# SPDX-License-Identifier: Apache-2.0
#
# Tests for tt_um_alfadelta10010_pocketchords, the micro-tile chord
# arpeggiator. Only the pins are used (clk, rst_n, ui_in, uo_out), so every
# test also runs on the gate-level netlist; the one that pokes an internal
# register skips itself there. tb.v generates the 971 kHz clock.

import math
import os

import cocotb
from cocotb.triggers import ClockCycles, Timer
from cocotb.utils import get_sim_time

GL = os.environ.get("GATES") == "yes"

CLK_NS = 1030  # 971 kHz (970.87 kHz), info.yaml clock_hz; tb.v uses the same
FCLK = 1e9 / CLK_NS

# Octave-7 half periods: P + 1 clocks between toggles at the top octave
P = [231, 218, 206, 194, 183, 173, 163, 154, 145, 137, 129, 122]
NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
CHORDS = {  # DIP value -> semitones of steps 0..3
    0: [0, 4, 7, 12],  # major
    1: [0, 3, 7, 12],  # minor
    2: [0, 4, 7, 10],  # dominant 7th
    3: [0, 5, 7, 12],  # sus4
}
TICK = 1 << 14  # clocks per tempo tick
SHARP = [n.endswith("#") for n in NAMES]
SEG = {  # 7-segment {g,f,e,d,c,b,a}
    "C": 0b0111001,
    "D": 0b1011110,
    "E": 0b1111001,
    "F": 0b1110001,
    "G": 0b0111101,
    "A": 0b1110111,
    "B": 0b1111100,
}

# SNES report order (first bit on the wire first), 1 = pressed
BUTTONS = ["B", "Y", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT", "A", "X", "L", "R"]

# Pins
LATCH, PCLK, PDATA = 4, 5, 6


def half_period(note, noct):
    """Clocks between audio toggles; noct 0..4 = octave 3..7."""
    return (P[note] + 1) << (4 - noct)


def tone(root, root_oct, interval):
    """(note, noct) of root (0..11) in root_oct (0..3 = octave 3..6) + interval."""
    s = root + interval
    return s % 12, root_oct + s // 12


def seg_of(note):
    return SEG[NAMES[note][0]]


def step_clocks(tempo):
    return 2 * (16 - 2 * tempo) * TICK


def name(note, noct):
    return f"{NAMES[note]}{noct + 3}"


def cents(note, noct, hp):
    f = FCLK / (2 * hp)
    midi = 12 * (noct + 3 + 1) + note  # C4 = 60
    f_et = 440.0 * 2 ** ((midi - 69) / 12)
    return 1200 * math.log2(f / f_et)


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.ui = 0
        # the tests' own model of the chip's root and tempo
        self.root, self.oct, self.tempo = 0, 1, 4

    def _drive(self):
        self.dut.ui_in.value = self.ui

    def set_pin(self, bit, val):
        if val:
            self.ui |= 1 << bit
        else:
            self.ui &= ~(1 << bit)
        self._drive()

    def set_chord(self, chord):
        self.ui = (self.ui & ~0b11) | chord
        self._drive()

    async def start(self, chord=0):
        self.ui = chord
        self._drive()
        self.dut.rst_n.value = 0
        await ClockCycles(self.dut.clk, 10)
        self.dut.rst_n.value = 1
        self.root, self.oct, self.tempo = 0, 1, 4
        return get_sim_time("ns")

    async def frame(self, bits, bit_us=8, setup_us=2, latch_us=10):
        """Send bits (first on the wire first) like the Gamepad Pmod firmware:
        DATA, setup time, CLOCK high for half a bit, low for half a bit; then
        LATCH."""
        for b in bits:
            self.set_pin(PDATA, b)
            await Timer(setup_us, unit="us")
            self.set_pin(PCLK, 1)
            await Timer(bit_us / 2, unit="us")
            self.set_pin(PCLK, 0)
            await Timer(bit_us / 2, unit="us")
        self.set_pin(LATCH, 1)
        await Timer(latch_us, unit="us")
        self.set_pin(LATCH, 0)
        self.set_pin(PDATA, 0)

    async def report(self, *pressed, absent_first=True, **kw):
        """One report: the absent first controller (12 ones), then the pad.
        Returns the time LATCH rose."""
        pad = [1 if b in pressed else 0 for b in BUTTONS]
        bits = ([1] * 12 + pad) if absent_first else pad
        await self.frame(bits, **kw)
        t = get_sim_time("ns") - kw.get("latch_us", 10) * 1000
        await Timer(200, unit="us")
        return t

    async def press(self, *names):
        """Press and release; the press acts at the first report's LATCH,
        whose time is returned."""
        t = await self.report(*names)
        await self.report()
        return t

    async def half_periods(self, n=3):
        """Clocks between n+1 consecutive audio edges."""
        await self.dut.audio.value_change
        t = get_sim_time("ns")
        out = []
        for _ in range(n):
            await self.dut.audio.value_change
            t2 = get_sim_time("ns")
            out.append(round((t2 - t) / CLK_NS))
            t = t2
        return out

    async def pitch(self):
        """Settled half period, in clocks."""
        hp = await self.half_periods(3)
        assert hp[1] == hp[2], f"unsteady tone: {hp}"
        return hp[2]

    async def wait_until(self, t_ns):
        now = get_sim_time("ns")
        if t_ns > now:
            await Timer(round(t_ns - now), unit="ns")

    async def go_to(self, root, oct_):
        """Walk to a root with the D-pad and return the time of the last
        press, where the pattern restarts."""
        t = None
        while self.oct < oct_:
            t = await self.press("UP")
            self.oct += 1
        while self.oct > oct_:
            t = await self.press("DOWN")
            self.oct -= 1
        while self.root < root:
            t = await self.press("RIGHT")
            self.root += 1
        while self.root > root:
            t = await self.press("LEFT")
            self.root -= 1
        if t is None:  # already there: restart with UP, DOWN (or DOWN, UP)
            first, second = ("UP", "DOWN") if self.oct < 3 else ("DOWN", "UP")
            await self.press(first)
            t = await self.press(second)
        return t

    async def set_tempo(self, tempo):
        while self.tempo < tempo:
            await self.press("R")
            self.tempo += 1
        while self.tempo > tempo:
            await self.press("L")
            self.tempo -= 1

    def seg(self):
        return int(self.dut.uo_out.value) & 0x7F

    async def check_pattern(self, t0, chord, steps=4):
        """Check pitch and display of `steps` steps of the pattern restarted
        at t0. The letter is lit in ticks 0-1 of a step; a sharp goes dark in
        ticks 2-3 (and every other pair after), a natural stays lit."""
        s_ns = step_clocks(self.tempo) * CLK_NS
        t_ns = TICK * CLK_NS
        for k in range(steps):
            note, noct = tone(self.root, self.oct, CHORDS[chord][k % 4])
            base = t0 + k * s_ns
            await self.wait_until(base + 0.1 * t_ns)
            hp = await self.pitch()
            assert hp == half_period(note, noct), (
                f"step {k} chord {chord} root {name(self.root, self.oct)}: "
                f"half period {hp}, want {half_period(note, noct)} ({name(note, noct)})"
            )
            await self.wait_until(base + 1.5 * t_ns)
            assert self.seg() == seg_of(note), (
                f"step {k}: display {self.seg():07b}, want {NAMES[note]}"
            )
            await self.wait_until(base + 2.5 * t_ns)
            want = 0 if SHARP[note] else seg_of(note)
            assert self.seg() == want, (
                f"step {k} ticks 2-3: display {self.seg():07b}, want {want:07b}"
            )

    async def check_step_edge(self, t0, tempo, chord=0):
        """The first step ends 2H ticks after t0: just before it the root
        sounds, just after it the second chord tone."""
        s = step_clocks(tempo)
        root = half_period(*tone(self.root, self.oct, 0))
        second = half_period(*tone(self.root, self.oct, CHORDS[chord][1]))
        await self.wait_until(t0 + (s - 4 * root - 64) * CLK_NS)
        hp = await self.half_periods(3)
        assert hp[1] == hp[2] == root, (tempo, "before", hp, root)
        await self.wait_until(t0 + (s + 64) * CLK_NS)
        assert await self.pitch() == second, (tempo, "after")


@cocotb.test()
async def test_reset_state(dut):
    """After reset: C4 major (C4 E4 G4 C5) at tempo 4 (3.7 notes/s), 'C' on
    the display."""
    b = Bench(dut)
    t0 = await b.start(chord=0)
    assert b.seg() == SEG["C"]
    await b.check_pattern(t0, 0, steps=5)


@cocotb.test()
async def test_chords(dut):
    """All four DIP chords on four roots, including the top of the range."""
    b = Bench(dut)
    await b.start(chord=0)
    await b.set_tempo(7)
    for root, oct_ in [(0, 1), (1, 1), (9, 2), (11, 3)]:
        for chord in range(4):
            b.set_chord(chord)
            t0 = await b.go_to(root, oct_)
            await b.check_pattern(t0, chord, steps=4)


@cocotb.test()
async def test_walk_all_roots(dut):
    """RIGHT walks C3..B6 across octaves and stops at B6; LEFT walks back and
    stops at C3; UP/DOWN stop at the ends. Every root is exact to the table
    and within 3.5 cents of equal temperament (A4 = 440 Hz)."""
    b = Bench(dut)
    await b.start(chord=0)
    await b.set_tempo(7)
    await b.press("DOWN")
    b.oct = 0
    worst = 0.0
    for i in range(48):
        if i:
            await b.press("RIGHT")
            b.root += 1
            if b.root == 12:
                b.root, b.oct = 0, b.oct + 1
        hp = await b.pitch()
        assert hp == half_period(b.root, b.oct), (name(b.root, b.oct), hp)
        assert b.seg() in (seg_of(b.root), 0), (name(b.root, b.oct), b.seg())
        worst = max(worst, abs(cents(b.root, b.oct, hp)))
    dut._log.info(f"worst pitch error {worst:.2f} cent")
    assert worst < 3.5  # 2.9 cent at 971 kHz; the bench's 1030 ns is 970.87 kHz
    # the top end stops
    await b.press("RIGHT")
    await b.press("UP")
    assert await b.pitch() == half_period(11, 3)
    # down across one octave boundary, then stop at the bottom
    for _ in range(13):
        await b.press("LEFT")
    assert await b.pitch() == half_period(10, 2)  # A#5
    for _ in range(3):
        await b.press("DOWN")
    assert await b.pitch() == half_period(10, 0)  # A#3
    for _ in range(11):
        await b.press("LEFT")
    assert await b.pitch() == half_period(0, 0)  # C3, stopped
    await b.press("DOWN")
    assert await b.pitch() == half_period(0, 0)


@cocotb.test()
async def test_tempo(dut):
    """R/L step the tempo 0..7 and stop at the ends; a step is 2*(16-2t)
    ticks of 2^14 clocks; START and SELECT do nothing."""
    b = Bench(dut)
    await b.start(chord=0)
    for target in [7, 6, 5, 4, 3, 2, 1, 0]:
        await b.set_tempo(target)
        if target in (7, 0):  # extra presses at the ends change nothing
            await b.press("R" if target == 7 else "L")
        await b.press("START")
        await b.press("SELECT")
        t0 = await b.go_to(0, 1)
        dut._log.info(f"tempo {target}: step {step_clocks(target)} clocks")
        await b.check_step_edge(t0, target)


@cocotb.test()
async def test_button_protocol(dut):
    """One action per press; held buttons, other buttons and an unplugged pad
    do nothing; UP+DOWN is ignored; LEFT beats RIGHT; a 12-bit report from a
    single-controller firmware, a slower serial clock and a short LATCH work."""
    b = Bench(dut)
    await b.start(chord=0)
    await b.set_tempo(7)
    assert await b.pitch() == half_period(0, 1)

    # RIGHT held over several reports, other buttons coming and going
    await b.report("RIGHT")
    await b.report("RIGHT")
    await b.report("RIGHT", "UP")
    await b.report("RIGHT", "A", "L")
    assert await b.pitch() == half_period(1, 1)  # C#4: once
    await b.report()
    # buttons that are not used: no action, and they do not block
    await b.report("A", "B", "X", "Y", "START", "SELECT")
    assert await b.pitch() == half_period(1, 1)
    await b.press("LEFT")
    assert await b.pitch() == half_period(0, 1)

    # An all-ones report (unplugged pad) never acts; it disarms until a
    # report shows the buttons released
    await b.frame([1] * 24)
    await Timer(200, unit="us")
    assert await b.pitch() == half_period(0, 1)
    await b.report("RIGHT")
    assert await b.pitch() == half_period(0, 1)
    await b.report()
    await b.press("RIGHT")
    assert await b.pitch() == half_period(1, 1)
    await b.press("LEFT")

    # UP and DOWN together (impossible on a D-pad) do nothing
    await b.press("UP", "DOWN")
    assert await b.pitch() == half_period(0, 1)
    await b.press("UP")
    assert await b.pitch() == half_period(0, 2)  # C5
    # LEFT and RIGHT together: LEFT wins (C5 -> B4)
    await b.press("LEFT", "RIGHT")
    assert await b.pitch() == half_period(11, 1)

    # A single-controller firmware sends only the pad's 12 bits
    await b.report("RIGHT", absent_first=False)
    await b.report(absent_first=False)
    assert await b.pitch() == half_period(0, 2)  # C5

    # A 2x slower serial clock and a 4 us LATCH
    await b.report("DOWN", bit_us=16, latch_us=4)
    await b.report(bit_us=16, latch_us=4)
    assert await b.pitch() == half_period(0, 1)  # C4


@cocotb.test()
async def test_chord_switch_live(dut):
    """Flipping the chord DIPs mid-pattern never stops the sound; the next
    pattern follows the new chord."""
    b = Bench(dut)
    await b.start(chord=0)
    await b.set_tempo(7)
    t0 = await b.go_to(0, 1)
    s_ns = step_clocks(7) * CLK_NS
    for k in range(8):
        await b.wait_until(t0 + k * s_ns + 0.37 * s_ns)
        b.set_chord(k % 4)
        await Timer(1, unit="us")
        b.set_chord((k + 1) % 4)
        assert len(await b.half_periods(2)) == 2  # still sounding
    b.set_chord(1)
    t1 = await b.go_to(b.root, b.oct)
    await b.check_pattern(t1, 1, steps=4)


@cocotb.test()
async def test_reset_mid_report(dut):
    """Reset in the middle of a report, then normal reports: the first press
    after reset acts once."""
    b = Bench(dut)
    await b.start(chord=0)
    task = cocotb.start_soon(b.report("UP"))
    await Timer(100, unit="us")
    dut.rst_n.value = 0
    await task
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    b.root, b.oct, b.tempo = 0, 1, 4
    assert await b.pitch() == half_period(0, 1)
    await b.press("RIGHT")
    assert await b.pitch() == half_period(1, 1)


@cocotb.test(skip=GL)
async def test_lfsr_lockup_recovers(dut):
    """RTL only: force the tone LFSR into its lock-up state; it reloads."""
    b = Bench(dut)
    await b.start(chord=0)
    await b.pitch()
    dut.user_project.lfsr.value = 0
    assert await b.pitch() == half_period(0, 1)
