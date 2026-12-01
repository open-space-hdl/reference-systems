# spfi_encrypt on the VCK190: Hardware Test Procedure

## 1. Purpose

This procedure tests the system spfi_encrypt on the AMD VCK190 evaluation board against a STAR-Dundee STAR-Ultra
PCIe as the far end of the SpaceFibre link. The far end reaches every register of the system with RMAP commands on
virtual channel 0, loads the keys of the four encryption channels, sends Space Packets on virtual channel 1 and
checks the encrypted chunks that come back with AES-GCM. The script
[`systems/spfi_encrypt/sw/hardware_test.py`](../../../sw/hardware_test.py) runs all test cases.

Besides the data paths, TC-RS-HW-08 checks lost Space Packets and TC-RS-HW-09 records the rate of a stream of Space
Packets; TC-RS-HW-11 to TC-RS-HW-17 provoke and check the error handling of the SpaceFibre port, the RMAP target and the
Space Packet node, the protection of their memories and of the buffers of the AES-GCM cores, and check at the end of
the run that no error register counted on its own. TC-RS-HW-10, the runtime configuration of the compressors of the
systems with OpenCompact, does not apply: spfi_encrypt has no compressor. TC-RS-HW-19 tests the pipeline reset with
which every run starts (section 8, "Pipeline reset"). TC-RS-HW-18 runs the test cases again on the same device without
the pipeline reset and without a new device image (section 8, "Repeated runs"). Section 10 lists the error registers
that the test cases check and the requirements of the cores that TC-RS-HW-08 and TC-RS-HW-11 to 17 exercise.

## 2. Material

| Item | Use |
| --- | --- |
| VCK190 evaluation board (production silicon), power supply, USB cable to the JTAG and UART port | Device under test |
| STAR-Ultra PCIe in a test computer, STAR-System installed on that computer with its Python package and the Python package of the STAR-Ultra PCIe Interface (the link control of its SpaceFibre ports) | Far end, test computer |
| Straight QSFP cable (four lanes) | QSFP1 of the VCK190 to port 1 of the STAR-Ultra |
| Build computer with AMD Vivado 2025.2 (device support and a synthesis licence for the XCVC1902), Python 3.10 or later and Git | Export (section 3), build and programming |
| The repository at v0.4.0 with its submodules on the build computer and on the test computer: exported by the Python package openspacehdl 0.3.0, or cloned from GitHub (section 3) | Sources of the build and of the test script |
| Python 3.10 or later with pytest and `pycryptodome` (installed with openspacehdl), and Git, on the test computer | Export (section 3) and test script |

## 3. Installation from the openspacehdl package

The release 0.3.0 of the Python package openspacehdl carries this repository at v0.4.0, with every core it pins, as
Git bundles with their history. On the build computer and on the test computer (Python 3.10 or later, Git on the
`PATH`), in PowerShell or cmd:

```shell
python -m venv --system-site-packages C:\osh\venv
C:\osh\venv\Scripts\python -m pip install openspacehdl==0.3.0
C:\osh\venv\Scripts\openspacehdl export --git C:\osh\src
```

pip installs the package with pytest and `pycryptodome`, which the test script needs, and their dependencies. In the
virtual environment it keeps a version that the Python of the computer already has within the range of the package,
and installs only what is missing or out of range; a message that it does not uninstall a package of the Python of
the computer is expected. `C:\osh\venv\Scripts\python -m pip check` then reports no broken requirements.

The export directory must not exist or must be empty. The export itself needs no network: it clones this repository,
Open Logic FT and every core from the bundles into directories of `C:\osh\src` next to `reference-systems`, fills the
submodules in `cores/` of `C:\osh\src\reference-systems` from them at the recorded commits and writes
`C:\osh\src\openspacehdl-lock.json`. The origin of every clone is its published repository, so that `git fetch` works
later on a computer with network access. Every command of sections 4 and 8 runs from
`C:\osh\src\reference-systems`, where `git submodule status` shows the commits of the release without a leading `-`
or `+` and `python tools/check_pins.py --offline` passes against the tags that the bundles carry. Keep the output of
`openspacehdl --version` and of `openspacehdl lock` (the pins) and the file `openspacehdl-lock.json` with the
records, outside the exported tree.

A computer without network access takes the package and its dependencies from a computer with network access, the
same version of Windows and the same version of Python: the set of files depends on the version of Python, and
`pycryptodome` is a binary for 64-bit Windows. There, `py -3.14 -m pip download openspacehdl==0.3.0 -d <dir>` (with
the version of Python of the offline computer) writes the wheels to `<dir>`. Compare the SHA-256 of
`openspacehdl-0.3.0-py3-none-any.whl` with the one on the GitHub release of the package, copy `<dir>`, and install
with `C:\osh\venv\Scripts\python -m pip install --no-index --find-links <dir> openspacehdl==0.3.0`. The export is
the same. The SHA-256 of the file:

```shell
# PowerShell
Get-FileHash <dir>\openspacehdl-0.3.0-py3-none-any.whl -Algorithm SHA256
# cmd
certutil -hashfile <dir>\openspacehdl-0.3.0-py3-none-any.whl SHA256
```

With network access, a clone of the release from GitHub serves as well, with pytest and `pycryptodome` installed in
the Python of the test computer (`python -m pip install "pytest>=9.0,<10" "pycryptodome>=3.23,<5"`):

```shell
git clone -b v0.4.0 https://github.com/open-space-hdl/reference-systems.git C:\osh\src\reference-systems
cd C:\osh\src\reference-systems
git submodule update --init
git -C cores/open-logic-ft submodule update --init 3rdParty/en_cl_fix
python tools/check_pins.py
```

`git submodule status` must then show the commits of the release without a leading `-` or `+`, and
`tools/check_pins.py` checks the pins against the tags of the published repositories.

In both trees the submodules of the cores themselves (`open-logic` and `uvvm` in `cores/<core>`) stay empty (`git
submodule status --recursive` shows them with a leading `-`): they serve the tests of the cores, and the system uses
`cores/open-logic-ft` with its submodule `en_cl_fix`. Do not run `git submodule update --init --recursive`, which
needs network access for them. The longest path below the export directory has 117 characters in the working tree
and 141 with the Git metadata: keep the export directory short, as `C:\osh\src`, and set `RS_VIVADO_OUT` for the
build as in section 4.

The test (section 8) runs from the exported tree with a Python that has pytest, `pycryptodome` and the Python package of
the far-end software: the virtual environment of the package, created with `--system-site-packages` so that it also
finds the packages of the Python of the test computer, with every command of section 8 run by
`C:\osh\venv\Scripts\python`. With openspacehdl installed into the Python of the test computer itself, that Python has
pytest and `pycryptodome` as dependencies of the package: pip replaces a version of either outside the ranges of the
package in that Python, which other programs of the computer may notice. With a clone, the Python into which they were
installed runs the test. `--check-environment` (section 8) shows in every case whether the Python has every item.

`C:\osh\venv\Scripts\openspacehdl serve` serves the website, the Composer and the documentation of every core at the
pinned versions on `http://127.0.0.1:8765/`, without network access; the test does not need it.

## 4. Build

The transceiver reference clock has two sources on the board, and the device image fixes the pins it takes the clock
from and its frequency. Confirm the reference clock on the board first (section 5, step 2), then build the image of
that option only, from the root of the repository:

```shell
# Option A: oscillator Si570 U205 at 100.000 MHz, its frequency after power-up (default)
vivado -mode batch -source systems/spfi_encrypt/targets/vck190/tcl/build.tcl
# Option B: oscillator Si570 U205 set to 156.250 MHz
vivado -mode batch -source systems/spfi_encrypt/targets/vck190/tcl/build.tcl -tclargs all si570 156.25
# Option C: clock generator 8A34001, output Q1 at 156.25 MHz
vivado -mode batch -source systems/spfi_encrypt/targets/vck190/tcl/build.tcl -tclargs all 8a34001
```

The elaboration alone takes about 6 GB of memory.

The script sets `XILINX_LOCAL_USER_DATA=no` for the runs that `launch_runs` starts at the same time (AMD AR 63253): on a
fresh installation of Vivado, one of the runs can otherwise fail at start-up with Common 17-1257 ("Failed to create
directory") and "tclapp::load_apps failed".

The script creates the project with the sources of the compile order that the Composer exported
(`systems/spfi_encrypt/hdl/`), the transceiver wizard instance of OpenFibre (`ofb_gtw`), the CIPS block design, the
board top level and the constraints, and runs synthesis, implementation and the device image. The pins of the reference
clock come from `constr/spfi_encrypt_vck190_refclk_si570.xdc` or `constr/spfi_encrypt_vck190_refclk_8a34001.xdc`. The
frequency sets the transceiver wizard instance and the clock `gt_refclk`, whose constraint the script writes into the
project directory (`spfi_encrypt_vck190_refclk_clock.xdc`); the line rate (6.25 Gbit/s) and the lane clock (156.25 MHz)
are the same for every option. `-tclargs rtl` (or, for example, `-tclargs rtl si570 156.25`) only creates the project
and elaborates the design, a check of the sources in about ten minutes; it writes `results/invalid_constraints.xdc` of
the elaborated design, so that a constraint that does not apply shows up before a synthesis, and
`results/build_info.txt`. In this step the transceiver wizard instance is a black box, so its clocks and constraints are
missing: the critical warning Constraints 18-5119 (`ofb_gtw_gt_quad_base_0`) and the warning Vivado 12-1008 (no clock at
the net `pa0_LaneClk_s`) are expected there, and `invalid_constraints.xdc` lists the location of the GTY quad and the
two maximum delays between the lane clock and `Clk_sys`. `Rst` of the system has no false path of its own: every block
that receives it releases it through `olo_base_reset_gen`, whose scoped constraints cut the paths into its
synchronisers.

On Windows the project path must not be longer than about 40 characters: the device image step compiles the platform
loader firmware in a deep directory below the project, and with a longer path `write_device_image` fails ("opening
dependency file ... No such file or directory"). Set the environment variable `RS_VIVADO_OUT` to a short directory
inside a working directory (for example `C:/git/rs`) before starting Vivado; without it the project is
`vivado_out/spfi_encrypt_vck190` in the repository.

The script writes the results to `results/` in the project directory:

| File | Content | Expected |
| --- | --- | --- |
| `spfi_encrypt_vck190_top.pdi` | Device image | Present |
| `timing_summary.rpt` | Timing of all clocks | The clock summary lists `clk_pl_0` (150 MHz), `gt_refclk` and the lane clock `ch0_txoutclk` (156.25 MHz); check_timing finds no register without a clock (`no_clock` 0); WNS and WHS at least 0 ns; no pulse width violation |
| `utilization.rpt`, `utilization_hierarchical.rpt` | Resources of the device and per block | LUT, register, block RAM and URAM count of the system and of its blocks |
| `methodology.rpt`, `drc.rpt` | Methodology and design rule checks | No critical item about clock domain crossings or the transceivers, apart from the two TIMING-54 below |
| `invalid_constraints.xdc` | The constraints that do not apply to the implemented design (`write_xdc -constraints invalid`) | Empty apart from the header |
| `build_info.txt` | Step, Vivado version, part, the reference clock with its frequency, the period of `gt_refclk` and the pins of `GtRefClk_P` and `GtRefClk_N` in the design, commits of the repository and of its submodules | The option confirmed in section 5 (`si570`: AB11, AB10; `8a34001`: AD11, AD10; period 10.000 ns at 100 MHz, 6.400 ns at 156.25 MHz); the commits of the release, as `git submodule status` shows them in the exported or cloned tree |

The implementation run stops before `opt_design` when a constraint did not apply (`tools/vivado/check_constraints.tcl`):
an object query of a constraint that matched nothing (Vivado 12-180, 12-507, 12-508, 12-584, 12-1008, 12-4739) or the
constraint file of a module that is not in the netlist (Designutils 20-1280). The messages of `link_design` above the
stop name the constraint. Synthesis always runs from scratch, without the netlist of an earlier run
(`AUTO_INCREMENTAL_CHECKPOINT` off). In a build whose CIPS was changed in the open project, the constraint file of the
CIPS was not read and the clock `clk_pl_0` was missing; the incremental synthesis after the change, which reused the
earlier netlist, is the likely cause. Change the system clock in the Composer file and in `tcl/build.tcl`
(`clk_sys_mhz`) and run the script again, not in the CIPS of the open project.

Expected messages: TIMING-9 and LUTAR-1 in the transceiver wizard and at the reset generators, and two TIMING-54
(critical warning) for the clock pair maximum delays of the system constraints (`set_max_delay -datapath_only` from the
lane clock to `Clk_sys` and back, `hdl/spfi_encrypt.xdc`). The system constraints are read scoped to the system entity,
and Vivado reports every exception between two clocks in a scoped file, because the exception applies to all paths
between the clocks, also outside the scope. Here that is intended: the lane clock exists only inside the system, so
every path between the two clocks is a crossing of the system.

## 5. Board set-up

1. Boot mode switch SW1 to JTAG (VCK190 Evaluation Board User Guide UG1366 v1.1).
2. Reference clock, before the build (section 4): the transceivers need the frequency of the device image at its pins.
   Use one of three options and build only the image of that option. Option A needs no setting: the Si570 runs at
   100.000 MHz after every power-up (UG1366, section "Programmable FMCP MGT SI570 Clock with Buffer"). Options B and C
   need the clock set in the System Controller of the board, with its board user interface (Board Evaluation and
   Management Tool) or its command line, over the USB-UART connector J207 (UG1366, section "System Controller"):

   | Item | Option A (default image) | Option B (image `si570 156.25`) | Option C (image `8a34001`) |
   | --- | --- | --- | --- |
   | Source | Programmable oscillator Si570 (U205, USER_SI570_1) through the clock buffer SI53340 (U206), output Q0 (UG1366, section "Programmable FMCP MGT SI570 Clock with Buffer") | As option A | Clock generator 8A34001 (U219), output Q1 (UG1366, section "GTY200: QSFP1") |
   | Pins of the device | GTY_REFCLK0 of GTY quad 201: AB11, AB10; the transceivers of quad 200 use this reference clock of the adjacent quad | As option A | MGTREFCLK1 of GTY quad 200: AD11, AD10 |
   | Frequency | 100.000 MHz | 156.250 MHz | 156.25 MHz |
   | Setting | Header J306 off (default: the clock buffer passes the Si570); no setting of the Si570. If the Si570 was set to another frequency since the board was switched on, switch the board off and on again | Header J306 off; set the Si570 to 156.250 MHz after every power-up | The 8A34001 is programmed with configuration files, not with a frequency value, and the frequency of Q1 is not documented: load a configuration whose output Q1 runs at 156.25 MHz |
   | Read-back | Optional: read the frequency of the Si570 back in the System Controller and record it | Read the frequency of the Si570 back in the System Controller and record it | Read the setting of the 8A34001 back in the System Controller and record what it gives for Q1; if Q1 cannot be confirmed at 156.25 MHz, use option A |

   A power cycle sets the Si570 back to 100.000 MHz: with option B, set it to 156.250 MHz again before the device is
   programmed. After every change of the reference clock, program the device again (step 4).
3. Connect QSFP1 of the VCK190 to port 1 of the STAR-Ultra. Lane i of the system must reach lane i of the far end;
   the system detects inverted receive polarity per lane itself.
4. Program the device image of the option (Vivado Hardware Manager); `results/build_info.txt` names its reference
   clock and frequency. LED 0 blinks (about 0.9 s on, 0.9 s off) and LED 1 is on.

## 6. Far-end configuration

| Parameter | Value |
| --- | --- |
| Port | Port 1 of the STAR-Ultra, four lanes |
| Line rate | 6.25 Gbit/s per lane, 8B/10B |
| Data scrambling | On. Scrambling is set per direction: each end announces in INIT3 whether it scrambles the data it sends, and the receiver of the other end follows (ECSS-E-ST-50-11C 5.7.6.2). The system scrambles what it sends: DL_CTRL bit 8 (`DATA_SCRAMBLED`) of `ofb0` is this near-end capability, reset value 1; the setting of the STAR-Ultra decides the other direction |
| Link start | Auto-start. The system starts the link after a reset (`LaneStart_g` of `ofb0` is true in the Composer file) |
| Channel 0 | Virtual channel 0 of port 1 through the routing switch of the STAR-Ultra: path address 3 is the port of the routing switch that leads to port 1, path address 1 the port that leads back to channel 0 |
| Channel 1 | Virtual channel 1 of port 1 |

The script sends RMAP commands on channel 0 with the path address 3 in front of the packet and the Reply Address 1;
the routing switch of the STAR-Ultra sends the command out of its port 3 to port 1, the system replies with the
address 1 and the routing switch delivers the reply through its port 1 on channel 0. Space Packets go on
channel 1 directly, without a path address.

## 7. System configuration

The script uses the reset values of the system and writes only what the tests need. It takes the register windows,
the encryption channels with their output APIDs and key slots, the chunk size and the buffer sizes from the Composer
file of the system, and the register maps from the headers of the cores:

| Item | Value |
| --- | --- |
| RMAP target `rmap0` | Logical address 0xFE, key 0x00, the whole register map accessible (reset values) |
| Initiator logical address | 0xFE |
| Register windows (`SPFI_ENCRYPT_<BANK>_BASE`) | `spp0` 0x0000_0000, `ocr0` 0x0001_0000, `edac0` 0x0002_0000, `ocr1` to `ocr3` 0x0003_0000 to 0x0005_0000, `rmap0` 0x0006_0000, `ofb0` 0x0007_0000 |
| Input APIDs | 0x010 + i for encryption channel i: the receive APID table of `spp0` routes APID 0x010 + i to receive port i; every other APID keeps the reset path to receive port 0. TC-RS-HW-08 adds the continuity check of the Packet Sequence Count (`RX_TABLE_ENTRY.CHECK`) for its own Space Packets |
| Keys | One 256-bit key per AES-GCM core in slot 0, the slot its framer uses, with generated IVs: fixed field and first invocation counter per channel; keys and IV values are derived from the seed of the script |
| Test slot | Slot 1 of `ocr0`, which its framer does not use, holds a further key and IV values for the commands of several words |
| Output | Space Packets with APID i (encryption channel i) to destination 0 (Target Logical Address 0xFE), CPTP on virtual channel 1 |

## 8. Tests

The test cases run as pytest tests (`sw/hwtest/test_spfi_encrypt.py`, plugin `sw/refsys/hwplugin.py`). Run them on the
test computer from the root of the repository (the register maps come from the headers of the cores in `cores/`),
with the Python of section 3 (`C:\osh\venv\Scripts\python` in place of `python` for the virtual environment):

```shell
python systems/spfi_encrypt/sw/hardware_test.py --check-environment
python -B -m pytest systems/spfi_encrypt/sw/hwtest --target model --results <directory>
python -B -m pytest systems/spfi_encrypt/sw/hwtest --target device --device <STAR-Ultra> --results <directory>
```

- The test computer needs the repository with the submodules of the cores (section 3), Python 3.10 or later with
  pytest and `pycryptodome` (installed with the Python package openspacehdl), Git, and STAR-System with its Python
  package and the Python package of the STAR-Ultra PCIe Interface.
- `--check-environment` checks the test computer for a run against the board: Python, pytest, `pycryptodome` and the
  Python packages of STAR-System and of the STAR-Ultra PCIe Interface with its library (the far-end software), one
  line per item. It ends with exit code 1 when an item is missing (`FAIL`). With
  everything installed it prints:

  ```text
  OK   Python: <version>
  OK   pytest: <version>
  OK   pycryptodome: <version>
  OK   Python package of the far-end software: found
  ```

  `--check-environment --target model` checks what a run against the model needs: the same lines without the
  last one, and `SKIP Python package of the far-end software: not needed for --target model`.
- `--target model` runs the test cases against the software model of the system, `--target device` against the
  board through the STAR-Ultra (`<STAR-Ultra>`: its name in STAR-System).
- `--results` names a directory outside the repository. Every run writes a new directory into it with its records
  (section 9). `-B` keeps Python from writing bytecode into the repository; the run records the state of the working
  tree at its start and at its end and warns without `-B`.
- `--far-end-port` (1 or 2, default 1) names the SpaceFibre port of the STAR-Ultra that is cabled to the board.
- `--image <device image>` names the device image (`.pdi`) that was programmed into the board, with the
  `build_info.txt` of its build next to it (`results/` of the build). The run records the name and SHA-256 of the
  image and the build information, and the report shows them. A run without `--image` says that its device image is
  not identified.
- Before the first test case, the run reads channels 0 and 1 until no packet arrives within 0.5 s, and notes in its
  log how many packets of an earlier run it discarded per channel. A run that stopped early, for example in
  TC-RS-HW-06, leaves chunks and late replies on the channels, which the next run would otherwise take for its own.
- The console shows every step, every checked value with its expected value and the Space Packets of every exchange
  as it happens, and one line per test case at the end.
- After a failure the run goes on. Before the next test case it recovers the system:
  1. it reads both channels until they are quiet;
  2. it checks that the RMAP target answers and the link is initialised with all lanes. If not, the STAR-Ultra resets
     the link once and the check runs again; a system that fails it again stops the run;
  3. it records and clears the error registers;
  4. it makes a pipeline reset;
  5. when TC-RS-HW-05 has passed, it configures the system again as TC-RS-HW-05 does, with every key loaded again at
     a counter above every counter used.

  A test case whose prerequisites did not pass is not run, with the reason. The report lists the steps of every
  recovery. `--stop-at-first-failure` stops at the first failure instead and reports the rest as not run.
- `--profile` (default `lab`: 40 Space Packets in TC-RS-HW-06, 384 Space Packets per channel in TC-RS-HW-09) sets the
  size of the run, `--seed` (default 1) the keys and the packets. `--tc TC-RS-HW-nn` runs one test case and the test
  cases it builds on. TC-RS-HW-09 also records the measured rate.
- The [system testbench](../../../sim/README.md) runs the same test cases in simulation with the profile `sim`.
- `hardware_test.py --device` and `--model`, the commands of earlier releases, run the same pytest tests.
- Every run starts with the pipeline reset (section "Pipeline reset"): TC-RS-HW-01 writes the key to `prst0.CTRL`
  after the check of the link, waits for the end of the reset and records `prst0.STATUS.COUNT`. `--no-pipeline-reset`
  skips it, for diagnosis only; the report of such a run says so.

The key registers are write-only. TC-RS-HW-04 and TC-RS-HW-05 check the IV values through the slot query;
TC-RS-HW-06 checks the keys, since every chunk must authenticate and decrypt with the key of its channel.

No test case needs an operator. In TC-RS-HW-12 the STAR-Ultra resets the link of its SpaceFibre port by itself
while no traffic is in flight: the script holds the port in link reset for 0.1 s through the STAR-Ultra PCIe
Interface library, releases it, waits until the link of the port is ready again with its lanes and records what the
port showed, then waits until the RMAP target answers again. The script runs the test cases in the order of the
table: TC-RS-HW-13, which takes a lane out of the link, runs last before TC-RS-HW-17, so that a stop in it does not
cost the results of the other test cases.

TC-RS-HW-08 has another meaning than in the systems with OpenCompact, where a lost Space Packet ends the image it
belongs to with an error: the framer of an encryption channel takes no loss indicator (`ocr_framer` has no user input),
so every Space Packet is a message of its own. The test case checks that the Space Packet node detects and counts every
gap in the Packet Sequence Counts of an input APID and that the channels encrypt every Space Packet that arrives, with
no gap in their invocation counters.

TC-RS-HW-12, 13 and 16 send one Space Packet of 4097 bytes per channel, two chunks each (a round of Space Packets),
after the event they provoke, TC-RS-HW-14 three rounds. Before a test case that provokes errors clears the error
registers, it checks that only the registers it targets moved: every other error register of every block must still
read 0.

A full start of the link moves some error registers of `ofb0` by design, so TC-RS-HW-12 checks the error registers
twice: right after the link is back, before any Space Packet (restart check), and after its Space Packets (traffic
check). The restart check accepts the effects of one start and nothing else:

| Register of `ofb0` | Accepted at the restart check | Reason |
| --- | --- | --- |
| `DL_ERRORS.FAR_END_LINK_RESET` | 1 (required) | The far end reset the link (DL-LR-03) |
| `ML_ALIGN_TIMEOUTS` | 0 or 1 | The lanes reach Active at different times, so the alignment watchdog of OpenFibre can expire once during the start and restart the lanes, which then start together and align (OpenFibre user guide, section 10) |
| `DL_RETRIES` | 0 or 1 | That restart cuts the words in flight once; after the NACK of the far end the port sends the frames that the far end lost again, with one retry (ECSS-E-ST-50-11C 5.7.7) |
| `DL_ERRORS.CRC16`, `CRC8`, `FRAME`, `SEQUENCE` with `DL_CRC16_COUNT`, `DL_CRC8_COUNT`, `DL_FRAME_COUNT`, `DL_SEQ_COUNT` | Any value | The receiver of the port counts every frame and control word that the restart cut, and those that arrive with the sequence number from before its NACK until the far end sends the lost frames again: a number set by the words in flight (ECSS-E-ST-50-11C 5.7.6, 5.7.7) |
| `ML_MISALIGNED` | Any value | The misaligned conditions while the lanes join and realign |
| Per lane `LANE_EVENTS`, `LANE_TIMEOUT_COUNT` (receiver resets and initialisation timeouts), `LANE_STATUS.RXERR_COUNT` | Any value | While the far end holds its link in reset, the lanes time out and restart their receivers at every initialisation attempt, so the counts follow the time of the hold |

Every other error register of every block must read 0 (`DL_ERRORS.PROTOCOL` included). The values are recorded and
cleared; this is the baseline of the traffic check, in which `RXERR_COUNT` of every lane, which no write clears, keeps
the value read. After the Space Packets every error register must read 0 against it, `RXERR_COUNT` at most that value:
an expiry of the watchdog, a retry, an error of the Data Link layer or an event or receiver reset of a lane during the
traffic fails the test case. TC-RS-HW-18 runs TC-RS-HW-12 again, with the same checks for its own start.

The link start after power-up or after a new device image can show the same effects. TC-RS-HW-01 records them before
its baseline clears them, without a pass criterion, since the test does not control how many starts the link made
before the run; TC-RS-HW-17 then accounts for every error since the last clear. The rejoin of a lane in TC-RS-HW-13
may cost a retry with a sequence error (OpenFibre user guide, section 10).

The script reads the base address and the identification of every register bank and the channels of the ECC
monitor `edac0` from `systems/spfi_encrypt/hdl/spfi_encrypt_regs.h`, which the Composer exports with the top level
(`SPFI_ENCRYPT_<BANK>_BASE`, `SPFI_ENCRYPT_<BANK>_ID`, `SPFI_ENCRYPT_EDAC0_CH_<MEMORY>`), and the register offsets
and fields from the headers of the cores (`cores/<core>/sw/<prefix>_regs.h`).

| Test | Steps | Pass criterion |
| --- | --- | --- |
| TC-RS-HW-01 Link | Read `ID`, `DL_STATUS`, and `LANE_STATUS` and `LANE_TIMEOUT_COUNT` of every lane of `ofb0`. The script prints for every lane, as a `RECORD` line that is no pass criterion, the completed receiver resets (`LANE_TIMEOUT_COUNT.RX_RESETS`), the initialisation timeouts (`LANE_TIMEOUT_COUNT.COUNT`) and `LANE_STATUS` bits 24 to 27 (RXRESETDONE, receiver reset in progress, CDR lock, receiver electrical idle). Then the pipeline reset (section "Pipeline reset") and the baseline of the error registers of every block (section 10): read, the registers that hold a value printed as a `RECORD` line, cleared and read again | `ID` = `SPFI_ENCRYPT_OFB0_ID`, link initialised (`DL_STATUS.LINK_STATE` = 3), all lanes of `ofb0` (`NumLanes_g` in the Composer file) active (`LANE_STATUS.STATE` = 7); the pipeline reset as in section "Pipeline reset"; after the clear every error register reads 0, `RXERR_COUNT` of every lane at most its first value |
| TC-RS-HW-02 Identification | Read the identification register of every register window and `STATUS` of `prst0` | `ID` of every register bank with an identification (`spp0`, `ocr0` to `ocr3`, `rmap0`, `ofb0`, `prst0`) = its `SPFI_ENCRYPT_<BANK>_ID`; `INFO` of `edac0` 0x00001008 (8 channels, 16-bit counters); `prst0.STATUS.BUSY` 0 and `COUNT` the value that TC-RS-HW-01 recorded (in a run without its pipeline reset `COUNT` is recorded) |
| TC-RS-HW-03 RMAP | Verified writes of `IRQ_ENA` of `edac0` and read back; a read with a wrong key; then the error registers | Every value reads back; the wrong key gives the status "invalid key" (3); `rmap0` counts it (`TGT_CNT_ERR2.KEY` 1, `EVENTS.TGT_ERROR`) and no other error register moved; cleared |
| TC-RS-HW-04 Commands of several words | Read `ID`, `GENERICS`, `GENERICS2` and `RELEASE_BYTES` of `ocr0` with one command of 16 bytes and with single reads; load the test slot with the key in one write of 32 bytes and `IV_FIXED`, `IV_COUNT_LO` and `IV_COUNT_HI` in one write of 12 bytes, then `KEY_LOAD`; select the slot in `SLOT_QUERY` and read `SLOT_STATUS` to `SLOT_COUNT_HI` with one command of 16 bytes and with single reads | Both reads of 16 bytes give the words of the single reads; the slot is valid with generated IVs (`SLOT_STATUS` 0x3) and holds the written fixed field and invocation counter |
| TC-RS-HW-05 Configuration | Receive APID table of `spp0` (APID 0x010 + i to port i); the send APID table entry of every output APID read (`TX_TABLE_APID`, `TX_TABLE_ENTRY`); slot 0 of every AES-GCM core loaded as in TC-RS-HW-04 with the key and IV values of its channel and queried; counters cleared | Table entries read back, no table overrun; no double error in a send table entry, whose `COUNT` is recorded as the Packet Sequence Count from which the Space Packets of the APID continue in this run; `STATUS.BUSY` of every core returns to 0; every slot is valid with generated IVs and holds the fixed field and invocation counter of its channel |
| TC-RS-HW-06 Encryption | Space Packets on the four input APIDs: first 1 byte, one byte less than, equal to and one byte more than a chunk of 4096 bytes, and 8186 bytes (a Space Packet of 8192 bytes, the size of the receive buffer of `spp0`), then random lengths | Every input packet comes back as ceil(n / 4096) Space Packets with the APID of its channel and consecutive sequence counts from the count that TC-RS-HW-05 read; every chunk authenticates and decrypts with the key of its channel, carries the fixed field of its channel, the first invocation counter is the loaded one, the invocation counters have no gap, and the decrypted chunks give the input packets |
| TC-RS-HW-07 Counters | Read the packet counters of `spp0`, the encryption and error counters of the AES-GCM cores and the counters of `edac0` | Received and sent packets and encryptions match TC-RS-HW-06; every error counter and the ECC counters of every channel of `edac0` (`SPFI_ENCRYPT_EDAC0_CH_FRM0_ECC_0` to `FRM3_ECC_1`) are 0 |
| TC-RS-HW-08 Lost Space Packets | Counters cleared; the receive APID table entries of the input APIDs written with the continuity check (`VALID` 0); per channel eight Space Packets of random lengths of 1 to 8186 bytes, of which the script leaves out the 2nd, the 5th and the 6th and skips their sequence counts; afterwards the entries written again without the continuity check, as TC-RS-HW-05 writes them | The 3rd and the 7th Space Packet of every channel carry the Data Loss Indicator; every Space Packet that arrives comes back as its chunks with the APID of its channel, authenticated and decrypted with the key of its channel; the sequence counts of the output APIDs and the invocation counters have no gap (a lost Space Packet uses none). `RX_PACKETS` 20, `RX_LOSS` 8 (one per gap), the encryptions and the sent Space Packets equal the chunks, no error counted |
| TC-RS-HW-09 Sustained rate | Counters cleared, then 384 Space Packets of 8186 bytes per channel (the longest that the receive buffer of `spp0` holds), the four channels interleaved Space Packet by Space Packet, all at once, as fast as the test equipment sends | Every Space Packet comes back as its two chunks, authenticated and decrypted with the key of its channel; no loss, the counters match. The rate is recorded: the link packets are built before the transfer, which alone is timed, from the submission of its first operation to the arrival of its last packet; the received packets are converted and checked after it. The record gives the rate of the packet data and of the link packets in both directions. The four lanes carry at most 20 Gbit/s of data in each direction (6.25 Gbit/s per lane, 8B/10B); the rate recorded is that of the test equipment, the host and the system together and has no pass criterion |
| TC-RS-HW-10 Runtime configuration | Does not apply: the test case of the systems with OpenCompact checks the runtime configuration of their compressors, and spfi_encrypt has none. The AES-GCM cores take their key slots at run time; TC-RS-HW-04, 05, 19, 22 and 23 load them | None |
| TC-RS-HW-11 SpaceFibre port | Write and read back `IRQ_MASK` (its documented fields), `DL_BC_INTERVAL`, `VC_IDLE_LIMIT`, `ECC_SELECT` and `LANE_INIT_TIMEOUT` of `ofb0`, each with a random value, its complement and all ones in its writable bits (`LANE_INIT_TIMEOUT` with bit 23 set, so that a lane never waits shorter than after the reset), then its value of the reset; `VC_CFG.VN` of both virtual channels with a random number, then its value of the reset | Every register reads its value of the reset before and every value written after; `VN` of VC 1 reads back, `VN` of VC 0 reads 0; every register restored |
| TC-RS-HW-12 Far-end link reset | Link reset of port 1 by the STAR-Ultra itself (held for 0.1 s, then released), no traffic in flight; what the port showed is recorded. The script waits until RMAP answers again, reads `DL_ERRORS`, `DL_STATUS`, `ML_STATUS` and every lane, then every error register (restart check), records and clears them; then one Space Packet of 4097 bytes per channel and every error register again (traffic check) | The link of port 1 not ready while it is held in reset; link initialised with all lanes. Restart check (table above): `DL_ERRORS.FAR_END_LINK_RESET` 1, and besides it only the causes of a retry (`CRC16`, `CRC8`, `FRAME`, `SEQUENCE`); `ML_ALIGN_TIMEOUTS` 0 or 1, `DL_RETRIES` 0 or 1; the counters of the causes, `ML_MISALIGNED` and the registers of the lanes (events, timeouts and receiver resets, `RXERR_COUNT`) any value; no other error register moved; recorded, cleared. Every Space Packet comes back as its chunks, the counters match. Traffic check: every error register 0 since the restart check, `RXERR_COUNT` of every lane at most its value there; recorded, cleared |
| TC-RS-HW-14 Memory errors | `ECC_INJECT` of `ofb0`, `rmap0`, `spp0` and `ocr0` (section 10): first a single error into each of the eleven buffers of the data path of `ocr0` (targets 0 to 10), one after the other, each followed by a Space Packet of 16 bytes on channel 0 (one chunk); then single errors into `ofb0` channels 0 to 3 and 6 to 8, `rmap0` channels 0 to 2, the receive data buffer, descriptor and table and the send data buffer and descriptor of channel 0 and the send table of `spp0`, then one Space Packet per channel and the receive APID table entries of the input APIDs written again as in TC-RS-HW-05 (the input APIDs have no continuity check, so no Space Packet writes the receive table, and these writes take its error); double errors into `ofb0` channels 6 and 7, each followed by one Space Packet per channel; a double error into the write buffer of `rmap0`, followed by a verified write of `WIN_BASE` of window 3; a double error into the receive descriptor of `spp0`, followed by a Space Packet of APID 0x021 | Every Space Packet comes back as its chunks, the counters match. Single errors: every monitor channel counts its error, `SEC` exactly 1 on `ofb0` channels 2, 6, 7 and 8, `rmap0` channels 0 to 2 and `spp0` monitor channels 0, 1, 4 and 5, 1 or 2 on `ofb0` channels 0 and 3 (one buffer per virtual channel), at least 1 on `ofb0` channel 1 (retry buffer with its scrubber) and on the read or scrubber channel of each table of `spp0`; `ocr0` counts exactly one corrected error on each of its channels 0 to 10 (`ECC_SELECT`, `ECC_COUNT`) and sets `EVENTS.ECC_SEC`; no uncorrectable error. Double errors: `DED` 1 on `ofb0` channels 6 and 7 with the link up; the verified write ends with the status 1 (`TGT_CNT_ERR1.GENERAL` 1, `DED` 1 on `rmap0` channel 0); the Space Packet is discarded with the code 0x1B (`ERR_RX6.BUFFER` 1, `DED` 1 on monitor channel 5). The retries and the error counters of the data link layer are recorded; no other error register moved; cleared |
| TC-RS-HW-15 RMAP errors | Commands built byte by byte (`sw/refsys/rmaptest.py`): target logical address 0x55; wrong key on a write; both; command code 0110; data CRC error of a verified and of a non-verified write; early EOP and too much data of a verified write; a verified write of 260 bytes; a read-modify-write of 3 bytes; Extended Address 1. Without a reply: header CRC error, a header that ends early, a reply packet, a reserved packet type, a CPTP packet on virtual channel 0. Executed: a non-verified write, a write without a reply, single-address write and read of two words, write and read of no data, a read-modify-write of `IRQ_ENA` of `edac0`, reads with a Reply Address field of 8 and 12 bytes. A write at 0x90000, after the last register window. Windows: window 3 opened for `rmap0`, window 0 restricted to verified writes, then to no writes, restored through window 3, window 3 closed | The statuses 12, 3 (register unchanged), 12, 2, 4 (unchanged), 5 and 6 (unchanged), 9 (unchanged), 11, 10 and 4 (data written); no reply to the discarded packets; the executed commands as specified; the write at 0x90000 gives the status 1 (the decoder has 9 ports and answers the port indices 9 to 15 with an error response, `TGT_CNT_ERR1.GENERAL`); the non-verified and then the verified write outside window 3 refused with 10, window 0 restored. `TGT_LAST` shows every command with its status, instruction, transaction identifier and address, unchanged by the discarded packets; the counters of `rmap0` equal the sum of the cases, no other error register moved; cleared |
| TC-RS-HW-16 Space Packet errors | Space Packets on virtual channel 1 that `spp0` discards (`sw/refsys/spptest.py`): Protocol Identifier 3, reserved byte 0x5A, a Space Packet of 6 bytes, version 1, a Packet Data Length that does not match, a Space Packet of 8193 bytes, the idle APID 0x7FF, APID 0x030 with its table entry disabled, Sequence Flags '01'. Then one Space Packet per channel with: the input APID of channel 0 with the continuity check from `LAST` 16382 and its output APID at the count 16383, a skipped count on the input APID of channel 3, which has no continuity check, `CONFIG.ROUND_ROBIN` 1. Tables and `CONFIG` restored as TC-RS-HW-05 writes them | Each discard: `LAST_ERROR` with its code (0x11, 0x12, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1A), port and APID, its counter in `ERR_RX1` to `ERR_RX6`; `RX_PACKETS` 0 and no encryption. Every Space Packet comes back as its chunks: the sequence counts wrap from 16383 to 0, the input one without the Data Loss Indicator (`RX_LOSS` 0); no other error register moved; cleared |
| TC-RS-HW-19 Pipeline reset at rest | One Space Packet of 4097 bytes per channel. Left in the processing path: the receive APID table entry of APID 0x030 (enabled, port 1, continuity check), the count 0x123 in the send APID table entry of APID 0x031, `CONFIG.ROUND_ROBIN` 1 of `spp0`, the loaded key slots. Left outside it: `WIN_CTRL` (disabled), `WIN_BASE` and `WIN_LAST` of window 3 of `rmap0`, `IRQ_ENA` of `edac0` 1, `DL_BC_INTERVAL` of `ofb0` 0x123; the lanes, `TGT_CNT_OK` of `rmap0` and the error registers of `ofb0`, `rmap0` and `edac0` read. Writes that `prst0` ignores: another value at `CTRL`, the two low bytes of the key at `CTRL` (byte enables 0011), the key at `STATUS`. Channel 1 read for 0.5 s and every key slot queried; the pipeline reset and the checks, a second pipeline reset and the checks again. Window 3, `IRQ_ENA` and `DL_BC_INTERVAL` restored; the receive APID table written again, every key loaded again with the counter after its last chunk, the counters cleared; one Space Packet of 4097 bytes per channel | Before: `RX_PACKETS` and `TX_PACKETS` of `spp0` above 0; no packet on channel 1, and the query of every slot reads the counter after the last chunk received. Each ignored write is answered with the status 0; `COUNT` and the table entry stay. After each reset: `COUNT` one more than before; both table entries hold the path defaults (enabled, port or destination 0, count 0), so does the send APID table entry of every output APID; `CONFIG`, `MAX_LENGTH` and the generics registers of `spp0` their values of the reset, `RX_PACKETS`, `TX_PACKETS` and `RX_LOSS` 0; every key slot erased (the query reads 0), `ENCRYPTIONS` and every error counter of every AES-GCM core 0; every error register of `spp0` reads 0. Outside: window 3, `IRQ_ENA` and `DL_BC_INTERVAL` as written, the link initialised with every lane active and the lanes as before, the counters of `TGT_CNT_OK` not below their values before, every error register of `ofb0`, `rmap0` and `edac0` as before. Afterwards every Space Packet comes back as chunks with Packet Sequence Counts from 0, authenticated and decrypted with the key of its channel; the first invocation counter of every channel is the one loaded after the reset, above every counter used before it |
| TC-RS-HW-22 Pipeline reset during traffic | The Packet Sequence Counts of the output APIDs read; of the Space Packets of TC-RS-HW-06 (the channels in turn) the far end sends the first k, k from the seed and recorded, every key slot is queried and the pipeline reset follows at once, while the channels encrypt; the far end then sends nothing and reads channel 1 until it is quiet; `DL_STATUS`, `ML_STATUS`, the lanes and the counters of `spp0` read; a second pipeline reset; the configuration of TC-RS-HW-05 with every key loaded again at its bound, and one Space Packet of 4097 bytes per channel | Per output APID every Space Packet that came back is the next chunk of the packets sent, the last one possibly cut by the reset (recorded), none after it; the query of every slot at most its bound; RMAP answers, the link is initialised with every lane active; the counters of `spp0` are recorded (Space Packets in flight at the command are dropped or go to receive port 0). After the second reset the reset values as in TC-RS-HW-19; afterwards every Space Packet comes back as chunks with Packet Sequence Counts from 0, the first invocation counter of every channel its bound, above every counter before the first reset, and every error register of `ofb0`, `rmap0` and `edac0` holds its value from before the traffic |
| TC-RS-HW-23 Fresh after the pipeline reset | Channel 1 read for 0.5 s and every key slot queried; the pipeline reset, then TC-RS-HW-02 to 07 again as a run that starts from the reset values, its keys loaded at the counters after the last chunks before the reset | As after a new device image: every output APID starts at the Packet Sequence Count 0 and every test case passes; the records carry the name TC-RS-HW-23 and that of their test case |
| TC-RS-HW-13 Lane removal | With the link idle, `LANE_CTRL.TX_EN` and `RX_EN` of lane 3 of `ofb0` cleared; one Space Packet per channel; both set again; one Space Packet per channel | `ML_STATUS` with lanes 0 to 2 sending and receiving, aligned, lane 3 not Active; the Space Packets come back as their chunks; lane 3 Active again and `ML_STATUS` with all lanes; the Space Packets come back as their chunks; `ML_MISALIGNED`, `DL_RETRIES` with `DL_ERRORS.SEQUENCE` and `DL_SEQ_COUNT`, and the registers of lane 3 are recorded, no other error register moved; cleared |
| TC-RS-HW-17 End of run | Read every error register of every block (section 10) and every lane | Every error register reads 0 since the baseline of TC-RS-HW-01, `RXERR_COUNT` of every lane at most its baseline; the values, the lanes and the rate of TC-RS-HW-09 are recorded |
| TC-RS-HW-18 Repeated run | The test cases of this run before TC-RS-HW-18 run again on the same device, without the pipeline reset of TC-RS-HW-01 and without a new device image, as a second run of the script (`sw/refsys/systest.py`, `repeat_run`) | Every test case passes again; the records of the second run carry the name TC-RS-HW-18 and that of their test case |

### Repeated runs

Every run starts with the pipeline reset, which returns the processing path to its reset state. TC-RS-HW-18 runs the
test cases of the run again on the same device without it and without a new device image, as a second run of the
script does, and every one must pass again. The second run finds what the first one left: the Space Packet node keeps
the Packet Sequence Count of every output APID in its send APID table until its reset, and TC-RS-HW-05 reads and
records it, so that the chunks of the run must continue from it (SPP 4.1.3.4.3); TC-RS-HW-05 writes the receive table
entries again and loads the key slots again.

After a run that stopped early, the next run needs no new device image when the stop left state only in the
processing path (the Space Packet node, the framers and the AES-GCM cores, a table entry or `CONFIG` of `spp0` of
TC-RS-HW-08 or 16): its pipeline reset clears it. Program the device again when the stop may have left state outside
it: after a stop in TC-RS-HW-11 (a register of `ofb0`), TC-RS-HW-13 (lane 3 may be out of the link), TC-RS-HW-14 (an
injected error may wait in a buffer of `ofb0` or `rmap0`) or TC-RS-HW-15 (window 0 may be restricted), and when RMAP no
longer answers.

### Pipeline reset

`prst0` (`olo_ft_reset_ctrl_axi` of Open Logic FT) resets the processing path on command: `spp0` through its data path
reset `DpRst`, the framers `frm0` to `frm3` and the AES-GCM cores `ocr0` to `ocr3` (the reset group of the Composer
file). A write of the key 0x50495045 with all four byte enables to `CTRL` (offset 0x04) is a command; any other write
does nothing. The reset lasts 16 clock cycles and starts after the write response of the command. `STATUS` (offset 0x08)
shows `BUSY` and `COUNT`, the commands since the system reset. The link, the RMAP target, the decoder and the ECC
monitor are not reset: the link stays up and the reply of the command arrives.

The software (`sw/refsys/systest.py`, `pipeline_reset`) reads `STATUS`, writes the key with a verified write of one
32-bit word and checks its reply, polls `STATUS` until `BUSY` is 0, checks that `COUNT` is one more than before and
records it, then polls `TABLE_STATUS` of `spp0` until both APID tables are initialised again and `STATUS.BUSY` of every
AES-GCM core until it is 0. After the reset the receive table routes every APID to receive port 0, as after the system
reset, and the counts of the send table start at 0: send no Space Packet on virtual channel 1 from the command until the
routing is written again (TC-RS-HW-05 or the test case that resets); the far end is part of the test setup, so this
procedure controls it. A Space Packet that arrives during the reset is dropped; one that arrives after the release and
before the receive table is written goes to receive port 0. The rest of a Space Packet that the reset interrupted is
checked after the release as a packet of its own; it is usually discarded and counted once, and goes to receive port 0
if it happens to form a valid packet. A second pipeline reset with the link quiet returns the pipeline to its reset
state.

TC-RS-HW-22 reset the processing path while it works. What comes back around such a reset is judged per output APID
against what the data sent can give: the chunks of every Space Packet sent, and at most one Space Packet cut by the
reset, the last one: a proper prefix of the next chunk and the byte 0x00 of the EEP beat of `spp0`. The device run does
not report the end marker; the test judges the content.

The reset erases every key slot with its IV state, as every reset of the AES-GCM core does (OpenCrypto user guide,
KT-IV-03). The software loads every key again with an invocation counter above every counter used with it before the
reset. At rest, before the command, it checks that channel 1 stays quiet for 0.5 s and that the query of every slot
reads exactly the counter after the last chunk received, and after the reset it loads the key with that counter: the
first chunk after the reload carries it, one more than the last chunk before the reset.

When the reset comes during traffic (TC-RS-HW-22), no status can show the encryption quiet. The software then loads the
key with the counter after the last chunk before the traffic plus the largest number of chunks that the data sent can
give, ceil(L / 4096) for every Space Packet of L bytes; it counts from the data and not from a rate and a time, and it
checks that the query of the slot before the command reads at most that counter. Either way every counter used before
the reset is smaller, and the first chunk after the reload carries the new counter.

The keys of the test software are test keys, never used for real data. They come from the seed of the run, so that a run
is reproducible from its seed: runs with the same seed, and the second run of TC-RS-HW-18, use the same keys and start
counters again. The rule above holds within one run.

| Requirement (system README) | Shown by |
| --- | --- |
| PR-01 command register, PR-09 key and ignored writes | TC-RS-HW-19 (the ignored writes, the command); every run (TC-RS-HW-01) |
| PR-02 the processing path is reset | TC-RS-HW-19 and 22 (`spp0` reads its reset values, every key slot is erased and every AES-GCM core counts 0, also after a reset during traffic; the framers pass the chunks after it) |
| PR-03 the rest is not reset | TC-RS-HW-19 (the link, the lanes, window 3, `IRQ_ENA`, `DL_BC_INTERVAL`, the counters and error registers of `ofb0`, `rmap0` and `edac0`) |
| PR-04 one reset signal of 16 cycles | The generated top level (one signal `prst0_RstOut_s` to every member); the length: the testbench of the entity in Open Logic FT |
| PR-05 `BUSY` and the end of the reset | Every pipeline reset (TC-RS-HW-01, 19, 22, 23): `BUSY` 0, the APID tables initialised and every AES-GCM core idle before the next step |
| PR-06 `COUNT` | TC-RS-HW-01, 02, 19, 22, 23 |
| PR-07 a packet open on the link ends with an EEP | TC-RS-HW-22 record a Space Packet cut by the reset and check that nothing follows it (RMAP cannot place the command inside a packet); the testbench of OpenSPP covers `DpRst` while a packet is open |
| PR-08 two commands give one reset state | TC-RS-HW-19 and 22 (two commands, `COUNT` two more, the reset values after the second); a command during a running reset: the testbench of the entity |
| PR-10 the system reset resets the pipeline | The generated top level (`prst0.Rst` on the system reset); a run after a new device image reads `COUNT` 1 after TC-RS-HW-01 |
| PR-11 the far end is quiet from the command until the routing is written | This section; the test cases send no Space Packet in between; TC-RS-HW-22 resets while Space Packets may still arrive and returns the reset state with a second reset, the link quiet |
| PR-12 the keys loaded again above every counter used | TC-RS-HW-19, 23 (at rest: the counter of every slot before the reset, the reload with it, the first chunk after it); TC-RS-HW-22 (during traffic: the bound of the data sent, the query of every slot at most the bound, the first chunk after the reload) |

### When the link does not come up

The registers of the system are reachable only over the link: without it TC-RS-HW-01 fails with a command that does
not complete on channel 0. Before any rerun, record:

1. The link state of port 1 and the lane state of its four lanes in STAR-System.
2. The LEDs of the VCK190 (section 5, step 4).
3. The reference clock: the option, the value read back in the System Controller (section 5, step 2) and the reference
   clock with its frequency in `results/build_info.txt` of the programmed image. They must agree; after a power cycle
   the Si570 runs at 100.000 MHz again, the frequency of option A.

The lane states of port 1 show how far the lane initialisation got (ECSS-E-ST-50-11C 5.6). The system starts its lanes
itself and sends INIT1 in the Started state; a lane of the STAR-Ultra in AutoStart leaves Wait when a signal arrives,
reaches Connecting after it has received INIT1 and Connected after it has received INIT2 or INIT3 of the system:

| Lane states of port 1 | Reading |
| --- | --- |
| Wait, and port 1 reports no signal | No signal arrives from the system: device image, reference clock or cable |
| Started or Connecting, then ClearLine and Wait again, never Connected | The STAR-Ultra receives the INIT1 of the system, but no lane of the system answers with INIT2: the lanes of the system do not receive the STAR-Ultra, or leave the initialisation; the receive path of the system |
| Active on some lanes only | A problem of single lanes: lane order, cable or polarity |
| Active on all lanes, but the link is not ready | The alignment of the lanes of the two ends |

The system resets the receiver of a lane at every restart of the lane, and a lane of the system stays in Started for
up to 3 ms per initialisation attempt, 32 us with the timeout of the standard (README of the system, lane
initialisation). The registers that show and set the receiver reset (LANE_STATUS bits 24 to 27,
LANE_TIMEOUT_COUNT, PA_CTRL of `ofb0`) are reachable only over the link: TC-RS-HW-01 records them once the link is
up. Another receiver reset setting, such as one of the PA_CTRL values in the hardware test of the OpenFibre
reference design for the VCK190, needs a device image with that setting as its reset value.

These records count from the start of the device image. Until the far end answers, every lane restarts its
initialisation every 3 ms and resets its receiver: a far end that starts a few seconds after the system leaves
hundreds of receiver resets and more than a thousand initialisation timeouts per lane, with a link that then carries
every packet correctly. The counts are records, not pass criteria. The CDR lock bit (LANE_STATUS bit 26) is not a
usable indication with the transceiver configuration of this design: it can read 0 on every lane while the link is
up and every packet arrives correctly, so it is recorded without an expected value.

Then correct what the records show (clock, image, cable) and run the script again. After the QSFP cable was unplugged
or moved, reset the link of port 1 in STAR-System before the next run; if the link still does not come up, program
the device image again, which resets the system, and its lanes start the link again (section 6, link start).

## 9. Records

Keep for every build and every test run, with the date:

| Item | Source |
| --- | --- |
| Commits of the repository and of the submodules | `results/build_info.txt`, also in the records of a run with `--image` |
| Build results | `results/timing_summary.rpt`, `results/utilization.rpt`, `results/utilization_hierarchical.rpt`, `results/methodology.rpt`, `results/drc.rpt`, `results/invalid_constraints.xdc` |
| Board state | Reference clock: option and the value read back (section 5, step 2); LEDs after programming (section 5), version of the STAR-System software |
| Link state | When the link did not come up: the link and lane states of port 1 in STAR-System (section 8) |
| Test computer | The output of `--check-environment` |
| Test run | The command line and the directory that the run writes below `--results` (one per run, named after its date and time) |
| `steps.jsonl` | Every event of the run, one JSON object per line: steps, register accesses, waits for a register value (one event with its polls), checked values with their expected values, failed checks, the state of the system after a failure, Space Packets, recorded values, environment and the state of the working tree |
| `run.log` | The events that a reader follows, as text: all but the register reads and writes. The result of a test case counts its passing checks, which make no event of their own |
| `junit.xml` | The JUnit XML report of pytest, with the requirements of every test case and the system, profile, seed and commit of the run |
| `records_spfi_encrypt_<date>_<time>.json`, `report_spfi_encrypt.md` | The records of the run (results, test cases not run, recorded values: the lanes, the baseline and the values of the error registers, the counts of the channels of `ocr0` in TC-RS-HW-14, the rate of TC-RS-HW-09) and their tables (`tools/render_records.py`) |

A failing test case is recorded with the text of the check that failed, which names the register and its fields, and
with the state of the system read right after the failure: the link, every lane and the error registers that hold a
value (snapshot events, section "State after a failure" of the report). These files are what a review of
the hardware test needs: they are brought back from the build computer and the test computer together, the device
image is not needed for that.

## 10. Coverage of the cores

### Error registers

TC-RS-HW-01 takes the baseline and TC-RS-HW-17 checks these registers (`sw/refsys/errorstate.py`); a test case that
provokes errors checks them before it clears them, TC-RS-HW-12 twice (restart check and traffic check, section 8):

| Block | Error registers | Recorded only |
| --- | --- | --- |
| `ofb0` | `DL_ERRORS`; `DL_RETRIES`, `DL_CRC16_COUNT`, `DL_CRC8_COUNT`, `DL_FRAME_COUNT`, `DL_SEQ_COUNT`; `VC_INPUT_OVERFLOW`, `VC_CREDIT_OVERFLOW`, `VC_FRAMING_ERROR`, `VC_RX_FRAMING_ERROR`; `ML_MISALIGNED`, `ML_ALIGN_TIMEOUTS`, `NI_RX_EMPTY_COUNT`; per lane `LANE_EVENTS`, `LANE_TIMEOUT_COUNT` and `LANE_STATUS.RXERR_COUNT` (a leaky counter: at most its baseline); `ECC_STATUS` and `ECC_COUNT` of channels 0 to 8 | `DL_ERRORS.BC_DISCARD` (broadcasts of the far end, which the system does not take), `VC_BW_OVER`, `VC_BW_UNDER`, `LANE_REASONS` |
| `rmap0` | `TGT_CNT_HDR`, `TGT_CNT_ERR1` to `TGT_CNT_ERR6`, `PKT_CNT.DISCARDED`, the error bits of `EVENTS`, `ECC_STATUS` and `ECC_COUNT` of channels 0 to 2 | `TGT_CNT_OK`, `TGT_CNT_OK2`, `PKT_CNT.USER`, `EVENTS.TGT_CMD` |
| `spp0` | `ERR_TX1` to `ERR_TX4`, `ERR_RX1` to `ERR_RX6`, the error bits of `EVENTS`, the overrun bits of `TABLE_STATUS`, `ECC_STATUS` and `ECC_COUNT` of monitor channels 0 to 7 | `LAST_ERROR`, `EVENTS.RX_LOSS` (TC-RS-HW-08 checks `RX_LOSS`) |
| `edac0` | `IRQ_STATUS`, the counters of channels 0 to 7 (the chunk buffer and the position FIFO of `frm0` to `frm3`) | |
| `ocr0` to `ocr3` | `ERR_AUTH` to `ERR_OVERFLOW`, the error bits of `EVENTS` (the status codes and `ECC_SEC`, `ECC_DED`), `ECC_STATUS` (the double error flag of every channel; its write clears the counters of every channel as well) | `EVENTS.LOAD_DONE` (a completed key load); the counters of the channels (`ECC_SELECT`, `ECC_COUNT`): a corrected error shows in `EVENTS.ECC_SEC`, and TC-RS-HW-14 reads the channels into which it injects |

### Requirements per test case

The table lists the requirements of the cores that TC-RS-HW-08 and TC-RS-HW-11 to 17 exercise on the board. The IDs are
those of the specifications of each core at its pinned version, written with their group (`MG-CF-01..03` of OpenFibre
is `MG-CF-01` to `MG-CF-03`, `MG-IF` every requirement of the group); `sw/tests/test_requirement_ids.py` checks every
ID against the documents of the core in `cores/`. The other test cases are not traced to requirements of the cores;
the pipeline reset has the requirements of its own (section 8, "Pipeline reset"). spfi_compress, whose TC-RS-HW-11 to
17 exercise the same versions of OpenFibre, OpenRMAP and OpenSPP, lists in its procedure (section 10) the requirements
of these cores that the system tests do not exercise, with the reason.

| Test | Core | Requirements |
| --- | --- | --- |
| TC-RS-HW-08 | OpenSPP | RE-DM-01, RE-DM-03, MG-CN-02 |
| TC-RS-HW-11 | OpenFibre | MG-IF, MG-CF-01..03, MG-PA-01..03, MG-ST-01/02/04..07, MG-VN-01, MG-ED-01..03 |
| TC-RS-HW-12 | OpenFibre | LN-INIT-03, DL-LR-01..05, DL-VO-02, DL-VI-04, DL-ER-06, DL-FA-05, PA-RS-04, MG-IF, MG-CF-01..03, MG-PA-01..03, MG-ST-01/02/04..07, MG-VN-01, MG-ED-01..03 |
| TC-RS-HW-13 | OpenFibre | LN-INIT-03, ML-LM-11..14, ML-AL-07..09, PA-RS-04, CORE-SY-02 |
| TC-RS-HW-14 | OpenFibre | DL-RE-03, DL-ER-03, DL-SQ-02, CORE-ED-01/02, MG-IF, MG-CF-01..03, MG-PA-01..03, MG-ST-01/02/04..07, MG-VN-01, MG-ED-01..03 |
| TC-RS-HW-14 | OpenRMAP | TG-EX-06, MG-ED-01/02 |
| TC-RS-HW-14 | OpenSPP | RE-FT-01, SE-AS-05, MG-TB-01/02, MG-CN-01/02, MG-CF-01..03, MG-EV-01, MG-FT-01/02 |
| TC-RS-HW-14 | OpenCrypto | CO-FT-01, GC-FT-01, MG-ECC-01, MG-INJ-01, MG-EV-01 |
| TC-RS-HW-15 | OpenRMAP | TG-RX-02/03/06, TG-TX-02, TG-AU-01..08, TG-EX-02/03/05/07/08, TG-EX-06, CO-DM-04, MG-IF-01/02, MG-RF-01/03..05/07 |
| TC-RS-HW-16 | OpenSPP | RE-RC-02, RE-DM-01, RE-DM-02, EN-RX-03, SE-MX-01, CO-SY-01/02/04/08, TB-FN-01, MG-TB-01/02, MG-CN-01/02, MG-CF-01..03, MG-EV-01, MG-FT-01/02 |
| TC-RS-HW-17 | OpenFibre | MG-IF, MG-CF-01..03, MG-PA-01..03, MG-ST-01/02/04..07, MG-VN-01, MG-ED-01..03 |

### AES-GCM cores and framers

| Part | Exercised (test cases) | Not exercised (reason) |
| --- | --- | --- |
| Buffers of the data path of `ocr0` (the FIFOs of `ocr_gcm` and the release buffer, `ECC_INJECT` targets 0 to 10) | One single error into each, corrected and counted once on its channel, the chunks intact (TC-RS-HW-14). The core keeps one injection of its data path at a time: `ocr_gcm` passes the valid of every injection to all of its buffers, and each buffer takes the pattern of the last one, so a write of `ECC_INJECT` for another target replaces a pending injection. The test case therefore injects into one buffer at a time and sends one chunk through the core after each | Double errors: the message of the chunk fails with the status ECC and its chunk leaves with the error flag or not at all, an end that the transport does not report (EEP); the testbenches of OpenCrypto cover them. `ocr1` to `ocr3` are the same entity |
| Memories of the key table and the job FIFO (`ECC_INJECT` targets 16 to 19) | | They take an error at the next key load or job, and a memory keeps a single error until the next load of its slot; the testbenches of OpenCrypto cover them |
| Chunk buffer and position FIFO of `frm0` to `frm3` (`edac0`) | The counters read 0 (TC-RS-HW-07, 17) | Correction: the system ties the error injection of the framers off |
