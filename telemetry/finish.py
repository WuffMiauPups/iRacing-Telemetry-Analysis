"""Summary and images of a finished recording, made in a process of their own.

They take seconds, and drawing in the app's own process cost the tick reader
some of its ticks.

    python -m telemetry.finish <folder> <track> <session type>

with the rows of its laps as JSON on stdin.
"""

import json
import os
import subprocess
import sys


def finish(session_dir, laps, track_name, session_type):
    """Make them and wait until they are there; without a lap there are none.

    `laps` are the rows of DataLogger.get_lap_data(), which hold more than the
    file does. What the process prints goes where this one prints; the app runs
    without a console, so no window opens.
    """
    if not laps:
        return
    subprocess.run(
        [sys.executable, '-u', '-m', 'telemetry.finish', os.path.abspath(session_dir), track_name, session_type],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), check=True,
        input=json.dumps(laps).encode(), stdout=sys.stdout, stderr=sys.stderr,
        env={**os.environ, 'PYTHONIOENCODING': 'utf-8'},
        creationflags=subprocess.BELOW_NORMAL_PRIORITY_CLASS)


def main(session_dir, track_name, session_type):
    from telemetry.lap_analysis import generate_lap_analysis
    from telemetry.session_summary import generate_session_summary
    generate_session_summary(session_dir, json.load(sys.stdin), track_name=track_name, session_type=session_type)
    generate_lap_analysis(session_dir)


if __name__ == '__main__':
    main(*sys.argv[1:])
