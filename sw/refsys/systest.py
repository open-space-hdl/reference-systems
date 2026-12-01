"""Parts of the system tests that every reference system with a SpaceFibre link and RMAP shares.

The hardware test of a system (systems/<system>/sw/hardware_test.py) tests the system from the far end of its
SpaceFibre link: RMAP over one channel of the test equipment, Space Packets over another. This module holds what does
not depend on the processing of the system:

- the facts that every such system has in its Composer file: the SpaceFibre port, the RMAP node, the Space Packet
  node, the ECC monitor, the register banks of the exported header and, in a system that encrypts, the framers and
  AES-GCM cores (System);
- the channels and addresses of the test set-up (Setup) and the register access over RMAP (Registers);
- the key slots of the AES-GCM cores (load_slot, query_slot);
- the test cases TC-RS-HW-01 to TC-RS-HW-03 (link, identification, RMAP), TC-RS-HW-04 (commands of several words)
  of the systems that encrypt, and the steps of TC-RS-HW-05 (configuration) and TC-RS-HW-07 (counters) that the
  systems take;
- the drain of the channels and the run of a list of test cases.

The register maps of the cores come from their headers (cores/<core>/sw/<prefix>_regs.h).
"""

import argparse
import contextvars
import importlib
import json
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from refsys import errorstate, rmap, steplog
from refsys.composer import SystemFile, instance_of
from refsys.regs import RegisterMap
from refsys.transport import TransportError

ROOT = Path(__file__).resolve().parents[2]
CORES = ROOT / "cores"
SPP = RegisterMap(CORES / "openspp" / "sw" / "spp_regs.h", "SPP")
OCR = RegisterMap(CORES / "opencrypto" / "sw" / "ocr_regs.h", "OCR")
OFB = RegisterMap(CORES / "openfibre" / "sw" / "ofb_regs.h", "OFB")
OMAP = RegisterMap(CORES / "openrmap" / "sw" / "omap_regs.h", "OMAP")
OCP = RegisterMap(CORES / "opencompact" / "sw" / "ocp_regs.h", "OCP")
# the register map of a register window, by the prefix of its instance name
WINDOW_MAPS = {"spp": SPP, "ocr": OCR, "ofb": OFB, "rmap": OMAP, "ocp": OCP}

# the step log of the run that is going on: checks and records go to it (steplog.NULL outside a run)
ACTIVE_LOG: contextvars.ContextVar = contextvars.ContextVar("steplog", default=steplog.NULL)

# The receive error codes of the Space Packet node with their counters (OpenSPP register map, LAST_ERROR and
# ERR_RX1 to ERR_RX6: two 16-bit counters per register, the lower code in bits 15:0)
SPP_RX_ERRORS = {0x10: ("ERR_RX1", "EEP"), 0x11: ("ERR_RX1", "PROTOCOL_ID"), 0x12: ("ERR_RX2", "RESERVED"),
                 0x13: ("ERR_RX2", "ADDRESS"), 0x14: ("ERR_RX3", "SHORT"), 0x15: ("ERR_RX3", "VERSION"),
                 0x16: ("ERR_RX4", "LENGTH"), 0x17: ("ERR_RX4", "OVERSIZE"), 0x18: ("ERR_RX5", "IDLE"),
                 0x19: ("ERR_RX5", "NO_PATH"), 0x1A: ("ERR_RX6", "FLAGS"), 0x1B: ("ERR_RX6", "BUFFER")}

# olo_ft_ecc_monitor_axi (register map of its Open Logic documentation): INFO, IRQ_ENA, counters of channel ch
EDAC_INFO, EDAC_IRQ_ENA, EDAC_CNT = 0x00, 0x0C, 0x10

# Known issue of OpenFibre v0.1.4 in simulation: VC_BW_OVER and VC_BW_UNDER of the SpaceFibre port hold 'U' until the
# status of the core has crossed into the management clock domain, which happens only after the lane clock of the
# simulated transceiver starts; a read puts 'U' into the RMAP reply and its CRC, and the reply never arrives. Writing
# ones clears both flags (write-one-to-clear). On hardware the flags start at 0 (clear_bw_flags).
BW_FLAGS = ("VC_BW_OVER", "VC_BW_UNDER")

# After the pipeline reset of a recovery (recover) a system that encrypts loads every key again with the counter after
# the last chunk that the test cases expected plus this gap: more chunks than any test case sends, so that no counter
# is used twice whatever the failed test case left in flight (PR-12)
RECOVERY_COUNTER_GAP = 1 << 20

LANE_ACTIVE = 7           # LANE_STATUS.STATE of an active lane (OpenFibre register map)
LINK_INITIALISED = 3      # DL_STATUS.LINK_STATE of an initialised link

# Packets left on the channels by an earlier run: a channel is empty when no packet arrives within DRAIN_TIMEOUT
# seconds; one that still delivers after DRAIN_LIMIT packets does not empty
DRAIN_TIMEOUT = 0.5
DRAIN_LIMIT = 10000

# Registers of the AES-GCM core that the test accesses with one command each
OCR_INFO = ("ID", "GENERICS", "GENERICS2", "RELEASE_BYTES")
OCR_IV = ("IV_FIXED", "IV_COUNT_LO", "IV_COUNT_HI")
OCR_SLOT = ("SLOT_STATUS", "SLOT_FIXED", "SLOT_COUNT_LO", "SLOT_COUNT_HI")

# Error counters of the AES-GCM core, 0 after a run without errors
OCR_ERRORS = errorstate.OCR_ERRORS

# The pipeline reset controller olo_ft_reset_ctrl_axi (Open Logic FT 4.7.0-ft.12, doc/ft/olo_ft_reset_ctrl_axi.md),
# which has no C header: ID; CTRL, where a write of the key (Key_g) with all four byte enables is a command and any
# other write does nothing; STATUS with BUSY in bit 0 while the reset is applied and COUNT, the commands since the
# system reset, in bits 31:16 (saturating). The reset of the group starts after the write response of the command.
PRST_ID, PRST_CTRL, PRST_STATUS = 0x00, 0x04, 0x08
PRST_ID_VALUE = 0x52535401     # "RST" and version 1 of the register map
PRST_BUSY = 0x1
PRST_COUNT_SHIFT, PRST_COUNT_MAX = 16, 0xFFFF
PRST_REGISTERS = {PRST_ID: "ID", PRST_CTRL: "CTRL", PRST_STATUS: "STATUS"}

# The fields of WIN_CTRL of the RMAP target that a test case writes into a disabled window: all but ENABLE (OpenRMAP
# register map)
WIN_CTRL_WRITTEN = (OMAP.field("WIN_CTRL", "LAST_EXT", 0xFF) | OMAP.field("WIN_CTRL", "BASE_EXT", 0xFF)
                    | sum(OMAP.field("WIN_CTRL", f, 1) for f in ("READ", "WRITE", "VERIFIED_ONLY", "RMW", "SINGLE")))
WIN_ENABLE = OMAP.field("WIN_CTRL", "ENABLE", 1)


class System:
    """What every system test needs to know about its system, from its Composer file and the header of its register
    banks. A system adds its channels (channel()) from the receive ports of the Space Packet node."""

    def __init__(self, path: Path, banks: RegisterMap):
        f = self.file = SystemFile(path)
        self.node = f.instance_of_block("openspp/spp_core")
        self.rmap = f.instance_of_block("openrmap/omap_core")
        self.rmap_windows = f.generic(self.rmap, "Windows_g")
        self.port = f.instance_of_block("openfibre/ofb_core")
        self.lanes = f.generic(self.port, "NumLanes_g")
        self.num_vcs = f.generic(self.port, "NumVc_g")
        # virtual channels of the SpaceFibre port: the RMAP node behind its N-Char bridge, the Space Packet node
        vcs = {instance_of(f.connection_from(f"{self.port}.M_Vc[{k}]")["to"]): k
               for k in range(f.generic(self.port, "NumVc_g"))}
        self.rmap_vc = vcs[f.instance_of_block("openspp/spp_nchar")]
        self.spp_vc = vcs[self.node]
        self.ecc = f.instance_of_block("olo/olo_ft_ecc_monitor_axi")
        # the pipeline reset controller, its key and the members of its reset group (the processing path)
        self.reset = f.instance_of_block("olo/olo_ft_reset_ctrl_axi")
        self.reset_key = generic_value(f.generic(self.reset, "Key_g"))
        self.pipeline = f.reset_group(f"{self.reset}.RstOut")
        constants = banks.constants()
        self.windows = {n.removesuffix("_BASE").lower(): v for n, v in constants.items() if n.endswith("_BASE")}
        self.ids = {n.removesuffix("_ID").lower(): v for n, v in constants.items() if n.endswith("_ID")}
        channel = f"{self.ecc.upper()}_CH_"
        # names of the channels of the ECC monitor in channel order, for example FRM0_ECC_0
        self.ecc_names = [n.removeprefix(channel) for n, _ in sorted(
            ((n, v) for n, v in constants.items() if n.startswith(channel)), key=lambda item: item[1])]
        # bytes of a chunk of the framers, in a system that encrypts
        framers = f.instances_of("opencrypto/ocr_framer")
        self.chunk_bytes = f.generic(framers[0], "ChunkBytes_g") if framers else None
        self.rx_buffer_bytes = f.generic(self.node, "RxBufferBytes_g")
        self.ecc_channels = len(self.ecc_names)
        self.ecc_info = f.generic(self.ecc, "Channels_g") | (f.generic(self.ecc, "CounterWidth_g") << 8)
        self.channels = [self.channel(f, port) for port in range(f.generic(self.node, "NumRx_g"))]

    def channel(self, f: SystemFile, port: int):
        """The processing channel behind receive port `port` of the Space Packet node."""
        raise NotImplementedError

    def id_offsets(self) -> dict[str, int]:
        """The offset of the identification register of every block with an identification, in its register map."""
        return ({self.node: SPP.ID, self.rmap: OMAP.ID, self.port: OFB.ID, self.reset: PRST_ID}
                | {c.core: OCR.ID for c in self.cores()})

    def cores(self) -> list:
        """The channels with an AES-GCM core (attribute core): all channels of a system that encrypts, none of one
        that does not."""
        return [c for c in self.channels if getattr(c, "core", None)]

    def base(self, instance: str) -> int:
        return self.windows[instance]

    def decoded_bytes(self) -> int:
        """The bytes of addresses that the AXI-Lite decoder tells apart: it takes the port from the log2ceil(Ports_g)
        address bits above the window of a port and ignores the bits above them, so the map repeats every
        decoded_bytes() bytes (Open Logic, olo_axi_lite_decoder)."""
        decoder = self.file.instances_of("olo/olo_axi_lite_decoder")[0]
        ports = self.file.generic(decoder, "Ports_g")
        return 1 << (self.file.generic(decoder, "PortAddrWidth_g") + (ports - 1).bit_length())

    def unmapped_address(self) -> int | None:
        """The first address after the register windows of the system, where the AXI-Lite decoder answers DECERR;
        None when every port index of the decoder is a port (Ports_g a power of two): then every address reaches a
        register window (decoded_bytes)."""
        decoder = self.file.instances_of("olo/olo_axi_lite_decoder")[0]
        address = max(self.windows.values()) + (1 << self.file.generic(decoder, "PortAddrWidth_g"))
        return address if address < self.decoded_bytes() else None

    def error_registers(self) -> list:
        """The error and memory error registers of the SpaceFibre port, the RMAP target, the Space Packet node, the
        ECC monitor and, in a system that encrypts, the AES-GCM cores (refsys.errorstate); a system adds those of its
        own blocks."""
        return (errorstate.ofb_registers(OFB, self.port, self.base(self.port), self.lanes, self.num_vcs)
                + errorstate.omap_registers(OMAP, self.rmap, self.base(self.rmap))
                + errorstate.spp_registers(SPP, self.node, self.base(self.node))
                + errorstate.edac_registers(self.ecc, self.base(self.ecc), self.ecc_channels)
                + [r for c in self.cores() for r in errorstate.ocr_registers(OCR, c.core, self.base(c.core))])


def generic_value(value, width: int = 32) -> int:
    """The value of a generic of the Composer file as a number: an integer, a boolean, a bit or a bit string literal
    ('1', x"FE", "0110") or an aggregate (others => '1') of width bits."""
    if isinstance(value, bool) or isinstance(value, int):
        return int(value)
    text = str(value).strip()
    if text.startswith("(others"):
        return (1 << width) - 1 if "'1'" in text else 0
    text = text.strip("'")
    if text[:1] in "xX" and text[1:2] == '"':
        return int(text[2:-1].replace("_", ""), 16)
    return int(text.strip('"').replace("_", ""), 2)


def generic_words(f: SystemFile, s: System) -> dict[str, dict[str, int]]:
    """The registers that report the generics of the SpaceFibre port, the RMAP target and the Space Packet node, from
    the generics of the Composer file (register maps of OpenFibre, OpenRMAP and OpenSPP): {instance: {register:
    value}}."""
    ofb, omap, spp = f.generics(s.port), f.generics(s.rmap), f.generics(s.node)
    initiator = generic_value(omap["Initiator_g"])
    rmap_generics = (OMAP.field("GENERICS", "TARGET", generic_value(omap["Target_g"]))
                     | OMAP.field("GENERICS", "INITIATOR", initiator)
                     | OMAP.field("GENERICS", "PASSTHROUGH", generic_value(omap["Passthrough_g"]))
                     | OMAP.field("GENERICS", "EXT_AUTH", generic_value(omap["ExtAuth_g"]))
                     | OMAP.field("GENERICS", "WINDOWS", omap["Windows_g"])
                     | OMAP.field("GENERICS", "WORD_BYTES", omap["AxiDataWidth_g"] // 8))
    if initiator:  # without the initiator omap_core reads 0 in these fields (OpenRMAP register map, GENERICS)
        rmap_generics |= (OMAP.field("GENERICS", "TRANSACTIONS", omap["Transactions_g"])
                          | OMAP.field("GENERICS", "TGT_ADDR_BYTES", omap["TgtAddrBytes_g"]))
    ports = (1 << spp["NumTx_g"]) - 1, (1 << spp["NumRx_g"]) - 1
    return {
        s.port: {"GENERICS": OFB.field("GENERICS", "NUM_LANES", ofb["NumLanes_g"])
                 | OFB.field("GENERICS", "NUM_VC", ofb["NumVc_g"])},
        s.rmap: {"GENERICS": rmap_generics,
                 "BUFFERS": OMAP.field("BUFFERS", "VERIFY_BYTES", omap["BufferBytes_g"])
                 | OMAP.field("BUFFERS", "CHUNK_BYTES", omap["ChunkBytes_g"])},
        s.node: {"GENERICS": SPP.field("GENERICS", "NUM_TX", spp["NumTx_g"])
                 | SPP.field("GENERICS", "NUM_RX", spp["NumRx_g"])
                 | SPP.field("GENERICS", "NUM_DEST", spp["NumDest_g"])
                 | SPP.field("GENERICS", "SPW_ADDR_BYTES", spp["SpwAddrBytes_g"])
                 | SPP.field("GENERICS", "DATA_BYTES", spp["DataWidth_g"] // 8)
                 | SPP.field("GENERICS", "ENCAPSULATION", generic_value(spp["Encapsulation_g"])),
                 "SERVICES": SPP.field("SERVICES", "TX_OCTET", generic_value(spp["TxOctetString_g"], 16) & ports[0])
                 | SPP.field("SERVICES", "RX_OCTET", generic_value(spp["RxOctetString_g"], 16) & ports[1]),
                 "TX_BUFFER": spp["TxBufferBytes_g"], "RX_BUFFER": spp["RxBufferBytes_g"]},
    }


def encryption(f: SystemFile, framer: str) -> dict:
    """AES-GCM core, APID of the send port and key slot of the framer `framer`, and the key slots of the core."""
    core = instance_of(f.connection_from(f"{framer}.M_Out")["to"])
    send = f.connection_from(f"{core}.M_Out")
    return {"framer": framer, "core": core, "output_apid": send["sideband"]["apid"],
            "slot": f.tie_off(f"{framer}_Cfg_Slot_s", "slot"), "key_slots": f.generic(core, "NumKeys_g")}


@dataclass(frozen=True)
class Setup:
    """Channels and addresses of the test set-up.

    The input Space Packets use the APIDs input_apid_base + i for processing channel i, while the system sends the
    encrypted chunks with the APIDs of its send ports (0 to 3, side band constants of the Composer file). The two
    ranges are kept apart on purpose: every Space Packet on virtual channel 1 is an input or an output by its APID
    alone, in the test and in a trace of the link.
    """

    rmap_channel: int = 0
    rmap_path: bytes = b"\x03"
    rmap_reply_path: bytes = b"\x01"
    spp_channel: int = 1
    system_tla: int = 0xFE     # Tla_g of the Space Packet node and logical address of the RMAP target
    far_end_tla: int = 0xFE    # Target Logical Address of destination 0 of the Space Packet node (reset value)
    input_apid_base: int = 0x10


class TestFailed(Exception):
    pass


def check(condition: bool, text: str) -> None:
    """A pass criterion: logged (a passing check at DEBUG, since its text describes the failure), TestFailed when it
    does not hold."""
    ACTIVE_LOG.get().check(bool(condition), text)
    if not condition:
        raise TestFailed(text)


def register_names(system: "System") -> dict[int, str]:
    """The name of every register of the register windows of a system, by address: <instance>.<register>, an
    element of a register array <instance>.<register>(<index>) (RegisterMap.registers), the registers of the ECC
    monitor with their channel counters CNT(<channel>), those of the pipeline reset controller (PRST_REGISTERS)."""
    names = {}
    for instance, base in system.windows.items():
        if instance == system.ecc:
            registers = {EDAC_INFO: "INFO", errorstate.EDAC_CTRL: "CTRL", errorstate.EDAC_IRQ_STATUS: "IRQ_STATUS",
                         EDAC_IRQ_ENA: "IRQ_ENA"}
            registers |= {EDAC_CNT + 4 * ch: f"CNT({ch})" for ch in range(system.ecc_channels)}
        elif instance == system.reset:
            registers = PRST_REGISTERS
        else:
            regs = WINDOW_MAPS.get(instance.rstrip("0123456789"))
            registers = regs.registers() if regs else {}
        names.update({base + offset: f"{instance}.{name}" for offset, name in registers.items()})
    return names


def register_map_of(name: str) -> tuple[RegisterMap | None, str]:
    """The register map and the register of a register name of register_names (ofb0.LANE_STATUS(2): OFB and
    LANE_STATUS); (None, register) for a block without a header."""
    instance, _, register = name.partition(".")
    return WINDOW_MAPS.get(instance.rstrip("0123456789")), register.split("(")[0]


def register_fields(name: str, mask: int) -> list[str]:
    """The fields of the register of a register name (register_names) that the bits of mask touch."""
    regmap, register = register_map_of(name)
    return regmap.covering(register, mask) if regmap else []


def hex_words(words: list[int]) -> str:
    return " ".join(f"{w:08X}" for w in words)


def consecutive(regmap: RegisterMap, names: tuple[str, ...]) -> int:
    """Address of the first of several registers that one command accesses; they must follow each other."""
    addresses = [getattr(regmap, name) for name in names]
    if addresses != list(range(addresses[0], addresses[0] + 4 * len(addresses), 4)):
        raise ValueError(f"the registers {', '.join(names)} are not consecutive")
    return addresses[0]


class Registers:
    """Register access of the system over RMAP."""

    def __init__(self, transport, setup: Setup, log: steplog.StepLog = steplog.NULL, names: dict | None = None):
        self.transport = transport
        self.setup = setup
        self.log = log                                  # every access is logged (read, write, wait)
        self.names = names or {}                        # register names by address (register_names)
        self.target = rmap.Target(logical_address=setup.system_tla, path=setup.rmap_path,
                                  reply_path=setup.rmap_reply_path)
        self.tid = 0
        self.polls = 0                                  # the reads of the last wait

    def next_tid(self) -> int:
        self.tid = (self.tid + 1) & 0xFFFF
        return self.tid

    def command(self, packet: bytes, tid: int, read: bool, target: rmap.Target | None = None) -> rmap.Reply:
        reply = self.transport.request(self.setup.rmap_channel, packet)
        return rmap.parse_reply(reply, target or self.target, tid, read=read)

    def read(self, address: int) -> int:
        return self.read_block(address, 1)[0]

    def read_block(self, address: int, words: int, quiet: bool = False) -> list[int]:
        """Reads consecutive registers with one command (incrementing address). quiet: no read event (the polls of
        wait, which writes one event for all of them)."""
        tid = self.next_tid()
        reply = self.command(rmap.read_command(self.target, address, 4 * words, tid), tid, read=True)
        check(reply.ok, f"read of {4 * words} bytes at {self.where(address)}: {rmap.status_text(reply.status)}")
        # the first byte of the data is the lowest address: little-endian byte lanes of the AXI4 bus
        values = [int.from_bytes(reply.data[i:i + 4], "little") for i in range(0, 4 * words, 4)]
        if not quiet:
            self.log.access("read", address, values, self.names.get(address, ""))
        return values

    def where(self, address: int, mask: int = 0) -> str:
        """An address for a text: the register name with the address, and the fields that mask touches."""
        name = self.names.get(address)
        if name is None:
            return f"0x{address:08X}"
        fields = register_fields(name, mask) if mask else []
        return f"{name}{'.' + '/'.join(fields) if fields else ''} (0x{address:08X})"

    def expect(self, address: int, expected: int, what: str = "", mask: int = 0xFFFFFFFF, quiet: bool = False) -> int:
        """Reads a register (one read, as read) and checks it under mask against the value expected; logged with
        both values. Returns the word read."""
        word = self.read(address)
        what = what or self.names.get(address, f"0x{address:08X}")
        self.log.expect(what, word & mask, expected & mask, quiet=quiet, address=address, mask=mask)
        if word & mask != expected & mask:
            raise TestFailed(f"{what}: 0x{word:08X}, expected 0x{expected:08X}"
                             + (f" under 0x{mask:08X}" if mask != 0xFFFFFFFF else ""))
        return word

    def write(self, address: int, value: int) -> None:
        self.write_block(address, [value])

    def write_block(self, address: int, words: list[int]) -> None:
        """Writes consecutive registers with one verified command (incrementing address)."""
        self.write_bytes(address, b"".join(w.to_bytes(4, "little") for w in words), list(words))

    def write_bytes(self, address: int, data: bytes, words: list[int] | None = None) -> None:
        """Writes bytes with one verified command (incrementing address): the first byte to the lowest address, so
        that a write of fewer than four bytes at a register reaches it with the byte enables of those bytes (OpenRMAP
        user guide, 8.1 and the endian order). words: the words of the log (default: the bytes as one number)."""
        tid = self.next_tid()
        reply = self.command(rmap.write_command(self.target, address, data, tid), tid, read=False)
        check(reply.ok, f"write of {len(data)} bytes at {self.where(address)}: {rmap.status_text(reply.status)}")
        self.log.access("write", address, list(words) if words is not None else [int.from_bytes(data, "little")],
                        self.names.get(address, ""))

    def wait(self, address: int, mask: int, value: int, timeout: float = 1.0) -> int:
        """Reads a register until it has value under mask, for at most timeout seconds. One wait event with the word,
        the polls and the time; the reads of the polls make no events of their own. On a timeout the check fails with
        the register and the fields of mask, the last word, the time and the polls. Returns the word."""
        start = time.monotonic()
        end = start + timeout
        polls = 0
        while True:
            word = self.read_block(address, 1, quiet=True)[0]
            polls += 1
            self.polls = polls
            if word & mask == value:
                seconds = time.monotonic() - start
                self.log.emit("wait", f"{self.where(address, mask)} = 0x{word:08X}, 0x{value:08X} under "
                              f"0x{mask:08X} after {polls} polls in {seconds:.3f} s", address=address, words=[word],
                              name=self.names.get(address, ""), mask=mask, value=value, polls=polls, seconds=seconds)
                return word
            check(time.monotonic() < end, f"{self.where(address, mask)} = 0x{word:08X} after {polls} polls in "
                  f"{time.monotonic() - start:.3f} s, expected 0x{value:08X} under 0x{mask:08X}")


@dataclass
class Context:
    """State of a test run that the test cases share: in a system that encrypts, the keys, fixed fields and first
    invocation counters of the channels and the key material of TC-RS-HW-04 (key_material). A system adds what its own
    test cases need."""

    system: System
    setup: Setup
    seed: int
    keys: list[bytes] = field(default_factory=list, kw_only=True)
    fixed: list[int] = field(default_factory=list, kw_only=True)
    counter: list[int] = field(default_factory=list, kw_only=True)
    test_key: bytes = field(default=b"", kw_only=True)
    test_fixed: int = field(default=0, kw_only=True)
    test_counter: int = field(default=0, kw_only=True)
    records: list[str] = field(default_factory=list, kw_only=True)
    baseline: dict[str, int] = field(default_factory=dict, kw_only=True)   # error registers after link-up
    current: str = field(default="", kw_only=True)                        # the test case that runs
    recorded: list[dict] = field(default_factory=list, kw_only=True)      # the records with their test case
    snapshots: list[dict] = field(default_factory=list, kw_only=True)     # the state read after a failure
    recoveries: list[dict] = field(default_factory=list, kw_only=True)    # the steps of every recovery (recover)
    # the last timed exchange of images: its Timing (transport.run_prepared) and the bytes sent and received
    transfer: dict = field(default_factory=dict, kw_only=True)
    selected: list = field(default_factory=list, kw_only=True)            # the test cases of the run, in order
    log: steplog.StepLog = field(default_factory=steplog.StepLog, kw_only=True)  # the step log of the run
    requirements: dict = field(default_factory=dict, kw_only=True)        # test case: requirements it confirms
    next_counter: dict[int, int] = field(default_factory=dict, kw_only=True)  # port: next invocation counter
    # the session step of TC-RS-HW-01 resets the pipeline (False: --no-pipeline-reset, the second run of TC-RS-HW-18)
    pipeline_reset: bool = field(default=True, kw_only=True)
    reset_count: int | None = field(default=None, kw_only=True)           # STATUS.COUNT after the last command
    # the test cases run on a processing path at its reset values (TC-RS-HW-23): the start values are those of the reset
    from_reset: bool = field(default=False, kw_only=True)
    # the profile of the system simulation: VC_BW_OVER and VC_BW_UNDER are cleared before their first read (BW_FLAGS)
    clear_bw_flags: bool = field(default=False, kw_only=True)
    bw_flags_cleared: bool = field(default=False, kw_only=True)          # they are cleared in this run


def rate_text(transfer: dict, samples: int, compressed: int, images: int) -> str:
    """The rate of a timed exchange of images (TC-RS-HW-09, Context.transfer): the time of the transfer alone, from the
    submission of its first operation to the arrival of its last packet, and the rates of the samples and of the link
    packets in both directions over it. Against the system model the time is that of the model and gives no rate."""
    return transfer_rate(transfer, f"{images} images, {samples} bytes of samples, {compressed} bytes compressed",
                         samples, "samples", "the images and packets")


def packet_rate_text(transfer: dict, packets: int, data: int, chunks: int) -> str:
    """The rate of a timed exchange of Space Packets that come back as encrypted chunks (TC-RS-HW-09 of a system that
    only encrypts, Context.transfer): as rate_text, with the rate of the packet data."""
    return transfer_rate(transfer, f"{packets} Space Packets, {data} bytes of packet data, {chunks} chunks", data,
                         "packet data", "the packets")


def transfer_rate(transfer: dict, head: str, payload: int, what: str, built: str) -> str:
    """The record of the rate of a timed exchange (Context.transfer): head, what was exchanged; the time of the
    transfer alone and over it the rate of payload bytes of what and of the link packets in both directions; built,
    what was built before the transfer."""
    t = transfer["timing"]
    text = f"{head}; transfer {t.wire_s:.3f} s from the first submission to the last packet received"
    if not t.device:
        return f"{text}: the far end is the system model, whose time is no rate of the system"

    def gbit(n: int) -> str:
        return f"{8 * n / t.wire_s / 1e9:.3f} Gbit/s"

    return (f"{text}: {gbit(payload)} of {what}, {gbit(transfer['sent'])} of link packets to the system and "
            f"{gbit(transfer['received'])} from it. Not timed: {built} built before, the conversion of "
            f"the {t.items} packets received ({t.convert_s:.3f} s) and the checks after")


def record(ctx: Context, text: str) -> None:
    """Records a value that is no pass criterion: printed, and kept in the context for the report of a system
    simulation."""
    ctx.records.append(text)
    ctx.recorded.append({"test": ctx.current, "text": text})
    ctx.log.emit("record", text)
    print(f"RECORD {text}")


def key_material(rng: random.Random, count: int) -> dict:
    """Keys, fixed fields and first invocation counters of `count` channels, then the key material of TC-RS-HW-04,
    drawn from rng in this order (fields of Context)."""
    keys = [rng.randbytes(32) for _ in range(count)]
    fixed = [rng.getrandbits(32) for _ in range(count)]
    counter = [rng.getrandbits(32) for _ in range(count)]
    # the counter of TC-RS-HW-04 fills both counter words and stays far from its last value
    return {"keys": keys, "fixed": fixed, "counter": counter, "test_key": rng.randbytes(32),
            "test_fixed": rng.getrandbits(32), "test_counter": rng.randrange(1 << 32, 1 << 63)}


def check_apids(system: System, setup: Setup) -> None:
    """The input APIDs of the set-up must not overlap the output APIDs of the system."""
    inputs = {setup.input_apid_base + c.port for c in system.channels}
    if inputs & {c.output_apid for c in system.channels}:
        raise ValueError("the input APIDs overlap the output APIDs of the system")


def load_slot(regs: Registers, core: int, key: bytes, fixed: int, counter: int, slot: int) -> None:
    """Loads a key slot with generated IVs (OpenCrypto user guide, programming sequence): the key words with one
    command, the fixed field and the first invocation counter with one command, then KEY_LOAD."""
    busy = OCR.field("STATUS", "BUSY", 1)
    regs.wait(core + OCR.STATUS, busy, 0)
    # key byte 4 n in bits 31:24 of KEY n
    regs.write_block(core + OCR.KEY(0), [int.from_bytes(key[i:i + 4], "big") for i in range(0, len(key), 4)])
    regs.write_block(core + consecutive(OCR, OCR_IV), [fixed, counter & 0xFFFFFFFF, counter >> 32])
    regs.write(core + OCR.KEY_LOAD, OCR.field("KEY_LOAD", "START", 1) | OCR.field("KEY_LOAD", "IV_GEN", 1)
               | OCR.field("KEY_LOAD", "SLOT", slot))
    regs.wait(core + OCR.STATUS, busy, 0)


def query_slot(regs: Registers, core: int, slot: int) -> list[int]:
    """SLOT_STATUS, SLOT_FIXED, SLOT_COUNT_LO and SLOT_COUNT_HI of a key slot, read with one command."""
    regs.write(core + OCR.SLOT_QUERY, slot)
    regs.wait(core + OCR.SLOT_STATUS, OCR.field("SLOT_STATUS", "PENDING", 1), 0)
    return regs.read_block(core + consecutive(OCR, OCR_SLOT), len(OCR_SLOT))


def loaded_slot(fixed: int, counter: int) -> list[int]:
    """What query_slot gives for a slot loaded with generated IVs that has not encrypted yet."""
    status = OCR.field("SLOT_STATUS", "VALID", 1) | OCR.field("SLOT_STATUS", "IV_GEN", 1)
    return [status, fixed, counter & 0xFFFFFFFF, counter >> 32]


def tc01_link(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-01: the link is up with all lanes, the SpaceFibre port answers over RMAP. Recorded for every lane: the
    receiver resets of the physical adapter and the initialisation timeouts since the reset, and the receiver status
    (OpenFibre user guide, receiver reset of ofb_pa_gty), which show how the lanes came up. Then the pipeline reset
    that starts every run (session_reset)."""
    port = ctx.system.port
    base = ctx.system.base(port)
    regs.expect(base + OFB.ID, ctx.system.ids[port], "ID of the SpaceFibre port")
    state = OFB.get("DL_STATUS", "LINK_STATE", regs.read(base + OFB.DL_STATUS))
    check(state == LINK_INITIALISED, f"DL_STATUS.LINK_STATE = {state}")
    for lane, state in enumerate(lane_records(regs, ctx)):
        check(state == LANE_ACTIVE, f"LANE_STATUS({lane}).STATE = {state}")
    session_reset(regs, ctx)


def session_reset(regs: Registers, ctx: Context) -> None:
    """Step of TC-RS-HW-01: the pipeline reset at the start of every run, after the check of the link and before the
    baseline of the error registers, so that the processing path starts from its reset state whatever an earlier run
    left in it (pipeline_reset). A run without it (--no-pipeline-reset, the second run of TC-RS-HW-18) records that it
    skipped it."""
    if not ctx.pipeline_reset:
        record(ctx, "pipeline reset at the start of the run: skipped")
        return
    pipeline_reset(regs, ctx, " at the start of the run")


def lane_records(regs: Registers, ctx: Context, when: str = "") -> list[int]:
    """Records for every lane the receiver resets of the physical adapter and the initialisation timeouts since they
    were last cleared, and the receiver status (OpenFibre user guide, receiver reset of ofb_pa_gty); returns the
    state of every lane. when: a prefix of the records."""
    port = ctx.system.port
    base = ctx.system.base(port)
    states = []
    for lane in range(ctx.system.lanes):
        status = regs.read(base + OFB.LANE_STATUS(lane))
        count = regs.read(base + OFB.LANE_TIMEOUT_COUNT(lane))
        states.append(OFB.get("LANE_STATUS", "STATE", status))
        record(ctx, f"{when}{port} lane {lane}: RX_RESETS {OFB.get('LANE_TIMEOUT_COUNT', 'RX_RESETS', count)}, "
               f"initialisation timeouts {OFB.get('LANE_TIMEOUT_COUNT', 'COUNT', count)}, "
               f"RXRESETDONE {OFB.get('LANE_STATUS', 'RX_RESET_DONE', status)}, "
               f"receiver reset in progress {OFB.get('LANE_STATUS', 'RX_RESET_BUSY', status)}, "
               f"CDR lock {OFB.get('LANE_STATUS', 'CDR_LOCK', status)}, "
               f"receiver electrical idle {OFB.get('LANE_STATUS', 'RX_ELEC_IDLE', status)}")
    return states


def baseline(regs: Registers, ctx: Context) -> None:
    """Step of TC-RS-HW-01: the baseline of the error registers of every block right after link-up (refsys.errorstate):
    the registers that hold a value are recorded, then all are cleared and read again: every error register reads 0,
    a leaky counter at most its first value, which stays its baseline."""
    items = ctx.system.error_registers()
    first = errorstate.read_state(regs, items)
    record(ctx, f"error registers after link-up, before the baseline clears them (no pass criterion): "
           f"{errorstate.nonzero(first)}")
    errorstate.clear_state(regs, items)
    ctx.baseline = errorstate.read_state(regs, items)
    problems = errorstate.unexpected(items, ctx.baseline, baseline=first)
    check(not problems, f"error registers that do not clear: {', '.join(problems)}")


def clear_bw_flags(regs: Registers, ctx: Context) -> None:
    """With Context.clear_bw_flags (the sim profile of the system simulation): VC_BW_OVER and VC_BW_UNDER of the
    SpaceFibre port are written with ones, once per run, before their first read (BW_FLAGS). Every test case that can
    be the first one of a run to read the flags calls this before it reads them; the run against the model does not
    show the 'U'. On hardware (the lab profile) it writes nothing."""
    if ctx.clear_bw_flags and not ctx.bw_flags_cleared:
        base = ctx.system.base(ctx.system.port)
        for name in BW_FLAGS:
            regs.write(base + getattr(OFB, name), 0xFFFFFFFF)
        ctx.bw_flags_cleared = True


def caused(regs: Registers, ctx: Context, label: str, expected: dict[str, int] | None = None,
           allowed: dict[str, int] | None = None, limits: dict[str, int] | None = None,
           baseline: dict[str, int] | None = None) -> dict[str, int]:
    """The end of a test case that provokes errors on purpose: the error registers it targets hold the expected
    values (expected: the error bits of the register, by name), those it may move hold any value in their allowed
    bits (allowed: bits by name, errorstate.ALL for any value), the counters with a bound count at most up to it
    (limits: the highest count by name), and every other error register is still 0 (a leaky counter at most its
    value in baseline, by default the baseline of TC-RS-HW-01). A register can be in both expected and allowed: its
    allowed bits may then be set besides the expected value (the bits of DL_ERRORS that a restart of the link sets
    besides FAR_END_LINK_RESET). The values are recorded, then every error register is cleared. Returns the values
    read: the baseline of a check that follows the clear (a leaky counter keeps the value read)."""
    items = ctx.system.error_registers()
    by_name = {r.name: r for r in items if isinstance(r, errorstate.Register)}
    state = errorstate.read_state(regs, items)
    record(ctx, f"{label} error registers: {error_record(state, expected or {}, allowed or {}, limits or {})}")
    for name, value in (expected or {}).items():
        got = state[name] & by_name[name].errors & ~(allowed or {}).get(name, 0)
        check(got == value, f"{name} 0x{state[name]:08X}, expected 0x{value:08X} in its error bits")
    over = [f"{name} {state[name]} (at most {limit})" for name, limit in (limits or {}).items()
            if state[name] > limit]
    check(not over, f"error registers above their bounds: {', '.join(over)}")
    targeted = (dict(allowed or {}) | {name: errorstate.ALL for name in expected or {}}
                | {name: errorstate.ALL for name in limits or {}})
    problems = errorstate.unexpected(items, state, targeted, ctx.baseline if baseline is None else baseline)
    check(not problems, f"error registers that the test case does not target: {', '.join(problems)}")
    errorstate.clear_state(regs, items)
    return state


def error_record(state: dict[str, int], expected: dict[str, int], allowed: dict[str, int],
                 limits: dict[str, int] | None = None) -> str:
    """The error registers at the end of a test case that provokes errors (caused), for its record: those it expects
    to hold a value, those it allows to move that do, the counters with a bound with their counts and bounds (only
    when there are such counters), and the others that hold a value (none when it passes)."""
    limits = limits or {}
    expects = ", ".join(f"{name} 0x{state.get(name, 0):08X}" for name in expected) or "none"
    moved = ", ".join(f"{name} 0x{state[name]:08X}" for name in allowed
                      if state.get(name) and name not in expected and name not in limits) or "none"
    bounded = ", ".join(f"{name} {state.get(name, 0)} (at most {limit})" for name, limit in limits.items())
    others = errorstate.nonzero({n: v for n, v in state.items()
                                 if n not in expected and n not in allowed and n not in limits})
    return (f"expected {expects}; allowed to move: {moved}; " + (f"bounded: {bounded}; " if limits else "")
            + f"others: {others}")


def check_link_state(regs: Registers, ctx: Context) -> None:
    """The SpaceFibre port reports the initialised link with all lanes: DL_STATUS (LINK_STATE, TX_READY), ML_STATUS
    (every lane sending and receiving data, aligned, no bypass) and the state of every lane (OpenFibre register
    map)."""
    s = ctx.system
    base = s.base(s.port)
    lanes = (1 << s.lanes) - 1
    status = regs.read(base + OFB.DL_STATUS)
    check(OFB.get("DL_STATUS", "LINK_STATE", status) == LINK_INITIALISED and OFB.get("DL_STATUS", "TX_READY", status),
          f"{s.port} DL_STATUS 0x{status:08X}: LINK_STATE 3 and TX_READY 1 expected")
    ml = regs.read(base + OFB.ML_STATUS)
    fields = {f: OFB.get("ML_STATUS", f, ml) for f in ("DATA_SENDING", "DATA_RECEIVING", "ALIGN_STATE", "BYPASS")}
    check(fields == {"DATA_SENDING": lanes, "DATA_RECEIVING": lanes, "ALIGN_STATE": 2, "BYPASS": 0},
          f"{s.port} ML_STATUS 0x{ml:08X}: {fields}")
    for lane in range(s.lanes):
        state = OFB.get("LANE_STATUS", "STATE", regs.read(base + OFB.LANE_STATUS(lane)))
        check(state == LANE_ACTIVE, f"{s.port} LANE_STATUS({lane}).STATE = {state}")


def await_rmap(regs: Registers, ctx: Context, attempts: int = 10) -> None:
    """Waits until the RMAP target answers again after a link reset: a request that times out or whose reply does not
    belong to it (a late reply of an earlier request) is followed by a drain of the channel and another request."""
    for attempt in range(attempts):
        try:
            regs.read(ctx.system.base(ctx.system.port) + OFB.DL_STATUS)
            if attempt:
                ctx.log.emit("note", f"the RMAP target answers again at request {attempt + 1} after the link reset",
                             attempts=attempt + 1)
            return
        except (TransportError, rmap.RmapError, TestFailed) as err:
            ctx.log.emit("note", f"RMAP request {attempt + 1} after the link reset: {err}", attempt=attempt + 1)
            drain(regs.transport, (ctx.setup.rmap_channel,), log=ctx.log)
    raise TestFailed(f"the RMAP target does not answer after {attempts} requests")


def check_generics(regs: Registers, ctx: Context) -> None:
    """The SpaceFibre port, the RMAP target and the Space Packet node report the generics of the Composer file in
    their registers (generic_words)."""
    s = ctx.system
    for instance, words in generic_words(s.file, s).items():
        regmap = {s.port: OFB, s.rmap: OMAP, s.node: SPP}[instance]
        for name, value in words.items():
            word = regs.read(s.base(instance) + getattr(regmap, name))
            check(word == value, f"{instance} {name}: 0x{word:08X}, expected 0x{value:08X}")


# TC-RS-HW-11: registers of the SpaceFibre port written and read back, with their writable bits (OpenFibre register
# map; IRQ_MASK with its documented fields), each back at its value of the reset afterwards
PORT_REGISTERS = (
    ("IRQ_MASK", OFB.field("IRQ_MASK", "DL_ERRORS", 0x1FFF) | OFB.field("IRQ_MASK", "LANE_EVENTS", 0xFF)
     | OFB.field("IRQ_MASK", "ECC_DED", 1) | OFB.field("IRQ_MASK", "ECC_SEC", 1)),
    ("DL_BC_INTERVAL", 0xFFFF), ("VC_IDLE_LIMIT", 0xFFFFFFFF), ("ECC_SELECT", 0xF), ("LANE_INIT_TIMEOUT", 0xFFFFFF))
# the values that LANE_INIT_TIMEOUT takes in TC-RS-HW-11 keep bit 23 set: a lane that would start in the meantime
# waits at least 2^23 words (54 ms at 156.25 MHz), never less than with the value of the reset
LONG_TIMEOUT = 1 << 23


def port_reset_values(ctx: Context) -> dict[str, int]:
    """The values of the reset of the registers of PORT_REGISTERS (OpenFibre register map)."""
    return {"IRQ_MASK": 0, "DL_BC_INTERVAL": 0x28, "VC_IDLE_LIMIT": 0x2625A, "ECC_SELECT": 0,
            "LANE_INIT_TIMEOUT": ctx.system.file.generic(ctx.system.port, "InitTimeoutWords_g")}


def tc11_port_registers(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-11: registers of the SpaceFibre port over RMAP: every register of PORT_REGISTERS reads its value of
    the reset, takes a random value, its complement and all ones in its writable bits with a verified write and reads
    each back, then is restored; the virtual network number of every VC (VC_CFG.VN, the other fields at their reset
    values) reads back as written, that of VC 0 reads 0 (MG-VN-01), and is restored."""
    s = ctx.system
    base = s.base(s.port)
    rng = random.Random(f"{ctx.seed} TC-RS-HW-11")
    reset = port_reset_values(ctx)
    for name, mask in PORT_REGISTERS:
        address = base + getattr(OFB, name)
        regs.expect(address, reset[name], f"{s.port} {name}, value of the reset")
        p = rng.getrandbits(32) & mask
        values = [p, ~p & mask, mask]
        if name == "LANE_INIT_TIMEOUT":
            values = [v | LONG_TIMEOUT for v in values]
        for value in values + [reset[name]]:
            regs.write(address, value)
            word = regs.read(address)
            check(word == value, f"{s.port} {name}: wrote 0x{value:08X}, read 0x{word:08X}")
    for vc in range(s.num_vcs):
        address = base + OFB.VC_CFG(vc)
        cfg = OFB.field("VC_CFG", "VN", vc) | OFB.field("VC_CFG", "PRIORITY", 3)
        regs.expect(address, cfg, f"{s.port} VC_CFG({vc}), value of the reset")
        vn = rng.randrange(1, 64)
        regs.write(address, OFB.field("VC_CFG", "VN", vn) | OFB.field("VC_CFG", "PRIORITY", 3))
        got = OFB.get("VC_CFG", "VN", regs.read(address))
        check(got == (0 if vc == 0 else vn), f"{s.port} VC_CFG({vc}).VN: wrote {vn}, read {got}")
        regs.write(address, cfg)
        regs.expect(address, cfg, f"{s.port} VC_CFG({vc}), restored")


def end_of_run(regs: Registers, ctx: Context) -> None:
    """Step of TC-RS-HW-17: every error and memory error register of every block still reads 0 since the baseline of
    TC-RS-HW-01, the leaky counters at most their baseline; the values and the lanes are recorded."""
    items = ctx.system.error_registers()
    state = errorstate.read_state(regs, items)
    record(ctx, f"error registers at the end of the run: {errorstate.nonzero(state)}")
    lane_records(regs, ctx, "end of the run: ")
    problems = errorstate.unexpected(items, state, baseline=ctx.baseline)
    check(not problems, f"error registers that counted since the baseline: {', '.join(problems)}")


def tc02_identification(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-02: every register window answers with the identification of its block; the pipeline reset
    controller is idle (STATUS.BUSY 0) and STATUS.COUNT is the count recorded by the pipeline reset of this run, or is
    recorded in a run without it."""
    s = ctx.system
    # the identification register of a block in its own register map, its value in the exported header
    offsets = s.id_offsets()
    expected = [(name, offsets[name], value) for name, value in s.ids.items()] + [(s.ecc, EDAC_INFO, s.ecc_info)]
    check(sorted(name for name, _, _ in expected) == sorted(s.windows), f"register windows {sorted(s.windows)}")
    for name, offset, value in expected:
        word = regs.read(s.base(name) + offset)
        check(word == value, f"{name}: 0x{word:08X}, expected 0x{value:08X}")
    status = regs.read(s.base(s.reset) + PRST_STATUS)
    check(not status & PRST_BUSY, f"{s.reset} STATUS 0x{status:08X}: BUSY")
    count = status >> PRST_COUNT_SHIFT
    if ctx.reset_count is None:
        record(ctx, f"{s.reset} STATUS.COUNT {count}, no pipeline reset in this run before TC-RS-HW-02")
    else:
        check(count == ctx.reset_count, f"{s.reset} STATUS.COUNT {count}, expected {ctx.reset_count}")


def tc03_rmap(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-03: verified write and read back; a command with a wrong key is rejected."""
    address = ctx.system.base(ctx.system.ecc) + EDAC_IRQ_ENA
    for value in (0x3, 0x1, 0x0):
        regs.write(address, value)
        regs.expect(address, value, "IRQ_ENA of the ECC monitor, read back")
    wrong = rmap.Target(logical_address=regs.target.logical_address, key=regs.target.key ^ 0x5A,
                        path=regs.target.path, reply_path=regs.target.reply_path)
    tid = regs.next_tid()
    packet = rmap.read_command(wrong, ctx.system.base(ctx.system.port) + OFB.ID, 4, tid)
    reply = regs.command(packet, tid, read=True, target=wrong)
    check(reply.status == 3, f"wrong key gives status {reply.status} ({rmap.status_text(reply.status)})")


def tc04_multi_word(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-04: commands of several words: a read gives the words of single reads, the words of a write arrive
    in their registers."""
    ch = ctx.system.channels[0]
    core = ctx.system.base(ch.core)
    # read: identification and generics of the AES-GCM core (constants) with one command and word by word
    single = [regs.read(core + getattr(OCR, name)) for name in OCR_INFO]
    block = regs.read_block(core + consecutive(OCR, OCR_INFO), len(OCR_INFO))
    check(block == single, f"read of {4 * len(block)} bytes at {ch.core}.ID gives {hex_words(block)}, single "
          f"reads {hex_words(single)}")
    # write: a key slot that the framer does not use (its own slot if the core has only one; TC-RS-HW-05 loads it
    # again), loaded with the key in one command and with the fixed field and the invocation counter in one command.
    # The key cannot be read back; the fixed field and the counter come back through the slot query.
    slot = (ch.slot + 1) % ch.key_slots
    load_slot(regs, core, ctx.test_key, ctx.test_fixed, ctx.test_counter, slot)
    block = query_slot(regs, core, slot)
    single = [regs.read(core + getattr(OCR, name)) for name in OCR_SLOT]
    check(block == single, f"read of {4 * len(block)} bytes at {ch.core}.SLOT_STATUS gives {hex_words(block)}, "
          f"single reads {hex_words(single)}")
    expected = loaded_slot(ctx.test_fixed, ctx.test_counter)
    check(single == expected, f"write of {4 * len(OCR_IV)} bytes at {ch.core}.IV_FIXED: slot {slot} holds "
          f"{hex_words(single)}, expected {hex_words(expected)}")


def route_inputs(regs: Registers, ctx: Context, continuity: bool = False) -> None:
    """Step of TC-RS-HW-05: input APID input_apid_base + i goes to receive port i; with continuity, the Space Packet
    node checks the Packet Sequence Count of every input APID (RX_TABLE_ENTRY.CHECK)."""
    s, setup = ctx.system, ctx.setup
    node = s.base(s.node)
    busy = SPP.field("TABLE_STATUS", "TX_BUSY", 1) | SPP.field("TABLE_STATUS", "RX_BUSY", 1)
    regs.wait(node + SPP.TABLE_STATUS, busy, 0)
    for ch in s.channels:
        apid = setup.input_apid_base + ch.port
        regs.write(node + SPP.RX_TABLE_APID, apid)
        regs.read(node + SPP.RX_TABLE_ENTRY)
        entry = SPP.field("RX_TABLE_ENTRY", "ENABLE", 1) | SPP.field("RX_TABLE_ENTRY", "PORT", ch.port)
        if continuity:
            entry |= SPP.field("RX_TABLE_ENTRY", "CHECK", 1)
        regs.write(node + SPP.RX_TABLE_ENTRY, entry)
        word = regs.read(node + SPP.RX_TABLE_ENTRY)
        check(SPP.get("RX_TABLE_ENTRY", "PORT", word) == ch.port and SPP.get("RX_TABLE_ENTRY", "ENABLE", word)
              and (not continuity or SPP.get("RX_TABLE_ENTRY", "CHECK", word)),
              f"receive APID table entry of APID 0x{apid:03X}: 0x{word:08X}")
    check(not regs.read(node + SPP.TABLE_STATUS) & SPP.field("TABLE_STATUS", "RX_OVERRUN", 1),
          "TABLE_STATUS.RX_OVERRUN")


def read_start_counts(regs: Registers, ctx: Context) -> None:
    """Step of TC-RS-HW-05: the Packet Sequence Count of the next Space Packet of every output APID, from the send
    APID table of the Space Packet node (TX_TABLE_ENTRY.COUNT, OpenSPP register map), recorded; the packets of the
    run must continue from it. The table keeps the counts until a reset of the node, so a run before this one on the
    same device leaves the counts after its last packets (SPP 4.1.3.4.3). The receive side needs no such step:
    route_inputs writes every entry of an input APID with VALID 0, and the first packet after that sets no loss
    indicator (OpenSPP RE-DM-03)."""
    s = ctx.system
    node = s.base(s.node)
    regs.wait(node + SPP.TABLE_STATUS, SPP.field("TABLE_STATUS", "TX_BUSY", 1), 0)
    for ch in s.channels:
        regs.write(node + SPP.TX_TABLE_APID, ch.output_apid)
        word = regs.read(node + SPP.TX_TABLE_ENTRY)
        check(not SPP.get("TX_TABLE_ENTRY", "DED", word),
              f"send APID table entry of APID {ch.output_apid}: double error, 0x{word:08X}")
        ctx.output_count[ch.output_apid] = SPP.get("TX_TABLE_ENTRY", "COUNT", word)
        record(ctx, f"{s.node} sends the next Space Packet of APID {ch.output_apid} with Packet Sequence Count "
               f"{ctx.output_count[ch.output_apid]}")
        check(not ctx.from_reset or ctx.output_count[ch.output_apid] == 0,
              f"APID {ch.output_apid}: Packet Sequence Count {ctx.output_count[ch.output_apid]} after the pipeline "
              "reset, expected 0")


def load_keys(regs: Registers, ctx: Context, counters: dict[int, int] | None = None) -> None:
    """Step of TC-RS-HW-05: the key slot of the framer of every channel holds the key of the channel with generated
    IVs, from the first invocation counter of the channel or from counters (port: counter, the reload after a
    pipeline reset); the next chunk of the channel carries it (next_counter)."""
    for k, ch in enumerate(ctx.system.channels):
        core = ctx.system.base(ch.core)
        counter = ctx.counter[k] if counters is None else counters[ch.port]
        load_slot(regs, core, ctx.keys[k], ctx.fixed[k], counter, ch.slot)
        state = query_slot(regs, core, ch.slot)
        expected = loaded_slot(ctx.fixed[k], counter)
        check(state == expected, f"{ch.core} slot {ch.slot} holds {hex_words(state)}, expected {hex_words(expected)}")
        ctx.next_counter[ch.port] = counter


def pipeline_reset(regs: Registers, ctx: Context, label: str = "") -> int:
    """The pipeline reset: the key to CTRL of the pipeline reset controller with one verified write of a 32-bit word
    (all four byte enables), its reply OK; STATUS polled until BUSY is 0, COUNT one more than before the command
    (saturating) and recorded with the number of polls; then the Space Packet node polled until it has initialised
    its APID tables again (TABLE_STATUS) and, in a system that encrypts, every AES-GCM core until it is idle
    (STATUS.BUSY). The command reaches the controller as one AXI4-Lite write, and the RMAP target takes the next
    command only after the reply, so no access of the run meets the reset. Returns COUNT."""
    s = ctx.system
    base = s.base(s.reset)
    before = regs.read(base + PRST_STATUS) >> PRST_COUNT_SHIFT
    regs.write(base + PRST_CTRL, s.reset_key)
    status = regs.wait(base + PRST_STATUS, PRST_BUSY, 0)
    polls = regs.polls
    count = status >> PRST_COUNT_SHIFT
    check(count == min(before + 1, PRST_COUNT_MAX), f"{s.reset} STATUS.COUNT {count} after the command, {before} "
          "before it")
    ctx.reset_count = count
    record(ctx, f"pipeline reset{label}: {s.reset} STATUS.COUNT {count}, BUSY 0 at poll {polls}")
    busy = SPP.field("TABLE_STATUS", "TX_BUSY", 1) | SPP.field("TABLE_STATUS", "RX_BUSY", 1)
    regs.wait(s.base(s.node) + SPP.TABLE_STATUS, busy, 0)
    for ch in s.cores():
        regs.wait(s.base(ch.core) + OCR.STATUS, OCR.field("STATUS", "BUSY", 1), 0)
    return count


def quiet_counters(regs: Registers, ctx: Context) -> dict[int, int]:
    """Before a pipeline reset with the processing path at rest, in a system that encrypts: the invocation counter of
    every channel for the reload of its key after the reset (PR-12). The test case has received and checked every
    chunk of the data sent, the channel of the Space Packets stays quiet for DRAIN_TIMEOUT seconds, and the query of
    every key slot reads the counter that follows the last chunk received (next_counter): no chunk is in flight,
    the slot used the counters below it and none above. That counter is the reload counter: every counter used with
    the key before the reset is smaller. Recorded per channel; {} in a system without AES-GCM cores."""
    if not ctx.system.cores():
        return {}
    packet = regs.transport.receive(ctx.setup.spp_channel, DRAIN_TIMEOUT)
    check(packet is None, "a Space Packet arrived after the traffic of the test case: the processing path is not at "
          "rest")
    counters = {}
    for k, ch in enumerate(ctx.system.channels):
        state = query_slot(regs, ctx.system.base(ch.core), ch.slot)
        expected = loaded_slot(ctx.fixed[k], ctx.next_counter[ch.port])
        check(state == expected, f"{ch.core} slot {ch.slot} holds {hex_words(state)} before the pipeline reset, "
              f"expected {hex_words(expected)}: a chunk is in flight or one was lost")
        counters[ch.port] = ctx.next_counter[ch.port]
        record(ctx, f"{ch.core} slot {ch.slot}: next invocation counter {counters[ch.port]} before the pipeline reset")
    return counters


def bound_counters(regs: Registers, ctx: Context, chunks_sent: dict[int, int], what: str = "") -> dict[int, int]:
    """Before a pipeline reset during traffic, in a system that encrypts: the invocation counter of every channel for
    the reload of its key after the reset (PR-12), R = C + N. C + (chunks before) is the next counter of the slot
    (next_counter); N (chunks_sent, by port) the largest number of chunks that the data sent to the channel since can
    give, from the data and not from rate times time: the time from a read of the slot to the command includes the
    test computer and the far end, which the design does not bound. The query of every slot is recorded and must be at
    most R: a check of the bound, not its source."""
    counters = {}
    for ch in ctx.system.cores():
        n = chunks_sent.get(ch.port, 0)
        counters[ch.port] = ctx.next_counter[ch.port] + n
        state = query_slot(regs, ctx.system.base(ch.core), ch.slot)
        now = state[2] | state[3] << 32
        record(ctx, f"{ch.core} slot {ch.slot}: next invocation counter {now}{what}, reload counter "
                    f"{counters[ch.port]} = {ctx.next_counter[ch.port]} + {n}")
        check(now <= counters[ch.port], f"{ch.core} slot {ch.slot}: next invocation counter {now} above the bound "
              f"{counters[ch.port]}")
    return counters


def erased_slots(regs: Registers, ctx: Context) -> None:
    """After a pipeline reset, in a system that encrypts: the key slot of every channel is erased (OpenCrypto
    KT-MEM-02, the query reads zeros) and the counters of every AES-GCM core read 0."""
    for ch in ctx.system.cores():
        core = ctx.system.base(ch.core)
        state = query_slot(regs, core, ch.slot)
        check(state == [0, 0, 0, 0], f"{ch.core} slot {ch.slot} holds {hex_words(state)} after the pipeline reset")
        for name in ("ENCRYPTIONS",) + OCR_ERRORS:
            regs.expect(core + getattr(OCR, name), 0, f"{ch.core} {name} after the pipeline reset")


def clear_counters(regs: Registers, addresses: list[int]) -> None:
    for address in addresses:
        regs.write(address, 0)  # a write clears a counter


def ocr_counters(regs: Registers, ctx: Context) -> int:
    """Step of TC-RS-HW-07: no AES-GCM core counted an error; returns the sum of their ENCRYPTIONS counters."""
    encryptions = 0
    for ch in ctx.system.channels:
        core = ctx.system.base(ch.core)
        encryptions += regs.read(core + OCR.ENCRYPTIONS)
        for name in OCR_ERRORS:
            regs.expect(core + getattr(OCR, name), 0, f"{ch.core} {name}")
    return encryptions


def ecc_counters(regs: Registers, ctx: Context) -> None:
    """Step of TC-RS-HW-07: no channel of the ECC monitor counted a memory error."""
    s = ctx.system
    for channel, name in enumerate(s.ecc_names):
        regs.expect(s.base(s.ecc) + EDAC_CNT + 4 * channel, 0, f"ECC monitor counters of channel {channel} ({name})")


def test_name(test) -> str:
    return test.__doc__.split(":")[0]


def select_tests(names: list[str] | None, tests: list, requires: dict) -> list:
    """The test cases of the given names (all without names) with the test cases they build on (requires), in the
    order of tests."""
    if not names:
        return list(tests)
    by_name = {test_name(t): t for t in tests}
    unknown = [n for n in names if n not in by_name]
    if unknown:
        raise ValueError(f"unknown test cases {unknown}; known: {', '.join(by_name)}")
    chosen = {by_name[n] for n in names}
    chosen |= {r for t in list(chosen) for r in requires.get(t, [])}
    return [t for t in tests if t in chosen]


def run(transport, ctx: Context, tests: list, registers: type[Registers] = Registers) -> list[tuple[str, str | None]]:
    """Runs the test cases in order and stops at the first failure; returns the name and the error (None when it
    passed) of every test case that ran."""
    regs = prepare(transport, ctx, tests, registers)
    token = ACTIVE_LOG.set(ctx.log)
    results = []
    try:
        for test in tests:
            name = test_name(test)
            try:
                run_one(regs, ctx, test)
            except Exception as err:  # noqa: BLE001 - the failure is reported, the later test cases depend on it
                print(f"FAIL {name}: {err}")
                results.append((name, str(err)))
                break
            print(f"PASS {name}")
            results.append((name, None))
    finally:
        ACTIVE_LOG.reset(token)
    passed = sum(error is None for _, error in results)
    print(f"{passed} of {len(tests)} test cases passed")
    return results


def prepare(transport, ctx: Context, tests: list, registers: type[Registers] = Registers) -> Registers:
    """The register access of a run of the test cases tests, logging into the step log of the context."""
    ctx.selected = list(tests)
    return registers(transport, ctx.setup, ctx.log, register_names(ctx.system))


def run_one(regs: Registers, ctx: Context, test) -> None:
    """Runs one test case: its mark for the transport, its name in the context and in the step log, and a step
    event with the description of the test case and the requirements it confirms (ctx.requirements). After a failure
    the state of the system is read for the diagnosis (failure_snapshot) before the failure goes on."""
    name = test_name(test)
    regs.transport.begin(name)
    ctx.current = name
    ctx.log.begin(name)
    ctx.log.step(" ".join(test.__doc__.split(":", 1)[1].split()), tuple(ctx.requirements.get(name, ())))
    try:
        test(regs, ctx)
    except Exception:
        failure_snapshot(regs, ctx)
        raise


def health(regs: Registers, ctx: Context) -> str | None:
    """Whether the system can take the next test case: the RMAP target answers (await_rmap, three requests) and the
    link is initialised with all lanes (check_link_state). None when it can, otherwise the reason."""
    try:
        await_rmap(regs, ctx, attempts=3)
        check_link_state(regs, ctx)
    except Exception as err:  # noqa: BLE001 - every reason is reported
        return f"{type(err).__name__}: {err}"
    return None


def recover(regs: Registers, ctx: Context, failed: str, reconfigure=None) -> None:
    """The recovery after a failed test case, before the next one runs:

    1. both channels are read until they are quiet, which discards what the failed test case left in flight;
    2. the health check (health). If the system fails it, the far end resets the link once
       (transport.far_end_link_reset) and the health check runs again; a system that fails it again stops the run
       (TestFailed);
    3. the error registers of every block are recorded and cleared, so that the next test case starts from 0;
    4. the pipeline reset returns the processing path to its reset state, wherever the failure left it;
    5. reconfigure(regs, ctx), the configuration of the system after a pipeline reset (the hook of the system, given
       when the test case that configures the system has passed).

    Every step is written into the step log and kept in ctx.recoveries for the report."""
    s, setup = ctx.system, ctx.setup

    def note(text: str) -> None:
        ctx.recoveries.append({"after": failed, "test": ctx.current, "text": text})
        ctx.log.emit("note", f"recovery after {failed}: {text}", after=failed)

    counts = drain(regs.transport, (setup.rmap_channel, setup.spp_channel), log=ctx.log)
    note(f"channels read until quiet: {', '.join(f'{n} packets discarded on channel {c}' for c, n in counts.items())}")
    reason = health(regs, ctx)
    if reason is not None:
        note(f"health check failed ({reason}); the far end resets the link")
        note(regs.transport.far_end_link_reset().text)
        drain(regs.transport, (setup.rmap_channel, setup.spp_channel), log=ctx.log)
        reason = health(regs, ctx)
        if reason is not None:
            note(f"health check failed again ({reason}): the run stops")
            raise TestFailed(f"the system is not healthy after {failed} failed: {reason}")
    note("health check passed: the RMAP target answers, the link is initialised with all lanes")
    items = s.error_registers()
    state = errorstate.read_state(regs, items)
    errorstate.clear_state(regs, items)
    note(f"error registers cleared: {errorstate.nonzero(state)}")
    count = pipeline_reset(regs, ctx, f" of the recovery after {failed}")
    note(f"pipeline reset: {s.reset} STATUS.COUNT {count}")
    if reconfigure is not None:
        reconfigure(regs, ctx)
        note("the system is configured again as after TC-RS-HW-05")


def failure_snapshot(regs: Registers, ctx: Context) -> None:
    """After a failure: the state of the link and of the error registers, read and written as snapshot events and
    kept in ctx.snapshots for the report, so that the outputs of the run show what the system looked like when the
    test case failed. DL_STATUS, DL_ERRORS and ML_STATUS of the SpaceFibre port with their fields; per lane
    LANE_STATUS, LANE_TIMEOUT_COUNT and LANE_EVENTS; every error register that holds a value (refsys.errorstate). It
    clears no register. A request that fails (a link that is down, an RMAP target that does not answer) ends the
    snapshot with the reason; the failure of the test case stays the one reported."""
    s = ctx.system

    def snap(text: str, **data) -> None:
        ctx.snapshots.append({"test": ctx.current, "text": text})
        ctx.log.emit("snapshot", text, **data)

    try:
        base = s.base(s.port)
        words = {name: regs.read(base + getattr(OFB, name)) for name in ("DL_STATUS", "DL_ERRORS", "ML_STATUS")}
        snap(f"{s.port} " + "; ".join(f"{name} 0x{word:08X} ({OFB.decode(name, word, nonzero=name == 'DL_ERRORS')})"
                                     for name, word in words.items()), words=words)
        for lane in range(s.lanes):
            status = regs.read(base + OFB.LANE_STATUS(lane))
            count = regs.read(base + OFB.LANE_TIMEOUT_COUNT(lane))
            events = regs.read(base + OFB.LANE_EVENTS(lane))
            snap(f"{s.port} lane {lane}: LANE_STATUS 0x{status:08X} ({OFB.decode('LANE_STATUS', status)}); "
                 f"LANE_TIMEOUT_COUNT 0x{count:08X} ({OFB.decode('LANE_TIMEOUT_COUNT', count)}); LANE_EVENTS "
                 f"0x{events:08X} ({OFB.decode('LANE_EVENTS', events, nonzero=True) or 'none'})", lane=lane,
                 words=[status, count, events])
        state = errorstate.read_state(regs, s.error_registers())
        snap(f"error registers: {errorstate.nonzero(state)}", state=state)
    except Exception as err:  # noqa: BLE001 - the snapshot must not hide the failure of the test case
        snap(f"snapshot ends: {type(err).__name__}: {err}")


def repeat_run(regs: Registers, ctx: Context, fresh: Context) -> None:
    """TC-RS-HW-18: the test cases of the run before this one run again against the same device, without a reset or
    a new device image, with fresh, the context that a second run of the script starts with: the second run finds
    what the first one left in the system (the Packet Sequence Counts of the Space Packet node, the configuration of
    the compressors, the counters) and must pass all the same. The second run skips the pipeline reset of
    TC-RS-HW-01 (session_reset), so that it starts from that state and not from the reset state. The test cases of
    the second run make no marks of their own; their records go into the records of the run, with the name of this
    test case and their own."""
    names = [test_name(t) for t in ctx.selected]
    check(ctx.current in names and names.index(ctx.current) > 0, f"{ctx.current} has no test case before it to repeat")
    fresh.pipeline_reset = False
    run_again(regs, ctx, fresh, ctx.selected[:names.index(ctx.current)], "second run")


def fresh_run(regs: Registers, ctx: Context, fresh: Context, tests: list,
              counters: dict[int, int] | None = None) -> None:
    """TC-RS-HW-23: after a pipeline reset the test cases tests run again with fresh, the context of a run that knows
    that the processing path is at its reset values (Context.from_reset): the compressors show the values of their
    generics and take no COMMIT, the Packet Sequence Counts of the output APIDs are 0, STATUS.COUNT of the pipeline
    reset controller is that of the command. In a system that encrypts the keys are loaded with counters, the
    invocation counters after the last chunks before the reset (PR-12), in place of the first counters of the seed.
    The baseline of the error registers is that of the run."""
    fresh.from_reset = True
    fresh.pipeline_reset = False
    fresh.reset_count = ctx.reset_count
    fresh.baseline = dict(ctx.baseline)
    if counters:
        fresh.counter = [counters[ch.port] for ch in fresh.system.channels]
    run_again(regs, ctx, fresh, tests, "after the pipeline reset")


def run_again(regs: Registers, ctx: Context, fresh: Context, tests: list, what: str) -> None:
    """Runs tests with the context fresh against the same device, inside the test case that runs (TC-RS-HW-18, 23):
    the test cases make no marks of their own; their records go into the records of the run, with the name of this
    test case and their own; a failure is the failure of this test case."""
    fresh.selected = tests
    fresh.log = ctx.log
    again = type(regs)(regs.transport, fresh.setup)
    again.log, again.names = regs.log, regs.names
    try:
        for test in tests:
            name = test_name(test)
            fresh.current = f"{ctx.current} {name}"
            ctx.log.begin(fresh.current)
            ctx.log.step(f"{what}: {' '.join(test.__doc__.split(':', 1)[1].split())}")
            try:
                test(again, fresh)
            except Exception as err:  # noqa: BLE001 - the failure of the run is the failure of this test case
                raise TestFailed(f"{what}, {name}: {err}") from err
            print(f"PASS {ctx.current}: {what}, {name}")
    finally:
        ctx.records += fresh.records
        ctx.recorded += fresh.recorded


def receive_quiet(regs: Registers, ctx: Context, timeout: float = DRAIN_TIMEOUT, limit: int = DRAIN_LIMIT) -> list:
    """Receives on the channel of the Space Packets until no packet arrives within timeout and returns the packets in
    the order of their arrival (with their end markers, transport.Packet)."""
    out = []
    while (packet := regs.transport.receive(ctx.setup.spp_channel, timeout)) is not None:
        out.append(packet)
        if len(out) >= limit:
            raise TransportError(f"channel {ctx.setup.spp_channel} still delivers packets after {len(out)}")
    return out


def drain(transport, channels: tuple[int, ...], timeout: float = DRAIN_TIMEOUT,
          limit: int = DRAIN_LIMIT, log: steplog.StepLog | None = None) -> dict[int, int]:
    """Reads every channel until no packet arrives within timeout and discards what it reads: a run that stopped
    early, for example in TC-RS-HW-06, leaves chunks and late replies on the channels, which the next run would
    otherwise take for its own. Returns the number of discarded packets per channel and writes it as a note into log
    (default: the step log of the run)."""
    counts = {}
    for channel in channels:
        count = 0
        while transport.receive(channel, timeout) is not None:
            count += 1
            if count >= limit:
                raise TransportError(f"channel {channel} still delivers packets after {count} discarded ones")
        (log or ACTIVE_LOG.get()).emit("note", f"channel {channel}: {count} packets discarded", channel=channel,
                                       discarded=count)
        counts[channel] = count
    return counts


def arguments(description: str, model: bool = False) -> argparse.ArgumentParser:
    """The arguments that the hardware test of every system takes; a system adds the size of its run. With model the
    test also runs against the software model of the system (--model, the dry run before the hardware) and checks
    the test computer (--check-environment), and it can write the records of the run (--records)."""
    parser = argparse.ArgumentParser(description=description)
    if model:
        target = parser.add_mutually_exclusive_group(required=True)
        target.add_argument("--device", help="name of the STAR-Ultra device in STAR-System")
        target.add_argument("--model", action="store_true",
                            help="run against the software model of the system, without the test equipment")
        target.add_argument("--check-environment", action="store_true",
                            help="check the Python of the test computer and the packages that the test needs")
        parser.add_argument("--target", choices=("device", "model"),
                            help="with --check-environment: check for a run against the device (default) or against "
                                 "the software model of the system, which needs no far-end software")
        parser.add_argument("--records", type=Path,
                            help="directory for the records of the run (a JSON file per run); nothing is written "
                                 "without it")
    else:
        parser.add_argument("--device", required=True, help="name of the STAR-Ultra device in STAR-System")
    parser.add_argument("--far-end-port", type=int, default=1, choices=(1, 2),
                        help="SpaceFibre port of the STAR-Ultra that is cabled to the system (default 1)")
    parser.add_argument("--seed", type=int, default=1, help="seed of keys and packets")
    parser.add_argument("--test", action="append", help="run only this test case and those it builds on")
    return parser


def pytest_main(system_dir: Path, args: argparse.Namespace) -> int:
    """hardware_test.py --device/--model as a run of the pytest tests of the system (systems/<system>/sw/hwtest,
    sw/refsys/hwplugin.py), with the same options; the outputs go into --records, or into a new temporary directory
    outside the repository. Returns the exit code of pytest."""
    import tempfile

    import pytest

    results = args.records or Path(tempfile.mkdtemp(prefix="refsys_"))
    argv = [str(system_dir / "sw" / "hwtest"), "--target", "model" if args.model else "device",
            "--profile", args.profile, "--seed", str(args.seed), "--results", str(results)]
    if not args.model:
        argv += ["--device", args.device, "--far-end-port", str(args.far_end_port)]
    for name in args.test or ():
        argv += ["--tc", name]
    print(f"python -B -m pytest {' '.join(argv)}")
    return int(pytest.main(argv))


def check_environment(target: str = "device", *, compressor: bool, cipher: bool) -> int:
    """--check-environment: what a run of the hardware test of a system needs on the test computer. Python 3.10 or
    later and pytest; the reference model of OpenCompact for a system with a compressor, pycryptodome for a system
    with OpenCrypto; the Python package of the far-end software for a run against the device (target "device"), which
    a run against the software model (target "model") does not need. One line per item; exit code 0 when every item
    is there."""
    from refsys import transport

    def python() -> str:
        if sys.version_info < (3, 10):
            raise RuntimeError(f"Python {sys.version.split()[0]}, 3.10 or later needed")
        return sys.version.split()[0]

    def pytest_version() -> str:
        return importlib.import_module("pytest").__version__

    def model() -> str:
        # refsys.ocp puts the tools of cores/opencompact on the path of the modules
        module = importlib.import_module("refsys.ocp").ocp_model
        return f"found, decoder {'included' if hasattr(module, 'decompress') else 'not included'}"

    def aes_gcm() -> str:
        if not hasattr(importlib.import_module("Crypto.Cipher.AES"), "MODE_GCM"):
            raise RuntimeError("found, without AES-GCM")
        return importlib.import_module("Crypto").__version__

    items = [("Python", python), ("pytest", pytest_version)]
    items += [("reference model of OpenCompact", model)] if compressor else []
    items += [("pycryptodome", aes_gcm)] if cipher else []
    far_end = "Python package of the far-end software"
    if target == "device":
        items.append((far_end, transport.far_end_software))
    ok = True
    for name, probe in items:
        try:
            print(f"OK   {name}: {probe()}")
        except Exception as err:  # noqa: BLE001 - every missing item is reported
            ok = False
            print(f"FAIL {name}: {err}")
    if target != "device":
        print(f"SKIP {far_end}: not needed for --target {target}")
    return 0 if ok else 1


def run_on_model(model, ctx: Context, tests: list, run_tests=None) -> int:
    """--model: runs the test cases against the software model of the system; returns the exit code of the script
    (0 when every test case passes)."""
    results = (run_tests or run)(model, ctx, tests)
    return 0 if len(results) == len(tests) and all(error is None for _, error in results) else 1


def write_records(directory: Path, system: str, target: str, profile: str, ctx: Context, results: list,
                  started: str, extra: dict | None = None) -> Path:
    """--records: one JSON file per run in directory, with the date and time of the run, the system, the target
    (device or model), the profile and seed, the result of every test case, the recorded values with their test case
    and what the system adds (extra). No host name and no path (tools/render_records.py renders the tables of the
    report from it)."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"records_{system}_{started.replace(':', '').replace('-', '').replace(' ', '_')}.json"
    data = {"system": system, "started": started, "finished": time.strftime("%Y-%m-%d %H:%M:%S"), "target": target,
            "profile": profile, "seed": ctx.seed,
            "results": [{"test": name, "pass": error is None, "error": error} for name, error in results],
            "records": ctx.recorded} | (extra or {})
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")
    print(f"records written: {path.name}")
    return path


def open_device(device: str, ctx: Context, far_end_port: int = 1):
    """The far end of a run on the device: the test equipment, opened, with both of its channels drained of what an
    earlier run left on them; far_end_port, its SpaceFibre port that is cabled to the system. The caller closes it
    (close())."""
    from refsys.transport import StarSystemTransport

    transport = StarSystemTransport(device, far_end_port).__enter__()
    drain(transport, (ctx.setup.rmap_channel, ctx.setup.spp_channel), log=ctx.log)
    return transport


def system_modules(directory: Path, *names: str) -> list:
    """Imports the modules `names` of the software of one system (systems/<system>/sw or sim, for example
    hardware_test and system_model, in this order) and returns them, without leaving them in sys.modules under their
    names: every system has a hardware_test.py, and the tests of all systems run in one process. The modules of
    another system that are imported under these names stay as they are."""
    saved = {name: sys.modules.pop(name) for name in names if name in sys.modules}
    sys.path.insert(0, str(directory))
    try:
        return [importlib.import_module(name) for name in names]
    finally:
        sys.path.remove(str(directory))
        for name in names:
            sys.modules.pop(name, None)
        sys.modules.update(saved)
