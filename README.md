# iRacing Telemetry Analysis

Real-time telemetry acquisition, live track visualization, and full
post-session analysis (Motec-style) for [iRacing](https://www.iracing.com/),
built on PySide6.

![Python](https://img.shields.io/badge/Python-3.10+-blue?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D6?logo=windows)

Records every channel the sim publishes at 60 Hz, maps the track on your first lap, and produces a
mini-sector heatmap, theoretical best lap, brake / throttle / steering
variance per corner, and lap overlays when the session ends. The live tab
shows the track, opponents, current-session sector deltas, car status, and
your all-time personal best at the current track. The analyze tab lets you
browse every session you've ever logged and zoom into single corners, the
compare tab puts two sessions side by side, and the Splitzeiten tab shows how
your times stand against five driver levels.

![Live tab](docs/screenshots/live-tab.png)
*Made-up race.*

---

## Features

### Live tab (driving)

- **Start page** as long as iRacing is not running: your last drive with its best lap, and the ones before it, one click away from the analysis.
- **Personal best** your all-time fastest lap at the current track and when you set it, scanned across every past session in `race_logs/`.
- **Sector tiles** the best time of each of the 3 main sectors. The one you just finished shows its time and the delta to your session best: green, red, or purple for a new best.
- **Best-lap panel** large best/last/delta display, with an orange edge in Qualifying sessions.
- **Timing panel** car ahead + you + car behind, with gaps, per-lap delta, sector times, and "will catch / will be caught in ~N laps" projections.
- **Track map** live positions of all cars, your own in orange.
- **Car-status panel** RPM, oil temp, water temp and voltage, which turn yellow and red when they leave the safe range.
- **Readable from a distance** the writing grows with the window.
- **One recording per session** practice, qualifying and race get a folder each, and so does every change of server, track or car. The plots and summaries of the one before are made while the next one is already being recorded.
- **Auto-finalize** 5 s after iRacing disconnects, if you completed ≥ 1 lap, the recording is finished. When iRacing comes back, the app goes on by itself.

### Analyze tab, "Analyse" (post-session)

- **Session list** every iRacing recording (`.ibt`) with a search and filters for setup, session and result, or your own recordings from `race_logs/` grouped by track.
- **Lap overlay** interactive matplotlib plot of Speed / Gas / Brake / Gear / Steering / Delta-to-Best across track position. Click a lap's legend entry to toggle it. Delta-to-Best is the real time delta in seconds, read from the sim's lap clock. Laps without a valid lap time (outlap, aborted lap) start unticked.
- **Corner zoom** the mouse wheel zooms, dragging selects a range, and the *Zoom* list jumps straight to any braking zone of the best lap (◀ / ▶ step through them). Every graph's y-axis re-fits to the visible section, so a single corner fills the plot. Right-drag pans, double-click shows the whole lap again.
- **Mini-sector heatmap** 21 sectors × N laps, coloured by delta to sector-best. 3 main-sector dividers drawn. Title shows theoretical best time.
- **Brake / throttle / steering variance** three per-corner bar charts: hard-braking zones (heavy brake application), throttle-release points (where you lift), and steering turn-in points (derived from `|SteeringWheelAngle| > 11°` — catches every corner, including flat-out sweepers where you don't brake). Each chart shows mean position + standard deviation + lap count across the session, so you can spot which corners you're inconsistent at.
- **Lap-time progression** scatter + line of lap number → lap time, with skipped laps (out/in/start/finish) marked with grey Xs, theoretical best as a dashed line.
- **CSV export** dump the 21 theoretical-best sectors + donor laps + delta to best actual lap as a CSV for external analysis.

![Analyze tab — lap overlay](docs/screenshots/analyze-tab.png)
![Mini-sector heatmap](docs/screenshots/mini-sectors.png)
![Lap-time progression](docs/screenshots/lap-times.png)

### Compare tab, "Vergleich" (two sessions side by side)

- **Two-session overlay** pick any two `race_logs/` folders and overlay their fastest (or any) laps. Session A is blue, Session B is orange.
- **Six channels** Speed, Gas, Brake, Gear, Steering, SteeringWheelTorque, all on a shared track-position x-axis.
- **Delta panel** cumulative `B − A` time across the lap, filled green where B was faster and red where A was faster. Shows you exactly which corners decide the gap.
- **Sector-delta table** the lap and its 3 main sectors, then the 21 mini-sectors, with the delta color-coded by who was faster.
- **Auto best-lap picking** each session defaults to its own best lap (by sum-of-sectors); both are overridable via per-side dropdowns.
- **Same-track guardrail** cross-track comparisons are blocked (LapDistPct geometry is track-specific). Cross-car comparisons are allowed but flagged with a soft warning.

### Splitzeiten tab (lap times by driver level)

- **Five levels** by iRating before the race: Anfänger (below 1300), Average, Fortgeschritten (from 2400), Elite (from 3600) and Alien (from 5200), for every class, track and layout found in your downloaded race results.
- **Qualifying, best race lap and race pace** for the typical driver of a level (median) and for the top five of a split. Race pace is the median of a driver's clean laps.
- **Your own times beside them** for every combination you have driven: your best lap, your usual qualifying lap and your usual race pace, the level they reach and the gap to the next one. They come from iRacing's own recordings (`.ibt`) and are worked out the same way: one time per session, then the median. Laps with an incident do not count.
- **Seasons stay apart** because the same track is often more than a second slower in the heat. Wet races are left out, also those where the results mention no rain.
- **Data** `eventresults/eventresult-<id>.json` and `eventresults/laps/lapchart-<id>.json` as iRacing's data API returns them. New files are read while the tab is open. The folder stays on your machine, it holds other drivers' names.

![Splitzeiten tab](docs/screenshots/splits-tab.png)
*The orange times are made up.*

### Data logging (always on)

- **All-channel recording** (`channels/`) every variable in the sim's live memory at the full 60 Hz, including the per-car arrays of all opponents and the 360 Hz steering torque. Compressed, lossless, one file per minute. The Aufzeichnungen tab reads it like an IBT file.
- **Detailed CSV** (`telemetry_detailed.csv`) 61 channels at 60 Hz for the Analyze and Compare tabs: speed, throttle, brake, gear, RPM, steering angle + torque, position, class position, current / last / best lap times, gaps ahead / behind, incidents, fuel level & usage, lateral / longitudinal acceleration, yaw / pitch / roll, velocity XYZ, oil temp & pressure, water temp, voltage, session flags, pit status, delta-to-best-lap.
- **Lap summary CSV** (`lap_summary.csv`) per-lap aggregated stats under the sim's own lap number: lap time, place and places gained, fuel used, avg / max speed, gear shifts. `LapsDone` counts the laps that are really driven: in a race those up to the finish, else from line to line.
- **session_meta.json** track key, car name, session type, start time, official sector boundaries, car setup and the car / weekend data of the session header. No driver names or IDs. Written once at session start so post-session tools can reload the track layout without an iRacing connection.
- **Continuous lap numbering** (`Lap` of the detailed CSV) handles iRacing's lap-counter resets in Practice mode; `SimLap` beside it is the sim's own number.

---

## How the analysis actually works

### Lap times

iRacing publishes a lap's time up to ~2 s after the car has crossed the
line, and the place up to ~4 s after. The logger holds each lap's
`lap_summary.csv` row back for 5 s, so both land on the lap they belong to.

For analysis, lap times are read from the tick data
(`lap_data.get_lap_times`) and cross-checked against the lap clock
(`LapCurrentLapTime` at the line, which agrees with the official time to
about 20 ms). That also repairs sessions recorded before this was fixed:
their `lap_summary.csv` has every time one row late and the last lap's
time missing.

### Live sector times

A sector boundary is almost never hit exactly on a sample (the live
display updates at 10 Hz), so the
crossing time is linearly interpolated between the two samples either side
of it, on the sim's session clock. Replayed against recorded sessions the
three sectors add up to the official lap time within a few milliseconds.
A sector only counts if its start was seen, so the lap you join half-way
round never produces a sector time or a bogus session best.

### Mini-sectors and theoretical best

Each lap is split into 21 equal-width mini-sectors on `LapDistPct ∈ [0, 1]`,
organised as 3 main sectors × 7 mini-sectors. Sector times are interpolated
between ticks using `LapCurrentLapTime`, anchored at (pct=0, t=0) and
(pct=1, t=LapTime). Laps are rejected from the theoretical best if any of
these integrity checks fail:

- No official time: the sim did not score the lap.
- Coverage < 90 % of the track (partial laps).
- First recorded pct > 5 % or last pct < 99 % (S/F-crossing data gap).
- `|last_LCLT − LapTime| > 0.5 s` (iRacing clock desync).

Theoretical best = sum of the fastest time recorded in each of the 21
sectors across all accepted laps.

### Lap filtering

`telemetry/lap_data.py:filter_laps` drops:

- Any lap with `OnPitRoad == True` at any tick (outlap / inlap / pit).
- **Races**, also one that follows in the same recording: laps before the
  start, the first lap of the race (rolling-start artifacts), and laps that
  span or start after the checkered flag. The start lights and the checkered
  flag are taken from `SessionFlags`.
- **Practice / Qualifying**: just the first lap (flags unreliable).

### Brake / throttle / steering variance

Three parallel detectors:

- **Brake** — rising-edge above 3 % (low enough to catch trail-brake and
  rotation brushes, not just heavy straight-line braking).
- **Throttle** — falling-edge below 90 % (captures every lift, light and
  heavy).
- **Steering** — rising-edge above 0.2 rad (~11°), direction-agnostic. This
  is the one that maps to the track's total corner count, including flat-out sweepers where you never touch the
  brake.

Events from all laps are clustered by track-position proximity
(ε = 1.5 % ≈ 68 m) — each cluster ≈ one corner. The chart reports per-corner
min / max / mean / standard deviation across the laps in the session.

### Catch calculator (live)

Uses an **Exponential Moving Average** blended with live gap trend:

```
Pace_n = alpha * LapTime_n + (1 - alpha) * Pace_(n-1)    where alpha = 0.4
```

- Outlier filter: laps > 7 % slower than current EMA are discarded before
  updating (off-tracks, incidents). Three discards in a row count as a
  real pace change (rain, damage, tyres) and re-seed the estimate.
- Gap: lap-progress difference × filtered pace, blended with iRacing's
  `CarIdxEstTime`. The EstTime difference is unwrapped by whole laps so
  the gap stays continuous while only one of the two cars has crossed
  the start/finish line.
- Blended prediction: 60 % EMA pace delta + 40 % live gap trend
  (least-squares slope over the last 30 s, refitted once without
  outliers).
- Predicts catch time in both laps and seconds, displayed next to the
  ahead / behind entries in the Timing panel.

### Track mapping

Integrates car velocity in world coordinates to build the track shape:

```
course = yaw_north - atan2(velocity_y, velocity_x)
x += speed * sin(course) * dt
z += speed * cos(course) * dt
```

- Complete after **one full lap** outside the pit lane that ends where it
  began. The pit lane, a spin, more than half a second of lost ticks or a
  jump begin the lap again.
- Layouts saved to `track_db/` as JSON for instant loading on future
  sessions. One that lacks part of the lap is mapped again.
- `python -m telemetry.track_map <.ibt file> ...` makes the layouts from
  iRacing's own recordings, by GPS.
- Binary search + linear interpolation maps any car's `LapDistPct` to
  (x, y) screen coordinates.

---

## Installation

### Prerequisites

- **Windows** (iRacing is Windows-only)
- **Python 3.10+**
- **iRacing** installed

### Setup

```bash
git clone https://github.com/WuffMiauPups/iRacing-Telemetry-Analysis.git
cd iRacing-Telemetry-Analysis
pip install -r requirements.txt
```

### Dependencies

| Package | Version | Purpose |
|---|---|---|
| [pyirsdk](https://github.com/kutu/pyirsdk) | ≥ 1.3.0 | iRacing shared-memory SDK |
| [PySide6](https://doc.qt.io/qtforpython-6/) | ≥ 6.7 | GUI framework |
| [matplotlib](https://matplotlib.org/) | ≥ 3.7.0 | All plots, embedded in Qt and as PNGs |
| [numpy](https://numpy.org/) | ≥ 1.24.0 | Array operations, interpolation |
| [rich](https://github.com/Textualize/rich) | ≥ 13.0.0 | Terminal UI for the legacy CLI |

---

## Usage

### GUI (recommended)

```bash
python app.py
```

On Windows you can also double-click `start_telemetry.bat`: it installs
missing packages on the first run and starts the GUI.

Start iRacing first. The Live tab populates within a second of going
on-track. Leave the app running for as long as you drive: a recording is
finished when the next session begins, or 5 seconds after iRacing closes.
Each session's folder will contain:

- `channels/` — every live channel at 60 Hz (compressed)
- `telemetry_detailed.csv` — 60 Hz tick data for the analysis tabs
- `lap_summary.csv` — one row per completed lap
- `session_meta.json` — track, car, session type, start time
- `session_summary.txt` — human-readable summary
- `position_graph.png`, `lap_analysis.png`, `lap_delta_analysis.png`,
  `mini_sectors.png`, `brake_throttle_variance.png` — analysis plots

### CLI (legacy)

```bash
python main.py
```

Terminal-only, no interactive analyze UI. Still auto-finalizes on
disconnect. Ctrl+C also works. *Real Application in the Making* 

### Re-analyze an older session

```bash
python -m telemetry.lap_analysis race_logs/<session_folder>
```

Regenerates all PNGs + prints the theoretical best to stdout. Accepts
`--include-all` to disable the outlap / inlap / start / finish filters,
and `--no-viewer` if you only want the PNGs.

---

## Project layout

```
app.py                     PySide6 GUI entry point
start_telemetry.bat        Double-click launcher for the GUI (Windows)
main.py                    Terminal CLI entry point (legacy)
config.py                  Tunables: tick rates, thresholds, UI sizes
stufenzeiten.py            Lap times by driver level from downloaded race results, also as CLI

gui/
  live_tab.py              Live tab: map + timing + sectors + car status
  standby.py               Start page: the last drives, while iRacing is not running
  strategy_tab.py          Strategie tab: pit window, gaps and fuel during a race
  analyze_tab.py           Analyze tab: session tree + 4 plot sub-tabs + CSV export
  compare_tab.py           Compare tab: two-session overlay + sector delta table
  splits_tab.py            Splitzeiten tab: lap times of five driver levels and your own
  garage_tab.py            Aufzeichnungen tab: every recording and setup, searchable
  compare_plot_widget.py   Blue/orange two-lap overlay with cumulative delta panel
  worker.py                QThread worker that drives iRacing + emits snapshots
  timing_panel.py          Ahead / you / behind gap display
  qualifying_panel.py      Large best-lap display (emphasised in quali)
  map_widget.py            Track map canvas
  car_status_panel.py      RPM / oil / water / voltage with thresholds
  lap_plot_widget.py       Interactive overlay plot with corner zoom (inside analyze tab)
  log_browser_model.py     Tree model for race_logs/ browsing
  style.py                 Fonts, icons, controls and the navigation
  chart_style.py           Buttons and time axis shared by the charts
  track_outline.py         The shape of a track, drawn from track_db/

telemetry/
  theme.py                 Every colour by its meaning, and the style of all charts
  names.py                 Readable names for the sim's keys of cars and tracks
  own_times.py             Your best lap, usual qualifying and race pace per car and track
  connection.py            Shared-memory interface, non-blocking check_connection
  tick_source.py           Gap-free 60 Hz reader for the shared memory
  recorder.py              Feeds each tick to CSV, archive and track mapper
  channel_archive.py       Compressed recording of every channel + reader
  channels.py / .json      Catalogue of all 334 channels found in IBT files
  lap_stats.py             Per-lap figures from tyres, brakes, dampers, engine, ...
  data_logger.py           60 Hz CSV writers + per-lap aggregation
  lap_analysis.py          Post-session PNG generation + CLI re-analysis
  lap_data.py              Pure data helpers shared by GUI + PNG paths, lap times from ticks
  mini_sectors.py          21-sector interpolation + theoretical-best math
  variance_analysis.py     Brake / throttle / steering event clustering
  session_meta.py          session_meta.json read/write
  session_history.py       Cross-session PB scanner
  session_compare.py       Pure data layer for the Compare tab
  timing.py                SectorTracker + CatchCalculator + TimingMonitor
  session.py               SessionMonitor (track info, weather)
  track_map.py             Live track-layout recorder
  track_db.py              Saved track layouts (JSON) + sector splits
  pit_window.py            Fuel / pit window estimator
  tires.py                 Tire data wrapper (where iRacing exposes it)

display/                   Legacy CLI-only display (Rich terminal + Tk map window)

tests/
  test_lap_data.py         Pure-function tests for the data layer
  test_log_browser_model.py
  test_pure_functions.py
  test_session_compare.py  Pure-function tests for the Compare data layer
  test_timing_math.py      Sector times, gaps, pace filter, lap times, logger
  test_recording.py        Shared memory -> recording -> catalogue (fake sim)
  test_lap_plot_zoom.py    Overlay zoom (PySide6, offscreen)

track_db/                  Per-track layout JSON (checked in; small and reusable)
race_logs/                 (gitignored) Per-session output folders
```

---

## Data flow

```
iRacing (shared memory)
  └─► TickReader (thread, copies every 60 Hz tick into a queue)
        └─► TelemetryWorker (QThread, empties the queue 10 times per second)
              ├─► ChannelRecorder ─► race_logs/<session>/channels/*.npz
              ├─► DataLogger  ──► race_logs/<session>/telemetry_detailed.csv
              │                   race_logs/<session>/lap_summary.csv
              │                   race_logs/<session>/session_meta.json
              ├─► TrackMapper ──► track_db/<track>.json
              ├─► TimingMonitor (sectors, gaps, catch-time)
              └─► snapshot signal ──► LiveTab.on_snapshot
                                       ├─► TimingPanel
                                       ├─► QualifyingPanel
                                       ├─► MapWidget
                                       ├─► CarStatusPanel
                                       └─► sector-delta + PB labels

on session end (next session / iRacing closes / worker.stop), in a process of its own (telemetry.finish):
  └─► generate_session_summary  ──► session_summary.txt, position_graph.png
  └─► generate_lap_analysis     ──► lap_analysis.png, lap_delta_analysis.png,
                                     mini_sectors.png, brake_throttle_variance.png
```

---

## Language

German.

---

## Limitations / known issues

- **Disk space** — one hour of driving takes roughly 110 MB of CSV plus
  70 MB of channel files, more with a full grid.
- **Tire data is limited** — carcass temperature and wear only update in the
  pit box. Pressure and surface temperature are recorded as the sim
  publishes them, which in live memory may be less than in an IBT file.
- **Formula-car focus** — ABS / traction control indicators are
  intentionally not logged (the target car is a Formula without driver
  aids).
- **First lap required** — on a track without a layout in `track_db/` the
  map appears after the first full lap outside the pit lane.
- **iRacing clock quirks** — iRacing occasionally tags a few ticks past
  S/F with the old lap number. `mini_sectors.py` detects this via a
  `LapTime` consistency check and rejects those laps from theoretical-best
  math.
- **Hard-kill shutdown** — closing the terminal window with the X button
  on Windows does NOT reliably trigger Python's `finally` blocks. The
  QThread's graceful shutdown handles the "iRacing closed" case; the
  "close terminal mid-session" case may skip finalization and lose up to
  the last minute of the all-channel recording.

---

## Future ideas

- Voice-powered race engineer (TTS / STT with a local LLM).
- Multi-driver comparison by loading two session folders side-by-side.
- Fuel-strategy calculator with pit-window predictions.
- Live car-status panel enhancements (G-force dot, throttle/brake bar).
- And other stuff yet to Adjust/Implement

---

*Built with [pyirsdk](https://github.com/kutu/pyirsdk),
[PySide6](https://doc.qt.io/qtforpython-6/),
[matplotlib](https://matplotlib.org/), and
[Rich](https://github.com/Textualize/rich).*
