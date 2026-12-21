"""Passive single-race Monza recorder. No controls, UI, or simulator writes."""
import time, json, os, sys, traceback
from pathlib import Path
import irsdk
from telemetry.tick_source import TickReader
from engineer.replay.ledger import evaluate
from engineer.strategy.shadow import FIELDS, OPTIONAL
from engineer.strategy.relative import record_relative
from engineer.replay.pit_reference import scenarios
from engineer.strategy.monza_window import Entries, project, watch

root = Path(__file__).resolve().parents[2]/'AI_Development'
out = root/'LS06'/sys.argv[1]
out.mkdir(parents=True, exist_ok=False)
ref = json.loads((root/'LS04_Monza.json').read_text(encoding='utf-8-sig'))
ir = irsdk.IRSDK()
reader = TickReader()
state = {}
entries = Entries()
stats = dict(ticks=0, forecasts=0, scenarios=0, phase='waiting')
start = time.monotonic()


def status():
    stats.update(lost=reader.lost, elapsed=round(time.monotonic()-start,1))
    (out/'health.json').write_text(json.dumps(stats), encoding='utf8')


def rows():
    last = last_report = time.monotonic()
    current = None
    race = None
    previous = None
    while time.monotonic()-start < 3900 and time.monotonic()-last < 30:
        for tick in reader.drain():
            last = time.monotonic()
            value = lambda k: tick.layout.value(tick.data,k)
            num = int(value('SessionNum'))
            if num != current:
                if race is not None:
                    continue
                sessions = (ir['SessionInfo'] or {}).get('Sessions', [])
                if num < 0 or num >= len(sessions):
                    continue
                kind = sessions[num]['SessionType']
                current = num
                stats.update(session=num, kind=kind)
                if kind=='Race':
                    race = num
                    stats['phase']='connected'
            if last-last_report >= 2:
                status()
                last_report = last
            if race is None:
                continue
            row = {k:value(k) for k in (*FIELDS, *OPTIONAL) if k in tick.layout}
            state.update({k:value(k) for k in ('Lap','LapDistPct','FuelLevel','SessionTimeRemain',
                                               'PitSvFuel','PitSvFlags','OnPitRoad','IsOnTrack') if k in tick.layout})
            state['received']=tick.time
            stats.update(ticks=stats['ticks']+1, tick=row['SessionTick'], sim=row['SessionState'],
                         lap=state['Lap'], fuel=state['FuelLevel'], remaining=state['SessionTimeRemain'])
            if row['SessionState']==4:
                stats['phase']='racing'
            if row['SessionState']>=5 and stats['phase']=='racing':
                stats['phase']='checkered'
            yield row
            current_share = state.get('LapDistPct', -1)
            finished = (row['SessionFlags'] & 1 and previous is not None and
                        .9 < previous <= 1 and -.001 <= current_share < .1)
            previous = current_share
            if stats['phase']=='checkered' and (row['SessionState']>=6 or finished):
                return
        time.sleep(.012)


def capture(field):
    t = field.traffic
    delay = time.time()-state['received']
    options = {}
    adjusted = {}
    if delay < 3 and state.get('IsOnTrack') and not state['OnPitRoad']:
        options = scenarios(field, ref, track, car)
        if state.get('PitSvFuel',0)>0:
            adjusted = scenarios(field,ref,track,car,(state['PitSvFuel']-ref['litres'])/ref['rate'])
    risks = project(t, field.blind, entries, adjusted or options, ref['entry'])
    write(sim,dict(traffic_windows=risks, session=field.session, epoch=field.epoch, tick=t.tick, simulation=True,
                   service=ref, options=options, fuel_only=adjusted, inputs=state, delay=delay))
    stats['scenarios']+=1
    for f in (sim, forecasts, observed):
        f.flush()


def write(stream,obj):
    stream.write(json.dumps(obj,allow_nan=False)+'\n')


def publish(obj):
    stats['forecasts']+=1
    write(forecasts,obj)


try:
    if not ir.startup() or not ir.is_connected:
        raise RuntimeError('No iRacing feed')
    track=ir['WeekendInfo']['TrackName']
    drivers=ir['DriverInfo']
    car=next(x['CarScreenName'] for x in drivers['Drivers'] if x['CarIdx']==drivers['DriverCarIdx'])
    stats.update(car=car,track=track)
    if track!=ref['track'] or car!=ref['car']:
        raise RuntimeError((track,car))
    reader.start()
    status()
    with (out/'forecast.jsonl').open('x') as forecasts, (out/'outcome.jsonl').open('x') as observed, (out/'scenarios.jsonl').open('x') as sim:
        with (out/'relative.jsonl').open('x', encoding='utf8') as stream:
            feed = record_relative(rows(), stream, delay=lambda: time.time()-state['received'])
            with (out/'opponents.jsonl').open('x', encoding='utf8') as gate:
                monitored = watch(feed, entries, lambda r:write(gate,r))
                evaluate(monitored, publish, lambda r:write(observed,r), hook=capture)
    stats['phase']='closed'
except Exception:
    stats['phase']='failed'
    stats['error']=traceback.format_exc()
    raise
finally:
    reader.stop()
    ir.shutdown()
    status()

