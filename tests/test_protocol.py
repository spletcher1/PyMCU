"""The DFM protocol: instruction bytes for each firmware generation, firmware versions and Status
record parsing. Shared with DFMV3_V2 (tests/test_ledcontrol.c, src/UART2.c, src/PacketManager.h):
both sides must agree on these bytes."""
import support  # noqa: F401  (must come first)

import datetime
import queue
import struct
import time
import unittest

import COMM
import DataGetter
import DFMErrors
import Enums
import Instruction
import Paradigm
import StatusPacket
from StatusPacket import Checksum32

# Shared with DFMV3_V2 tests/test_ledcontrol.c: both sides must agree on these bytes.
GOLDEN_INSTRUCTION = ("05f701020401010028000800640003000001f400000000000000010000000a000000c8"
                      "0014fffeffff001e03ff03ff03ff03ff03ff03ff03ff03fffffff05f")
# The 41-byte instruction (0xFD) of firmware 1.0.5, which 4.0.2 also takes in 1.0.5 mode (DFMV3_V2
# tests/test_mode105.c), derived with struct: ID 5, dark on, 40 Hz, 8 ms, ClosedLoop with HoldMs
# 1000 and MaxOnMs 2000, thresholds 20, On, Off, 30, then eight at 1023.
GOLDEN_1_0_5 = "05fd010028000803e8000007d000140000ffff001e03ff03ff03ff03ff03ff03ff03ff03fffffff2cb"
# Record56() with its defaults: what firmware 1.0.5, and 4.0.2 in 1.0.5 mode, send (also pinned in
# DFMV3_V2 tests/test_mode105.c).
GOLDEN_RECORD_1_0_5 = ("05000032000032800033000033800034000034800035000035800036000036800037000037"
                       "800100000003002800080100000007fffffa49")


def PR10():
    """Progressive ratio in Events (the golden instruction, the same bytes as the firmware's test)."""
    items = [("Type", "ProgressiveRatio", 2), ("Counter", "Events", 3), ("ActivationMs", "500", 4), ("Step", "10", 5),
             ("Cap", "200", 6), ("Acclimation", "3", 7)]
    return Paradigm.Paradigm.FromSettings("PR10", items, 1)


def Contact():
    """A progressive ratio counting Contact: 1 s more for each Activation, after 10 Acclimation Activations."""
    items = [("Type", "ProgressiveRatio", 2), ("Counter", "Contact", 3), ("ActivationMs", "500", 4),
             ("FirstRequirement", "1000", 5), ("Step", "1000", 6), ("Acclimation", "10", 7)]
    return Paradigm.Paradigm.FromSettings("Contact", items, 1)


def ClosedLoop():
    paradigm = Paradigm.Paradigm("CL", Paradigm.ParadigmType.CLOSEDLOOP, {"HoldMs": 1000, "MaxOnMs": 2000})
    instruct = Instruction.DFMInstruction(Enums.DARKSTATE.ON, paradigm)
    instruct.SetOptoValues([20, Instruction.ON, Instruction.OFF, 30] + [1023] * 8)
    return instruct


def OldFrame(instruct, dfmID=5):
    packet = bytes([dfmID, COMM.INSTRUCTION_REQUEST]) + COMM.InstructionPayload(instruct)
    return packet + Checksum32(packet).to_bytes(4, "big")


def Record(dfmID=5, index=7, number=258, paradigmType=4, phases=0x001, wells=None, onMs=None, activations=None,
           requirement=None, progress=None, errorFlags=0):
    """A 127-byte Status record laid out as firmware 4.0.2 sends it in Paradigm mode (PacketManager.h)."""
    wells = wells or [100 + w for w in range(12)]
    body = bytes([dfmID, errorFlags]) + struct.pack(">HBH", number, paradigmType, phases)
    body += struct.pack(">12H", *wells) + struct.pack(">HH", 512, 0x003)
    body += bytes(onMs or [w for w in range(12)])
    body += struct.pack(">12H", *(activations or [w * 2 for w in range(12)]))
    body += struct.pack(">12H", *(requirement or [10] * 12))
    body += struct.pack(">12H", *(progress or [3] * 12))
    body += struct.pack(">I", index)
    return body + Checksum32(body).to_bytes(4, "big")


def Record56(dfmID=5, index=7, errorFlags=0, wells=None, frequency=40, pulseWidth=8, dark=1):
    """A 56-byte Status record as firmware 1.0.5 sends it, and 4.0.2 in 1.0.5 mode (DFMV3 and
    DFMV3_V2 src/PacketManager.h, Mode105.c): each Well a 3-byte sum of 128 scans, which PyMCU
    shifts right by 7."""
    wells = wells or [100 + w for w in range(12)]
    body = bytes([dfmID, errorFlags])
    for value in wells:
        body += (value << 7).to_bytes(3, "big")
    body += (512 << 7).to_bytes(3, "big")   # supply voltage reading
    body += struct.pack(">HHHB", 0x0003, frequency, pulseWidth, dark)
    body += struct.pack(">I", index)
    return body + Checksum32(body).to_bytes(4, "big")


class Instructions(unittest.TestCase):
    def test_golden_paradigm_instruction(self):
        instruct = Instruction.DFMInstruction(Enums.DARKSTATE.ON, PR10())
        instruct.SetOptoValues([20, Instruction.ON, Instruction.OFF, 30] + [1023] * 8)
        packet = bytes([5, COMM.PARADIGM_INSTRUCTION_REQUEST]) + COMM.ParadigmInstructionPayload(instruct, 258, True)
        frame = packet + Checksum32(packet).to_bytes(4, "big")
        self.assertEqual(frame.hex(), GOLDEN_INSTRUCTION)

    def test_golden_1_0_5_frame(self):
        self.assertEqual(OldFrame(ClosedLoop()).hex(), GOLDEN_1_0_5)
        self.assertEqual(len(bytes.fromhex(GOLDEN_1_0_5)), 41)

    def test_baseline_moves_thresholds_not_on_off(self):
        instruct = Instruction.DFMInstruction(Enums.DARKSTATE.OFF, PR10())
        instruct.SetOptoValues([20, Instruction.ON, Instruction.OFF] + [Instruction.OFF] * 9)
        instruct.SetBaseline([100] * 12)
        payload = COMM.ParadigmInstructionPayload(instruct, 1, False)
        self.assertEqual(struct.unpack(">3H", payload[33:39]), (120, COMM.THRESHOLD_ON, COMM.THRESHOLD_OFF))

    def test_1_0_5_gets_old_settings(self):
        nonFeeding = Paradigm.Paradigm.FromSettings("NF", [("Type", "NonFeeding", 2), ("OnDelayMs", "500", 3)], 1)
        instruct = Instruction.DFMInstruction(Enums.DARKSTATE.OFF, nonFeeding)
        payload = COMM.InstructionPayload(instruct)
        self.assertEqual(len(payload), 35)   # 41 bytes less ID, command and checksum
        frequency, pulseWidth, decay, delay, maxTimeOn = struct.unpack(">5H", payload[1:11])
        self.assertEqual((frequency, pulseWidth, decay, delay, maxTimeOn), (40, 8 | 0x8000, 0xFFFF, 500, 0))

    def test_firmware_needed(self):
        nonFeeding = Paradigm.Paradigm.FromSettings("NF", [("Type", "NonFeeding", 2), ("OnDelayMs", "500", 3)], 1)
        hold70 = Paradigm.Paradigm("Hold70", Paradigm.ParadigmType.CLOSEDLOOP, {"HoldMs": 70000})
        closedLoop = ClosedLoop().paradigm
        # A V2 DFM (no version) runs the old settings without the 1.0.5 limits.
        for paradigm in (nonFeeding, hold70, closedLoop):
            self.assertIsNone(paradigm.FirmwareNeeded())
            self.assertIsNone(paradigm.FirmwareNeeded((4, 0, 2)))
        self.assertIsNone(closedLoop.FirmwareNeeded((1, 0, 5)))
        # 1.9.0 is 4.0.2 in 1.0.5 mode, which runs 1.0.5's rules.
        for version in ((1, 0, 5), (1, 9, 0)):
            self.assertEqual(nonFeeding.FirmwareNeeded(version), "the NonFeeding Paradigm type needs DFM firmware 4.0.2")
            self.assertEqual(hold70.FirmwareNeeded(version), "times above 65535 ms need DFM firmware 4.0.2")
        for paradigm in (PR10(), Contact()):
            for version in (None, (1, 0, 5), (1, 9, 0)):
                self.assertEqual(paradigm.FirmwareNeeded(version), "the ProgressiveRatio Paradigm type needs DFM firmware 4.0.2")
            for version in ((4, 0, 2), (4, 1, 0)):
                self.assertIsNone(paradigm.FirmwareNeeded(version))
        acclimation = Paradigm.Paradigm("A", Paradigm.ParadigmType.FIXEDINTERVAL,
                                        {"ActivationMs": 500, "LockoutMs": 1000, "Acclimation": 3})
        self.assertEqual(acclimation.FirmwareNeeded((1, 0, 5)), "Acclimation needs DFM firmware 4.0.2")

    def test_fixed_interval_settings_that_1_0_5_runs_as_something_else(self):
        # Its delay of 0 is closed loop, a decay of 0 runs as 1000 ms, and a decay longer than the
        # delay is cut to it.
        def FixedInterval(activation, lockout):
            return Paradigm.Paradigm("FI", Paradigm.ParadigmType.FIXEDINTERVAL,
                                     {"ActivationMs": activation, "LockoutMs": lockout})
        for activation, lockout in ((1000, 60000), (1000, 1000)):
            self.assertIsNone(FixedInterval(activation, lockout).FirmwareNeeded((1, 0, 5)))
        cases = {(0, 1000): "ActivationMs 0", (1000, 0): "LockoutMs 0", (2000, 1000): "ActivationMs above LockoutMs"}
        for (activation, lockout), words in cases.items():
            paradigm = FixedInterval(activation, lockout)
            for version in ((1, 0, 5), (1, 9, 0)):
                self.assertEqual(paradigm.FirmwareNeeded(version), "FixedInterval with {} needs DFM firmware 4.0.2".format(words))
            self.assertIsNone(paradigm.FirmwareNeeded((4, 0, 2)))
            self.assertIsNone(paradigm.FirmwareNeeded())   # a V2 DFM

    def test_open_loop_thresholds_go_to_old_boards_as_on(self):
        # OpenLoop ignores every threshold but Off. Firmware 1.0.5 would run a signal level as
        # closed loop, so it gets On (0).
        openLoop = Paradigm.Paradigm("Open", Paradigm.ParadigmType.OPENLOOP)
        instruct = Instruction.DFMInstruction(Enums.DARKSTATE.OFF, openLoop)
        instruct.SetOptoValues([20, Instruction.ON, Instruction.OFF] + [Instruction.OFF] * 9)
        instruct.SetBaseline([100] * 12)
        payload = COMM.InstructionPayload(instruct)
        self.assertEqual(struct.unpack(">3H", payload[11:17]), (0, 0, 0xFFFF))
        self.assertEqual(list(instruct.legacyThresholds[:3]), [Instruction.ON, Instruction.ON, Instruction.OFF])
        # Other types, and Paradigm mode, keep the signal level.
        self.assertEqual(list(instruct.adjustedThresholds[:3]), [120, Instruction.ON, Instruction.OFF])
        self.assertEqual(struct.unpack(">H", COMM.InstructionPayload(ClosedLoop())[11:13]), (20,))

    def test_contact_counter_flag_and_units(self):
        instruct = Instruction.DFMInstruction(Enums.DARKSTATE.OFF, Contact())
        instruct.SetOptoValues([20] + [Instruction.OFF] * 11)
        for keepState, flags in ((False, 0x02), (True, 0x03)):
            payload = COMM.ParadigmInstructionPayload(instruct, 1, keepState)
            self.assertEqual(payload[3], flags)
        # FirstRequirement, Step and Cap in the DFM's 10 ms units.
        self.assertEqual(struct.unpack(">5I", payload[13:33]), (500, 0, 100, 100, 65535))
        events = Instruction.DFMInstruction(Enums.DARKSTATE.OFF, PR10())
        self.assertEqual(COMM.ParadigmInstructionPayload(events, 1, False)[3], 0)


class Versions(unittest.TestCase):
    def test_firmware_version_tuple(self):
        self.assertEqual(COMM.FirmwareVersionTuple(b"4.0.2"), (4, 0, 2))
        self.assertEqual(COMM.FirmwareVersionTuple("1.9.0"), (1, 9, 0))
        self.assertEqual(COMM.FirmwareVersionTuple("junk"), ())
        self.assertEqual(COMM.FirmwareVersionTuple(None), ())

    def test_firmware_support(self):
        S = Enums.FIRMWARESUPPORT
        self.assertIs(COMM.FirmwareSupport(COMM.LEGACY_VERSION), S.V1_0_5)
        self.assertIs(COMM.FirmwareSupport("1.0.5"), S.V1_0_5)
        self.assertIs(COMM.FirmwareSupport(b"1.9.0"), S.SWITCH_NEEDED)
        for version in (b"4.0.2", "4.0.2", b"4.1.0", b"5.0.0"):
            self.assertIs(COMM.FirmwareSupport(version), S.PARADIGM, version)
        # Test builds, and anything that isn't a version.
        for version in (b"2.0.0", b"2.0.1", b"3.5.2", b"4.0.0", b"4.0.1", b"1.0.6", b"junk", b"", "0.0.0", None):
            self.assertIs(COMM.FirmwareSupport(version), S.UNSUPPORTED, version)
        self.assertTrue(COMM.UsesParadigmFirmware("4.0.2"))
        for version in (COMM.LEGACY_VERSION, b"1.9.0", b"4.0.1"):
            self.assertFalse(COMM.UsesParadigmFirmware(version), version)

    def test_error_labels_per_firmware(self):
        old, paradigm = DFMErrors.ERROR_DISPLAY_1_0_5, DFMErrors.ERROR_DISPLAY_PARADIGM
        # 4.0.2 in 1.0.5 mode reports No Ack on bit 1, as 1.0.5 does, and no overflow.
        for version in ("1.0.5", "1.9.0"):
            self.assertIs(DFMErrors.V3ErrorDisplay(version), old, version)
        self.assertIs(DFMErrors.V3ErrorDisplay("4.0.2"), paradigm)
        self.assertEqual((old[0], old[1][0], old[1][2]), (None, "No Ack", (1,)))
        self.assertEqual((paradigm[0][2], paradigm[1][0], paradigm[1][2]), ((0,), "Overflow", (1,)))


class Records(unittest.TestCase):
    def Parse(self, data, i=0):
        sp = StatusPacket.StatusPacket(0, 5, Enums.DFMTYPE.PLETCHERV3)
        sp.ProcessStatusPacket(data, datetime.datetime(2026, 1, 1), i, StatusPacket.V4_PACKET_SIZE)
        return sp

    def test_v4_record(self):
        sp = self.Parse(Record(activations=[65535] + [1] * 11, onMs=[200] + [0] * 11))
        self.assertEqual(sp.processResult, Enums.PROCESSEDPACKETRESULT.OKAY)
        self.assertTrue(sp.isV4)
        self.assertEqual((sp.instructionNumber, sp.paradigmType, sp.recordIndex), (258, 4, 7))
        self.assertEqual(sp.phases[:3], [1, 0, 0])
        self.assertEqual(list(sp.analogValues[:2]), [100, 101])
        self.assertAlmostEqual(sp.voltsIn, 3.3)
        self.assertEqual(sp.optoState1, 0x003)
        self.assertEqual((sp.onMs[0], sp.activationsRaw[0], sp.requirement[0], sp.progress[0]), (200, 65535, 10, 3))

    def test_checksum(self):
        data = bytearray(Record())
        data[50] ^= 1
        self.assertEqual(self.Parse(bytes(data)).processResult, Enums.PROCESSEDPACKETRESULT.CHECKSUMERROR)

    def test_v3_record(self):
        sp = StatusPacket.StatusPacket(0, 5, Enums.DFMTYPE.PLETCHERV3)
        sp.ProcessStatusPacket(Record56(index=7, errorFlags=0x02), datetime.datetime(2026, 1, 1))
        self.assertEqual(sp.processResult, Enums.PROCESSEDPACKETRESULT.OKAY)
        self.assertFalse(sp.isV4)
        self.assertEqual((sp.recordIndex, sp.errorFlags, sp.darkStatus, sp.optoFrequency, sp.optoPulseWidth), (7, 2, 1, 40, 8))
        self.assertEqual(list(sp.analogValues), [100 + w for w in range(12)])
        self.assertEqual(sp.packetTime, datetime.datetime(2026, 1, 1, 0, 0, 1, 400000))
        data = bytearray(Record56())
        data[5] ^= 0xFF
        sp.ProcessStatusPacket(bytes(data), datetime.datetime(2026, 1, 1))
        self.assertEqual(sp.processResult, Enums.PROCESSEDPACKETRESULT.CHECKSUMERROR)

    def test_golden_1_0_5_record(self):
        # The record DFMV3_V2's test builds with FillRecord105 decodes to the inputs it was given.
        data = bytes.fromhex(GOLDEN_RECORD_1_0_5)
        self.assertEqual(data, Record56())
        sp = StatusPacket.StatusPacket(0, 5, Enums.DFMTYPE.PLETCHERV3)
        sp.ProcessStatusPacket(data, datetime.datetime(2026, 1, 1))
        self.assertEqual(sp.processResult, Enums.PROCESSEDPACKETRESULT.OKAY)
        self.assertEqual((sp.recordIndex, sp.errorFlags, sp.darkStatus, sp.optoFrequency, sp.optoPulseWidth, sp.optoState1),
                         (7, 0, 1, 40, 8, 3))
        self.assertEqual(list(sp.analogValues), [100 + w for w in range(12)])
        self.assertAlmostEqual(sp.voltsIn, 3.3)

    def test_data_line_matches_header(self):
        columns = len((StatusPacket.DATA_COLUMNS + "," + StatusPacket.PARADIGM_COLUMNS + ","
                       + StatusPacket.BASELINE_SET_COLUMN).split(","))
        self.assertEqual(columns, 91)
        v4 = self.Parse(Record())
        v4.interval, v4.cycle, v4.paradigmName, v4.activationTotals = 0, 2, "PR10", [5] * 12
        line = v4.GetDataBufferPrintPacket().rstrip("\n").split(",")
        self.assertEqual(len(line), columns)
        tail = line[len(StatusPacket.DATA_COLUMNS.split(",")):]
        self.assertEqual(tail[:4], ["1", "2", "PR10", "A"])
        self.assertEqual(tail[3 + 12 + 12], "10")
        self.assertEqual(line[-1], "NA")
        v4.baseline, v4.baselineSet = tuple(range(20, 32)), 3
        self.assertEqual(v4.GetDataBufferPrintPacket().rstrip("\n").split(",")[-1], "3")
        old = StatusPacket.StatusPacket(1, 5, Enums.DFMTYPE.PLETCHERV3)
        oldLine = old.GetDataBufferPrintPacket().rstrip("\n").split(",")
        self.assertEqual(len(oldLine), columns)
        self.assertEqual(set(oldLine[len(StatusPacket.DATA_COLUMNS.split(",")):]), {"NA"})
        envmon = StatusPacket.StatusPacket(1, 99, Enums.DFMTYPE.ENVMONV3)
        self.assertEqual(len(envmon.GetDataBufferPrintPacket().split(",")), len(StatusPacket.DATA_COLUMNS.split(",")))

    def test_requirement_na_for_other_types(self):
        sp = self.Parse(Record(paradigmType=1))
        tail = sp.GetDataBufferPrintPacket().rstrip("\n").split(",")[len(StatusPacket.DATA_COLUMNS.split(",")):]
        self.assertEqual(tail[3 + 24:3 + 48], ["NA"] * 24)

    def test_reader_uses_the_firmware_record_size(self):
        getter = object.__new__(DataGetter.DataGetter)
        getter.firmwareVersions = {5: b"4.0.2"}
        getter.startTime = datetime.datetime(2026, 1, 1)
        getter.currentReadIndex = 1
        getter.EnvMonV3_Temperature = getter.EnvMonV3_Humidity = getter.EnvMonV3_LUX = 0.0
        info = DataGetter.DFMInfo(5, Enums.DFMTYPE.PLETCHERV3)
        packets = getter.ProcessPacket(info, Enums.COBSRESULT.OKAY, Record(index=1) + Record(index=2), None)
        self.assertEqual([(p.isV4, p.recordIndex, p.processResult) for p in packets],
                         [(True, 1, Enums.PROCESSEDPACKETRESULT.OKAY), (True, 2, Enums.PROCESSEDPACKETRESULT.OKAY)])
        for version in (COMM.LEGACY_VERSION, COMM.MODE_1_0_5_VERSION):
            getter.firmwareVersions = {5: version}
            packets = getter.ProcessPacket(info, Enums.COBSRESULT.OKAY, Record56(index=1) + Record56(index=2), None)
            self.assertEqual([(p.isV4, p.recordIndex, p.processResult) for p in packets],
                             [(False, 1, Enums.PROCESSEDPACKETRESULT.OKAY), (False, 2, Enums.PROCESSEDPACKETRESULT.OKAY)])

    def test_record_size_gives_away_a_misread_version(self):
        # A 4.0.2 board whose version reply was lost is taken for 1.0.5. Its 127-byte records
        # make the reader ask again, and the read that showed it isn't lost.
        getter = MakeGetter({5: COMM.LEGACY_VERSION}, FakeCOMM(versions=[b"4.0.2"]))
        info = DataGetter.DFMInfo(5, Enums.DFMTYPE.PLETCHERV3)
        packets = getter.ProcessPacket(info, Enums.COBSRESULT.OKAY, Record(index=1) + Record(index=2), None)
        self.assertEqual([(p.isV4, p.processResult) for p in packets], [(True, Enums.PROCESSEDPACKETRESULT.OKAY)] * 2)
        self.assertEqual(getter.firmwareVersions[5], b"4.0.2")
        # If it still doesn't answer, the read fails and the next one tries again.
        getter = MakeGetter({5: COMM.LEGACY_VERSION}, FakeCOMM(versions=[COMM.LEGACY_VERSION]))
        packets = getter.ProcessPacket(info, Enums.COBSRESULT.OKAY, Record(index=1), None)
        self.assertEqual(packets[0].processResult, Enums.PROCESSEDPACKETRESULT.WRONGNUMBYTES)
        # 56-byte records from a board known as 4.0.2 (swapped since) are believed over the old
        # version, even when the new board doesn't answer.
        getter = MakeGetter({5: b"4.0.2"}, FakeCOMM(versions=[COMM.LEGACY_VERSION]))
        packets = getter.ProcessPacket(info, Enums.COBSRESULT.OKAY, Record56(index=1), None)
        self.assertEqual(packets[0].processResult, Enums.PROCESSEDPACKETRESULT.OKAY)
        self.assertEqual(getter.firmwareVersions[5], COMM.LEGACY_VERSION)

    def test_restarted_board_parsed_and_acked_before_the_switch(self):
        # A 4.0.2 board that restarted is back in 1.0.5 mode. Its 56-byte records are parsed and
        # ACKed without a mode request, which would empty its buffer; the DFM's own version read
        # switches it afterwards.
        comm = FakeCOMM(versions=[COMM.MODE_1_0_5_VERSION], statusReplies=[Record56(index=1) + Record56(index=2)])
        getter = MakeGetter({5: b"4.0.2"}, comm)
        getter.ReadValues([DataGetter.DFMInfo(5, Enums.DFMTYPE.PLETCHERV3)])
        self.assertEqual([c[:2] for c in comm.calls], [("GetStatusPacket", 5), ("GetVersion", 5), ("SendAck", 5)])
        packets = getter.data_q.get_nowait()
        self.assertEqual([(p.isV4, p.recordIndex, p.processResult) for p in packets],
                         [(False, 1, Enums.PROCESSEDPACKETRESULT.OKAY), (False, 2, Enums.PROCESSEDPACKETRESULT.OKAY)])
        self.assertEqual(getter.firmwareVersions[5], COMM.MODE_1_0_5_VERSION)


class FakeCOMM:
    """Records what the reader sends. Version requests are answered from a list."""
    def __init__(self, versions=(), statusReplies=()):
        self.calls = []
        self.versions = list(versions)
        self.statusReplies = list(statusReplies)
        self.modeAcks = []

    def GetVersion(self, ID):
        self.calls.append(("GetVersion", ID))
        return self.versions.pop(0)

    def SendModeRequest(self, ID):
        self.calls.append(("SendModeRequest", ID))
        return self.modeAcks.pop(0) if self.modeAcks else True

    def GetStatusPacket(self, ID, DFMType, latestOnly, recordSize):
        self.calls.append(("GetStatusPacket", ID, recordSize))
        return Enums.COBSRESULT.OKAY, self.statusReplies.pop(0)

    def __getattr__(self, name):
        def Call(*args):
            self.calls.append((name,) + args)
            return True
        return Call


def MakeGetter(versions, comm):
    getter = object.__new__(DataGetter.DataGetter)
    getter.firmwareVersions = dict(versions)
    getter.theCOMM = comm
    getter.startTime = datetime.datetime(2026, 1, 1)
    getter.currentReadIndex = 1
    getter.EnvMonV3_Temperature = getter.EnvMonV3_Humidity = getter.EnvMonV3_LUX = 0.0
    getter.bufferResetCounts, getter.bufferResetTimes = {}, {}
    getter.busGeneration, getter.isPaused, getter.getLatestStatusOnly = 0, False, False
    getter.command_q, getter.answer_q, getter.data_q = queue.Queue(), queue.Queue(), queue.Queue()
    return getter


class Reader(unittest.TestCase):
    def test_version_request_asked_again_only_when_garbled(self):
        comm = object.__new__(COMM.UARTCOMM)
        replies = []
        comm._ReadFrame = lambda maxBytes, timeout: replies.pop(0)
        sent = []
        comm._SendRequest = lambda ID, command: sent.append(command)
        garbled = (Enums.COBSRESULT.INCOMPLETEPACKET, b"")
        replies[:] = [garbled, (Enums.COBSRESULT.OKAY, b"4\x00.0"), (Enums.COBSRESULT.OKAY, b"4.0.2")]
        self.assertEqual(comm.GetVersion(5), b"4.0.2")
        self.assertEqual(len(sent), 3)
        # A 1.0.5 board never answers: asked twice, as each request is an error on that board,
        # but one lost reply mustn't make a 4.0.2 board in 1.0.5 mode pass for 1.0.5.
        sent.clear()
        noAnswer = (Enums.COBSRESULT.NOANSWER, b"")
        replies[:] = [noAnswer, noAnswer]
        self.assertEqual(comm.GetVersion(5), COMM.LEGACY_VERSION)
        self.assertEqual(len(sent), 2)
        replies[:] = [noAnswer, (Enums.COBSRESULT.OKAY, COMM.MODE_1_0_5_VERSION)]
        self.assertEqual(comm.GetVersion(5), COMM.MODE_1_0_5_VERSION)
        replies[:] = [garbled] * COMM.VERSION_ATTEMPTS
        self.assertIsNone(comm.GetVersion(5))

    def ScriptedCOMM(self, replies):
        """A UARTCOMM whose version requests get these replies in turn: bytes, None for no
        answer, or "garbled". Returns it with the list of requests it sent."""
        results = {None: (Enums.COBSRESULT.NOANSWER, b""), "garbled": (Enums.COBSRESULT.INCOMPLETEPACKET, b"")}
        frames = [results[r] if r in results else (Enums.COBSRESULT.OKAY, r) for r in replies]
        comm, sent = object.__new__(COMM.UARTCOMM), []
        comm._ReadFrame = lambda maxBytes, timeout: frames.pop(0)
        comm._SendRequest = lambda ID, command: sent.append(command)
        comm._SendChecksummedRequest = lambda ID, command, payload: sent.append(command)
        return comm, sent

    def test_version_pymcu_doesnt_drive_must_come_twice(self):
        # The reply has no checksum. One flipped bit turns 4.0.2 into 4.0.0, and a refused board
        # isn't read or asked again until Find DFM, so such an answer needs a second, equal one.
        for replies, version, requests in (
                ([b"4.0.0", b"4.0.2"], b"4.0.2", 2),
                ([b"1.8.0", b"1.9.0"], b"1.9.0", 2),
                ([b"4.0.1", b"4.0.1"], b"4.0.1", 2),             # really test firmware
                ([b"4.0.1", "garbled", b"4.0.1"], b"4.0.1", 3),
                ([b"4.0.0", b"4.0.1", "garbled"], None, 3),      # nothing settled: asked again later
                ([b"4.0.2"], b"4.0.2", 1)):
            comm, sent = self.ScriptedCOMM(replies)
            self.assertEqual(comm.GetVersion(5), version, replies)
            self.assertEqual(len(sent), requests, replies)
        # Through the reader: the board stays one it reads.
        comm, sent = self.ScriptedCOMM([b"4.0.0", b"4.0.2"])
        getter = MakeGetter({5: b"4.0.2"}, comm)
        self.assertEqual(getter._ReadVersion(5), b"4.0.2")
        self.assertFalse(getter._IsUnsupported(DataGetter.DFMInfo(5, Enums.DFMTYPE.PLETCHERV3)))

    def test_silences_must_be_in_a_row(self):
        # A reply that can't be read still shows that something answered, which a 1.0.5 board
        # never does: the silences on either side of it don't add up to 1.0.5.
        for replies, version in (
                ([None, "garbled", None], None),
                ([None, b"junk", None], None),
                (["garbled", None, None], COMM.LEGACY_VERSION),
                ([None, None], COMM.LEGACY_VERSION)):
            comm, sent = self.ScriptedCOMM(replies)
            self.assertEqual(comm.GetVersion(5), version, replies)
            self.assertEqual(len(sent), len(replies), replies)

    def test_known_version_kept_when_unanswered(self):
        getter = MakeGetter({5: b"4.0.2"}, FakeCOMM(versions=[COMM.LEGACY_VERSION, None, b"4.1.0"]))
        self.assertEqual(getter._ReadVersion(5), b"4.0.2")
        self.assertIsNone(getter._ReadVersion(5))
        self.assertEqual(getter.firmwareVersions[5], b"4.0.2")
        self.assertEqual(getter._ReadVersion(5), b"4.1.0")
        # Not known yet: no answer means 1.0.5.
        getter = MakeGetter({}, FakeCOMM(versions=[COMM.LEGACY_VERSION]))
        self.assertEqual(getter._ReadVersion(7), COMM.LEGACY_VERSION)

    def test_mode_request_on_1_9_0(self):
        # A board in 1.0.5 mode is switched, and the version it then gives is kept.
        comm = FakeCOMM(versions=[COMM.MODE_1_0_5_VERSION, b"4.0.2"])
        getter = MakeGetter({}, comm)
        self.assertEqual(getter._ReadVersion(5), b"4.0.2")
        self.assertEqual(comm.calls, [("GetVersion", 5), ("SendModeRequest", 5), ("GetVersion", 5)])
        self.assertEqual(getter.firmwareVersions[5], b"4.0.2")
        # Not acknowledged: 1.9.0 is kept, and the next read tries again.
        comm = FakeCOMM(versions=[COMM.MODE_1_0_5_VERSION, COMM.MODE_1_0_5_VERSION, b"4.0.2"])
        comm.modeAcks = [False, True]
        getter = MakeGetter({}, comm)
        self.assertEqual(getter._ReadVersion(5), COMM.MODE_1_0_5_VERSION)
        self.assertEqual(getter.firmwareVersions[5], COMM.MODE_1_0_5_VERSION)
        self.assertEqual(getter._ReadVersion(5), b"4.0.2")
        # The second read lost: 1.9.0 is kept, so the record size stays right until it is read again.
        comm = FakeCOMM(versions=[COMM.MODE_1_0_5_VERSION, None])
        getter = MakeGetter({}, comm)
        self.assertEqual(getter._ReadVersion(5), COMM.MODE_1_0_5_VERSION)
        # With switch=False nothing is sent.
        comm = FakeCOMM(versions=[COMM.MODE_1_0_5_VERSION])
        getter = MakeGetter({}, comm)
        self.assertEqual(getter._ReadVersion(5, switch=False), COMM.MODE_1_0_5_VERSION)
        self.assertEqual(comm.calls, [("GetVersion", 5)])

    def test_mode_request_frame(self):
        comm = object.__new__(COMM.UARTCOMM)
        sent = []
        comm._Send = lambda frame: sent.append(bytes(frame))
        comm._ReadFrame = lambda maxBytes, timeout: (Enums.COBSRESULT.OKAY, bytes([5]))
        self.assertTrue(comm.SendModeRequest(5))
        # [ID, 0xF6, "PDGM", checksum]: firmware 4.0.2 src/UART2.c checks all ten bytes.
        self.assertEqual(sent[0].hex(), "05f65044474dfffffddd")
        comm._ReadFrame = lambda maxBytes, timeout: (Enums.COBSRESULT.OKAY, bytes([0xFE]))
        self.assertFalse(comm.SendModeRequest(5))

    def test_unsupported_board_not_read(self):
        comm = FakeCOMM(statusReplies=[Record(dfmID=6, index=1)])
        getter = MakeGetter({5: b"4.0.1", 6: b"4.0.2"}, comm)
        getter.ReadValues([DataGetter.DFMInfo(5, Enums.DFMTYPE.PLETCHERV3), DataGetter.DFMInfo(6, Enums.DFMTYPE.PLETCHERV3)])
        self.assertEqual([c[:2] for c in comm.calls], [("GetStatusPacket", 6), ("SendAck", 6)])

    def test_acks(self):
        # Every packet good: a plain ACK, as the firmware flags a partial ACK as No Ack even
        # when it names every packet. Some bad: a partial ACK for the good ones.
        info = DataGetter.DFMInfo(5, Enums.DFMTYPE.PLETCHERV3)
        getter = MakeGetter({5: b"4.0.2"}, FakeCOMM())
        getter._Acknowledge(info, getter.ProcessPacket(info, Enums.COBSRESULT.OKAY, Record(index=1) + Record(index=2), None))
        self.assertEqual(getter.theCOMM.calls, [("SendAck", 5)])
        bad = bytearray(Record(index=2))
        bad[10] ^= 0xFF
        getter = MakeGetter({5: b"4.0.2"}, FakeCOMM())
        getter._Acknowledge(info, getter.ProcessPacket(info, Enums.COBSRESULT.OKAY, Record(index=1) + bytes(bad), None))
        self.assertEqual(getter.theCOMM.calls, [("SendPartialAck", 5, 1)])
        # 1.0.5 records (firmware 1.0.5, or 1.0.5 mode) never get a partial ACK.
        for version in (COMM.LEGACY_VERSION, COMM.MODE_1_0_5_VERSION):
            bad = bytearray(Record56(index=2))
            bad[10] ^= 0xFF
            getter = MakeGetter({5: version}, FakeCOMM())
            getter._Acknowledge(info, getter.ProcessPacket(info, Enums.COBSRESULT.OKAY, Record56(index=1) + bytes(bad), None))
            self.assertEqual(getter.theCOMM.calls, [])
        # A failed read isn't acknowledged at all.
        getter = MakeGetter({5: b"4.0.2"}, FakeCOMM())
        getter._Acknowledge(info, getter.ProcessPacket(info, Enums.COBSRESULT.NOANSWER, b"", None))
        self.assertEqual(getter.theCOMM.calls, [])

    def test_commands_go_out_between_reads(self):
        comm = FakeCOMM(statusReplies=[Record(dfmID=5, index=1), Record(dfmID=6, index=1)])
        getter = MakeGetter({5: b"4.0.2", 6: b"4.0.2"}, comm)
        getter.bufferResetTimes = {5: time.monotonic() - 10}
        getter.command_q.put(DataGetter.MP_Command(Enums.COMMANDTYPE.LINKAGE, [6, list(range(12))], 1))
        getter.ReadValues([DataGetter.DFMInfo(5, Enums.DFMTYPE.PLETCHERV3), DataGetter.DFMInfo(6, Enums.DFMTYPE.PLETCHERV3)])
        self.assertEqual([c[:2] for c in comm.calls],
                         [("GetStatusPacket", 5), ("SendAck", 5), ("SendLinkage", 6),
                          ("GetStatusPacket", 6), ("SendAck", 6)])
        self.assertEqual(comm.calls[0][2], StatusPacket.V4_PACKET_SIZE)
        first = getter.data_q.get_nowait()[0]
        self.assertFalse(first.isFullReply)
        self.assertAlmostEqual(first.secondsSinceReset, 10, delta=1)
        self.assertIsNone(getter.data_q.get_nowait()[0].secondsSinceReset)


if __name__ == "__main__":
    unittest.main()
