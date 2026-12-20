import array
import collections
import datetime
import random
import time

import BaselineTracker
import COMM
import DataBuffer
import DFMErrors
import Enums
import Event
import Instruction
import Message
import OptoLid
import Paradigm
import StatusPacket

# Seconds to wait before retrying commands that a DFM did not acknowledge.
COMMAND_RETRY_INTERVAL = 1.0
# The firmware version before it is read.
INITIAL_VERSION = "0.0.0"
# The command name for the mode request in the command-trouble messages.
MODE_SWITCH = "switch to Paradigm mode"
# A command that fails this many times in a row, or is still waiting after this many seconds,
# is reported as an error.
COMMAND_FAILURES_REPORTED = 3
COMMAND_WAIT_REPORTED = 10.0
# A DFM applies an instruction when it arrives, so a record read this long after the ACK shows it.
INSTRUCTION_APPLY_SECONDS = 0.5
# Times an instruction is sent again because the DFM's records showed another one.
MAX_INSTRUCTION_RESENDS = 3
# A 1.0.5 board logs each version request as an unknown command (P Type), which is kept off the
# DFM page and out of the messages. Only so many records can carry that: one per request at most,
# and only in a read made this soon after the requests. Anything else is a real unknown command.
PROBE_MASK_RECORDS = COMM.VERSION_ATTEMPTS
PROBE_MASK_SECONDS = 30.0

def StartingBaseline(total, count):
    """The mean of count readings that add up to total, rounded half up to a whole count (the
    Starting baseline of docs/adaptive-baseline-plan.md, from the first 10 records)."""
    return (2*int(total) + int(count)) // (2*int(count))

# Message and new status for each kind of failed read.
READ_FAILURES = {
    Enums.PROCESSEDPACKETRESULT.CHECKSUMERROR: ("Checksum mismatch", Enums.CURRENTSTATUS.ERROR),
    Enums.PROCESSEDPACKETRESULT.NOANSWER: ("No answer", Enums.CURRENTSTATUS.MISSING),
    Enums.PROCESSEDPACKETRESULT.WRONGNUMBYTES: ("Packet size mismatch", Enums.CURRENTSTATUS.ERROR),
    Enums.PROCESSEDPACKETRESULT.INCOMPLETEPACKET: ("Incomplete packet received", Enums.CURRENTSTATUS.ERROR),
}

# What an instruction number stood for: the Interval index (from 0) and Cycle, or None for
# instructions outside the Program (idle, outputs on), and the 12 Baselines its Thresholds were
# built on with the number of their set in Baselines.csv, or None. The Baselines are a copy: the
# Program's instruction objects are reused in every Cycle and get new Baselines
# (docs/adaptive-baseline-plan.md, rule 11).
InstructionInfo = collections.namedtuple("InstructionInfo", "index cycle instruction baseline baselineSet")
# One row of Baselines.csv: a DFM's Baselines from the time PyMCU first sent them, numbered from 1
# for each DFM and recording, and why: the first set, a new Interval or Cycle, or an update of
# Baseline: Adaptive. A new set is made only when the Baselines change.
BaselineSet = collections.namedtuple("BaselineSet", "number time reason values")
BASELINE_SET_START = "Start"
BASELINE_SET_INTERVAL = "Interval"
BASELINE_SET_UPDATE = "Update"
# Instruction numbers remembered, for records that arrive after later instructions were sent.
INSTRUCTION_HISTORY = 256
# Records held after a restart before they are stored anyway (a DFM holds 780).
MAX_RESTART_PACKETS = 2000


def ResendWindow(sp):
    """A DFM sends again only the records of its last reply that weren't acknowledged, so a record
    repeated from further back than this can't be a resend: the DFM restarted and its count began
    again. Two replies' worth, to be safe."""
    return 2*(COMM.MAX_STATUS_PACKETS_V4 if sp.isV4 else COMM.MAX_STATUS_PACKETS)

class DFM:
    DFM_message = Event.Event()
    #region Initialization, etc.
    def __init__(self,id,dfmType,mp):
        self.MP = mp
        self.ID=id
        self.DFMType = dfmType
        ## False once the firmware is known to be one PyMCU doesn't drive (test builds 2.0.0 to
        ## 4.0.1): the DFM is then sent nothing (SendCommands) and its reads are skipped.
        self.isSupported = True
        self.outputFile = "DFM" + str(self.ID) + "_0.csv"
        self.outputFileIncrementor=0
        self.status = Enums.CURRENTSTATUS.UNDEFINED
        self.pastStatus = Enums.PASTSTATUS.ALLCLEAR
        self.theData = DataBuffer.DataBuffer()
        self.sampleIndex=1
        self.lastDFMIndex=0
        # Whether the record behind lastDFMIndex was a Paradigm mode one (127 bytes); None before
        # the first record. A 56-byte record after such a record means the DFM restarted.
        self.lastRecordIsV4=None
        # True while the last reply held as many 56-byte records as fit, so more are waiting on
        # the DFM (see _SwitchMustWait).
        self.isBacklogWaiting=False
        # Buffer resets seen in the reads so far (see StatusPacket.bufferResetCount).
        self.bufferResetCount=0
        self.signalBaselines=array.array("i",(0 for i in range(0,12)))
        self.currentLinkage = array.array("i",[1,2,3,4,5,6,7,8,9,10,11,12])
        self.baselineSamples=0
        self.baselineSums=[0]*12
        # The recording's Baseline sets (Baselines.csv), and for firmware 1.0.5 the number of
        # the last one acknowledged.
        self.baselineSets=[]
        self.ackedBaselineSet=None
        self.isCalculatingBaseline=False
        # Baseline: Adaptive (docs/adaptive-baseline-plan.md): (rate per hour, cap) or None, and the
        # tracker, made once the Starting baseline is complete.
        self.adaptiveSettings=None
        self.tracker=None
        # Firmware 1.0.5 doesn't report which instruction it runs, so its records take the
        # Baselines of the last instruction it acknowledged.
        self.ackedBaseline=None
        self.isOlderFirmwareNoticeGiven=False
        self.currentInstruction = Instruction.DFMInstruction()
        self.currentPosition = (None, None)
        # Paradigm mode repeats the number of the instruction in use in every record. Starting
        # at a random number makes a number left over from an earlier run unlikely to match.
        self.instructionNumber = random.randint(1, 0xFFFF)
        self.instructionInfo = collections.OrderedDict()
        self.lastSentParadigmName = None
        # Activation totals carried past the DFM's 16-bit count.
        self.lastActivationsRaw = [0]*12
        # Whether a record from a Program Interval has arrived since the last buffer reset; the
        # records before it (the baseline) are written as Interval 0.
        self.programRecordSeen = False
        self.activationTotals = [0]*12
        # Added to the DFM's record indexes after it restarted on its own, so Index and the record
        # times carry on (see _FinishRestart); the records held until then, or None.
        self.indexOffset = 0
        self.restartPackets = None
        self.restartLastIndex = 0
        # The first and last records lost while the data buffer was full, and how many.
        self.droppedFirst = None
        self.droppedLast = None
        self.droppedCount = 0
        # Kinds of packet-processing error already reported, so a repeating fault reports once.
        self.reportedPacketErrors = set()
        self.lastParadigmPacket = None
        self.isInstructionUpdateNeeded=False
        # Set by SetOutputsOn (Toggle Outputs), cleared by any other instruction.
        self.isOutputsOn=False
        # The number of the last instruction the DFM acknowledged and when (time.monotonic()), and
        # how often it was sent again because the DFM's records showed another one.
        self.ackedInstructionNumber=None
        self.ackedInstructionTime=0.0
        self.instructionResends=0
        # Commands that keep failing: name -> [since (time.monotonic()), failures, reported].
        self.commandTrouble={}
        self.isBufferResetNeeded=False
        # This is true because we need to get this ASAP for each DFM upon connection.
        self.isVersionGetNeeded = True
        self.isLinkageSetNeeded=False
        # True after version requests that a 1.0.5 board didn't answer (see UpdateReportedValues),
        # with the number of records whose probe error has been masked since (the next clean
        # record then ends the masking) and the time (time.monotonic()) after which a read no
        # longer counts as holding the requests' records.
        self.maskProbeError = False
        self.probeErrorsMasked = 0
        self.probeMaskUntil = 0.0
        # The error byte of the last record, so each error is reported when it appears.
        self.lastErrorFlags = 0
        self.retryTime=0.0
        if(self.DFMType==Enums.DFMTYPE.PLETCHERV3):
            # Narrowed down once the firmware version is known.
            self.currentDFMErrors = DFMErrors.DFMErrors(DFMErrors.ERROR_DISPLAY_1_0_5)
        else:
            self.currentDFMErrors = DFMErrors.DFMErrors()
        self.reportedOptoFrequency=0
        self.reportedOptoPulsewidth=0
        self.reportedOptoStateCol1=0
        self.reportedOptoStateCol2=0
        self.reportedTemperature=1.0
        self.reportedDarkState = Enums.DARKSTATE.OFF
        self.reportedHumidity=1.0
        self.reportedLUX=0
        self.reportedVoltsIn=1.0
        self.firmwareVersion=INITIAL_VERSION
        if(self.DFMType==Enums.DFMTYPE.PLETCHERV2):
            self.theOptoLid = OptoLid.OptoLid()

    def __str__(self):
        return "DFM " + str(self.ID)

    def NewMessage(self,ID, errorTime, sample,  message,mt):
        tmp = Message.Message(ID,errorTime,sample,message,mt,-99)
        DFM.DFM_message.notify(tmp)
    #endregion

    #region Property-like getters and setters
    def SetLinkage(self,links):
        self.currentLinkage = links
        if(self.DFMType==Enums.DFMTYPE.PLETCHERV2):
            self.theOptoLid.SetLinkage(self.currentLinkage)
        self.isLinkageSetNeeded = True

    def GetDFMName(self):
        return "DFM "+str(self.ID)

    def GetLastAnalogData(self,adjustForBaseline):
        tmp = self.theData.GetLastDataPoint()
        if(tmp.sample==0):
            return None
        if(adjustForBaseline == False):
            return tmp.analogValues
        # The Baseline in force, which the DFM's Thresholds are built on; the Starting baseline
        # (or its part measured so far) before the first Interval.
        baseline = tmp.baseline if tmp.baseline is not None else self.signalBaselines
        resultArray=array.array("i",(0 for i in range(0,12)))
        for i in range(0,12):
            resultArray[i]=max(tmp.analogValues[i]-baseline[i],0)
        return resultArray

    def SetIdleStatus(self):
        ## Idle: every Well Off.
        self._SetInstruction(Instruction.DFMInstruction())

    def SetOutputsOn(self):
        instruct = Instruction.DFMInstruction()
        instruct.SetOptoValues([Instruction.ON]*12)
        self._SetInstruction(instruct)
        self.isOutputsOn = True

    def SetOutputsOff(self):
        self.SetIdleStatus()

    def SetStatus(self, newStatus):
        if(newStatus != self.status):
            if(newStatus == Enums.CURRENTSTATUS.ERROR or newStatus == Enums.CURRENTSTATUS.MISSING):
                self.pastStatus = Enums.PASTSTATUS.PASTERROR
            self.status = newStatus
    #endregion

    #region Baselining
    def ResetBaseline(self):
        for i in range(0,len(self.signalBaselines)):
            self.signalBaselines[i]=0
        self.baselineSamples=0
        self.baselineSums=[0]*12
        self.baselineSets=[]
        self.isCalculatingBaseline = False
        self.adaptiveSettings = None
        self.tracker = None
        self.ackedBaseline = None
        self.ackedBaselineSet = None
        self.isOlderFirmwareNoticeGiven = False
    def UpdateBaseline(self):
        last = self.GetLastAnalogData(False)
        if last is None:
            return
        self.baselineSamples = self.baselineSamples+1
        for i in range(0,12):
            # The mean of the readings so far, rounded to the nearest count. Summing and dividing
            # once keeps it exact: a running mean truncated at every reading lost up to 2 counts.
            self.baselineSums[i] += int(last[i])
            self.signalBaselines[i] = StartingBaseline(self.baselineSums[i], self.baselineSamples)
        if (self.baselineSamples>=10):
            self.isCalculatingBaseline=False
            if(self.adaptiveSettings is not None):
                rate, cap = self.adaptiveSettings
                self.tracker = BaselineTracker.BaselineTracker(self.signalBaselines, rate, cap)
    def BaselineDFM(self,adaptive=None):
        """Measures the Starting baseline from the next 10 records. adaptive: (rate per hour, cap)
        to track it from then on (Baseline: Adaptive), or None to keep it (Baseline: Yes)."""
        self.ResetBaseline()
        self.adaptiveSettings = adaptive
        self.isCalculatingBaseline = True

    def _TrackBaseline(self,sp):
        """Baseline: Adaptive (docs/adaptive-baseline-plan.md, rules 2-7): the record goes to the
        tracker; a Well reaching the cap is reported, and at each check the Tracked baselines are
        sent if one is D or more from the Baseline in force."""
        for minute in self.tracker.AddRecord(sp.recordIndex, sp.analogValues):
            for well, direction in minute.newlyCapped:
                start = self.tracker.start[well]
                self.NewMessage(self.ID,sp.packetTime,sp.recordIndex,
                                "DFM {} Well {}: baseline moved {:+d} from its start ({} to {}) and is held there. Check the Well.".format(
                                    self.ID,BaselineTracker.WELL_NAMES[well],direction*self.tracker.cap,start,
                                    start+direction*self.tracker.cap),
                                Enums.MESSAGETYPE.ERROR)
            if(minute.isCheck):
                self._SendTrackedBaseline(sp)

    def _SendTrackedBaseline(self,sp):
        """Rule 7: the running Interval's instruction again, with Thresholds on the Tracked baselines,
        under a new number and keeping the Wells' Paradigm state. Only in Paradigm mode,
        whose records say which instruction they ran; firmware 1.0.5 would reset its light rules."""
        index, cycle = self.currentPosition
        info = self.instructionInfo.get(self.instructionNumber)
        if(index is None or self.isOutputsOn or info is None or info.baseline is None
                or self.isVersionGetNeeded or not COMM.UsesParadigmFirmware(self.firmwareVersion)):
            return
        if not self.tracker.NeedsUpdate(info.baseline):
            return
        values = self.tracker.Rounded()
        moved = ["{} {:+d} ({} to {})".format(BaselineTracker.WELL_NAMES[w],values[w]-info.baseline[w],info.baseline[w],values[w])
                 for w in range(0,12) if abs(values[w]-info.baseline[w]) >= BaselineTracker.UPDATE_STEP]
        # The Baselines change only here and in UpdateInstruction, just before a new number, so a
        # resend of an earlier number carries the Thresholds it was first sent with (rule 9).
        self.currentInstruction.SetBaseline(values)
        self._SetInstruction(self.currentInstruction,index,cycle,values,BASELINE_SET_UPDATE)
        self.NewMessage(self.ID,sp.packetTime,sp.recordIndex,
                        "DFM {}: baseline updated (set {}), {}.".format(
                            self.ID,self.instructionInfo[self.instructionNumber].baselineSet,", ".join(moved)),
                        Enums.MESSAGETYPE.NOTICE)
    #endregion

    #region Packet processing, reading, writing, file methods.
    def UpdateReportedValues(self, currentStatusPackets, isRecording):
        last = currentStatusPackets[-1]
        self.reportedHumidity = last.humidity
        self.reportedLUX = last.lux
        self.reportedTemperature = last.temp
        self.reportedOptoFrequency = last.optoFrequency
        self.reportedOptoPulsewidth = last.optoPulseWidth
        self.reportedOptoStateCol1  = last.optoState1
        self.reportedOptoStateCol2 = last.optoState2
        self.reportedVoltsIn = last.voltsIn
        if(last.darkStatus==0):
            self.reportedDarkState = Enums.DARKSTATE.OFF
        else:
            self.reportedDarkState = Enums.DARKSTATE.ON
        if(last.isV4):
            self.lastParadigmPacket = last

        for sp in currentStatusPackets:
            if(sp.processResult != Enums.PROCESSEDPACKETRESULT.OKAY):
                continue
            errorFlags = sp.errorFlags
            if(self.DFMType==Enums.DFMTYPE.PLETCHERV3):
                # The record's size says how its error bits read, whatever version was read last:
                # a Paradigm board that restarted sends 1.0.5 records until it is switched again.
                self.currentDFMErrors.display = (DFMErrors.ERROR_DISPLAY_PARADIGM if sp.isV4
                                                 else DFMErrors.ERROR_DISPLAY_1_0_5)
            if(self.maskProbeError):
                # Firmware 1.0.5 flags each version request as an unknown command. That isn't the
                # DFM's fault, so for the records that report it the box stays clear and no message
                # is posted (the data file keeps the DFM's byte). The requests are 30 ms apart, so
                # they can land in two records in a row. More flagged records than there were
                # requests, or one read long after them, is a real unknown command and is shown.
                isInTime = sp.readTime is None or sp.readTime <= self.probeMaskUntil
                if(isInTime and errorFlags & DFMErrors.P_TYPE_MASK and self.probeErrorsMasked < PROBE_MASK_RECORDS):
                    errorFlags &= ~DFMErrors.P_TYPE_MASK
                    self.probeErrorsMasked += 1
                elif(self.probeErrorsMasked or not isInTime):
                    # A clean record after the flagged ones, too many of them, or too late.
                    self.maskProbeError = False
            if(not isRecording and self.currentDFMErrors.display is DFMErrors.ERROR_DISPLAY_PARADIGM):
                # Packets aren't kept then, so an overflow loses nothing. It is also certain
                # when the MCU asks for the latest packet only, as nothing drains the buffer.
                # On firmware 1.0.5 bit 1 is No Ack, which is still reported.
                errorFlags &= ~DFMErrors.OVERFLOW_MASK
            self.currentDFMErrors.UpdateErrors(errorFlags)
            # Each error is reported when it appears, not again for every record that still has it.
            for bit in range(0,8):
                if(errorFlags & ~self.lastErrorFlags & (1<<bit)):
                    self._ReportErrorBit(sp,bit)
            self.lastErrorFlags = errorFlags

    def _ReportErrorBit(self,sp,bit):
        if(bit == 1 and self.currentDFMErrors.display is DFMErrors.ERROR_DISPLAY_PARADIGM):
            # Paradigm mode: records were overwritten on the DFM, so they are gone.
            self.NewMessage(self.ID,sp.packetTime,sp.recordIndex,
                            "DFM {}'s record buffer overflowed: records were overwritten before they could be read, so data was lost.".format(self.ID),
                            Enums.MESSAGETYPE.ERROR)
            return
        label = DFMErrors.BitLabel(self.currentDFMErrors.display,bit)
        text = "DFM {} error: {}".format(self.ID,"bit {}".format(bit) if label is None else
                                          (label[0] if not label[1] else "{} ({})".format(label[0],label[1].rstrip("."))))
        self.NewMessage(self.ID,sp.packetTime,sp.recordIndex,text,Enums.MESSAGETYPE.NOTICE)

    def ProcessPackets(self,currentStatusPackets,saveDataToQueue):
        # V3 DFMs resend packets that were not ACKed, so a failed read is only a notice for them.
        if (self.DFMType == Enums.DFMTYPE.PLETCHERV3):
            theMessageType =  Enums.MESSAGETYPE.NOTICE
        else:
            theMessageType =  Enums.MESSAGETYPE.ERROR
        # Indexes start again at 1 with the first read after a buffer reset. This is done here,
        # not when the reset is ACKed, because reads made before the reset may still be queued
        # behind it; with the index already back at 0 they would make every later packet look
        # repeated.
        if(currentStatusPackets[0].bufferResetCount != self.bufferResetCount):
            self.bufferResetCount = currentStatusPackets[0].bufferResetCount
            self.sampleIndex=1
            self.lastDFMIndex=0
            self.lastRecordIsV4=None
            # A buffer reset also restarts the DFM's Activation counts.
            self.lastActivationsRaw = [0]*12
            self.activationTotals = [0]*12
            self.programRecordSeen = False
            self.indexOffset = 0
            self.restartPackets = None
        newPackets=[]
        repeated=[]
        for sp in currentStatusPackets:
            # Each packet on its own: the DFM has already dropped them, so one that can't be
            # processed mustn't take the rest of the read with it.
            try:
                if(sp.processResult == Enums.PROCESSEDPACKETRESULT.OKAY):
                    self._CheckRecordFormat(sp)
                self._ProcessPacket(sp,saveDataToQueue,theMessageType,newPackets,repeated)
            except Exception as e:
                print(f"Packet processing exception ({self.ID}): {e!r}")
                if(type(e).__name__ not in self.reportedPacketErrors):
                    self.reportedPacketErrors.add(type(e).__name__)
                    self.NewMessage(self.ID,datetime.datetime.today(),sp.recordIndex,"Record {} couldn't be processed and was lost: {!r}".format(sp.recordIndex,e),Enums.MESSAGETYPE.ERROR)
        if(repeated):
            # The DFM didn't get the last ACK and sent those records again. They were saved the
            # first time, so nothing is lost: one notice per read.
            self.NewMessage(self.ID,repeated[0].packetTime,repeated[0].recordIndex,
                            "Records {} were sent again after a missed ACK; they were already saved.".format(
                                self._RecordRange(repeated[0].recordIndex,repeated[-1].recordIndex)),
                            Enums.MESSAGETYPE.NOTICE)
        self._CheckRunningInstruction(currentStatusPackets)
        # After a restart the records wait until a reply that held everything the DFM had,
        # whose newest record shows how far the DFM's count is behind.
        if(self.restartPackets is not None):
            last = currentStatusPackets[-1]
            isComplete = all(p.processResult == Enums.PROCESSEDPACKETRESULT.OKAY for p in currentStatusPackets)
            if((isComplete and not last.isFullReply and last.secondsSinceReset is not None)
                    or len(self.restartPackets) > MAX_RESTART_PACKETS):
                self._FinishRestart(last.secondsSinceReset)

        # Only packets seen for the first time are reported, so each packet's error flags count
        # once. Resent packets were counted when they first came, and with partial ACKs the good
        # packets before a bad one aren't sent again.
        if(newPackets):
            self.UpdateReportedValues(newPackets,saveDataToQueue)
        last = currentStatusPackets[-1]
        if(last.processResult == Enums.PROCESSEDPACKETRESULT.OKAY):
            self.isBacklogWaiting = last.isFullReply and not last.isV4
        self.CheckStatus()

    def _ProcessPacket(self,sp,saveDataToQueue,theMessageType,newPackets,repeated):
        if(sp.processResult != Enums.PROCESSEDPACKETRESULT.OKAY):
            if(sp.processResult in READ_FAILURES):
                text, newStatus = READ_FAILURES[sp.processResult]
                self.SetStatus(newStatus)
                self.NewMessage(self.ID,sp.packetTime,sp.recordIndex,text,theMessageType)
        elif(sp.recordIndex<=0):
            # It's okay now to receive these because of the fast buffer reset and call. I will not call this an error.
            print("({:d}) Empty packet received".format(self.ID))
        elif(saveDataToQueue and (sp.recordIndex <= self.lastDFMIndex - ResendWindow(sp) or self._IsBackIn105Mode(sp))):
            self._StartRestart(sp)
            self._AcceptPacket(sp,saveDataToQueue,newPackets)
        elif(sp.recordIndex<=self.lastDFMIndex):
            # Sent again; not added to the data file twice.
            repeated.append(sp)
        else:
            self._AcceptPacket(sp,saveDataToQueue,newPackets)

    def _IsBackIn105Mode(self,sp):
        """True for a 56-byte record that isn't beyond the last record, when that one was a Paradigm
        mode record. Only a power-up puts a DFM back in 1.0.5 mode, so it restarted and its count
        began again, however few records it had sent: this isn't a record sent again, whatever
        ResendWindow says. The 56-byte records that follow are compared with each other as usual."""
        return (self.DFMType==Enums.DFMTYPE.PLETCHERV3 and self.lastRecordIsV4 is True
                and not sp.isV4 and sp.recordIndex <= self.lastDFMIndex)

    def _CheckRecordFormat(self,sp):
        """A record of the other size than this DFM's firmware sends. Checked for every record
        read, as a restarted board's first records can look like resends of earlier ones."""
        if(self.DFMType==Enums.DFMTYPE.PLETCHERV3 and not self.isVersionGetNeeded
                and sp.isV4 != COMM.UsesParadigmFirmware(self.firmwareVersion)):
            # The reader read the version again when the record size gave it away; this DFM
            # object still has the old one, which decides the instruction format. A board known to
            # run in Paradigm mode that sends 1.0.5 records restarted (it starts every power-up in
            # 1.0.5 mode), so it lost its instruction and linkage; reading the version switches it
            # back. Either way the instruction it holds may not be the one meant for it.
            self.NewMessage(self.ID,datetime.datetime.today(),sp.recordIndex,
                            "DFM {} sent {} records, but its firmware was read as {}. Reading its version again.".format(
                                self.ID,"Paradigm mode" if sp.isV4 else "1.0.5",self.firmwareVersion),Enums.MESSAGETYPE.NOTICE)
            self.isVersionGetNeeded = True
            self.isInstructionUpdateNeeded = True
            self.isLinkageSetNeeded = True

    def _AcceptPacket(self,sp,saveDataToQueue,newPackets):
        """A packet seen for the first time: checked against the last index, then stored, or held
        while the DFM's count is worked out after a restart."""
        newPackets.append(sp)
        if(saveDataToQueue and self.DFMType==Enums.DFMTYPE.PLETCHERV3):
            if(sp.recordIndex != (self.lastDFMIndex+1)):
                self._ReportLostRecords(sp)
                self.SetStatus(Enums.CURRENTSTATUS.ERROR)
            self.lastDFMIndex = sp.recordIndex
            self.lastRecordIsV4 = sp.isV4
        if(self.restartPackets is not None):
            self.restartPackets.append(sp)
        else:
            self._AddPacket(sp,saveDataToQueue)

    def _RecordRange(self,first,last):
        """'Index a to b' as the data file numbers the DFM's records a to b. While a restart's
        offset isn't known yet, the DFM's own count is given."""
        if(self.restartPackets is not None):
            return "{} to {} (counted from the DFM's restart)".format(first,last)
        first, last = first+self.indexOffset, last+self.indexOffset
        return "Index {}".format(first) if first==last else "Index {} to {}".format(first,last)

    def _ReportLostRecords(self,sp):
        """The DFM's records jumped from lastDFMIndex to sp.recordIndex: the ones between never
        arrived, typically overwritten on the DFM while reads fell behind."""
        count = sp.recordIndex-self.lastDFMIndex-1
        if(count <= 0):
            return
        seconds = count*StatusPacket.V3_PACKET_INTERVAL
        start = sp.packetTime-datetime.timedelta(seconds=seconds)
        if(self.indexOffset and self.restartPackets is None):
            start += datetime.timedelta(seconds=self.indexOffset*StatusPacket.V3_PACKET_INTERVAL)
        self.NewMessage(self.ID,start,sp.recordIndex,
                        "Lost {} record{} ({:.1f} s): {}, from {}.".format(
                            count,"" if count==1 else "s",seconds,
                            self._RecordRange(self.lastDFMIndex+1,sp.recordIndex-1),start.strftime("%H:%M:%S")),
                        Enums.MESSAGETYPE.ERROR)

    def _StartRestart(self,sp):
        """The DFM restarted (a brown-out or watchdog reset): its record count began again at 1
        without a buffer reset from the MCU, and it lost its instruction, linkage and Paradigm
        state. Its records are held until the count's new offset is known (_FinishRestart)."""
        self.restartLastIndex = self.lastDFMIndex + self.indexOffset
        self.NewMessage(self.ID,datetime.datetime.today(),sp.recordIndex,
                        "DFM {} restarted: its record count went back from {} to {}. Its Paradigm state and Activation "
                        "counts started again. Sending its Interval and linkage again.".format(self.ID,self.lastDFMIndex,sp.recordIndex),
                        Enums.MESSAGETYPE.ERROR)
        self.restartPackets = []
        self.lastDFMIndex = 0
        self.lastRecordIsV4 = None
        # The Activation totals carry on from where they were.
        self.lastActivationsRaw = [0]*12
        self.lastSentParadigmName = None
        self.isInstructionUpdateNeeded = True
        self.isLinkageSetNeeded = True

    def _FinishRestart(self,secondsSinceReset):
        """Stores the records held since a restart. Their Index and time continue from the
        recording's: secondsSinceReset is when the read holding the newest of them was made,
        counted from the buffer reset that started the recording, so it says what the index
        would have been. Without it they follow straight on from the last record."""
        firstIndex = self.restartPackets[0].recordIndex if self.restartPackets else 1
        offset = self.restartLastIndex
        if(secondsSinceReset is not None):
            offset = max(offset, round(secondsSinceReset/StatusPacket.V3_PACKET_INTERVAL) - self.lastDFMIndex)
        self.indexOffset = offset
        lost = offset + firstIndex - self.restartLastIndex - 1
        if(lost > 0):
            self.NewMessage(self.ID,datetime.datetime.today(),self.restartLastIndex,
                            "DFM {} recorded nothing for about {:.0f} s while it restarted: Index {} to {} are missing.".format(
                                self.ID,lost*StatusPacket.V3_PACKET_INTERVAL,self.restartLastIndex+1,self.restartLastIndex+lost),
                            Enums.MESSAGETYPE.ERROR)
        packets, self.restartPackets = self.restartPackets, None
        for sp in packets:
            self._AddPacket(sp,True)

    def FlushPendingRecords(self):
        """Stores records still held after a restart, when the recording ends."""
        if(self.restartPackets is not None):
            self._FinishRestart(None)

    def _AddParadigmState(self,sp):
        """Adds what the record's instruction number stands for (Interval, Cycle, Paradigm, light
        settings) and the Activation totals, carried past the DFM's 16-bit count, and the Baselines
        of the Thresholds in force."""
        if not sp.isV4:
            # No instruction number: the last instruction acknowledged, to within one read.
            sp.baseline = self.ackedBaseline
            sp.baselineSet = self.ackedBaselineSet
            return
        info = self.instructionInfo.get(sp.instructionNumber)
        sp.baseline = None if info is None else info.baseline
        sp.baselineSet = None if info is None else info.baselineSet
        if info is not None:
            sp.interval = info.index
            sp.cycle = info.cycle
            sp.paradigmName = info.instruction.paradigm.name
            sp.optoFrequency = info.instruction.paradigm.frequency
            sp.optoPulseWidth = info.instruction.paradigm.pulseWidth
            sp.darkStatus = info.instruction.theDarkState.value
            if info.instruction.paradigm.countsContact:
                # The DFM counts contact in steps of CONTACT_UNIT_MS; the data file and the screen show ms.
                sp.requirement = [v * Paradigm.CONTACT_UNIT_MS for v in sp.requirement]
                sp.progress = [v * Paradigm.CONTACT_UNIT_MS for v in sp.progress]
        if info is not None and info.index is not None:
            self.programRecordSeen = True
        sp.isBeforeProgram = not self.programRecordSeen
        for w in range(0,12):
            self.activationTotals[w] += (sp.activationsRaw[w] - self.lastActivationsRaw[w]) & 0xFFFF
            self.lastActivationsRaw[w] = sp.activationsRaw[w]
        sp.activationTotals = list(self.activationTotals)

    def _AddPacket(self,sp,saveDataToQueue):
        # After a restart the DFM's count is behind the recording's (see _FinishRestart).
        if(self.indexOffset):
            sp.recordIndex += self.indexOffset
            sp.packetTime += datetime.timedelta(seconds=self.indexOffset*StatusPacket.V3_PACKET_INTERVAL)
        self._AddParadigmState(sp)
        sp.sample = self.sampleIndex
        if(self.theData.NewData(sp,saveDataToQueue)==False):
            # The data file can't be written and the buffer is full. One message when it starts
            # and one with what was lost when it ends, rather than one per record.
            if(self.droppedFirst is None):
                self.droppedFirst, self.droppedCount = sp, 0
                self.NewMessage(self.ID,sp.packetTime,sp.recordIndex,
                                "DFM {}'s data buffer is full because its data file can't be written: its records are being lost.".format(self.ID),
                                Enums.MESSAGETYPE.ERROR)
            self.droppedLast = sp
            self.droppedCount += 1
            self.SetStatus(Enums.CURRENTSTATUS.ERROR)
        else:
            if(self.droppedFirst is not None):
                first, last = self.droppedFirst, self.droppedLast
                self.NewMessage(self.ID,last.packetTime,last.recordIndex,
                                "DFM {} lost {} records while its data buffer was full: Index {} to {}, {} to {}.".format(
                                    self.ID,self.droppedCount,first.recordIndex,last.recordIndex,
                                    first.packetTime.strftime("%H:%M:%S"),last.packetTime.strftime("%H:%M:%S")),
                                Enums.MESSAGETYPE.ERROR)
                self.droppedFirst = None
            if(saveDataToQueue):
                self.sampleIndex+=1
                self.SetStatus(Enums.CURRENTSTATUS.RECORDING)
            else:
                self.SetStatus(Enums.CURRENTSTATUS.READING)
        if(self.isCalculatingBaseline):
            self.UpdateBaseline()
        if(self.tracker is not None and saveDataToQueue):
            self._TrackBaseline(sp)

    def ResetOutputFileStuff(self):
        self.outputFileIncrementor=0
        self.outputFile="DFM" + str(self.ID) + "_0.csv"

    def IncrementOutputFile(self):
        self.outputFileIncrementor+=1
        self.outputFile="DFM" + str(self.ID) + "_"+str(self.outputFileIncrementor)+".csv"
    #endregion

    #region Updating
    def UpdateInstruction(self,instruct,useBaseline,index=None,cycle=None):
        """Starts sending the Program's instruction for an Interval (index from 0) in a Cycle. It is
        sent again when the Interval or Cycle changes, even if the instruction itself doesn't."""
        # There is no instruction before a program starts; keep the current one.
        if(instruct is None or (instruct is self.currentInstruction and (index,cycle) == self.currentPosition)):
            return
        baseline = None
        if(useBaseline):
            # With Baseline: Adaptive a new Interval or Cycle takes the Tracked baselines as they
            # are, with no D check (docs/adaptive-baseline-plan.md, rule 8).
            baseline = self.tracker.Rounded() if self.tracker is not None else list(self.signalBaselines)
            instruct.SetBaseline(baseline)
        self._SetInstruction(instruct,index,cycle,baseline,
                             BASELINE_SET_INTERVAL if self.baselineSets else BASELINE_SET_START)

    def _SetInstruction(self,instruct,index=None,cycle=None,baseline=None,reason=BASELINE_SET_INTERVAL):
        """Makes instruct the one to send, under a new number. baseline: the 12 Baselines its
        Thresholds were just built on, or None if they don't depend on one; reason: why, for a new
        Baseline set."""
        self.isOutputsOn = False
        self.currentInstruction = instruct
        self.currentPosition = (index,cycle)
        self.instructionNumber = self.instructionNumber % 0xFFFF + 1
        values = None if baseline is None else tuple(int(v) for v in baseline)
        self.instructionInfo[self.instructionNumber] = InstructionInfo(
            index,cycle,instruct,values,None if values is None else self._BaselineSetFor(values,reason))
        while len(self.instructionInfo) > INSTRUCTION_HISTORY:
            self.instructionInfo.popitem(last=False)
        self.isInstructionUpdateNeeded=True

    def _BaselineSetFor(self,values,reason):
        """The number of the Baseline set holding values: the last one if they haven't changed,
        otherwise a new one (a new row of Baselines.csv)."""
        if(self.baselineSets and self.baselineSets[-1].values == values):
            return self.baselineSets[-1].number
        self.baselineSets.append(BaselineSet(len(self.baselineSets)+1,datetime.datetime.today(),reason,values))
        return self.baselineSets[-1].number

    def GetCurrentParadigmState(self):
        """For the DFM page: (Paradigm name, type name, Interval from 1 or None, Cycle or None, the
        last record with Paradigm state or None)."""
        paradigm = self.currentInstruction.paradigm
        index, cycle = self.currentPosition
        return (paradigm.name, paradigm.typeName, None if index is None else index+1, cycle,
                self.lastParadigmPacket)

    def CheckStatus(self):
        if(self.DFMType == Enums.DFMTYPE.PLETCHERV3):
            self.CheckStatusV3()
        elif(self.DFMType == Enums.DFMTYPE.PLETCHERV2):
            self.CheckStatusV2()
        else:
            pass #Sable V2 doesn't need anything here.

    def CheckStatusV2(self):
        if self.status == Enums.CURRENTSTATUS.MISSING or self.status == Enums.CURRENTSTATUS.ERROR or self.status == Enums.CURRENTSTATUS.UNDEFINED:
            return
        lsp = self.theData.GetLastDataPoint()

        if(lsp.optoFrequency!=self.currentInstruction.frequency):
            self.MP.SendFrequency(self.ID,self.currentInstruction.frequency)

        if(lsp.optoPulseWidth!=self.currentInstruction.pulseWidth):
            self.MP.SendPulseWidth(self.ID,self.currentInstruction.pulseWidth)

        if(lsp.darkStatus!=self.currentInstruction.theDarkState.value):
            self.MP.SendDarkState(self.ID,self.currentInstruction.theDarkState.value)

        if(self.isInstructionUpdateNeeded):
            self.theOptoLid.UpdateWithInstruction(self.currentInstruction)
            self.isInstructionUpdateNeeded=False

        self.theOptoLid.SetOptoState(lsp.analogValues)
        if(lsp.optoState1!=self.theOptoLid.optoStateCol1 or lsp.optoState2!=self.theOptoLid.optoStateCol2):
            self.MP.SendOptoState(self.ID,self.theOptoLid.optoStateCol1,self.theOptoLid.optoStateCol2)

    def ReadFirmwareVersion(self):
        """Reads the firmware version, which decides the instruction format, and through the
        reader switches a dual-mode board to Paradigm mode (DataGetter._ReadVersion). Returns
        False if the request timed out. isVersionGetNeeded stays set while a board stays in 1.0.5
        mode, so the switch is tried again and no instruction is sent meanwhile."""
        v = self.MP.GetVersion(self.ID)
        if(v is None):
            # The requests went out all the same, and a 1.0.5 board has logged each one.
            if(self.firmwareVersion in (INITIAL_VERSION, COMM.LEGACY_VERSION.decode("ascii"))):
                self._MaskProbeErrors()
            return False
        previous = self.firmwareVersion
        self.firmwareVersion = v.decode("utf-8", errors="replace")
        # No answer means 1.0.5, and that board has just logged each request as an unknown command.
        if(v == COMM.LEGACY_VERSION):
            self._MaskProbeErrors()
        else:
            self.maskProbeError = False
        # The meaning of the error bits also depends on the firmware.
        self.currentDFMErrors.display = DFMErrors.V3ErrorDisplay(self.firmwareVersion)
        support = COMM.FirmwareSupport(v)
        if(previous != INITIAL_VERSION and previous != self.firmwareVersion):
            # Another firmware or mode than before: the DFM restarted or was swapped, so it has
            # lost its instruction and linkage (or never had them, while it waited for the switch).
            self.isInstructionUpdateNeeded = True
            self.isLinkageSetNeeded = True
        if(support == Enums.FIRMWARESUPPORT.SWITCH_NEEDED):
            # The mode request wasn't acknowledged. Reported once, after three tries.
            self._CommandFailed(MODE_SWITCH)
            self.isVersionGetNeeded = True
            return True
        self._CommandSucceeded(MODE_SWITCH)
        self.isVersionGetNeeded = False
        if(support == Enums.FIRMWARESUPPORT.UNSUPPORTED):
            if(self.isSupported):
                self.isSupported = False
                self.NewMessage(self.ID,datetime.datetime.today(),0,
                                "DFM {} runs firmware {}, which this PyMCU doesn't drive. Reflash it with DFM firmware {}, then run Find DFM again.".format(
                                    self.ID,self.firmwareVersion,COMM.PARADIGM_FIRMWARE_TEXT),Enums.MESSAGETYPE.ERROR)
        else:
            self.isSupported = True
        return True

    def _MaskProbeErrors(self):
        """Version requests have just gone to a board that doesn't know them (UpdateReportedValues)."""
        self.maskProbeError = True
        self.probeErrorsMasked = 0
        self.probeMaskUntil = time.monotonic() + PROBE_MASK_SECONDS

    def HasPendingCommands(self):
        """True while the DFM has a version read, buffer reset, instruction or linkage waiting. The
        version read counts so that a board not on screen is asked again when the read at Find DFM
        failed, and is switched to Paradigm mode when it was left in 1.0.5 mode (the read stays
        wanted until the switch is acknowledged). A DFM on firmware PyMCU doesn't drive is sent
        nothing, so it has nothing waiting."""
        return self.isSupported and (self.isVersionGetNeeded or self.isBufferResetNeeded
                                     or self.isInstructionUpdateNeeded or self.isLinkageSetNeeded)

    def _SwitchMustWait(self):
        """Reading the version switches a board in 1.0.5 mode to Paradigm mode, and the switch
        empties its record buffer. A board that restarted during a recording and wasn't read for a
        while holds more 56-byte records than one reply takes, so the version read waits until a
        reply that wasn't full has brought the last of them. Not for a board known as 1.0.5,
        which is never switched."""
        return (self.isBacklogWaiting
                and COMM.FirmwareSupport(self.firmwareVersion) != Enums.FIRMWARESUPPORT.V1_0_5)

    def CheckStatusV3(self):
        # A DFM that isn't answering, or isn't being read, isn't sent anything: the commands would
        # only time out. Any other status, errors included, still gets its commands, so a bad read
        # doesn't hold back a new Interval.
        if self.status == Enums.CURRENTSTATUS.MISSING or self.status == Enums.CURRENTSTATUS.UNDEFINED:
            if(self.status == Enums.CURRENTSTATUS.MISSING):
                for name in self._PendingCommandNames():
                    self._CommandWaiting(name)
            return
        self.SendCommands()

    def SendCommands(self):
        """Sends whatever the DFM is waiting for: its version first, then a buffer reset, its
        instruction and its linkage. Commands that aren't acknowledged are retried, but not on
        every pass. A DFM on firmware PyMCU doesn't drive is sent nothing (ReadFirmwareVersion
        said so)."""
        if(time.monotonic() < self.retryTime or not self.isSupported):
            return
        isFailed = False
        # Get the version first so the first instruction is sent in the right format.
        if(self.isVersionGetNeeded and not self._SwitchMustWait()):
            if self.ReadFirmwareVersion():
                self._CommandSucceeded("version request")
                if(not self.isSupported):
                    # Refused just now: it gets nothing more, not even what was waiting.
                    return
                if(self.isVersionGetNeeded):
                    # Still in 1.0.5 mode: tried again after the retry interval.
                    isFailed = True
            else:
                self._CommandFailed("version request")
                isFailed = True
        # Each flag is cleared before sending so that a new request made while the command is
        # in flight (e.g. an instruction change from the GUI thread) is not lost.
        if(self.isBufferResetNeeded):
            self.isBufferResetNeeded=False
            # The indexes start again when the first read after the reset arrives (ProcessPackets).
            if self.MP.SendBufferReset(self.ID):
                self._CommandSucceeded("buffer reset")
            else:
                self.isBufferResetNeeded=True
                print("Buffer reset NACKed")
                self._CommandFailed("buffer reset")
                isFailed = True
        if(self.isInstructionUpdateNeeded and not self.isVersionGetNeeded):
            self.isInstructionUpdateNeeded=False
            paradigm = self.currentInstruction.paradigm
            number = self.instructionNumber
            if(COMM.UsesParadigmFirmware(self.firmwareVersion)):
                # The Wells keep their Paradigm state while the Paradigm stays the same.
                keepState = paradigm.name == self.lastSentParadigmName
                isSent = self.MP.SendParadigmInstruction(self.ID, self.currentInstruction, number, keepState)
                if isSent:
                    # Records show the number of the instruction the DFM runs (_CheckRunningInstruction).
                    if(number != self.ackedInstructionNumber):
                        self.instructionResends = 0
                    self.ackedInstructionNumber = number
                    self.ackedInstructionTime = time.monotonic()
            else:
                # Firmware 1.0.5 misreads what it doesn't know and runs a different rule. The Program
                # check refuses that before a start; this catches a board swapped since then. Nothing
                # is sent, so the DFM keeps its last instruction.
                reason = paradigm.FirmwareNeeded(COMM.FirmwareVersionTuple(self.firmwareVersion))
                if(reason is not None):
                    self.NewMessage(self.ID,datetime.datetime.today(),0,"DFM {} (firmware {}) can't run this Interval: {}".format(self.ID,self.firmwareVersion,reason),Enums.MESSAGETYPE.ERROR)
                    isSent = True   # nothing to retry
                else:
                    isSent = self.MP.SendInstructionDFMV1_0_5(self.ID, self.currentInstruction)
                    if isSent:
                        self._OlderFirmwareInstructionAcked(number)
            if isSent:
                self.lastSentParadigmName = paradigm.name
                self._CommandSucceeded("instruction")
            else:
                self.isInstructionUpdateNeeded=True
                print("Instruction update NACKed")
                self._CommandFailed("instruction")
                # The firmware NACKs an instruction in the wrong format, so check the version again.
                self.isVersionGetNeeded = True
                isFailed = True
        if(self.isLinkageSetNeeded):
            self.isLinkageSetNeeded=False
            if self.MP.SendLinkage(self.ID,self.currentLinkage):
                self._CommandSucceeded("linkage")
            else:
                self.isLinkageSetNeeded=True
                print("Linkage update NACKed")
                self._CommandFailed("linkage")
                isFailed = True
        if(isFailed):
            self.retryTime = time.monotonic() + COMMAND_RETRY_INTERVAL

    def _OlderFirmwareInstructionAcked(self,number):
        """Records from firmware 1.0.5 don't say which instruction they ran, so they take the
        Baselines of the last one acknowledged. Such a board resets its light rules on every
        instruction, so under Baseline: Adaptive it gets the Tracked baselines only with each new
        Interval or Cycle (docs/adaptive-baseline-plan.md, rule 10); that is said once."""
        info = self.instructionInfo.get(number)
        self.ackedBaseline = None if info is None else info.baseline
        self.ackedBaselineSet = None if info is None else info.baselineSet
        if(self.tracker is not None and self.ackedBaseline is not None and not self.isOlderFirmwareNoticeGiven):
            self.isOlderFirmwareNoticeGiven = True
            self.NewMessage(self.ID,datetime.datetime.today(),0,
                            "DFM {} (firmware {}) gets its adaptive baseline only at Interval and Cycle changes.".format(
                                self.ID,self.firmwareVersion),Enums.MESSAGETYPE.NOTICE)

    def _PendingCommandNames(self):
        names = []
        if(self.isBufferResetNeeded):
            names.append("buffer reset")
        if(self.isInstructionUpdateNeeded):
            names.append("instruction")
        if(self.isLinkageSetNeeded):
            names.append("linkage")
        return names

    def _CommandDescription(self,name):
        if(name != "instruction"):
            return name
        index, cycle = self.currentPosition
        if(index is None):
            return "instruction ({})".format("all LEDs on" if self.isOutputsOn else "all LEDs off")
        return "instruction for Interval {}, Cycle {}".format(index+1, cycle)

    def _CommandFailed(self,name):
        """A command wasn't acknowledged. After 3 failures in a row, or 10 s, it is an error."""
        trouble = self.commandTrouble.setdefault(name, [time.monotonic(), 0, False])
        trouble[1] += 1
        seconds = time.monotonic() - trouble[0]
        if(not trouble[2] and (trouble[1] >= COMMAND_FAILURES_REPORTED or seconds >= COMMAND_WAIT_REPORTED)):
            trouble[2] = True
            self.NewMessage(self.ID,datetime.datetime.today(),0,
                            "DFM {} hasn't acknowledged its {} ({} tries over {:.0f} s). Still trying.".format(
                                self.ID,self._CommandDescription(name),trouble[1],seconds),Enums.MESSAGETYPE.ERROR)

    def _CommandWaiting(self,name):
        """A command isn't being tried because the DFM isn't answering. After 10 s it is an error."""
        trouble = self.commandTrouble.setdefault(name, [time.monotonic(), 0, False])
        seconds = time.monotonic() - trouble[0]
        if(not trouble[2] and seconds >= COMMAND_WAIT_REPORTED):
            trouble[2] = True
            self.NewMessage(self.ID,datetime.datetime.today(),0,
                            "DFM {} isn't answering, so its {} hasn't been sent for {:.0f} s. Still trying.".format(
                                self.ID,self._CommandDescription(name),seconds),Enums.MESSAGETYPE.ERROR)

    def _CommandSucceeded(self,name):
        trouble = self.commandTrouble.pop(name, None)
        if(trouble is not None and trouble[2]):
            self.NewMessage(self.ID,datetime.datetime.today(),0,
                            "DFM {} acknowledged its {} after {:.0f} s.".format(
                                self.ID,self._CommandDescription(name),time.monotonic()-trouble[0]),Enums.MESSAGETYPE.NOTICE)

    def _CheckRunningInstruction(self,packets):
        """Paradigm mode repeats the number of the instruction it runs in every record. The newest
        record (in a reply that wasn't full) of a read made after the last instruction was
        acknowledged must show that number. If it doesn't, the DFM lost the instruction or never
        applied it, so it is sent again."""
        last = packets[-1]
        if(self.ackedInstructionNumber is None or self.isInstructionUpdateNeeded or self.restartPackets is not None
                or last.processResult != Enums.PROCESSEDPACKETRESULT.OKAY or not last.isV4 or last.isFullReply
                or last.readTime is None or last.readTime < self.ackedInstructionTime + INSTRUCTION_APPLY_SECONDS):
            return
        if(last.instructionNumber == self.ackedInstructionNumber):
            self.instructionResends = 0
            return
        info = self.instructionInfo.get(self.ackedInstructionNumber)
        where = "outside the Program" if info is None or info.index is None else "Interval {}, Cycle {}".format(info.index+1, info.cycle)
        if(self.instructionResends >= MAX_INSTRUCTION_RESENDS):
            if(self.instructionResends == MAX_INSTRUCTION_RESENDS):
                self.instructionResends += 1
                self.NewMessage(self.ID,datetime.datetime.today(),last.recordIndex,
                                "DFM {} still runs instruction {} instead of {} ({}) after it was sent {} more times. Not sending it again.".format(
                                    self.ID,last.instructionNumber,self.ackedInstructionNumber,where,MAX_INSTRUCTION_RESENDS),
                                Enums.MESSAGETYPE.ERROR)
            return
        self.instructionResends += 1
        self.NewMessage(self.ID,datetime.datetime.today(),last.recordIndex,
                        "DFM {} is running instruction {}, not {} ({}). Sending it again.".format(
                            self.ID,last.instructionNumber,self.ackedInstructionNumber,where),Enums.MESSAGETYPE.ERROR)
        self.isInstructionUpdateNeeded = True
    #endregion
