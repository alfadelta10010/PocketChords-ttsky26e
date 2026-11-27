`default_nettype none
`timescale 1ns / 1ps

/* This testbench just instantiates the module and makes some convenient wires
   that can be driven / tested by the cocotb test.py.
*/
module tb ();

  // Dump the signals to a FST file. You can view it with gtkwave or surfer.
  initial begin
    $dumpfile("tb.fst");
    $dumpvars(0, tb);
    #1;
  end

  // Wire up the inputs and outputs:
  reg clk;

  // The clock runs here rather than from cocotb: the tests span seconds of
  // chip time (millions of clocks), and a simulator-native clock is far
  // faster. 1030 ns = 971 kHz, info.yaml clock_hz.
  initial clk = 1'b0;
  always #515 clk = ~clk;
  reg rst_n;
  reg [7:0] ui_in;
  wire [7:0] uo_out;
`ifdef GL_TEST
  wire VPWR = 1'b1;
  wire VGND = 1'b0;
`endif

  // Named views of the pins for the waveform and the test:
  wire       audio = uo_out[7];
  wire [6:0] seg   = uo_out[6:0];

  tt_um_alfadelta10010_pocketchords user_project (

      // Include power ports for the Gate Level test:
`ifdef GL_TEST
      .VPWR(VPWR),
      .VGND(VGND),
`endif

      .ui_in (ui_in),   // Dedicated inputs
      .uo_out(uo_out),  // Dedicated outputs
      .clk   (clk),     // clock
      .rst_n (rst_n)    // not reset
  );

endmodule
