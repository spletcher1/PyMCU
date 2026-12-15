import COMM
import Enums

# What the eight error checkboxes show, in bit order (bit 0 first): (label, description, bits
# it reports), or None to hide the box. The DFM page lays them out with bit n beside bit n+4.

# Environmental monitors and V2 (I2C) DFMs: the labels the page has always shown, one bit each.
DEFAULT_ERROR_DISPLAY = [
    ("I2C", "", (0,)), ("ID Ack", "", (1,)), ("P Type", "", (2,)), ("DMA Tx", "", (3,)),
    ("DMA Rx", "", (4,)), ("P Size", "", (5,)), ("AI Int", "", (6,)), ("O Int", "", (7,)),
]

# Bits 2-7 mean the same in firmware 1.0.5 (DFMV3) and 4.0.2 (DFMV3_V2), in both its modes.
P_TYPE_MASK = 0x04
_V3_COMMON = [
    ("P Type", "A request had an unknown command. Firmware 1.0.5 also sets this when asked for its version.", (2,)),
    ("DMA Tx", "UART transmit DMA error.", (3,)),
    ("DMA Rx", "UART receive DMA error. From firmware 4.0.2, also a receive overrun, after which the DFM recovers.", (4,)),
    ("P Size", "A request had the wrong length.", (5,)),
    ("AI Int", "New ADC readings arrived before the last ones were used.", (6,)),
    ("O Int", "The 1 ms timer ticked before the main loop handled the last tick.", (7,)),
]

# Firmware 1.0.5, and 4.0.2 in 1.0.5 mode: a missing ACK is reported on bit 1. In 1.0.5 mode a
# buffer overflow is reported there too, as 1.0.5 has no bit for it.
ERROR_DISPLAY_1_0_5 = [
    None,
    ("No Ack", "The MCU didn't acknowledge the last status packets, so the DFM sent them again.", (1,)),
] + _V3_COMMON

# Paradigm mode: bit 0 is a missing ACK, bit 1 that the status buffer overflowed.
OVERFLOW_MASK = 0x02
ERROR_DISPLAY_PARADIGM = [
    ("No Ack", "The MCU didn't acknowledge the last status packets, so the DFM sent them again.", (0,)),
    ("Overflow", "The DFM's status buffer filled up and its oldest packets were overwritten.", (1,)),
] + _V3_COMMON


def BitLabel(display, bit):
    """(label, description) of what an error bit means in this display, or None."""
    for entry in display:
        if entry is not None and bit in entry[2]:
            return entry[0], entry[1]
    return None


def V3ErrorDisplay(version):
    """Error checkboxes for a V3 DFM running this firmware version."""
    return ERROR_DISPLAY_PARADIGM if COMM.UsesParadigmFirmware(version) else ERROR_DISPLAY_1_0_5


class DFMErrors:
    """Tracks each bit of a DFM's error byte as never, currently or previously set."""
    def __init__(self, display=DEFAULT_ERROR_DISPLAY):
        self.display = display
        self.ClearErrors()

    def GetStatus(self, bits):
        """The most recent status of any of the bits: CURRENT, else PAST, else NEVER."""
        statuses = [self.currentErrorStatuses[bit] for bit in bits]
        for status in (Enums.REPORTEDERRORSTATUS.CURRENT, Enums.REPORTEDERRORSTATUS.PAST):
            if status in statuses:
                return status
        return Enums.REPORTEDERRORSTATUS.NEVER

    def ClearErrors(self):
        self.currentErrorByte=0x00
        self.currentErrorStatuses=[Enums.REPORTEDERRORSTATUS.NEVER]*8

    def UpdateErrors(self,errorByte):
        self.currentErrorByte=errorByte
        for bit in range(0,8):
            if(errorByte & (1<<bit)):
                self.currentErrorStatuses[bit]=Enums.REPORTEDERRORSTATUS.CURRENT
            elif self.currentErrorStatuses[bit]==Enums.REPORTEDERRORSTATUS.CURRENT:
                self.currentErrorStatuses[bit]=Enums.REPORTEDERRORSTATUS.PAST
