"""Passive Monza next-lap fuel experiment on CPU. No driving or pit commands."""
import sys, time, json, traceback, importlib.util
from pathlib import Path
import numpy as np
import irsdk
from telemetry.tick_source import TickReader
root=Path(__file__).resolve().parents[2]/'AI_Development'
out=root/'LS06'/sys.argv[1]
sys.path.append(str(root/'Benchmark/packages'))
missing=[name for name in ('cuda_results/scaling.npz','cuda_results/2_42.pt') if not (root/name).is_file()]
if importlib.util.find_spec('torch') is None:
    missing.insert(0,'Benchmark/packages (torch)')
if missing:
    sys.exit(f"Lokal fehlt in AI_Development: {', '.join(missing)}.")
out.mkdir(parents=True,exist_ok=True)
state={}
reader=TickReader()
ir=irsdk.IRSDK()
try:
    import torch
    from torch import nn
    torch.set_num_threads(1)
    store=root/'cuda_results'
    scale=np.load(store/'scaling.npz')
    encoder=nn.Sequential(nn.Linear(600,80),nn.GELU())
    head=nn.Sequential(nn.Linear(87,32),nn.GELU(),nn.Linear(32,1))
    net=nn.Module()
    net.encoder,net.head=encoder,head
    net.load_state_dict(torch.load(store/'2_42.pt',map_location='cpu',weights_only=True))
    net.eval()
    names=['Throttle','Brake','Speed','RPM','Gear','LatAccel','LongAccel','SteeringWheelAngle','LapDistPct','FuelLevel']
    def predict(raw,uses,tank,seconds):
        a,b,c=uses[-3:]
        base=(a+2*b+3*c)/6
        features=np.array([a-base,b-base,c-base,seconds,np.mean(raw[:,0]>.98),
                           np.mean((raw[:,0]<.05)&(raw[:,1]<.05)),tank])
        x=(features-scale['center'])/scale['scale']
        z=np.zeros(((len(raw)+59)//60*60,10),dtype='f')
        z[:len(raw)]=(raw-scale['mu'])/scale['sd']
        with torch.no_grad():
            code=encoder(torch.from_numpy(z.reshape(-1,600))).mean(0)
            delta=head(torch.cat([code,torch.tensor(x,dtype=torch.float32)])).item()
        return base,base+delta/1000
    assert ir.startup() and ir.is_connected and ir['WeekendInfo']['TrackName']=='monza full'
    assert ir['SessionNum']==2 and ir['SessionInfo']['Sessions'][2]['SessionType']=='Race'
    reader.start()
    start=last=time.monotonic()
    report=0
    before=None
    begin=None
    samples=[]
    uses=[]
    invalid=False
    history=[]
    state.update(model='MLP M 50929 seed 42',phase='listening')
    with (out/'fuel.jsonl').open('x') as stream:
        while time.monotonic()-start<3600 and time.monotonic()-last<30:
            done=False
            for tick in reader.drain():
                last=time.monotonic()
                val=lambda k:tick.layout.value(tick.data,k)
                st=val('SessionState')
                if val('SessionNum')!=2:
                    continue
                if st>=6 and begin is not None:
                    done=True
                    break
                if last-report>2:
                    report=last
                    state.update(tick=val('SessionTick'),sim=st,lap=val('Lap'),lost=reader.lost)
                    (out/'fuel_health.json').write_text(json.dumps(state))
                if st<4 or not val('IsOnTrack'):
                    before=begin=None
                    samples.clear()
                    uses.clear()
                    continue
                row=[val(k) for k in names]
                at=val('SessionTick')
                crossed = before is not None and .9 < before <= 1 and -.001 <= row[8] < .1
                finish = crossed and st >= 5 and bool(val('SessionFlags') & 1)
                if crossed:
                    if begin is not None:
                        secs=(at-begin)/60
                        use=samples[0][-1]-row[-1]
                        missed=at-begin-len(samples)
                        rec=dict(tick=at,lap=val('Lap'),fuel=row[-1],used=use,seconds=secs,
                                 missed=missed,remaining=val('SessionTimeRemain'),pit=invalid)
                        if invalid or use<=0 or missed>6 or not 75<secs<165:
                            uses.clear()
                        else:
                            uses.append(use)
                            history.append(secs)
                            if len(uses)>=3 and not finish:
                                base,ml=predict(np.array(samples),uses,row[-1],secs)
                                rec.update(weighted=base,mlp=ml)
                                state['predictions']=state.get('predictions',0)+1
                        stream.write(json.dumps(rec,allow_nan=False)+'\n')
                        stream.flush()
                    samples=[]
                    begin=at
                    invalid=False
                before=row[8]
                if begin is not None:
                    samples.append(row)
                    invalid |= bool(val('OnPitRoad'))
                if finish:
                    done=True
                    break
            if done:
                break
            time.sleep(.015)
    state['phase']='closed'
except Exception:
    state.update(phase='error',error=traceback.format_exc())
finally:
    reader.stop()
    ir.shutdown()
    (out/'fuel_health.json').write_text(json.dumps(state))

