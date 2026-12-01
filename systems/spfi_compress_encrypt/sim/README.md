# spfi_compress_encrypt: System Testbench

The system testbench runs the [hardware test](../targets/vck190/docs/hardware_test.md) of spfi_compress_encrypt in
simulation: the same test cases, with the same requests and the same pass criteria, against the generated top level
of the system instead of the board. Every compressed image that comes back must equal the image of the reference model
of OpenCompact for the configuration of its channel, byte for byte.

## Structure

```text
+------------------------- spfi_compress_encrypt_tb -------------------------+
|                                                                            |
|  i_dut: spfi_compress_encrypt (hdl/)  i_far: refsys_tb.rs_far_end          |
|  +------------------------+         +--------------+    +---------------+  |
|  | ofb0 - pa0 (GTY)       |<------->| i_far_pa     |----| i_far_core    |  |
|  | rmap0, spp0, rxf0..3,  |  lanes  | ofb_pa_gty   |    | ofb_core      |  |
|  | ocp0..3, frm0..3,      |         +--------------+    +-------+-------+  |
|  | ocr0..3                |                               VC 0, VC 1, MIB  |
|  +------------------------+                                                |
|  sequencer:  stimulus.txt -> virtual channels and MIB of the far end       |
|  receivers:  virtual channels of the far end -> rx_vc<n>.txt, events.txt   |
|  RefClk 156.25 MHz and Clk_sys 200 MHz feed both ends                      |
+----------------------------------------------------------------------------+
```

The bench is that of spfi_encrypt with the top level of this system: the far end, the stimuli, the records and the
runners are those of all system testbenches ([sim/](../../../sim/README.md)). The simulated design is the design of
the device image: the compressors have the image size and the configurations of the Composer file (64 x 64 samples in
48 bands of 16 bits, README section "Lab configurations"). As in spfi_encrypt, the bench runs `Clk_sys` at 200 MHz by
default and at the 150 MHz of the hardware builds with `--sysclk-mhz 150`; the frequency sets only the clock of the
memory scrubbers, which are off.

## Profiles and test cases

The hardware test and the simulation share their test cases and differ in size only (`PROFILES` of
`sw/hardware_test.py`):

| Profile | Images per channel in TC-RS-HW-06 | Lost SDUs in TC-RS-HW-08 | Images per channel in TC-RS-HW-09 | Images in TC-RS-HW-10 | Use |
| --- | --- | --- | --- | --- | --- |
| `lab` | 5 (scene, stripes, noise, flat bands with steps, flat bands with spikes) | cases (a) and (b) on every channel, five images per channel | 8 | 21 on channels 0 and 3 (the sequence of OpenCompact, then the values of the generics), 1 on channels 1 and 2 | Hardware test |
| `sim` | 1 (scene) | case (a) on channels 0 and 2 (two images), case (b) on channels 1 and 3 (three images) | 2 | 3 on channels 0 and 3, the bounds: 2 x 1 x 1, 64 x 1 x 48 and 2 x 64 x 1 on channel 0; 1 x 1 x 1, 64 x 1 x 48 with the error limit value 1023 and 1 x 64 x 1 on channel 3; the runtime parameters at their high bounds, their low bounds and at random | System simulation |

Every error path of the channel (the abort after the Data Loss Indicator, the image without its end mark, the
discarded SDUs and the counters) is thus simulated at the configuration of the device image, two channels per case.
TC-RS-HW-12, 13, 14 and 16 send a round of images after the event they provoke: in the `lab` profile one image of the
generics per channel, in the `sim` profile one image of at most 64 x 16 x 8 samples on each of channels 0 and 3,
committed through the runtime configuration before it and followed by a COMMIT of the values of the generics.
TC-RS-HW-11, 15 and 17 send no images. The far-end link reset of TC-RS-HW-12 is a step of the far end of the bench, as
in spfi_compress ([its sim/README.md](../../spfi_compress/sim/README.md), section "Profiles and test cases").
TC-RS-HW-09 measures the sustained rate of the test equipment and runs on hardware only; in simulation, TC-RS-HW-06
shows the data path with the four compressors in parallel. The procedure takes the expected compressed images from
the reference model of OpenCompact, for an image that ended with an error the compressed image of the samples that
the channel took (`aborted_image` of `sw/refsys/ocp.py`). With a version of OpenCompact whose model does not give
that image, the procedure receives after the chunks that it knows until the channel is quiet (operation `quiet` of
the far end, 100 us) and checks the header and the length of the aborted image (`aborted_problems`).

## Running

```shell
python systems/spfi_compress_encrypt/sim/run_ghdl.py TC-RS-HW-06      # TC-RS-HW-06 and the test cases it builds on
python systems/spfi_compress_encrypt/sim/run_ghdl.py                  # all test cases in one simulation
python systems/spfi_compress_encrypt/sim/run_xsim.py                  # xsim with the AMD transceiver model
```

The runners and their results are those of spfi_encrypt ([its sim/README.md](../../spfi_encrypt/sim/README.md),
section "Running"), with the directories `sim_out/ghdl/spfi_compress_encrypt/` and
`vivado_out/xsim/spfi_compress_encrypt/`. Before the simulation, `vectors.py write` computes the compressed image of
every test image with the reference model of OpenCompact, a few seconds per image.

`python -m pytest systems/spfi_compress_encrypt/sim` checks the stimuli and the checks without a simulator, on the
system of the Composer file with smaller images: the records of the model pass, the procedure never waits for a
quiet channel, and a chunk that no request awaits fails. With a version of OpenCompact whose model does not give the
aborted images, the tests also check that the procedure receives until the channel is quiet only in TC-RS-HW-08, and
that a chunk too many in the window and a channel that does not become quiet fail.

## Results

### GHDL

GHDL 6.0 with the behavioural model of the adapter at both ends, profile `sim`, seed 1, system clock 150 MHz
(`--sysclk-mhz 150`), runs of 2026-10-28 and 29 with the versions of the cores that the system file of v0.2.0 pins
(OpenFibre v0.1.4, OpenRMAP v0.1.1, OpenSPP v0.1.0, OpenCrypto v0.1.0, OpenCompact v0.3.0, Open Logic FT
4.7.0-ft.11). The test cases run in two simulations; each starts with the reset and the link initialisation:

| Simulation | Test cases, in their order | Simulated time | Wall-clock time |
| --- | --- | --- | --- |
| 1 | TC-RS-HW-01 to 06, 10 | 2584.7 us | 5.4 h |
| 2 | TC-RS-HW-01 to 05, 10, 18 | 2154.5 us | 2.0 h |

| Step | Simulated time | Wall-clock time | Result |
| --- | --- | --- | --- |
| Transmitters of the far end ready | 64.9 us | | |
| Link initialised (all lanes Active at both ends) | 91.8 us | | |
| TC-RS-HW-01 Link | 15.1 us | 0.6 min | Pass |
| TC-RS-HW-02 Identification (with the status registers of the four compressors) | 90.5 us | 3.7 min | Pass |
| TC-RS-HW-03 RMAP | 10.7 us | 0.4 min | Pass |
| TC-RS-HW-04 Commands of several words | 26.8 us | 1.1 min | Pass |
| TC-RS-HW-05 Configuration | 149.6 us | 6.4 min | Pass |
| TC-RS-HW-06 Compression and encryption (one image of 64 x 64 x 48 samples per channel, 228 chunks) | 1471.4 us | 4.5 h | Pass |
| TC-RS-HW-10 Runtime configuration (three images on each of channels 0 and 3) | 728.7 us | 40.4 min | Pass |
| TC-RS-HW-18 Repeated run (TC-RS-HW-01 to 05 and 10 again) | 1041.4 us | 60.3 min | Pass |

TC-RS-HW-01 to 05 and 10 are listed from simulation 1; in simulation 2 they pass as well.

- The four compressed images of TC-RS-HW-06, one per configuration (c01, c25, c27, c26), equal the images of the
  reference model of OpenCompact byte for byte, header included, and every chunk authenticates and decrypts with the
  key of its channel.
- The four compressors work in parallel: at 150 MHz one compressor takes 1.31 ms for its image at one sample per
  cycle, and TC-RS-HW-06 takes 1.47 ms for one image per channel.
- In TC-RS-HW-10 every chunk authenticates and decrypts with the key of its channel. `ocp0` and `ocp3` hold the
  values of the reset before the first COMMIT, and `ocp1` and `ocp2` ignore the runtime registers and a COMMIT.
  Every compressed image equals the image of the reference model for the values and the runtime parameters committed
  before it, header included, and after every image `IMAGE_X` to `LIMITS` show the values that the compressor took,
  with no configuration pending. Every COMMIT with a value out of range is refused with `CFG_ERROR` while the
  configuration stays pending.
- In simulation 2 TC-RS-HW-18 runs TC-RS-HW-01 to 05 and 10 a second time, without a reset. TC-RS-HW-05 finds the
  Packet Sequence Counts that the first pass left in the send APID table, 4 on APID 0 and 3 on APID 3, and the
  runtime registers of `ocp0` and `ocp3` with the values of their last COMMIT; it records both and commits the values
  of the generics. TC-RS-HW-02 records the values of the last image of the first pass in `IMAGE_X` to `LIMITS`. Every
  test case passes again.
- Recorded values (no pass criteria): after the link-up every lane counts 0 receiver resets and no initialisation
  timeout and has CDR lock.

TC-RS-HW-08 at the image size of the lab is the run of 2026-10-18, with OpenFibre, OpenRMAP, OpenSPP, OpenCrypto and
OpenCompact v0.1.0 and Open Logic FT 4.7.0-ft.8, at the system clock of the bench before `--sysclk-mhz`, 200 MHz.
spfi_compress, which shares the path of the channels into the compressors, ran its TC-RS-HW-08 with the cores of
this release ([its sim/README.md](../../spfi_compress/sim/README.md)). The simulation starts with the reset, the link
initialisation and TC-RS-HW-05:

| Step | Simulated time | Wall-clock time | Result |
| --- | --- | --- | --- |
| Link initialised (all lanes Active at both ends) | 92.6 us | | |
| TC-RS-HW-05 Configuration | 114.3 us | 6.0 min | Pass |
| TC-RS-HW-08 Lost data (case (a) on channels 0 and 2, case (b) on channels 1 and 3, 392 chunks) | 3644.1 us | 9.3 h | Pass |

In TC-RS-HW-08 every image that ended with an error equals the compressed image of the samples that its channel took
(`aborted_image` of `sw/refsys/ocp.py`, with the model of OpenCompact): in case (a) the samples of Space Packets 1 to
24 and 26, in case (b) those of the image and the first 144 samples of the next one. The other images equal the
model, and the counters of every channel and `RX_LOSS` of `spp0` match the case of the channel.

### GHDL with the link and error test cases

The test cases TC-RS-HW-11 to 17 and the baseline of the error registers in TC-RS-HW-01 ran in GHDL on 2026-12-01 with
the versions of the cores that the system file of v0.3.1 pins (OpenFibre v0.1.5, OpenRMAP v0.1.2, OpenSPP v0.2.1,
OpenCrypto v0.1.1, OpenCompact v0.3.2, Open Logic FT 4.8.0-ft.2), GHDL 6.0, profile `sim`, seed 1, system clock
150 MHz (`--sysclk-mhz 150`). The baseline adds RMAP requests to TC-RS-HW-01 and changes the stimuli of every
simulation; these ran again with it:

| Simulation | Test cases, in their order | Result | Simulated time | Wall-clock time |
| --- | --- | --- | --- | --- |
| TC-RS-HW-01 to 06 and 10 | TC-RS-HW-01 to 06, 10 | 7 of 7 pass | 3134.6 us | 5.5 h |
| TC-RS-HW-11 to 17 | TC-RS-HW-01, 05, 11, 12, 14, 15, 16, 13, 17 | 9 of 9 pass | 5271.2 us | 4.8 h |
| Repeated run | TC-RS-HW-01 to 05, 10, 18 | 7 of 7 pass | 3229.9 us | 2.7 h |
| TC-RS-HW-19 | TC-RS-HW-01, 05, 19 | 3 of 3 pass | 5125.4 us | 9.7 h |
| TC-RS-HW-20 | TC-RS-HW-01, 05, 20 | 3 of 3 pass | 1567.4 us | 81.5 min |
| TC-RS-HW-21 | TC-RS-HW-01, 05, 21 | 3 of 3 pass | 2424.1 us | 3.5 h |
| TC-RS-HW-22 | TC-RS-HW-01, 05, 22 | 3 of 3 pass | 1691.3 us | 76.7 min |
| TC-RS-HW-23 | TC-RS-HW-01, 05, 23 | 3 of 3 pass | 2817.8 us | 5.0 h |

| Step | Simulated time | Wall-clock time | Result |
| --- | --- | --- | --- |
| TC-RS-HW-01 Link (with the baseline of the error registers) | 364.0 us | 17.0 min | Pass |
| TC-RS-HW-03 RMAP (with the check of the error registers, repeated run) | 208.6 us | 9.6 min | Pass |
| TC-RS-HW-05 Configuration | 149.6 us | 7.4 min | Pass |
| TC-RS-HW-11 SpaceFibre port | 84.5 us | 4.3 min | Pass |
| TC-RS-HW-12 Far-end link reset | 803.7 us | 44.4 min | Pass |
| TC-RS-HW-14 Memory errors | 1737.0 us | 101.6 min | Pass |
| TC-RS-HW-15 RMAP errors | 333.7 us | 16.8 min | Pass |
| TC-RS-HW-16 Space Packet errors | 743.1 us | 41.7 min | Pass |
| TC-RS-HW-13 Lane removal | 828.1 us | 45.5 min | Pass |
| TC-RS-HW-17 End of run | 135.6 us | 5.8 min | Pass |

- TC-RS-HW-12 takes the link down at the far end of the bench. The restart check records `DL_ERRORS` 0x00000020
  (`FAR_END_LINK_RESET` alone), `ML_ALIGN_TIMEOUTS` 0 and `DL_RETRIES` 0 against their bound of 1, `ML_MISALIGNED` 1,
  and on every lane `LANE_EVENTS` 0x58 and 3 receiver resets without an initialisation timeout; every other error
  register reads 0. After the images of `ocp0` and `ocp3`, which come back authenticated and equal the model, the
  traffic check finds every error register at 0.
- In TC-RS-HW-14 each of the eleven buffers of the data path of `ocr0` counts exactly one corrected error, one image of
  8 x 8 x 8 samples on `ocp0` after each injection, and `EVENTS.ECC_SEC` is set. The other single errors count as in
  spfi_compress: 2 on channels 0, 1 and 3 of `ofb0`, 1 on the read channel of the send table and on the scrubber
  channel of the receive table of `spp0`. The double errors of the row crossings of `ofb0` cost one retry in all; the
  verified write after the double error of `rmap0` ends with the status 1, and `spp0` discards the sacrificial Space
  Packet with the code 0x1B.
- After the rejoin of lane 3 in TC-RS-HW-13 `ML_MISALIGNED` 2 and one receiver reset of lane 3 are recorded, without
  a retry.
- TC-RS-HW-17 finds every error register at 0 since the baseline; every lane counts 0 receiver resets.

The results hold for v0.4.0, which pins OpenFibre, OpenRMAP, OpenSPP and OpenCompact v1.0.0: these releases have the
sources, testbenches, register headers and models of the versions above, the generated top level differs only in
comment lines, and the stimulus guard finds the requests of every simulation unchanged.

### xsim

xsim of Vivado 2025.2 with the transceiver model at both ends, profile `sim`, seed 1, reference clock 100 MHz and
system clock 150 MHz (`--refclk-mhz 100 --sysclk-mhz 150`, the clocks of the default device image), TC-RS-HW-01 to 05
in one simulation, run of 2026-10-30 with the versions of the cores that the system file of v0.2.0 pins:

| Step | Simulated time | Wall-clock time | Result |
| --- | --- | --- | --- |
| Transmitters of the far end ready | 66.6 us | | |
| Link initialised (all lanes Active at both ends) | 92.5 us | | |
| TC-RS-HW-01 Link | 16.4 us | 1.9 min | Pass |
| TC-RS-HW-02 Identification (with the status registers of the four compressors) | 95.2 us | 11.0 min | Pass |
| TC-RS-HW-03 RMAP | 11.2 us | 1.3 min | Pass |
| TC-RS-HW-04 Commands of several words | 28.2 us | 3.3 min | Pass |
| TC-RS-HW-05 Configuration | 156.9 us | 18.2 min | Pass |
| Total | 400.2 us | 42.2 min | 5 of 5 |

With the reference clock of 100 MHz the transmitters of the transceiver model are ready 1.7 us later than those of
the behavioural model at 156.25 MHz, and the link is initialised 0.7 us later. The test cases take about 5 % more
simulated time than in GHDL: the datapath latency of the behavioural model is a little shorter than that of the
transceiver model (model description of OpenFibre, section "Limits"). Recorded values: after the link-up every lane
counts 0 receiver resets and no initialisation timeout and has CDR lock. The compression test cases at the image size
of the lab run in GHDL (above).

## Limits

- The far end is an OpenFibre port like `ofb0`; the hardware test against the STAR-Ultra is the check of
  interoperability (spfi_encrypt, sim/README.md, section "Limits").
- The compressors are compared with the reference model of OpenCompact, which OpenCompact verifies against the CNES
  reference software; the simulation does not decode the compressed images.

## Known issue: the bandwidth flags of OpenFibre v0.1.4 in simulation

In simulation, `VC_BW_OVER` and `VC_BW_UNDER` of `ofb0` hold 'U' until they are cleared, and a read of them leaves the
RMAP reply on the link without end, while the link stays up (spfi_compress, sim/README.md, section "Known issue: the
bandwidth flags of OpenFibre v0.1.4 in simulation"). In the `sim` profile TC-RS-HW-01 writes both with ones before
the baseline of the error registers reads them (`clear_bw_flags` of the profile, `systest.clear_bw_flags`, once per
run).

Every test case that can be the first one of a run to read these flags calls `systest.clear_bw_flags` before it reads
them. The run against the model does not show the 'U', so a test case without this step fails only in the system
simulation. The `lab` profile reads the flags as they are: on hardware they start at 0. The hardware is not affected.
