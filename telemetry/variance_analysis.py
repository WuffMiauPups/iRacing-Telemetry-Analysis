"""Brake-point and throttle-release consistency analysis.

For each lap, find the LapDistPct where the driver starts braking at each corner
(brake rising edge above 10%) and where they release throttle (throttle falling
edge below 90%). Cluster across laps by pct proximity — each cluster ≈ one corner.
Report per-corner min/max/mean/std of event positions.

Note: per _load_and_group_laps, Throttle and Brake are already scaled to 0–100.
"""

import os
import numpy as np

from telemetry import theme


BRAKE_THRESHOLD_PCT = 3.0        # Brake > 3% = "applied" (catches trail/rotation brushes)
THROTTLE_RELEASE_PCT = 90.0      # Throttle < 90% = "released"
STEERING_THRESHOLD_RAD = 0.2     # |SteeringWheelAngle| > ~11° = turning in
CLUSTER_EPSILON = 0.015          # 1.5% of lap distance ≈ same corner


def detect_brake_points(lap_ticks, threshold=BRAKE_THRESHOLD_PCT):
    """Rising-edge pcts where Brake crosses above threshold."""
    events = []
    prev = 0.0
    for pct, v in lap_ticks:
        b = v.get('Brake')
        if b is None:
            continue
        if prev <= threshold < b:
            events.append(pct)
        prev = b
    return events


BRAKE_ZONE_THRESHOLD_PCT = 10.0  # Brake > 10% = a real braking zone, not a brush
BRAKE_ZONE_MERGE_GAP = 0.01      # Zones closer than 1% of the lap are one corner
BRAKE_ZONE_MAX_EXIT = 0.08       # Look at most 8% of the lap ahead for the exit
FULL_THROTTLE_PCT = 95.0         # Throttle >= 95% = back on power, corner done


def detect_brake_zones(lap_ticks, threshold=BRAKE_ZONE_THRESHOLD_PCT):
    """Braking zones of one lap, each with the corner exit that follows it.

    Returns a list of dicts sorted by position, all values in LapDistPct
    (0–1):
        start  where the brake is first applied
        end    where the brake is released
        exit   where the driver is back on full throttle (corner done);
               capped at BRAKE_ZONE_MAX_EXIT past `end` and at the next
               zone's start
    """
    zones = []
    start = None
    last_pct = None
    for pct, v in lap_ticks:
        b = v.get('Brake')
        if b is None:
            continue
        if b > threshold:
            if start is None:
                start = pct
            last_pct = pct
        elif start is not None:
            zones.append([start, last_pct])
            start = None
    if start is not None:
        zones.append([start, last_pct])

    merged = []
    for zone in zones:
        if merged and zone[0] - merged[-1][1] <= BRAKE_ZONE_MERGE_GAP:
            merged[-1][1] = zone[1]
        else:
            merged.append(zone)

    result = []
    for i, (z_start, z_end) in enumerate(merged):
        limit = z_end + BRAKE_ZONE_MAX_EXIT
        if i + 1 < len(merged):
            limit = min(limit, merged[i + 1][0])
        z_exit = limit
        for pct, v in lap_ticks:
            if pct <= z_end:
                continue
            if pct >= limit:
                break
            t = v.get('Throttle')
            if t is not None and t >= FULL_THROTTLE_PCT:
                z_exit = pct
                break
        result.append({'start': z_start, 'end': z_end, 'exit': z_exit})
    return result


def detect_steering_events(lap_ticks, threshold=STEERING_THRESHOLD_RAD):
    """Rising-edge pcts where |SteeringWheelAngle| crosses above threshold.

    Direction-agnostic (abs) so left and right turn-ins are treated the same.
    Default 0.2 rad (~11°) is big enough to ignore straight-line corrections
    and catches the turn-in point of every real corner, including gentle
    sweepers.
    """
    events = []
    prev = 0.0
    for pct, v in lap_ticks:
        s = v.get('SteeringWheelAngle')
        if s is None:
            continue
        s_abs = abs(s)
        if prev <= threshold < s_abs:
            events.append(pct)
        prev = s_abs
    return events


def detect_throttle_releases(lap_ticks, threshold=THROTTLE_RELEASE_PCT):
    """Falling-edge pcts where Throttle crosses below threshold."""
    events = []
    prev = None
    for pct, v in lap_ticks:
        t = v.get('Throttle')
        if t is None:
            continue
        if prev is not None and prev >= threshold > t:
            events.append(pct)
        prev = t
    return events


def cluster_events_across_laps(events_per_lap, epsilon=CLUSTER_EPSILON):
    """Cluster events by pct proximity.

    events_per_lap: dict lap_num -> list[float] of pcts
    Returns: list of dicts [{mean, std, min, max, n_laps, per_lap: {lap: pct}}]
    sorted by mean pct ascending.
    """
    flat = []
    for lap_num, pcts in events_per_lap.items():
        for p in pcts:
            flat.append((p, lap_num))
    if not flat:
        return []

    flat.sort(key=lambda x: x[0])

    clusters = []
    current = [flat[0]]
    for p, lap_num in flat[1:]:
        if p - current[-1][0] <= epsilon:
            current.append((p, lap_num))
        else:
            clusters.append(current)
            current = [(p, lap_num)]
    clusters.append(current)

    # Only report clusters with 2+ laps (otherwise it's a one-off noise)
    result = []
    for c in clusters:
        pcts = [p for p, _ in c]
        per_lap = {}
        for p, ln in c:
            # If a lap has multiple events in the same cluster, keep the earliest
            if ln not in per_lap or p < per_lap[ln]:
                per_lap[ln] = p
        if len(per_lap) < 2:
            continue
        arr = np.array(list(per_lap.values()))
        result.append({
            'mean': float(arr.mean()),
            'std': float(arr.std()),
            'min': float(arr.min()),
            'max': float(arr.max()),
            'n_laps': len(per_lap),
            'per_lap': per_lap,
        })
    return result


def build_variance_figure(brake_clusters, throttle_clusters,
                            steering_clusters=None, figure=None):
    """Render brake / throttle / steering variance charts onto a Figure
    (OO API, any backend).

    If `figure` is provided, draws into it (Qt embedding); otherwise makes
    a new one (PNG export). Returns None if all cluster lists are empty.

    `steering_clusters` is optional for backward compat — older callers
    that pre-date the corner-detection feature still work.
    """
    from matplotlib.figure import Figure
    from matplotlib.ticker import MaxNLocator

    steering_clusters = steering_clusters or []
    if not brake_clusters and not throttle_clusters and not steering_clusters:
        return None

    if figure is None:
        figure = Figure(figsize=(18, 12))
    else:
        figure.clear()
    theme.figure(figure)
    panels = [(brake_clusters, theme.LOSS, 'Bremspunkte'), (throttle_clusters, theme.GAIN, 'Lupfer: Gas unter 90 %'),
              (steering_clusters, theme.OTHER, 'Einlenkpunkte')]
    number = lambda value, digits: f'{value:.{digits}f}'.replace('.', ',')
    reach = max(max(c['max'] - c['mean'], c['mean'] - c['min']) for clusters, _, _ in panels for c in clusters)
    axes = figure.subplots(len(panels), 1, sharey=True)
    for ax, (clusters, color, title) in zip(axes, panels):
        theme.axes(ax, grid='y')
        theme.title(ax, title)
        ax.set_ylim(-reach * 115, reach * 135)
        ax.yaxis.set_major_locator(MaxNLocator(5))
        ax.yaxis.set_major_formatter(lambda y, _: f'{y:+.1f}'.replace('.', ',') if round(y, 6) else '0')
        if not clusters:
            ax.set_xticks([])
            ax.text(0.5, 0.5, 'In keiner Kurve oft genug an derselben Stelle', color=theme.MUTED, ha='center',
                    va='center', transform=ax.transAxes, fontsize=10)
            continue
        for x, c in enumerate(clusters):
            low, high, spread = ((v * 100) for v in (c['min'] - c['mean'], c['max'] - c['mean'], c['std']))
            ax.plot([x, x], [low, high], color=color, alpha=.55, linewidth=1.6, solid_capstyle='round')
            ax.plot([x, x], [-spread, spread], color=color, linewidth=9, solid_capstyle='butt')
            ax.plot([x - .1, x + .1], [0, 0], color=theme.INK, linewidth=1.4)
            ax.text(x, high + reach * 7, '±' + number(spread, 2), color=theme.TEXT, ha='center', va='bottom',
                    fontsize=8.5)
        ax.set_xlim(-.6, len(clusters) - .4)
        most = max(c['n_laps'] for c in clusters)
        ax.set_xticks(range(len(clusters)), [f"{number(c['mean'] * 100, 1)} %" + (
            f"\n{c['n_laps']} Rd." if c['n_laps'] < most else '') for c in clusters])
    figure.text(.012, .985, 'Streuung von Runde zu Runde in % der Strecke. Balken: üblich. '
                'Linie: frühester bis spätester Punkt.', color=theme.MUTED, fontsize=9.5, va='top')
    figure.tight_layout(rect=(0, 0, 1, .96), h_pad=1.8)
    return figure


def render_variance_plot(session_dir, brake_clusters, throttle_clusters,
                          steering_clusters=None):
    """Write brake_throttle_variance.png to disk. Thin wrapper over
    build_variance_figure."""
    fig = build_variance_figure(brake_clusters, throttle_clusters,
                                  steering_clusters=steering_clusters)
    if fig is None:
        return None
    out_path = os.path.join(session_dir, 'brake_throttle_variance.png')
    fig.savefig(out_path, dpi=150, facecolor=fig.get_facecolor(),
                 edgecolor='none', bbox_inches='tight')
    return out_path
