import array
import datetime

import Enums
import Paradigm

# Threshold values that set a Well On or Off regardless of the Paradigm.
ON = 0
OFF = -1


def ThresholdText(value):
    return "On" if value == ON else "Off" if value == OFF else str(value)


class DFMInstruction:
    """One Interval of a DFM's Program: the Paradigm, dark running, the Wells' thresholds and how
    long it lasts."""
    def __init__(self,darkstate=Enums.DARKSTATE.OFF,paradigm=None,dur=datetime.timedelta(minutes=180),startt=datetime.timedelta(seconds=0)):
        self.paradigm = paradigm if paradigm is not None else Paradigm.Paradigm.Idle()
        self.optoValues = array.array("i",(OFF for i in range(0,12)))
        self.baseline = array.array("i",(0 for i in range(0,12)))
        self.adjustedThresholds = array.array("i",(OFF for i in range(0,12)))
        self.theDarkState=darkstate
        self.duration = dur
        self.elapsedStart = startt

    #region Old settings, for DFM firmware 1.0.5 and V2 DFMs
    @property
    def frequency(self):
        return self.paradigm.frequency

    @property
    def pulseWidth(self):
        return self.paradigm.pulseWidth

    @property
    def decay(self):
        return self.paradigm.LegacyFields()[2]

    @property
    def delay(self):
        return self.paradigm.LegacyFields()[3]

    @property
    def maxTimeOn(self):
        return self.paradigm.LegacyFields()[4]

    @property
    def legacyThresholds(self):
        """The thresholds as firmware 1.0.5 and V2 DFMs get them. OpenLoop ignores any threshold
        but Off (docs/ProgramFormat.md), and those DFMs only know that as On: with a signal level
        they would light the LED only during contact, as closed loop."""
        if self.paradigm.type == Paradigm.ParadigmType.OPENLOOP:
            return array.array("i",(OFF if t == OFF else ON for t in self.adjustedThresholds))
        return self.adjustedThresholds
    #endregion

    def SetOptoValues(self,vals):
        for i in range(0,12):
            self.SetOptoValueWell(i,vals[i])

    def SetOptoValueWell(self,well,val):
        self.optoValues[well]=val
        if(val==ON or val==OFF):
            self.adjustedThresholds[well]=val
        else:
            self.adjustedThresholds[well]=self.baseline[well]+val

    def SetBaseline(self,vals):
        for i in range(0,12):
            self.baseline[i]=vals[i]
        self.SetOptoValues(self.optoValues)

    def ResetBaseLine(self):
        for i in range(0,12):
                self.baseline[i]=0

    def GetElapsedEnd(self):
        return self.elapsedStart + self.duration

    def __str__(self):
        # Same order as an Interval line in a Program file: Paradigm, then Dark or Lit. The
        # thresholds are the Program's: SetBaseline changes what is sent, and a Program.txt
        # written after a recording took Baselines must not carry them (Baselines.csv does).
        s = self.paradigm.name + ", "
        s += "Dark, " if self.theDarkState==Enums.DARKSTATE.ON else "Lit, "
        s += ",".join(ThresholdText(i) for i in self.optoValues) + ", "
        s += "{:g} min".format(self.duration.total_seconds()/60)
        return s

def ModuleTest():
    tmp=DFMInstruction()
    print(tmp)

if __name__=="__main__" :
    ModuleTest()
