"""Pure protocol helpers, independent of Bluetooth or USB hardware."""
import struct
import time
from dataclasses import dataclass
from typing import Optional

# ANT+ standard power is a 16-bit unsigned value; 0xffff is invalid.
# BLE uses signed 16-bit instantaneous power. Reject, never clamp invalid values.
def valid_power(value):
    return type(value) is int and 0 <= value <= 32767


def power_packet(watts, wheel=None, crank=None):
    if not valid_power(watts):
        raise ValueError("invalid instantaneous power")
    flags = (16 if wheel else 0) | (32 if crank else 0)
    packet = struct.pack("<Hh", flags, watts)
    if wheel:
        packet += struct.pack("<IH", *wheel)
    if crank:
        packet += struct.pack("<HH", *crank)
    return packet


class Revolutions:
    """Integrate measured rates, interpolating the time of the last full turn."""

    def __init__(self, ticks, bits):
        self.ticks = ticks
        self.modulus = 1 << bits
        self.count = self.event = 0
        self.fraction = 0.0
        self.previous = None

    def advance(self, now, rate, timeout):
        previous = self.previous
        self.previous = now
        if rate is None or previous is None or now - previous >= timeout:
            self.fraction = 0.0
        elif rate > 0:
            turns = self.fraction + rate * (now - previous)
            whole = int(turns)
            self.fraction = turns - whole
            if whole:
                self.count = (self.count + whole) % self.modulus
                self.event = round((now - self.fraction / rate) * self.ticks) % 65536
        return None if rate is None else (self.count, self.event)


@dataclass
class LatestPower:
    watts: Optional[int] = None
    received_at: float = 0.0

    def update(self, watts, now=None):
        if not valid_power(watts):
            return False
        self.watts = watts
        self.received_at = time.monotonic() if now is None else now
        return True

    def current(self, timeout, now=None):
        now = time.monotonic() if now is None else now
        if self.watts is None or now - self.received_at >= timeout:
            return None
        return self.watts


class CyclingData:
    limits = {"power": 32767, "trainer_power": 4094, "rpm": 254, "trainer_rpm": 254, "speed": 65534}

    def __init__(self):
        self.values = {}
        self.wheel = Revolutions(2048, 32)
        self.crank = Revolutions(1024, 16)

    def ingest(self, line, now):
        try:
            key, raw = line.decode("ascii").split()
            value = int(raw)
        except ValueError:
            return
        if key in self.limits and 0 <= value <= self.limits[key]:
            self.values[key] = (value, now)

    def current(self, now, timeout, circumference):
        def fresh(key):
            value, stamp = self.values.get(key, (None, 0))
            return value if now - stamp < timeout else None

        speed = fresh("speed")
        rpm = fresh("rpm")
        if rpm is None:
            rpm = fresh("trainer_rpm")
        wheel = self.wheel.advance(now, None if speed is None else speed / circumference, timeout)
        crank = self.crank.advance(now, None if rpm is None else rpm / 60, timeout)
        source = "power" if fresh("power") is not None else "trainer_power"
        return fresh(source), wheel, crank, speed, rpm, self.values.get(source)
