"""What the charts of all pages share: axes, captions, elapsed times and the buttons above them."""
import numpy as np
from matplotlib.backends.backend_qtagg import NavigationToolbar2QT
from matplotlib.transforms import blended_transform_factory
from PySide6.QtCore import QSize

from gui.style import icon
from telemetry import theme
from telemetry.mini_sectors import lap_time_curve


def position_times(ticks, lap_time, grid_pct):
    """Use only the measured interval and require an anchor at the timing line."""
    pct, seconds = lap_time_curve(ticks,lap_time=lap_time)
    if pct is None or (pct[0]>0 and pct[-1]<1):
        return None
    return np.interp(grid_pct/100.,pct,seconds,left=np.nan,right=np.nan)


def caption(ax,name,unit=""):
    """The name of a channel in a column of its own left of the axes."""
    name = {"Lenk-Torque":"Lenkmoment","Speed":"Tempo"}.get(name,name)
    title = name + ("\n"+unit if unit else "")
    ax.set_ylabel(title,rotation=0,va="center",ha="left",color=theme.TEXT,fontsize=9.5)
    ax.yaxis.set_label_coords(.014,.5,transform=blended_transform_factory(ax.figure.transFigure,ax.transAxes))
    ax.locator_params(axis="y",nbins=2)


class Toolbar(NavigationToolbar2QT):
    """matplotlib's own buttons, but only those a driver needs and in the look of the app."""
    toolitems = [("Home","Ganzen Bereich zeigen","home","home"),
                 ("Pan","Verschieben: links ziehen, rechts zoomen","move","pan"),
                 ("Zoom","Bereich aufziehen und vergrößern","zoom_to_rect","zoom"),
                 ("Save","Als Bild speichern","filesave","save_figure")]
    ICONS = {"home":"home","pan":"move","zoom":"zoom","save_figure":"save"}

    def __init__(self,canvas,parent=None):
        super().__init__(canvas,parent,coordinates=False)
        self.setIconSize(QSize(18,18))
        self.setMovable(False)
        for name,action in self._actions.items():
            if name in self.ICONS:
                action.setIcon(icon(self.ICONS[name]))
