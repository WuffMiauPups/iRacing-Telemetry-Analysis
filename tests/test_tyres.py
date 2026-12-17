import numpy as np
from telemetry.tyre_report import analyse,dynamics


def test_constant_is_not_fresh():
    d={"LFwearM":np.ones(10),"LFtempCM":np.ones(10)*35}
    assert analyse(d,None)==([],[])


def test_pit_changes_preserve_session_time():
    d={"LFwearM":np.array([1.,.87,.87]),"RFtempCM":np.array([32.,32.,78.]),
       "Lap":np.ones(3),"OnPitRoad":np.ones(3),"SessionTime":np.arange(3)}
    wheels,events=analyse(d,dict(i=0,j=2))
    assert len(wheels)==4 and wheels[0][1] is None
    assert events==[(1.,1,"Box","VL","Restprofil %",87.),(2.,1,"Box","VR","Karkasse °C",78.)]


def test_wheel_and_motion_units():
    d={"LFrideHeight":np.array([.032,.032]),"LatAccel":np.array([-9.80665,9.80665])}
    lap=dict(i=0,j=2)
    assert analyse(d,lap)[0][0][4]==32
    assert dynamics(d,lap)==[("Quer g",1.)]
