# ---------------------------------------------------------------------------------------------------
# Copyright (c) 2026 by Julian Schneider
# Authors: Julian Schneider
# ---------------------------------------------------------------------------------------------------
"""Steps of TC-RS-HW-12 (far-end link reset) and TC-RS-HW-13 (lane removal and rejoin) of the reference systems: the
SpaceFibre port of a system against a restart of its link and against a lane that leaves and joins the link again
(OpenFibre user guide, section 10; register map). A system gives its round of traffic, traffic(regs, ctx): one item per
channel through the processing path, the counters of the path cleared before and checked after (an image per channel
in a system that compresses, a Space Packet per channel in one that only encrypts).
"""

from refsys import errorstate, systest
from refsys.systest import OFB, Registers, check

# The causes of a retry of the Data Link layer: the bits of DL_ERRORS and their counters (OpenFibre register map)
RETRY_CAUSES = {"CRC16": "DL_CRC16_COUNT", "CRC8": "DL_CRC8_COUNT", "FRAME": "DL_FRAME_COUNT",
                "SEQUENCE": "DL_SEQ_COUNT"}

# The counters of the SpaceFibre port that one full start of the link may move, with the highest count of each
# (TC-RS-HW-12, restart check). The lanes reach Active at different times, so the alignment watchdog of the port can
# expire once during the start and restart the lanes, which then start together and align (OpenFibre user guide,
# section 10): ML_ALIGN_TIMEOUTS at most 1. That restart cuts the words in flight once; after the NACK of the far end
# the port sends the frames that the far end lost again, with one retry (ECSS-E-ST-50-11C 5.7.7): DL_RETRIES at most
# 1. Every other counter of the port that a start may move is in restart_allowed.
RESTART_LIMITS = {"ML_ALIGN_TIMEOUTS": 1, "DL_RETRIES": 1}


def lane_names(ctx, lanes: list[int], *names: str) -> dict[str, int]:
    """The error registers of these lanes of the SpaceFibre port that a test case may move, with any value."""
    port = ctx.system.port
    out = {}
    for lane in lanes:
        out |= {f"{port}.LANE_EVENTS({lane})": errorstate.ALL, f"{port}.LANE_TIMEOUT_COUNT({lane})": errorstate.ALL,
                f"{port}.LANE_STATUS({lane}).RXERR_COUNT": errorstate.ALL}
    return out | {f"{port}.{name}": errorstate.ALL for name in names}


def retry_causes(ctx, dl_errors: int) -> dict[str, int]:
    """The causes of a retry that the word dl_errors of DL_ERRORS holds, as error registers that a test case may
    move: their bits of DL_ERRORS and their counters, with any value. A restart of the lanes replaces the words in
    flight by RXERR, and the Data Link layer recovers the frame with a retry (OpenFibre user guide, section 10)."""
    port = ctx.system.port
    causes = [bit for bit in RETRY_CAUSES if OFB.get("DL_ERRORS", bit, dl_errors)]
    if not causes:
        return {}
    return ({f"{port}.DL_ERRORS": sum(OFB.field("DL_ERRORS", bit, 1) for bit in causes)}
            | {f"{port}.{RETRY_CAUSES[bit]}": errorstate.ALL for bit in causes})


def restart_allowed(ctx) -> dict[str, int]:
    """The error registers that one full start of the link may move with any value (TC-RS-HW-12, restart check):
    the registers of every lane (events, the receiver resets and initialisation timeouts of LANE_TIMEOUT_COUNT,
    RXERR_COUNT), since the lanes time out and restart their receivers at every initialisation attempt while the far
    end holds its link in reset; ML_MISALIGNED, the misaligned conditions while the lanes join and realign; the causes
    of a retry (CRC16, CRC8, FRAME, SEQUENCE of DL_ERRORS) with their counters, since the receiver of the port counts
    every frame and control word that the restart cut, and those that arrive with the sequence number from before its
    NACK until the far end sends the lost frames again (ECSS-E-ST-50-11C 5.7.6, 5.7.7): a number set by the words in
    flight. The counters with a bound are in RESTART_LIMITS."""
    causes = sum(OFB.field("DL_ERRORS", bit, 1) for bit in RETRY_CAUSES)
    return lane_names(ctx, list(range(ctx.system.lanes)), "ML_MISALIGNED") | retry_causes(ctx, causes)


def far_end_link_reset(regs: Registers, ctx, traffic, what: str = "images") -> None:
    """The steps of TC-RS-HW-12, link reset from the far end with no traffic in flight. The test equipment resets the
    link of its SpaceFibre port by itself (transport.far_end_link_reset): it holds the port in link reset, releases it
    and waits until its link is ready again; what it saw is recorded, and its link must not have been ready while held
    in reset (the reset reached the link). The script waits until the RMAP target answers again. The SpaceFibre port
    reports the far-end link reset (DL_ERRORS.FAR_END_LINK_RESET, DL-LR-03) and the initialised link with all lanes;
    the lanes are recorded. The error registers are then checked twice. Restart check, right after the link is back
    and before the traffic: DL_ERRORS holds FAR_END_LINK_RESET; ML_ALIGN_TIMEOUTS and DL_RETRIES count at most their
    bounds (RESTART_LIMITS); the registers of the lanes, ML_MISALIGNED and the causes of a retry with their counters
    may hold any value (restart_allowed); every other error register is still 0. The values are recorded and cleared:
    the new baseline, in which RXERR_COUNT of every lane, which no write clears, keeps the value read. A round of
    traffic of the system follows (what: its name in the records). Traffic check: every error register is still 0
    against this baseline; the values are recorded and cleared."""
    s = ctx.system
    far_end = regs.transport.far_end_link_reset()
    systest.record(ctx, f"far-end link reset: {far_end.text}")
    check(far_end.down, "the link of the far end stayed ready while it was held in link reset: the reset did not reach "
          "the link")
    systest.await_rmap(regs, ctx)
    port = s.base(s.port)
    reset = OFB.field("DL_ERRORS", "FAR_END_LINK_RESET", 1)
    word = regs.wait(port + OFB.DL_ERRORS, reset, reset)
    systest.record(ctx, f"after the far-end link reset, before the {what}: {s.port} DL_ERRORS 0x{word:08X} "
                   f"({OFB.decode('DL_ERRORS', word, nonzero=True)})")
    systest.check_link_state(regs, ctx)
    systest.lane_records(regs, ctx, "after the far-end link reset: ")
    restart = systest.caused(regs, ctx, "TC-RS-HW-12 restart", expected={f"{s.port}.DL_ERRORS": reset},
                             allowed=restart_allowed(ctx),
                             limits={f"{s.port}.{name}": limit for name, limit in RESTART_LIMITS.items()})
    traffic(regs, ctx)
    systest.caused(regs, ctx, f"TC-RS-HW-12 {what}", baseline=restart)


def lane_removal(regs: Registers, ctx, traffic) -> None:
    """The steps of TC-RS-HW-13, lane removal and rejoin from the near end (ML-LM-12, ECSS-E-ST-50-11C 5.6.9.5),
    between rounds of traffic: with the link idle the last lane gets LANE_CTRL.TX_EN = RX_EN = 0 over RMAP (RMAP keeps
    the link on the other lanes); ML_STATUS shows the other lanes sending and receiving, aligned, and the lane leaves
    the Active state. A round of traffic on these lanes. The lane gets TX_EN and RX_EN again and rejoins: Active,
    ML_STATUS with all lanes. Another round of traffic. Before the error registers are cleared: ML_MISALIGNED,
    DL_RETRIES with its cause of a realignment (DL_ERRORS.SEQUENCE and DL_SEQ_COUNT, OpenFibre user guide, section 10)
    and the registers of the lane may hold any value and are recorded; every other error register is still 0."""
    s = ctx.system
    port = s.base(s.port)
    lane = s.lanes - 1
    address = port + OFB.LANE_CTRL(lane)
    ctrl = 0x62 | systest.generic_value(s.file.generic(s.port, "LaneStart_g"))
    regs.expect(address, ctrl, f"{s.port} LANE_CTRL({lane}), value of the reset")
    enable = OFB.field("LANE_CTRL", "TX_EN", 1) | OFB.field("LANE_CTRL", "RX_EN", 1)
    fields = (OFB.field("ML_STATUS", "DATA_SENDING", OFB.ML_STATUS_DATA_SENDING_MASK)
              | OFB.field("ML_STATUS", "DATA_RECEIVING", OFB.ML_STATUS_DATA_RECEIVING_MASK)
              | OFB.field("ML_STATUS", "ALIGN_STATE", OFB.ML_STATUS_ALIGN_STATE_MASK))

    def lanes_up(mask: int) -> int:
        return (OFB.field("ML_STATUS", "DATA_SENDING", mask) | OFB.field("ML_STATUS", "DATA_RECEIVING", mask)
                | OFB.field("ML_STATUS", "ALIGN_STATE", 2))

    all_lanes = (1 << s.lanes) - 1
    regs.write(address, ctrl & ~enable)
    regs.wait(port + OFB.ML_STATUS, fields, lanes_up(all_lanes & ~(1 << lane)))
    state = OFB.get("LANE_STATUS", "STATE", regs.read(port + OFB.LANE_STATUS(lane)))
    check(state != systest.LANE_ACTIVE, f"{s.port} lane {lane} without TX_EN and RX_EN is still Active")
    traffic(regs, ctx)
    regs.write(address, ctrl)
    active = OFB.field("LANE_STATUS", "STATE", OFB.LANE_STATUS_STATE_MASK)
    regs.wait(port + OFB.LANE_STATUS(lane), active, OFB.field("LANE_STATUS", "STATE", systest.LANE_ACTIVE))
    regs.wait(port + OFB.ML_STATUS, fields, lanes_up(all_lanes))
    traffic(regs, ctx)
    systest.lane_records(regs, ctx, "after the rejoin: ")
    systest.caused(regs, ctx, "TC-RS-HW-13", allowed=lane_names(ctx, [lane], "ML_MISALIGNED", "DL_RETRIES")
                   | retry_causes(ctx, OFB.field("DL_ERRORS", "SEQUENCE", 1)))
