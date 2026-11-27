/*
 * Copyright (c) 2026 Abhiram Dasika
 * SPDX-License-Identifier: Apache-2.0
 *
 * PocketChords: a chord arpeggiator on a Tiny Tapeout micro tile.
 *
 * Two DIP switches pick the chord, the SNES D-pad (TT Gamepad Pmod) picks
 * the root note and octave, the L/R shoulder buttons set the tempo. A 4-step
 * sequencer plays the chord tones as a square wave on uo_out[7] (TT Audio
 * Pmod pin); the 7-segment display shows the letter of the sounding note.
 *
 * Clock: 971 kHz nominal (info.yaml clock_hz). Every pitch and time below
 * scales with the clock.
 *
 * Inputs:
 *   ui[1:0] chord DIPs: 0 major (0 4 7 12), 1 minor (0 3 7 12),
 *                       2 dominant 7th (0 4 7 10), 3 sus4 (0 5 7 12)
 *   ui[4]   Gamepad Pmod LATCH, ui[5] CLOCK, ui[6] DATA
 *   ui[2], ui[3], ui[7] unused
 * Gamepad: UP/DOWN octave, LEFT/RIGHT root semitone (walks across octaves),
 * R faster, L slower. A button acts once per press, on the report that first
 * shows it; no button acts again until a report shows all six released. A
 * D-pad press restarts the pattern on the root. A report with UP and DOWN
 * both down (an unplugged pad sends all ones) never acts.
 *
 * Outputs:
 *   uo[6:0] 7-segment a..g (active high): C d E F G A b. A sharp shows its
 *           natural letter and flickers: dark for ticks 2-3 of every 4 of
 *           its step (about 15 Hz).
 *   uo[7]   audio, 50 % square wave (cut the DP trace on the demo board).
 */

`default_nettype none

module tt_um_alfadelta10010_pocketchords (
    input  wire       clk,
    input  wire       rst_n,   // reset_n - low to reset
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out
);

  // ---------------------------------------------------------------------------
  // Gamepad Pmod receiver (github.com/psychogenic/gamepad-pmod). The Pmod
  // shifts 12 bits per controller, B first: B Y SELECT START UP DOWN LEFT
  // RIGHT A X L R (1 = pressed), 10 us per bit (at most 100 kHz): DATA is
  // set 2 us before each rising CLOCK edge and held 8 us after it. Then the
  // Pmod pulses LATCH for 10 us.
  // A single pad is sent last, so the last 8 bits shifted hold UP..R: the
  // D-pad and the L/R shoulders, the only buttons used.
  // ---------------------------------------------------------------------------
  reg       plat_s;
  reg [7:0] gsh;   // [7] UP [6] DOWN [5] LEFT [4] RIGHT [3] A [2] X [1] L [0] R

  // The Pmod's serial clock clocks the shift register directly (a SIPO, as
  // the protocol intends). See src/project.sdc for its timing.
  always @(posedge ui_in[5]) gsh <= {gsh[6:0], ui_in[6]};

  // LATCH, synchronised. gsh does not move from 8 us before LATCH rises
  // until the next report (>= 1.6 ms later), so it is read while plat_s.
  always @(posedge clk) plat_s <= ui_in[4];

  wire b_up    = gsh[7];
  wire b_down  = gsh[6];
  wire b_left  = gsh[5];
  wire b_right = gsh[4];
  wire b_slow  = gsh[1];  // L
  wire b_fast  = gsh[0];  // R
  wire b_dpad  = |gsh[7:4];
  wire b_any   = b_dpad | b_slow | b_fast;

  // While LATCH is high the report is complete and gsh holds still. 'armed'
  // is set by a report with no button down; 'act' is high for one clock.
  // UP and DOWN together cannot come from a D-pad: it is the all-ones report
  // of an unplugged pad, which never acts.
  // Armed out of reset, so the first press acts even before the Pmod's first
  // all-released report (it sends one at least every second).
  reg armed;
  always @(posedge clk)
    if (!rst_n)      armed <= 1'b1;
    else if (plat_s) armed <= ~b_any;

  wire act = plat_s & armed & b_any & ~(b_up & b_down);

  // ---------------------------------------------------------------------------
  // Root note: semitone 0..11 (C..B) and octave 0..3 (C3..B6). LEFT/RIGHT
  // walk the keyboard across octave boundaries; both ends saturate.
  // ---------------------------------------------------------------------------
  reg [3:0] semi;
  reg [1:0] oct;

  wire semi_top = (semi >= 4'd11);
  wire semi_bot = (semi == 4'd0);
  wire oct_top  = (oct == 2'd3);
  wire oct_bot  = (oct == 2'd0);

  always @(posedge clk)
    if (!rst_n) begin
      semi <= 4'd0;   // C
      oct  <= 2'd1;   // octave 4: middle C
    end else if (act) begin
      if (b_up) begin
        if (!oct_top) oct <= oct + 2'd1;
      end else if (b_down) begin
        if (!oct_bot) oct <= oct - 2'd1;
      end else if (b_left) begin
        if (!semi_bot) semi <= semi - 4'd1;
        else if (!oct_bot) begin
          semi <= 4'd11;
          oct  <= oct - 2'd1;
        end
      end else if (b_right) begin
        if (!semi_top) semi <= semi + 4'd1;
        else if (!oct_top) begin
          semi <= 4'd0;
          oct  <= oct + 2'd1;
        end
      end
    end

  // ---------------------------------------------------------------------------
  // Tempo 0 (slowest) .. 7 (fastest), saturating. A step is 2H tempo ticks,
  // H = 16 - 2*tempo: 1.85 2.12 2.47 2.96 3.70 4.94 7.41 14.8
  // notes/s.
  // ---------------------------------------------------------------------------
  reg [2:0] tempo;

  always @(posedge clk)
    if (!rst_n) tempo <= 3'd4;
    else if (act) begin
      if (b_fast) begin
        if (tempo != 3'd7) tempo <= tempo + 3'd1;
      end else if (b_slow) begin
        if (tempo != 3'd0) tempo <= tempo - 3'd1;
      end
    end

  // ---------------------------------------------------------------------------
  // Time base and sequencer: one 19-bit counter.
  //   cy[k] = &tb[k-1:0] is high for one clock every 2^k clocks.
  //   cy[0..4]   octave clock enables of the tone generator
  //   cy[14]     tempo tick, 2^14 clocks = 16.9 ms
  //   tb[18:14]  tempo ticks into the current step; cleared when it reaches
  //              2H - 1 = {~tempo, 2'b11} on a tick (or has passed it after a
  //              tempo change), which ends the step.
  // step 0..3 indexes the chord tones. A D-pad press clears tb[18:5] and
  // step: the pattern restarts on the root. tb[4:0] never stops, so the tone
  // does not glitch.
  // ---------------------------------------------------------------------------
  reg  [18:0] tb;
  wire [19:0] cy;
  reg  [1:0]  step;

  assign cy[0] = 1'b1;
  genvar k;
  generate
    for (k = 1; k <= 19; k = k + 1) begin : g_carry
      assign cy[k] = cy[k-1] & tb[k-1];
    end
  endgenerate

  wire restart  = act & b_dpad;
  wire step_end = cy[14] & (tb[18:14] >= {~tempo, 2'b11});
  wire [18:0] tb_inc = tb ^ cy[18:0];

  always @(posedge clk) begin
    tb[4:0]   <= rst_n ? tb_inc[4:0] : 5'd0;
    tb[13:5]  <= (rst_n & ~restart) ? tb_inc[13:5] : 9'd0;
    tb[18:14] <= (rst_n & ~restart & ~step_end) ? tb_inc[18:14] : 5'd0;
    if (!rst_n || restart) step <= 2'd0;
    else if (step_end)     step <= step + 2'd1;
  end

  // ---------------------------------------------------------------------------
  // Current note = root + chord interval of this step. The chord DIPs are
  // read directly: a flip mid-note only changes the next reload.
  // ---------------------------------------------------------------------------
  wire [1:0] chord = ui_in[1:0];

  reg [3:0] ivl;
  always @(*)
    case (step)
      2'd0:    ivl = 4'd0;
      2'd1:    ivl = (chord == 2'd1) ? 4'd3 : (chord == 2'd3) ? 4'd5 : 4'd4;
      2'd2:    ivl = 4'd7;
      default: ivl = (chord == 2'd2) ? 4'd10 : 4'd12;
    endcase

  wire [4:0] sum  = {1'b0, semi} + {1'b0, ivl};
  wire       wrap = (sum >= 5'd12);
  wire [4:0] nsum = wrap ? sum - 5'd12 : sum;
  wire [3:0] note = nsum[3:0];               // 0..11 = C..B
  wire [2:0] noct = {1'b0, oct} + {2'b00, wrap};  // 0..4 = octave 3..7

  // ---------------------------------------------------------------------------
  // Tone: an 8-bit Galois LFSR (left shift, feedback mask 0x65; the mask and
  // the end state were picked for the smallest start-state table) steps once
  // per enable, every 2^(4-noct) clocks. On state 0x10 it reloads the note's
  // start state and toggles the output; the start state is P steps before
  // 0x10, so a half period is P+1 enables: f = fclk / (2 (P+1) 2^(4-noct)).
  // P = 231 218 206 194 183 173 163 154 145 137 129 122 for C..B is the
  // octave-7 half period in clocks at 971 kHz (worst error 2.9 cent,
  // A4 = 439.76 Hz). State 0x00, the lock-up state, also reloads.
  // ---------------------------------------------------------------------------
  reg [7:0] start;
  always @(*)
    case (note)
      4'd0:    start = 8'he3;  // C   P = 231
      4'd1:    start = 8'h67;  // C#  P = 218
      4'd2:    start = 8'he1;  // D   P = 206
      4'd3:    start = 8'h57;  // D#  P = 194
      4'd4:    start = 8'hbe;  // E   P = 183
      4'd5:    start = 8'h77;  // F   P = 173
      4'd6:    start = 8'ha8;  // F#  P = 163
      4'd7:    start = 8'h29;  // G   P = 154
      4'd8:    start = 8'h68;  // G#  P = 145
      4'd9:    start = 8'h98;  // A   P = 137
      4'd10:   start = 8'h1b;  // A#  P = 129
      default: start = 8'h93;  // B   P = 122
    endcase

  reg tone_en;
  always @(*)
    case (noct)
      3'd0:    tone_en = cy[4];
      3'd1:    tone_en = cy[3];
      3'd2:    tone_en = cy[2];
      3'd3:    tone_en = cy[1];
      default: tone_en = cy[0];
    endcase

  reg [7:0] lfsr;
  reg       audio;
  wire      reload = ((lfsr & 8'hef) == 8'd0);  // 0x10, or the lock-up state 0x00

  always @(posedge clk)
    if (!rst_n) begin
      lfsr  <= 8'h10;
      audio <= 1'b0;
    end else if (tone_en) begin
      if (reload) begin
        lfsr  <= start;
        audio <= ~audio;
      end else begin
        lfsr <= {lfsr[6:0], 1'b0} ^ (lfsr[7] ? 8'h65 : 8'h00);
      end
    end

  // ---------------------------------------------------------------------------
  // Display: note letter, segments {g,f,e,d,c,b,a}: C d E F G A b. tb[15]
  // is bit 1 of the ticks into the step, so a sharp is lit for ticks 0-1,
  // dark for 2-3, and so on: a flicker at every tempo.
  // ---------------------------------------------------------------------------
  reg [6:0] seg;
  reg       sharp;
  always @(*) begin
    sharp = 1'b0;
    case (note)
      4'd0:    seg = 7'b0111001;                          // C
      4'd1:    begin seg = 7'b0111001; sharp = 1'b1; end  // C#
      4'd2:    seg = 7'b1011110;                          // d
      4'd3:    begin seg = 7'b1011110; sharp = 1'b1; end  // d#
      4'd4:    seg = 7'b1111001;                          // E
      4'd5:    seg = 7'b1110001;                          // F
      4'd6:    begin seg = 7'b1110001; sharp = 1'b1; end  // F#
      4'd7:    seg = 7'b0111101;                          // G
      4'd8:    begin seg = 7'b0111101; sharp = 1'b1; end  // G#
      4'd9:    seg = 7'b1110111;                          // A
      4'd10:   begin seg = 7'b1110111; sharp = 1'b1; end  // A#
      default: seg = 7'b1111100;                          // b
    endcase
  end

  assign uo_out = {audio, (sharp & tb[15]) ? 7'b0000000 : seg};

  wire _unused = &{ui_in[7], ui_in[3:2], gsh[3:2], nsum[4], cy[19], 1'b0};

endmodule
