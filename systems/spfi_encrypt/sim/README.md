# spfi_encrypt: System Testbench

The system testbench runs the [hardware test](../targets/vck190/docs/hardware_test.md) of spfi_encrypt in simulation:
the same test cases TC-RS-HW-01 to 09, 11 to 17, 19, 22, 23 and 18, with the same requests and the same pass criteria,
against the generated top level of the system instead of the board.

## Structure

```text
+----------------------------- spfi_encrypt_tb ------------------------------+
|                                                                            |
|  i_dut: spfi_encrypt (hdl/)         i_far: refsys_tb.rs_far_end           |
|  +-----------------------+          +--------------+    +---------------+  |
|  | ofb0 - pa0 (GTY)      |<-------->| i_far_pa     |----| i_far_core    |  |
|  | rmap0, spp0, ocr0..3  |  lanes   | ofb_pa_gty   |    | ofb_core      |  |
|  +-----------------------+          +--------------+    +-------+-------+  |
|                                                           VC 0, VC 1, MIB  |
|  sequencer:  stimulus.txt -> virtual channels and MIB of the far end       |
|  receivers:  virtual channels of the far end -> rx_vc<n>.txt, events.txt   |
|  RefClk 156.25 MHz and Clk_sys 200 MHz feed both ends                      |
+----------------------------------------------------------------------------+
```

- The system is the generated top level `spfi_encrypt` of `hdl/`. The bench drives and observes its top-level ports
  only: the reset, the system clock, the reference clock and the serial lines.
- The bench runs `Clk_sys` at 200 MHz by default and, with `--sysclk-mhz 150`, at the 150 MHz of the hardware builds
  (`SysClkKhz_g`). The frequency enters the generated top level only as `ClkFreqHz_g`, the clock of the memory
  scrubbers, which the system leaves off (`ScrubPeriod_g` 0.0).
- The far end is the far end of all system testbenches ([sim/](../../../sim/README.md)): a second SpaceFibre port,
  an `ofb_core` with its own physical adapter, joined to the system by the serial lines, lane i to lane i in both
  directions. It has the generics of `ofb0` of the Composer file (`NumLanes_g`, `NumVc_g`, `VcInDepth_g`). It stands
  for the test equipment of the hardware test and, as the port of the STAR-Ultra, is set to auto-start
  (`LaneStart_g => false`, `AutoStart_g => true`): the system starts the link (`LaneStart_g` of `ofb0` is true in the
  Composer file).
- The physical adapter of both ends is the entity `openfibre.ofb_pa_gty` that the simulation compiles: the AMD GTY
  adapter with the transceiver model of Vivado (xsim), or its behavioural model, the architecture `mdl` of OpenFibre
  (GHDL), which drives the serial pins with the 8B/10B bit stream (OpenFibre user guide, "System simulation with the
  behavioural adapter"). The bench does not depend on the variant. The adapter of the far end uses the control
  record 1 of the model (`ModelIdx_g => 1`), the adapter of the system the default record 0; the bench keeps the
  default timing of the model, that of the transceiver model.

## Flow

The steps are those of all system testbenches (`sw/refsys/sysvectors.py`, [sim/](../../../sim/README.md)):

1. `vectors.py write` runs the procedure of `sw/hardware_test.py` against the software model of the system
   (`sw/system_model.py`) through a recording transport. The requests become the operations of the far end in
   `stimulus.txt`: the wait for the link, then per test case the packets on its virtual channels and the polls of
   registers that the procedure waits for.
2. The bench plays `stimulus.txt` and records every packet that the far end receives (`rx_vc<n>.txt`) and the
   simulated time of its events (`events.txt`).
3. `vectors.py check` runs the procedure again through a replay transport. Every request must equal the recorded one,
   and the transport answers with the packets that the system sent in the simulation. All pass criteria of the
   hardware test apply, the decryption and the tag check of every chunk with AES-GCM included. `report.txt` gives the
   result, the simulated time and the wall-clock time of every test case.

The far end does what the routing switch of the test equipment does with the path addresses: a command leaves
without its path address, and the reply address in front of a reply is checked and removed. Channel 0 of the hardware
test is virtual channel 0 (RMAP), channel 1 is virtual channel 1 (Space Packets), as the Composer file connects them.

## Profiles and test cases

The hardware test and the simulation share their test cases and differ in size only (`PROFILES` of
`sw/hardware_test.py`):

| Profile | Space Packets in TC-RS-HW-06 | Space Packets of 8186 bytes per channel in TC-RS-HW-09 | Use |
| --- | --- | --- | --- |
| `lab` | 40 | 384 | Hardware test |
| `sim` | 8 | 2 | System simulation |

Both profiles start TC-RS-HW-06 with the boundary cases: 1 byte, one byte less than a chunk, a chunk, one byte more
than a chunk, and the longest Space Packet that the receive buffer of `spp0` holds; the further packets have random
lengths. TC-RS-HW-08 is the same in both profiles: per channel eight Space Packets of random lengths, three of them
left out. TC-RS-HW-12, 13, 14 and 16 send one Space Packet of 4097 bytes per channel after the event they provoke;
TC-RS-HW-11, 15 and 17 send none. TC-RS-HW-09 measures the sustained rate of the test equipment on hardware; in
simulation it checks the chunks and the counters of two of the longest Space Packets per channel sent to all channels
at once, and the rate it records is that of the simulation host.

The far-end link reset of TC-RS-HW-12, which the test equipment makes at its port, is a step of the far end of the
bench: it writes `DL_CTRL.LINK_RESET` (with `DATA_SCRAMBLED` kept) into its own register map, waits 100 us on the
virtual channel of RMAP, where no packet may arrive, and waits until its link is initialised again (the operations
`mibw`, `quiet` and `mibp` of `stimulus.txt`, [sim/README.md](../../../sim/README.md)).

A test case can run on its own: the selection adds the test cases it builds on (TC-RS-HW-06 needs the configuration
of TC-RS-HW-05, TC-RS-HW-07 the configuration and the traffic, the test cases that check the error registers the
baseline of TC-RS-HW-01). Every simulation starts with the reset and the link initialisation.

## Running

The system testbench runs in xsim with the AMD transceiver model and in GHDL with the behavioural model of the
adapter; the cores carry their own QuestaSim evidence (regressions and code coverage).

### xsim with the AMD transceiver model

```shell
python systems/spfi_encrypt/sim/run_xsim.py                           # all test cases in one simulation
python systems/spfi_encrypt/sim/run_xsim.py TC-RS-HW-04               # one test case
python systems/spfi_encrypt/sim/run_xsim.py --each                    # one simulation per test case
python systems/spfi_encrypt/sim/run_xsim.py --refclk-mhz 100 TC-RS-HW-01   # reference clock 100 MHz
python systems/spfi_encrypt/sim/run_xsim.py --refclk-mhz 100 --sysclk-mhz 150   # clocks of the lab image
```

The runner needs AMD Vivado 2025.2 (`VIVADO_PATH` or `vivado` on the `PATH`). It creates the transceiver wizard
instance `ofb_gtw` with the script of OpenFibre and exports its simulation sources, compiles Open Logic FT, the cores
and the top level in the order of `hdl/spfi_encrypt_compile_order.txt`, the far end and the bench, elaborates the
bench, runs the simulations and checks them (`tools/sysbench.py`). Results go to
`vivado_out/xsim/spfi_encrypt/runs/<name>/` (`RS_XSIM_OUT` sets another directory): the stimulus, the records, the
log, `probes.vcd` and `report.txt`. `probes.vcd` holds the ready states of the transceivers and the lane states of
both ends, for the analysis of a link that does not initialise; the checks do not use it. The tools that the runner
starts write their temporary files (`TEMP`, `TMP`, `TMPDIR`) to `tmp/` in their working directory below
`vivado_out/xsim/spfi_encrypt/`, not to the temporary directory of the user.

`--refclk-mhz` sets the frequency of the transceiver reference clock, 156.25 MHz (default) or 100 MHz, the two
frequencies of the VCK190 targets: the runner creates `ofb_gtw` for it in its own directory (`ip_refclk_100`) and
the bench drives `RefClk` of both ends at it (`RefClkKhz_g`); the run directory gets the suffix `_refclk_100`.
The line rate and the lane clock are the same at both frequencies. The behavioural model of GHDL takes only
156.25 MHz: its lane clock is the reference clock.

`--sysclk-mhz` sets the frequency of the system clock of the bench, 200 MHz (default) or 150 MHz, the frequency of the
hardware builds (`SysClkKhz_g`), in xsim and in GHDL; the run directory gets the suffix `_sysclk_150`. With
`--refclk-mhz 100 --sysclk-mhz 150` the simulation has the clocks of the device image of the default build.

The transceiver model sometimes fails to power up in an elaborated snapshot (`DIV_VAL_CHK`, see the verification
report of `ofb_pa_gty` in OpenFibre). The runner elaborates and simulates such a run again, at most three times in
total, and reports every repetition.

### GHDL with the behavioural model of the adapter

```shell
python systems/spfi_encrypt/sim/run_ghdl.py                           # all test cases in one simulation
python systems/spfi_encrypt/sim/run_ghdl.py TC-RS-HW-04               # one test case
python systems/spfi_encrypt/sim/run_ghdl.py --each                    # one simulation per test case
```

The runner needs GHDL 6.0 (`GHDL_PATH` or `ghdl` on the `PATH`). It analyses Open Logic FT, the cores and the top
level in the order of `hdl/spfi_encrypt_compile_order.txt`, with the files of
`hdl/ofb_pa_gty/compile_order_sim.txt` of OpenFibre in place of the GTY adapter, the far end and the bench, then runs
the simulations and checks them as `run_xsim.py` does. Results go to `sim_out/ghdl/spfi_encrypt/runs/<name>/`
(`RS_GHDL_OUT` sets another directory), with the same files; GHDL also writes its temporary files to `tmp/` in its
working directory.

### Without a simulator

`python -m pytest systems/spfi_encrypt/sim` checks the stimuli and the checks: a Python stand-in for the bench plays
`stimulus.txt` against the software model and writes the records in the format of the bench. The tests include a
corrupted chunk, a missing packet, a wrong reply address, a request that differs from the recording and a simulation
that did not end.

## Results

Profile `sim`, seed 1, system clock 150 MHz (`--sysclk-mhz 150`), runs of 2026-10-28, 29 and 31 with the versions of
the cores that the system file of v0.2.0 pins (OpenFibre v0.1.4, OpenRMAP v0.1.1, OpenSPP v0.1.0 and OpenCrypto
v0.1.0, Open Logic FT 4.7.0-ft.11): xsim of Vivado 2025.2 with the transceiver model at both ends and the reference
clock of the default device image, 100 MHz (`--refclk-mhz 100`), and GHDL 6.0 with the behavioural model of the
adapter at both ends, whose lane clock is the reference clock of 156.25 MHz. Each simulation starts with the reset
and the link initialisation:

| Simulation | Test cases, in their order | Simulated time | Wall-clock time |
| --- | --- | --- | --- |
| xsim | TC-RS-HW-01 to 05 | 254.8 us | 25.1 min |
| GHDL 1 | TC-RS-HW-01 to 07 | 347.8 us | 9.0 min |
| GHDL 2 | TC-RS-HW-01 to 07, 18 | 603.9 us | 15.8 min |

| Step | xsim, simulated time | GHDL, simulated time | Result |
| --- | --- | --- | --- |
| Transmitters of both ends ready | 66.6 us | 64.9 us | |
| Link initialised (all lanes Active at both ends) | 92.5 us | 91.8 us | |
| TC-RS-HW-01 Link | 16.4 us | 15.1 us | Pass |
| TC-RS-HW-02 Identification | 12.7 us | 12.1 us | Pass |
| TC-RS-HW-03 RMAP | 11.2 us | 10.7 us | Pass |
| TC-RS-HW-04 Commands of several words | 28.2 us | 26.8 us | Pass |
| TC-RS-HW-05 Configuration | 93.9 us | 89.6 us | Pass |
| TC-RS-HW-06 Encryption (8 Space Packets, 12 chunks) | not run | 32.3 us | Pass |
| TC-RS-HW-07 Counters | not run | 69.5 us | Pass |
| TC-RS-HW-18 Repeated run (TC-RS-HW-01 to 07 again, GHDL 2) | not run | 256.0 us | Pass |

The GHDL times of TC-RS-HW-01 to 07 are those of GHDL 1; in GHDL 2 they are the same. The xsim run of this release
covers the link, RMAP and the configuration (TC-RS-HW-01 to 05), as for the other systems; TC-RS-HW-06 and 07 passed
in xsim with the cores of v0.1.0 (release v0.1.0). In TC-RS-HW-18 every test case passes again on the same system,
without a reset. Recorded values (no pass criteria): after the link-up every lane counts 0 receiver resets and no
initialisation timeout and has CDR lock, in both simulators.

The xsim simulation takes 25 minutes of wall-clock time on a workstation, after about 16 minutes of compilation and
elaboration; the GHDL simulation of TC-RS-HW-01 to 07 takes 9 minutes, after a few seconds of analysis. `report.txt`
gives the wall-clock time of every test case. In both simulations the lanes of both ends leave their reset once the
transmitters of their adapter are ready, and pass Disabled, Wait and Started at the same times at both ends
(`probes.vcd`). With the behavioural model all lanes of both ends reach Active together at 91.1 us; with the
transceiver model lanes 0 and 1 reach Active at 92.37 us and lanes 2 and 3 19 ns later, at both ends. The sequencer of
the bench, which polls the status of the far end, sees the initialised link at 91.8 and 92.5 us. The test cases
take about 5 % more simulated time with the transceiver model: the datapath latency of the behavioural model is a
little shorter than that of the transceiver model (model description of OpenFibre, section "Limits").

### GHDL with the link and error test cases

The test cases TC-RS-HW-08, 09 and 11 to 17 and the baseline of the error registers in TC-RS-HW-01 ran in GHDL on
2026-12-01 with the versions of the cores that the system file of v0.3.1 pins (OpenFibre v0.1.5, OpenRMAP v0.1.2,
OpenSPP v0.2.1, OpenCrypto v0.1.1, Open Logic FT 4.8.0-ft.2), GHDL 6.0, profile `sim`, seed 1, system clock 150 MHz
(`--sysclk-mhz 150`). The baseline adds RMAP requests to TC-RS-HW-01, so the earlier simulations ran again:

| Simulation | Test cases, in their order | Result | Simulated time | Wall-clock time |
| --- | --- | --- | --- | --- |
| 1 | TC-RS-HW-01 to 07 | 7 of 7 pass | 878.1 us | 23.7 min |
| 2 | TC-RS-HW-01 to 07, 18 | 8 of 8 pass | 1640.1 us | 50.1 min |
| 3 | TC-RS-HW-01, 05, 19 | 3 of 3 pass | 1284.7 us | 38.0 min |
| 4 | TC-RS-HW-01, 05, 22 | 3 of 3 pass | 1141.7 us | 33.4 min |
| 5 | TC-RS-HW-01, 05, 23 | 3 of 3 pass | 1124.6 us | 32.8 min |
| 6 | TC-RS-HW-01, 05, 08, 09, 11, 12, 14, 15, 16, 13, 17 | 11 of 11 pass | 3850.8 us | 124.0 min |

| Step | Simulated time | Wall-clock time | Result |
| --- | --- | --- | --- |
| TC-RS-HW-01 Link (with the baseline of the error registers) | 343.9 us | 10.0 min | Pass |
| TC-RS-HW-03 RMAP (with the check of the error registers) | 195.3 us | 5.8 min | Pass |
| TC-RS-HW-05 Configuration (with the start counts of the output APIDs) | 103.4 us | 3.2 min | Pass |
| TC-RS-HW-08 Lost Space Packets | 205.7 us | 8.2 min | Pass |
| TC-RS-HW-09 Sustained rate (two Space Packets of 8186 bytes per channel) | 151.4 us | 6.1 min | Pass |
| TC-RS-HW-11 SpaceFibre port | 84.5 us | 2.7 min | Pass |
| TC-RS-HW-12 Far-end link reset | 594.5 us | 18.4 min | Pass |
| TC-RS-HW-14 Memory errors | 901.5 us | 29.9 min | Pass |
| TC-RS-HW-15 RMAP errors | 320.4 us | 10.2 min | Pass |
| TC-RS-HW-16 Space Packet errors | 461.5 us | 14.9 min | Pass |
| TC-RS-HW-13 Lane removal | 463.1 us | 14.9 min | Pass |
| TC-RS-HW-17 End of run | 128.9 us | 4.0 min | Pass |
| TC-RS-HW-18 Repeated run (TC-RS-HW-01 to 07 again, simulation 2) | 762.0 us | 25.0 min | Pass |

TC-RS-HW-01 and 05 are listed from simulation 6, TC-RS-HW-03 from simulation 1; in the other simulations they take
the same simulated time.

- In TC-RS-HW-08 the Space Packet node counts one loss per gap, 8 in all, and every one of the 20 Space Packets that
  arrive comes back as its chunks, with no gap in the invocation counters and in the sequence counts of the output
  APIDs.
- In TC-RS-HW-09 the 8 Space Packets of 8186 bytes come back as 16 chunks; the rate that the procedure records in
  simulation is no rate of the system.
- TC-RS-HW-12 takes the link down at the far end of the bench. The restart check records `DL_ERRORS` 0x00000020
  (`FAR_END_LINK_RESET` alone), `ML_ALIGN_TIMEOUTS` 0 and `DL_RETRIES` 0 against their bound of 1, `ML_MISALIGNED` 1,
  and on every lane `LANE_EVENTS` 0x58 and 3 receiver resets without an initialisation timeout; every other error
  register reads 0. The traffic check after the Space Packets finds every error register at 0.
- In TC-RS-HW-14 each of the eleven buffers of the data path of `ocr0` counts exactly one corrected error, and
  `EVENTS.ECC_SEC` is set. The other single errors count as in spfi_compress: 2 on channels 0, 1 and 3 of `ofb0`, 1
  on the read channel of the send table and on the scrubber channel of the receive table of `spp0`. The double errors
  of the row crossings of `ofb0` cost one retry in all; the verified write after the double error of `rmap0` ends with
  the status 1, and `spp0` discards the sacrificial Space Packet with the code 0x1B.
- After the rejoin of lane 3 in TC-RS-HW-13, `DL_ERRORS.SEQUENCE` with `DL_SEQ_COUNT` 3 and `ML_MISALIGNED` 2 are
  recorded, without a retry; lane 3 counts 1 receiver reset.
- TC-RS-HW-17 finds every error register at 0 since the baseline; every lane counts 0 receiver resets.

The results hold for v0.4.0, which pins OpenFibre, OpenRMAP and OpenSPP v1.0.0: these releases have the
sources, testbenches, register headers and models of the versions above, the generated top level differs only in
comment lines, and the stimulus guard finds the requests of every simulation unchanged.

## Limits

- The far end is an OpenFibre port like `ofb0`. A reading of the SpaceFibre standard that both ends share, right or
  wrong, does not show up in this simulation. The hardware test against the STAR-Ultra, an independent
  implementation, is the check of interoperability.
- The simulation does not cover the board: the CIPS, the clock generator of the reference clock and the board
  constraints are tested by the build and the hardware test of the target.

## Known issue: the bandwidth flags of OpenFibre v0.1.4 in simulation

In simulation, `VC_BW_OVER` and `VC_BW_UNDER` of `ofb0` hold 'U' until they are cleared, and a read of them leaves the
RMAP reply on the link without end, while the link stays up (spfi_compress, sim/README.md, section "Known issue: the
bandwidth flags of OpenFibre v0.1.4 in simulation"). In the `sim` profile TC-RS-HW-01 writes both with ones before
the baseline of the error registers reads them (`clear_bw_flags` of the profile, `systest.clear_bw_flags`, once per
run).

Every test case that can be the first one of a run to read these flags calls `systest.clear_bw_flags` before it reads
them. The run against the model does not show the 'U', so a test case without this step fails only in the system
simulation. The `lab` profile reads the flags as they are: on hardware they start at 0. The hardware is not affected.
