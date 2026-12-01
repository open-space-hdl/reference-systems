# ---------------------------------------------------------------------------------------------------
# Copyright (c) 2026 by Julian Schneider
# Authors: Julian Schneider
# ---------------------------------------------------------------------------------------------------
"""Hardware test of spfi_compress_encrypt: RMAP over virtual channel 0, Space Packets over virtual channel 1.

The far end of the SpaceFibre link is a STAR-Ultra PCIe at port 1 of the device, set up as for spfi_encrypt: its
channel 0 reaches virtual channel 0 of port 1 through the routing switch of the device with the path address 3 in
front of every command and the reply address 1 in front of every reply; its channel 1 is virtual channel 1.

The test sends test images as Space Packets of the input APIDs: the samples of an image in the input order of the
compressor of its channel, every sample in ceil(D/8) bytes, most significant byte first, in Service Data Units of
whole samples; the last SDU of an image carries the end mark of the channel as the User Application value of its
CPTP packet. Every channel compresses its images with OpenCompact and sends every compressed image as authenticated
chunks of OpenCrypto with the APID of its send port. The test computes the expected compressed images with the
reference model of OpenCompact from the generics of the compressor of each channel (sw/refsys/ocp.py) and the
images, counters and errors of every channel with the model of an OpenCompact channel (ocp.Channel).

The register banks come from the header that the Composer exports with the top level
(hdl/spfi_compress_encrypt_regs.h), the channels (receive port, compressor with its generics, framer, AES-GCM core,
send port with its APID) and the key slots from the Composer file of the system, the register maps from the headers
of the cores. The test cases TC-RS-HW-01 to TC-RS-HW-04 and TC-RS-HW-11, the register access and the run are those of
sw/refsys/systest.py, the steps of TC-RS-HW-12 and 13 those of sw/refsys/linktest.py, of TC-RS-HW-14
sw/refsys/ecctest.py, of TC-RS-HW-15 sw/refsys/rmaptest.py and of TC-RS-HW-16 sw/refsys/spptest.py. The set-up and the
procedure are described with the board target.

TC-RS-HW-10 gives the compressors with the runtime configuration (RuntimeConfig_g) the image dimensions and error
limit values of every image over RMAP and compares the images with the model images of these values
(sw/refsys/ocptest.py).

Before the first test case the script discards the packets that an earlier run left on both channels (drain).

Usage: python systems/spfi_compress_encrypt/sw/hardware_test.py --device <STAR-Ultra device name> [--seed N]
       [--profile P] [--test TC-RS-HW-nn ...]
Exit code 0 when every test case passes.
"""

import copy
import hashlib
import itertools
import random
import re
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

SYSTEM_DIR = Path(__file__).resolve().parents[1]
ROOT = SYSTEM_DIR.parents[1]
sys.path.insert(0, str(ROOT / "sw"))

from refsys import (  # noqa: E402
    chunks, ecctest, errorstate, linktest, ocp, ocptest, resettest, rmaptest, spptest, systest)
from refsys.composer import SystemFile, instance_of  # noqa: E402
from refsys.regs import RegisterMap  # noqa: E402
from refsys.spp import PRIMARY_HEADER_BYTES, SpacePacket, cptp_decode, cptp_encode  # noqa: E402
from refsys.systest import (  # noqa: E402, F401
    DRAIN_TIMEOUT, OCR, OMAP, SPP, Registers, Setup, TestFailed, check, drain, tc04_multi_word, tc11_port_registers,
    test_name)

OCP = RegisterMap(systest.CORES / "opencompact" / "sw" / "ocp_regs.h", "OCP")
SYSTEM_FILE = SYSTEM_DIR / "spfi_compress_encrypt.composer.json"
BANKS_HEADER = SYSTEM_DIR / "hdl" / "spfi_compress_encrypt_regs.h"
COMPRESSOR = "opencompact/ocp_channel"

# The receive port of the Space Packet node delivers the User Application value of the CPTP packet in bits 21:14 of
# its user signal and the Data Loss Indicator in bit 12 (OpenSPP user guide 4.2)
USER_APPLICATION_SHIFT = 14
USER_APPLICATION_MASK = 0xFF << USER_APPLICATION_SHIFT
DATA_LOSS = 1 << 12

# Assumed lowest rate of the test equipment, for the time-outs of the exchanges of images (bytes per second)
EQUIPMENT_RATE = 20e6
# TC-RS-HW-14: the largest dimensions (NX, NY, NZ) of the image that takes the single error of one buffer of an AES-GCM
# core; its compressed image fits into one chunk
OCR_PROBE_IMAGE = (8, 8, 8)


@dataclass(frozen=True)
class Profile:
    """Size of a test run: TC-RS-HW-06 sends one image of every kind of kinds per channel, TC-RS-HW-09 stream images
    per channel at once; TC-RS-HW-08 runs both cases of lost SDUs on every channel, or with split_lost case (a) on
    the channels of even and case (b) on those of odd number; TC-RS-HW-10 sends the full image plan of every channel
    with the runtime configuration and one image of every other channel, or without runtime_full three images of the
    bounds (refsys.ocptest.image_plan). The test cases that check the data path after a provoked event and TC-RS-HW-20
    and 22 send one image per channel, or with small only one image of at most small samples (NX, NY, NZ) on each
    channel with the runtime configuration (reset_images, traffic_round). With clear_bw_flags TC-RS-HW-01 clears
    VC_BW_OVER and VC_BW_UNDER of the SpaceFibre port before their first read (systest.clear_bw_flags). The hardware
    test runs the lab profile, the system simulation the sim profile."""

    name: str
    kinds: tuple[str, ...]
    stream: int
    split_lost: bool = False
    runtime_full: bool = True
    small: tuple[int, int, int] | None = None
    clear_bw_flags: bool = False


PROFILES = {p.name: p for p in (Profile("lab", ocp.KINDS, 8),
                                Profile("sim", ("scene",), 2, split_lost=True, runtime_full=False,
                                        small=(64, 16, 8), clear_bw_flags=True))}


@dataclass
class Channel:
    """One processing channel: receive port of the Space Packet node, OpenCompact channel (compressor) with its
    generics, the model configuration and the marks of its SDUs, framer, AES-GCM core, send port."""

    port: int
    compressor: str
    generics: dict
    cfg: dict
    marks: ocp.UserMarks
    framer: str
    core: str
    output_apid: int
    slot: int
    key_slots: int

    @property
    def end_mark(self) -> int:
        """User Application value of the last SDU of an image."""
        return self.marks.last_value >> USER_APPLICATION_SHIFT


_BIT_STRING = re.compile(r'^(\d*)([bBxX]?)"([0-9A-Fa-f_]+)"$')


def logic_vector(value) -> int:
    """The value of a std_logic_vector generic: an integer, a bit string literal with or without a length
    (22x"3FC000", x"3FC000", b"0110") or a string of bits ("0110")."""
    if isinstance(value, int):
        return value
    text = str(value).strip()
    m = _BIT_STRING.match(text if text.endswith('"') else f'"{text}"')
    if not m:
        raise ValueError(f"std_logic_vector generic {value!r}")
    width, base, digits = m[1], m[2].lower() or "b", m[3].replace("_", "")
    number = int(digits, 16 if base == "x" else 2)
    if width and number >> int(width):
        raise ValueError(f"std_logic_vector generic {value!r} does not fit into {width} bits")
    return number


def make_channel(port: int, compressor: str, generics: dict, encryption: dict) -> Channel:
    """A channel from the generics of its compressor and its encryption part (systest.encryption)."""
    cfg = ocp.model_config(generics)
    if cfg["periodic_updating_flag"] and cfg["quantizer_fidelity_control_method"]:
        raise ValueError(f"{compressor}: periodic error limit updating needs the error limit stream, which the system "
                         "does not drive")
    marks = ocp.UserMarks(last_mask=logic_vector(generics["UserLastMask_g"]),
                          last_value=logic_vector(generics["UserLastValue_g"]),
                          error_mask=logic_vector(generics["UserErrorMask_g"]))
    if marks.last_mask != USER_APPLICATION_MASK:
        raise ValueError(f"{compressor}: the end mark is not the User Application value (UserLastMask_g)")
    return Channel(port=port, compressor=compressor, generics=generics, cfg=cfg, marks=marks, **encryption)


def with_dims(generics: dict, dims: tuple[int, int, int]) -> dict:
    """The generics of a compressor with other image dimensions (NX, NY, NZ); in BIP order the sub-frame depth
    follows the number of bands."""
    bip = generics["EncodingOrder_g"] == "BI" and generics["SubFrameDepth_g"] == generics["ZSize_g"]
    out = generics | {"XSize_g": dims[0], "YSize_g": dims[1], "ZSize_g": dims[2]}
    if bip:
        out["SubFrameDepth_g"] = dims[2]
    return out


class System(systest.System):
    """What the test needs to know about spfi_compress_encrypt, from its Composer file. dims: images of other
    dimensions than those of the Composer file, every compressor with its configuration otherwise (for the tests of
    the procedure against the software model, which compresses small images in a fraction of the time)."""

    def __init__(self, path: Path = SYSTEM_FILE, banks: RegisterMap | None = None,
                 dims: tuple[int, int, int] | None = None):
        self.dims = dims
        super().__init__(path, banks or RegisterMap(BANKS_HEADER, "SPFI_COMPRESS_ENCRYPT"))

    def channel(self, f: SystemFile, port: int) -> Channel:
        # the receive port feeds the compressor through a FIFO (Open Logic, In to Out)
        compressor = instance_of(f.connection_from(f"{self.node}.M_Rx[{port}]")["to"])
        compressors = f.instances_of(COMPRESSOR)
        while compressor not in compressors:
            compressor = instance_of(f.connection_from(f"{compressor}.Out")["to"])
        framer = instance_of(f.connection_from(f"{compressor}.Out")["to"])
        generics = f.generics(compressor)
        if self.dims:
            generics = with_dims(generics, self.dims)
        return make_channel(port, compressor, generics, systest.encryption(f, framer))

    def id_offsets(self) -> dict[str, int]:
        return super().id_offsets() | {c.compressor: OCP.ID for c in self.channels}

    def error_registers(self) -> list:
        """With the memory error counters of every compressor (a write clears them). Its image and SDU error counters
        count the errors of the input on purpose (TC-RS-HW-08); every test case with images checks them against the
        model (check_status)."""
        return super().error_registers() + [
            errorstate.Register(f"{c.compressor}.{name}", self.base(c.compressor) + getattr(OCP, name))
            for c in self.channels for name in ocp.ECC_COUNTERS]


@dataclass
class Traffic:
    """What the system has taken and sent since its counters were cleared."""

    sdus: int = 0
    losses: int = 0
    chunks: int = 0


@dataclass
class Context(systest.Context):
    profile: Profile
    sdu_bytes: int
    models: dict[int, ocp.Channel] = field(default_factory=dict)      # port: model of the OpenCompact channel
    cleared: dict[int, ocp.Counts] = field(default_factory=dict)      # port: model counts when the counters cleared
    input_count: dict[int, int] = field(default_factory=dict)         # APID: next Packet Sequence Count
    output_count: dict[int, int] = field(default_factory=dict)        # APID: expected next Packet Sequence Count
    pending_loss: set[int] = field(default_factory=set)               # APIDs whose last SDU was left out
    traffic: Traffic = field(default_factory=Traffic)
    images: int = 0
    rate: str = ""


@dataclass(frozen=True)
class Sdu:
    """An SDU of an image for channel port: lost SDUs are left out by the sender, which skips their Packet Sequence
    Count, so that the Space Packet node sets the Data Loss Indicator of the next SDU of the APID; before an SDU with
    gap the sender skips one Packet Sequence Count and sends it (an APID without the continuity check)."""

    port: int
    data: bytes
    end: bool
    lost: bool = False
    gap: bool = False


def image_samples(ctx: Context, ch: Channel, kind: str, index: int, cfg: dict | None = None) -> list[int]:
    """The samples of test image `index` of a channel in the input order of its compressor, for the configuration of
    its generics or, with the runtime configuration, cfg; logged."""
    cfg = cfg or ch.cfg
    samples = ocp.input_order(cfg, ocp.test_image(cfg, kind, f"{ctx.seed} {ch.port} {index}"))
    ctx.log.emit("image", f"{ch.compressor}: test image {index}, {kind}, {cfg['large_n_x']} x {cfg['large_n_y']} x "
                 f"{cfg['large_n_z']} samples of {cfg['large_d']} bits", compressor=ch.compressor, port=ch.port,
                 index=index, pattern=kind, nx=cfg["large_n_x"], ny=cfg["large_n_y"], nz=cfg["large_n_z"],
                 samples=len(samples))
    return samples


def sdu_count(ctx: Context, ch: Channel) -> int:
    """The number of SDUs of an image of the configuration of the generics of a channel."""
    return len(ocp.split_sdus(ch.cfg, ocp.encode_samples(ch.cfg, [0] * ocp.samples_per_image(ch.cfg)), ctx.sdu_bytes))


def image_sdus(ctx: Context, ch: Channel, samples: list[int], lost: tuple[int, ...] = ()) -> list[Sdu]:
    """The SDUs of an image; the SDUs at the indices `lost` (from 0) are left out; logged."""
    parts = ocp.split_sdus(ch.cfg, ocp.encode_samples(ch.cfg, samples), ctx.sdu_bytes)
    ctx.log.emit("image", f"{ch.compressor}: {len(parts)} SDUs, {sum(len(p) for p in parts)} bytes"
                 + (f", SDUs {', '.join(str(k) for k in lost)} left out" if lost else ""), compressor=ch.compressor,
                 port=ch.port, sdus=len(parts), bytes=sum(len(p) for p in parts), lost=list(lost))
    return [Sdu(ch.port, data, end=k == len(parts) - 1, lost=k in lost) for k, data in enumerate(parts)]


def expected_image(ch: Channel, output: ocp.Output) -> bytes | None:
    """The compressed image of an output of the channel: that of the model for a complete image, for an aborted one
    that of the samples taken (ocp.aborted_image), or None with a version of OpenCompact whose model does not give
    it; the bytes of the aborted image are then checked with ocp.aborted_problems."""
    cfg = output.cfg
    if output.complete:
        return ocp.compress(cfg, ocp.from_input_order(cfg, list(output.samples)))
    return ocp.aborted_image(cfg, list(output.samples))


def sdu_packets(ctx: Context, streams: dict[int, list[Sdu]], limit: int | None = None) -> tuple[list[bytes], dict]:
    """The link packets of the SDUs of every channel, the channels interleaved SDU by SDU (only the first limit SDUs
    of that order with a limit), and per channel the outputs that the model of the channel gives for them."""
    s, setup = ctx.system, ctx.setup
    order = [sdu for group in itertools.zip_longest(*(streams[p] for p in sorted(streams))) for sdu in group if sdu]
    packets, outputs = [], {p: [] for p in streams}
    for sdu in order[:limit]:
        ch = s.channels[sdu.port]
        apid = setup.input_apid_base + ch.port
        count = (ctx.input_count.get(apid, 0) + sdu.gap) & 0x3FFF
        ctx.input_count[apid] = (count + 1) & 0x3FFF
        if sdu.lost:
            ctx.pending_loss.add(apid)
            continue
        loss = apid in ctx.pending_loss
        ctx.pending_loss.discard(apid)
        ua = ch.end_mark if sdu.end else 0
        packet = SpacePacket(apid=apid, data=sdu.data, sequence_count=count).encode()
        packets.append(cptp_encode(packet, setup.system_tla, user_application=ua))
        user = (ua << USER_APPLICATION_SHIFT) | (DATA_LOSS if loss else 0)
        outputs[sdu.port] += ctx.models[sdu.port].sdu(sdu.data, user)
        ctx.traffic.sdus += 1
        ctx.traffic.losses += loss
    return packets, outputs


def send_images(regs: Registers, ctx: Context, streams: dict[int, list[Sdu]]) -> dict[int, list[bytes]]:
    """Sends the SDUs of every channel, the channels interleaved SDU by SDU, and returns per channel the compressed
    images that it sent back; checks every chunk and every image against the model of the channel."""
    s, setup = ctx.system, ctx.setup
    packets, outputs = sdu_packets(ctx, streams)
    images = {p: [(o, expected_image(s.channels[p], o)) for o in outs] for p, outs in outputs.items()}
    known = sum(len(chunks.split(data, s.chunk_bytes)) for outs in images.values() for _, data in outs if data)
    aborted = sum(data is None for outs in images.values() for _, data in outs)
    size = sum(len(p) for p in packets) + s.chunk_bytes * (known + aborted)
    transport = regs.transport
    # the channels work in parallel, each image after the other: a system simulation waits for the slowest channel
    busy = getattr(transport, "expect_busy", None)
    if busy is not None:
        busy(max((sum(ocp.image_cycles(o.cfg) for o, _ in outs) for outs in images.values()), default=0))
    # every chunk of the images that the model gives, and at least one chunk of every other aborted image
    # the expected images and the packets are built before the transfer, which alone is timed (Context.transfer)
    prepared = transport.prepare(setup.spp_channel, packets, setup.spp_channel, known + aborted)
    received, timing = transport.run_prepared(prepared, timeout=10.0 + size / EQUIPMENT_RATE)
    ctx.transfer = {"timing": timing, "sent": sum(len(p) for p in packets), "received": sum(len(r) for r in received)}
    if aborted:
        # the model gives no length of these aborted images: their chunks arrive until the channel is quiet
        while (packet := transport.receive(setup.spp_channel, DRAIN_TIMEOUT)) is not None:
            received.append(packet)
    return check_images(ctx, received, images)


def check_images(ctx: Context, received: list[bytes], images: dict[int, list]) -> dict[int, list[bytes]]:
    """Checks the chunks of every channel (APID, Packet Sequence Count, authentication, fixed field and invocation
    counter of its key slot) and every compressed image against its expected bytes."""
    s, setup = ctx.system, ctx.setup
    by_apid: dict[int, list[SpacePacket]] = {c.output_apid: [] for c in s.channels}
    for raw in received:
        _, payload = cptp_decode(raw, setup.far_end_tla)
        packet = SpacePacket.decode(payload)
        check(packet.apid in by_apid, f"output packet with APID 0x{packet.apid:03X}")
        by_apid[packet.apid].append(packet)
    ctx.traffic.chunks += len(received)
    result = {}
    for port, expected in images.items():
        ch = s.channels[port]
        apid = ch.output_apid
        out = by_apid[apid]
        counts = [p.sequence_count for p in out]
        first = ctx.output_count.get(apid, 0)
        check(counts == [(first + n) & 0x3FFF for n in range(len(out))],
              f"APID {apid}: Packet Sequence Counts {counts[:8]}, expected from {first}")
        ctx.output_count[apid] = (first + len(out)) & 0x3FFF
        decrypted = []
        for p in out:
            try:
                chunk = chunks.decrypt(ctx.keys[port], p.data)
            except chunks.ChunkError as err:
                raise TestFailed(f"APID {apid}: {err}") from err
            check(chunk.fixed == ctx.fixed[port], f"APID {apid}: fixed field 0x{chunk.fixed:08X}")
            decrypted.append(chunk)
        if decrypted:
            check(min(c.counter for c in decrypted) == ctx.next_counter[port], f"APID {apid}: first counter")
            ctx.next_counter[port] += len(decrypted)
        ctx.log.emit("packets", f"APID {apid}: {len(out)} chunks, Packet Sequence Counts {first} to "
                     f"{(first + len(out) - 1) & 0x3FFF}, every chunk authenticated and decrypted with the key of its "
                     f"channel", "pass", apid=apid, chunks=len(out), first_count=first,
                     lengths=[len(p.data) for p in out])
        try:
            back = chunks.reassemble(decrypted)
        except chunks.ChunkError as err:
            raise TestFailed(f"APID {apid}: {err}") from err
        check(len(back) == len(expected), f"APID {apid}: {len(back)} compressed images, expected {len(expected)}")
        for n, (data, (output, want)) in enumerate(zip(back, expected)):
            if want is None:
                problems = ocp.aborted_problems(data, output.cfg, list(output.samples))
            else:
                problems = ocp.header_problems(data, output.cfg)
                if not problems and data != want:
                    first_byte = next((i for i, (a, b) in enumerate(zip(data, want)) if a != b), min(len(data),
                                                                                                    len(want)))
                    problems = [f"{len(data)} bytes, expected {len(want)}, first difference at byte {first_byte}"]
            figures = ocp.image_figures(output.cfg, len(data))
            ctx.log.emit("image", f"{ch.compressor}: compressed image {n} of the exchange, {figures['nx']} x "
                         f"{figures['ny']} x {figures['nz']}, {len(data)} bytes, {figures['bits_per_sample']} bits per "
                         f"sample, ratio {figures['ratio']}, {'complete' if want is not None else 'aborted'}, "
                         + (problems[0] if problems else "equal to the model after decryption"),
                         "fail" if problems else "pass", compressor=ch.compressor, port=ch.port,
                         complete=want is not None, sha256=hashlib.sha256(data).hexdigest(), **figures)
            check(not problems, f"APID {apid}: compressed image {n}: {problems[0] if problems else ''}")
        result[port] = back
    return result


def clear_status(regs: Registers, ctx: Context) -> None:
    """Clears the packet, loss and encryption counters and the image and SDU counters of every channel."""
    s = ctx.system
    node = s.base(s.node)
    addresses = [node + SPP.RX_PACKETS, node + SPP.TX_PACKETS, node + SPP.RX_LOSS]
    addresses += [s.base(c.core) + OCR.ENCRYPTIONS for c in s.channels]
    addresses += [s.base(c.compressor) + getattr(OCP, name) for c in s.channels
                  for name in list(ocp.COUNTERS) + list(ocp.ECC_COUNTERS)]
    systest.clear_counters(regs, addresses)
    ctx.cleared = {port: copy.copy(model.counts) for port, model in ctx.models.items()}
    ctx.traffic = Traffic()


def check_status(regs: Registers, ctx: Context) -> None:
    """The counters match the traffic since they were cleared and the model of every channel; no error is
    counted."""
    s = ctx.system
    node = s.base(s.node)
    t = ctx.traffic
    regs.expect(node + SPP.RX_PACKETS, t.sdus, "RX_PACKETS of the Space Packet node")
    regs.expect(node + SPP.TX_PACKETS, t.chunks, "TX_PACKETS of the Space Packet node")
    regs.expect(node + SPP.RX_LOSS, t.losses, "RX_LOSS of the Space Packet node")
    encryptions = systest.ocr_counters(regs, ctx)
    check(encryptions == t.chunks, f"{encryptions} encryptions, {t.chunks} chunks")
    for ch in s.channels:
        base = s.base(ch.compressor)
        now, before = ctx.models[ch.port].counts, ctx.cleared[ch.port]
        for name, attr in ocp.COUNTERS.items():
            want = getattr(now, attr) - getattr(before, attr)
            got = regs.read(base + getattr(OCP, name))
            check(got == want, f"{ch.compressor} {name} = {got}, expected {want}")
        for name in ocp.ECC_COUNTERS:
            regs.expect(base + getattr(OCP, name), 0, f"{ch.compressor} {name}")
    systest.ecc_counters(regs, ctx)


def tc01_link(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-01: the link is up with all lanes, the SpaceFibre port answers over RMAP, the lanes are recorded
    (sw/refsys/systest.py); then the baseline of the error and memory error registers of every block: recorded,
    cleared and read again as 0 (refsys.errorstate). In a profile with clear_bw_flags VC_BW_OVER and VC_BW_UNDER are
    cleared before the baseline reads them (systest.clear_bw_flags)."""
    systest.tc01_link(regs, ctx)
    systest.clear_bw_flags(regs, ctx)
    systest.baseline(regs, ctx)


def tc02_identification(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-02: every register window answers with the identification of its block; the status interface of
    every compressor reports the configuration of its generics. A compressor with the runtime configuration shows in
    IMAGE_X to LIMITS the values of the generics or those of an image of an earlier run on the same device, values in
    range (refsys/ocptest.check_start)."""
    systest.tc02_identification(regs, ctx)
    runtime, _ = ocptest.split_channels(ctx.system)
    for ch in ctx.system.channels:
        base = ctx.system.base(ch.compressor)
        for name, value in ocp.mib_words(OCP, ch.generics).items():
            if ch in runtime and name in ocp.TAKEN_REGISTERS:
                continue
            word = regs.read(base + getattr(OCP, name))
            check(word == value, f"{ch.compressor} {name}: 0x{word:08X}, expected 0x{value:08X}")
        if ch in runtime:
            ocptest.check_start(regs, ctx, ch)


def tc03_rmap(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-03: verified write and read back; a command with a wrong key is rejected (sw/refsys/systest.py). The
    RMAP target counts the command with the wrong key (TGT_CNT_ERR2.KEY 1, EVENTS.TGT_ERROR) and no other error;
    the error registers are cleared."""
    systest.tc03_rmap(regs, ctx)
    rmap = ctx.system.rmap
    systest.caused(regs, ctx, "TC-RS-HW-03", expected={
        f"{rmap}.TGT_CNT_ERR2": OMAP.field("TGT_CNT_ERR2", "KEY", 1),
        f"{rmap}.EVENTS": OMAP.field("EVENTS", "TGT_ERROR", 1)})


def tc05_configure(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-05: input APID i goes to receive port i with the continuity check of its Packet Sequence Count; the
    Packet Sequence Counts of the output APIDs are read (systest.read_start_counts); a compressor with the runtime
    configuration that holds values of an earlier run gets the values of the generics (refsys/ocptest.restore); the
    key slot of every AES-GCM core is loaded with its own key and generated IVs; the counters are cleared."""
    systest.route_inputs(regs, ctx, continuity=True)
    systest.read_start_counts(regs, ctx)
    for ch in ocptest.split_channels(ctx.system)[0]:
        ocptest.restore(regs, ctx, ch)
    systest.load_keys(regs, ctx)
    clear_status(regs, ctx)


def tc06_compression(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-06: every channel compresses one test image of every kind of the profile; every compressed image
    comes back as authenticated chunks and equals the image of the reference model for the generics of its
    compressor, header included."""
    streams = {}
    for ch in ctx.system.channels:
        sdus = []
        for kind in ctx.profile.kinds:
            sdus += image_sdus(ctx, ch, image_samples(ctx, ch, kind, ctx.images))
            ctx.images += 1
        streams[ch.port] = sdus
    send_images(regs, ctx, streams)


def tc07_counters(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-07: the counters of the Space Packet node, of the AES-GCM cores and of every compressor match the
    traffic of TC-RS-HW-06; no loss, no image error, no faulty SDU and no memory error is counted."""
    check_status(regs, ctx)


def lost_plan(ctx: Context, port: int, n: int) -> list[tuple[int, ...]]:
    """The SDUs that TC-RS-HW-08 leaves out, per image of a channel with images of n SDUs (from 0): case (a) an image
    without an SDU in its middle, then an intact image; case (b) an image without its last SDU, then two intact
    images (the first SDU of the second one carries the Data Loss Indicator and completes the damaged image)."""
    case_a, case_b = [(n // 2,), ()], [(n - 1,), (), ()]
    if ctx.profile.split_lost:
        return case_a if port % 2 == 0 else case_b
    return case_a + case_b


def tc08_lost_data(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-08: lost SDUs, both cases of lost_plan per channel (or one case per channel in a profile with
    split_lost). The Space Packet node flags the SDU after each gap; the channel ends the damaged image with an error,
    discards the rest up to the next end mark and compresses the following images normally. Images, chunks and
    counters equal the model of the channel."""
    clear_status(regs, ctx)
    streams = {}
    for ch in ctx.system.channels:
        n = sdu_count(ctx, ch)
        check(n >= 3, f"{ch.compressor}: an image of {n} SDUs is too short for the lost SDUs of TC-RS-HW-08")
        plan = lost_plan(ctx, ch.port, n)
        sdus = []
        for lost in plan:
            sdus += image_sdus(ctx, ch, image_samples(ctx, ch, "scene", ctx.images), lost)
            ctx.images += 1
        streams[ch.port] = sdus
    send_images(regs, ctx, streams)
    check_status(regs, ctx)


def tc09_rate(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-09: all channels compress a stream of images at once, as fast as the test equipment sends them; no
    loss, every image equals the model, the counters match. The rate is recorded (systest.rate_text): the images, the
    expected compressed images and the packets are built before the transfer, which alone is timed, and checked
    after it."""
    clear_status(regs, ctx)
    streams, raw = {}, 0
    for ch in ctx.system.channels:
        sdus = []
        for k in range(ctx.profile.stream):
            sdus += image_sdus(ctx, ch, image_samples(ctx, ch, ocp.KINDS[k % len(ocp.KINDS)], ctx.images))
            ctx.images += 1
        streams[ch.port] = sdus
        raw += sum(len(s.data) for s in sdus)
    back = send_images(regs, ctx, streams)
    compressed = sum(len(d) for images in back.values() for d in images)
    images = sum(len(images) for images in back.values())
    ctx.rate = systest.rate_text(ctx.transfer, raw, compressed, images)
    systest.record(ctx, f"rate: {ctx.rate}")
    check_status(regs, ctx)


def tc10_runtime_config(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-10: the runtime configuration of the compressors with RuntimeConfig_g (refsys/ocptest.py). Their
    registers hold the values of the reset, and every other compressor ignores the writes of the runtime
    configuration. Before every image of its plan a channel gets the values of the image with a COMMIT, the first one
    followed by COMMITs with one value out of range, which the compressor refuses; every compressed image equals the
    model image of its values, header included, and the compressor shows the values it took. In the lab profile every
    other channel compresses one image of its generics alongside. The counters match."""
    runtime, fixed = ocptest.split_channels(ctx.system)
    check(bool(runtime), "no compressor has the runtime configuration (RuntimeConfig_g)")
    clear_status(regs, ctx)
    for ch in runtime:
        ocptest.check_reset(regs, ctx, ch)
    for ch in fixed:
        ocptest.check_fixed(regs, ctx, ch)
    plans = {ch.port: ocptest.image_plan(ctx, ch) for ch in runtime}
    for k in range(max(len(plan) for plan in plans.values())):
        streams = {}
        for ch in (ch for ch in runtime if k < len(plans[ch.port])):
            ocptest.commit(regs, ctx, ch, plans[ch.port][k])
            if k == 0:
                ocptest.refuse(regs, ctx, ch, plans[ch.port][k])
            cfg = ctx.models[ch.port].next_cfg
            kind = ctx.profile.kinds[k % len(ctx.profile.kinds)]
            samples = image_samples(ctx, ch, kind, ctx.images, cfg)
            streams[ch.port] = image_sdus(ctx, ch, samples)
            ctx.images += 1
        if k == 0 and ctx.profile.runtime_full:
            for ch in fixed:
                streams[ch.port] = image_sdus(ctx, ch, image_samples(ctx, ch, "scene", ctx.images))
                ctx.images += 1
        send_images(regs, ctx, streams)
        for ch in (ch for ch in runtime if k < len(plans[ch.port])):
            ocptest.check_taken(regs, ctx, ch)
    check_status(regs, ctx)


def image_round(regs: Registers, ctx: Context) -> None:
    """One scene image per channel of the configuration of its generics, with the counters cleared before: a
    compressor with the runtime configuration that holds other values (the last image of TC-RS-HW-10 in a profile
    without its full plan) gets the values of the generics first; every compressed image equals the model, the
    counters match."""
    for ch in ocptest.split_channels(ctx.system)[0]:
        if ocptest.read_config(regs, ctx, ch) != ocptest.reset_words(ch):
            ocptest.commit(regs, ctx, ch, ocp.build_values(ch.cfg, ocp.runtime_params(ch.generics)))
    clear_status(regs, ctx)
    streams = {}
    for ch in ctx.system.channels:
        streams[ch.port] = image_sdus(ctx, ch, image_samples(ctx, ch, "scene", ctx.images))
        ctx.images += 1
    send_images(regs, ctx, streams)
    check_status(regs, ctx)


def after_pipeline_reset(regs: Registers, ctx: Context, counters: dict[int, int]) -> None:
    """The configuration of TC-RS-HW-05 again after a pipeline reset, which returned it to its reset values: input
    APID i goes to receive port i with the continuity check, the Packet Sequence Count of every output APID is 0
    (systest.read_start_counts), every key is loaded again with the invocation counter of its channel in counters
    (PR-12), the counters are cleared."""
    ctx.pending_loss.clear()
    systest.route_inputs(regs, ctx, continuity=True)
    systest.read_start_counts(regs, ctx)
    check(not any(ctx.output_count.values()), f"Packet Sequence Counts of the output APIDs after the pipeline reset: "
          f"{ctx.output_count}")
    systest.load_keys(regs, ctx, counters)
    clear_status(regs, ctx)


def tc19_pipeline_reset(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-19: pipeline reset at rest (sw/refsys/resettest.py). A round of images (one per channel) leaves counts
    in the Space Packet node, the compressors and the AES-GCM cores; a COMMIT of other valid values leaves a pending
    configuration in every compressor with the runtime configuration; an entry of each APID table and
    CONFIG.ROUND_ROBIN are left in the node, the last window of the RMAP target, IRQ_ENA of the ECC monitor and
    DL_BC_INTERVAL of the SpaceFibre port outside the processing path. The writes that the pipeline reset controller
    ignores change neither STATUS.COUNT nor the table entry. With the channel of the Space Packets quiet and every key
    slot at the counter after its last chunk (systest.quiet_counters), the command resets the processing path: the
    Space Packet node and every compressor hold their reset values, every key slot is erased and every AES-GCM core
    counts 0, the error registers of the path read 0, nothing outside changed; a second command counts once more and
    leaves the reset values. After the configuration of TC-RS-HW-05 with every key loaded again at the counter after
    its last chunk (PR-12), a round of images equals the model, with the Packet Sequence Counts of the output APIDs
    from 0 and a first invocation counter per channel greater than the last one before the reset."""
    s = ctx.system
    runtime, _ = ocptest.split_channels(s)
    image_round(regs, ctx)
    for ch in s.channels:
        count = regs.read(s.base(ch.compressor) + OCP.IMAGES_DONE)
        check(count > 0, f"{ch.compressor} IMAGES_DONE is 0 before the pipeline reset")
    for ch in runtime:
        ocptest.commit(regs, ctx, ch, ocptest.other_values(ch))
    resettest.leave_in_node(regs, ctx)
    left = resettest.leave_outside(regs, ctx)
    resettest.ignored_writes(regs, ctx)
    counters = systest.quiet_counters(regs, ctx)
    for label in (" of TC-RS-HW-19", " of TC-RS-HW-19, second command"):
        systest.pipeline_reset(regs, ctx, label)
        ocptest.reset_models(ctx)
        resettest.check_node_reset(regs, ctx)
        for ch in s.channels:
            ocptest.check_pipeline_reset(regs, ctx, ch)
        systest.erased_slots(regs, ctx)
        resettest.check_members_errors(regs, ctx)
        resettest.check_outside(regs, ctx, left)
    resettest.restore_outside(regs, ctx, left)
    after_pipeline_reset(regs, ctx, counters)
    image_round(regs, ctx)
    for ch in s.channels:
        systest.record(ctx, f"{ch.core}: first invocation counter after the reload {counters[ch.port]}, last before "
                       f"the pipeline reset {counters[ch.port] - 1}")


def link_packets(ctx: Context, ch: Channel, images: list[tuple[bytes, int | None]]) -> list[bytes]:
    """The link packets in which the system sends the chunks of these compressed images of a channel, each image
    with the number of its chunks that can leave (None: all; an image in flight sends only full chunks): the
    authenticated chunks of the framer and the AES-GCM core of the channel, the invocation counters from the next one
    of its key slot (ctx.next_counter), each in a CPTP packet of a Space Packet with the APID of the channel, the
    Packet Sequence Counts from the next one of the APID (ctx.output_count), as the model of the system builds them."""
    apid = ch.output_apid
    count, counter = ctx.output_count.get(apid, 0), ctx.next_counter[ch.port]
    out = []
    for data, n in images:
        for pos, part in (chunks.split(data, ctx.system.chunk_bytes)[:n] if data else []):
            chunk = chunks.encrypt(ctx.keys[ch.port], ctx.fixed[ch.port], counter, pos, part)
            out.append(cptp_encode(SpacePacket(apid=apid, data=chunk, sequence_count=count).encode(),
                                   ctx.setup.far_end_tla))
            count, counter = (count + 1) & 0x3FFF, counter + 1
    return out


def in_flight(cfg: dict, samples: list[int], taken: int, chunk_bytes: int) -> tuple[bytes, int]:
    """The compressed image of all samples of an image in flight and the number of its full chunks that can leave when
    the compressor has taken its first taken samples: as many as the compressed image of the samples taken fills
    (ocp.aborted_image); the framer sends a chunk only when it is full or the image ends."""
    full = ocp.compress(cfg, ocp.from_input_order(cfg, samples))
    part = ocp.aborted_image(cfg, list(samples[:taken]))
    if part is None:
        raise TestFailed("the model of OpenCompact gives no aborted image (compress_aborted): the test cannot bound "
                         "the chunks of an image in flight")
    return full, len(part) // chunk_bytes


def reset_images(regs: Registers, ctx: Context) -> tuple[list[Channel], dict[int, tuple]]:
    """The images of TC-RS-HW-20 and 22, one per channel: in a profile with small images only on the channels with the
    runtime configuration, each a scene image of at most Profile.small samples after a COMMIT of its values; else a
    scene image of the generics on every channel. Returns the channels and per channel the configuration, the
    samples and the SDUs of its image."""
    runtime, _ = ocptest.split_channels(ctx.system)
    channels = runtime if ctx.profile.small else ctx.system.channels
    images = {}
    for ch in channels:
        if ctx.profile.small:
            values = ocp.build_values(ch.cfg, ocp.runtime_params(ch.generics))
            nx, ny, nz = (min(a, b) for a, b in zip(ctx.profile.small, (values.nx, values.ny, values.nz)))
            ocptest.commit(regs, ctx, ch, ocp.resized(values, nx, ny, nz))
            cfg = ctx.models[ch.port].next_cfg
            samples = ocp.input_order(cfg, ocp.test_image(cfg, "scene", f"{ctx.seed} {ch.port} {ctx.images}"))
        else:
            cfg = ch.cfg
            samples = image_samples(ctx, ch, "scene", ctx.images)
        ctx.images += 1
        images[ch.port] = (cfg, samples, image_sdus(ctx, ch, samples))
    return channels, images


def traffic_round(regs: Registers, ctx: Context, gap: tuple[int, ...] = ()) -> list[Channel]:
    """One image per channel for the test cases that check the data path after a provoked event, and the round of
    images after the pipeline reset of TC-RS-HW-20 and 22: the images of reset_images, every one complete; with small
    images the values of the generics are committed after them. gap: the ports whose sender skips one Packet Sequence
    Count before the second SDU of the image. The counters are cleared before; every compressed image comes back as
    authenticated chunks and equals the model, the counters match. Returns the channels used."""
    clear_status(regs, ctx)
    channels, images = reset_images(regs, ctx)
    streams = {}
    for port, (_, _, sdus) in images.items():
        if port in gap:
            check(len(sdus) > 1, f"{ctx.system.channels[port].compressor}: an image of one SDU has no second SDU for "
                  "the gap")
            sdus = sdus[:1] + [replace(sdus[1], gap=True)] + sdus[2:]
        streams[port] = sdus
    send_images(regs, ctx, streams)
    if ctx.profile.small:
        for port in images:
            ch = ctx.system.channels[port]
            ocptest.commit(regs, ctx, ch, ocp.build_values(ch.cfg, ocp.runtime_params(ch.generics)))
    check_status(regs, ctx)
    return channels


def reset_round(regs: Registers, ctx: Context) -> None:
    """The round of images after the pipeline reset of TC-RS-HW-20 and 22 (traffic_round)."""
    traffic_round(regs, ctx)


def tc12_far_end_link_reset(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-12: link reset from the far end, no traffic in flight (sw/refsys/linktest.py). The test equipment
    resets the link of its SpaceFibre port by itself, its link must not have been ready while held in reset; the RMAP
    target answers again, the SpaceFibre port reports the far-end link reset (DL-LR-03) and the initialised link with
    all lanes. Restart check right after the link is back: FAR_END_LINK_RESET, ML_ALIGN_TIMEOUTS and DL_RETRIES at most
    1 each, the registers of the lanes, ML_MISALIGNED and the causes of a retry any value, every other error register
    0; recorded and cleared. A round of images (traffic_round) comes back as authenticated chunks and equals the model,
    the counters match. Traffic check: every error register still 0 against the restart check; recorded and
    cleared."""
    linktest.far_end_link_reset(regs, ctx, traffic_round)


def tc13_lane_removal(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-13: lane removal and rejoin from the near end (ML-LM-12, sw/refsys/linktest.py), between rounds of
    images (traffic_round): with the link idle the last lane gets LANE_CTRL.TX_EN = RX_EN = 0; the other lanes carry
    the link and a round of images; the lane rejoins and another round follows. ML_MISALIGNED, DL_RETRIES with
    DL_ERRORS.SEQUENCE and DL_SEQ_COUNT and the registers of the lane may hold any value and are recorded; every other
    error register is still 0. A run that stops here may leave the lane out: program the device again."""
    linktest.lane_removal(regs, ctx, traffic_round)


def tc14_memory_errors(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-14: memory errors injected through ECC_INJECT of the SpaceFibre port, the RMAP target, the Space
    Packet node and the AES-GCM core of the first channel with the runtime configuration, during traffic
    (sw/refsys/ecctest.py): first a single error into every buffer of the data path of the AES-GCM core, one after the
    other, each followed by one image of at most OCR_PROBE_IMAGE samples on that channel (probe_image, one chunk),
    the values of the generics committed after them; then single errors into every buffer that the traffic writes in
    the other blocks, a round of images that equals the model, and the counters of the monitor channels; then double
    errors with an outcome that the test sees: the transmit and the receive row crossing of the SpaceFibre port, each
    followed by a round of images (the frame is sent again, the link stays up), a verified write of the RMAP target
    that ends with the status 1 and a sacrificial Space Packet that the node discards with the code 0x1B. Before each
    clear every other error register is still 0 (systest.caused)."""
    runtime, _ = ocptest.split_channels(ctx.system)
    check(bool(runtime), "no compressor has the runtime configuration (RuntimeConfig_g)")
    ch = runtime[0]
    clear_status(regs, ctx)
    ecctest.ocr_singles(regs, ctx, ch.core, lambda r, c: probe_image(r, c, ch))
    ocptest.commit(regs, ctx, ch, ocp.build_values(ch.cfg, ocp.runtime_params(ch.generics)))
    check_status(regs, ctx)
    ecctest.inject_singles(regs, ctx, ch.port)
    traffic_round(regs, ctx)
    ecctest.check_singles(regs, ctx, ocr=ch.core)
    for channel in ecctest.OFB_DOUBLES:
        ecctest.inject_ofb_double(regs, ctx, channel)
        traffic_round(regs, ctx)
    systest.check_link_state(regs, ctx)
    ecctest.rmap_double(regs, ctx)
    ecctest.spp_double(regs, ctx)
    ecctest.check_doubles(regs, ctx)


def probe_image(regs: Registers, ctx: Context, ch: Channel) -> None:
    """One scene image of at most OCR_PROBE_IMAGE samples (NX, NY, NZ) on the channel ch with the runtime
    configuration, committed before it: its compressed image takes one chunk, one message of the AES-GCM core of the
    channel; it comes back authenticated and equals the model."""
    values = ocp.build_values(ch.cfg, ocp.runtime_params(ch.generics))
    nx, ny, nz = (min(a, b) for a, b in zip(OCR_PROBE_IMAGE, (values.nx, values.ny, values.nz)))
    ocptest.commit(regs, ctx, ch, ocp.resized(values, nx, ny, nz))
    cfg = ctx.models[ch.port].next_cfg
    samples = ocp.input_order(cfg, ocp.test_image(cfg, "scene", f"{ctx.seed} {ch.port} {ctx.images}"))
    ctx.images += 1
    send_images(regs, ctx, {ch.port: image_sdus(ctx, ch, samples)})


def tc15_rmap_errors(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-15: the RMAP target against commands that it refuses, discards or treats specially: the reply, TGT_LAST
    and the counters of every case, window 0 restricted and restored through window 3 (sw/refsys/rmaptest.py). The
    decoder of spfi_compress_encrypt has 13 ports and decodes 20 address bits: a write at 0xD0000, after the last
    register window, ends with the status 1 of an AXI error (systest.System.unmapped_address)."""
    rmaptest.tc15_rmap_errors(regs, ctx, ctx.system.unmapped_address())


def tc16_space_packet_errors(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-16: Space Packets that the Space Packet node discards before and after its APID table, each counted in
    ERR_RX1 to ERR_RX6 and shown in LAST_ERROR (sw/refsys/spptest.py), none received (RX_PACKETS) and none given to a
    compressor. Then one round of images (traffic_round) through the normal paths that the other test cases do not
    take (spptest.sequence_round): on the first channel of the round the Packet Sequence Count of its input APID wraps
    from 16383 to 0 without the Data Loss Indicator (RX_TABLE_ENTRY preset with LAST 16382) and the count of its output
    APID from 16383 to 0 (TX_TABLE_ENTRY preset), on the last channel the input APID has no continuity check and the
    sender skips a count without the Data Loss Indicator, and the send ports take turns (CONFIG.ROUND_ROBIN). Every
    image comes back as authenticated chunks and equals the model; the tables and CONFIG are restored, the counters of
    the discards checked and cleared."""
    s = ctx.system
    clear_status(regs, ctx)
    expected = spptest.discards(regs, ctx)
    check_status(regs, ctx)
    runtime, _ = ocptest.split_channels(s)
    channels = runtime if ctx.profile.small else s.channels
    spptest.sequence_round(regs, ctx, channels[0], channels[-1], traffic_round, continuity=True)
    systest.caused(regs, ctx, "TC-RS-HW-16", expected=expected | {
        f"{s.node}.EVENTS": SPP.field("EVENTS", "RX_DISCARD", 1)})


def tc17_end_of_run(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-17: end of the run: every error and memory error register of the SpaceFibre port, the RMAP target,
    the Space Packet node, the ECC monitor, the AES-GCM cores and the compressors still reads 0 since the baseline of
    TC-RS-HW-01 (the test cases that provoke errors clear what they caused), the leaky RXERR_COUNT of every lane at
    most its baseline; the values, the lanes and the rate of TC-RS-HW-09 are recorded."""
    if ctx.rate:
        systest.record(ctx, f"TC-RS-HW-09: {ctx.rate}")
    systest.end_of_run(regs, ctx)


def taken_samples(cfg: dict, sdus: list[Sdu]) -> int:
    """The samples in these SDUs (every SDU holds whole samples of ceil(D/8) bytes)."""
    return sum(len(sdu.data) for sdu in sdus) // ((cfg["large_d"] + 7) // 8)


def bound_counters(regs: Registers, ctx: Context, done: dict[int, list[bytes]], flight: dict[int, bool]) -> dict:
    """The reload counters after a pipeline reset during traffic (systest.bound_counters, PR-12): N, the largest number
    of chunks that the data sent to a channel can give, is ceil(B / chunk bytes) for every complete image of B bytes
    and ceil(W / chunk bytes) for an image in flight, W the bound of one compressed image of the channel over the
    ranges of its runtime configuration (ocp.worst_image_bytes)."""
    s = ctx.system
    n = {ch.port: sum(-(-len(data) // s.chunk_bytes) for data in done.get(ch.port, []))
         + (-(-ocp.worst_image_bytes(ch.cfg, ch.generics) // s.chunk_bytes) if flight.get(ch.port) else 0)
         for ch in s.channels}
    return systest.bound_counters(regs, ctx, n, " during the traffic")


def tc20_reset_mid_image(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-20: pipeline reset in the middle of an image (sw/refsys/resettest.py). Every channel of the images of
    TC-RS-HW-20 and 22 (reset_images) gets the first half of the SDUs of its image; once the Space Packet node has
    received them all (RX_PACKETS) the channel of the Space Packets is read until it is quiet: what came back are the
    first chunks of the compressed image, authenticated, as many as the samples sent fill. The image is in flight, so
    no status shows the encryption quiet: the reload counter of every key is the bound of the data sent
    (bound_counters, PR-12). Then the pipeline reset, and the channel is read until it is quiet again: no Space
    Packet of the half images follows, except the next chunk cut by the reset (recorded). Every compressor counts 0
    and holds its reset values, every key slot is erased; after the configuration of TC-RS-HW-05 with every key
    loaded again at its bound, a round of images equals the model, with the Packet Sequence Counts from 0 and a first
    invocation counter per channel greater than every counter before the reset."""
    s = ctx.system
    clear_status(regs, ctx)
    channels, images = reset_images(regs, ctx)
    halves = {port: sdus[:max(1, len(sdus) // 2)] for port, (_, _, sdus) in images.items()}
    packets, outputs = sdu_packets(ctx, halves)
    check(not any(outputs.values()), "the model of a channel gives an image for half of its SDUs")
    regs.transport.transmit(ctx.setup.spp_channel, packets)
    regs.wait(s.base(s.node) + SPP.RX_PACKETS, 0xFFFFFFFF, len(packets))
    expected = {}
    for ch in channels:
        cfg, samples, _ = images[ch.port]
        expected[ch.output_apid] = link_packets(ctx, ch, [in_flight(cfg, samples, taken_samples(cfg, halves[ch.port]),
                                                                    s.chunk_bytes)])
    seen = resettest.judge_traffic(ctx, systest.receive_quiet(regs, ctx), expected, "before the pipeline reset",
                                   cut=False)
    counters = bound_counters(regs, ctx, {}, {ch.port: True for ch in channels})
    systest.pipeline_reset(regs, ctx, " of TC-RS-HW-20")
    rest = {apid: links[seen[apid]:] for apid, links in expected.items()}
    resettest.judge_traffic(ctx, systest.receive_quiet(regs, ctx), rest, "after the pipeline reset")
    ocptest.reset_models(ctx)
    for ch in s.channels:
        ocptest.check_pipeline_reset(regs, ctx, ch)
    systest.erased_slots(regs, ctx)
    after_pipeline_reset(regs, ctx, counters)
    reset_round(regs, ctx)


def tc22_reset_during_traffic(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-22: pipeline reset during traffic (sw/refsys/resettest.py). The images of TC-RS-HW-20 and 22
    (reset_images), the channels interleaved SDU by SDU; the far end sends the first k of the n SDUs, k from the seed,
    the slots are queried and the command follows, while the channels compress and encrypt; the reload counter of
    every key is the bound of the data sent (bound_counters, PR-12). The far end then sends nothing until the
    configuration is written again (PR-11) and reads the channel of the Space Packets until it is quiet: what came
    back is per APID a prefix of what the data sent can give (complete images exactly, an image in flight as far as
    its samples taken), the last packet possibly cut by the reset (recorded). RMAP answers and the link is up; the
    counters of the Space Packet node are recorded (Space Packets in flight at the command are dropped or go to
    receive port 0). A second pipeline reset with the link quiet: the reset values as in TC-RS-HW-19; after the
    configuration of TC-RS-HW-05 with every key loaded again at its bound, a round of images equals the model, with
    the Packet Sequence Counts from 0 and a first invocation counter per channel greater than every counter before
    the first reset; every error register outside the processing path holds its value from before the traffic."""
    s = ctx.system
    systest.clear_bw_flags(regs, ctx)
    errors = errorstate.read_state(regs, resettest.outside_items(ctx))
    clear_status(regs, ctx)
    channels, images = reset_images(regs, ctx)
    streams = {port: sdus for port, (_, _, sdus) in images.items()}
    order = [sdu for group in itertools.zip_longest(*(streams[p] for p in sorted(streams))) for sdu in group if sdu]
    k = random.Random(f"{ctx.seed} TC-RS-HW-22").randrange(1, len(order))
    packets, outputs = sdu_packets(ctx, streams, limit=k)
    sent = {port: [sdu for sdu in order[:k] if sdu.port == port] for port in streams}
    systest.record(ctx, f"TC-RS-HW-22: the pipeline reset after {k} of {len(order)} SDUs")
    regs.transport.transmit(ctx.setup.spp_channel, packets)
    expected, done, flight = {}, {}, {}
    for ch in channels:
        cfg, samples, _ = images[ch.port]
        done[ch.port] = [expected_image(ch, o) for o in outputs[ch.port]]
        taken = taken_samples(cfg, sent[ch.port])
        flight[ch.port] = not done[ch.port] and taken > 0
        parts = [(data, None) for data in done[ch.port]]
        if flight[ch.port]:
            parts.append(in_flight(cfg, samples, taken, s.chunk_bytes))
        expected[ch.output_apid] = link_packets(ctx, ch, parts)
    counters = bound_counters(regs, ctx, done, flight)
    systest.pipeline_reset(regs, ctx, " of TC-RS-HW-22, during traffic")
    resettest.judge_traffic(ctx, systest.receive_quiet(regs, ctx), expected, "TC-RS-HW-22")
    systest.check_link_state(regs, ctx)
    node = s.base(s.node)
    systest.record(ctx, f"after the pipeline reset during traffic: {s.node} " + ", ".join(
        f"{name} {regs.read(node + getattr(SPP, name))}" for name in ("RX_PACKETS", "TX_PACKETS", "RX_LOSS")))
    systest.pipeline_reset(regs, ctx, " of TC-RS-HW-22, second command")
    ocptest.reset_models(ctx)
    resettest.check_node_reset(regs, ctx)
    for ch in s.channels:
        ocptest.check_pipeline_reset(regs, ctx, ch)
    systest.erased_slots(regs, ctx)
    resettest.check_members_errors(regs, ctx)
    after_pipeline_reset(regs, ctx, counters)
    reset_round(regs, ctx)
    resettest.check_outside_errors(regs, ctx, errors, "at the end of TC-RS-HW-22")


def tc21_misconfigured_reset(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-21: pipeline reset with misconfigured compressors (sw/refsys/ocptest.py): every compressor with the
    runtime configuration holds a pending COMMIT of other valid values and a refused COMMIT with a value out of range
    (STATUS.CFG_ERROR and CFG_PENDING 1). With the channel of the Space Packets quiet and every key slot at the
    counter after its last chunk (systest.quiet_counters), the pipeline reset: STATUS reads 0, CONTROL to NEXT_BLOCK
    their values of the reset and IMAGE_X to LIMITS the generics; after the configuration of TC-RS-HW-05 with every
    key loaded again at that counter (PR-12), one image on each of these channels equals the model image of the
    generics, not of the values committed before the reset."""
    runtime, _ = ocptest.split_channels(ctx.system)
    check(bool(runtime), "no compressor has the runtime configuration (RuntimeConfig_g)")
    for ch in runtime:
        ocptest.leave_refused(regs, ctx, ch)
    counters = systest.quiet_counters(regs, ctx)
    systest.pipeline_reset(regs, ctx, " of TC-RS-HW-21")
    ocptest.reset_models(ctx)
    for ch in runtime:
        ocptest.check_pipeline_reset(regs, ctx, ch)
    after_pipeline_reset(regs, ctx, counters)
    streams = {}
    for ch in runtime:
        streams[ch.port] = image_sdus(ctx, ch, image_samples(ctx, ch, "scene", ctx.images))
        ctx.images += 1
    send_images(regs, ctx, streams)
    check_status(regs, ctx)


# the state of a run that the test cases of TC-RS-HW-23 continue: the models of the channels, the counts of the input
# and output APIDs, the losses, the traffic since the counters were cleared and the next invocation counters
RUN_STATE = ("models", "cleared", "input_count", "output_count", "pending_loss", "traffic", "next_counter")


def tc23_fresh_after_reset(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-23: fresh after a pipeline reset: with the channel of the Space Packets quiet and every key slot at the
    counter after its last chunk (systest.quiet_counters), the pipeline reset, then TC-RS-HW-02 to 07 again as a run
    that starts from the reset values (systest.fresh_run), its keys loaded at these counters (PR-12): the compressors
    show the values of their generics and take no COMMIT, the Packet Sequence Counts of the output APIDs start at 0,
    every compressed image equals the model and the counters match, as after a new device image."""
    counters = systest.quiet_counters(regs, ctx)
    systest.pipeline_reset(regs, ctx, " of TC-RS-HW-23")
    fresh = make_context(ctx.seed, ctx.profile, ctx.setup, ctx.system, ctx.sdu_bytes)
    tests = [tc02_identification, tc03_rmap, tc04_multi_word, tc05_configure, tc06_compression, tc07_counters]
    try:
        systest.fresh_run(regs, ctx, fresh, tests, counters)
    finally:
        for name in RUN_STATE:
            setattr(ctx, name, getattr(fresh, name))


def tc18_repeated_run(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-18: the test cases of the run before this one run again on the same device, without a reset or a new
    device image, as a second run of the script does (systest.repeat_run): every one passes again. The second run
    continues the Packet Sequence Counts of the first and starts its compressors with the values of the generics
    (TC-RS-HW-05); its records go into those of the run."""
    systest.repeat_run(regs, ctx, make_context(ctx.seed, ctx.profile, ctx.setup, ctx.system, ctx.sdu_bytes))


TESTS = [tc01_link, tc02_identification, tc03_rmap, tc04_multi_word, tc05_configure, tc06_compression,
         tc07_counters, tc08_lost_data, tc09_rate, tc10_runtime_config, tc11_port_registers,
         tc12_far_end_link_reset, tc14_memory_errors, tc15_rmap_errors, tc16_space_packet_errors,
         tc19_pipeline_reset, tc20_reset_mid_image, tc21_misconfigured_reset, tc22_reset_during_traffic,
         tc23_fresh_after_reset, tc13_lane_removal, tc17_end_of_run, tc18_repeated_run]

# Requirements of the cores that the test cases confirm on the board, as section 10 of the hardware test procedure
# lists them: <core>:<group>-<ids>, the IDs written as the procedure writes them, from the documents of every core at
# its pinned version (sw/tests checks both). TC-RS-HW-05 names the continuity check; the other test cases before
# TC-RS-HW-11 and the pipeline reset carry none: the procedure has no coverage table for them (spfi_compress, whose path
# of the images up to the chunks is the same, has the full table).
_OFB_MG = ("OFB:MG-IF", "OFB:MG-CF-01..03", "OFB:MG-PA-01..03", "OFB:MG-ST-01/02/04..07", "OFB:MG-VN-01",
           "OFB:MG-ED-01..03")
_ORMAP_MG = ("ORMAP:MG-IF-01/02", "ORMAP:MG-RF-01/03..05/07")
_SPP_MG = ("SPP:MG-TB-01/02", "SPP:MG-CN-01/02", "SPP:MG-CF-01..03", "SPP:MG-EV-01", "SPP:MG-FT-01/02")
REQUIREMENTS = {
    "TC-RS-HW-05": ("SPP:RE-DM-03",),
    "TC-RS-HW-11": _OFB_MG,
    "TC-RS-HW-12": ("OFB:LN-INIT-03", "OFB:DL-LR-01..05", "OFB:DL-VO-02", "OFB:DL-VI-04", "OFB:DL-ER-06",
                    "OFB:DL-FA-05", "OFB:PA-RS-04") + _OFB_MG,
    "TC-RS-HW-13": ("OFB:LN-INIT-03", "OFB:ML-LM-11..14", "OFB:ML-AL-07..09", "OFB:PA-RS-04", "OFB:CORE-SY-02"),
    "TC-RS-HW-14": ("OFB:DL-RE-03", "OFB:DL-ER-03", "OFB:DL-SQ-02", "OFB:CORE-ED-01/02", "ORMAP:TG-EX-06",
                    "ORMAP:MG-ED-01/02", "SPP:RE-FT-01", "SPP:SE-AS-05", "OCR:CO-FT-01", "OCR:GC-FT-01",
                    "OCR:MG-ECC-01", "OCR:MG-INJ-01", "OCR:MG-EV-01") + _OFB_MG + _SPP_MG,
    "TC-RS-HW-15": ("ORMAP:TG-RX-02/03/06", "ORMAP:TG-TX-02", "ORMAP:TG-AU-01..08", "ORMAP:TG-EX-02/03/05/07/08",
                    "ORMAP:TG-EX-06", "ORMAP:CO-DM-04") + _ORMAP_MG,
    "TC-RS-HW-16": ("SPP:RE-RC-02", "SPP:RE-DM-01", "SPP:RE-DM-02", "SPP:EN-RX-03", "SPP:SE-MX-01",
                    "SPP:CO-SY-01/02/04/08", "SPP:TB-FN-01") + _SPP_MG,
    "TC-RS-HW-17": _OFB_MG,
}
REQUIREMENTS_NOTE = ("Section 10 of the procedure of spfi_compress_encrypt lists the requirements of the cores that "
                     "TC-RS-HW-11 to 17 exercise, and TC-RS-HW-05 names the continuity check; the other test cases carry "
                     "no requirement IDs (spfi_compress, which covers the same cores up to the encryption, has the full "
                     "table).")

# Test cases that a test case builds on; they run before it when it is selected on its own
# The test case that configures the system: after it passed, the recovery after a failure (systest.recover) ends
# with reconfigure
CONFIGURE = tc05_configure


def reconfigure(regs: Registers, ctx: Context) -> None:
    """The end of the recovery after a failure (systest.recover), after its pipeline reset: the models of the
    compressors start again from the reset (ocptest.reset_models), then the configuration of TC-RS-HW-05 with every
    key loaded again at the counter after the last chunk expected plus systest.RECOVERY_COUNTER_GAP
    (after_pipeline_reset, PR-12)."""
    ocptest.reset_models(ctx)
    after_pipeline_reset(regs, ctx, {ch.port: ctx.next_counter[ch.port] + systest.RECOVERY_COUNTER_GAP
                                     for ch in ctx.system.channels})


REQUIRES = {tc03_rmap: [tc01_link], tc06_compression: [tc05_configure],
            tc07_counters: [tc05_configure, tc06_compression], tc08_lost_data: [tc05_configure],
            tc09_rate: [tc05_configure], tc10_runtime_config: [tc05_configure],
            tc12_far_end_link_reset: [tc01_link, tc05_configure], tc13_lane_removal: [tc01_link, tc05_configure],
            tc14_memory_errors: [tc01_link, tc05_configure], tc15_rmap_errors: [tc01_link],
            tc16_space_packet_errors: [tc01_link, tc05_configure],
            tc19_pipeline_reset: [tc01_link, tc05_configure], tc20_reset_mid_image: [tc01_link, tc05_configure],
            tc21_misconfigured_reset: [tc01_link, tc05_configure], tc22_reset_during_traffic: [tc01_link, tc05_configure],
            tc23_fresh_after_reset: [tc01_link, tc05_configure], tc17_end_of_run: [tc01_link],
            tc18_repeated_run: [tc01_link, tc05_configure]}


def select_tests(names: list[str] | None = None) -> list:
    """The test cases of the given names (all without names) with the test cases they build on, in order."""
    return systest.select_tests(names, TESTS, REQUIRES)


def make_context(seed: int, profile: Profile, setup: Setup = Setup(), system: System | None = None,
                 sdu_bytes: int | None = None) -> Context:
    """sdu_bytes: the longest SDU (default: the longest Packet Data Field that the receive buffer holds)."""
    system = system or System()
    systest.check_apids(system, setup)
    longest = system.rx_buffer_bytes - PRIMARY_HEADER_BYTES
    ctx = Context(system=system, setup=setup, seed=seed, profile=profile, sdu_bytes=min(sdu_bytes or longest, longest),
                  clear_bw_flags=profile.clear_bw_flags,
                  **systest.key_material(random.Random(seed), len(system.channels)))
    ctx.models = {c.port: ocp.Channel(c.cfg, c.marks, ocp.runtime_config(c.generics)) for c in system.channels}
    ctx.cleared = {port: ocp.Counts() for port in ctx.models}
    ctx.next_counter = {c.port: ctx.counter[c.port] for c in system.channels}
    return ctx


def run(transport, ctx: Context, tests: list | None = None,
        registers: type[Registers] = Registers) -> list[tuple[str, str | None]]:
    """Runs the test cases in order (all by default) and stops at the first failure; returns the name and the error
    (None when it passed) of every test case that ran."""
    return systest.run(transport, ctx, tests or TESTS, registers)


def records_extra(ctx: Context) -> dict:
    """What the records of a run hold besides the results and the recorded values: the rate of TC-RS-HW-09."""
    return {"rate": ctx.rate}


def main() -> int:
    parser = systest.arguments(__doc__.splitlines()[0], model=True)
    parser.add_argument("--profile", choices=PROFILES, default="lab", help="size of the run (default lab)")
    args = parser.parse_args()
    if args.check_environment:
        return systest.check_environment(args.target or "device", compressor=True, cipher=True)
    if args.target:
        parser.error("--target goes with --check-environment")
    return systest.pytest_main(SYSTEM_DIR, args)


if __name__ == "__main__":
    sys.exit(main())
