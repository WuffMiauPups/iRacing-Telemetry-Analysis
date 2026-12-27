<p align="center">
  <img src="docs/screenshots/banner.png" alt="Telemetry 2.0. Live timing, race strategy and lap analysis for iRacing.">
</p>

<p align="center">
  <a href="#while-you-drive"><b>While you drive</b></a> &nbsp;·&nbsp;
  <a href="#after-the-race"><b>After the race</b></a> &nbsp;·&nbsp;
  <a href="#how-fast-is-fast"><b>How fast is fast?</b></a> &nbsp;·&nbsp;
  <a href="#get-started"><b>Get started</b></a> &nbsp;·&nbsp;
  <a href="docs/how-it-works.md"><b>How it works</b></a>
</p>

Telemetry 2.0 runs beside iRacing. While you drive, it shows the cars around
you, your sectors and how far the fuel goes. When you are done, it shows where
on the lap the time went, how steady your braking points are, and how your pace
compares with other drivers, from beginner to alien.

It only reads from the sim. No account, no upload: your laps stay on your PC.

## While you drive

### Live

![The Live page during a race](docs/screenshots/live-tab.png)

- **The cars around you.** Gap, last lap, best lap and sectors of the car ahead
  and the one behind, who gains how much per lap, and in about how many laps
  you meet.
- **Fuel in a race.** How many laps the tank lasts, what is left at the finish,
  and when you have to stop for how many litres.
- **Sectors.** Each one the moment you finish it, against your best of the
  session.
- **Track map.** Every car on the track, you in orange. 54 layouts are included,
  any other is there after your first full lap.
- **Made for a second screen.** The numbers grow with the window.

### Strategy

![The strategy page with three possible stops](docs/screenshots/strategy-tab.png)

Stop now, next lap or the one after? For each choice the page shows the places
you may come out in, who will be ahead of you and behind you, and how much fuel
is left at the line. Below are the cars you may meet at the pit exit.

If the race needs a stop, a race engineer talks to you, in German: which car
holds you up and that you should stop after it, who has just gone into the pits,
the last lap your fuel lasts for, and whether you come out into a gap. He counts
in that the others have to stop as well, and promises a gap only with every car
in sight. A record shows afterwards what he said and what became of it. He
speaks with a voice of Windows, or with
[one you recorded yourself](docs/how-it-works.md#command-line).

This works on every road course. What a stop costs was measured on 18 tracks,
from recorded stops and the results of 409 official races. Everywhere else the
app starts with the time it takes to drive through the pits at the speed limit,
writes "ca." in front of it, and corrects it with every stop it sees in the race.
Where pit road begins and ends it learns from the first car that drives through.
New tyres are part of the forecast for the Ferrari 296 GT3 only.

## After the race

### Where the time went

![All laps of a race on top of each other](docs/screenshots/analyze-tab.png)

After every drive the app says where the time is: the three corners that cost you
the most per lap, and what you did differently there when you were fastest, for
example braking 10 m later. One click shows the corner in the chart.

There all laps lie on top of each other: speed, throttle, brake, gear, steering,
and the time gained or lost against your best lap. Turn the mouse wheel or pick a
braking zone, and a single corner fills the chart.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/mini-sectors.png" alt="Heatmap of 21 parts of the lap"></td>
    <td width="50%"><img src="docs/screenshots/consistency.png" alt="Spread of braking, lifting and turn-in points"></td>
  </tr>
  <tr>
    <td valign="top"><b>Where you lose it.</b> The lap in 21 parts, every lap against your own best. Put together, your best parts make the lap you could already drive.</td>
    <td valign="top"><b>How steady you are.</b> How far your braking, lifting and turn-in points move from lap to lap, corner by corner.</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/compare-tab.png" alt="Two laps from two sessions compared"></td>
    <td width="50%"><img src="docs/screenshots/recordings-tab.png" alt="List of all recordings with the laps of one"></td>
  </tr>
  <tr>
    <td valign="top"><b>Two laps, two sessions.</b> The lowest curve shows which lap is ahead at every point of the track, the table shows by how much in each part.</td>
    <td valign="top"><b>Everything you ever drove.</b> Type <code>monza rennen ferrari</code> and it is there, with its laps, tyres, setup and every channel. Mark one lap as A, pick another as B, and see what a setup change really did.</td>
  </tr>
</table>

With the sim closed, the app opens with your last drives, one click away from
all of this:

![The start page with the last drives](docs/screenshots/start-page.png)

## How fast is fast?

![Lap times of five driver levels with your own beside them](docs/screenshots/splits-tab.png)

What is a good time here, in this car? The app sorts drivers into five levels by
iRating and shows what each level usually does in qualifying, on its best race
lap and over a whole race. Your own times stand beside them in orange: your best
lap, your usual qualifying lap and your usual race pace, the level they reach
and the gap to the next one.

The levels come from race results you have downloaded from iRacing. The app does
not fetch them, [here is where they go](docs/how-it-works.md#splitzeiten).

## Get started

You need Windows, iRacing and [Python 3.10 or newer](https://www.python.org/downloads/).
Tick *Add python.exe to PATH* in the Python installer.

1. Download this repository with **Code → Download ZIP** and unpack it, or clone
   it:

   ```bash
   git clone https://github.com/WuffMiauPups/iRacing-Telemetry-Analysis.git
   ```

2. Double-click `start_telemetry.bat`. The first start installs what is missing.
3. Drive. The app notices when iRacing starts and records as long as both run.

Later on, `Telemetry.pyw` starts the app without the black window, and
`start_data_center.bat` opens it without the live part, just to look at laps.

Your own times beside the five levels come from iRacing's telemetry files
(`.ibt`). **Alt + L** in the car switches them on.

## What it records

Every session gets a folder of its own in `race_logs/`:

| File | What is in it |
|---|---|
| `channels/` | Every channel of the sim at 60 Hz, those of the other cars too |
| `telemetry_detailed.csv` | 61 channels at 60 Hz, for Excel or your own tools |
| `lap_summary.csv` | One row per lap: time, place, fuel, speed |
| `session_meta.json` | Track, car, session and setup |
| `session_summary.txt` and five charts | Written when the session ends |

An hour of driving takes about 180 MB.

## Good to know

- The app speaks German.
- iRacing only updates tyre temperatures and wear in the pits, so there is
  nothing to show in between.
- Close the app itself, not the black window behind it. Otherwise the last minute
  of the recording can be missing.

## More

- [How it works](docs/how-it-works.md): how times, gaps, sectors and levels are
  worked out, the files, the code and the command line
- Guides in German: [comparing setups](V2.md), [calibration](KALIBRIERUNG.md),
  [simulating an SFL lap](SFL.md)

## Ideas

- A race engineer that talks to you: undercut, overcut, clean air
- The strategy page for more tracks and cars

---

<sub>The race on the Live page and the orange times beside the five levels are
made up, the other pictures show real drives. Telemetry 2.0 is an independent
project and not affiliated with iRacing.com Motorsport Simulations. Built with
[PySide6](https://doc.qt.io/qtforpython-6/), [Matplotlib](https://matplotlib.org/),
[NumPy](https://numpy.org/), [pyirsdk](https://github.com/kutu/pyirsdk) and
[Rich](https://github.com/Textualize/rich).</sub>
