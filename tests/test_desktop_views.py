"""Regression checks for the timing overlays and dashboard."""
import numpy as np
from telemetry.mini_sectors import position_times


def test_elapsed_curve_uses_seconds():
    grid = np.array([0,50,100])
    def ticks(total):
        return [(i/1000,{"LapCurrentLapTime":i*total/1000}) for i in range(1,1000)]
    a = position_times(ticks(90),90,grid)
    b = position_times(ticks(91),91,grid)
    np.testing.assert_allclose(b-a,[0,.5,1.],atol=.001)
    assert position_times(ticks(90)[200:400],None,grid) is None
    assert position_times([],None,grid) is None


def test_live_values_and_disconnect(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM","offscreen")
    from PySide6.QtWidgets import QApplication
    from gui.live_tab import LiveTab
    app = QApplication.instance() or QApplication([])
    view = LiveTab()
    view.on_snapshot(dict(connected=True,on_track=True,drive=dict(
        gear=-1,position=3,speed=50,fuel=12.5,throttle=.83,brake=.36)))
    assert view.strip.values["gear"].text()=="R"
    assert view.strip.values["speed"].text()=="180"
    assert view.strip.pedals["throttle"][0].value()==83
    assert view.stack.currentWidget()==view.dashboard
    view.on_snapshot(dict(connected=False))
    assert view.stack.currentWidget()==view.standby
    view.on_snapshot(dict(connected=True,on_track=False))
    assert view.strip.values["speed"].text()=="—"
    assert view.strip.pedals["brake"][0].value()==0
    view.close()
    app.processEvents()
