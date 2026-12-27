# How it works

The details behind [Telemetry 2.0](../README.md), for those who want to check a
number or work on the code.

- [The pages in detail](#the-pages-in-detail)
- [Recording](#recording)
- [How the numbers are worked out](#how-the-numbers-are-worked-out)
- [Command line](#command-line)
- [Project layout](#project-layout)
- [Data flow](#data-flow)
- [Limits](#limits)

## The pages in detail

### Live

- **Start page.** As long as iRacing is not running: your last drive with its best lap, and the ones before it, one click away from the analysis.
- **Personal best.** Your all-time fastest lap at the current track and when you set it, scanned across every past session in `race_logs/`.
- **Sector tiles.** The best time of each of the 3 main sectors. The one you just finished shows its time and the delta to your session best: green, red, or purple for a new best.
- **Best-lap panel.** Large best/last/delta display, with an orange edge in Qualifying sessions.
- **Timing panel.** Car ahead + you + car behind, with gaps, per-lap delta, sector times, and "will catch / will be caught in ~N laps" projections.
- **Track map.** Live positions of all cars, your own in orange.
- **Car-status panel.** RPM, oil temp, water temp and voltage, which turn yellow and red when they leave the safe range.
- **Readable from a distance.** The writing grows with the window.
- **One recording per session.** Practice, qualifying and race get a folder each, and so does every change of server, track or car. The plots and summaries of the one before are made while the next one is already being recorded.
- **Auto-finalize.** 5 s after iRacing disconnects, if you completed ≥ 1 lap, the recording is finished. When iRacing comes back, the app goes on by itself.

### Analyse

- **Session list.** Every iRacing recording (`.ibt`) with a search and filters for setup, session and result, or your own recordings from `race_logs/` grouped by track.
- **Report.** Above the charts, in plain sentences: the three corners that cost the most time, with the seconds per lap and what was different in your fastest pass (braking point, minimum speed, back on full throttle), what the straights cost, and how alike your laps were. A click on a corner zooms the lap overlay to it. The arrow on the right folds the report away. It takes three laps at speed, see [below](#the-report).
- **Lap overlay.** Interactive matplotlib plot of Speed / Gas / Brake / Gear / Steering / Delta-to-Best across track position. Click a lap's legend entry to toggle it. Delta-to-Best is the real time delta in seconds, read from the sim's lap clock. Laps without a valid lap time (outlap, aborted lap) start unticked.
- **Corner zoom.** The mouse wheel zooms, dragging selects a range, and the *Zoom* list jumps straight to any braking zone of the best lap (◀ / ▶ step through them). Every graph's y-axis re-fits to the visible section, so a single corner fills the plot. Right-drag pans, double-click shows the whole lap again.
- **Mini-sector heatmap.** 21 sectors × N laps, coloured by delta to sector-best. 3 main-sector dividers drawn. Title shows theoretical best time.
- **Brake / throttle / steering variance.** Three per-corner bar charts: hard-braking zones (heavy brake application), throttle-release points (where you lift), and steering turn-in points (derived from `|SteeringWheelAngle| > 11°` — catches every corner, including flat-out sweepers where you don't brake). Each chart shows mean position + standard deviation + lap count across the session, so you can spot which corners you're inconsistent at.
- **Lap-time progression.** Scatter + line of lap number → lap time, with skipped laps (out/in/start/finish) marked with grey Xs, theoretical best as a dashed line.
- **CSV export.** Dump the 21 theoretical-best sectors + donor laps + delta to best actual lap as a CSV for external analysis.

### Vergleich

- **Two-session overlay.** Pick any two `race_logs/` folders and overlay their fastest (or any) laps. Session A is blue, Session B is orange.
- **Six channels.** Speed, Gas, Brake, Gear, Steering, SteeringWheelTorque, all on a shared track-position x-axis.
- **Delta panel.** Cumulative `B − A` time across the lap, filled green where B was faster and red where A was faster. Shows you exactly which corners decide the gap.
- **Sector-delta table.** The lap and its 3 main sectors, then the 21 mini-sectors, with the delta color-coded by who was faster.
- **Auto best-lap picking.** Each session defaults to its own best lap (by sum-of-sectors); both are overridable via per-side dropdowns.
- **Same-track guardrail.** Cross-track comparisons are blocked (LapDistPct geometry is track-specific). Cross-car comparisons are allowed but flagged with a soft warning.

### Splitzeiten

- **Five levels** by iRating before the race: Anfänger (below 1300), Average, Fortgeschritten (from 2400), Elite (from 3600) and Alien (from 5200), for every class, track and layout found in your downloaded race results.
- **Qualifying, best race lap and race pace** for the typical driver of a level (median) and for the top five of a split. Race pace is the median of a driver's clean laps.
- **Your own times beside them**, for every combination you have driven: your best lap, your usual qualifying lap and your usual race pace, the level they reach and the gap to the next one. They come from iRacing's own recordings (`.ibt`) and are worked out the same way: one time per session, then the median. Laps with an incident do not count.
- **How you got there**, once you have driven a combination on three days: a point per day, the typical times of the five levels as quiet lines behind them, and a sentence on what has changed since the first day. A day takes three dry laps, a qualifying session just one. On days without qualifying or a race your training counts, drawn as a hollow point. Every season has a field of its own, and the temperature of the track stands below each day, because a hot track makes everyone slower.
- **Seasons stay apart**, because the same track is often more than a second slower in the heat. Wet races are left out, also those where the results mention no rain.
- **Data.** `eventresults/eventresult-<id>.json` and `eventresults/laps/lapchart-<id>.json` as iRacing's data API returns them. New files are read while the tab is open. The folder stays on your machine, it holds other drivers' names.

## Recording

- **All-channel recording** (`channels/`): every variable in the sim's live memory at the full 60 Hz, including the per-car arrays of all opponents and the 360 Hz steering torque. Compressed, lossless, one file per minute. The Aufzeichnungen tab reads it like an IBT file.
- **Detailed CSV** (`telemetry_detailed.csv`): 61 channels at 60 Hz for the Analyse and Vergleich pages: speed, throttle, brake, gear, RPM, steering angle + torque, position, class position, current / last / best lap times, gaps ahead / behind, incidents, fuel level & usage, lateral / longitudinal acceleration, yaw / pitch / roll, velocity XYZ, oil temp & pressure, water temp, voltage, session flags, pit status, delta-to-best-lap.
- **Lap summary CSV** (`lap_summary.csv`): per-lap aggregated stats under the sim's own lap number: lap time, place and places gained, fuel used, avg / max speed, gear shifts. `LapsDone` counts the laps that are really driven: in a race those up to the finish, else from line to line.
- **session_meta.json.** Track key, car name, session type, start time, official sector boundaries, car setup and the car / weekend data of the session header. No driver names or IDs. Written once at session start so post-session tools can reload the track layout without an iRacing connection.
- **Race engineer** (`engineer_calls.jsonl`): in a race on a road course, every call and every silent forecast, and what became of it.
- **Continuous lap numbering** (`Lap` of the detailed CSV): handles iRacing's lap-counter resets in Practice mode; `SimLap` beside it is the sim's own number.

## How the numbers are worked out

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

### The report

`telemetry/race_report.py` works on the laps that passed the filters below and
are not more than 7 % slower than the fastest of them. Each lap becomes a row of
metres: the length of the track is speed added up over time, the clock is the
sim's own lap clock.

- **A corner** is where at least half of the laps are off full throttle, braking
  or not. Full throttle starts at 95 % and ends below 90 %. Lifts and full
  throttle of less than half a second do not count. It is timed from where a
  quarter of the laps have lifted to 100 m behind the place where three quarters
  are back on full throttle, or to the next corner: a pass that spoils the exit
  pays for it there.
- **Its cost** is the median time of all laps minus the fastest pass. With the
  mean, one lap in traffic or with a mistake would move it.
- **What was different** compares the fastest pass with the median of the others.
  Less than 5 m or 1 km/h is the same. Where most laps brake twice, the harder
  braking counts. If nothing of this speaks for the fastest pass, the sentence
  says whether it won the time on the way in or on the way out.
- **Straights** are added up and told apart. The fastest lap there often just had
  a slipstream.
- **Consistency** is the median distance from the median lap, and of the braking
  points from the median one in the corner where they vary the most.

Corners have the numbers of the braking zones in the chart, those of the best
lap. One without a braking zone is called by its place on the lap.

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

- **Brake.** Rising-edge above 3 % (low enough to catch trail-brake and
  rotation brushes, not just heavy straight-line braking).
- **Throttle.** Falling-edge below 90 % (captures every lift, light and
  heavy).
- **Steering.** Rising-edge above 0.2 rad (~11°), direction-agnostic. This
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

## Command line

`python app.py` starts the app, `python app.py --offline` the same without the
live part.

**Analyze an older session again.** Makes all its charts anew and prints the
theoretical best. `--include-all` turns the filters for outlaps, inlaps, start
and finish off, `--no-viewer` only writes the pictures.

```bash
python -m telemetry.lap_analysis race_logs/<session_folder>
```

**Track layouts from iRacing's own recordings**, by GPS:

```bash
python -m telemetry.track_map <file.ibt> ...
```

**Pit lanes.** `engineer/data/pit_lanes.json` says for every track that has been
seen where pit road begins and ends and what a stop costs there. This makes it
anew from the recordings and the downloaded race results. What the app learns
from the cars on a track that is not in there goes into `race_logs/pit_lanes.json`.

```bash
python -m engineer.replay.pit_lanes <folder of .ibt files> race_logs eventresults
```

**What the race engineer would have said** in a recorded race, and whether his
forecasts came true:

```bash
python -m engineer.replay.calls race_logs/<session_folder>
```

**A voice of your own for the race engineer.** Without anything behind it the
command prints the 24 sentences and the numbers that have to be read aloud. One
recording of all of them, from a phone for example, becomes a voice that the
Strategie page offers beside those of Windows. Single pieces can be recorded
again. The folder `voices/` stays out of git.

```bash
python -m gui.cut_voice
python -m gui.cut_voice <recording> <name>
python -m gui.cut_voice <recording> <name> "Satz 07" "Auto 17"
```

**Without a window.** `python main.py` is the old terminal view. It records and
finishes a session like the app, but has no analysis.

## Project layout

```
app.py                     PySide6 GUI entry point
Telemetry.pyw              The same without a console window
start_telemetry.bat        Double-click launcher, installs missing packages
start_data_center.bat      The same without the live part
main.py                    Terminal CLI entry point (legacy)
config.py                  Tunables: tick rates, thresholds, UI sizes
stufenzeiten.py            Lap times by driver level from downloaded race results, also as CLI

gui/
  live_tab.py              Live tab: map + timing + sectors + car status
  standby.py               Start page: the last drives, while iRacing is not running
  strategy_tab.py          Strategie tab: pit window, gaps and fuel during a race
  voice.py                 The race engineer: his voice, the last call and the record
  own_voice.py             His calls put together from recorded sentences and numbers
  cut_voice.py             Cuts a recording into those pieces, on the command line
  analyze_tab.py           Analyse tab: session list + report + 4 plot sub-tabs + CSV export
  report_panel.py          The report above the charts of the Analyse tab
  compare_tab.py           Vergleich tab: two-session overlay + sector delta table
  drive_reader.py          Has a drive read for the Analyse and Vergleich tabs, see telemetry/drive.py
  splits_tab.py            Splitzeiten tab: lap times of five driver levels and your own
  garage_tab.py            Aufzeichnungen tab: every recording and setup, searchable
  compare_plot_widget.py   Blue/orange two-lap overlay with cumulative delta panel
  worker.py                QThread worker that drives iRacing + emits snapshots
  timing_panel.py          Ahead / you / behind gap display
  qualifying_panel.py      Large best-lap display (emphasised in quali)
  map_widget.py            Track map canvas
  car_status_panel.py      RPM / oil / water / voltage with thresholds
  lap_plot_widget.py       Interactive overlay plot with corner zoom (inside the Analyse tab)
  log_browser_model.py     Tree model for race_logs/ browsing
  style.py                 Fonts, icons, controls and the navigation
  chart_style.py           Captions, buttons and the canvas shared by the charts
  track_outline.py         The shape of a track, drawn from track_db/

telemetry/
  theme.py                 Every colour by its meaning, and the style of all charts
  names.py                 Readable names for the sim's keys of cars and tracks
  own_times.py             Your best lap, usual qualifying and race pace per car and track, also day by day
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
  race_report.py           The corners that cost the most time, and why, in sentences
  drive.py                 One drive read and worked out for the Analyse or Vergleich tab, in a process of its own
  session_meta.py          session_meta.json read/write
  session_history.py       Cross-session PB scanner
  session_compare.py       What the Vergleich tab shows of a session: curves, clock and sectors of each lap
  timing.py                SectorTracker + CatchCalculator + TimingMonitor
  session.py               SessionMonitor (track info, weather)
  track_map.py             Live track-layout recorder
  track_db.py              Saved track layouts (JSON) + sector splits
  pit_window.py            Fuel / pit window estimator
  tires.py                 Tire data wrapper (where iRacing exposes it)

engineer/
  strategy/                Fuel forecast, stops, traffic, what the Strategie page shows and the engineer says
  replay/                  Runs recorded races through the strategy
  data/, aero/             Tables from recordings, aero map

display/                   Legacy CLI-only display (Rich terminal + Tk map window)

tests/                     Run without iRacing: python -m pytest

track_db/                  Per-track layout JSON (checked in; small and reusable)
race_logs/                 (gitignored) Per-session output folders
voices/                    (gitignored) Recorded voices of the race engineer
```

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

on choosing a drive in the Analyse tab, in a process of its own (telemetry.drive):
  └─► telemetry_detailed.csv or the .ibt file, read once ──► Drive (laps, curves, sectors, report)
        └─► AnalyzeTab ──► the charts, built and drawn in helpings of 8 ms

on choosing a drive on one side of the Vergleich tab, in a process of its own (telemetry.drive):
  └─► telemetry_detailed.csv, read once ──► CompareSession (curves, clocks, sectors)
        └─► CompareTab ──► table and chart, as soon as both sides are there
```

### Why nothing may stop the window

The 60 Hz reader lives in the same process as the window, and Python lets only
one of them work at a time. Whatever takes longer than about 50 ms therefore
goes into a process of its own: importing recordings, the pictures of a finished
session, and reading a drive for the Analyse or Vergleich tab, which takes 1 to 3
seconds.
Drawing cannot leave the window's process. The canvas in `gui/chart_style.py`
splits it: a chart is a generator that builds itself in parts, the canvas draws
one element after the other, and after every 8 ms the window gets its turn. Until
a picture is complete the old one stays, and a chart nobody sees is not drawn.
Two things cannot be split: matplotlib working out the margins, 20 to 25 ms, and
Python looking through its objects for memory to clear away. Everything that is
there at the start is left out of that, see `main()` in `app.py`: it takes about
20 ms instead of 45, at most 50.

## Limits

- **Disk space.** One hour of driving takes roughly 110 MB of CSV plus
  70 MB of channel files, more with a full grid.
- **Tire data is limited.** Carcass temperature and wear only update in the
  pit box. Pressure and surface temperature are recorded as the sim
  publishes them, which in live memory may be less than in an IBT file.
- **First lap required.** On a track without a layout in `track_db/` the
  map appears after the first full lap outside the pit lane.
- **iRacing clock quirks.** iRacing occasionally tags a few ticks past
  S/F with the old lap number. `mini_sectors.py` detects this via a
  `LapTime` consistency check and rejects those laps from theoretical-best
  math.
- **Hard-kill shutdown.** Closing the terminal window with the X button
  on Windows does NOT reliably trigger Python's `finally` blocks. The
  QThread's graceful shutdown handles the "iRacing closed" case; the
  "close terminal mid-session" case may skip finalization and lose up to
  the last minute of the all-channel recording.
