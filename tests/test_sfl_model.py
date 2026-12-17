import numpy as np
import pytest

from telemetry.sfl_model import GRID, aero_delta, simulate, eligible, IDENTITY, drag_fit
from telemetry.sfl_report import evaluate


def run():
    x = np.zeros((2,6,len(GRID)))
    x[:,0] = 90*GRID
    x[:,1] = 50
    x[:,4] = 1
    return x


def test_identical_aero_returns_fixed_trace():
    data = run()
    actual = simulate(data,.0007,240,3.7,0,0)
    np.testing.assert_allclose(actual, data[:,:4])
    assert evaluate(actual, actual)["lap_mae"] == 0


def test_lower_drag_increases_speed_and_shortens_straight():
    out = simulate(run(),.0007,240,3.7,-.04,0)
    assert np.min(out[:,1])>50
    assert np.max(out[:,0,-1])<90


def test_lower_downforce_costs_corner_speed():
    data = run()
    data[:,3] = 2
    data[:,4] = 0
    out = simulate(data,.0007,240,3.7,0,-.04)
    assert np.max(out[:,1])<50 and np.min(out[:,0,-1])>90


def test_recover_known_point_offsets():
    fixed = (0,0,3.)
    target = (-2.,-3.,297/98)
    np.testing.assert_allclose(aero_delta(fixed,target),[-.02,-.01])
    assert aero_delta(fixed,fixed)==(0.,0.)


def test_reject_ambiguous_point_offsets():
    with pytest.raises(ValueError):
        aero_delta((0,0,3),(1,2,3.001))


def test_filter_no_open_or_modified_or_mixed_build():
    t = dict.fromkeys(IDENTITY,"a")
    m = dict(t,DriverSetupLoadTypeName="fixed",DriverSetupIsModified="0")
    assert eligible(m,t)
    for key in (*IDENTITY,"DriverSetupLoadTypeName","DriverSetupIsModified"):
        assert not eligible(dict(m,**{key:"other"}),t)


def test_insufficient_full_throttle():
    with pytest.raises(ValueError):
        drag_fit(run())
