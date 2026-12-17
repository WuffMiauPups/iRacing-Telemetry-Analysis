import numpy as np
import pytest

from telemetry.sfl_chassis import (GRID, compatible_at, heave_from_static,
                                   ideal, pool, stitch, transfer)


def samples():
    a = np.zeros((2,13,len(GRID)))
    a[:,1] = 45
    a[:,6] = 49
    a[:,7] = 8
    a[0,0] = 90*GRID
    a[1,0] = 90*GRID + np.minimum(GRID,1-GRID)
    return a


def test_stitch_and_delta():
    a = samples()
    assert stitch(a,[0,945,1890]) == [0,1]
    result = ideal(a,['A','B'])
    assert result['free']['time'] <= result['pb']['time']
    assert result['unrestricted']['time'] <= result['linked']['time']
    assert result['linked']['delta'][-1] == pytest.approx(result['linked']['time']-90,abs=1e-5)
    assert result['linked']['time'] < 90


@pytest.mark.parametrize('idx,value', [(1,46),(2,5),(4,.16),(5,.12),(6,49.001),(7,8.001),(8,.04)])
def test_bad_transition(idx,value):
    a = samples()
    a[1,idx,945] = value
    assert stitch(a,[0,945,1890]) == [0,0]


def test_heading_wrap():
    a = samples()
    a[1,8] = 2*np.pi
    assert compatible_at(a[:,:,42]).all()


def test_only_fixed(tmp_path,monkeypatch):
    from telemetry import sfl_chassis as mod
    from telemetry.sfl_model import CAR, TRACK, IDENTITY
    m = dict.fromkeys(IDENTITY,"one")
    m.update(CarPath=CAR,TrackName=TRACK,DriverSetupLoadTypeName="fixed",DriverSetupIsModified="0")
    files = {}
    for i,changes in enumerate([{},dict(DriverSetupIsModified="1"),
                                 dict(DriverSetupLoadTypeName="user"),dict(BuildVersion="two")]):
        p = tmp_path/f"{CAR}_{TRACK} {i}.ibt"
        p.touch()
        files[p] = dict(m,**changes)
    monkeypatch.setattr(mod,"header",files.get)
    monkeypatch.setattr(mod,"extended",lambda path:[(1,samples()[0])])
    a, _, same = pool(tmp_path,m)
    assert len(a)==2
    assert same.tolist()==[True,False]


def garage(spring,heave):
    values = {"LeftFront / CornerWeight":1200,"LeftFront / SpringDefl":spring,
              "Front / HeaveSpringDefl":heave,"LeftFront / RideHeight":16,
              "Rear / RideHeight":40,"LeftFront / ShockDefl":spring,"LeftRear / ShockDefl":14}
    return {"setup":{"Chassis / "+k:str(v) for k,v in values.items()}}


def test_static_inversion_and_identity():
    ref = garage(10,0)
    goal = garage(2,6)
    assert heave_from_static(ref,goal)==(120,160)
    a = samples()
    a[:,9:13] = 18
    np.testing.assert_allclose(transfer(a,a[:,1],ref,ref,0,0),a[:,9:13])
    pred = transfer(a,a[:,1],ref,goal,0,160)
    assert np.all(pred[:,0] > a[:,9])
    np.testing.assert_allclose(pred[:,1],a[:,10])
