"""DFM bookkeeping: instruction numbers, keeping Paradigm state, Activation totals, what each
firmware generation is sent, and the checks before a Program starts."""
import support  # noqa: F401  (must come first)

import csv
import datetime
import io
import os
import time
import unittest

import COMM
import DFM
import DFMErrors
import DFMGroup
import Enums
import Instruction
import Message
import MessagesList
import Paradigm
import Program
from test_protocol import PR10, Contact, Record, Record56, ClosedLoop

import StatusPacket

MESSAGES = []
DFM.DFM.DFM_message += MESSAGES.append
WELLS = "20,Off,20,Off,20,Off,20,Off,20,Off,20,Off"


class FakeMP:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def Call(*args):
            self.calls.append((name,) + args)
            return True
        return Call


class ProbeMP(FakeMP):
    """Also answers the version request with what it was given, as DataGetter would. A list of
    versions is answered in turn, the last one again and again."""
    def __init__(self, version):
        super().__init__()
        self.version = version

    def GetVersion(self, ID):
        self.calls.append(("GetVersion", ID))
        if isinstance(self.version, list):
            return self.version.pop(0) if len(self.version) > 1 else self.version[0]
        return self.version


def MakeDFM(version="4.0.2"):
    d = DFM.DFM(5, Enums.DFMTYPE.PLETCHERV3, FakeMP())
    d.firmwareVersion = version
    d.isVersionGetNeeded = False
    d.status = Enums.CURRENTSTATUS.RECORDING
    return d


def MakeProbedDFM(version=b"4.0.2", ID=5):
    """A DFM that learned its firmware the real way, from the version request."""
    d = DFM.DFM(ID, Enums.DFMTYPE.PLETCHERV3, ProbeMP(version))
    d.ReadFirmwareVersion()
    d.status = Enums.CURRENTSTATUS.RECORDING
    return d


def Sent(d):
    return [c for c in d.MP.calls if c[0].startswith("SendInstruction") or c[0] == "SendParadigmInstruction"]


def Refusals(dfmID):
    return [m for m in MESSAGES if m.DFMId == dfmID and "can't run" in m.message]


def NonFeeding():
    return Paradigm.Paradigm.FromSettings("NF", [("Type", "NonFeeding", 2), ("OnDelayMs", "500", 3)], 1)


def Packet56(errorFlags=0, index=1):
    sp = StatusPacket.StatusPacket(0, 5, Enums.DFMTYPE.PLETCHERV3)
    sp.ProcessStatusPacket(Record56(index=index, errorFlags=errorFlags), datetime.datetime(2026, 1, 1))
    return sp


def Packet127(errorFlags=0, index=1):
    sp = StatusPacket.StatusPacket(0, 5, Enums.DFMTYPE.PLETCHERV3)
    sp.ProcessStatusPacket(Record(index=index, errorFlags=errorFlags), datetime.datetime(2026, 1, 1),
                           0, StatusPacket.V4_PACKET_SIZE)
    return sp


class Instructions(unittest.TestCase):
    def test_numbers_and_keeping_state(self):
        d = MakeDFM()
        pr = Instruction.DFMInstruction(Enums.DARKSTATE.ON, PR10())
        other = Instruction.DFMInstruction()
        d.UpdateInstruction(pr, False, 0, 1)
        d.CheckStatusV3()
        d.UpdateInstruction(pr, False, 0, 1)        # unchanged: not sent again
        d.CheckStatusV3()
        d.UpdateInstruction(pr, False, 0, 2)        # next Cycle: same Paradigm
        d.CheckStatusV3()
        d.UpdateInstruction(other, False, 1, 2)     # another Paradigm
        d.CheckStatusV3()
        sent = Sent(d)
        self.assertEqual([c[0] for c in sent], ["SendParadigmInstruction"] * 3)
        numbers = [c[3] for c in sent]
        self.assertEqual(numbers[1], numbers[0] % 0xFFFF + 1)
        self.assertEqual([c[4] for c in sent], [False, True, False])
        self.assertEqual(d.instructionInfo[numbers[1]].cycle, 2)

    def test_1_0_5_refuses_ratio_types(self):
        d = MakeDFM("1.0.5")
        d.UpdateInstruction(Instruction.DFMInstruction(), False, 0, 1)
        d.CheckStatusV3()
        self.assertEqual(Sent(d)[0][0], "SendInstructionDFMV1_0_5")
        MESSAGES.clear()
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.ON, PR10()), False, 1, 1)
        d.CheckStatusV3()
        self.assertEqual(len(Sent(d)), 1)
        self.assertEqual(len(Refusals(5)), 1)
        self.assertIn("needs DFM firmware 4.0.2", Refusals(5)[0].message)

    def test_contact_counter_sent_to_4_0_2(self):
        d = MakeDFM("4.0.2")
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.ON, Contact()), False, 0, 1)
        d.CheckStatusV3()
        self.assertEqual([c[0] for c in Sent(d)], ["SendParadigmInstruction"])


class Generations(unittest.TestCase):
    def test_1_0_5_board(self):
        d = MakeProbedDFM(COMM.LEGACY_VERSION)
        self.assertEqual(d.firmwareVersion, "1.0.5")
        self.assertTrue(d.isSupported)
        self.assertIs(d.currentDFMErrors.display, DFMErrors.ERROR_DISPLAY_1_0_5)
        d.UpdateInstruction(ClosedLoop(), False, 0, 1)
        d.CheckStatusV3()
        self.assertEqual([c[0] for c in Sent(d)], ["SendInstructionDFMV1_0_5"])

    def test_4_0_2_board(self):
        d = MakeProbedDFM(b"4.0.2")
        self.assertTrue(d.isSupported)
        self.assertIs(d.currentDFMErrors.display, DFMErrors.ERROR_DISPLAY_PARADIGM)
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.ON, PR10()), False, 0, 1)
        d.CheckStatusV3()
        self.assertEqual([c[0] for c in Sent(d)], ["SendParadigmInstruction"])

    def test_test_firmware_refused(self):
        # Test builds 2.0.0 to 4.0.1: one ERROR, and nothing is sent.
        for version in (b"2.0.1", b"3.5.2", b"4.0.0", b"4.0.1"):
            MESSAGES.clear()
            d = MakeProbedDFM(version)
            self.assertFalse(d.isSupported, version)
            d.UpdateInstruction(ClosedLoop(), False, 0, 1)
            d.CheckStatusV3()
            d.SendCommands()                  # as the Program start and end call it
            self.assertFalse(d.HasPendingCommands())
            self.assertEqual([c for c in d.MP.calls if c[0] != "GetVersion"], [], version)
            errors = [m for m in MESSAGES if m.messageType == Enums.MESSAGETYPE.ERROR]
            self.assertEqual(len(errors), 1, version)
            self.assertIn("Reflash it with DFM firmware 4.0.2", errors[0].message)
            d.ReadFirmwareVersion()                       # not said again
            self.assertEqual(len([m for m in MESSAGES if "Reflash" in m.message]), 1)

    def test_board_refused_on_its_first_read_gets_nothing(self):
        # The version read at Find timed out, so the board was taken on; the first pass of a
        # recording then reads a test build. Its waiting instruction and linkage stay unsent.
        MESSAGES.clear()
        d = DFM.DFM(5, Enums.DFMTYPE.PLETCHERV3, ProbeMP(b"4.0.1"))
        d.status = Enums.CURRENTSTATUS.RECORDING
        d.UpdateInstruction(ClosedLoop(), False, 0, 1)
        d.isLinkageSetNeeded = True
        d.isBufferResetNeeded = True
        d.SendCommands()
        self.assertEqual([c[0] for c in d.MP.calls], ["GetVersion"])
        self.assertFalse(d.HasPendingCommands())
        self.assertEqual(len([m for m in MESSAGES if "Reflash" in m.message]), 1)

    def test_switch_counts_as_waiting(self):
        # A board left in 1.0.5 mode is retried even when it isn't the DFM on screen and nothing
        # else is waiting (DFMGroup._SendWaitingCommands).
        d = MakeProbedDFM(COMM.MODE_1_0_5_VERSION)
        d.isInstructionUpdateNeeded = d.isLinkageSetNeeded = d.isBufferResetNeeded = False
        self.assertTrue(d.HasPendingCommands())
        d.MP.version = b"4.0.2"
        d.retryTime = 0.0
        d.SendCommands()
        self.assertFalse(d.HasPendingCommands())

    def test_failed_version_read_counts_as_waiting(self):
        # The version read at Find DFM failed. A board that isn't on screen is only sent what it
        # is waiting for (DFMGroup._SendWaitingCommands), so the version read must count.
        d = DFM.DFM(5, Enums.DFMTYPE.PLETCHERV3, ProbeMP([None, b"4.0.2"]))
        self.assertFalse(d.ReadFirmwareVersion())
        self.assertEqual(d.firmwareVersion, DFM.INITIAL_VERSION)
        self.assertTrue(d.HasPendingCommands())
        group = object.__new__(DFMGroup.DFMGroup)
        group.theDFMs = {1: MakeDFM(), 5: d}
        group.activeDFM = group.theDFMs[1]
        group._SendWaitingCommands()
        self.assertEqual(d.firmwareVersion, "4.0.2")
        self.assertFalse(d.HasPendingCommands())

    def test_board_in_1_0_5_mode_gets_nothing_until_it_switches(self):
        # The reader sends the mode request; a board that still says 1.9.0 didn't take it.
        MESSAGES.clear()
        d = MakeProbedDFM(COMM.MODE_1_0_5_VERSION)
        self.assertTrue(d.isVersionGetNeeded)
        self.assertIs(d.currentDFMErrors.display, DFMErrors.ERROR_DISPLAY_1_0_5)
        d.UpdateInstruction(ClosedLoop(), False, 0, 1)
        for _ in range(3):
            d.retryTime = 0.0
            d.CheckStatusV3()
        self.assertEqual(Sent(d), [])
        self.assertGreater(d.retryTime, time.monotonic())   # not tried again on every pass
        errors = [m for m in MESSAGES if m.messageType == Enums.MESSAGETYPE.ERROR]
        self.assertEqual(len(errors), 1)
        self.assertIn("switch to Paradigm mode", errors[0].message)
        d.retryTime = 0.0
        d.CheckStatusV3()
        self.assertEqual(len([m for m in MESSAGES if m.messageType == Enums.MESSAGETYPE.ERROR]), 1)
        # Once it switches, it gets its instruction and linkage, and the switch is reported.
        d.MP.version = b"4.0.2"
        d.retryTime = 0.0
        d.CheckStatusV3()
        self.assertFalse(d.isVersionGetNeeded)
        self.assertEqual([c[0] for c in Sent(d)], ["SendParadigmInstruction"])
        self.assertIn("SendLinkage", [c[0] for c in d.MP.calls])
        self.assertTrue(any("acknowledged its switch to Paradigm mode" in m.message for m in MESSAGES))

    def test_version_change_resends_instruction_and_linkage(self):
        d = MakeProbedDFM([COMM.MODE_1_0_5_VERSION, b"4.0.2"])
        d.UpdateInstruction(ClosedLoop(), False, 0, 1)
        d.isLinkageSetNeeded = False
        d.retryTime = 0.0
        d.CheckStatusV3()
        self.assertEqual([c[0] for c in Sent(d)], ["SendParadigmInstruction"])
        self.assertIn("SendLinkage", [c[0] for c in d.MP.calls])
        # The same version read again changes nothing.
        d.MP.calls.clear()
        d.isVersionGetNeeded = True
        d.CheckStatusV3()
        self.assertEqual([c[0] for c in d.MP.calls], ["GetVersion"])

    def test_1_0_5_board_refuses_what_it_would_misread(self):
        MESSAGES.clear()
        d = MakeProbedDFM(COMM.LEGACY_VERSION)
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.OFF, NonFeeding()), False, 0, 1)
        d.CheckStatusV3()
        self.assertEqual(Sent(d), [])
        self.assertEqual(len(Refusals(5)), 1)
        self.assertIn("NonFeeding", Refusals(5)[0].message)
        self.assertIn("4.0.2", Refusals(5)[0].message)
        self.assertEqual(Refusals(5)[0].messageType, Enums.MESSAGETYPE.ERROR)
        d.CheckStatusV3()                     # not repeated on the next pass
        self.assertEqual(len(Refusals(5)), 1)
        hold70 = Paradigm.Paradigm("Hold70", Paradigm.ParadigmType.CLOSEDLOOP, {"HoldMs": 70000})
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.OFF, hold70), False, 1, 1)
        d.CheckStatusV3()
        self.assertEqual(Sent(d), [])
        self.assertIn("65535", Refusals(5)[-1].message)
        d.UpdateInstruction(ClosedLoop(), False, 2, 1)   # a plain Interval still goes out
        d.CheckStatusV3()
        self.assertEqual([c[0] for c in Sent(d)], ["SendInstructionDFMV1_0_5"])

    def test_probe_errors_masked_on_1_0_5(self):
        # Two unanswered requests 30 ms apart: their errors can fall in two records in a row.
        d = MakeProbedDFM(COMM.LEGACY_VERSION)
        d.UpdateReportedValues([Packet56(errorFlags=0x04, index=1)], False)
        d.UpdateReportedValues([Packet56(errorFlags=0x04, index=2)], False)
        self.assertEqual(d.currentDFMErrors.GetStatus((2,)), Enums.REPORTEDERRORSTATUS.NEVER)
        d.UpdateReportedValues([Packet56(index=3)], False)                    # a clean record ends it
        d.UpdateReportedValues([Packet56(errorFlags=0x04, index=4)], False)   # a real one shows
        self.assertEqual(d.currentDFMErrors.GetStatus((2,)), Enums.REPORTEDERRORSTATUS.CURRENT)
        d.ReadFirmwareVersion()                                               # each probe sets it again
        self.assertTrue(d.maskProbeError)
        d = MakeProbedDFM(COMM.MODE_1_0_5_VERSION)   # a board that answered wasn't asked anything it can't take
        d.UpdateReportedValues([Packet56(errorFlags=0x04)], False)
        self.assertEqual(d.currentDFMErrors.GetStatus((2,)), Enums.REPORTEDERRORSTATUS.CURRENT)

    def test_probe_mask_doesnt_hide_a_real_unknown_command(self):
        shown, hidden = Enums.REPORTEDERRORSTATUS.CURRENT, Enums.REPORTEDERRORSTATUS.NEVER
        # More flagged records in a row than there were requests: the extra one is real.
        d = MakeProbedDFM(COMM.LEGACY_VERSION)
        for index in range(1, DFM.PROBE_MASK_RECORDS + 1):
            d.UpdateReportedValues([Packet56(errorFlags=0x04, index=index)], False)
        self.assertEqual(d.currentDFMErrors.GetStatus((2,)), hidden)
        d.UpdateReportedValues([Packet56(errorFlags=0x04, index=9)], False)
        self.assertEqual(d.currentDFMErrors.GetStatus((2,)), shown)
        # The record the requests marked was never read (the DFM wasn't on screen), so the mask
        # is still set long after. A read made then can't hold it: this one is real.
        d = MakeProbedDFM(COMM.LEGACY_VERSION)
        soon, late = V3Packets([1], errorFlags=0x04), V3Packets([2], errorFlags=0x04)
        late[0].readTime = time.monotonic() + DFM.PROBE_MASK_SECONDS + 1
        d.UpdateReportedValues(late, False)
        self.assertEqual(d.currentDFMErrors.GetStatus((2,)), shown)
        self.assertFalse(d.maskProbeError)
        d = MakeProbedDFM(COMM.LEGACY_VERSION)
        d.UpdateReportedValues(soon, False)
        self.assertEqual(d.currentDFMErrors.GetStatus((2,)), hidden)

    def test_failed_version_read_masks_its_requests_too(self):
        # The requests of a read that settled nothing still went to the board.
        d = MakeProbedDFM([COMM.LEGACY_VERSION, None])
        d.UpdateReportedValues([Packet56(errorFlags=0x04, index=1)], False)
        d.UpdateReportedValues([Packet56(index=2)], False)
        self.assertFalse(d.maskProbeError)
        self.assertFalse(d.ReadFirmwareVersion())
        self.assertTrue(d.maskProbeError)
        d.UpdateReportedValues([Packet56(errorFlags=0x04, index=3)], False)
        self.assertEqual(d.currentDFMErrors.GetStatus((2,)), Enums.REPORTEDERRORSTATUS.NEVER)
        d = MakeProbedDFM([b"4.0.2", None])              # a board that answers knows the request
        self.assertFalse(d.ReadFirmwareVersion())
        self.assertFalse(d.maskProbeError)


class Records(unittest.TestCase):
    def Packets(self, d, index, activations, resetCount=0):
        sp = StatusPacket.StatusPacket(0, 5, Enums.DFMTYPE.PLETCHERV3)
        sp.ProcessStatusPacket(Record(index=index, number=d.instructionNumber, activations=activations),
                               datetime.datetime(2026, 1, 1), 0, StatusPacket.V4_PACKET_SIZE)
        sp.bufferResetCount = resetCount
        return [sp]

    def test_paradigm_columns_and_totals(self):
        d = MakeDFM()
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.ON, PR10()), False, 3, 2)
        d.ProcessPackets(self.Packets(d, 1, [65530] * 12), True)
        d.ProcessPackets(self.Packets(d, 2, [4] * 12), True)
        last = d.theData.GetLastDataPoint()
        self.assertEqual((last.interval, last.cycle, last.paradigmName), (3, 2, "PR10"))
        self.assertEqual((last.optoFrequency, last.darkStatus), (40, 1))
        self.assertEqual(last.activationTotals[0], 65540)
        # A buffer reset starts the totals again.
        d.ProcessPackets(self.Packets(d, 1, [2] * 12, resetCount=1), True)
        self.assertEqual(d.theData.GetLastDataPoint().activationTotals[0], 2)

    def test_contact_counts_written_in_ms(self):
        d = MakeDFM("4.0.2")
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.ON, Contact()), False, 0, 1)
        sp = StatusPacket.StatusPacket(0, 5, Enums.DFMTYPE.PLETCHERV3)
        sp.ProcessStatusPacket(Record(index=1, number=d.instructionNumber, requirement=[100] * 12, progress=[37] * 12),
                               datetime.datetime(2026, 1, 1), 0, StatusPacket.V4_PACKET_SIZE)
        d.ProcessPackets([sp], True)
        last = d.theData.GetLastDataPoint()
        self.assertEqual((last.requirement[0], last.progress[0]), (1000, 370))
        line = last.GetDataBufferPrintPacket().rstrip("\n").split(",")
        tail = line[len(StatusPacket.DATA_COLUMNS.split(",")):]
        # Interval, Cycle and Paradigm, then Phase and Activations for 12 Wells, then Requirement and Progress.
        self.assertEqual((tail[3 + 24], tail[3 + 36]), ("1000", "370"))

    def Columns(self, d):
        line = d.theData.GetLastDataPoint().GetDataBufferPrintPacket().rstrip("\n").split(",")
        return line[len(StatusPacket.DATA_COLUMNS.split(",")):][:3]

    def test_baseline_records_are_interval_0(self):
        d = MakeDFM()
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.OFF), False)   # idle, outside the Program
        d.ProcessPackets(self.Packets(d, 1, [0] * 12), True)
        self.assertEqual(self.Columns(d), ["0", "NA", "Idle"])
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.ON, PR10()), False, 0, 1)
        d.ProcessPackets(self.Packets(d, 2, [0] * 12), True)
        self.assertEqual(self.Columns(d), ["1", "1", "PR10"])
        # Once the Program has run, an instruction outside it has no Interval.
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.OFF), False)
        d.ProcessPackets(self.Packets(d, 3, [0] * 12), True)
        self.assertEqual(self.Columns(d), ["NA", "NA", "Idle"])
        # A buffer reset (the next recording) starts with a baseline again.
        d.ProcessPackets(self.Packets(d, 1, [0] * 12, resetCount=1), True)
        self.assertEqual(self.Columns(d), ["0", "NA", "Idle"])


def V4Packets(d, indexes, full=False, since=None, activations=None, resetCount=0):
    """One read's packets, as the reader hands them over."""
    packets = []
    for i in indexes:
        sp = StatusPacket.StatusPacket(0, 5, Enums.DFMTYPE.PLETCHERV3)
        sp.ProcessStatusPacket(Record(index=i, number=d.instructionNumber, activations=activations),
                               datetime.datetime(2026, 1, 1), 0, StatusPacket.V4_PACKET_SIZE)
        sp.bufferResetCount, sp.isFullReply, sp.secondsSinceReset = resetCount, full, since
        packets.append(sp)
    return packets


def V3Packets(indexes, full=False, since=None, errorFlags=0):
    """One read's 56-byte packets (firmware 1.0.5, or 4.0.2 in 1.0.5 mode)."""
    packets = []
    for i in indexes:
        sp = StatusPacket.StatusPacket(0, 5, Enums.DFMTYPE.PLETCHERV3)
        sp.ProcessStatusPacket(Record56(index=i, errorFlags=errorFlags), datetime.datetime(2026, 1, 1))
        sp.isFullReply, sp.secondsSinceReset, sp.readTime = full, since, time.monotonic()
        packets.append(sp)
    return packets


def Stored(d):
    """(Index, seconds into the recording) of each buffered data-file line."""
    rows = [line.split(",") for line in d.theData.theData]
    times = [datetime.datetime.strptime(r[0] + " " + r[1], "%m/%d/%Y %H:%M:%S") + datetime.timedelta(milliseconds=float(r[2]))
             for r in rows]
    return [(int(r[26]), round((t - datetime.datetime(2026, 1, 1)).total_seconds(), 1)) for r, t in zip(rows, times)]


def Texts(dfmID=5):
    return [m.message for m in MESSAGES if m.DFMId == dfmID]


class Integrity(unittest.TestCase):
    def setUp(self):
        MESSAGES.clear()
        self.d = MakeDFM()
        self.d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.ON, PR10()), False, 0, 1)
        self.d.CheckStatusV3()

    def test_restart_mid_recording(self):
        d = self.d
        d.ProcessPackets(V4Packets(d, range(1, 301), activations=[10] * 12), True)
        self.assertEqual(Stored(d)[-1], (300, 60.0))
        d.MP.calls.clear()
        # Read 100 s into the recording: the DFM restarted and has records 1 to 5 since.
        d.ProcessPackets(V4Packets(d, range(1, 6), since=100.0, activations=[2] * 12), True)
        self.assertEqual(Stored(d)[-5:], [(496, 99.2), (497, 99.4), (498, 99.6), (499, 99.8), (500, 100.0)])
        self.assertEqual(d.activationTotals[0], 12)          # carried on, no wrap-around jump
        # Its Interval (with fresh Paradigm state) and linkage went out again at once.
        self.assertEqual([(c[0], c[4]) for c in Sent(d)], [("SendParadigmInstruction", False)])
        self.assertIn("SendLinkage", [c[0] for c in d.MP.calls])
        texts = Texts()
        self.assertTrue(any("restarted" in t and "from 300 to 1" in t for t in texts))
        self.assertTrue(any("Index 301 to 495 are missing" in t for t in texts))
        self.assertFalse(any("Repeated" in t for t in texts))
        # Later records carry on with the offset.
        d.ProcessPackets(V4Packets(d, [6], since=100.2, activations=[2] * 12), True)
        self.assertEqual(Stored(d)[-1], (501, 100.2))

    def test_restart_held_until_a_reply_that_isnt_full(self):
        d = self.d
        d.ProcessPackets(V4Packets(d, range(1, 301)), True)
        d.ProcessPackets(V4Packets(d, range(1, 29), full=True, since=100.0), True)
        self.assertEqual(len(Stored(d)), 300)                # held: more are waiting on the DFM
        d.ProcessPackets(V4Packets(d, range(29, 41), since=100.1), True)
        self.assertEqual(Stored(d)[300], (461, 92.2))
        self.assertEqual(Stored(d)[-1], (500, 100.0))
        # Held records go in when the recording ends, following straight on.
        d = MakeDFM()
        d.ProcessPackets(V4Packets(d, range(1, 301)), True)
        d.ProcessPackets(V4Packets(d, range(1, 4), full=True, since=100.0), True)
        d.FlushPendingRecords()
        self.assertEqual([i for i, _ in Stored(d)[-3:]], [301, 302, 303])

    def test_resend_is_not_a_restart(self):
        d = self.d
        d.ProcessPackets(V4Packets(d, range(1, 301)), True)
        d.ProcessPackets(V4Packets(d, range(273, 306), since=61.0), True)  # ACK lost: 273-300 again
        self.assertEqual([i for i, _ in Stored(d)[-6:]], [300, 301, 302, 303, 304, 305])
        self.assertFalse(any("restarted" in t for t in Texts()))

    def test_full_buffer_reported_once_with_what_was_lost(self):
        d = self.d
        d.theData.maxSize = 3
        d.ProcessPackets(V4Packets(d, range(1, 7)), True)
        self.assertEqual(len([t for t in Texts() if "data buffer is full" in t]), 1)
        d.theData.RemoveRecords(3)                           # the file could be written again
        d.ProcessPackets(V4Packets(d, [7]), True)
        lost = [t for t in Texts() if "lost 3 records" in t]
        self.assertEqual(len(lost), 1)
        self.assertIn("Index 4 to 6", lost[0])
        self.assertEqual([i for i, _ in Stored(d)], [7])

    def test_one_bad_record_doesnt_lose_the_rest(self):
        d = self.d
        packets = V4Packets(d, range(1, 4))
        packets[1].activationsRaw = None
        d.ProcessPackets(packets, True)
        self.assertEqual([i for i, _ in Stored(d)], [1, 3])
        self.assertEqual(len([t for t in Texts() if "Record 2 couldn't be processed" in t]), 1)

    def test_v4_records_from_a_board_read_as_older(self):
        d = MakeProbedDFM(COMM.LEGACY_VERSION)
        d.MP.version = b"4.0.2"                  # the reader has since read it again
        d.ProcessPackets(V4Packets(d, [1]), True)
        self.assertEqual(d.firmwareVersion, "4.0.2")
        self.assertTrue(any("sent Paradigm mode records" in t for t in Texts()))

    def test_restarted_board_switched_and_sent_its_instruction_again(self):
        # A 4.0.2 board that restarted is back in 1.0.5 mode. Its 56-byte records are kept; the
        # version read switches it, and its instruction and linkage go out again.
        d = self.d
        d.MP = ProbeMP(b"4.0.2")      # the reader switches it back when the version is read
        d.UpdateInstruction(ClosedLoop(), False, 0, 1)
        d.CheckStatusV3()
        d.ProcessPackets(V4Packets(d, range(1, 11)), True)
        d.isLinkageSetNeeded = False
        d.MP.calls.clear()
        packets = []
        for index in (1, 2):
            sp = StatusPacket.StatusPacket(0, 5, Enums.DFMTYPE.PLETCHERV3)
            sp.ProcessStatusPacket(Record56(index=index), datetime.datetime(2026, 1, 1))
            sp.secondsSinceReset, sp.readTime = 3.0, time.monotonic()
            packets.append(sp)
        d.ProcessPackets(packets, True)       # which sends the DFM what it is waiting for
        self.assertEqual([c[0] for c in d.MP.calls], ["GetVersion", "SendParadigmInstruction", "SendLinkage"])
        self.assertFalse(d.isVersionGetNeeded or d.isInstructionUpdateNeeded or d.isLinkageSetNeeded)
        self.assertTrue(any("sent 1.0.5 records" in t for t in Texts()))
        # The two records are in the data file, at the Index the time of their read gives them
        # (3 s into the recording is Index 15), and the restart is reported.
        self.assertEqual([i for i, _ in Stored(d)], list(range(1, 11)) + [14, 15])
        self.assertEqual(len([t for t in Texts() if "restarted: its record count" in t]), 1)

    def test_restart_in_the_first_records_is_not_taken_for_a_resend(self):
        # A 4.0.2 board that restarts 4 s into a recording sends 56-byte records numbered from 1,
        # which is inside ResendWindow of the 20 records it had sent. Only a power-up puts a
        # board back in 1.0.5 mode, so they are new records, not the old ones sent again.
        d = self.d
        d.MP = ProbeMP(b"4.0.2")
        d.ProcessPackets(V4Packets(d, range(1, 21)), True)
        d.ProcessPackets(V3Packets(range(1, 6), since=6.0), True)       # 6 s in is Index 30
        self.assertEqual([i for i, _ in Stored(d)], list(range(1, 21)) + [26, 27, 28, 29, 30])
        self.assertEqual(len([t for t in Texts() if "restarted: its record count" in t]), 1)
        self.assertFalse(any("sent again" in t for t in Texts()))
        self.assertTrue(any("Index 21 to 25 are missing" in t for t in Texts()))
        # The same 56-byte records again (their ACK was lost) are resends, not a second restart.
        d.ProcessPackets(V3Packets(range(1, 7), since=6.4), True)
        self.assertEqual([i for i, _ in Stored(d)][-2:], [30, 31])
        self.assertEqual(len([t for t in Texts() if "restarted: its record count" in t]), 1)
        self.assertTrue(any("sent again" in t for t in Texts()))
        # Switched back, the board's count carries on in Paradigm mode records.
        d.ProcessPackets(V4Packets(d, [7, 8], since=6.8), True)
        self.assertEqual([i for i, _ in Stored(d)][-3:], [31, 32, 33])
        self.assertEqual(len([t for t in Texts() if "restarted: its record count" in t]), 1)
        self.assertEqual(len(Stored(d)), 28)

    def test_switch_waits_for_a_restarted_boards_backlog(self):
        # The switch empties the board's buffer. A restarted board that wasn't read for a while
        # holds more records than one reply takes, so its version isn't read (which switches it)
        # until a reply that wasn't full has brought the last of them.
        d = self.d
        d.MP = ProbeMP(b"4.0.2")
        d.ProcessPackets(V4Packets(d, range(1, 201)), True)
        d.MP.calls.clear()
        d.ProcessPackets(V3Packets(range(1, 61), full=True, since=52.0), True)
        self.assertTrue(d.isVersionGetNeeded)
        self.assertNotIn("GetVersion", [c[0] for c in d.MP.calls])
        self.assertEqual(Sent(d), [])                    # and no instruction before the switch
        self.assertTrue(d.HasPendingCommands())
        d.CheckStatusV3()                                # the worker's passes between reads
        self.assertNotIn("GetVersion", [c[0] for c in d.MP.calls])
        d.ProcessPackets(V3Packets(range(61, 76), since=55.0), True)    # the rest: 55 s in is Index 275
        self.assertEqual([c[0] for c in d.MP.calls if c[0] != "SendLinkage"], ["GetVersion", "SendParadigmInstruction"])
        self.assertEqual([i for i, _ in Stored(d)][200:], list(range(201, 276)))
        self.assertFalse(any("Lost" in t for t in Texts()))

    def test_a_1_0_5_boards_version_read_doesnt_wait_for_its_backlog(self):
        # A 1.0.5 board is never switched, so nothing of its is at stake: unchanged.
        d = MakeProbedDFM(COMM.LEGACY_VERSION)
        d.ProcessPackets(V3Packets(range(1, 61), full=True), True)
        d.isVersionGetNeeded = True
        d.MP.calls.clear()
        d.CheckStatusV3()
        self.assertIn("GetVersion", [c[0] for c in d.MP.calls])

    def test_1_0_5_no_ack_reported_while_not_recording(self):
        # Bit 1 is No Ack on 1.0.5, not an overflow, so it isn't hidden outside a recording.
        d = MakeProbedDFM(COMM.LEGACY_VERSION)
        d.maskProbeError = False
        d.UpdateReportedValues([Packet56(errorFlags=0x02, index=1)], False)
        self.assertEqual(d.currentDFMErrors.GetStatus((1,)), Enums.REPORTEDERRORSTATUS.CURRENT)
        # In Paradigm mode bit 1 is an overflow, which loses nothing outside a recording.
        d = MakeProbedDFM(b"4.0.2")
        d.UpdateReportedValues([Packet127(errorFlags=0x02, index=1)], False)
        self.assertEqual(d.currentDFMErrors.GetStatus((1,)), Enums.REPORTEDERRORSTATUS.NEVER)

    def test_restarted_board_error_bits_read_as_1_0_5(self):
        # A Paradigm board that restarted sends 1.0.5 records until it is switched again: bit 1
        # in them is No Ack, not an overflow that lost data.
        MESSAGES.clear()
        d = MakeProbedDFM(b"4.0.2")
        d.UpdateReportedValues([Packet56(errorFlags=0x02, index=1)], True)
        self.assertIs(d.currentDFMErrors.display, DFMErrors.ERROR_DISPLAY_1_0_5)
        self.assertEqual([m.messageType for m in MESSAGES], [Enums.MESSAGETYPE.NOTICE])
        self.assertIn("No Ack", MESSAGES[0].message)
        d.UpdateReportedValues([Packet127(index=2)], True)
        self.assertIs(d.currentDFMErrors.display, DFMErrors.ERROR_DISPLAY_PARADIGM)


class FailingMP(FakeMP):
    """Like FakeMP, but the named commands aren't acknowledged."""
    def __init__(self, failing=()):
        super().__init__()
        self.failing = set(failing)

    def GetVersion(self, ID):
        self.calls.append(("GetVersion", ID))
        return b"4.0.2"

    def __getattr__(self, name):
        def Call(*args):
            self.calls.append((name,) + args)
            return name not in self.failing
        return Call


def Running(d, number, readAfterAck=1.0, full=False):
    """One read whose newest record says the DFM runs instruction number."""
    sp = StatusPacket.StatusPacket(0, 5, Enums.DFMTYPE.PLETCHERV3)
    sp.ProcessStatusPacket(Record(index=d.lastDFMIndex + 1, number=number), datetime.datetime(2026, 1, 1), 0,
                           StatusPacket.V4_PACKET_SIZE)
    sp.isFullReply, sp.readTime, sp.secondsSinceReset = full, d.ackedInstructionTime + readAfterAck, 1.0
    return [sp]


class Commands(unittest.TestCase):
    def setUp(self):
        MESSAGES.clear()

    def Group(self, failingIDs=()):
        group = object.__new__(DFMGroup.DFMGroup)
        group.theDFMs = {}
        for ID in (1, 2, 3, 4):
            d = MakeDFM()
            d.ID = ID
            d.MP = FailingMP(["SendParadigmInstruction"] if ID in failingIDs else [])
            d.status = Enums.CURRENTSTATUS.UNDEFINED      # as the Program worker leaves them
            group.theDFMs[ID] = d
        group.activeDFM = group.theDFMs[1]
        return group

    def test_program_end_reaches_every_dfm(self):
        group = self.Group(failingIDs=[3])
        for d in group.theDFMs.values():
            d.SetIdleStatus()
        waiting = group.SendPendingCommands(0.2)
        self.assertEqual([d.ID for d in waiting], [3])
        self.assertEqual([len(Sent(d)) for d in group.theDFMs.values()], [1, 1, 1, 1])
        # The read worker keeps trying the one that didn't take it, but not on every pass.
        group.theDFMs[3].MP.failing.clear()
        group._SendWaitingCommands()
        self.assertEqual(len(Sent(group.theDFMs[3])), 1)
        group.theDFMs[3].retryTime = 0
        group._SendWaitingCommands()
        self.assertEqual(len(Sent(group.theDFMs[3])), 2)
        self.assertFalse(group.theDFMs[3].HasPendingCommands())

    def test_toggle_outputs_only_flags_the_dfm_on_screen(self):
        group = self.Group()
        group.activeDFM.SetOutputsOn()
        self.assertTrue(group.activeDFM.isOutputsOn)
        self.assertEqual([d.HasPendingCommands() for d in group.theDFMs.values()], [True, False, False, False])
        # The read worker sends the others nothing: they have nothing waiting.
        group._SendWaitingCommands()
        self.assertEqual([len(Sent(d)) for d in group.theDFMs.values()], [0, 0, 0, 0])
        group.activeDFM.SetOutputsOff()
        self.assertFalse(group.activeDFM.isOutputsOn)

    def test_errors_dont_hold_back_instructions(self):
        d = MakeDFM()
        d.status = Enums.CURRENTSTATUS.ERROR
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.ON, PR10()), False, 0, 1)
        d.CheckStatus()
        self.assertEqual(len(Sent(d)), 1)
        # A DFM that isn't answering isn't sent anything, and after 10 s that is an error.
        d.status = Enums.CURRENTSTATUS.MISSING
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.ON, PR10()), False, 1, 1)
        d.CheckStatus()
        self.assertEqual(len(Sent(d)), 1)
        self.assertEqual(Texts(), [])
        d.commandTrouble["instruction"][0] -= 11
        d.CheckStatus()
        d.CheckStatus()
        self.assertEqual(Texts(), ["DFM 5 isn't answering, so its instruction for Interval 2, Cycle 1 hasn't been sent for 11 s. Still trying."])
        d.status = Enums.CURRENTSTATUS.RECORDING
        d.CheckStatus()
        self.assertEqual(len(Sent(d)), 2)
        self.assertIn("acknowledged its instruction for Interval 2, Cycle 1 after 11 s", Texts()[-1])

    def test_repeated_failures_reported_once(self):
        d = MakeDFM()
        d.MP = FailingMP(["SendLinkage"])
        d.isLinkageSetNeeded = True
        for _ in range(5):
            d.retryTime = 0
            d.CheckStatus()
        self.assertEqual(Texts(), ["DFM 5 hasn't acknowledged its linkage (3 tries over 0 s). Still trying."])
        d.MP.failing.clear()
        d.retryTime = 0
        d.CheckStatus()
        self.assertEqual(len(Texts()), 2)
        self.assertIn("acknowledged its linkage", Texts()[-1])

    def test_instruction_sent_again_when_records_show_another(self):
        d = MakeDFM()
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.ON, PR10()), False, 2, 1)
        d.CheckStatus()
        acked = d.ackedInstructionNumber
        self.assertEqual(acked, d.instructionNumber)
        # Too soon after the ACK, or a full reply (older records): no conclusion.
        d.ProcessPackets(Running(d, 7, readAfterAck=0.1), True)
        d.ProcessPackets(Running(d, 7, full=True), True)
        self.assertEqual(len(Sent(d)), 1)
        d.ProcessPackets(Running(d, acked), True)
        self.assertEqual(len(Sent(d)), 1)
        d.ProcessPackets(Running(d, 7), True)
        self.assertEqual(len(Sent(d)), 2)
        self.assertEqual(Texts()[-1], "DFM 5 is running instruction 7, not {} (Interval 3, Cycle 1). Sending it again.".format(acked))
        for _ in range(5):
            d.ProcessPackets(Running(d, 7), True)
        self.assertEqual(len(Sent(d)), 1 + DFM.MAX_INSTRUCTION_RESENDS)
        self.assertEqual(len([t for t in Texts() if "Not sending it again" in t]), 1)


def Note(text, seconds=0, kind=Enums.MESSAGETYPE.NOTICE, dfmID=5):
    return Message.Message(dfmID, datetime.datetime(2026, 1, 1) + datetime.timedelta(seconds=seconds), 0, text, kind, -99)


class Messages(unittest.TestCase):
    def setUp(self):
        MESSAGES.clear()

    def test_repeats_counted_on_one_line_per_10_minutes(self):
        messages = MessagesList.MessageList()
        for t in range(0, 900, 4):                    # a DFM not answering, every read
            messages.AddMessage(Note("No answer", t))
        messages.AddMessage(Note("No answer", 8, dfmID=6))
        self.assertEqual([(m.DFMId, m.repeatCount) for m in messages.theMessages], [(5, 149), (5, 74), (6, 0)])
        self.assertEqual(messages.theMessages[0].Text(), "No answer (repeated 149 more times, the last at 00:09:56)")

    def test_errors_kept_notices_capped(self):
        messages = MessagesList.MessageList()
        messages.maxNotices = 3
        for i in range(5):
            messages.AddMessage(Note("Notice {}".format(i)))
            messages.AddMessage(Note("Error {}".format(i), kind=Enums.MESSAGETYPE.ERROR))
        self.assertEqual(len([m for m in messages.theMessages if m.messageType == Enums.MESSAGETYPE.ERROR]), 5)
        self.assertEqual(len(messages), 8)
        self.assertIn("2 more notices were not kept, after the first 3", messages.GetMessageStringForFile())

    def test_screen_shows_the_most_recent_errors(self):
        messages = MessagesList.MessageList()
        for i in range(150):
            messages.AddMessage(Note("Error {}".format(i), i, Enums.MESSAGETYPE.ERROR))
        shown = str(messages).splitlines()
        self.assertEqual(shown[0], "The 100 most recent of 150 messages. All are in Messages.csv.")
        self.assertIn("Error 50 ", shown[1])
        self.assertIn("Error 149 ", shown[-1])

    def test_file_quotes_commas(self):
        messages = MessagesList.MessageList()
        messages.AddMessage(Note("Data file write failed: disk full, read-only", kind=Enums.MESSAGETYPE.ERROR))
        rows = list(csv.reader(io.StringIO(messages.GetMessageStringForFile())))
        self.assertEqual(rows[0], MessagesList.FILE_HEADER)
        self.assertEqual(rows[1][5:], ["Data file write failed: disk full, read-only", "Error"])

    def test_repeated_and_lost_records(self):
        d = MakeDFM()
        d.ProcessPackets(V4Packets(d, range(1, 11)), True)
        d.ProcessPackets(V4Packets(d, range(5, 13)), True)     # ACK missed: 5-10 again
        d.ProcessPackets(V4Packets(d, range(16, 18)), True)    # 13-15 never came
        self.assertEqual(Texts(), ["Records Index 5 to 10 were sent again after a missed ACK; they were already saved.",
                                   "Lost 3 records (0.6 s): Index 13 to 15, from 00:00:02."])
        self.assertEqual([m.messageType for m in MESSAGES], [Enums.MESSAGETYPE.NOTICE, Enums.MESSAGETYPE.ERROR])

    def test_error_bits_named_once_each_time_they_appear(self):
        d = MakeProbedDFM(b"4.0.2")
        MESSAGES.clear()
        for index, flags in enumerate([0, 0x02, 0x02, 0x42, 0x00, 0x40], start=1):
            d.UpdateReportedValues([Packet127(errorFlags=flags, index=index)], True)
        texts = Texts()
        self.assertEqual(len(texts), 3)
        self.assertIn("record buffer overflowed", texts[0])
        self.assertEqual(MESSAGES[0].messageType, Enums.MESSAGETYPE.ERROR)
        self.assertEqual(texts[1], "DFM 5 error: AI Int (New ADC readings arrived before the last ones were used)")
        self.assertEqual(texts[2], texts[1])
        self.assertEqual(MESSAGES[1].messageType, Enums.MESSAGETYPE.NOTICE)


class Writing(unittest.TestCase):
    def test_records_written_every_10_s(self):
        group = object.__new__(DFMGroup.DFMGroup)
        d = MakeDFM()
        d.ProcessPackets(V4Packets(d, range(1, 4)), True)
        f = io.StringIO()
        group.theDFMs, group.currentDFMKeysList, group.currentDFMIndex = {5: d}, [5], 0
        group.theFiles, group.writeFailedIDs = {5: f}, set()
        group.writeStartTimes = {5: datetime.datetime.today()}
        group.nextWriteTimes = {5: time.monotonic() + 5}
        group.theMessageList = MessagesList.MessageList()
        group.messagesWrittenAt = group.theMessageList.changeCount   # nothing new to write
        group.WriteStep()
        self.assertEqual(f.getvalue(), "")
        group.nextWriteTimes[5] = time.monotonic() - 1
        group.WriteStep()
        self.assertEqual(len(f.getvalue().splitlines()), 3)
        self.assertGreater(group.nextWriteTimes[5], time.monotonic() + 9)


class Compatibility(unittest.TestCase):
    OLD_BOARD_PROGRAM = ("[Paradigm NF]\nType: NonFeeding\nOnDelayMs: 500\n"
                         "[Paradigm Hold]\nType: ClosedLoop\nHoldMs: 70000\n"
                         "[Paradigm CL]\nType: ClosedLoop\nHoldMs: 500\n"
                         "[DFM]\nID: 2\nInterval: NF, Lit, {w}, 10\nInterval: Hold, Lit, {w}, 10\n"
                         "[DFM]\nID: 3\nInterval: CL, Lit, {w}, 10\n").format(w=WELLS)

    def Problems(self, version):
        group = object.__new__(DFMGroup.DFMGroup)
        group.theDFMs = {5: MakeDFM(version), 2: MakeDFM(version)}
        group.theDFMs[2].ID = 2
        group.currentProgram = Program.MCUProgram()
        with open(os.path.join(support.ROOT, "FLICPrograms", "ParadigmExamples.txt"), encoding="utf-8-sig") as f:
            self.assertTrue(group.currentProgram.LoadProgram(f.readlines(), group.theDFMs))
        return group.CheckProgramCompatibility()

    def ProblemsWithProbedDFMs(self, *dfms):
        group = object.__new__(DFMGroup.DFMGroup)
        group.theDFMs = {d.ID: d for d in dfms}
        group.currentProgram = Program.MCUProgram()
        self.assertTrue(group.currentProgram.LoadProgram(self.OLD_BOARD_PROGRAM.splitlines(keepends=True), group.theDFMs),
                        group.currentProgram.loadError)
        return group.CheckProgramCompatibility()

    def test_1_0_5_board_refused_ratio_types(self):
        # ParadigmExamples' DFM 5 runs progressive ratio; DFM 2 closed loop.
        problems = self.Problems("1.0.5")
        self.assertEqual(len(problems), 1)
        self.assertIn("DFM 5", problems[0])
        self.assertIn("needs DFM firmware 4.0.2", problems[0])
        self.assertEqual(self.Problems("4.0.2"), [])

    def test_test_firmware_refused(self):
        for version in ("2.0.1", "3.5.2", "4.0.0", "4.0.1"):
            problems = self.Problems(version)
            self.assertEqual(len(problems), 2, version)    # both DFMs, whatever they run
            self.assertEqual(problems[0], "DFM 2 (firmware {}): reflash it with DFM firmware 4.0.2, then run Find DFM again".format(version))
        problems = self.Problems("1.9.0")
        self.assertEqual(len(problems), 2)
        self.assertIn("hasn't switched to Paradigm mode", problems[0])

    def test_board_with_unread_version_listed(self):
        # Its version read failed at Find DFM, so it could be anything: no Program starts yet.
        problems = self.Problems(DFM.INITIAL_VERSION)
        self.assertEqual(problems, ["DFM {}: its firmware version hasn't been read yet: try again shortly, "
                                    "or run Find DFM again".format(ID) for ID in (2, 5)])

    def test_1_0_5_board_listed_with_each_reason(self):
        problems = self.ProblemsWithProbedDFMs(MakeProbedDFM(COMM.LEGACY_VERSION, ID=2), MakeProbedDFM(COMM.LEGACY_VERSION, ID=3))
        self.assertEqual(len(problems), 1)   # DFM 3 runs a plain closed loop
        for words in ("DFM 2", "1.0.5", "NonFeeding", "65535", "4.0.2"):
            self.assertIn(words, problems[0])
        self.assertEqual(self.ProblemsWithProbedDFMs(MakeProbedDFM(b"4.0.2", ID=2), MakeProbedDFM(COMM.LEGACY_VERSION, ID=3)), [])

    def test_board_taken_for_1_0_5_is_asked_again_before_a_start(self):
        # DFM 2's version replies were lost at Find DFM. Before a Program starts it answers, and
        # the reader has switched it. A real 1.0.5 board is asked again too; a 4.0.2 board isn't.
        lost = MakeProbedDFM([COMM.LEGACY_VERSION, b"4.0.2"], ID=2)
        old = MakeProbedDFM(COMM.LEGACY_VERSION, ID=3)
        modern = MakeProbedDFM(b"4.0.2", ID=4)
        for d in (lost, old, modern):
            d.isInstructionUpdateNeeded = d.isLinkageSetNeeded = False
        notices = []
        group = object.__new__(DFMGroup.DFMGroup)
        group.theDFMs = {d.ID: d for d in (lost, old, modern)}
        group.isReadWorkerRunning = False
        group.NewMessage = lambda ID, when, sample, text, kind: notices.append((ID, text, kind))
        group.ReadLegacyVersionsAgain()
        self.assertEqual((lost.firmwareVersion, old.firmwareVersion, modern.firmwareVersion), ("4.0.2", "1.0.5", "4.0.2"))
        self.assertEqual([len(d.MP.calls) for d in (lost, old, modern)], [2, 2, 1])
        # DFM 2 never had its instruction and linkage in Paradigm mode.
        self.assertTrue(lost.isInstructionUpdateNeeded and lost.isLinkageSetNeeded)
        self.assertFalse(old.isInstructionUpdateNeeded)
        self.assertEqual([(ID, kind) for ID, _, kind in notices], [(2, Enums.MESSAGETYPE.NOTICE)])
        self.assertIn("taken for firmware 1.0.5", notices[0][1])


def AdaptiveInterval():
    """ClosedLoop, Wells 1-11 at 20 above their Baseline, Well 12 Off."""
    instruct = Instruction.DFMInstruction(Enums.DARKSTATE.OFF, ClosedLoop().paradigm)
    instruct.SetOptoValues([20] * 11 + [Instruction.OFF])
    return instruct


class AdaptiveBaseline(unittest.TestCase):
    """Baseline: Adaptive in DFM.py (docs/adaptive-baseline-plan.md, rules 1 and 7-11)."""
    FAST = (60.0, 50)   # 1 count a minute, so a test reaches D in 10 minutes

    def setUp(self):
        MESSAGES.clear()
        self.index = 0

    def Feed(self, d, count, wells, isV4=True, number=None):
        """count records of the given Well values (one value for all 12, or 12), in reads of 20 as
        the reader hands them over. A Paradigm mode record carries the number of the instruction just
        sent, as a DFM that applied it at once."""
        values = [wells] * 12 if isinstance(wells, int) else list(wells)
        while count > 0:
            packets = []
            for _ in range(min(20, count)):
                self.index += 1
                sp = StatusPacket.StatusPacket(0, 5, Enums.DFMTYPE.PLETCHERV3)
                if isV4:
                    sp.ProcessStatusPacket(Record(index=self.index, number=d.instructionNumber if number is None else number,
                                                  wells=values), datetime.datetime(2026, 1, 1), 0, StatusPacket.V4_PACKET_SIZE)
                else:
                    sp.ProcessStatusPacket(Record56(index=self.index, wells=values), datetime.datetime(2026, 1, 1))
                packets.append(sp)
            count -= len(packets)
            d.ProcessPackets(packets, True)

    def Started(self, version="4.0.2", adaptive=FAST, resting=10):
        """A DFM that has its Starting baseline and the first Interval, sent."""
        d = MakeDFM(version)
        d.BaselineDFM(adaptive)
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.OFF), False)   # idle, Interval 0
        self.Feed(d, 10, resting, isV4=COMM.UsesParadigmFirmware(version))
        d.UpdateInstruction(AdaptiveInterval(), True, 0, 1)
        d.CheckStatusV3()
        return d

    def Thresholds(self, d):
        return list(d.currentInstruction.adjustedThresholds)

    def test_update_after_drift(self):
        d = self.Started()
        first = d.instructionNumber
        self.assertEqual(self.Thresholds(d)[:2], [30, 30])
        self.assertEqual(self.Thresholds(d)[11], Instruction.OFF)
        # The resting signal moves to 40; the tracked baseline follows at 1 count a minute and
        # reaches D (10) at the 10-minute check.
        self.Feed(d, 3000 - 10, 40)
        self.assertEqual(d.instructionNumber, first)
        self.Feed(d, 1, 40)
        self.assertEqual(d.instructionNumber, first + 1)
        self.assertEqual(d.instructionInfo[d.instructionNumber].baseline, (20,) * 12)
        self.assertEqual((d.currentPosition, self.Thresholds(d)[:2]), ((0, 1), [40, 40]))
        sent = Sent(d)[-1]
        self.assertEqual((sent[3], sent[4]), (first + 1, True))   # new number, keeping the Paradigm state
        notices = [m for m in MESSAGES if "baseline updated" in m.message]
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0].messageType, Enums.MESSAGETYPE.NOTICE)
        self.assertIn("1A +10 (10 to 20)", notices[0].message)
        # Each record takes the Baselines of the instruction it says it ran.
        self.Feed(d, 1, 40, number=first)
        self.assertEqual(d.theData.GetLastDataPoint().baseline, (10,) * 12)
        self.Feed(d, 1, 40)
        line = d.theData.GetLastDataPoint().GetDataBufferPrintPacket().rstrip("\n").split(",")
        self.assertEqual(line[-1], "2")
        # Baselines.csv: the Starting baseline, then the update, each set with its 12 Baselines.
        self.assertEqual([(s.number, s.reason, s.values) for s in d.baselineSets],
                         [(1, "Start", (10,) * 12), (2, "Update", (20,) * 12)])
        text = DFMGroup.BaselinesFileText([d]).splitlines()
        self.assertEqual(text[0], DFMGroup.BASELINES_HEADER)
        self.assertEqual(text[2].split(",")[:2] + text[2].split(",")[4:], ["5", "2", "Update"] + ["20"] * 12)
        self.assertIn("(set 2)", notices[0].message)
        # The live plot subtracts the Baseline in force.
        self.assertEqual(list(d.GetLastAnalogData(True)), [20] * 12)

    def test_resend_of_the_same_number_keeps_its_thresholds(self):
        d = self.Started()
        self.Feed(d, 3000, 40)
        number, thresholds = d.instructionNumber, self.Thresholds(d)
        # Five more minutes move the tracked baseline 5, under D: nothing is sent.
        self.Feed(d, 1500, 40)
        self.assertEqual(d.tracker.Rounded()[0], 25)
        # A restart sends the same number again, with the Thresholds it was first sent with.
        d.isInstructionUpdateNeeded = True
        d.CheckStatusV3()
        self.assertEqual((Sent(d)[-1][3], self.Thresholds(d)), (number, thresholds))

    def test_new_interval_takes_the_tracked_baseline(self):
        d = self.Started()
        self.Feed(d, 1500, 40)   # 5 minutes: tracked 15, under D
        self.assertEqual(d.instructionInfo[d.instructionNumber].baseline, (10,) * 12)
        d.UpdateInstruction(AdaptiveInterval(), True, 1, 1)
        self.assertEqual(d.instructionInfo[d.instructionNumber].baseline, (15,) * 12)
        self.assertEqual(self.Thresholds(d)[0], 35)

    def test_nothing_sent_outside_the_program(self):
        d = self.Started()
        d.SetIdleStatus()
        d.CheckStatusV3()
        number = d.instructionNumber
        self.Feed(d, 6000, 40)
        self.assertEqual(d.instructionNumber, number)
        self.assertIsNone(d.theData.GetLastDataPoint().baseline)

    def test_older_firmware_only_at_interval_changes(self):
        d = self.Started("1.0.5")
        sends = len(Sent(d))   # the idle instruction, then Interval 1
        self.assertEqual(Sent(d)[-1][0], "SendInstructionDFMV1_0_5")
        self.assertEqual([m.message for m in MESSAGES if "only at Interval" in m.message],
                         ["DFM 5 (firmware 1.0.5) gets its adaptive baseline only at Interval and Cycle changes."])
        self.Feed(d, 6000, 40, isV4=False)
        # 20 minutes of drift, but a 1.0.5 board would reset its light rules: nothing is sent.
        self.assertEqual(len(Sent(d)), sends)
        self.assertEqual(d.theData.GetLastDataPoint().baseline, (10,) * 12)
        d.UpdateInstruction(AdaptiveInterval(), True, 1, 1)
        d.CheckStatusV3()
        self.assertEqual(len(Sent(d)), sends + 1)
        self.Feed(d, 1, 40, isV4=False)
        self.assertEqual(d.theData.GetLastDataPoint().baseline, (30,) * 12)
        self.assertEqual(len([m for m in MESSAGES if "only at Interval" in m.message]), 1)

    def test_fixed_and_no_baseline_columns(self):
        d = self.Started(adaptive=None)   # Baseline: Yes
        self.assertIsNone(d.tracker)
        self.Feed(d, 3010, 40)
        self.assertEqual(d.theData.GetLastDataPoint().baseline, (10,) * 12)
        lines = list(d.theData.theData)
        self.assertEqual(lines[0].rstrip("\n").split(",")[-1], "NA")   # Interval 0
        self.assertEqual(lines[-1].rstrip("\n").split(",")[-1], "1")
        self.assertEqual(len(lines[0].split(",")), 91)
        # A new Interval with the same Baselines keeps the set: Baselines.csv gets no new row.
        d.UpdateInstruction(AdaptiveInterval(), True, 1, 1)
        self.assertEqual([s.number for s in d.baselineSets], [1])
        self.assertEqual(d.instructionInfo[d.instructionNumber].baselineSet, 1)
        d = MakeDFM()
        d.ResetBaseline()   # Baseline: No
        d.UpdateInstruction(AdaptiveInterval(), False, 0, 1)
        self.Feed(d, 1, 40)
        self.assertIsNone(d.theData.GetLastDataPoint().baseline)

    def test_cap_reported_once_per_well(self):
        d = self.Started(adaptive=(600.0, 10))
        self.Feed(d, 1500, [100] + [10] * 11)
        caps = [m for m in MESSAGES if "held there" in m.message]
        self.assertEqual([m.message for m in caps],
                         ["DFM 5 Well 1A: baseline moved +10 from its start (10 to 20) and is held there. Check the Well."])
        self.assertEqual(caps[0].messageType, Enums.MESSAGETYPE.ERROR)
        self.assertEqual(d.tracker.Rounded()[:2], [20, 10])

    def test_starting_baseline_is_the_rounded_mean(self):
        # FemNPF DFM 4 Well 6 (11/12/2026): these average 5.9. A running mean truncated at every
        # reading gave 4; the sum divided once and rounded gives 6.
        d = MakeDFM()
        d.BaselineDFM()
        d.UpdateInstruction(Instruction.DFMInstruction(Enums.DARKSTATE.OFF), False)
        readings = [0, 0, 0, 0, 0, 0, 11, 37, 11, 0]
        for value in readings:
            self.Feed(d, 1, [value] * 5 + [value + 1] + [2] * 6)
        self.assertFalse(d.isCalculatingBaseline)
        self.assertEqual(list(d.signalBaselines[:6]), [6, 6, 6, 6, 6, 7])
        self.assertEqual(list(d.signalBaselines[6:]), [2] * 6)
        self.assertEqual([DFM.StartingBaseline(t, 10) for t in (54, 55, 56)], [5, 6, 6])

    def test_header_has_the_baseline_columns(self):
        header = DFMGroup.DATA_FILE_HEADER.rstrip("\n").split(",")
        self.assertEqual(len(header), 91)
        self.assertEqual(header[-1], "BaselineSet")
        self.assertEqual(DFMGroup.BASELINES_HEADER.split(",")[:6], ["DFM", "Set", "Date", "Time", "Reason", "Baseline1"])
        self.assertIsNone(DFMGroup.BaselinesFileText([MakeDFM()]))
        self.assertEqual(len(DFMGroup.ENVMON_FILE_HEADER.split(",")), 27)


if __name__ == "__main__":
    unittest.main()
