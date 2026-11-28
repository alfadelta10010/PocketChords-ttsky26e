# Sample testbench for a Tiny Tapeout project

This is a sample testbench for a Tiny Tapeout project. It uses [cocotb](https://docs.cocotb.org/en/stable/) to drive the DUT and check the outputs.
See below to get started or for more information, check the [website](https://tinytapeout.com/hdl/testing/).

## Setting up

1. Edit [Makefile](Makefile) and modify `PROJECT_SOURCES` to point to your Verilog files.
2. Edit [tb.v](tb.v) and replace `tt_um_example` with your module name.

## How to run

To run the RTL simulation:

```sh
make -B
```

To run gatelevel simulation, first harden your project and copy `../runs/wokwi/results/final/verilog/gl/{your_module_name}.v` to `gate_level_netlist.v`.

Then run:

```sh
make -B GATES=yes
```

If you wish to save the waveform in VCD format instead of FST format, edit tb.v to use `$dumpfile("tb.vcd");` and then run:

```sh
make -B FST=
```

This will generate `tb.vcd` instead of `tb.fst`.

## Adversarial suite

`test_adv.py` is a longer, spec-derived suite (20 tests, about 30 minutes on RTL). CI runs it on
RTL (`test` workflow) and on the gate-level netlist (`gds` workflow), split into seven groups that
run side by side. To run it locally:

```sh
make -B COCOTB_TEST_MODULES=test_adv
make -B COCOTB_TEST_MODULES=test_adv GATES=yes
```

`ADV_ONLY=<regex>` selects tests by name (the CI groups are listed in `.github/workflows/test.yaml`)
and `ADV_SEED=<n>` reseeds the random ones.

## How to view the waveform file

Using GTKWave

```sh
gtkwave tb.fst tb.gtkw
```

Using Surfer

```sh
surfer tb.fst
```
