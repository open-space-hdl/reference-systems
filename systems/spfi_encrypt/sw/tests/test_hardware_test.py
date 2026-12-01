"""Runs the hardware test of spfi_encrypt against the software model of the system (system_model.py).

By default the model is the system as its cores specify it. The model of the pinned versions adds their known defects
(PINNED); the test of the procedure against it is an expected failure while a version with a defect is pinned.
"""

import json
import random
import sys
from collections import deque
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import hardware_test as ht  # noqa: E402
from refsys import coreids, errorstate, steplog, systest, transport  # noqa: E402
from refsys.composer import SystemFile  # noqa: E402
from refsys.transport import FarEndReset, Transport, TransportError  # noqa: E402
from system_model import SPECIFIED, SYSTEM, SYSTEM_FILE, SystemModel  # noqa: E402

OLO_TAG = next(source["tag"] for source in SYSTEM_FILE.data["sources"] if source["id"] == "olo")


def ft_version(tag: str) -> tuple[int, ...]:
    base, _, ft = tag.partition("-ft.")
    return tuple(int(part) for part in base.split(".")) + (int(ft),)


# Open Logic FT up to this tag: olo_axi_master_simple gives every AXI transaction of a command that it splits the start
# address of the command when AxiMaxBeats_g < AxiDataWidth_g / 8. The model reproduces the case of rmap0, omap_core
# with 32-bit data and AxiMaxBeats_g = 1: a read of several words repeats the first word, a write of several words
# writes all of them to the first register, where the last one stays, and leaves the other registers unchanged.
OLO_FIRST_WORD_DEFECT_UNTIL = "4.7.0-ft.4"
DEFECT_PINNED = (ft_version(OLO_TAG) <= ft_version(OLO_FIRST_WORD_DEFECT_UNTIL)
                 and SYSTEM_FILE.generic(SYSTEM.rmap, "AxiDataWidth_g") == 32
                 and SYSTEM_FILE.generic(SYSTEM.rmap, "AxiMaxBeats_g") == 1)

PINNED = (True, True) if DEFECT_PINNED else SPECIFIED


def test_the_script_runs_the_pytest_tests_with_its_options(monkeypatch, tmp_path):
    """hardware_test.py --device/--model hands its options to pytest (systest.pytest_main)."""
    seen = []
    monkeypatch.setattr(pytest, "main", lambda argv: seen.append(argv) or 0)
    monkeypatch.setattr(sys, "argv", ["hardware_test.py", "--device", "STAR-Ultra", "--seed", "3", "--profile", "sim",
                                      "--test", "TC-RS-HW-06", "--records", str(tmp_path)])
    assert ht.main() == 0
    suite = str(Path(ht.__file__).resolve().parent / "hwtest")
    assert seen == [[suite, "--target", "device", "--profile", "sim", "--seed", "3", "--results", str(tmp_path),
                     "--device", "STAR-Ultra", "--far-end-port", "1", "--tc", "TC-RS-HW-06"]]
    monkeypatch.setattr(sys, "argv", ["hardware_test.py", "--model", "--records", str(tmp_path)])
    assert ht.main() == 0 and seen[-1][:3] == [suite, "--target", "model"] and "--device" not in seen[-1]


def run_all(model, packets=24):
    ctx = ht.make_context(seed=3, packets=packets)
    regs = ht.Registers(model, ctx.setup)
    ctx.selected = list(ht.TESTS)
    for test in ht.TESTS:
        ctx.current = systest.test_name(test)
        test(regs, ctx)
    return ctx


def test_system_facts_from_the_composer_file():
    assert SYSTEM.windows == {"spp0": 0x00000, "ocr0": 0x10000, "edac0": 0x20000, "ocr1": 0x30000, "ocr2": 0x40000,
                              "ocr3": 0x50000, "rmap0": 0x60000, "ofb0": 0x70000, "prst0": 0x80000}
    assert (SYSTEM.reset, SYSTEM.reset_key, SYSTEM.decoded_bytes()) == ("prst0", 0x50495045, 0x100000)
    assert SYSTEM.pipeline == ["spp0"] + [f"frm{k}" for k in range(4)] + [f"ocr{k}" for k in range(4)]
    assert [(c.port, c.framer, c.core, c.output_apid, c.slot, c.key_slots) for c in SYSTEM.channels] == [
        (k, f"frm{k}", f"ocr{k}", k, 0, 4) for k in range(4)]
    assert (SYSTEM.chunk_bytes, SYSTEM.rx_buffer_bytes, SYSTEM.ecc_info, SYSTEM.lanes) == (4096, 8192, 0x1008, 4)


def test_procedure_passes_against_the_model():
    ctx = run_all(SystemModel(ht.Setup()))
    assert ctx.chunks >= 24
    # TC-RS-HW-09 streams the longest Space Packets of the lab profile, two chunks each, and records the rate
    stream = 4 * ht.PROFILES["lab"].stream
    assert ctx.rate.startswith(f"{stream} Space Packets, {stream * ht.longest(SYSTEM)} bytes of packet data, "
                               f"{2 * stream} chunks; transfer ")
    # the pipeline reset at the start of the run, the two commands of TC-RS-HW-19 and of TC-RS-HW-22 and the one of
    # TC-RS-HW-23; the second run of TC-RS-HW-18 skips the first and repeats the others
    texts = [r["text"] for r in ctx.recorded]
    assert texts.count("pipeline reset at the start of the run: prst0 STATUS.COUNT 1, BUSY 0 at poll 1") == 1
    assert "pipeline reset at the start of the run: skipped" in texts
    assert ctx.reset_count == 6


def test_the_reset_group_comes_from_the_composer_file(tmp_path):
    assert SYSTEM_FILE.reset_group("prst0.RstOut") == SYSTEM.pipeline
    with pytest.raises(KeyError, match="0 reset groups with the source edac0.RstOut"):
        SYSTEM_FILE.reset_group("edac0.RstOut")
    # a file of format version 1 has no reset group
    data = dict(SYSTEM_FILE.data)
    data.pop("resetGroups")
    path = tmp_path / "v1.composer.json"
    path.write_text(json.dumps(data | {"formatVersion": 1}), encoding="utf-8")
    with pytest.raises(KeyError, match="0 reset groups"):
        SystemFile(path).reset_group("prst0.RstOut")


def test_the_model_of_the_pipeline_reset_controller():
    m = SystemModel(ht.Setup())
    prst, node = SYSTEM.base("prst0"), SYSTEM.base("spp0")
    key = SYSTEM.reset_key
    # the register block repeats every 4 KiB of the 64 KiB window; another offset answers with an error
    assert m._bus_read(prst + systest.PRST_ID) == m._bus_read(prst + 0x3000) == systest.PRST_ID_VALUE
    assert m._bus_read(prst + systest.PRST_CTRL) == 0 and m._bus_read(prst + 0x0C) is None
    m.rx_table[0x30] = 1
    m.regs[node + systest.SPP.RX_PACKETS] = 5
    # writes that are no command: another value, a key without all byte enables, the key at STATUS
    for address, value, strobes in ((systest.PRST_CTRL, key ^ 1, 0xF), (systest.PRST_CTRL, key, 0x3),
                                     (systest.PRST_STATUS, key, 0xF)):
        assert m._bus_write(prst + address, value, strobes)
    assert m._bus_read(prst + systest.PRST_STATUS) == 0 and m.rx_table
    # a command: COUNT 1, the node at its reset values, the slots erased, the RMAP target untouched
    m.slots[(SYSTEM.base("ocr0"), 0)] = [bytes(32), 0, 0]
    window = SYSTEM.base("rmap0") + systest.OMAP.WIN_BASE(3)
    m.regs[window] = 0x1234
    assert m._bus_write(prst + 0x1000 + systest.PRST_CTRL, key)
    assert m._bus_read(prst + systest.PRST_STATUS) == 1 << systest.PRST_COUNT_SHIFT
    assert not m.rx_table and not m.slots and m.regs.get(node + systest.SPP.RX_PACKETS, 0) == 0
    assert m.regs[node + systest.SPP.CONFIG] == m.initial[node + systest.SPP.CONFIG] and m.regs[window] == 0x1234
    m.reset_count = systest.PRST_COUNT_MAX
    m._bus_write(prst + systest.PRST_CTRL, key)
    assert m._bus_read(prst + systest.PRST_STATUS) >> systest.PRST_COUNT_SHIFT == systest.PRST_COUNT_MAX


def test_a_partial_write_takes_the_bytes_of_its_byte_enables():
    m = SystemModel(ht.Setup())
    scratch = SYSTEM.base("rmap0") + systest.OMAP.WIN_BASE(3)
    m.regs[scratch] = 0x11223344
    assert m._bus_write(scratch, 0xAABB, 0x3) and m.regs[scratch] == 0x1122AABB


class ResetFault(SystemModel):
    """The system model with one fault of the pipeline reset (fault)."""

    def __init__(self, fault: str):
        super().__init__(ht.Setup())
        self.fault = fault

    def _pipeline_reset(self):
        slots = dict(self.slots)
        super()._pipeline_reset()
        if self.fault == "slots_kept":
            self.slots = slots

    def _write(self, address, value):
        super()._write(address, value)
        core = address - ht.OCR.SLOT_QUERY
        if (self.fault == "invocation" and core in [SYSTEM.base(c.core) for c in SYSTEM.channels]
                and self.regs.get(core + ht.OCR.ENCRYPTIONS, 0)):
            self.regs[core + ht.OCR.SLOT_COUNT_LO] += 1          # one invocation more than the chunks received


@pytest.mark.parametrize("fault, test, message", [
    ("slots_kept", "TC-RS-HW-19", "ocr0 slot 0 holds"),
    ("invocation", "TC-RS-HW-19", "a chunk is in flight or one was lost"),
    ("invocation", "TC-RS-HW-22", "above the bound"),
    ("slots_kept", "TC-RS-HW-22", "ocr0 slot 0 holds"),
])
def test_the_reset_test_cases_detect_a_faulty_pipeline_reset(fault, test, message):
    ctx = ht.make_context(seed=1, packets=ht.PROFILES["sim"].packets)
    results = dict(ht.run(ResetFault(fault), ctx, ht.select_tests([test])))
    assert message in (results[test] or ""), results


@pytest.mark.xfail(DEFECT_PINNED, raises=ht.TestFailed, strict=True,
                   reason="olo_axi_master_simple of the pinned Open Logic FT gives every word of a command of rmap0 "
                          "the address of the first word")
def test_procedure_passes_against_the_pinned_cores():
    ctx = run_all(SystemModel(ht.Setup(), first_word=PINNED))
    assert ctx.chunks >= 24


def test_procedure_detects_a_read_of_several_words_at_the_first_address():
    # the baseline of TC-RS-HW-01 reads the error registers in commands of several words: the first word repeated
    # reads as error registers that do not clear; TC-RS-HW-04 finds it on its own
    with pytest.raises(ht.TestFailed, match="error registers that do not clear"):
        run_all(SystemModel(ht.Setup(), first_word=(True, False)))
    ctx = ht.make_context(seed=3, packets=24)
    with pytest.raises(ht.TestFailed, match="read of 16 bytes at ocr0.ID"):
        ht.tc04_multi_word(ht.Registers(SystemModel(ht.Setup(), first_word=(True, False)), ctx.setup), ctx)


def test_procedure_detects_a_write_of_several_words_to_the_first_register():
    with pytest.raises(ht.TestFailed, match="write of 12 bytes at ocr0.IV_FIXED"):
        run_all(SystemModel(ht.Setup(), first_word=(False, True)))


def test_procedure_detects_a_corrupted_chunk():
    with pytest.raises(ht.TestFailed, match="tag does not authenticate"):
        run_all(SystemModel(ht.Setup(), corrupt=True))


def test_procedure_detects_a_target_without_key_check():
    class AnyKey(SystemModel):
        def _rmap(self, packet):
            # TGT_KEY.KEY_EN 0: the target accepts every key
            self.regs[self.system.base(self.system.rmap) + systest.OMAP.TGT_KEY] = 0
            return super()._rmap(packet)
    with pytest.raises(ht.TestFailed, match="wrong key"):
        run_all(AnyKey(ht.Setup()))


def test_registers_of_one_command_are_consecutive():
    for names in (ht.OCR_INFO, ht.OCR_IV, ht.OCR_SLOT):
        ht.consecutive(ht.OCR, names)
    with pytest.raises(ValueError):
        ht.consecutive(ht.OCR, ("ID", "STATUS"))


def test_input_apids_must_not_overlap_the_output_apids():
    with pytest.raises(ValueError):
        ht.make_context(seed=1, packets=1, setup=ht.Setup(input_apid_base=2))


def test_packet_lengths_start_with_the_boundary_cases():
    n, longest = SYSTEM.chunk_bytes, SYSTEM.rx_buffer_bytes - 6
    for profile in ht.PROFILES.values():
        lengths = ht.packet_lengths(SYSTEM, profile.packets, random.Random(1))
        assert lengths[:5] == [1, n - 1, n, n + 1, longest] and len(lengths) == profile.packets
        assert all(1 <= x <= longest for x in lengths)
    with pytest.raises(ValueError):
        ht.packet_lengths(SYSTEM, 4, random.Random(1))


def test_a_selected_test_case_brings_those_it_builds_on():
    names = [ht.test_name(t) for t in ht.select_tests(["TC-RS-HW-07", "TC-RS-HW-02"])]
    assert names == ["TC-RS-HW-02", "TC-RS-HW-05", "TC-RS-HW-06", "TC-RS-HW-07"]
    assert ht.select_tests(None) == ht.TESTS
    with pytest.raises(ValueError):
        ht.select_tests(["TC-RS-HW-99"])


def test_register_banks_of_the_exported_header_match_the_system():
    # bases: the windows of the AXI4-Lite decoder of the Composer file
    assert SYSTEM.windows == SYSTEM_FILE.decoder_windows(SYSTEM_FILE.instance_of_block("olo/olo_axi_lite_decoder"))
    # identifications: the register map identifications of the pinned cores
    core_ids = {SYSTEM.node: ht.SPP.REGMAP_ID, SYSTEM.rmap: ht.OMAP.REGMAP_ID, SYSTEM.port: ht.OFB.REGMAP_ID}
    core_ids |= {c.core: ht.OCR.REGMAP_ID for c in SYSTEM.channels} | {SYSTEM.reset: systest.PRST_ID_VALUE}
    assert SYSTEM.ids == core_ids
    # channels of the ECC monitor: two memories per framer, in the order of the connections, as many as Channels_g
    assert SYSTEM.ecc_names == [f"FRM{k}_ECC_{m}" for k in range(4) for m in range(2)]
    assert SYSTEM.ecc_channels == SYSTEM_FILE.generic(SYSTEM.ecc, "Channels_g")
    channel = f"{SYSTEM.ecc.upper()}_CH_"
    values = sorted(v for n, v in ht.BANKS.constants().items() if n.startswith(channel))
    assert values == list(range(SYSTEM.ecc_channels))


class Channels(Transport):
    """The channels of the test equipment in front of the model: received packets wait in the order of their arrival
    and a packet that no request takes stays for the next one, as in the receive buffer of a channel.

    fault "chunks": the first exchange of several packets (TC-RS-HW-06) stops after half of them, as when its receive
    times out, and the other half stays on the channel. fault "reply": the reply to the first command arrives after its
    time-out and stays on the channel.
    """

    def __init__(self, fault: str | None = None):
        self.model = SystemModel(ht.Setup())
        self.waiting = {ht.Setup.rmap_channel: deque(), ht.Setup.spp_channel: deque()}
        self.fault = fault

    def exchange(self, tx_channel, packets, rx_channel, count, timeout=5.0):
        queue = self.waiting[rx_channel]
        queue.extend(self.model.exchange(tx_channel, packets, rx_channel, count, timeout))
        if (self.fault == "chunks" and count > 1) or (self.fault == "reply" and rx_channel == ht.Setup.rmap_channel):
            self.fault = None
            for _ in range(count // 2):
                queue.popleft()
            raise TransportError(f"receive on channel {rx_channel} did not complete within {timeout} s")
        return [queue.popleft() for _ in range(count)]

    def receive(self, channel, timeout):
        queue = self.waiting[channel]
        return queue.popleft() if queue else None

    def far_end_link_reset(self):
        return self.model.far_end_link_reset()


def lab_context(seed: int = 1):
    return ht.make_context(seed=seed, packets=ht.PROFILES["lab"].packets)


def aborted_run(fault: str) -> Channels:
    """The channels after a run that stopped early and left packets on a channel."""
    channels = Channels(fault)
    results = ht.run(channels, lab_context())
    assert results[-1][1] is not None and any(channels.waiting.values())
    return channels


def test_drain_reads_every_channel_until_it_is_empty():
    channels = Channels()
    channels.waiting[0].extend([b"\x01", b"\x02"])
    channels.waiting[1].extend([b"\x03", b"\x04", b"\x05"])
    log, events = steplog.StepLog(), []
    log.sinks.append(events.append)
    assert ht.drain(channels, (0, 1), log=log) == {0: 2, 1: 3}
    assert not any(channels.waiting.values())
    assert [(e["kind"], e["text"]) for e in events] == [("note", "channel 0: 2 packets discarded"),
                                                        ("note", "channel 1: 3 packets discarded")]
    assert ht.drain(channels, (0, 1)) == {0: 0, 1: 0}


def test_drain_stops_at_a_channel_that_does_not_empty():
    class Endless(Transport):
        def receive(self, channel, timeout):
            return b"\x00"

    with pytest.raises(TransportError, match="channel 1 still delivers packets after 5 discarded ones"):
        ht.drain(Endless(), (1,), limit=5)


@pytest.mark.parametrize("fault", ["chunks", "reply"])
def test_a_rerun_without_the_drain_fails_on_the_packets_of_the_aborted_run(fault):
    channels = aborted_run(fault)
    results = ht.run(channels, lab_context(seed=2))
    assert any(error is not None for _, error in results)


def test_a_rerun_with_the_same_seed_without_the_drain_and_the_pipeline_reset_fails_tc06_on_the_aborted_chunks():
    # the aborted run sent the same chunks, which wait on the channel: TC-RS-HW-06 takes them for its own, but their
    # Packet Sequence Counts do not continue those that TC-RS-HW-05 read from the send APID table
    channels = aborted_run("chunks")
    ctx = lab_context()
    ctx.pipeline_reset = False
    results = ht.run(channels, ctx)
    assert results[5] == ("TC-RS-HW-06", "APID 0: Packet Sequence Counts [7, 8, 9, 10, 11, 12, 13, 14], expected "
                                         "from 16")


def test_a_rerun_with_the_same_seed_without_the_drain_fails_after_the_pipeline_reset():
    # the pipeline reset starts the Packet Sequence Counts again: the chunks of the aborted run do not continue them
    channels = aborted_run("chunks")
    results = ht.run(channels, lab_context())
    assert results[-1] == ("TC-RS-HW-06", "APID 0: Packet Sequence Counts [7, 8, 9, 10, 11, 12, 13, 14]")


@pytest.mark.parametrize("fault", ["chunks", "reply"])
def test_the_script_drains_the_channels_before_the_first_test_case(fault, monkeypatch):
    channels = aborted_run(fault)
    left = {channel: len(queue) for channel, queue in channels.waiting.items()}
    monkeypatch.setattr(transport, "StarSystemTransport", lambda name, port: channels)
    ctx = ht.make_context(seed=1, packets=ht.PROFILES["lab"].packets)
    events = []
    ctx.log.sinks.append(events.append)
    device = systest.open_device("STAR-Ultra", ctx)
    results = ht.run(device, ctx)
    assert [e["text"] for e in events[:2]] == [f"channel {channel}: {count} packets discarded"
                                               for channel, count in left.items()]
    assert results == [(ht.test_name(t), None) for t in ht.TESTS]
    # every request of the run got its own reply: nothing is left on the channels
    assert not any(channels.waiting.values())


class BwAccesses(SystemModel):
    """The system model that notes the writes and reads of the bandwidth flags of the SpaceFibre port."""

    def __init__(self):
        super().__init__(ht.Setup())
        port = SYSTEM.base(SYSTEM.port)
        self.flags = {port + getattr(systest.OFB, name): name for name in systest.BW_FLAGS}
        self.log = []

    def _bus_read(self, address):
        if address in self.flags:
            self.log.append(("read", self.flags[address]))
        return super()._bus_read(address)

    def _bus_write(self, address, value, strobes=0xF):
        if address in self.flags:
            self.log.append(("write", self.flags[address], value))
        return super()._bus_write(address, value, strobes)


@pytest.mark.parametrize("profile", ["sim", "lab"])
@pytest.mark.parametrize("test", ["TC-RS-HW-19", "TC-RS-HW-22"])
def test_the_sim_profile_clears_the_bandwidth_flags_before_their_first_read(test, profile):
    """Known issue of OpenFibre v0.1.4 in simulation (systest.BW_FLAGS): TC-RS-HW-19 and 22 are the first test cases
    of a run that read VC_BW_OVER and VC_BW_UNDER; in the sim profile both are written with ones before the first
    read, once per run; in the lab profile they are only read."""
    p = ht.PROFILES[profile]
    m = BwAccesses()
    ctx = ht.make_context(seed=1, packets=p.packets, clear_bw_flags=p.clear_bw_flags)
    results = ht.run(m, ctx, ht.select_tests([test]))
    assert results[-1][0] == test and all(error is None for _, error in results), results
    writes = [("write", name, 0xFFFFFFFF) for name in systest.BW_FLAGS]
    if profile == "sim":
        assert m.log[:2] == writes and ("read", "VC_BW_OVER") in m.log[2:]
        assert [a for a in m.log if a[0] == "write" and a[2] == 0xFFFFFFFF] == writes
    else:
        assert not [a for a in m.log if a[0] == "write" and a[2] == 0xFFFFFFFF] and m.log[0][0] == "read"


# --- TC-RS-HW-08, 09 and 11 to 17 -------------------------------------------------------------------------------------
OFB, OMAP, SPP, OCR = systest.OFB, systest.OMAP, systest.SPP, systest.OCR
PORT, TARGET, NODE, CORE0 = (SYSTEM.base(n) for n in ("ofb0", "rmap0", "spp0", "ocr0"))


def sim_context():
    return ht.profile_context(1, "sim")


class Faulty(SystemModel):
    """The system model with one fault that a test case from TC-RS-HW-08 on must find (mutation)."""

    def __init__(self, mutation: str):
        super().__init__(ht.Setup())
        self.mutation = mutation
        if mutation == "baseline":
            self.regs[PORT + OFB.DL_RETRIES] = 3

    def _write(self, address, value):
        if self.mutation == "baseline" and address == PORT + OFB.DL_RETRIES:
            return                                       # a counter that a write does not clear
        if self.mutation == "vn" and address == PORT + OFB.VC_CFG(0):
            self.regs[address] = value                   # the VN of VC 0 reads back as written
            return
        if self.mutation == "far_end" and address == PORT + OFB.DL_ERRORS:
            return
        if self.mutation == "lane" and address == PORT + OFB.LANE_CTRL(SYSTEM.lanes - 1):
            self.regs[address] = value                   # the lane stays in the link
            return
        if self.mutation == "ocr_channel" and address == CORE0 + OCR.ECC_INJECT and OCR.get("ECC_INJECT", "TARGET",
                                                                                           value) == 4:
            return                                       # the output FIFO of ocr0 does not count
        super()._write(address, value)

    def send(self, channel, data):
        target = self.ocr_pending.get(CORE0)
        out = super().send(channel, data)
        if self.mutation == "ocr_twice" and target is not None and CORE0 not in self.ocr_pending:
            self.ecc[(CORE0 + OCR.ECC_COUNT, target)] += 1   # every single error counted twice
        if self.mutation == "no_ocr_event":
            self.regs[CORE0 + OCR.EVENTS] = 0                # a corrected error without its event flag
        return out

    def far_end_link_reset(self):
        if self.mutation == "far_end":                   # the port of the system does not see the reset
            return FarEndReset(True, "far end of the system model: link reset")
        return super().far_end_link_reset()

    def _bus_write(self, address, value, strobes=0xF):
        if self.mutation == "alias" and address % self.decoded_bytes >= 0x90000:
            address -= 0x80000                           # a decoder of 8 ports that ignores the bit above them
        return super()._bus_write(address, value, strobes)

    def _loss(self, apid, entry, count):
        loss = super()._loss(apid, entry, count)
        if self.mutation == "no_loss":
            return False                                 # a gap without the Data Loss Indicator
        if self.mutation == "loss_without_check" and not SPP.get("RX_TABLE_ENTRY", "CHECK", entry):
            return apid == 0x13 and self.regs.get(NODE + SPP.CONFIG, 0) & SPP.field("CONFIG", "ROUND_ROBIN", 1)
        return loss

    def _rmap(self, packet):
        reply = super()._rmap(packet)
        if self.mutation == "key_error" and self.regs.get(TARGET + OMAP.TGT_CNT_ERR2):
            self._count(TARGET + OMAP.TGT_CNT_ERR3)      # the wrong key counted as another error as well
        return reply

    def _spp(self, packet):
        if self.mutation == "oversize" and len(packet) > self.system.rx_buffer_bytes:
            return []                                    # dropped without a code
        out = super()._spp(packet)
        if self.mutation == "lost_chunk" and len(out) == 2 and len(packet) > 8000:
            self.mutation = ""                           # the last chunk of the first longest Space Packet is lost
            return out[:1]
        if self.mutation == "crc_count" and out:
            self._count(PORT + OFB.DL_CRC16_COUNT)       # every Space Packet counts a CRC error
        return out


@pytest.mark.parametrize("mutation, test, message", [
    ("baseline", "TC-RS-HW-01", "error registers that do not clear: ofb0.DL_RETRIES"),
    ("key_error", "TC-RS-HW-03", "error registers that the test case does not target: rmap0.TGT_CNT_ERR3"),
    ("no_loss", "TC-RS-HW-08", "RX_LOSS of the Space Packet node: 0x00000000, expected 0x00000008"),
    ("lost_chunk", "TC-RS-HW-09", "15 of 16 packets"),
    ("vn", "TC-RS-HW-11", "ofb0 VC_CFG(0).VN"),
    ("far_end", "TC-RS-HW-12", "ofb0.DL_ERRORS.FAR_END_LINK_RESET (0x00070014) = 0x00000000 after"),
    ("crc_count", "TC-RS-HW-12", "error registers that the test case does not target: ofb0.DL_CRC16_COUNT"),
    ("lane", "TC-RS-HW-13", "expected 0x00000277 under"),
    ("ocr_channel", "TC-RS-HW-14", "ocr0 ECC_COUNT after one single error per channel: channel 4 0x00000000"),
    ("ocr_twice", "TC-RS-HW-14", "channel 0 0x00000002"),
    ("no_ocr_event", "TC-RS-HW-14", "ocr0.EVENTS 0x00000000, expected 0x00000100 in its error bits"),
    ("alias", "TC-RS-HW-15", "write at 0x00090000, outside the register windows"),
    ("oversize", "TC-RS-HW-16", "Space Packet of 8193 bytes: LAST_ERROR"),
    ("loss_without_check", "TC-RS-HW-16", "RX_LOSS of the Space Packet node"),
])
def test_the_link_and_error_test_cases_detect_a_faulty_system(mutation, test, message):
    results = dict(ht.run(Faulty(mutation), sim_context(), ht.select_tests([test])))
    assert message in (results[test] or ""), results


def test_tc08_counts_one_loss_per_gap_and_writes_the_table_back():
    m, ctx = SystemModel(ht.Setup()), sim_context()
    results = dict(ht.run(m, ctx, ht.select_tests(["TC-RS-HW-08"])))
    assert not any(results.values()), results
    # per channel 8 Space Packets, three left out in two gaps: 5 received, 2 losses
    assert (ctx.traffic.packets, ctx.traffic.losses) == (20, 8) and m.regs[NODE + SPP.RX_LOSS] == 8
    entries = [m._rx_entry(ctx.setup.input_apid_base + ch.port) for ch in SYSTEM.channels]
    assert [SPP.get("RX_TABLE_ENTRY", "CHECK", e) for e in entries] == [0, 0, 0, 0]


def test_tc16_wraps_the_counts_of_channel_0_and_skips_one_on_the_last_channel():
    ctx = sim_context()
    results = dict(ht.run(SystemModel(ht.Setup()), ctx, ht.select_tests(["TC-RS-HW-16"])))
    assert not any(results.values()), results
    first, last = SYSTEM.channels[0], SYSTEM.channels[-1]
    # one Space Packet of two chunks per channel: the counts of the output APID of channel 0 wrapped from 16383 to 1
    assert ctx.output_count[first.output_apid] == 1 and ctx.input_count[ctx.setup.input_apid_base] == 0
    assert ctx.traffic.losses == 0 and ctx.input_count[ctx.setup.input_apid_base + last.port] == 2


def test_tc17_finds_an_error_counted_after_the_baseline():
    class Late(SystemModel):
        def _rmap(self, packet):
            reply = super()._rmap(packet)
            if self.done:
                self.regs[CORE0 + OCR.ERR_AUTH] = 1
            return reply

    m = Late(ht.Setup())
    m.done = False
    ctx = sim_context()
    regs = systest.Registers(m, ctx.setup)
    ht.tc01_link(regs, ctx)
    m.done = True
    with pytest.raises(ht.TestFailed, match="counted since the baseline: ocr0.ERR_AUTH"):
        ht.tc17_end_of_run(regs, ctx)


def test_the_rate_of_tc09_is_recorded_again_at_the_end_of_the_run():
    ctx = sim_context()
    results = dict(ht.run(SystemModel(ht.Setup()), ctx, ht.select_tests(["TC-RS-HW-09", "TC-RS-HW-17"])))
    assert not any(results.values()), results
    assert ctx.rate.startswith("8 Space Packets, 65488 bytes of packet data, 16 chunks; transfer ")
    assert [r for r in ctx.records if r.startswith("TC-RS-HW-09: ")] == [f"TC-RS-HW-09: {ctx.rate}"]


def test_the_error_registers_of_spfi_encrypt():
    names = [r.name for r in SYSTEM.error_registers() if isinstance(r, errorstate.Register)]
    assert len(names) == len(set(names))
    for prefix, count in (("ofb0.ECC_COUNT", 9), ("rmap0.ECC_COUNT", 3), ("spp0.ECC_COUNT", 8), ("edac0.CNT", 8),
                          ("ofb0.LANE_EVENTS", 4)):
        assert len([n for n in names if n.startswith(prefix)]) == count, prefix
    ocr = [f"ocr{k}.{r}" for k in range(4) for r in errorstate.OCR_ERRORS + ("EVENTS", "ECC_STATUS")]
    assert [n for n in names if n.startswith("ocr")] == ocr
    # an AES-GCM core takes three commands: the message error counters, EVENTS and ECC_STATUS
    assert len(errorstate.reads(SYSTEM.error_registers())) <= 70 + 3 * 4


def test_the_model_counts_and_clears_the_single_errors_of_an_aes_gcm_core():
    """A single error waits for the next chunk of the core, which counts it on the channel of its target; a second
    injection replaces a pending one (OpenCrypto passes the valid of an injection to every buffer of its data path)."""
    m = SystemModel(ht.Setup())
    m.slots[(CORE0, 0)] = [bytes(32), 1, 0]
    ch = SYSTEM.channels[0]

    def inject(target):
        m._write(CORE0 + OCR.ECC_INJECT,
                 OCR.field("ECC_INJECT", "TARGET", target) | OCR.field("ECC_INJECT", "SINGLE", 1))

    def count(target):
        m._write(CORE0 + OCR.ECC_SELECT, target)
        return m._read(CORE0 + OCR.ECC_COUNT)

    inject(3)
    assert count(3) == 0 and not m._read(CORE0 + OCR.EVENTS)
    m.send(ch, bytes(16))
    assert count(3) == 1 and m._read(CORE0 + OCR.EVENTS) == OCR.field("EVENTS", "ECC_SEC", 1)
    m._write(CORE0 + OCR.ECC_COUNT, 0)
    assert count(3) == 0
    inject(3)
    inject(4)
    m.send(ch, bytes(16))
    assert (count(3), count(4)) == (0, 1)
    m._write(CORE0 + OCR.ECC_STATUS, 0)
    assert count(4) == 0


def test_the_receive_table_takes_its_single_error_with_its_next_write():
    """A single error injected into the receive APID table of spp0 waits for the next write of the table: a Space
    Packet of an APID without the continuity check reads its entry but writes none, so TC-RS-HW-14 writes the entries
    of the input APIDs again after its round (OpenSPP: the injection applies to the next word written)."""
    m, ctx = SystemModel(ht.Setup()), sim_context()
    regs = systest.Registers(m, ctx.setup)
    ht.tc05_configure(regs, ctx)
    m._write(NODE + SPP.ECC_INJECT, SPP.field("ECC_INJECT", "CHANNEL", 2) | SPP.field("ECC_INJECT", "RX", 1)
             | SPP.field("ECC_INJECT", "SINGLE", 1))
    ht.traffic_round(regs, ctx)

    def table_count():
        m._write(NODE + SPP.ECC_SELECT, 6)
        return m._read(NODE + SPP.ECC_COUNT)

    assert table_count() == 0
    systest.route_inputs(regs, ctx)
    assert table_count() == SPP.field("ECC_COUNT", "SEC", 1)


def test_tc10_does_not_apply():
    assert "TC-RS-HW-10" not in [ht.test_name(t) for t in ht.TESTS]
    with pytest.raises(ValueError):
        ht.select_tests(["TC-RS-HW-10"])


# --- REQUIREMENTS against section 10 of the procedure -----------------------------------------------------------------
PROCEDURE = HERE.parents[1] / "targets" / "vck190" / "docs" / "hardware_test.md"


def test_section_10_of_the_procedure_lists_the_requirements_of_every_test_case():
    assert coreids.section_table(PROCEDURE) == coreids.as_table(ht.REQUIREMENTS)
    assert set(ht.REQUIREMENTS) <= {ht.test_name(t) for t in ht.TESTS}
