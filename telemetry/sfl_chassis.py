"""Fixed-only lap stitching and first-order SFL symmetric suspension transfer."""
from pathlib import Path
import numpy as np
from telemetry.recordings import read, summarize
from telemetry.sfl_model import CAR, TRACK, GRID, eligible, header, profiles

# Fixed comparison intervals, including a split through the final complex.
CUTS = np.rint(np.array([0,.125,.31,.525,.70,.79,.865,.945,1])* (len(GRID)-1)).astype(int)
NAMES = ["Nordkurve","Kurven 2–4 / Parabolika","Spitzkehre","Mercedes-Arena",
         "Mobil 1","Sachs","Motodrom / Südkurve","Ausgang / Ziel"]


def extended(path):
    # Reuse the exact selection and timing coordinates from model 0.1.
    m, d = read(path)
    rows = {r["i"]:r for r in summarize(m,d)}
    for number, a in profiles(path):
        match = [r for r in rows.values() if r["lap"]==number and not r["reason"]
                 and abs(r["time"]-a[0,-1])<1e-5]
        if len(match)!=1:
            raise ValueError("Runde nicht eindeutig zuordenbar")
        r = match[0]
        sl = slice(r["i"], r["j"])
        x = d["LapDistPct"][sl]
        def channel(key):
            return np.interp(GRID, x, d[key][sl])
        def axle(pair, key):
            return 500*(channel(pair[0]+key)+channel(pair[1]+key))
        extra = [channel("Lat"), channel("Lon"), np.interp(GRID,x,np.unwrap(d["Yaw"][sl])),
                 axle(("LF","RF"),"rideHeight"),axle(("LR","RR"),"rideHeight"),
                 axle(("LF","RF"),"shockDefl"),axle(("LR","RR"),"shockDefl")]
        yield number, np.vstack([a,*extra])


def pool(root, target, exclude=None):
    labels, arrays, same = [], [], []
    for path in sorted(Path(root).glob(CAR+"_"+TRACK+" *.ibt")):
        m = header(path)
        if (m.get("DriverSetupLoadTypeName")!="fixed" or
                m.get("DriverSetupIsModified")!="0" or m.get("CarPath")!=CAR
                or m.get("TrackName")!=TRACK or m.get("TrackID")!=target.get("TrackID")):
            continue
        compatible = eligible(m,target) and (exclude is None or path.resolve()!=exclude.resolve())
        for n, arr in extended(path):
            labels.append(f"{path.stem[-19:-9]} {path.stem[-8:].replace('-',':')} · R{n}")
            arrays.append(arr)
            same.append(compatible)
    return np.stack(arrays), np.array(labels), np.array(same)


def compatible_at(state):
    """Rows are candidate laps, columns are channels at one boundary."""
    _,v,yaw,_,gas,brake,lat,lon,angle = state[:,:9].T
    def delta(z):
        return z[:,None]-z[None,:]
    gap = 111320*np.hypot(delta(lat),delta(lon)*np.cos(np.radians(np.median(lat))))
    turn = np.degrees(np.abs(np.angle(np.exp(1j*delta(angle)))))
    allowed = ((gap<=1.) & (turn<=2.) & (abs(delta(v))*3.6<=2.)
               & (abs(delta(yaw))<=4.) & (abs(delta(gas))<=.15)
               & (abs(delta(brake))<=.10) & (lat[:,None]!=0) & (lat[None,:]!=0))
    np.fill_diagonal(allowed,True)
    return allowed


def stitch(arrays, cuts=CUTS):
    """Shortest path over sectors. Staying on the same lap is always valid."""
    durations = np.diff(arrays[:,0,cuts], axis=1)
    cost = durations[:,0].copy()
    previous = []
    for j,k in enumerate(cuts[1:-1],1):
        edges = np.where(compatible_at(arrays[:,:,k]),cost[:,None],np.inf)
        previous.append(np.argmin(edges,axis=0))
        cost = edges.min(axis=0)+durations[:,j]
    path = [int(cost.argmin())]
    for pred in reversed(previous):
        path.append(int(pred[path[-1]]))
    return path[::-1]


def assemble(arrays, cuts, donors):
    merged = np.zeros_like(arrays[0,:2])
    for a,b,i in zip(cuts[:-1],cuts[1:],donors):
        block = arrays[i,:2,a:b+1].copy()
        block[0] += merged[0,a]-block[0,0]
        merged[:,a:b+1] = block
    return merged


def ideal(arrays, labels):
    best = int(arrays[:,0,-1].argmin())
    free = np.arange(0,len(GRID),90)
    def pack(cuts, donors):
        a = assemble(arrays,cuts,donors)
        jumps = [abs(arrays[i,1,k]-arrays[j,1,k])*3.6
                 for i,j,k in zip(donors,donors[1:],cuts[1:-1])]
        return dict(time=float(a[0,-1]), speed=(a[1]*3.6).round(2).tolist(),
                    delta=(a[0]-arrays[best,0]).round(5).tolist(),
                    durations=np.diff(a[0,cuts]).round(5).tolist(),
                    sources=[str(labels[i]) for i in donors],
                    jump=float(max(jumps,default=0)),cuts=cuts.tolist())
    return dict(count=len(arrays),pb=pack(CUTS,[best]*(len(CUTS)-1)),
                linked=pack(CUTS,stitch(arrays)),names=NAMES,
                unrestricted=pack(CUTS,np.argmin(np.diff(arrays[:,0,CUTS],axis=1),axis=0)),
                free=pack(free,np.argmin(np.diff(arrays[:,0,free],axis=1),axis=0)))


def number(m,key):
    return float(m["setup"]["Chassis / "+key].split()[0])


def static(m):
    return np.array([number(m,key) for key in ("LeftFront / RideHeight","Rear / RideHeight",
            "LeftFront / ShockDefl","LeftRear / ShockDefl")])


def heave_from_static(ref,target):
    # Effective per-side corner rate from static equivalent deflection.
    # Scenario: symmetric linkage, heave spring moves twice as far as
    # one corner spring; virtual work maps its force to each corner.
    weight = number(ref,"LeftFront / CornerWeight")
    rate = weight/number(ref,"LeftFront / SpringDefl")
    residual = (number(target,"LeftFront / CornerWeight")
                -rate*number(target,"LeftFront / SpringDefl"))
    compression = number(target,"Front / HeaveSpringDefl")
    return rate, max(0.,residual/compression) if compression>0 else 0.


def transfer(runs, speeds, ref, target, load_delta, spring, ratio=2.):
    # Symmetric component only, with the road / pitch residual carried over.
    rate, _ = heave_from_static(ref,target)
    stiffness = 2*rate/(2*rate+ratio**2*spring)
    base, goal = static(ref), static(target)
    fixed = runs[:,9:13]
    compression = fixed[:,2:]-base[None,2:,None]
    factor = (1+load_delta)*(speeds/runs[:,1])**2
    new = compression*factor[:,None,:]
    new[:,0] *= stiffness
    # Shock travel to wheel displacement via the change in garage deflections.
    ds = number(ref,"LeftFront / SpringDefl")-number(target,"LeftFront / SpringDefl")
    motion = ds/(base[2]-goal[2]) if abs(base[2]-goal[2])>.25 else 1.
    if not .25 < motion < 3:
        raise ValueError("Unplausible Übersetzung")
    # Rear motion is unchanged mechanically. Use measured effective height
    # per mm of damper travel in straight-line full throttle conditions.
    mask = (runs[:,4]>.95) & (np.abs(runs[:,3])<.4) & (compression[:,1]>5)
    rear = np.median((base[1]-fixed[:,1][mask])/compression[:,1][mask]) if mask.any() else 1.
    height = (fixed[:,:2]+(goal[:2]-base[:2])[None,:,None]
              +(compression-new)*np.array([motion,rear])[None,:,None])
    return np.concatenate([height,new+goal[None,2:,None]],axis=1)


def predict_body(arrays, f, ref, target):
    if number(ref,"Front / HeaveSpring")!=0:
        raise ValueError("Fixed-Referenz hat aktive Heave-Feder")
    if not np.array_equal(arrays[:,1], f["models"][0,:,1]):
        raise ValueError("Fixed-Auswahl stimmt nicht überein")
    _, inferred = heave_from_static(ref,target)
    args = (arrays,f["models"][2,:,1],ref,target,f["params"][3])
    return {"fixed":arrays[:,9:13],"passive":transfer(*args,0),
            "pred":transfer(*args,inferred), "inferred":inferred,
            "soft":transfer(*args,inferred,1.5),"hard":transfer(*args,inferred,2.5)}


def assess(pred, actual, target):
    measured = actual[:,9:13]
    out = dict(inferred=pred["inferred"],given=number(target,"Front / HeaveSpring"))
    for name in ("fixed","passive","pred","soft","hard","measured"):
        runs = measured if name=="measured" else pred[name]
        profile = np.median(runs,axis=0)
        out[name] = dict(profile=profile.round(3).tolist(),
                         mae=np.mean(abs(measured-profile),axis=(0,2)).tolist(),
                         typical=np.median(runs,axis=(0,2)).tolist(),
                         straight=np.median(runs[:,:,(GRID>.38)&(GRID<.42)],axis=(0,2)).tolist())
    return out
