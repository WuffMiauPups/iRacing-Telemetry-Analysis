"""A stand-in for the sim's shared memory: same byte layout, own data."""
import struct

import numpy as np

KINDS = {'?': 1, 'i': 2, 'I': 3, 'f': 4, 'd': 5}


class FakeSim:
    BUFFERS = 3

    def __init__(self, channels):
        """channels: {name: (struct code, count)}"""
        self.channels = channels
        self.offsets, at = {}, 0
        for name, (code, count) in channels.items():
            size = struct.calcsize('<' + code)
            at = -(-at // size) * size
            self.offsets[name] = at
            at += size * count
        self.row_size = at
        self.first_buffer = 112 + 144 * len(channels)
        self.memory = bytearray(self.first_buffer + self.BUFFERS * self.row_size)
        struct.pack_into('<12i', self.memory, 0, 2, 1, 60, 1, 0, 0,
                         len(channels), 112, self.BUFFERS, self.row_size, 0, 0)
        for i, (name, (code, count)) in enumerate(channels.items()):
            struct.pack_into('<4i32s64s32s', self.memory, 112 + 144 * i, KINDS[code],
                             self.offsets[name], count, 0, name.encode(), b'', b'')
        for i in range(self.BUFFERS):
            struct.pack_into('<3i', self.memory, 48 + 16 * i, 0,
                             self.first_buffer + i * self.row_size, 0)

    def pack(self, values):
        row = bytearray(self.row_size)
        for name, value in values.items():
            code, count = self.channels[name]
            value = value if count > 1 else [value]
            struct.pack_into(f'<{count}{code}', row, self.offsets[name], *value)
        return bytes(row)

    def publish(self, number, row):
        slot = number % self.BUFFERS
        head = 48 + 16 * slot
        start = self.first_buffer + slot * self.row_size
        struct.pack_into('<i', self.memory, head + 8, number)
        self.memory[start:start + self.row_size] = row
        struct.pack_into('<i', self.memory, head, number)

    def begin(self, number, row=b''):
        """Leave a tick half written: its number is not yet set, and behind the
        part in `row` its buffer is empty."""
        slot = number % self.BUFFERS
        start = self.first_buffer + slot * self.row_size
        struct.pack_into('<i', self.memory, 48 + 16 * slot + 8, number)
        self.memory[start:start + self.row_size] = row.ljust(self.row_size, b'\0')


CARS = 4
CHANNELS = {
    'SessionTime': ('d', 1), 'SessionTick': ('i', 1), 'SessionNum': ('i', 1),
    'IsOnTrack': ('?', 1), 'OnPitRoad': ('?', 1), 'PlayerCarIdx': ('i', 1),
    'Lap': ('i', 1), 'LapDistPct': ('f', 1), 'LapCurrentLapTime': ('f', 1),
    'LapLastLapTime': ('f', 1), 'Speed': ('f', 1), 'Throttle': ('f', 1),
    'Brake': ('f', 1), 'SteeringWheelAngle': ('f', 1), 'Gear': ('i', 1),
    'YawNorth': ('f', 1), 'PlayerCarMyIncidentCount': ('i', 1),
    'PlayerTrackSurface': ('i', 1), 'FuelLevel': ('f', 1),
    'LFpressure': ('f', 1), 'SteeringWheelTorque_ST': ('f', 6),
    'CarIdxLap': ('i', CARS), 'CarIdxPosition': ('i', CARS),
    'CarIdxLapDistPct': ('f', CARS), 'CarIdxLastLapTime': ('f', CARS),
    'CarIdxBestLapTime': ('f', CARS), 'CarIdxEstTime': ('f', CARS),
}


def drive(tick, lap_time=20.0):
    """Channel values for a car lapping at constant speed. The lap time is
    published two seconds after the line, as the sim does."""
    t = tick / 60
    laps, part = divmod(t / lap_time + .5, 1)
    timed = laps - 1 if part * lap_time >= 2 else laps - 2
    last = lap_time + timed / 1000 if timed >= 1 else -1.0
    others = [-1.0] * (CARS - 1)
    return {
        'SessionTime': 100 + t, 'SessionTick': tick, 'IsOnTrack': True,
        'Lap': int(laps), 'LapDistPct': part,
        'LapCurrentLapTime': part * lap_time if laps else 0.0,
        'LapLastLapTime': last, 'Speed': 50.0, 'Throttle': float(part > .4),
        'Brake': .8 * (.2 < part < .3), 'SteeringWheelAngle': .5 * (.25 < part < .4),
        'Gear': 4, 'YawNorth': 2 * np.pi * part, 'PlayerTrackSurface': 3,
        'FuelLevel': 40 - t / 100, 'LFpressure': 170 + part,
        'SteeringWheelTorque_ST': [tick + i / 6 for i in range(6)],
        'CarIdxLap': [int(laps)] * CARS, 'CarIdxPosition': [1, 2, 3, 4],
        'CarIdxLapDistPct': [part, *[.5] * (CARS - 1)],
        'CarIdxLastLapTime': [last, *others],
        'CarIdxBestLapTime': [last, *others],
        'CarIdxEstTime': [part * lap_time] * CARS,
    }
