"""Calibrate two independent return points from one earlier stop.

python -m engineer.replay.pit_reference OLD.ibt NEW.json
Single observations are conditional service scenarios, not confidence bounds.
"""
import argparse
import json
from pathlib import Path
from statistics import median

from engineer.strategy.pitloss import Course, usable, loss
from telemetry.recordings import read_ibt


def reference(meta, data, visit_index=0):
    course = Course(data, meta)
    stops = [v for v in course.visits if usable(v)]
    if not 0 <= visit_index < len(stops):
        raise ValueError('no such serviced stop')
    v = stops[visit_index]
    result = loss(data, course, v)
    if result['loss'] is None or result['yellow'] or result['damaged'] or v['repair'] or v['optional_repair']:
        raise ValueError('insufficient comparable laps or abnormal stop')
    start, finish = v['begin'], v['end']
    first = result['first']
    end_lane = float(course.way[finish] % 1)
    distance = (result['second'] - end_lane) % 1
    if not 0 < distance < .5:
        raise ValueError('invalid return section')
    points = {}
    # Leave the immediate lane-end discontinuity behind. These are proxies
    # until the merge and first bottleneck have been checked for the layout.
    for name, share in [('B', (end_lane + distance/5) % 1), ('C', result['second'])]:
        before = course.crossings(first)
        after = course.crossings(share)
        i, j = int(before[before <= start][-1]), int(after[after >= finish][0])
        if (course.step[i:j+1] != 1).any() or course.reset[i:j+1].any():
            raise ValueError('interrupted stop')
        clean = course.clean(first, share, course.session[start])
        if len(clean) < 3:
            raise ValueError('insufficient clean passages')
        passage = course.seconds((i, j), first, share)
        points[name] = dict(share=share, metres_after_lane=(share-end_lane)%1 * course.length,
                            normal=median(clean), clean=len(clean), passage=passage,
                            loss=passage-median(clean))
    return dict(source_tick=int(course.tick[start]), track=meta['TrackName'],
                car=meta['CarScreenName'], entry=first, lane_end=end_lane, points=points,
                standing=result['standing'], tyres=result['tyres'], litres=result['litres'],
                rate=result['rate'], observations=1)


def scenarios(field, ref, track, car, service_delta=0., uncertainty=0.):
    """What-if only. Each delay uses the same service, opponents stay out."""
    if (track, car) != (ref['track'], ref['car']):
        raise ValueError('wrong layout or car')
    if ref['standing'] + service_delta < 0:
        raise ValueError('negative stand time')
    return {name: field.options(ref['entry'], p['share'], p['loss']+service_delta, uncertainty)
            for name, p in ref['points'].items()}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ibt', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--index', type=int, default=0)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.ibt.resolve().parent):
        parser.error('write outside telemetry folder')
    result = reference(*read_ibt(args.ibt), args.index)
    with args.output.open('x', encoding='utf8') as stream:
        json.dump(result, stream, indent=2, allow_nan=False)

