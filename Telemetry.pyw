"""Launch the desktop app without a console. BAT launchers remain available for setup."""
import ctypes
import os
from pathlib import Path
import sys
import traceback


def launch():
    folder = Path(__file__).resolve().parent
    os.chdir(folder)
    if sys.stderr is None or sys.stdout is None:
        logs = folder / "race_logs"
        logs.mkdir(exist_ok=True)
        stream = (logs/"desktop.log").open("a",encoding="utf-8",buffering=1)
        if sys.stderr is None:
            sys.stderr = stream
        if sys.stdout is None:
            sys.stdout = stream
    from app import main
    main()


if __name__=="__main__":
    try:
        launch()
    except Exception as exc:
        traceback.print_exc()
        ctypes.windll.user32.MessageBoxW(None,
            f"{exc}\n\nBei fehlenden Paketen bitte start_telemetry.bat ausführen.",
            "Telemetry · Start fehlgeschlagen",16)
