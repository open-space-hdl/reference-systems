# ---------------------------------------------------------------------------------------------------
# Copyright (c) 2026 by Julian Schneider
# Authors: Julian Schneider
# ---------------------------------------------------------------------------------------------------
"""Hardware test of spfi_encrypt: RMAP over virtual channel 0, Space Packets over virtual channel 1.

The far end of the SpaceFibre link is a STAR-Ultra PCIe at port 1 of the device. Its channel 0 reaches virtual
channel 0 of port 1 through the routing switch of the device, channel 1 is virtual channel 1 of port 1. Packets for
virtual channel 0 therefore carry a SpaceWire path address (ECSS-E-ST-50-12C Rev.1 5.6.8.3): the leading data
character 3 selects port 1 at the routing switch, which discards it; the replies of the system carry the path
address 1, which the routing switch uses to deliver them to channel 0 (Reply Address of the RMAP commands).

The register banks (base address and identification of every block) and the channels of the ECC monitor come from
the header that the Composer exports with the top level (hdl/spfi_encrypt_regs.h), the encryption channels (receive
port, framer, AES-GCM core, send port with its APID) and the key slots from the Composer file of the system, the
register maps from the headers of the cores. The set-up and the procedure are described with the board target. The
test cases TC-RS-HW-01 to TC-RS-HW-04 and TC-RS-HW-11, the steps of TC-RS-HW-05 and TC-RS-HW-07 that every reference
system takes, the register access and the run are those of sw/refsys/systest.py, the steps of TC-RS-HW-12 and 13
those of sw/refsys/linktest.py, of TC-RS-HW-14 sw/refsys/ecctest.py, of TC-RS-HW-15 sw/refsys/rmaptest.py, of
TC-RS-HW-16 sw/refsys/spptest.py and of TC-RS-HW-19 (pipeline reset) sw/refsys/resettest.py. TC-RS-HW-10, the runtime
configuration of the compressors of the systems with OpenCompact, does not apply: the system has no compressor.

Before the first test case the script discards the packets that an earlier run left on both channels (drain).

Usage: python systems/spfi_encrypt/sw/hardware_test.py --device <STAR-Ultra device name> [--seed N] [--profile P]
       [--packets N] [--test TC-RS-HW-nn ...]
Exit code 0 when every test case passes.
"""

import itertools
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path

SYSTEM_DIR = Path(__file__).resolve().parents[1]
ROOT = SYSTEM_DIR.parents[1]
sys.path.insert(0, str(ROOT / "sw"))

from refsys import chunks, ecctest, errorstate, linktest, resettest, rmaptest, spptest, systest  # noqa: E402
from refsys.composer import SystemFile, instance_of  # noqa: E402
from refsys.regs import RegisterMap  # noqa: E402
from refsys.spp import PRIMARY_HEADER_BYTES, SpacePacket, cptp_decode, cptp_encode  # noqa: E402
# the shared parts under the names that the system model, the system simulation and the tests use
from refsys.systest import (  # noqa: E402, F401
    DRAIN_LIMIT, DRAIN_TIMEOUT, EDAC_CNT, EDAC_INFO, EDAC_IRQ_ENA, LANE_ACTIVE, LINK_INITIALISED, OCR, OCR_INFO,
    OCR_IV, OCR_SLOT, OFB, OMAP, SPP, Registers, Setup, TestFailed, check, consecutive, drain, hex_words,
    load_slot, loaded_slot, query_slot, tc02_identification, tc04_multi_word, tc11_port_registers, test_name)

# register banks of the system and channels of its ECC monitor, exported by the Composer
BANKS = RegisterMap(SYSTEM_DIR / "hdl" / "spfi_encrypt_regs.h", "SPFI_ENCRYPT")

# Assumed lowest rate of the test equipment, for the time-outs of the exchanges of Space Packets (bytes per second)
EQUIPMENT_RATE = 20e6


@dataclass(frozen=True)
class Profile:
    """Size of a test run: packets, the Space Packets of TC-RS-HW-06; stream, the Space Packets per channel of
    TC-RS-HW-09. The hardware test runs the lab profile; the system simulation runs the sim profile, with fewer Space
    Packets in TC-RS-HW-06 and 09 and the same boundary cases (packet_lengths). With clear_bw_flags TC-RS-HW-01 clears
    VC_BW_OVER and VC_BW_UNDER of the SpaceFibre port before their first read (systest.clear_bw_flags)."""

    name: str
    packets: int
    stream: int
    clear_bw_flags: bool = False


PROFILES = {p.name: p for p in (Profile("lab", 40, 384), Profile("sim", 8, 2, clear_bw_flags=True))}

# TC-RS-HW-08: the Space Packets per channel and those of them (from 0) that the sender leaves out: a gap of one
# Packet Sequence Count and a gap of two
LOST_PACKETS = 8
LOST = (1, 4, 5)
# TC-RS-HW-14: the bytes of the Space Packet that takes the single error of one buffer of an AES-GCM core
OCR_PROBE_BYTES = 16


@dataclass(frozen=True)
class Channel:
    """One encryption channel: receive port of the Space Packet node, framer, AES-GCM core, send port."""

    port: int
    framer: str
    core: str
    output_apid: int
    slot: int
    key_slots: int


class System(systest.System):
    """What the test needs to know about spfi_encrypt, from its Composer file."""

    def __init__(self, path: Path = SYSTEM_DIR / "spfi_encrypt.composer.json"):
        super().__init__(path, BANKS)

    def channel(self, f: SystemFile, port: int) -> Channel:
        framer = instance_of(f.connection_from(f"{self.node}.M_Rx[{port}]")["to"])
        return Channel(port=port, **systest.encryption(f, framer))


@dataclass
class Traffic:
    """What the system has taken and sent since its counters were cleared."""

    packets: int = 0
    losses: int = 0
    chunks: int = 0


@dataclass
class Context(systest.Context):
    packets: int
    stream: int = PROFILES["lab"].stream
    chunks: int = 0
    output_count: dict[int, int] = field(default_factory=dict)        # APID: expected next Packet Sequence Count
    input_count: dict[int, int] = field(default_factory=dict)         # APID: next Packet Sequence Count
    pending_loss: set[int] = field(default_factory=set)               # APIDs whose last Space Packet was left out
    traffic: Traffic = field(default_factory=Traffic)
    rounds: int = 0                                                   # rounds of Space Packets (traffic_round)
    rate: str = ""


@dataclass(frozen=True)
class Item:
    """A Space Packet of an input APID for channel port: a lost one is left out by the sender, which skips its Packet
    Sequence Count, so that the Space Packet node with the continuity check of the APID sets the Data Loss Indicator
    of the next one; before a packet with gap the sender skips one Packet Sequence Count and sends it (an APID without
    the continuity check)."""

    port: int
    data: bytes
    lost: bool = False
    gap: bool = False


def tc01_link(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-01: the link is up with all lanes, the SpaceFibre port answers over RMAP, the lanes are recorded
    (sw/refsys/systest.py); then the baseline of the error and memory error registers of every block: recorded,
    cleared and read again as 0 (refsys.errorstate). In a profile with clear_bw_flags VC_BW_OVER and VC_BW_UNDER are
    cleared before the baseline reads them (systest.clear_bw_flags)."""
    systest.tc01_link(regs, ctx)
    systest.clear_bw_flags(regs, ctx)
    systest.baseline(regs, ctx)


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
    """TC-RS-HW-05: input APID i goes to receive port i; the Packet Sequence Counts of the output APIDs are read
    (systest.read_start_counts); the key slot of every AES-GCM core is loaded with its own key and generated IVs."""
    s = ctx.system
    node = s.base(s.node)
    systest.route_inputs(regs, ctx)
    systest.read_start_counts(regs, ctx)
    systest.load_keys(regs, ctx)
    systest.clear_counters(regs, [node + SPP.RX_PACKETS, node + SPP.TX_PACKETS]
                           + [s.base(c.core) + OCR.ENCRYPTIONS for c in s.channels])


def packet_lengths(system: System, packets: int, rng: random.Random) -> list[int]:
    """Data lengths of the Space Packets of TC-RS-HW-06: first the boundary cases (1 byte, one byte less than, equal
    to and one byte more than a chunk, the longest packet), then random lengths."""
    # RxBufferBytes_g holds the longest Space Packet (OpenSPP user guide, integration constraints)
    max_bytes = longest(system)
    n = system.chunk_bytes
    boundary = [1, n - 1, n, n + 1, max_bytes]
    if packets < len(boundary):
        raise ValueError(f"TC-RS-HW-06 needs at least {len(boundary)} Space Packets for its boundary cases")
    return boundary + [rng.randint(1, max_bytes) for _ in range(packets - len(boundary))]


def longest(system: System) -> int:
    """The data of the longest Space Packet that the receive buffer of the Space Packet node holds."""
    return system.rx_buffer_bytes - PRIMARY_HEADER_BYTES


def tc06_encryption(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-06: Space Packets of the input APIDs come back as authenticated chunks with the APID of their
    channel; every chunk decrypts with the key of its channel and the chunks give the input packets."""
    rng = random.Random(ctx.seed)
    ctx.chunks = send_packets(regs, ctx, packet_lengths(ctx.system, ctx.packets, rng), rng)


def send_packets(regs: Registers, ctx: Context, lengths: list[int], rng: random.Random,
                 first_count: int | None = None) -> int:
    """Sends Space Packets of these data lengths, the channels in turn, and checks the chunks that come back
    (check_chunks), the Packet Sequence Counts from first_count if given. Returns the number of chunks."""
    s, setup = ctx.system, ctx.setup
    n = s.chunk_bytes
    sent: dict[int, list[bytes]] = {c.port: [] for c in s.channels}
    packets = []
    for k, length in enumerate(lengths):
        ch = s.channels[k % len(s.channels)]
        data = rng.randbytes(length)
        sent[ch.port].append(data)
        packet = SpacePacket(apid=setup.input_apid_base + ch.port, data=data, sequence_count=k).encode()
        packets.append(cptp_encode(packet, setup.system_tla))
    expected = sum(len(chunks.split(d, n)) for ds in sent.values() for d in ds)
    received = regs.transport.exchange(setup.spp_channel, packets, setup.spp_channel, expected, timeout=10.0)
    check_chunks(ctx, received, sent, first_count)
    return expected


def check_chunks(ctx: Context, received: list[bytes], sent: dict[int, list[bytes]],
                 first_count: int | None = None) -> None:
    """Checks the chunks that came back for the Space Packets sent to every channel: the APID of the channel,
    consecutive Packet Sequence Counts from first_count if given, else from the next count of the APID when it is known
    (ctx.output_count), authenticated with the key of the channel, its fixed field, the invocation counters from the
    next counter of its key slot (next_counter), and the chunks give the packets sent."""
    s, setup = ctx.system, ctx.setup
    by_apid: dict[int, list[SpacePacket]] = {c.output_apid: [] for c in s.channels}
    for raw in received:
        _, payload = cptp_decode(raw, setup.far_end_tla)
        packet = SpacePacket.decode(payload)
        check(packet.apid in by_apid, f"output packet with APID 0x{packet.apid:03X}")
        by_apid[packet.apid].append(packet)
    for k, ch in enumerate(s.channels):
        out = by_apid[ch.output_apid]
        counts = [p.sequence_count for p in out]
        first = first_count if first_count is not None else ctx.output_count.get(ch.output_apid)
        check(all(b == (a + 1) & 0x3FFF for a, b in zip(counts, counts[1:])),
              f"APID {ch.output_apid}: Packet Sequence Counts {counts[:8]}")
        check(first is None or not counts or counts[0] == first,
              f"APID {ch.output_apid}: Packet Sequence Counts {counts[:8]}, expected from {first}")
        if counts:
            ctx.output_count[ch.output_apid] = (counts[-1] + 1) & 0x3FFF
        decrypted = []
        for p in out:
            try:
                chunk = chunks.decrypt(ctx.keys[k], p.data)
            except chunks.ChunkError as err:
                raise TestFailed(f"APID {ch.output_apid}: {err}") from err
            check(chunk.fixed == ctx.fixed[k], f"APID {ch.output_apid}: fixed field 0x{chunk.fixed:08X}")
            decrypted.append(chunk)
        if decrypted:
            check(min(c.counter for c in decrypted) == ctx.next_counter[ch.port], f"APID {ch.output_apid}: first "
                  f"counter {min(c.counter for c in decrypted)}, expected {ctx.next_counter[ch.port]}")
            ctx.next_counter[ch.port] += len(decrypted)
        try:
            packets_back = chunks.reassemble(decrypted)
        except chunks.ChunkError as err:
            raise TestFailed(f"APID {ch.output_apid}: {err}") from err
        check(packets_back == sent[ch.port], f"APID {ch.output_apid}: decrypted packets differ from the input")
        ctx.log.emit("packets", f"APID {ch.output_apid}: {len(out)} chunks, Packet Sequence Counts "
                     f"{counts[0] if counts else '-'} to {counts[-1] if counts else '-'}, every chunk authenticated "
                     "and "
                     f"decrypted with the key of its channel, {len(sent[ch.port])} Space Packets of "
                     f"{sum(len(d) for d in sent[ch.port])} bytes equal to those sent", "pass", apid=ch.output_apid,
                     chunks=len(out), counts=[counts[0], counts[-1]] if counts else [],
                     lengths=[len(p.data) for p in out], packets=[len(d) for d in sent[ch.port]])


def tc07_counters(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-07: counters match the traffic, no error and no memory error is counted."""
    s = ctx.system
    node = s.base(s.node)
    regs.expect(node + SPP.RX_PACKETS, ctx.packets, "RX_PACKETS of the Space Packet node")
    regs.expect(node + SPP.TX_PACKETS, ctx.chunks, "TX_PACKETS of the Space Packet node")
    encryptions = systest.ocr_counters(regs, ctx)
    check(encryptions == ctx.chunks, f"{encryptions} encryptions, {ctx.chunks} chunks")
    systest.ecc_counters(regs, ctx)


def clear_status(regs: Registers, ctx: Context) -> None:
    """Clears the packet and loss counters of the Space Packet node and the encryption counters of the AES-GCM
    cores."""
    s = ctx.system
    node = s.base(s.node)
    systest.clear_counters(regs, [node + SPP.RX_PACKETS, node + SPP.TX_PACKETS, node + SPP.RX_LOSS]
                           + [s.base(c.core) + OCR.ENCRYPTIONS for c in s.channels])
    ctx.traffic = Traffic()


def check_status(regs: Registers, ctx: Context) -> None:
    """The counters match the traffic since they were cleared: the Space Packets received, the chunks sent and
    encrypted, the losses; no AES-GCM core and no channel of the ECC monitor counts an error."""
    s = ctx.system
    node = s.base(s.node)
    t = ctx.traffic
    regs.expect(node + SPP.RX_PACKETS, t.packets, "RX_PACKETS of the Space Packet node")
    regs.expect(node + SPP.TX_PACKETS, t.chunks, "TX_PACKETS of the Space Packet node")
    regs.expect(node + SPP.RX_LOSS, t.losses, "RX_LOSS of the Space Packet node")
    encryptions = systest.ocr_counters(regs, ctx)
    check(encryptions == t.chunks, f"{encryptions} encryptions, {t.chunks} chunks")
    systest.ecc_counters(regs, ctx)


def link_items(ctx: Context, streams: dict[int, list[Item]]) -> tuple[list[bytes], dict[int, list[bytes]]]:
    """The link packets of the Space Packets of every channel, the channels interleaved packet by packet, with the
    Packet Sequence Counts of every input APID from its next count (ctx.input_count), and per channel the data of the
    Space Packets sent (the lost ones left out)."""
    setup = ctx.setup
    order = [item for group in itertools.zip_longest(*(streams[p] for p in sorted(streams))) for item in group if item]
    packets, sent = [], {ch.port: [] for ch in ctx.system.channels}
    for item in order:
        apid = setup.input_apid_base + item.port
        count = (ctx.input_count.get(apid, 0) + item.gap) & 0x3FFF
        ctx.input_count[apid] = (count + 1) & 0x3FFF
        if item.lost:
            ctx.pending_loss.add(apid)
            continue
        loss = apid in ctx.pending_loss
        ctx.pending_loss.discard(apid)
        packets.append(cptp_encode(SpacePacket(apid=apid, data=item.data, sequence_count=count).encode(),
                                   setup.system_tla))
        sent[item.port].append(item.data)
        ctx.traffic.packets += 1
        ctx.traffic.losses += loss
    return packets, sent


def exchange_items(regs: Registers, ctx: Context, streams: dict[int, list[Item]]) -> dict[int, list[bytes]]:
    """Sends the Space Packets of every channel (link_items) and checks the chunks that come back (check_chunks);
    returns per channel the data of the Space Packets sent. The link packets and the expected count are built before
    the transfer, which alone is timed (Context.transfer)."""
    s, setup = ctx.system, ctx.setup
    packets, sent = link_items(ctx, streams)
    expected = sum(len(chunks.split(d, s.chunk_bytes)) for ds in sent.values() for d in ds)
    size = sum(len(p) for p in packets) + sum(len(d) for ds in sent.values() for d in ds) + chunks.OVERHEAD * expected
    prepared = regs.transport.prepare(setup.spp_channel, packets, setup.spp_channel, expected)
    received, timing = regs.transport.run_prepared(prepared, timeout=10.0 + size / EQUIPMENT_RATE)
    ctx.transfer = {"timing": timing, "sent": sum(len(p) for p in packets), "received": sum(len(r) for r in received)}
    check_chunks(ctx, received, sent)
    ctx.traffic.chunks += len(received)
    return sent


def traffic_round(regs: Registers, ctx: Context, gap: tuple[int, ...] = ()) -> list[Channel]:
    """One Space Packet of one byte more than a chunk per channel, for the test cases that check the data path after a
    provoked event; gap: the ports whose sender skips one Packet Sequence Count before the packet. The counters are
    cleared before and match after; every packet comes back as its two chunks; returns the channels used."""
    clear_status(regs, ctx)
    rng = random.Random(f"{ctx.seed} {ctx.current} round {ctx.rounds}")
    ctx.rounds += 1
    channels = ctx.system.channels
    streams = {ch.port: [Item(ch.port, rng.randbytes(ctx.system.chunk_bytes + 1), gap=ch.port in gap)]
               for ch in channels}
    exchange_items(regs, ctx, streams)
    check_status(regs, ctx)
    return channels


def tc08_lost_data(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-08: lost Space Packets. The receive APID table checks the Packet Sequence Count of every input APID
    (route_inputs with the continuity check), the counters are cleared; per channel LOST_PACKETS Space Packets of
    random lengths, of which the sender leaves out those of LOST and skips their counts. The Space Packet node sets the
    Data Loss Indicator of the packet after each gap and counts it (RX_LOSS); the framer takes no loss indicator, so
    every packet that arrives comes back as its chunks and the invocation counters run on without a gap (a lost packet
    uses none). The counters match; the table entries are written again as TC-RS-HW-05 writes them."""
    clear_status(regs, ctx)
    systest.route_inputs(regs, ctx, continuity=True)
    rng = random.Random(f"{ctx.seed} TC-RS-HW-08")
    streams = {ch.port: [Item(ch.port, rng.randbytes(rng.randint(1, longest(ctx.system))), lost=k in LOST)
                         for k in range(LOST_PACKETS)] for ch in ctx.system.channels}
    exchange_items(regs, ctx, streams)
    check_status(regs, ctx)
    systest.route_inputs(regs, ctx)


def tc09_rate(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-09: all channels encrypt a stream of the longest Space Packets at once, as fast as the test equipment
    sends them (Context.stream per channel); every packet comes back as its chunks, the counters match. The rate is
    recorded (systest.packet_rate_text): the packets are built before the transfer, which alone is timed, and checked
    after it."""
    clear_status(regs, ctx)
    rng = random.Random(f"{ctx.seed} TC-RS-HW-09")
    streams = {ch.port: [Item(ch.port, rng.randbytes(longest(ctx.system))) for _ in range(ctx.stream)]
               for ch in ctx.system.channels}
    sent = exchange_items(regs, ctx, streams)
    data = sum(len(d) for ds in sent.values() for d in ds)
    ctx.rate = systest.packet_rate_text(ctx.transfer, sum(len(ds) for ds in sent.values()), data,
                                        ctx.traffic.chunks)
    systest.record(ctx, f"rate: {ctx.rate}")
    check_status(regs, ctx)


def tc12_far_end_link_reset(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-12: link reset from the far end, no traffic in flight (sw/refsys/linktest.py). The test equipment
    resets the link of its SpaceFibre port by itself, its link must not have been ready while held in reset; the RMAP
    target answers again, the SpaceFibre port reports the far-end link reset (DL-LR-03) and the initialised link with
    all lanes. Restart check right after the link is back: FAR_END_LINK_RESET, ML_ALIGN_TIMEOUTS and DL_RETRIES at most
    1 each, the registers of the lanes, ML_MISALIGNED and the causes of a retry any value, every other error register
    0; recorded and cleared. A round of Space Packets (traffic_round) comes back as its chunks, the counters match.
    Traffic check: every error register still 0 against the restart check; recorded and cleared."""
    linktest.far_end_link_reset(regs, ctx, traffic_round, "Space Packets")


def tc13_lane_removal(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-13: lane removal and rejoin from the near end (ML-LM-12, sw/refsys/linktest.py), between rounds of
    Space Packets (traffic_round): with the link idle the last lane gets LANE_CTRL.TX_EN = RX_EN = 0; the other lanes
    carry the link and a round of Space Packets; the lane rejoins and another round follows. ML_MISALIGNED, DL_RETRIES
    with DL_ERRORS.SEQUENCE and DL_SEQ_COUNT and the registers of the lane may hold any value and are recorded; every
    other error register is still 0. A run that stops here may leave the lane out: program the device again."""
    linktest.lane_removal(regs, ctx, traffic_round)


def tc14_memory_errors(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-14: memory errors injected through ECC_INJECT of the SpaceFibre port, the RMAP target, the Space
    Packet node and the AES-GCM core of channel 0 during traffic (sw/refsys/ecctest.py): first a single error into
    every buffer of the data path of the AES-GCM core, one after the other, each followed by one Space Packet of
    OCR_PROBE_BYTES bytes on channel 0 (one chunk); then single errors into every buffer that the traffic writes in
    the other blocks, a round of Space Packets that come back as their chunks, the receive APID table entries of the
    input APIDs written again as TC-RS-HW-05 writes them (without the continuity check no Space Packet writes the
    receive table, so these writes take its error), and the counters of the monitor channels; then double errors with an outcome that the test sees: the transmit and the receive row crossing of the
    SpaceFibre port, each followed by a round of Space Packets (the frame is sent again, the link stays up), a verified
    write of the RMAP target that ends with the status 1 and a sacrificial Space Packet that the node discards with
    the code 0x1B. Before each clear every other error register is still 0 (systest.caused)."""
    ch = ctx.system.channels[0]
    clear_status(regs, ctx)
    ecctest.ocr_singles(regs, ctx, ch.core, lambda r, c: probe_packet(r, c, ch))
    check_status(regs, ctx)
    ecctest.inject_singles(regs, ctx, ch.port)
    traffic_round(regs, ctx)
    systest.route_inputs(regs, ctx)
    ecctest.check_singles(regs, ctx, ocr=ch.core)
    for channel in ecctest.OFB_DOUBLES:
        ecctest.inject_ofb_double(regs, ctx, channel)
        traffic_round(regs, ctx)
    systest.check_link_state(regs, ctx)
    ecctest.rmap_double(regs, ctx)
    ecctest.spp_double(regs, ctx)
    ecctest.check_doubles(regs, ctx)


def probe_packet(regs: Registers, ctx: Context, ch: Channel) -> None:
    """One Space Packet of OCR_PROBE_BYTES random bytes on the channel ch: one chunk, one message of its AES-GCM core;
    it comes back as its chunk."""
    rng = random.Random(f"{ctx.seed} {ctx.current} round {ctx.rounds}")
    ctx.rounds += 1
    exchange_items(regs, ctx, {ch.port: [Item(ch.port, rng.randbytes(OCR_PROBE_BYTES))]})


def tc15_rmap_errors(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-15: the RMAP target against commands that it refuses, discards or treats specially: the reply, TGT_LAST
    and the counters of every case, window 0 restricted and restored through window 3 (sw/refsys/rmaptest.py). The
    decoder of spfi_encrypt has 9 ports and decodes 20 address bits: a write at 0x90000, after the last register
    window, ends with the status 1 of an AXI error (systest.System.unmapped_address)."""
    rmaptest.tc15_rmap_errors(regs, ctx, ctx.system.unmapped_address())


def tc16_space_packet_errors(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-16: Space Packets that the Space Packet node discards before and after its APID table, each counted in
    ERR_RX1 to ERR_RX6 and shown in LAST_ERROR (sw/refsys/spptest.py), none received (RX_PACKETS) and none given to a
    framer. Then one round of Space Packets (traffic_round) through the normal paths that the other test cases do not
    take (spptest.sequence_round): on channel 0 the Packet Sequence Count of its input APID wraps from 16383 to 0
    without the Data Loss Indicator (continuity check on, RX_TABLE_ENTRY preset with LAST 16382) and the count of its
    output APID from 16383 to 0 (TX_TABLE_ENTRY preset), on the last channel the sender skips a count, and the send
    ports take turns (CONFIG.ROUND_ROBIN). Every packet comes back as its chunks; the tables and CONFIG are restored
    as TC-RS-HW-05 writes them, the counters of the discards checked and cleared."""
    s = ctx.system
    clear_status(regs, ctx)
    expected = spptest.discards(regs, ctx)
    check_status(regs, ctx)
    spptest.sequence_round(regs, ctx, s.channels[0], s.channels[-1], traffic_round, continuity=False)
    systest.caused(regs, ctx, "TC-RS-HW-16", expected=expected | {
        f"{s.node}.EVENTS": SPP.field("EVENTS", "RX_DISCARD", 1)})


def tc17_end_of_run(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-17: end of the run: every error and memory error register of the SpaceFibre port, the RMAP target,
    the Space Packet node, the ECC monitor and the AES-GCM cores still reads 0 since the baseline of TC-RS-HW-01 (the
    test cases that provoke errors clear what they caused), the leaky RXERR_COUNT of every lane at most its baseline;
    the values, the lanes and the rate of TC-RS-HW-09 are recorded."""
    if ctx.rate:
        systest.record(ctx, f"TC-RS-HW-09: {ctx.rate}")
    systest.end_of_run(regs, ctx)


def after_pipeline_reset(regs: Registers, ctx: Context, counters: dict[int, int]) -> None:
    """The configuration of TC-RS-HW-05 again after a pipeline reset, which returned it to its reset values: input
    APID i goes to receive port i, every key is loaded again with the invocation counter of its channel in counters
    (PR-12), the counters are cleared. The Packet Sequence Count of every output APID starts again at 0."""
    s = ctx.system
    ctx.output_count.update({ch.output_apid: 0 for ch in s.channels})
    ctx.pending_loss.clear()
    systest.route_inputs(regs, ctx)
    systest.load_keys(regs, ctx, counters)
    systest.clear_counters(regs, [s.base(s.node) + SPP.RX_PACKETS, s.base(s.node) + SPP.TX_PACKETS]
                           + [s.base(c.core) + OCR.ENCRYPTIONS for c in s.channels])


def tc19_pipeline_reset(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-19: pipeline reset at rest (sw/refsys/resettest.py). One Space Packet per channel leaves counts in
    the Space Packet node and the AES-GCM cores; an entry of each APID table and CONFIG.ROUND_ROBIN are left in the
    node, the last window of the RMAP target, IRQ_ENA of the ECC monitor and DL_BC_INTERVAL of the SpaceFibre port
    outside the processing path. The writes that the pipeline reset controller ignores change neither STATUS.COUNT
    nor the table entry. With the channel of the Space Packets quiet and every key slot at the counter after its last
    chunk (systest.quiet_counters), the command resets the processing path: the Space Packet node holds its reset
    values, every key slot is erased and every AES-GCM core counts 0, nothing outside changed; a second command counts
    once more. After the configuration of TC-RS-HW-05 with every key loaded again at the counter after its last chunk
    (PR-12), one Space Packet per channel comes back as chunks whose Packet Sequence Counts start at 0 and whose
    first invocation counter is greater than the last one before the reset."""
    s = ctx.system
    rng = random.Random(f"{ctx.seed} TC-RS-HW-19")
    lengths = [s.chunk_bytes + 1] * len(s.channels)
    send_packets(regs, ctx, lengths, rng)
    resettest.leave_in_node(regs, ctx)
    left = resettest.leave_outside(regs, ctx)
    resettest.ignored_writes(regs, ctx)
    counters = systest.quiet_counters(regs, ctx)
    systest.pipeline_reset(regs, ctx, " of TC-RS-HW-19")
    resettest.check_node_reset(regs, ctx)
    systest.erased_slots(regs, ctx)
    resettest.check_members_errors(regs, ctx)
    resettest.check_outside(regs, ctx, left)
    systest.pipeline_reset(regs, ctx, " of TC-RS-HW-19, second command")
    resettest.check_node_reset(regs, ctx)
    resettest.restore_outside(regs, ctx, left)
    after_pipeline_reset(regs, ctx, counters)
    send_packets(regs, ctx, lengths, rng, first_count=0)
    for ch in s.channels:
        systest.record(ctx, f"{ch.core}: first invocation counter after the reload {counters[ch.port]}, last before "
                       f"the pipeline reset {counters[ch.port] - 1}")


def link_packets(ctx: Context, ch: Channel, packets: list[bytes]) -> list[bytes]:
    """The link packets in which the system sends the chunks of these input Space Packets of a channel: the
    authenticated chunks of its framer and AES-GCM core, the invocation counters from the next one of its key slot
    (ctx.next_counter), each in a CPTP packet of a Space Packet with the APID of the channel, the Packet Sequence
    Counts from the next one of the APID (ctx.output_count), as the model of the system builds them."""
    apid = ch.output_apid
    count, counter = ctx.output_count.get(apid, 0), ctx.next_counter[ch.port]
    out = []
    for pos, part in itertools.chain.from_iterable(chunks.split(data, ctx.system.chunk_bytes) for data in packets):
        chunk = chunks.encrypt(ctx.keys[ch.port], ctx.fixed[ch.port], counter, pos, part)
        out.append(cptp_encode(SpacePacket(apid=apid, data=chunk, sequence_count=count).encode(),
                               ctx.setup.far_end_tla))
        count, counter = (count + 1) & 0x3FFF, counter + 1
    return out


def tc22_reset_during_traffic(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-22: pipeline reset during traffic (sw/refsys/resettest.py). The Packet Sequence Counts of the output
    APIDs are read; of the Space Packets of TC-RS-HW-06 (the channels in turn) the far end sends the first k, k from
    the seed, the slots are queried and the command follows, while the channels encrypt; the reload counter of every
    key is the number of chunks of the packets sent (systest.bound_counters, PR-12). The far end then sends nothing
    until the configuration is written again (PR-11) and reads the channel of the Space Packets until it is quiet:
    what came back is per APID a prefix of the chunks of the packets sent, the last one possibly cut by the reset
    (recorded). RMAP answers and the link is up; the counters of the Space Packet node are recorded. A second pipeline
    reset with the link quiet: the reset values as in TC-RS-HW-19; after the configuration of TC-RS-HW-05 with every
    key loaded again at its bound, one Space Packet per channel comes back as chunks with Packet Sequence Counts from
    0 and a first invocation counter greater than every counter before the first reset; every error register outside
    the processing path holds its value from before the traffic."""
    s, setup = ctx.system, ctx.setup
    systest.clear_bw_flags(regs, ctx)
    errors = errorstate.read_state(regs, resettest.outside_items(ctx))
    systest.read_start_counts(regs, ctx)
    rng = random.Random(f"{ctx.seed} TC-RS-HW-22")
    lengths = packet_lengths(s, ctx.packets, rng)
    k = rng.randrange(1, len(lengths))
    sent: dict[int, list[bytes]] = {c.port: [] for c in s.channels}
    packets = []
    for n, length in enumerate(lengths[:k]):
        ch = s.channels[n % len(s.channels)]
        data = rng.randbytes(length)
        sent[ch.port].append(data)
        packet = SpacePacket(apid=setup.input_apid_base + ch.port, data=data, sequence_count=n).encode()
        packets.append(cptp_encode(packet, setup.system_tla))
    systest.record(ctx, f"TC-RS-HW-22: the pipeline reset after {k} of {len(lengths)} Space Packets")
    regs.transport.transmit(setup.spp_channel, packets)
    expected = {ch.output_apid: link_packets(ctx, ch, sent[ch.port]) for ch in s.channels}
    counters = systest.bound_counters(regs, ctx, {port: sum(len(chunks.split(d, s.chunk_bytes)) for d in datas)
                                                  for port, datas in sent.items()}, " during the traffic")
    systest.pipeline_reset(regs, ctx, " of TC-RS-HW-22, during traffic")
    resettest.judge_traffic(ctx, systest.receive_quiet(regs, ctx), expected, "TC-RS-HW-22")
    systest.check_link_state(regs, ctx)
    node = s.base(s.node)
    systest.record(ctx, f"after the pipeline reset during traffic: {s.node} " + ", ".join(
        f"{name} {regs.read(node + getattr(SPP, name))}" for name in ("RX_PACKETS", "TX_PACKETS", "RX_LOSS")))
    systest.pipeline_reset(regs, ctx, " of TC-RS-HW-22, second command")
    resettest.check_node_reset(regs, ctx)
    systest.erased_slots(regs, ctx)
    resettest.check_members_errors(regs, ctx)
    after_pipeline_reset(regs, ctx, counters)
    send_packets(regs, ctx, [s.chunk_bytes + 1] * len(s.channels), rng, first_count=0)
    resettest.check_outside_errors(regs, ctx, errors, "at the end of TC-RS-HW-22")


def tc23_fresh_after_reset(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-23: fresh after a pipeline reset: with the channel of the Space Packets quiet and every key slot at the
    counter after its last chunk (systest.quiet_counters), the pipeline reset, then TC-RS-HW-02 to 07 again as a run
    that starts from the reset values (systest.fresh_run), its keys loaded at these counters (PR-12): the Packet
    Sequence Counts of the output APIDs start at 0, every Space Packet comes back as its chunks and the counters
    match, as after a new device image."""
    counters = systest.quiet_counters(regs, ctx)
    systest.pipeline_reset(regs, ctx, " of TC-RS-HW-23")
    fresh = fresh_context(ctx)
    tests = [tc02_identification, tc03_rmap, tc04_multi_word, tc05_configure, tc06_encryption, tc07_counters]
    try:
        systest.fresh_run(regs, ctx, fresh, tests, counters)
    finally:
        ctx.next_counter = fresh.next_counter
        ctx.output_count = fresh.output_count


def tc18_repeated_run(regs: Registers, ctx: Context) -> None:
    """TC-RS-HW-18: the test cases of the run before this one run again on the same device, without a reset or a new
    device image, as a second run of the script does (systest.repeat_run): every one passes again. The second run
    continues the Packet Sequence Counts of the first (TC-RS-HW-05 reads them); its records go into those of the
    run."""
    systest.repeat_run(regs, ctx, fresh_context(ctx))


TESTS = [tc01_link, tc02_identification, tc03_rmap, tc04_multi_word, tc05_configure, tc06_encryption,
         tc07_counters, tc08_lost_data, tc09_rate, tc11_port_registers, tc12_far_end_link_reset, tc14_memory_errors,
         tc15_rmap_errors, tc16_space_packet_errors, tc19_pipeline_reset, tc22_reset_during_traffic,
         tc23_fresh_after_reset, tc13_lane_removal, tc17_end_of_run, tc18_repeated_run]

# Requirements of the cores that the test cases confirm on the board, as section 10 of the hardware test procedure
# lists them: <core>:<group>-<ids>, the IDs written as the procedure writes them, from the documents of every core at
# its pinned version (sw/tests checks both). The test cases before TC-RS-HW-08 and the pipeline reset carry none:
# the procedure has no coverage table for them.
_OFB_MG = ("OFB:MG-IF", "OFB:MG-CF-01..03", "OFB:MG-PA-01..03", "OFB:MG-ST-01/02/04..07", "OFB:MG-VN-01",
           "OFB:MG-ED-01..03")
_ORMAP_MG = ("ORMAP:MG-IF-01/02", "ORMAP:MG-RF-01/03..05/07")
_SPP_MG = ("SPP:MG-TB-01/02", "SPP:MG-CN-01/02", "SPP:MG-CF-01..03", "SPP:MG-EV-01", "SPP:MG-FT-01/02")
REQUIREMENTS = {
    "TC-RS-HW-08": ("SPP:RE-DM-01", "SPP:RE-DM-03", "SPP:MG-CN-02"),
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
REQUIREMENTS_NOTE = ("Section 10 of the procedure of spfi_encrypt lists the requirements of the cores that TC-RS-HW-08 "
                     "and TC-RS-HW-11 to 17 exercise; the other test cases carry no requirement IDs.")

# Test cases that a test case builds on; they run before it when it is selected on its own. The checks of the error
# registers build on the baseline of TC-RS-HW-01
# The test case that configures the system: after it passed, the recovery after a failure (systest.recover) ends
# with reconfigure
CONFIGURE = tc05_configure


def reconfigure(regs: Registers, ctx: Context) -> None:
    """The end of the recovery after a failure (systest.recover), after its pipeline reset: the Packet Sequence Counts
    of the output APIDs start again at 0, then the configuration of TC-RS-HW-05 with every key loaded again at the
    counter after the last chunk expected plus systest.RECOVERY_COUNTER_GAP (after_pipeline_reset, PR-12)."""
    after_pipeline_reset(regs, ctx, {ch.port: ctx.next_counter[ch.port] + systest.RECOVERY_COUNTER_GAP
                                     for ch in ctx.system.channels})


REQUIRES = {tc03_rmap: [tc01_link], tc06_encryption: [tc05_configure],
            tc07_counters: [tc05_configure, tc06_encryption], tc08_lost_data: [tc05_configure],
            tc09_rate: [tc05_configure], tc12_far_end_link_reset: [tc01_link, tc05_configure],
            tc13_lane_removal: [tc01_link, tc05_configure], tc14_memory_errors: [tc01_link, tc05_configure],
            tc15_rmap_errors: [tc01_link], tc16_space_packet_errors: [tc01_link, tc05_configure],
            tc19_pipeline_reset: [tc01_link, tc05_configure], tc22_reset_during_traffic: [tc01_link, tc05_configure],
            tc23_fresh_after_reset: [tc01_link, tc05_configure], tc17_end_of_run: [tc01_link],
            tc18_repeated_run: [tc01_link, tc05_configure]}


def select_tests(names: list[str] | None = None) -> list:
    """The test cases of the given names (all without names) with the test cases they build on, in order."""
    return systest.select_tests(names, TESTS, REQUIRES)


def make_context(seed: int, packets: int, setup: Setup = Setup(), system: System | None = None,
                 clear_bw_flags: bool = False, stream: int = PROFILES["lab"].stream) -> Context:
    """clear_bw_flags and stream: those of the profile (Profile)."""
    system = system or System()
    systest.check_apids(system, setup)
    packet_lengths(system, packets, random.Random(seed))
    return Context(system=system, setup=setup, seed=seed, packets=packets, stream=stream,
                   clear_bw_flags=clear_bw_flags, **systest.key_material(random.Random(seed), len(system.channels)))


def profile_context(seed: int, profile: str, packets: int | None = None) -> Context:
    """The context of a run of a profile (PROFILES); packets: the Space Packets of TC-RS-HW-06, default those of the
    profile."""
    p = PROFILES[profile]
    return make_context(seed, packets or p.packets, clear_bw_flags=p.clear_bw_flags, stream=p.stream)


def fresh_context(ctx: Context) -> Context:
    """The context that a second run of the script starts with on the same system (TC-RS-HW-18, 23)."""
    return make_context(ctx.seed, ctx.packets, ctx.setup, ctx.system, ctx.clear_bw_flags, ctx.stream)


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
        return systest.check_environment(args.target or "device", compressor=False, cipher=True)
    if args.target:
        parser.error("--target goes with --check-environment")
    return systest.pytest_main(SYSTEM_DIR, args)


if __name__ == "__main__":
    sys.exit(main())
