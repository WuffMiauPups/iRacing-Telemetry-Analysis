"""Catalogue of every channel found in the sim's disk recordings.

`channels.json` holds names, units and the sim's own descriptions, nothing
from the recordings themselves. After a sim update or a new car, refresh it:

    python -m telemetry.channels [telemetry folder]
"""

import json
import re
import struct
import sys
from pathlib import Path

from telemetry.tick_source import Layout

FILE = Path(__file__).with_name('channels.json')

# First match wins.
_GROUPS = [(re.compile(pattern), group) for pattern, group in (
    (r'^CarIdx', 'Alle Autos'),
    (r'^(Gap(Ahead|Behind)|CarDist|CarLeftRight)', 'Abstände'),
    (r'^dp|^Pit(?!ch)|^Player.*(PitSv|TowTime)|FastRepair|Tires?(Sets?)?(Available|Used)$|TireSet',
     'Box und Reifensätze'),
    (r'^(dc|DRS|P2P|PushToPass|Manual(No)?Boost)', 'Fahrerhilfen und Einstellungen'),
    (r'^(Energy|Power|Torque)', 'Hybrid'),
    (r'^(LF|RF|LR|RR)(wear|temp|pressure|coldPressure|odometer)|RumblePitch$|TireCompound$',
     'Reifen'),
    (r'brakeLinePress$|^BrakeABS', 'Bremsen'),
    (r'(shock(Defl|Vel)|rideHeight)$', 'Fahrwerk'),
    (r'^(LF|RF|LR|RR)speed$', 'Räder'),
    (r'^SteeringWheel(?!Angle)', 'Force Feedback'),
    (r'^(Throttle|Brake|Clutch|Handbrake|Gear|Shift|SteeringWheelAngle|PushToTalk|DriverMarker)',
     'Eingaben'),
    (r'(^|_)RPM$|^(Oil|Water|Fuel|Manifold|Voltage|Engine)', 'Motor und Sprit'),
    (r'^(Lat|Long|Vert)Accel|^Velocity|^(Yaw|Pitch|Roll)|^Speed$', 'Bewegung'),
    (r'^(Lat|Lon|Alt)$|^PlayerTrackSurface', 'Position'),
    (r'^(Air|TrackTemp|TrackWet|Wind|RelativeHumidity|Fog|Precip|Skies|Solar|Weather)', 'Wetter'),
    (r'^Lap', 'Runde und Delta'),
    (r'^(Cpu|Gpu|Mem|FrameRate|Chan)', 'Rechner und Netzwerk'),
    (r'^(Session|Pace|Player|IsOnTrack|OnPitRoad|EnterExitReset)', 'Session'),
)]


def group(name):
    return next((g for pattern, g in _GROUPS if pattern.search(name)), 'Sonstige')


def load():
    return json.loads(FILE.read_text(encoding='utf-8'))


def read_layout(path):
    """The channel table of one .ibt file, without touching its samples."""
    with Path(path).open('rb') as f:
        header = struct.unpack('<20i', f.read(80))
        count, offset, row_size = header[6], header[7], header[9]
        if header[0] != 2 or not 0 < count <= 4096:
            raise ValueError('Unbekanntes IBT-Format')
        f.seek(offset)
        return Layout(f.read(144 * count), row_size)


def collect(folder):
    """Union of all channels in a folder: (channels, files read, files skipped)."""
    found, read, skipped = {}, 0, 0
    for path in sorted(Path(folder).rglob('*.ibt')):
        try:
            found.update(read_layout(path).channels)
            read += 1
        except (ValueError, OSError, struct.error):
            skipped += 1
    return found, read, skipped


def main():
    default = Path.home() / 'Documents' / 'iRacing' / 'telemetry'
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else default
    found, read, skipped = collect(folder)
    known = load() if FILE.exists() else {}
    new = sorted(found.keys() - known.keys())
    merged = {**known, **found}
    lines = (f'{json.dumps(k)}: {json.dumps(merged[k], ensure_ascii=False)}'
             for k in sorted(merged))
    FILE.write_text('{\n' + ',\n'.join(lines) + '\n}\n', encoding='utf-8')
    print(f'{read} Dateien gelesen, {skipped} übersprungen, '
          f'{len(merged)} Kanäle, {len(new)} neu')
    if new and known:
        print('\n'.join(new))


if __name__ == '__main__':
    main()
