"""Read-only strategy frames for races on any road course, shared between replay and live."""
from collections import deque
import json
import math
from pathlib import Path
import queue
import threading
import time

import numpy as np

from engineer.strategy.advice import ALL_TYRES
from engineer.strategy.calls import Engineer
from engineer.strategy.field import Field
from engineer.strategy.fuel import TYRE_TIME, standing
from engineer.strategy.monza_window import Entries, project
from engineer.strategy.pitlane import BEFORE, FAR, NEAR, find, lap_of
from engineer.strategy.pitloss import YELLOW
from engineer.strategy.rejoin import next_at, passing, through
from engineer.strategy.relative import Relative
from engineer.strategy.shadow import FIELDS, OPTIONAL
from engineer.strategy.live import LIMIT
from engineer.strategy.traffic import DRIVING, UNSEEN
from engineer.replay.pit_reference import scenarios

ROOT = Path(__file__).resolve().parents[2] / 'AI_Development'
REPLAY = ROOT/'LS07'/'Monza.json'
CHANNELS = (*FIELDS,*OPTIONAL,'Lap','FuelLevel','SessionTimeRemain','PitSvFuel','PitSvFlags',
            'CarIdxClassPosition','OnPitRoad','LapDistPct','IsOnTrack','PitRepairLeft','PitOptRepairLeft')
LAPS = 'SessionLapsRemainEx'  # laps left in a race over a number of laps ...
NO_LIMIT = 32767              # ... and what it says in one over time
CAUTION = 0x4000 | 0x8000  # irsdk_Flags: caution, caution waving; the rest of YELLOW is local
REPAIR = 0x100000          # irsdk_Flags: the car has to be repaired
BLACK = 0x10000            # irsdk_Flags: a penalty to serve; no channel tells which or how long
DISQUALIFY = 0x20000       # irsdk_Flags; furled (0x80000) is a warning and changes nothing
WHITE = 0x2                # irsdk_Flags: the last lap is under way or begins at the next line
SPREAD = .05               # margin on a forecast to the line; a few valid stops of the recorded races still drop out, more with less
SLOW = 1.5                 # times the best lap over which one tells nothing about the usual consumption


def reference(lane,car):
    """What a stop of this car costs on this track, in the terms of engineer.replay.pit_reference: without any fuel."""
    still,rate,wrong = standing(car)
    near,far,doubt = lane.cost()
    points = {name:dict(share=(lane.leave+metres/lane.length)%1,loss=loss+still) for name,metres,loss in (('B',NEAR,near),('C',FAR,far))}
    return dict(track=lane.track,car=car,enter=lane.enter,entry=(lane.enter-BEFORE/lane.length)%1,points=points,
                standing=still,litres=0.,rate=rate,tyres=[],doubt=(doubt,wrong))


def empty(reason):
    return {'status':reason,'plans':[]}


def num(value):
    return round(float(value),3) if math.isfinite(value) and value>=0 else None


class Driver:
    def __init__(self, track, car, numbers, hz=60, tank=None, lane=None):
        """Without its `lane` a track is only known if it was measured."""
        self.lane = lane or find(dict(TrackName=track))
        if self.lane is None or hz!=60:
            raise ValueError('unsupported circuit or sample rate')
        self.car = car
        self.ref = reference(self.lane,car)
        self.numbers = dict(numbers)
        self.hz = hz
        self.tank = tank  # litres it holds, None if that is not known
        self.key = None

    def reset(self):
        self.field = Field(self.hz)
        self.entries = Entries(self.lane)
        self.relative = Relative(self.hz)
        self.engineer = Engineer(self.ref,self.name)
        self.uses = deque(maxlen=3)
        self.best = math.inf  # seconds of the fastest lap so far
        self.since = None  # place and litres at the start or after the last fuel went in
        self.line = self.last = self.issued = self.plan_key = None
        self.plans = []
        self.bad = False
        self.repair = self.slow = False  # during the stop
        self.approach = self.stop = self.exit_tick = None
        self.void = None  # why there is no forecast for this stop
        self.measured = {}
        self.clock = None  # seconds left, None until it runs: it can read -1 before that as well as after
        self.limit = None  # laps left for the first car, None in a race over time
        self.added = 0.    # litres chosen for the next stop
        self.use = None
        self.tyres = None  # seconds for four new tyres, None if none are in the plans
        self.white = False
        self.over = False  # whether no stop to come has a lap behind it

    def name(self,i):
        return str(self.numbers[i]) if i in self.numbers else '?'

    def fuel(self,row,tick):
        x = float(row['LapDistPct'])
        fuel = num(row['FuelLevel'])
        yellow = bool(int(row['SessionFlags']) & YELLOW)
        if self.last is not None:
            old,prev,litres = self.last
            if (tick-old>6 or not -.001<=x<=1 or not -.001<=prev<=1 or
                    abs((x-prev+.5)%1-.5)>.03 or fuel is None or litres is None
                    or fuel>litres+.05):
                self.bad = True
            if .95<prev<=1 and -.001<=x<.05:
                if self.line and not self.bad and not yellow and not row['OnPitRoad'] and fuel is not None:
                    start,initial = self.line
                    seconds = (tick-start)/self.hz
                    self.best = min(self.best,seconds)
                    if seconds<=SLOW*self.best and initial>fuel:
                        self.uses.append(initial-fuel)
                self.line = (tick,fuel) if fuel is not None else None
                self.bad = False
        self.bad |= bool(yellow or row['OnPitRoad'] or not row['IsOnTrack'])
        self.last = tick,x,fuel
        return sum(a*b for a,b in zip(self.uses,(1,2,3)))/6 if len(self.uses)==3 else None

    def used(self):
        """Litres a lap. Before three laps are measured what one took so far, 0 as long as that is less than half a lap."""
        if self.use is not None or None in (self.since,self.last[2]):
            return self.use or 0.
        start,litres = self.since
        way = float(self.field.traffic.progress[self.field.traffic.own])-start
        return (litres-self.last[2])/way if way>.5 else 0.

    def ends(self,lap):
        """Whether the race is over for the own car at the end of this lap.

        It ends with the first car to finish a lap that none has finished yet, once the clock has run out,
        and for the others at their next crossing. The first is the one ahead on the road: the official
        places change at the line only. Rather a stop too many than one too few: without the white flag it is
        over only if someone finishes such a lap before the own car is there and no one can finish it before
        the clock has run out.
        """
        t = self.field.traffic
        line = passing(t,t.own,lap)
        if self.clock is None or line<self.clock:  # always so in a race over a number of laps
            return False
        if self.white:
            return True
        cars = [i for i,at in enumerate(t.progress) if t.state[i]!=UNSEEN and math.isfinite(at)]
        fastest = np.fmin.reduce(t.sectors)
        done = int(max(t.progress[i] for i in cars))
        while True:
            done += 1
            times = [passing(t,i,done) if t.state[i]==DRIVING else None for i in cars]
            if done!=lap and all(s is None or s*(1+SPREAD)>line for s in times):
                return False
            # Without a forecast a car may be there as soon as the fastest sectors of all bring it.
            soonest = min(through(fastest,t.progress[i],done) or 0. if s is None else s for i,s in zip(cars,times))
            if soonest*(1-SPREAD)>=self.clock:
                return True

    def fits(self,added,laps):
        """The litres that go in at the entry so many laps after the next one: no more than the tank has room for by then."""
        t,level = self.field.traffic,self.last[2]
        if None in (self.tank,level,self.since):
            return added
        way = next_at(t,t.own,self.ref['entry'])+laps-float(t.progress[t.own])
        return min(added,self.tank-level+self.used()*way)

    def build(self,added):
        ref = self.ref
        self.over = False
        if added is None or not (added>0 or self.tyres) or ref['tyres'] or ref['rate']<=0:
            return []
        # The crew changes the tyres after filling up, not at the same time.
        lean = self.engineer.lean(self)
        deltas = [(self.fits(added,n)-ref['litres'])/ref['rate'] + (self.tyres or 0.) + lean for n in range(3)]
        if min(deltas) + ref['standing'] < 0:
            return []
        # Every run has all three stops with the same service: take each from the run with its own.
        runs = {d:scenarios(self.field,ref,ref['track'],ref['car'],d) for d in set(deltas)}
        options = {name:[v for n,d in enumerate(deltas) for v in runs[d][name][n:n+1]] for name in ref['points']}
        risks = project(self.field.traffic,self.field.blind,self.entries,options,ref['entry'])
        plans = []
        for delay,(b,c) in enumerate(zip(options['B'],options['C'])):
            if b[1] is None or c[1] is None:
                break
            lap = lap_of(ref['enter'],b[1]['place']-(ref['points']['B']['share']-ref['enter'])%1)
            if self.ends(lap):
                self.over = not plans
                break
            before,after = risks['B'][delay],risks['C'][delay]
            if not before or not after:
                break
            def gap(item):
                return [self.name(item[0]),num(item[1])] if item else None
            def top(risk):
                return [self.name(i) for i in risk['shortlist']['weighted']]
            # A short archive gap resets Traffic.seen, but not the roster.
            # Do not silently drop cars that remain invisible after the reset.
            t = self.field.traffic
            absent = sum(i!=t.own and not math.isfinite(t.seen[i]) and t.classes[i]==t.classes[t.own]
                         for i in self.field.blind.ranked)
            best,worst = b[1]['class']['rank']
            plans.append(dict(lap=lap,rank=[best,worst+int(absent)],
                              front=gap(b[1]['road'][0]),back=gap(b[1]['road'][1]),
                              loss=num(b[1]['loss']),eta=num(b[1]['seconds']),
                              unknown=len(set(before['unresolved'])|set(after['unresolved'])),
                              top_b=top(before),top_c=top(after),
                              risk=len(set(before['risk'])|set(after['risk']))))
        return plans

    def feed(self,row,force=False):
        tick = int(row['SessionTick'])
        own = int(row['PlayerCarIdx'])
        key = (int(row['SessionNum']),own,len(row['CarIdxClass']))
        if self.key!=key or self.last and tick<self.last[0]:
            self.reset()
            self.key = key
        if not 0<=own<key[2] or int(row['SessionState']) not in (4,5):
            self.key = None
            return empty('waiting') if tick%30==0 else None
        if self.last and tick==self.last[0]:
            return
        previous = self.last
        lost = self.last is not None and tick-self.last[0]!=1
        self.field.feed(row)
        if self.lane.feed(row):  # a car has shown where pit road begins or ends
            self.ref = reference(self.lane,self.car)
            self.engineer.base(self.ref)
        self.entries.feed(row,self.field.traffic.progress)
        self.relative.feed(row)
        use = self.use = self.fuel(row,tick)
        place,level = float(self.field.traffic.progress[own]),self.last[2]
        if level is not None and math.isfinite(place) and (self.since is None or previous[2] is None or level>previous[2]+.005):
            self.since = place,level
        pit = bool(row['OnPitRoad'])
        added = num(row['PitSvFuel'])
        service = int(row['PitSvFlags'])
        if not service & 16:
            added = 0.
        self.added = added or 0.
        limit = int(row.get(LAPS,NO_LIMIT))
        self.limit = limit if 0<=limit<NO_LIMIT else None
        wheels = service & ALL_TYRES
        self.tyres = TYRE_TIME.get(self.car) if wheels==ALL_TYRES else None
        remaining = float(row['SessionTimeRemain'])
        if remaining>0 or self.clock is not None:
            self.clock = remaining
        x = float(row['LapDistPct'])
        flags = int(row['SessionFlags'])
        self.white = bool(flags & WHITE)
        # Black stays on through pit road and goes out just after it.
        penalty = 'disqualified' if flags & DISQUALIFY else 'black' if flags & BLACK else None
        reason = (penalty if penalty else
                  'repair' if not pit and (flags & REPAIR or row['PitRepairLeft']>0) else
                  'caution' if flags & CAUTION else None)
        state = ('finish' if int(row['SessionState'])==5 else
                 'pit' if pit else 'waiting' if not row['IsOnTrack'] or not -.001<=x<=1 else
                 reason if reason else
                 'no_service' if not (added or self.tyres) else 'tyres' if wheels and not self.tyres else 'running')
        entry = self.ref['entry']
        late = (x-entry)%1 < (self.ref['enter']-entry)%1  # so close to pit road that a plan is one for the next lap
        window = (state,added,service,int(row['Lap']),math.floor(place-entry) if math.isfinite(place) else None)
        changed = window!=self.plan_key
        if changed and state=='pit' and (not self.plan_key or self.plan_key[0]!='pit'):
            self.stop = self.approach if self.approach and tick-self.approach['tick'] < 30*self.hz else None
            self.exit_tick = None
            self.measured = {}
            self.repair = False
            self.slow = bool(self.stop and self.stop['yellow'])
        # What was forecast before no longer holds for the stop.
        if reason:
            self.approach = self.stop = None
            self.void = reason
        elif not pit and not late:
            self.void = None
        if pit and (flags & REPAIR or row['PitRepairLeft']>0 or row['PitOptRepairLeft']>0):
            self.repair = True
        self.slow |= bool(flags & YELLOW)
        if self.approach:
            self.approach['yellow'] |= bool(flags & YELLOW)
        if state!='pit' and self.stop and not self.exit_tick:
            self.exit_tick = tick
        if self.stop and self.exit_tick and tick-self.exit_tick > 25*self.hz:
            self.stop = None
        mark = None
        if self.stop and self.exit_tick and previous and not lost and 0<(x-previous[1])%1<.01:
            mark = next((name for name,pt in self.ref['points'].items()
                         if (x-pt['share'])%1<(x-previous[1])%1 and name not in self.measured),None)
        if lost or changed:
            self.issued = None
            self.plans = []
        if not (force or changed or mark or tick%30==0):
            return
        self.plan_key = window
        if state=='running' and (force or self.issued is None or tick-self.issued>=120):
            self.plans = self.build(added)
            self.issued = tick
        rel = self.relative.snapshot()
        def neighbor(side):
            items = rel[side]
            if items:
                first = items[0]
                return [self.name(first['car']),first['seconds']]
        def beside(side):
            car = rel['beside'][side]
            if car is not None:
                return [self.name(car),'pit' if row['CarIdxTrackSurface'][car]==2 else 'off']
        # Also the cars in the classification that never showed a position.
        known = {int(i) for i in rel['missing_age_s']} | (self.field.blind.ranked - self.relative.states.keys())
        fuel = num(row['FuelLevel'])
        plans = []
        for plan in self.plans:
            left = None
            if use and fuel is not None:
                left = round(fuel-use*max(0.,plan['lap']-int(row['Lap'])+1-x),2)
            plans.append(dict(plan,left=left))
        if state=='running' and not late and plans:
            self.approach = dict(tick=tick,plan=plans[0],yellow=bool(flags & YELLOW))
        if mark:
            self.measured[mark] = dict(front=neighbor('ahead'),back=neighbor('behind'))
        review = dict(plan=self.stop['plan'],actual=dict(self.measured),repair=self.repair,yellow=self.slow) if self.stop and not plans else None
        status = (penalty if state=='finish' and penalty else self.void if state=='pit' and not review and self.void else
                  'over' if state=='running' and self.over else state)
        where = dict(title=self.lane.title,key=self.lane.key,about=any(self.ref['doubt']),
                     marks={name:round(pt['share'],4) for name,pt in self.ref['points'].items()})
        frame = dict(status=status,review=review,where=where,tick=tick,lap=int(row['Lap']),share=num(x),pos=int(row['CarIdxClassPosition'][own]),
                    own=self.name(own),remaining=num(row['SessionTimeRemain']),fuel=fuel,
                    added=added,tyres=self.tyres,use=num(use) if use else None,front=neighbor('ahead'),back=neighbor('behind'),
                    beside_front=beside('ahead'),beside_back=beside('behind'),yellow=bool(flags & YELLOW),
                    missing=len(known-{own}),plans=plans,issued=self.issued)
        try:
            calls = self.engineer.feed(self,row,frame,rel)
        except Exception as exc:  # the display goes on without him
            calls = None
            if self.engineer.error is None:
                self.engineer.error = f'{type(exc).__name__}: {exc}'
                print('[engineer] '+self.engineer.error)
        return dict(frame,calls=calls) if calls else frame


class LiveDriver:
    """Bounded secondary consumer. No analysis work on the capture thread."""
    def __init__(self, engine, session):
        self.engine = engine
        self.session = session
        self.queue = queue.Queue(120)
        self.latest = None
        self.race = time.time()  # tells one race from the next
        self.calls = []          # what the race engineer has said so far, and what became of it
        self.log = None          # the file it is written to
        self.error = None        # why there is no frame, if that ever happened
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.run, name='DriverDisplay',daemon=True)
        self.thread.start()

    def take(self,tick):
        if not self.done.is_set():
            try:
                self.queue.put_nowait(tick)
            except queue.Full:
                self.latest = None

    def run(self):
        while not self.done.is_set():
            try:
                tick = self.queue.get(timeout=.1)
            except queue.Empty:
                continue
            try:
                if any(k not in tick.layout for k in CHANNELS):
                    self.latest = tick.time,empty('missing')
                    continue
                row = {k:tick.layout.value(tick.data,k) for k in (*CHANNELS,LAPS) if k in tick.layout}
                if row['SessionNum']!=self.session:
                    self.latest = None
                    continue
                frame = self.engine.feed(row)
                if frame is not None:
                    for call in frame.pop('calls',()):
                        self.note(dict(call,at=tick.time))
                    self.latest = tick.time,frame
            except Exception as exc:
                self.latest = tick.time,empty('missing')
                self.engine.key = None
                if self.error is None:
                    self.error = f'{type(exc).__name__}: {exc}'
                    print('[strategy] '+self.error)

    def note(self,call):
        self.calls.append(call)
        if self.log:
            try:
                with open(self.log,'a',encoding='utf8') as file:
                    file.write(json.dumps(call,ensure_ascii=False)+'\n')
            except OSError as exc:
                self.log = None
                print(f'[engineer] no record of the calls: {exc}')

    def current(self):
        item = self.latest
        if not item:
            return empty('waiting')
        stamp,frame = item
        age = time.time()-stamp
        plan_age = (frame['tick']-frame['issued'])/60 if frame.get('issued') is not None else 0
        return dict(frame,stamp=stamp,race=self.race,calls=tuple(self.calls)) if 0<=age and age+plan_age<=LIMIT else empty('stale')

    def close(self):
        self.done.set()
        self.thread.join(timeout=1)
