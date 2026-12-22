"""Common position axes and elapsed times for both session plots."""
import numpy as np
from matplotlib.transforms import blended_transform_factory
from telemetry.mini_sectors import lap_time_curve


def position_times(ticks, lap_time, grid_pct):
    """Use only the measured interval and require an anchor at the timing line."""
    pct, seconds = lap_time_curve(ticks,lap_time=lap_time)
    if pct is None or (pct[0]>0 and pct[-1]<1):
        return None
    return np.interp(grid_pct/100.,pct,seconds,left=np.nan,right=np.nan)


def caption(ax,name,unit=""):
    name = {"Lenk-Torque":"Lenkmoment","Speed":"Tempo"}.get(name,name)
    title = name + ("\n"+unit if unit else "")
    ax.set_ylabel(title,rotation=0,va="center",ha="left",color="#bccbda",fontsize=8)
    # Keep the caption on its own row, anchored to the left margin.
    ax.yaxis.set_label_coords(.012,.5,transform=blended_transform_factory(ax.figure.transFigure,ax.transAxes))
    ax.tick_params(colors="#b4c3d3",length=2,labelsize=7)
    ax.locator_params(axis="y",nbins=2)
