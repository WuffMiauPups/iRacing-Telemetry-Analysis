"""Read-only Ferrari / Monza strategy frames, shared between replay and live."""
from collections import deque
import json
import math
from pathlib import Path
import queue
import threading
import time

from engineer.strategy.field import Field
from engineer.strategy.monza_window import Entries, project
from engineer.strategy.pitloss import YELLOW
from engineer.strategy.relative import Relative
from engineer.strategy.shadow import FIELDS, OPTIONAL
from engineer.strategy.live import LIMIT
from engineer.replay.pit_reference import scenarios

ROOT = Path(__file__).resolve().parents[2] / 'AI_Development'
REPLAY = ROOT/'LS07'/'Monza.json'
CHANNELS = (*FIELDS,*OPTIONAL,'Lap','FuelLevel','SessionTimeRemain','PitSvFuel','PitSvFlags',
            'CarIdxClassPosition','OnPitRoad','LapDistPct','IsOnTrack','PitRepairLeft','PitOptRepairLeft')
CAUTION = 0x4000 | 0x8000  # irsdk_Flags: caution, caution waving; the rest of YELLOW is local
REPAIR = 0x100000          # irsdk_Flags: the car has to be repaired
BLACK = 0x10000            # irsdk_Flags: a penalty to serve; no channel tells which or how long
DISQUALIFY = 0x20000       # irsdk_Flags; furled (0x80000) is a warning and changes nothing


def reference():
    return json.loads((ROOT/'LS04_Monza.json').read_text(encoding='utf-8-sig'))


def empty(reason):
    return {'status':reason,'plans':[]}


def num(value):
    return round(float(value),3) if math.isfinite(value) and value>=0 else None


class Driver:
    def __init__(self, track, car, numbers, hz=60):
        self.ref = reference()
        if (track,car) != (self.ref['track'],self.ref['car']) or hz!=60:
            raise ValueError('unsupported vehicle, circuit or sample rate')
        self.numbers = dict(numbers)
        self.hz = hz
        self.key = None

    def reset(self):
        self.field = Field(self.hz)
        self.entries = Entries()
        self.relative = Relative(self.hz)
        self.uses = deque(maxlen=3)
        self.line = self.last = self.issued = self.plan_key = None
        self.plans = []
        self.bad = False
        self.repair = self.slow = False  # during the stop
        self.approach = self.stop = self.exit_tick = None
        self.void = None  # why there is no forecast for this stop
        self.measured = {}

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
                    if 75 <= (tick-start)/self.hz <= 165 and 0<initial-fuel<10:
                        self.uses.append(initial-fuel)
                self.line = (tick,fuel) if fuel is not None else None
                self.bad = False
        self.bad |= bool(yellow or row['OnPitRoad'] or not row['IsOnTrack'])
        self.last = tick,x,fuel
        return sum(a*b for a,b in zip(self.uses,(1,2,3)))/6 if len(self.uses)==3 else None

    def build(self,added):
        ref = self.ref
        if added is None or added<=0 or ref['tyres'] or ref['rate']<=0:
            return []
        delta = (added-ref['litres'])/ref['rate']
        if delta + ref['standing'] < 0:
            return []
        options = scenarios(self.field,ref,ref['track'],ref['car'],delta)
        risks = project(self.field.traffic,self.field.blind,self.entries,options,ref['entry'])
        plans = []
        for delay,(b,c) in enumerate(zip(options['B'],options['C'])):
            if b[1] is None or c[1] is None:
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
            plans.append(dict(lap=int(b[1]['place']),rank=[best,worst+int(absent)],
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
        self.entries.feed(row)
        self.relative.feed(row)
        use = self.fuel(row,tick)
        pit = bool(row['OnPitRoad'])
        added = num(row['PitSvFuel'])
        service = int(row['PitSvFlags'])
        if not service & 16:
            added = 0.
        x = float(row['LapDistPct'])
        flags = int(row['SessionFlags'])
        # Black stays on through pit road and goes out just after it.
        penalty = 'disqualified' if flags & DISQUALIFY else 'black' if flags & BLACK else None
        reason = (penalty if penalty else
                  'repair' if not pit and (flags & REPAIR or row['PitRepairLeft']>0) else
                  'caution' if flags & CAUTION else None)
        state = ('finish' if int(row['SessionState'])==5 else
                 'pit' if pit else 'waiting' if not row['IsOnTrack'] or not -.001<=x<=1 else
                 reason if reason else
                 'no_service' if not added else 'tyres' if service & 15 else 'running')
        window = (state,added,service,int(row['Lap']),x>=self.ref['entry'])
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
        elif not pit and x<self.ref['entry']:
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
        if (self.stop and self.exit_tick and previous and not lost and 0<=previous[1]<x
                and x-previous[1]<.01):
            mark = next((name for name,pt in self.ref['points'].items()
                         if previous[1]<pt['share']<=x and name not in self.measured),None)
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
        if state=='running' and x < self.ref['entry'] and plans:
            self.approach = dict(tick=tick,plan=plans[0],yellow=bool(flags & YELLOW))
        if mark:
            self.measured[mark] = dict(front=neighbor('ahead'),back=neighbor('behind'))
        review = dict(plan=self.stop['plan'],actual=dict(self.measured),repair=self.repair,yellow=self.slow) if self.stop and not plans else None
        status = penalty if state=='finish' and penalty else self.void if state=='pit' and not review and self.void else state
        return dict(status=status,review=review,tick=tick,lap=int(row['Lap']),share=num(x),pos=int(row['CarIdxClassPosition'][own]),
                    own=self.name(own),remaining=num(row['SessionTimeRemain']),fuel=fuel,
                    added=added,use=num(use) if use else None,front=neighbor('ahead'),back=neighbor('behind'),
                    beside_front=beside('ahead'),beside_back=beside('behind'),yellow=bool(flags & YELLOW),
                    missing=len(known-{own}),plans=plans,issued=self.issued)


class LiveDriver:
    """Bounded secondary consumer. No analysis work on the capture thread."""
    def __init__(self, engine, session):
        self.engine = engine
        self.session = session
        self.queue = queue.Queue(120)
        self.latest = None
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
                row = {k:tick.layout.value(tick.data,k) for k in CHANNELS}
                if row['SessionNum']!=self.session:
                    self.latest = None
                    continue
                frame = self.engine.feed(row)
                if frame is not None:
                    self.latest = tick.time,frame
            except Exception:
                self.latest = tick.time,empty('missing')
                self.engine.key = None

    def current(self):
        item = self.latest
        if not item:
            return empty('waiting')
        stamp,frame = item
        age = time.time()-stamp
        plan_age = (frame['tick']-frame['issued'])/60 if frame.get('issued') is not None else 0
        return dict(frame,stamp=stamp) if 0<=age and age+plan_age<=LIMIT else empty('stale')

    def close(self):
        self.done.set()
        self.thread.join(timeout=1)
