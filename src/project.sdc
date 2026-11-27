# Timing constraints for tt_um_alfadelta10010_pocketchords, after the two-clock
# example in the Tiny Tapeout FAQ ("How can I map an additional external clock
# to one of the GPIOs?"), which is LibreLane's base.sdc extended to two clocks.
#
#   clk       the demo board's clock (971 kHz in use; CLOCK_PERIOD here)
#   pmod_clk  ui_in[5], the Gamepad Pmod's serial clock (10 us per bit, at
#             most 100 kHz). It clocks the 8-bit button shift register and
#             nothing else. The 1 us period below is 10x tighter.
#
# The only path between the domains is the shift register read in clk while
# the Pmod holds LATCH high; the protocol keeps the register still from 8 us
# before LATCH until the next report, so the domains are declared
# asynchronous.

set pmod_period 1000

set input_delay_value [expr $::env(CLOCK_PERIOD) * $::env(IO_DELAY_CONSTRAINT) / 100]
set output_delay_value [expr $::env(CLOCK_PERIOD) * $::env(IO_DELAY_CONSTRAINT) / 100]
set pmod_input_delay [expr $pmod_period * $::env(IO_DELAY_CONSTRAINT) / 100]
set_max_fanout $::env(MAX_FANOUT_CONSTRAINT) [current_design]
if { [info exists ::env(MAX_TRANSITION_CONSTRAINT)] } {
    set_max_transition $::env(MAX_TRANSITION_CONSTRAINT) [current_design]
}
if { [info exists ::env(MAX_CAPACITANCE_CONSTRAINT)] } {
    set_max_capacitance $::env(MAX_CAPACITANCE_CONSTRAINT) [current_design]
}
set cap_load [expr $::env(OUTPUT_CAP_LOAD) / 1000.0]

# Inputs other than the two clock ports and the Pmod's DATA
set clk_ports [list [get_ports clk] [get_ports {ui_in[5]}]]
set data_inputs [all_inputs]
foreach port [concat $clk_ports [get_ports {ui_in[6]}]] {
    set idx [lsearch $data_inputs $port]
    set data_inputs [lreplace $data_inputs $idx $idx]
}

create_clock [get_ports clk] -name clk -period $::env(CLOCK_PERIOD)
set_input_delay $input_delay_value -clock [get_clocks clk] $data_inputs
set_output_delay $output_delay_value -clock [get_clocks clk] [all_outputs]

create_clock [get_ports {ui_in[5]}] -name pmod_clk -period $pmod_period
set_input_delay $pmod_input_delay -clock [get_clocks pmod_clk] [get_ports {ui_in[6]}]

set_clock_groups -asynchronous -group [get_clocks clk] -group [get_clocks pmod_clk]

set_clock_uncertainty $::env(CLOCK_UNCERTAINTY_CONSTRAINT) [all_clocks]
# The pmod_clk tree (a root and two leaf buffers after CTS) drives only the
# shift register, whose flop-to-flop hops are hold-critical at the ff corner.
# Their skew is propagated and analysed; 0.1 ns of extra hold margin (not the
# default 0.25) keeps one delay cell per hop out of a full tile. In the
# verified run the worst hop had +0.08 ns at min_ff on top of the 0.1 ns,
# 0.18 ns of real margin (clock-to-Q 0.175 ns against 0.021 ns leaf skew).
set_clock_uncertainty -hold 0.1 [get_clocks pmod_clk]
set_clock_transition $::env(CLOCK_TRANSITION_CONSTRAINT) [all_clocks]

# Same driving cells, load and derating as the default constraints
set_driving_cell \
    -lib_cell [lindex [split $::env(SYNTH_DRIVING_CELL) "/"] 0] \
    -pin [lindex [split $::env(SYNTH_DRIVING_CELL) "/"] 1] \
    [concat $data_inputs [get_ports {ui_in[6]}]]
if { ![info exists ::env(SYNTH_CLK_DRIVING_CELL)] } {
    set ::env(SYNTH_CLK_DRIVING_CELL) $::env(SYNTH_DRIVING_CELL)
}
set_driving_cell \
    -lib_cell [lindex [split $::env(SYNTH_CLK_DRIVING_CELL) "/"] 0] \
    -pin [lindex [split $::env(SYNTH_CLK_DRIVING_CELL) "/"] 1] \
    $clk_ports
set_load $cap_load [all_outputs]
set_timing_derate -early [expr 1 - $::env(TIME_DERATING_CONSTRAINT) / 100.0]
set_timing_derate -late [expr 1 + $::env(TIME_DERATING_CONSTRAINT) / 100.0]

# Same clock propagation handling as the default constraints
if { [info exists ::env(OPENLANE_SDC_IDEAL_CLOCKS)] && $::env(OPENLANE_SDC_IDEAL_CLOCKS) } {
    unset_propagated_clock [all_clocks]
} else {
    set_propagated_clock [all_clocks]
}
