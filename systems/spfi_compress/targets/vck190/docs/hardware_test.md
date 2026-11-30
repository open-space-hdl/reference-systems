# spfi_compress on the VCK190: Hardware Test Procedure

## 1. Purpose

This procedure tests the system spfi_compress on the AMD VCK190 evaluation board against a STAR-Dundee
STAR-Ultra PCIe as the far end of the SpaceFibre link. The far end reaches every register of the system with RMAP
commands on virtual channel 0, sends the samples of test images as Space Packets on virtual channel 1 and checks the
compressed images that come back in Space Packets of 4096 bytes at most: the Space Packets of every channel must be
the chunks of its compressed images, and every compressed image must equal the image of the reference model of
OpenCompact for the configuration of its channel. The script
[`systems/spfi_compress/sw/hardware_test.py`](../../../sw/hardware_test.py) runs all test cases.

Besides the data paths, TC-RS-HW-11 to TC-RS-HW-17 provoke and check the error handling of the SpaceFibre port, the RMAP
target and the Space Packet node and the protection of their memories, and check at the end of the run that no error
register counted on its own. TC-RS-HW-19 tests the pipeline reset with which every run starts (section 8, "Pipeline
reset"). TC-RS-HW-18 runs the test cases again on the same device without the pipeline reset and without a new device
image (section 8, "Repeated runs"). The procedure is the hardware test plan of the cores in the system: section 10
lists per core the requirements that the test cases exercise and those they do not, with the reason.

The board, the far end, the cable and the reference clock are those of spfi_encrypt
([its procedure](../../../../spfi_encrypt/targets/vck190/docs/hardware_test.md)); this procedure repeats what the
test needs and describes what differs.

## 2. Material

| Item | Use |
| --- | --- |
| VCK190 evaluation board (production silicon), power supply, USB cable to the JTAG and UART port | Device under test |
| STAR-Ultra PCIe in a test computer, STAR-System installed on that computer with its Python package and the Python package of the STAR-Ultra PCIe Interface (the link control of its SpaceFibre ports) | Far end, test computer |
| Straight QSFP cable (four lanes) | QSFP1 of the VCK190 to port 1 of the STAR-Ultra |
| Build computer with AMD Vivado 2025.2 (device support and a synthesis licence for the XCVC1902), Python 3.10 or later and Git | Export (section 3), build and programming |
| The repository at v0.3.1 with its submodules on the build computer and on the test computer: exported by the Python package openspacehdl 0.2.1, or cloned from GitHub (section 3) | Sources of the build and of the test script |
| Python 3.10 or later with pytest (installed with openspacehdl), and Git, on the test computer | Export (section 3), test script and the reference model of OpenCompact |

The test computer needs nothing else. The reference data come only from the reference model of OpenCompact
(`cores/opencompact/tools`) and the golden files committed in the repository; the script starts no other program and
imports only the standard library, the modules of the repository and of OpenCompact, and the Python packages of
STAR-System and of the STAR-Ultra PCIe Interface (`sw/tests/test_lab_software.py` checks the sources).
`--check-environment` checks the test computer (section 8).

## 3. Installation from the openspacehdl package

The release 0.2.1 of the Python package openspacehdl carries this repository at v0.3.1, with every core it pins, as
Git bundles with their history. On the build computer and on the test computer (Python 3.10 or later, Git on the
`PATH`), in PowerShell or cmd:

```shell
python -m venv --system-site-packages C:\osh\venv
C:\osh\venv\Scripts\python -m pip install openspacehdl==0.2.1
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
`pycryptodome` is a binary for 64-bit Windows. There, `py -3.14 -m pip download openspacehdl==0.2.1 -d <dir>` (with
the version of Python of the offline computer) writes the wheels to `<dir>`. Compare the SHA-256 of
`openspacehdl-0.2.1-py3-none-any.whl` with the one on the GitHub release of the package, copy `<dir>`, and install
with `C:\osh\venv\Scripts\python -m pip install --no-index --find-links <dir> openspacehdl==0.2.1`. The export is
the same. The SHA-256 of the file:

```shell
# PowerShell
Get-FileHash <dir>\openspacehdl-0.2.1-py3-none-any.whl -Algorithm SHA256
# cmd
certutil -hashfile <dir>\openspacehdl-0.2.1-py3-none-any.whl SHA256
```

With network access, a clone of the release from GitHub serves as well, with pytest and `pycryptodome` installed in
the Python of the test computer (`python -m pip install "pytest>=9.0,<10" "pycryptodome>=3.23,<5"`):

```shell
git clone -b v0.3.1 https://github.com/open-space-hdl/reference-systems.git C:\osh\src\reference-systems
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
installed runs the test. `--check-environment` (section 8) shows in every case whether the Python has every item. The
test takes the reference model of OpenCompact (`cores/opencompact/tools/ocp_model.py`) and the register map of its
status interface (`cores/opencompact/sw/ocp_regs.h`) from the exported tree.

`C:\osh\venv\Scripts\openspacehdl serve` serves the website, the Composer and the documentation of every core at the
pinned versions on `http://127.0.0.1:8765/`, without network access; the test does not need it.

## 4. Build

The transceiver reference clock has two sources on the board, and the device image fixes the pins it takes the clock
from and its frequency. Confirm the reference clock on the board first (section 5, step 2), then build the image of
that option only, from the root of the repository:

```shell
# Option A: oscillator Si570 U205 at 100.000 MHz, its frequency after power-up (default)
vivado -mode batch -source systems/spfi_compress/targets/vck190/tcl/build.tcl
# Option B: oscillator Si570 U205 set to 156.250 MHz
vivado -mode batch -source systems/spfi_compress/targets/vck190/tcl/build.tcl -tclargs all si570 156.25
# Option C: clock generator 8A34001, output Q1 at 156.25 MHz
vivado -mode batch -source systems/spfi_compress/targets/vck190/tcl/build.tcl -tclargs all 8a34001
```

The script and its steps, the reference clock files and the clock constraint of the selected frequency, the project path
limit on Windows (`RS_VIVADO_OUT`, for example `C:/git/rs`) and the files in `results/` are those of spfi_encrypt (its
procedure, section 4), with the name `spfi_compress_vck190` for the project and the device image. The timing
summary must show WNS and WHS of at least 0 ns for `Clk_sys` at the frequency of the Composer file and for the lane
clock at 156.25 MHz; the hierarchical utilisation report gives the resources of every OpenCompact channel. As in
spfi_encrypt, the script sets `XILINX_LOCAL_USER_DATA=no` for the runs of `launch_runs` (AMD AR 63253).

## 5. Board set-up

As for spfi_encrypt (its procedure, section 5): boot mode JTAG, the reference clock of the option (option A: Si570 at
100.000 MHz, its frequency after power-up, no setting; option B: Si570 set to 156.250 MHz in the System Controller after
every power cycle; option C: 8A34001 output Q1 at 156.25 MHz), QSFP1 of the VCK190 to port 1 of the STAR-Ultra, then the
device image of the option programmed with the Vivado Hardware Manager. `results/build_info.txt` names the
reference clock and the frequency of the image.

## 6. Far-end configuration

As for spfi_encrypt (its procedure, section 6):

| Parameter | Value |
| --- | --- |
| Port | Port 1 of the STAR-Ultra, four lanes, 6.25 Gbit/s per lane, 8B/10B |
| Data scrambling | On; set per direction (ECSS-E-ST-50-11C 5.7.6.2), the system scrambles what it sends |
| Link start | Auto-start; the system starts the link after a reset |
| Channel 0 | Virtual channel 0 of port 1 through the routing switch of the STAR-Ultra: path address 3 in front of every command, the reply address 1 in front of every reply |
| Channel 1 | Virtual channel 1 of port 1 |

## 7. System configuration

The script uses the reset values of the system and writes only what the tests need. It takes the register windows,
the channels with their compressors, the generics of every compressor, the chunk size of every chunker, the output
APIDs and the buffer sizes from the Composer file of the system, and the register maps from the headers of the cores:

| Item | Value |
| --- | --- |
| RMAP target `rmap0` | Logical address 0xFE, key 0x00, the whole register map accessible (reset values) |
| Initiator logical address | 0xFE |
| Register windows | `SPFI_COMPRESS_<BANK>_BASE` of `hdl/spfi_compress_regs.h`, which the Composer exports with the top level |
| Input APIDs | 0x010 + i for channel i: the receive APID table of `spp0` routes APID 0x010 + i to receive port i and checks its Packet Sequence Count (`RX_TABLE_ENTRY.CHECK`) |
| Input Space Packets | The samples of an image in the input order of the compressor of the channel, ceil(D/8) bytes per sample, most significant byte first, at most 8186 bytes of whole samples per Space Packet; consecutive Packet Sequence Counts per APID; the last Space Packet of an image with the User Application value 0x01 in its CPTP packet, the others with 0x00 |
| Test images | Five kinds, generated from the seed of the script: a scene of three materials with sensor noise, the scene with column stripes, uniform noise, flat bands with sparse steps, flat bands with sparse spikes |
| Test window | Window 3 of `rmap0`, the last of its four windows, disabled after the reset: TC-RS-HW-04 writes its control word (enable bit 0), first and last address with one command and restores them |
| Output | Space Packets with APID i (channel i) to destination 0 (Target Logical Address 0xFE), CPTP on virtual channel 1, Sequence Flags '11': every compressed image cut into chunks of 4096 bytes, the last chunk of an image with the rest; every image starts in a new Space Packet |
| Runtime configuration | `ocp0` and `ocp3` (`RuntimeConfig_g`, `RuntimeParams_g`): the image dimensions of every image, on `ocp3` also its absolute error limit value, from `NEXT_X` to `NEXT_LIMITS`, and its runtime parameters from `NEXT_SAMPLES` to `NEXT_BLOCK`, with `CONTROL.COMMIT` (OpenCompact register map); after a reset the values of the generics. TC-RS-HW-10 writes them and ends with the values of the reset; the other test cases use the values of the reset |

## 8. Tests

The test cases run as pytest tests (`sw/hwtest/test_spfi_compress.py`, plugin `sw/refsys/hwplugin.py`). Run them on
the test computer from the root of the repository, with the Python of section 3
(`C:\osh\venv\Scripts\python` in place of `python` for the virtual environment):

```shell
python systems/spfi_compress/sw/hardware_test.py --check-environment
python -B -m pytest systems/spfi_compress/sw/hwtest --target model --results <directory>
python -B -m pytest systems/spfi_compress/sw/hwtest --target device --device <STAR-Ultra> --results <directory>
```

- `--check-environment` checks the test computer for a run against the board: Python, pytest, the reference model
  of OpenCompact (with or without its decoder) and the Python packages of STAR-System and of the STAR-Ultra PCIe
  Interface with its library (the far-end software), one line per item. It ends with exit code 1 when an item is
  missing (`FAIL`). With everything installed it prints:

  ```text
  OK   Python: <version>
  OK   pytest: <version>
  OK   reference model of OpenCompact: found, decoder included
  OK   Python package of the far-end software: found
  ```

  `--check-environment --target model` checks what a run against the model needs: the same lines without the
  last one, and `SKIP Python package of the far-end software: not needed for --target model`.
- `--target model` runs the test cases against the software model of the system (`sw/system_model.py`) instead of
  the board: a dry run of the test software and of the reference model on the test computer.
- `--target device` runs them against the board through the STAR-Ultra. `<STAR-Ultra>` is its name in STAR-System.
  Before the first test case, the run reads channels 0 and 1 until no packet arrives within 0.5 s, and notes in its
  log how many packets of an earlier run it discarded per channel.
- `--far-end-port` (1 or 2, default 1) names the SpaceFibre port of the STAR-Ultra that is cabled to the board.
- `--image <device image>` names the device image (`.pdi`) that was programmed into the board, with the
  `build_info.txt` of its build next to it (`results/` of the build). The run records the name and SHA-256 of the
  image and the build information, and the report shows them. A run without `--image` says that its device image is
  not identified.
  The run holds the STAR-Ultra for its whole duration: STAR-System cannot configure the device while it
  runs, and no step of the run needs it.
- `--results` names a directory outside the repository. Every run writes a new directory into it with its records
  (section 9) and prints that directory at its end.
- `-B` keeps Python from writing bytecode into the repository. The run records the state of the working tree of the
  repository and of every submodule (`git status --porcelain --ignored`) at its start and at its end, and warns when
  it runs without `-B`.
- The console shows every step, every checked value with its expected value, every image and every recorded value
  as it happens. At the end it shows one line per test case with its result and duration.
- After a failure the run goes on. Before the next test case it recovers the system:
  1. it reads both channels until they are quiet;
  2. it checks that the RMAP target answers and the link is initialised with all lanes. If not, the STAR-Ultra resets
     the link once and the check runs again; a system that fails it again stops the run;
  3. it records and clears the error registers;
  4. it makes a pipeline reset;
  5. when TC-RS-HW-05 has passed, it configures the system again as TC-RS-HW-05 does.

  A test case whose prerequisites did not pass is not run, with the reason. The report lists the steps of every
  recovery. `--stop-at-first-failure` stops at the first failure instead and reports the rest as not run.
- `--profile` (default `lab`, the image size of the lab) sets the size of the run, `--seed` (default 1) the images
  and the words that TC-RS-HW-04 writes. `--tc TC-RS-HW-nn` (repeatable) runs one test case and the test cases it
  builds on. TC-RS-HW-09 also records the measured rate.
- Before it sends the images of a test case, the test computes their compressed images with the reference model of
  OpenCompact, a few seconds per image.
- `hardware_test.py --device` and `--model`, the commands of earlier releases, run the same pytest tests with the
  same options.
- Every run starts with the pipeline reset (section "Pipeline reset"): TC-RS-HW-01 writes the key to `prst0.CTRL`
  after the check of the link, waits for the end of the reset and records `prst0.STATUS.COUNT`. `--no-pipeline-reset`
  skips it, for diagnosis only; the report of such a run says so.

No test case needs an operator. In TC-RS-HW-12 the STAR-Ultra resets the link of its SpaceFibre port by itself
while no traffic is in flight: the script holds the port in link reset for 0.1 s through the STAR-Ultra PCIe
Interface library, releases it, waits until the link of the port is ready again with its lanes and records what the
port showed, then waits until the RMAP target answers again. The script runs the test cases in the order of the
table: TC-RS-HW-13, which takes a lane out of the link, runs last before TC-RS-HW-17, so that a stop in it does not
cost the results of the other test cases.

Every complete compressed image is also decoded with the decoder of the reference model of OpenCompact and compared
with the image sent: equal for the lossless channels, every sample within its maximum error on `ocp3`. With a version
of OpenCompact whose model has no decoder the check is skipped, and the `RECORD` lines and the records say so.

TC-RS-HW-12, 13 and 16 send one image per channel (a round of images) after the event they provoke, TC-RS-HW-14
three rounds, TC-RS-HW-19, 20 and 22 one round after the pipeline reset (TC-RS-HW-19 one before it as well) and
TC-RS-HW-21 one image on `ocp0` and `ocp3`. Before a test case that provokes errors clears the error registers, it
checks that only the registers it targets moved: every other error register of every block must still read 0.

A full start of the link moves some error registers of `ofb0` by design, so TC-RS-HW-12 checks the error registers
twice: right after the link is back, before any image (restart check), and after its images (traffic check). The
restart check accepts the effects of one start and nothing else:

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
the value read. After the images every error register must read 0 against it, `RXERR_COUNT` at most that value: an
expiry of the watchdog, a retry, an error of the Data Link layer or an event or receiver reset of a lane during the
traffic fails the test case. TC-RS-HW-18 runs TC-RS-HW-12 again, with the same checks for its own start.

The link start after power-up or after a new device image can show the same effects. TC-RS-HW-01 records them before
its baseline clears them, without a pass criterion, since the test does not control how many starts the link made
before the run; TC-RS-HW-17 then accounts for every error since the last clear. The rejoin of a lane in TC-RS-HW-13
may cost a retry with a sequence error (OpenFibre user guide, section 10).

The expected compressed images come from the reference model of OpenCompact for the generics of the compressor of
every channel in the Composer file; the expected images and counters after lost Space Packets come from the error
cases of the OpenCompact channel (OpenCompact, specification of `ocp_channel`, section 3), which the script models.

| Test | Steps | Pass criterion |
| --- | --- | --- |
| TC-RS-HW-01 Link | As spfi_encrypt, the pipeline reset included; then the baseline of the error registers of every block (section 10): read, the registers that hold a value printed as a `RECORD` line, cleared and read again | Link initialised, all lanes of `ofb0` active; the pipeline reset as in section "Pipeline reset"; after the clear every error register reads 0, `RXERR_COUNT` of every lane at most its first value |
| TC-RS-HW-02 Identification | Read the identification register of every register window and `STATUS` of `prst0`; read the configuration registers of the status interface of `ocp0` to `ocp3` (`GENERICS` to `BLOCK`, and `LIMITS`); read `GENERICS` and `BUFFERS` of `rmap0`, `GENERICS`, `SERVICES`, `TX_BUFFER` and `RX_BUFFER` of `spp0`, `GENERICS`, `DL_STATUS`, `ML_STATUS` and `LANE_STATUS` of every lane of `ofb0` | `ID` of every register bank with an identification = its `SPFI_COMPRESS_<BANK>_ID`, `ocp0` to `ocp3` included (0x4F435003), `prst0` 0x52535401; `INFO` of `edac0` gives its channels and counter width; `prst0.STATUS.BUSY` 0 and `COUNT` the value that TC-RS-HW-01 recorded (in a run without its pipeline reset `COUNT` is recorded); every configuration register of a compressor, `LIMITS` included, gives the generics of that compressor in the Composer file; on `ocp0` and `ocp3` `IMAGE_X` to `LIMITS` give either those values or the values of an image of an earlier run on the same device (section "Repeated runs"), values that a COMMIT accepts, shown as for an image of them, and the values are recorded; the generics registers of `rmap0`, `spp0` and `ofb0` give their generics in the Composer file (0x00040041, 0x00200100; 0x03020484, 0x000F000F, 8192, 8192; 0x00000402); `DL_STATUS.LINK_STATE` 3 and `TX_READY` 1; `ML_STATUS`: all four lanes sending and receiving, `ALIGN_STATE` 2, no bypass; every lane Active |
| TC-RS-HW-03 RMAP | As spfi_encrypt; then the error registers | Every value reads back; the wrong key gives the status "invalid key" (3); `rmap0` counts it (`TGT_CNT_ERR2.KEY` 1, `EVENTS.TGT_ERROR`) and no other error register moved; cleared |
| TC-RS-HW-04 Commands of several words | Read the configuration registers of `ocp0` (`ID` to `BLOCK`, 48 bytes) with one command and word by word; write `WIN_CTRL`, `WIN_BASE` and `WIN_LAST` of the test window with one verified command, read them word by word, write back the values read before | Both reads give the same words; the window was disabled before; the three registers hold the written values; the window is restored |
| TC-RS-HW-05 Configuration | Receive APID table of `spp0` (APID 0x010 + i to port i, continuity check on, `VALID` 0); the send APID table entry of every output APID read (`TX_TABLE_APID`, `TX_TABLE_ENTRY`); `CONTROL` to `NEXT_LIMITS` and `NEXT_SAMPLES` to `NEXT_BLOCK` of `ocp0` and `ocp3` read, and when they do not hold the values of the reset, the values of the generics written and committed; the packet and loss counters of `spp0` and the image, SDU and memory error counters of every compressor cleared | Table entries read back with the port, the enable and the continuity check; no table overrun; no double error in a send table entry, whose `COUNT` is recorded as the Packet Sequence Count from which the Space Packets of the APID continue in this run; a COMMIT of the values of the generics, when one is needed, gives `STATUS.CFG_PENDING` 1 and is recorded |
| TC-RS-HW-06 Compression | Per channel one image of every kind (five images), the four channels interleaved Space Packet by Space Packet | Every compressed image comes back in Space Packets with the APID of its channel and consecutive sequence counts; the Space Packets of every channel are the chunks of its compressed images in order, of 4096 bytes and the rest, every image starting in a new Space Packet; every Space Packet is telemetry without a secondary header, with the Sequence Flags '11' and the User Application value 0 in its CPTP packet; every compressed image equals the image of the reference model, its header included, and decodes to the image sent |
| TC-RS-HW-07 Counters | Read the counters of `spp0`, of the status interfaces of the compressors and of `edac0` | Received and sent Space Packets match TC-RS-HW-06; `IMAGES_DONE` of every compressor is 5; `RX_LOSS`, `IMAGES_ABORTED`, `SDU_ERRORS`, `SDUS_DISCARDED` and the memory error counters of the compressors and of `edac0` are 0 |
| TC-RS-HW-08 Lost data | Counters cleared, then per channel five images: (a) image 1 without its 25th Space Packet (of 49), image 2 intact; (b) image 3 without its last Space Packet, images 4 and 5 intact. The script leaves the Space Packets out and skips their sequence counts | (a) The Space Packet after the gap carries the Data Loss Indicator; image 1 ends after the samples of Space Packets 1 to 24 and 26 with an error, Space Packets 27 to 49 are discarded; image 2 equals the model. (b) Space Packet 1 of image 4 carries the Data Loss Indicator; its first 144 samples complete image 3, which ends with an error and equals the model of these samples; the rest of image 4 is discarded and gives no output; image 5 equals the model. Every image, the aborted ones included, comes back as its chunks and equals the compressed image of the model (for an aborted image: of the samples taken). Per channel `IMAGES_DONE` 2, `IMAGES_ABORTED` 2, `SDU_ERRORS` 2, `SDUS_DISCARDED` 23 + 48 = 71; `RX_LOSS` of `spp0` 8 |
| TC-RS-HW-09 Sustained rate | Counters cleared, then eight images per channel, all channels at once, as fast as the test equipment sends | No loss, every compressed image equals the model, the counters match. The rate is recorded: the images, the expected compressed images and the link packets are built before the transfer, which alone is timed, from the submission of its first operation to the arrival of its last packet; the received packets are converted and checked after it. The record gives the rate of the samples and of the link packets in both directions. The system takes at most 9.6 Gbit/s of samples for compressed images of at most 32 bits per sample ([README](../../../README.md#throughput), section Throughput); a lower rate is that of the test equipment and the host |
| TC-RS-HW-10 Runtime configuration | `ocp0` and `ocp3` have the runtime configuration and the runtime parameters (`RuntimeConfig_g`, `RuntimeParams_g`), `ocp1` and `ocp2` do not. Counters cleared. Read `CONTROL` to `NEXT_LIMITS` and `NEXT_SAMPLES` to `NEXT_BLOCK` of `ocp0` and `ocp3`; write `NEXT_X` to `NEXT_BLOCK` and `CONTROL.COMMIT` of `ocp1` and `ocp2`. Then 22 images on each of channels 0 and 3, every one after its values in `NEXT_X` to `NEXT_LIMITS` (one command), `NEXT_SAMPLES` to `NEXT_BLOCK` (one command) and `CONTROL.COMMIT`: the seeded sequence of the runtime parameter testbench of OpenCompact (first the bounds of every dimension, 1 or 2 to 64 and 48, of the error limit value of channel 3, 0 to 1023, and of every parameter in use, then images at random, then an image of the maximum dimensions with log2 t_inc 4 and vmin = vmax = -6), then the values of the README. After the first COMMIT, COMMITs with one value out of range: NX 1 (channel 0 only), NX 65, NY 0, NZ 49, the absolute error limit value 1024 (channel 3 only), log2 t_inc 3, vmax below vmin, gamma* equal to gamma0, Umax 33, K 15 (channel 0 only) and M above NZ (channel 0, when NZ is below 48), each followed by a write of 1 to `STATUS.CFG_ERROR`. With the first image, one image of the generics on each of channels 1 and 2 | `ocp0` and `ocp3` read the values of the reset (`CONTROL` and `STATUS` 0, `NEXT_X` to `NEXT_Z` 64, 64 and 48, `NEXT_LIMITS` 0 and 12, `NEXT_SAMPLES` to `NEXT_BLOCK` the parameters of the generics; `STATUS.CFG_PENDING` 1 when TC-RS-HW-05 committed the values of the generics and no image has started since); `ocp1` and `ocp2` read 0 in the eleven registers and keep `IMAGE_X` to `LIMITS`. Every valid COMMIT gives `STATUS.CFG_PENDING` 1; every COMMIT with a value out of range gives `STATUS.CFG_ERROR` 1 with `CFG_PENDING` still 1, and the register reads back the value written; every compressed image comes back as its chunks, equals the image of the model for its values, header included, and decodes to the image sent; after every image `IMAGE_X` to `IMAGE_Z`, `SAMPLES`, `ORDER`, `WEIGHTS`, `ADAPTIVE`, `BLOCK` and `LIMITS` show its values and `STATUS` is 0. The counters match: `IMAGES_DONE` 22 on channels 0 and 3 and 1 on channels 1 and 2, no error |
| TC-RS-HW-11 SpaceFibre port | Write and read back `IRQ_MASK` (its documented fields), `DL_BC_INTERVAL`, `VC_IDLE_LIMIT`, `ECC_SELECT` and `LANE_INIT_TIMEOUT` of `ofb0`, each with a random value, its complement and all ones in its writable bits (`LANE_INIT_TIMEOUT` with bit 23 set, so that a lane never waits shorter than after the reset), then its value of the reset; `VC_CFG.VN` of both virtual channels with a random number, then its value of the reset | Every register reads its value of the reset before and every value written after; `VN` of VC 1 reads back, `VN` of VC 0 reads 0; every register restored |
| TC-RS-HW-12 Far-end link reset | Link reset of port 1 by the STAR-Ultra itself (held for 0.1 s, then released), no traffic in flight; what the port showed is recorded. The script waits until RMAP answers again, reads `DL_ERRORS`, `DL_STATUS`, `ML_STATUS` and every lane, then every error register (restart check), records and clears them; then one image per channel and every error register again (traffic check) | The link of port 1 not ready while it is held in reset; link initialised with all lanes. Restart check (table above): `DL_ERRORS.FAR_END_LINK_RESET` 1, and besides it only the causes of a retry (`CRC16`, `CRC8`, `FRAME`, `SEQUENCE`); `ML_ALIGN_TIMEOUTS` 0 or 1, `DL_RETRIES` 0 or 1; the counters of the causes, `ML_MISALIGNED` and the registers of the lanes (events, timeouts and receiver resets, `RXERR_COUNT`) any value; no other error register moved; recorded, cleared. The images equal the model, the counters match. Traffic check: every error register 0 since the restart check, `RXERR_COUNT` of every lane at most its value there; recorded, cleared |
| TC-RS-HW-14 Memory errors | `ECC_INJECT` of `ofb0`, `rmap0` and `spp0` (section 10): single errors into `ofb0` channels 0 to 3 and 6 to 8, `rmap0` channels 0 to 2, and the receive data buffer, descriptor and table and the send data buffer and descriptor of channel 0 and the send table of `spp0`, then one image per channel; double errors into `ofb0` channels 6 and 7, each followed by one image per channel; a double error into the write buffer of `rmap0`, followed by a verified write of `WIN_BASE` of window 3; a double error into the receive descriptor of `spp0`, followed by a Space Packet of APID 0x021 | The images equal the model, the counters match. Single errors: every monitor channel counts its error, `SEC` exactly 1 on `ofb0` channels 2, 6, 7 and 8, `rmap0` channels 0 to 2 and `spp0` monitor channels 0, 1, 4 and 5, 1 or 2 on `ofb0` channels 0 and 3 (one buffer per virtual channel), at least 1 on `ofb0` channel 1 (retry buffer with its scrubber) and on the read or scrubber channel of each table of `spp0`; no uncorrectable error. Double errors: `DED` 1 on `ofb0` channels 6 and 7 with the link up; the verified write ends with the status 1 (`TGT_CNT_ERR1.GENERAL` 1, `DED` 1 on `rmap0` channel 0); the Space Packet is discarded with the code 0x1B (`ERR_RX6.BUFFER` 1, `DED` 1 on monitor channel 5). The retries and the error counters of the data link layer are recorded; no other error register moved; cleared |
| TC-RS-HW-15 RMAP errors | Commands built byte by byte (`sw/refsys/rmaptest.py`): target logical address 0x55; wrong key on a write; both; command code 0110; data CRC error of a verified and of a non-verified write; early EOP and too much data of a verified write; a verified write of 260 bytes; a read-modify-write of 3 bytes; Extended Address 1. Without a reply: header CRC error, a header that ends early, a reply packet, a reserved packet type, a CPTP packet on virtual channel 0. Executed: a non-verified write, a write without a reply, single-address write and read of two words, write and read of no data, a read-modify-write of `IRQ_ENA` of `edac0`, reads with a Reply Address field of 8 and 12 bytes. A write at 0x90000, after the last register window. Windows: window 3 opened for `rmap0`, window 0 restricted to verified writes, then to no writes, restored through window 3, window 3 closed | The statuses 12, 3 (register unchanged), 12, 2, 4 (unchanged), 5 and 6 (unchanged), 9 (unchanged), 11, 10 and 4 (data written); no reply to the discarded packets; the executed commands as specified; the write at 0x90000 gives the status 1 (the decoder has 9 ports and answers the port indices 9 to 15 with an error response, `TGT_CNT_ERR1.GENERAL`); the non-verified and then the verified write outside window 3 refused with 10, window 0 restored. `TGT_LAST` shows every command with its status, instruction, transaction identifier and address, unchanged by the discarded packets; the counters of `rmap0` equal the sum of the cases, no other error register moved; cleared |
| TC-RS-HW-16 Space Packet errors | Space Packets on virtual channel 1 that `spp0` discards (`sw/refsys/spptest.py`): Protocol Identifier 3, reserved byte 0x5A, a Space Packet of 6 bytes, version 1, a Packet Data Length that does not match, a Space Packet of 8193 bytes, the idle APID 0x7FF, APID 0x030 with its table entry disabled, Sequence Flags '01'. Then one image per channel with: the input APID of channel 0 preset to `LAST` 16382 and its output APID to the count 16383, the input APID of channel 3 without the continuity check and a skipped count, `CONFIG.ROUND_ROBIN` 1. Tables and `CONFIG` restored | Each discard: `LAST_ERROR` with its code (0x11, 0x12, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1A), port and APID, its counter in `ERR_RX1` to `ERR_RX6`; `RX_PACKETS` 0 and the counters of the compressors unchanged. The images equal the model: the sequence counts wrap from 16383 to 0 without the Data Loss Indicator, the skipped count gives none without the check; no other error register moved; cleared |
| TC-RS-HW-19 Pipeline reset at rest | One image per channel. Left in the processing path: a COMMIT of other valid values on `ocp0` and `ocp3`, the receive APID table entry of APID 0x030 (enabled, port 1, continuity check), the count 0x123 in the send APID table entry of APID 0x031, `CONFIG.ROUND_ROBIN` 1 of `spp0`. Left outside it: `WIN_CTRL` (disabled), `WIN_BASE` and `WIN_LAST` of window 3 of `rmap0`, `IRQ_ENA` of `edac0` 1, `DL_BC_INTERVAL` of `ofb0` 0x123; the lanes, `TGT_CNT_OK` of `rmap0` and the error registers of `ofb0`, `rmap0` and `edac0` read. Writes that `prst0` ignores: another value at `CTRL`, the two low bytes of the key at `CTRL` (byte enables 0011), the key at `STATUS`. The pipeline reset and the checks, a second pipeline reset and the checks again. Window 3, `IRQ_ENA` and `DL_BC_INTERVAL` restored, the configuration of TC-RS-HW-05 written again, one image per channel | Before: `IMAGES_DONE` of every compressor and `RX_PACKETS` and `TX_PACKETS` of `spp0` above 0. Each ignored write is answered with the status 0; `COUNT` and the table entry stay. After each reset: `COUNT` one more than before; both table entries hold the path defaults (enabled, port or destination 0, count 0), so does the send APID table entry of every output APID; `CONFIG`, `MAX_LENGTH` and the generics registers of `spp0` their values of the reset, `RX_PACKETS`, `TX_PACKETS` and `RX_LOSS` 0; every compressor counts 0 and its configuration registers, `IMAGE_X` to `LIMITS` included, give its generics, `CONTROL` to `NEXT_BLOCK` of `ocp0` and `ocp3` the values of the reset without a pending configuration; every error register of `spp0` and of the compressors reads 0. Outside: window 3, `IRQ_ENA` and `DL_BC_INTERVAL` as written, the link initialised with every lane active and the lanes as before, the counters of `TGT_CNT_OK` not below their values before, every error register of `ofb0`, `rmap0` and `edac0` as before. Afterwards the Packet Sequence Count of every output APID is 0, every image equals the model and the counters match |
| TC-RS-HW-20 Pipeline reset in the middle of an image | One scene image per channel (on all four channels; in the `sim` profile of the system testbench a small image on `ocp0` and `ocp3` after a COMMIT of its values); the far end sends the first half of the SDUs of each image (24 of 49 in the lab), waits until `RX_PACKETS` of `spp0` counts them all and reads channel 1 until it is quiet; then the pipeline reset, and channel 1 read until it is quiet again; then the configuration of TC-RS-HW-05 and one image per channel | Before the reset every Space Packet that came back is the next chunk of the compressed image of its channel, at most as many as the compressed image of the samples sent fills; after the reset no Space Packet of the half images follows, except the next chunk cut by the reset (a proper prefix of it and the byte 0x00 of the EEP beat, recorded). Every compressor counts 0 and holds its reset values; afterwards the Packet Sequence Count of every output APID is 0, every image equals the model and the counters match |
| TC-RS-HW-21 Pipeline reset with misconfigured compressors | On `ocp0` and `ocp3` a COMMIT of other valid values, then a COMMIT with a value out of range (the first one of TC-RS-HW-10) without the clear of `CFG_ERROR`; the pipeline reset; the configuration of TC-RS-HW-05; one image of the generics on each | Before the reset `STATUS` shows `CFG_ERROR` and `CFG_PENDING`; after it `STATUS` reads 0, `CONTROL` to `NEXT_BLOCK` the values of the reset and `IMAGE_X` to `LIMITS` the generics; each image equals the model image of the generics, not of the values committed before the reset |
| TC-RS-HW-22 Pipeline reset during traffic | One scene image per channel as in TC-RS-HW-20, the channels interleaved SDU by SDU; the far end sends the first k of the n SDUs, k from the seed and recorded, and the pipeline reset follows at once, while the channels compress; the far end then sends nothing and reads channel 1 until it is quiet; `DL_STATUS`, `ML_STATUS`, the lanes and the counters of `spp0` read; a second pipeline reset; the configuration of TC-RS-HW-05 and one image per channel | Per output APID every Space Packet that came back is the next one that the data sent can give (the chunks of a complete image exactly, those of an image in flight as far as its samples taken fill them), the last one possibly cut by the reset (recorded), none after it; RMAP answers, the link is initialised with every lane active; the counters of `spp0` are recorded (Space Packets in flight at the command are dropped or go to receive port 0). After the second reset the reset values as in TC-RS-HW-19; afterwards the Packet Sequence Counts start at 0, every image equals the model, the counters match and every error register still holds its baseline |
| TC-RS-HW-23 Fresh after the pipeline reset | The pipeline reset, then TC-RS-HW-02 to 07 again as a run that starts from the reset values; the image-size test cases TC-RS-HW-08 to 10 are covered by the normal run and add nothing after the reset | As after a new device image: TC-RS-HW-02 finds the generics in `IMAGE_X` to `LIMITS` of `ocp0` and `ocp3`, TC-RS-HW-05 finds the values of the reset in `CONTROL` to `NEXT_BLOCK` and commits nothing, and every output APID starts at the Packet Sequence Count 0; every test case passes; the records carry the name TC-RS-HW-23 and that of their test case |
| TC-RS-HW-13 Lane removal | With the link idle, `LANE_CTRL.TX_EN` and `RX_EN` of lane 3 of `ofb0` cleared; one image per channel; both set again; one image per channel | `ML_STATUS` with lanes 0 to 2 sending and receiving, aligned, lane 3 not Active; the images equal the model; lane 3 Active again and `ML_STATUS` with all lanes; the images equal the model; `ML_MISALIGNED`, `DL_RETRIES` with `DL_ERRORS.SEQUENCE` and `DL_SEQ_COUNT`, and the registers of lane 3 are recorded, no other error register moved; cleared |
| TC-RS-HW-17 End of run | Read every error register of every block (section 10) and every lane | Every error register reads 0 since the baseline of TC-RS-HW-01, `RXERR_COUNT` of every lane at most its baseline; the values, the lanes and the rate of TC-RS-HW-09 are recorded |
| TC-RS-HW-18 Repeated run | The test cases of this run before TC-RS-HW-18 run again on the same device, without the pipeline reset of TC-RS-HW-01 and without a new device image, as a second run of the script (`sw/refsys/systest.py`, `repeat_run`) | Every test case passes again; the records of the second run carry the name TC-RS-HW-18 and that of their test case |

The Space Packets do not mark the end of an image (system [README](../../../README.md#images-on-the-link)): the
script knows the length of every compressed image from the model, the aborted images included, and checks the cut
points between the chunks as well as their bytes.

### Repeated runs

Every run starts with the pipeline reset, which returns the processing path to its reset state. TC-RS-HW-18 runs the
test cases of the run again on the same device without it and without a new device image, as a second run of the
script does, and every one must pass again: the second run finds what the first one left in the system. The same
holds for a run of single test cases (`--tc`) without TC-RS-HW-01:

- Send side: the Space Packet node keeps the Packet Sequence Count of every APID in its send APID table until its
  reset. TC-RS-HW-05 reads the count of every output APID, records it, and the Space Packets of the run must continue
  from it (SPP 4.1.3.4.3).
- Receive side: TC-RS-HW-05 writes the entry of every input APID with `VALID` 0. The first Space Packet of the run
  then sets no loss indicator, whatever count it carries (OpenSPP, RE-DM-03), so the script numbers the Space Packets
  of every run from 0.
- Compressors with the runtime configuration: when `CONTROL` to `NEXT_BLOCK` of `ocp0` or `ocp3` do not hold the
  values of the reset, TC-RS-HW-05 commits the values of the generics, so that the images of the run compress with
  them, and records it. `IMAGE_X` to `LIMITS` show the values of the last image until the next image starts:
  TC-RS-HW-02 accepts there the values of an image of the earlier run, values in range, and records them.

The pipeline reset returns the processing path (the Space Packet node, the FIFOs, the compressors and the chunkers)
to its reset state without a new device image, and every run starts with it. After a run that stopped early, the next
run therefore needs no new device image when the stop left state only in the processing path: an image half sent in
a compressor, chunks in the buffers of the Space Packet node, a table entry or `CONFIG` of `spp0` (TC-RS-HW-16).
Program the device again when the stop may have left state outside it: after a stop in TC-RS-HW-11 (a register of
`ofb0`), TC-RS-HW-13 (lane 3 may be out of the link), TC-RS-HW-14 (an injected error may wait in a buffer of `ofb0`
or `rmap0`) or TC-RS-HW-15 (window 0 may be restricted), and when RMAP no longer answers.

TC-RS-HW-18 runs its second run without the pipeline reset, so that it still shows that a run passes on what an
earlier run left in the system.

### Pipeline reset

`prst0` (`olo_ft_reset_ctrl_axi` of Open Logic FT) resets the processing path on command: `spp0` through its data
path reset `DpRst`, the FIFOs `rxf0` to `rxf3`, the compressors `ocp0` to `ocp3` and the chunkers `chunk0` to
`chunk3` (the reset group of the Composer file). A write of the key 0x50495045 with all four byte enables to `CTRL`
(offset 0x04) is a command; any other write does nothing. The reset lasts 16 clock cycles and starts after the write
response of the command. `STATUS` (offset 0x08) shows `BUSY` and `COUNT`, the commands since the system reset. The
link, the RMAP target, the decoder and the ECC monitor are not reset: the link stays up and the reply of the command
arrives.

The software (`sw/refsys/systest.py`, `pipeline_reset`) reads `STATUS`, writes the key with a verified write of one
32-bit word and checks its reply, polls `STATUS` until `BUSY` is 0, checks that `COUNT` is one more than before and
records it, then polls `TABLE_STATUS` of `spp0` until both APID tables are initialised again. After the reset the
receive table routes every APID to receive port 0, as after the system reset, and the counts of the send table start
at 0: send no Space Packet on virtual channel 1 from the command until the routing is written again (TC-RS-HW-05 or
the test case that resets); the far end is part of the test setup, so this procedure controls it. A Space Packet that
arrives during the reset is dropped; one that arrives after the release and before the receive table is written goes
to receive port 0. The rest of a Space Packet that the reset interrupted is checked after the release as a packet of
its own; it is usually discarded and counted once, and goes to receive port 0 if it happens to form a valid packet. A
second pipeline reset with the link quiet returns the pipeline to its reset state.

TC-RS-HW-20 and 22 reset the processing path while it works. What comes back around such a reset is judged per output
APID against what the data sent can give: the chunks of a complete image exactly, those of an image in flight as far
as its samples taken fill them, and at most one Space Packet cut by the reset, the last one: a proper prefix of the
next chunk and the byte 0x00 of the EEP beat of `spp0`. The device run does not report the end marker; the test judges
the content.

| Requirement (system README) | Shown by |
| --- | --- |
| PR-01 command register, PR-09 key and ignored writes | TC-RS-HW-19 (the ignored writes, the command); every run (TC-RS-HW-01) |
| PR-02 the processing path is reset | TC-RS-HW-19 to 22 (`spp0` and the compressors read their reset values, also after a reset in the middle of an image and during traffic; the FIFOs and chunkers pass the images after it) |
| PR-03 the rest is not reset | TC-RS-HW-19 (the link, the lanes, window 3, `IRQ_ENA`, `DL_BC_INTERVAL`, the counters and error registers of `ofb0`, `rmap0` and `edac0`) |
| PR-04 one reset signal of 16 cycles | The generated top level (one signal `prst0_RstOut_s` to every member); the length: the testbench of the entity in Open Logic FT |
| PR-05 `BUSY` and the end of the reset | Every pipeline reset (TC-RS-HW-01, 19 to 23): `BUSY` 0 and the APID tables initialised before the next step |
| PR-06 `COUNT` | TC-RS-HW-01, 02, 19 to 23 |
| PR-07 a packet open on the link ends with an EEP | TC-RS-HW-20 and 22 record a Space Packet cut by the reset and check that nothing follows it (RMAP cannot place the command inside a packet); the testbench of OpenSPP covers `DpRst` while a packet is open |
| PR-08 two commands give one reset state | TC-RS-HW-19 and 22 (two commands, `COUNT` two more, the reset values after the second); a command during a running reset: the testbench of the entity |
| PR-10 the system reset resets the pipeline | The generated top level (`prst0.Rst` on the system reset); a run after a new device image reads `COUNT` 1 after TC-RS-HW-01 |
| PR-11 the far end is quiet from the command until the routing is written | This section; the test cases send no Space Packet in between; TC-RS-HW-22 resets while Space Packets may still arrive and returns the reset state with a second reset, the link quiet |

### When the link does not come up

As for spfi_encrypt (its procedure, section 8): record the link and lane states of port 1 in STAR-System, the LEDs of
the VCK190 and the reference clock (option, value read back, `results/build_info.txt`), correct what the records
show and run the script again; after the QSFP cable was unplugged or moved, reset the link of port 1 in STAR-System.
A lane of the system stays in Started for up to 3 ms per initialisation attempt, and its receiver resets at every
restart; TC-RS-HW-01 records the receiver resets once the link is up. The counts include every attempt before the
far end was up, and the CDR lock bit is not a usable indication (spfi_encrypt, section 8).

## 9. Records

Keep for every build and every test run, with the date:

| Item | Source |
| --- | --- |
| Commits of the repository and of the submodules | `results/build_info.txt`, also in the records of a run with `--image` |
| Build results | `results/timing_summary.rpt`, `results/utilization.rpt`, `results/utilization_hierarchical.rpt`, `results/methodology.rpt`, `results/drc.rpt`, `results/invalid_constraints.xdc` |
| Board state | Reference clock: option and the value read back; LEDs after programming, version of the STAR-System software |
| Link state | When the link did not come up: the link and lane states of port 1 in STAR-System |
| Test computer | The output of `--check-environment` |
| Test run | The command line and the directory that the run writes below `--results` (one per run, named after its date and time) |
| `steps.jsonl` | Every event of the run, one JSON object per line: the steps of every test case with the requirements they confirm, every register access, every wait for a register value (one event with its polls and the time it took), every checked value with its expected value, every check that failed, the state of the system after a failure, the configuration of the compressors, every image (samples, SDUs, compressed size, bits per sample, ratio, chunks, the comparison with the model and the decoding check with the largest error), the Space Packets of every exchange, the recorded values and the environment (versions, commits, the state of the working tree at the start and at the end) |
| `run.log` | The events that a reader follows, as text: all but the register reads and writes. The result of a test case counts its passing checks, which make no event of their own |
| `junit.xml` | The JUnit XML report of pytest, with the requirements of every test case and the system, profile, seed and commit of the run |
| `records_spfi_compress_<date>_<time>.json` | The records of the run: the date and time of the run, the profile and seed, the result of every test case (and those not run, with the reason), the recorded values (the lanes, the baseline and the values of the error registers, the rate of TC-RS-HW-09, the decoding check), the requirements per test case and per compressed image its test case, channel, dimensions, length, SHA-256 and the result of the decoding check; the bytes of an image only when it fails. It holds no host name |
| `report_spfi_compress.md` | The tables of the report, rendered from the records (`tools/render_records.py`) |

A failing test case is recorded with the text of the check that failed, which names the register and its fields, and
with the state of the system read right after the failure: the link, every lane and the error registers that hold a
value (snapshot events, section "State after a failure" of the report).

## 10. Coverage of the cores

The tables list per core the requirements that the test cases exercise on the board and those they do not, with the
reason. The IDs are those of the specifications of each core, written without the group of their row (`IF-01` in the
row LN of OpenFibre is `LN-IF-01`). "Traffic" stands for every test case with RMAP commands or images. The system
uses the configurations of its Composer file: a requirement of a feature that the system does not use, or that it
uses at the values of the reset only, is listed as not exercised.

### Error registers

TC-RS-HW-01 takes the baseline and TC-RS-HW-17 checks these registers (`sw/refsys/errorstate.py`); a test case that
provokes errors checks them before it clears them, TC-RS-HW-12 twice (restart check and traffic check, section 8):

| Block | Error registers | Recorded only |
| --- | --- | --- |
| `ofb0` | `DL_ERRORS`; `DL_RETRIES`, `DL_CRC16_COUNT`, `DL_CRC8_COUNT`, `DL_FRAME_COUNT`, `DL_SEQ_COUNT`; `VC_INPUT_OVERFLOW`, `VC_CREDIT_OVERFLOW`, `VC_FRAMING_ERROR`, `VC_RX_FRAMING_ERROR`; `ML_MISALIGNED`, `ML_ALIGN_TIMEOUTS`, `NI_RX_EMPTY_COUNT`; per lane `LANE_EVENTS`, `LANE_TIMEOUT_COUNT` and `LANE_STATUS.RXERR_COUNT` (a leaky counter: at most its baseline); `ECC_STATUS` and `ECC_COUNT` of channels 0 to 8 | `DL_ERRORS.BC_DISCARD` (broadcasts of the far end, which the system does not take), `VC_BW_OVER`, `VC_BW_UNDER`, `LANE_REASONS` |
| `rmap0` | `TGT_CNT_HDR`, `TGT_CNT_ERR1` to `TGT_CNT_ERR6`, `PKT_CNT.DISCARDED`, the error bits of `EVENTS`, `ECC_STATUS` and `ECC_COUNT` of channels 0 to 2 | `TGT_CNT_OK`, `TGT_CNT_OK2`, `PKT_CNT.USER`, `EVENTS.TGT_CMD` |
| `spp0` | `ERR_TX1` to `ERR_TX4`, `ERR_RX1` to `ERR_RX6`, the error bits of `EVENTS`, the overrun bits of `TABLE_STATUS`, `ECC_STATUS` and `ECC_COUNT` of monitor channels 0 to 7 | `LAST_ERROR`, `EVENTS.RX_LOSS` (TC-RS-HW-08 checks `RX_LOSS`) |
| `edac0` | `IRQ_STATUS`, the counters of channels 0 to 7 | |
| `ocp0` to `ocp3` | `ECC_CORRECTED`, `ECC_UNCORRECTABLE` | `IMAGES_ABORTED`, `SDU_ERRORS`, `SDUS_DISCARDED` (checked against the model in every test case with images) |

### OpenFibre (`ofb0`: 4 lanes, 2 virtual channels, LaneStart, broadcast port tied off, Irq open)

| Group | Exercised (test cases) | Not exercised (reason) |
| --- | --- | --- |
| LN | IF-01..06, INIT-01..07/10/11, TX-01..03, RX-01..04/06/07 (TC-RS-HW-01, traffic); INIT-03 restart (TC-RS-HW-12, 13) | INIT-08/09 (standby, loss of signal: no standby of the far end), TX-04, RX-05 (overflow), LB-01/02 (loopback, not used) |
| ML | IF, LM-08/11/14..17, DS-01..09/11, ENC-01..06, DEC-01..05, AL-01..08/10, CO-01..06 (traffic); LM-11..14 and AL-07..09: a lane leaves and rejoins (TC-RS-HW-13) | A lane that leaves during traffic (TC-RS-HW-13 takes it out between rounds of images); bypass, TxOnly and RxOnly lanes, hot-redundant lanes (LM-01/07/09/10/13, BP, DS-10/12/13); ENC-08 |
| DL | IF-01/03..05, VO-01/03..05, CR-01, MAC-01, TS-01..03/05, FA-01/03/04, SQ-01/03, ER-01/02/05/08/09, WI-01/02/04, SR, RE-01/02, VI-01/02/05, LR-01/02 (traffic); LR-01..05, VO-02, VI-04, ER-06, FA-05 (TC-RS-HW-12); RE-03, ER-03, SQ-02: a frame sent again after a double error (TC-RS-HW-14) | Broadcast (BO, BI-01, FA-02, WI-03: port tied off); quality of service QS-01..07 and CM at their values of the reset; TS-04/06 (no frame corruption by the far end); ST-01 |
| NI | IF-01/03, TX-01/02, RX-01 (traffic) | TX-03/04, RX-02..04, IF-02, SC-01 (no schedule set) |
| MG | IF, CF-01..03, PA-01..03, ST-01/02/04..07, VN-01, ED-01..03 (TC-RS-HW-01, 02, 11, 12, 14, 17) | ST-03 interrupt (Irq open: `IRQ_MASK` storage only), PR-01..03 PRBS, PL-01/02 loopback |
| PA | IF-01..04, SE-01/02, SY-01, CC-01, CK-01, RS-01..04, ST-01..03 (TC-RS-HW-01, traffic); RS-04 at a restart (TC-RS-HW-12, 13) | LB-01, PR-01, the fault paths RS-05/06; MD (requirements of the simulation model) |
| CORE | IF-01, CK-01/02, RS-01, CC-01, ML-01, PL-02/04..08, SY-01/04 (traffic); SY-02 (TC-RS-HW-13); ED-01/02 (TC-RS-HW-14) | SY-03, FT-01, PL-01/03; CC-02 cannot occur (CoreClk = LaneClk); PF-01: the system takes less than the capacity of the link (its four compressors, section Throughput of the README); TC-RS-HW-09 records the rate |
| Memories (`ECC_INJECT`) | Single errors on channels 0 to 3 and 6 to 8; double errors on channels 6 and 7 (TC-RS-HW-14) | Channels 4 and 5 (broadcast buffers: port tied off); double errors on channels 0 to 3 (a link reset or packets that end with an EEP, which the transport does not report) |

### OpenRMAP (`rmap0`: target only; Initiator_g, Passthrough_g and ExtAuth_g false; Irq open)

| Group | Exercised (test cases) | Not exercised (reason) |
| --- | --- | --- |
| TG-IF, TG-RX, TG-TX | IF-01..03, RX-01, RX-05, TX-01..04 (traffic); RX-02/03/06 discards, TX-02 Reply Address fields of 8 and 12 bytes (TC-RS-HW-15) | IF-04 (ExtAuth_g false); IF-05 (indication port open: seen through `TGT_LAST`); RX-04 and every case with an EEP (the transport sends packets with an EOP only) |
| TG-AU | AU-01..08 (TC-RS-HW-03, 15) | The cases with an EEP |
| TG-EX | EX-01/04 (traffic); EX-02/03/05/07/08 (TC-RS-HW-15); EX-06 double error (TC-RS-HW-14) and an error response of the memory at 0x90000 (TC-RS-HW-15) | |
| CO | IF-01, DM-01/05, MX-01, NO-01 (traffic); DM-04 a CPTP packet on the channel of RMAP (TC-RS-HW-15) | IF-02 (no passthrough), DM-03 (no initiator) |
| MG | IF-01/02, RF-01/03..05/07 (TC-RS-HW-02, 03, 04, 15); ED-01/02 (TC-RS-HW-14) | RF-06 interrupt (Irq open) |
| IN | | All: the system has no initiator |
| Memories (`ECC_INJECT`) | Single errors on channels 0 to 2; a double error on channel 0 (TC-RS-HW-14) | Double errors on channels 1 and 2 (a read reply that ends with an EEP) |

### OpenSPP (`spp0`: Octet String Service on every port, one destination, path defaults, Irq and Err open)

| Group | Exercised (test cases) | Not exercised (reason) |
| --- | --- | --- |
| RE | IF-01..03, RC-01, DM-01..03, EX-01 (traffic, TC-RS-HW-08); RC-02, DM-01 discards, DM-02 Sequence Flags (TC-RS-HW-16); FT-01 (TC-RS-HW-14) | The EEP code 0x10; a secondary header on input |
| EN | RX-01/02, TX-01/02, IF-02 (traffic); RX-03 discards of the CPTP header (TC-RS-HW-16) | The Target Logical Address check (`TLA_CHECK` 0); EEP |
| SE | IF-01/02/04, BF-01, AS-01/02/04 (traffic; the header fields in TC-RS-HW-06); MX-01 round robin (TC-RS-HW-16); AS-05 (TC-RS-HW-14) | The rejection at `MAX_LENGTH` (0x01: an output chunk would be lost); the Packet Service (IF-03, BF-03, AS-03); BF-04 (the user signals of the send ports are tied) |
| MG | TB-01/02, CN-01/02, CF-01..03, EV-01, FT-01/02 (TC-RS-HW-05, 14, 16) | Interrupt (Irq open) |
| CO, TB, PK | SY-01/02/04/08 and TB-FN-01: the counts wrap from 16383 to 0, the tables preset, round robin (TC-RS-HW-16); RS-01/02/12: `DpRst` returns the registers and both APID tables to their reset values while the link stays up (TC-RS-HW-19 to 23); RS-09..11: `DpRst` while the channels work, the send ports start again at an SDU, the link input and the receive ports recover (TC-RS-HW-20, 22) | Services and paths that the system does not configure; `DpRst` while a packet is open (CO-RS-03 to 06, the EEP): recorded when it occurs (TC-RS-HW-20, 22), not required, since RMAP cannot place the command inside a packet; the testbench of OpenSPP covers it |
| Memories (`ECC_INJECT`) | Single errors into the receive data buffer, descriptor and table and the send data buffer, descriptor and table; a double error into the receive descriptor (TC-RS-HW-14) | Double errors into the send data buffers (packets that end with an EEP), the send descriptors and tables (an output chunk lost) and the receive data buffer and table |

### OpenCompact (`ocp0` to `ocp3`: the four configurations of the system README)

| Group | Exercised (test cases) | Not exercised (reason) |
| --- | --- | --- |
| Predictor PR | IF-01/03, FR-01, LS-02/04, PD-03, QU-01, MP-01, TP-01/02, RC-01..03 (TC-RS-HW-06 to 10); RP-01 (M of every image on `ocp0`), RP-02 (log2 t_inc, vmin and vmax of every image) (TC-RS-HW-10) | D other than 16 and signed samples, P other than 3, wide column sums (LS-03), custom weights and exponent offsets, relative and band-dependent limits, other damping and offset, the stride order (TP-03, FR-02, RC-04): not in the four configurations |
| Coder EC | SA-01..03, HY-01..04, BA-01..03, IF-01, RC-01 (TC-RS-HW-06 to 10); RP-01 (Umax, gamma0, gamma\* and K of every image on `ocp0`, Umax, gamma0 and gamma\* on `ocp3`; TC-RS-HW-10) | Restricted codes, J other than 16, the accumulator table; RP-02 (r of every image: the block-adaptive `ocp2` has no runtime parameters) |
| Core CO | IF-01/02, HD-01/02/04..08, PK-01..03, FR-02..05/08/09, RC-01..03/05, RP-01/03 (TC-RS-HW-06, 08, 10); RS-01 a reset aborts an image in progress and the next image compresses from the initial state (TC-RS-HW-19 to 22) | IF-03/04 memory errors (no injection path in the system); FR-06 (Ev_ImageError open); FR-07 (periodic updating); RC-07 and RP-02 (the MIB refuses values out of range instead); RC-06 resources; CF (elaboration) |
| Channel CH, input adapter IA | CH-IF-01..04, FN-01..03, RC-01, RP-01 (TC-RS-HW-10), the error scenarios of a lost SDU and of a lost last SDU (TC-RS-HW-08); IA-IF, FN-01..05, ER-01..03; CH-RS-01 a reset aborts the image in progress and clears the counters and a pending configuration (TC-RS-HW-19 to 22); IA-ER-04 after a reset the next SDU starts a new image (TC-RS-HW-20, 22) | The other scenarios of the channel table (faulty SDUs, early and missing end marks); container sizes other than 2 bytes |
| MIB MB | IF-02, ID-01, GN-01, CN-01/02, RC-01..05, RP-01..04 (TC-RS-HW-02, 07, 10); RS-01 (TC-RS-HW-19) | Counter saturation, unused addresses |
| Memories PR-FT, EC-FT | The counters read 0 (TC-RS-HW-07, 17) | Correction on the board: the system has no path to inject errors into the compressors |

The decoding check adds a second check to the comparison with the model: the compressed images of the board decode
to the images sent, equal on the lossless channels and within the maximum error of every sample on `ocp3`.

### Open Logic FT (entities in the system and inside the cores)

| Entity | Where | Exercised (test cases) | Not exercised (reason) |
| --- | --- | --- | --- |
| `olo_ft_fifo_sync` | `rxf0` to `rxf3`, the buffers of the compressors, the retry buffer of `ofb0`, `rmap0`, the descriptors of `spp0` | Data path (traffic); correction and counting in `ofb0`, `rmap0`, `spp0` (TC-RS-HW-14) | Correction in `rxf0` to `rxf3` and in the compressors (no injection path) |
| `olo_ft_fifo_async` (SyncTmr_g) | The crossings of `ofb0` between the lane clock and `Clk_sys` | Data path, crossings; correction (TC-RS-HW-14) | TMR voting (not observable) |
| `olo_ft_fifo_packet` | The receive buffer of `ofb0`, the send and receive data of `spp0` | Data path; correction (TC-RS-HW-14) | |
| `olo_ft_ram_sdp_scrub` | The retry buffer RAM of `ofb0`, the APID tables of `spp0` | Data path; repair counted by the scrubber (TC-RS-HW-14) | |
| `olo_ft_ram_sdp` | The memories of the predictors and coders of the compressors | Data path, every image equals the model | Correction (no injection path) |
| `olo_ft_axi_master_full` | `rmap0` | Every RMAP command; an error response (TC-RS-HW-15) | |
| `olo_ft_reset_ctrl_axi` | `prst0` | The command, the ignored writes, `BUSY` and `COUNT` (TC-RS-HW-01, 02, 19 to 23) | A command during a running reset and during the system reset (a second command cannot reach `prst0` within 16 cycles; the testbench of the entity covers both) |
| `olo_ft_ecc_monitor` (inside the cores) | `ofb0` (9 channels), `rmap0` (3), `spp0` (8) | Counters and the channel select (TC-RS-HW-14, 17) | `DedSticky`, interrupts (open) |
| `olo_ft_ecc_monitor_axi` | `edac0` | `INFO`, `IRQ_ENA` (TC-RS-HW-02, 03, 15), the counters read 0 and clear (TC-RS-HW-01, 17) | Counting (no injection into the compressors and `rxf0` to `rxf3`); Irq (open) |
| `olo_base_cc_*`, `olo_base_reset_gen`, `olo_intf_sync` (SyncTmr_g) | `ofb0`, `pa0`, the top level | Used by every test case | TMR voting |
