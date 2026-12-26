"""Lap-by-lap telemetry analysis with overlay plots and consistency bands.

Reads the detailed telemetry CSV, groups by lap, resamples to track position,
and generates multi-channel overlay plots showing where you're fast/slow/inconsistent.
"""

import os
import sys
import numpy as np

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.gridspec import GridSpec

from telemetry import theme
from telemetry.lap_data import (
    CHANNELS,
    RESAMPLE_POINTS,
    load_and_group_laps as _load_and_group_laps,
    load_with_metadata,
    drop_fragments,
    filter_laps,
    lap_channel,
    lap_labels,
    lap_spread,
    resample,
    resample_lap as _resample_lap,
    find_best_lap,
    get_lap_times as _get_lap_times,
)
from telemetry.mini_sectors import lap_time_curve


def _legend(ax, count):
    ax.legend(loc='upper right', fontsize=7, ncol=min(count, 5), facecolor=theme.PANEL, edgecolor='none',
              labelcolor=theme.TEXT)


def _find_best_lap(_laps_data, lap_times):
    """Back-compat wrapper: older signature took (laps_data, lap_times)."""
    return find_best_lap(lap_times)


def generate_lap_analysis(session_dir, include_all=False):
    """Generate comprehensive lap overlay analysis plots.

    Creates:
    - lap_analysis.png: Multi-channel overlay with consistency bands
    - lap_delta_analysis.png: Delta-to-best-lap plots
    - mini_sectors.png: 21 mini-sector heatmap + theoretical best (best-effort)
    - brake_throttle_variance.png: Per-corner consistency (best-effort)

    Args:
        session_dir: Path to the session folder containing telemetry_detailed.csv
        include_all: If True, skip outlap/inlap/start/finish filtering.
    """
    csv_path = os.path.join(session_dir, 'telemetry_detailed.csv')
    if not os.path.exists(csv_path):
        return None

    # Load everything — laps dict, pit/flag metadata, race-flag bounds.
    laps_data, lap_meta, race_bounds = load_with_metadata(csv_path)
    if not laps_data:
        return None

    # Resolve session_type for filter semantics (from session_meta.json if
    # present, else parse from folder name like "..._Race" / "..._Practice").
    session_type = None
    try:
        from telemetry.session_meta import load_session_meta
        meta_file = load_session_meta(session_dir)
        if meta_file:
            session_type = meta_file.get('session_type')
    except Exception as e:
        print(f"[lap_analysis] loading session_meta: {e}", file=sys.stderr)
    if not session_type:
        folder = os.path.basename(os.path.normpath(session_dir))
        for suffix in ('Race', 'Qualify', 'Lone_Qualify', 'Practice',
                        'Offline_Testing', 'Time_Attack'):
            if folder.endswith('_' + suffix):
                session_type = suffix.replace('_', ' ')
                break

    # Drop laps with too little data first (pit laps, resets, aborted).
    sized = drop_fragments(laps_data, lap_meta)
    labels = lap_labels(sized, lap_meta)

    # Then apply outlap/inlap/start/finish filtering.
    valid_laps, skip_reasons = filter_laps(sized, lap_meta, race_bounds,
                                             session_type, include_all=include_all)

    if skip_reasons:
        print(f"[lap_analysis] skipped {len(skip_reasons)} lap(s): "
              + ", ".join(f"{labels[k]}={v}" for k, v in sorted(skip_reasons.items())))

    if len(valid_laps) < 1:
        print("[lap_analysis] no laps remain after filtering; "
              "call with include_all=True to bypass.",
              file=sys.stderr)
        return None

    lap_nums = sorted(valid_laps.keys())

    # Get lap times for labeling
    lap_times = _get_lap_times(session_dir)
    # Best among the laps that are actually analysed; a filtered-out lap
    # (e.g. the starting lap) cannot serve as the reference.
    best_lap = _find_best_lap(
        valid_laps, {k: v for k, v in lap_times.items() if k in valid_laps})

    # If no lap times available, just use the first valid lap as "best"
    if best_lap is None and lap_nums:
        best_lap = lap_nums[0]

    # The best lap stands out, the others go from dark to light in driving order
    n_laps = len(lap_nums)
    lap_colors = dict(zip(lap_nums, theme.laps(n_laps)))
    lap_colors[best_lap] = theme.YOU

    # --- Create figure ---
    # Main channels + consistency subplot for each
    active_channels = []
    for col, name, unit, inv in CHANNELS:
        if col == 'LapDeltaToBestLap':
            # The sim's own delta refers to the best lap at the time of
            # driving: not even the best lap of the recording ends at zero.
            curves = _delta_to_best(valid_laps, lap_times, best_lap)
        else:
            curves = {ln: lap_channel(valid_laps[ln], col) for ln in lap_nums}
        # Check if any lap has data for this channel
        curves = {ln: curve for ln, curve in curves.items() if len(curve[0]) >= 10}
        if curves:
            active_channels.append((col, name, unit, inv, curves))

    n_channels = len(active_channels)
    if n_channels == 0:
        return None

    # Each channel gets 2 rows: main plot (3 units) + consistency band (1 unit)
    fig = theme.figure(plt.figure(figsize=(18, 3.5 * n_channels)))

    gs = GridSpec(n_channels * 2, 1, height_ratios=[3, 1] * n_channels,
                  hspace=0.08)

    for ch_idx, (col, name, unit, inv, curves) in enumerate(active_channels):
        ax_main = fig.add_subplot(gs[ch_idx * 2])
        ax_band = fig.add_subplot(gs[ch_idx * 2 + 1], sharex=ax_main)

        for ax in [ax_main, ax_band]:
            theme.axes(ax)

        # --- Main overlay plot ---
        for lap_num, curve in curves.items():
            pcts, vals = resample(*curve)

            is_best = (lap_num == best_lap)
            color = lap_colors[lap_num]
            lw = 2.5 if is_best else 0.8
            alpha = 1.0 if is_best else 0.5
            zorder = 10 if is_best else 1

            # Label with lap time if available
            label = theme.lap(labels[lap_num], lap_times.get(lap_num), *['beste Runde'] * is_best)

            ax_main.plot(pcts, vals, color=color, linewidth=lw,
                        alpha=alpha, zorder=zorder, label=label)

        if inv:
            ax_main.invert_yaxis()

        # Y label
        unit_str = f' [{unit}]' if unit else ''
        ax_main.set_ylabel(f'{name}{unit_str}', fontsize=10)

        # Legend (compact, outside)
        if ch_idx == 0:
            _legend(ax_main, n_laps)

        # Hide x labels on main plot (shared with band below)
        ax_main.tick_params(labelbottom=False)

        # --- Consistency band ---
        band_pcts, std_vals = lap_spread(curves.values())
        if np.isfinite(std_vals).any():
            band_pcts = band_pcts * 100

            # Plot standard deviation as colored band
            ax_band.fill_between(band_pcts, 0, std_vals,
                                color=theme.OTHER, alpha=0.35, linewidth=0)
            ax_band.plot(band_pcts, std_vals, color=theme.OTHER, linewidth=0.8)

            ax_band.set_ylabel('Streuung', fontsize=8)
            ax_band.set_ylim(bottom=0)

            # Mark high-inconsistency zones, the worst 15 % of the track
            common_pcts = np.linspace(0, 100, RESAMPLE_POINTS)
            std_vals = np.interp(common_pcts, band_pcts, std_vals)
            threshold = np.nanpercentile(std_vals, 85)
            high_std_mask = std_vals > threshold
            if any(high_std_mask):
                ax_band.fill_between(common_pcts, 0, std_vals,
                                    where=high_std_mask,
                                    color=theme.LOSS, alpha=0.8, linewidth=0)
        else:
            ax_band.set_ylabel('Streuung', fontsize=8)
            ax_band.text(0.5, 0.5, 'Zu wenige Runden für eine Streuung',
                        color=theme.MUTED, ha='center', fontsize=8,
                        transform=ax_band.transAxes)

        # X label only on bottom
        if ch_idx == n_channels - 1:
            ax_band.set_xlabel('Position auf der Strecke in %', fontsize=11)
        else:
            ax_band.tick_params(labelbottom=False)

    # --- Title ---
    fig.suptitle('Alle Runden im Vergleich', color=theme.INK, fontsize=16, y=0.9)

    # Save
    output_path = os.path.join(session_dir, 'lap_analysis.png')
    plt.savefig(output_path, dpi=150, facecolor=fig.get_facecolor(),
                edgecolor='none', bbox_inches='tight')
    plt.close(fig)

    # --- Generate delta-to-best plot ---
    _generate_delta_plot(session_dir, valid_laps, lap_nums, best_lap,
                         lap_colors, lap_times, labels)

    # --- Mini-sector analysis ---
    try:
        from telemetry.mini_sectors import (
            compute_lap_sectors, compute_theoretical_best, render_sector_plot,
        )
        # Pass the full LapTime so sector 0 and sector 20 anchor correctly
        # at the S/F line (t=0 and t=LapTime respectively). lap_times keys
        # are 0-based tick-data lap numbers (see lap_data.get_lap_times).
        laps_sectors = {ln: compute_lap_sectors(valid_laps[ln],
                                                 lap_time=lap_times.get(ln))
                        for ln in lap_nums}
        tb_total, donors = compute_theoretical_best(laps_sectors)
        render_sector_plot(session_dir, laps_sectors, lap_times, best_lap,
                            tb_total, donors, labels)
        if tb_total is not None:
            mins = int(tb_total // 60)
            secs = tb_total - mins * 60
            print(f"[lap_analysis] Theoretische Bestzeit: {mins}:{secs:05.2f}  "
                  f"(Sektor-Donors: {' '.join(labels[d] for d in donors)})")
    except Exception as e:
        print(f"[lap_analysis] mini_sectors failed: {e}", file=sys.stderr)

    # --- Brake / throttle / steering variance analysis ---
    try:
        from telemetry.variance_analysis import (
            detect_brake_points, detect_throttle_releases, detect_steering_events,
            cluster_events_across_laps, render_variance_plot,
        )
        brake_events = {ln: detect_brake_points(valid_laps[ln]) for ln in lap_nums}
        throttle_events = {ln: detect_throttle_releases(valid_laps[ln]) for ln in lap_nums}
        steering_events = {ln: detect_steering_events(valid_laps[ln]) for ln in lap_nums}
        brake_clusters = cluster_events_across_laps(brake_events)
        throttle_clusters = cluster_events_across_laps(throttle_events)
        steering_clusters = cluster_events_across_laps(steering_events)
        render_variance_plot(session_dir, brake_clusters, throttle_clusters,
                              steering_clusters=steering_clusters)
    except Exception as e:
        print(f"[lap_analysis] variance_analysis failed: {e}", file=sys.stderr)

    return output_path


def _delta_to_best(laps, lap_times, best_lap):
    """Time delta of every lap to the best one: {lap: (positions, seconds)}.

    Taken from the laps' own clocks, so a lap whose clock did not run is missing.
    """
    curves = {}
    for lap, ticks in laps.items():
        pcts, seconds = lap_time_curve(ticks, lap_time=lap_times.get(lap))
        if pcts is not None and (pcts[0] == 0 or pcts[-1] == 1):
            curves[lap] = pcts, seconds

    deltas = {}
    if best_lap in curves:
        for lap, (pcts, seconds) in curves.items():
            delta = seconds - np.interp(pcts, *curves[best_lap], left=np.nan, right=np.nan)
            shared = np.isfinite(delta)
            deltas[lap] = np.array(pcts)[shared], delta[shared]
    return deltas


def _generate_delta_plot(session_dir, valid_laps, lap_nums, best_lap,
                         lap_colors, lap_times, labels):
    """Generate a separate plot showing time delta to best lap at each track position.

    For each channel, calculates: value_this_lap - value_best_lap
    This shows exactly WHERE and HOW MUCH each lap differs from the best.
    """
    if best_lap is None or best_lap not in valid_laps:
        return

    # Resample best lap for all channels
    best_data = {}
    best_pcts = None
    for col, name, unit, inv in CHANNELS:
        pcts, vals = _resample_lap(valid_laps[best_lap], col)
        if pcts is not None:
            best_data[col] = vals
            if best_pcts is None:
                best_pcts = pcts

    if not best_data or best_pcts is None:
        return

    # Focus on the most insightful delta channels
    delta_channels = [
        ('Speed_kmh',    'Speed Delta',   'km/h'),
        ('Throttle',     'Gas Delta',     '%'),
        ('Brake',        'Bremse Delta',  '%'),
    ]

    fig, axes = plt.subplots(len(delta_channels), 1, figsize=(18, 3 * len(delta_channels)),
                              sharex=True)
    theme.figure(fig)

    if len(delta_channels) == 1:
        axes = [axes]

    for ch_idx, (col, name, unit) in enumerate(delta_channels):
        ax = axes[ch_idx]
        theme.axes(ax)

        if col not in best_data:
            continue

        best_vals = best_data[col]

        for lap_num in lap_nums:
            if lap_num == best_lap:
                continue  # Best lap delta to itself = 0, skip

            pcts, vals = _resample_lap(valid_laps[lap_num], col)
            if pcts is None:
                continue

            # Resample to match best lap's pct grid; nothing where the lap
            # was not driven
            vals_aligned = np.interp(best_pcts, pcts, vals, left=np.nan, right=np.nan)
            delta = vals_aligned - best_vals

            ax.plot(best_pcts, delta, color=lap_colors[lap_num], linewidth=1.0,
                   alpha=0.7, label=theme.lap(labels[lap_num], lap_times.get(lap_num)))

        # Zero line (= best lap)
        ax.axhline(y=0, color=theme.YOU, linewidth=1.5,
                   label=theme.lap(labels[best_lap], None, 'beste Runde'))

        ax.set_ylabel(f'{name} [{unit}]', fontsize=10)

        if ch_idx == 0:
            _legend(ax, len(lap_nums))

    axes[-1].set_xlabel('Position auf der Strecke in %', fontsize=11)

    fig.suptitle(f'Unterschied zur besten Runde, {labels[best_lap]}', color=theme.INK, fontsize=16, y=0.93)

    output_path = os.path.join(session_dir, 'lap_delta_analysis.png')
    plt.savefig(output_path, dpi=150, facecolor=fig.get_facecolor(),
                edgecolor='none', bbox_inches='tight')
    plt.close(fig)
