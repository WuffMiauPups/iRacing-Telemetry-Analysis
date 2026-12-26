"""The look of the app and of its pictures: every colour by what it stands for, and the style of the charts.

Orange is the driver and what can be pressed, blue is everybody else. Purple, green and red
mean what they mean on a timing screen: fastest, faster, slower.
"""
from functools import lru_cache

from matplotlib import font_manager, rcParams
from matplotlib.colors import LinearSegmentedColormap, to_hex
from matplotlib.ticker import ScalarFormatter

BG = "#121315"
RAIL = "#0c0d0f"
PANEL = "#1b1d20"
RAISED = "#272a2e"
FIELD = "#17191c"
LINE = "#32363b"
INK = "#f4f4f1"
TEXT = "#d4d6d9"
MUTED = "#9aa0a7"
YOU = "#ff7a30"
ON_YOU = "#1d0f06"
OTHER = "#5aa9f5"
BEST = "#b98cff"
GAIN = "#4ccf8e"
LOSS = "#ff6a61"
WARN = "#ffc64a"
LEVELS = ("#3b5f86", "#4b7dae", "#5f9bd4", "#82b9ee", "#b5daff")  # Anfänger to Alien, one hue
A, B = "#4f9ff0", "#f2742c"  # two laps on top of each other, also for colour-blind eyes
FONT, FIGURES = "Segoe UI", "Bahnschrift"  # both come with Windows


def mix(front, back, share):
    """`front` over `back` with this opacity, as one solid colour."""
    pairs = zip(*([int(c[i:i+2], 16) for i in (1, 3, 5)] for c in (front, back)))
    return "#" + "".join(f"{round(a*share + b*(1-share)):02x}" for a, b in pairs)


def clock(seconds):
    """A lap time the way the app shows it: 1:35,674."""
    if seconds is None:
        return "—"
    ms = round(seconds*1000)
    return f"{ms//60000}:{ms//1000%60:02},{ms%1000:03}"


def lap(name, seconds=None, *more):
    """What a lap is called in lists and legends: R3   1:35,674   beste Runde."""
    return "   ".join([name, *([clock(seconds)] if seconds else []), *more])


def laps(count):
    """One colour per lap in the order of driving, from the first to the last."""
    ramp = LinearSegmentedColormap.from_list("laps", ["#456a92", "#6fa8dd", "#cfe5fb"])
    return [to_hex(ramp(i/max(1, count-1))) for i in range(count)]


def heat():
    """How much time a sector lost: from nothing, the panel's own grey, to a lot."""
    ramp = LinearSegmentedColormap.from_list("loss", ["#22252a", "#5b3a36", "#a84a42", "#ff6a61", "#ffc9c2"])
    return ramp.with_extremes(bad=PANEL)


class Comma(ScalarFormatter):
    """Tick labels with the decimal comma."""
    def __call__(self, x, pos=None):
        return super().__call__(x, pos).replace(".", ",")


@lru_cache(None)
def typeface():
    return FONT if any(f.name == FONT for f in font_manager.fontManager.ttflist) else "DejaVu Sans"


def figure(fig):
    """The ground of a chart, and the typeface for all that is written on it afterwards."""
    rcParams["font.family"] = typeface()
    fig.patch.set_facecolor(PANEL)
    return fig


def axes(ax, grid="both"):
    """Quiet axes: hairlines behind the data, no box around it."""
    ax.set_facecolor(PANEL)
    ax.set_axisbelow(True)
    ax.grid(False)
    if grid:
        ax.grid(True, axis=grid, color=LINE, linewidth=.8)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.tick_params(colors=MUTED, labelsize=8.5, length=0, pad=5)
    ax.yaxis.set_major_formatter(Comma())
    for name in (ax.xaxis.label, ax.yaxis.label):
        name.set_color(TEXT)
    return ax


def title(ax, line, pad=8):
    # Without y every drawing works out anew how high it has to go.
    ax.set_title(line, loc="left", y=1, fontsize=11, pad=pad, color=TEXT)


def empty(fig):
    """Take everything off a chart. Its axes go first: clear() would reset each of them before it drops them."""
    for ax in fig.axes:
        ax.remove()
    fig.clear()
    fig.set_layout_engine("none")
    return figure(fig)


def message(fig, line, more=""):
    """An empty chart says what to do."""
    empty(fig)
    fig.text(.5, .53 if more else .5, line, ha="center", va="center", color=TEXT, fontsize=14)
    if more:
        fig.text(.5, .46, more, ha="center", va="center", color=MUTED, fontsize=10)
