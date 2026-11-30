import os
import time

import config


# Default sector splits (3 equal sectors) — re-exported for backward compat.
DEFAULT_SECTOR_SPLITS = config.DEFAULT_SECTOR_SPLITS


def _fit_line(samples):
    """Least-squares line through (t, value) samples.

    Returns (slope, intercept, origin) with value ≈ intercept +
    slope * (t - origin), or None if all samples share one timestamp.
    Times are taken relative to the first sample to keep the sums small.
    """
    n = len(samples)
    origin = samples[0][0]
    mean_t = sum(t - origin for t, _ in samples) / n
    mean_v = sum(v for _, v in samples) / n
    sxx = sum((t - origin - mean_t) ** 2 for t, _ in samples)
    if sxx <= 0:
        return None
    sxy = sum((t - origin - mean_t) * (v - mean_v) for t, v in samples)
    slope = sxy / sxx
    return slope, mean_v - slope * mean_t, origin


def _unwrap_est_gap(est_diff, expected_gap, lap_time):
    """Resolve the whole-lap ambiguity of an EstTime difference.

    CarIdxEstTime restarts at the S/F line, so the raw difference of two
    cars is only known modulo one lap. `expected_gap` (signed, from lap
    progress) is coarse but unambiguous; shift the fine `est_diff` by the
    number of whole laps that brings it closest to that.
    """
    if lap_time is None or lap_time <= 0:
        return est_diff
    return est_diff + round((expected_gap - est_diff) / lap_time) * lap_time


def _safe_idx(arr, i):
    """Return arr[i] if the index is valid, else None.

    Defensive helper for the iRacing CarIdx* arrays. The arrays are normally
    long enough, but during session changes / connection re-init they can be
    shorter than expected, return None entries, or briefly be wrong types.
    """
    if arr is None:
        return None
    try:
        v = arr[i]
    except (IndexError, TypeError):
        return None
    return v


class SectorTracker:
    """Tracks sector times for all cars by monitoring CarIdxLapDistPct.

    A sector boundary is almost never hit exactly on a sample, so the
    crossing time is linearly interpolated between the two samples either
    side of it. Sector times are therefore accurate to a few milliseconds
    regardless of the polling rate, instead of being quantised to it.

    `completed_sectors[i]` is always the time of sector i of the current
    lap: a sector is only recorded when its start was observed and all
    earlier sectors of the lap were timed too.
    """

    def __init__(self, sector_splits=None):
        self.sector_splits = sector_splits or DEFAULT_SECTOR_SPLITS
        self.num_sectors = len(self.sector_splits)
        # Per car_idx tracking state
        self._tracking = {}

    def _init_car(self, car_idx, lap_dist_pct, now):
        """Start tracking a car at its current position.

        The car is somewhere inside a sector, so that sector's start time is
        unknown until the next boundary is crossed.
        """
        self._tracking[car_idx] = {
            'last_pct': lap_dist_pct,
            'last_time': now,
            'current_sector': self._get_sector_index(lap_dist_pct),
            'sector_start_time': None,
            'completed_sectors': [],
            'last_lap_sectors': [],
        }

    def _get_sector_index(self, pct):
        """Determine which sector a track percentage falls into."""
        for i, boundary in enumerate(self.sector_splits):
            if pct < boundary:
                return i
        return self.num_sectors - 1

    def _crossing_time(self, state, left_sector, lap_dist_pct, now):
        """Interpolate when the car crossed the end of `left_sector`."""
        prev_pct = state['last_pct']
        prev_time = state['last_time']
        if left_sector == self.num_sectors - 1:
            boundary = 1.0  # start/finish line
        else:
            boundary = self.sector_splits[left_sector]
        # Unwrap the S/F line (0.99 -> 0.01 becomes 0.99 -> 1.01).
        pct = lap_dist_pct if lap_dist_pct >= prev_pct else lap_dist_pct + 1.0
        span = pct - prev_pct
        if span <= 0:
            return now
        frac = min(1.0, max(0.0, (boundary - prev_pct) / span))
        return prev_time + frac * (now - prev_time)

    @staticmethod
    def _reset_lap(state):
        """Forget the running lap — its sector starts are no longer known."""
        state['completed_sectors'] = []
        state['sector_start_time'] = None

    def update(self, car_idx, lap_dist_pct, lap_num, now=None):
        """Update sector tracking for a car.

        Call this each tick with the car's current lap distance percentage.
        `now` is the time of the sample in seconds; pass the sim's
        SessionTime when available so sector times are immune to polling
        jitter. Defaults to the wall clock.
        """
        if now is None:
            now = time.time()

        state = self._tracking.get(car_idx)
        if state is None:
            self._init_car(car_idx, lap_dist_pct, now)
            return

        current_sector = self._get_sector_index(lap_dist_pct)
        left_sector = state['current_sector']
        dt = now - state['last_time']
        # A clock that ran backwards (new session) or a long pause between
        # samples means the previous sample cannot be interpolated from.
        continuous = 0 <= dt <= config.SECTOR_MAX_SAMPLE_GAP_S

        # Detect sector boundary crossing
        if current_sector != left_sector:
            # Check for forward progression (not a teleport/reset)
            sequential = current_sector == (left_sector + 1) % self.num_sectors
            if sequential and continuous:
                crossed_at = self._crossing_time(state, left_sector,
                                                 lap_dist_pct, now)
                started_at = state['sector_start_time']
                if (started_at is not None
                        and len(state['completed_sectors']) == left_sector):
                    state['completed_sectors'].append(crossed_at - started_at)
                state['sector_start_time'] = crossed_at

                # Crossed start/finish: publish the lap if it is complete.
                if current_sector == 0:
                    if len(state['completed_sectors']) == self.num_sectors:
                        state['last_lap_sectors'] = state['completed_sectors']
                    state['completed_sectors'] = []
            else:
                # Non-sequential sector change (pit, reset, etc.)
                self._reset_lap(state)

            state['current_sector'] = current_sector
        elif not continuous:
            self._reset_lap(state)

        state['last_pct'] = lap_dist_pct
        state['last_time'] = now

    def get_last_lap_sectors(self, car_idx):
        """Get completed sector times for the last full lap."""
        if car_idx in self._tracking:
            return self._tracking[car_idx]['last_lap_sectors']
        return []

    def get_current_sectors(self, car_idx):
        """Get sector times completed so far in the current lap."""
        if car_idx in self._tracking:
            return self._tracking[car_idx]['completed_sectors']
        return []


class CatchCalculator:
    """Calculates time to catch car ahead / time to be caught by car behind.

    Pace estimation uses Exponential Moving Average (EMA):
        P_n = alpha * L_n + (1 - alpha) * P_(n-1)

    Where:
        P_n   = new pace estimate after lap n
        L_n   = lap time of lap n (latest)
        alpha = smoothing factor (0-1), higher = more reactive

    Plus live gap trend from CarIdxEstTime for mid-lap reactivity.

    Final delta = (lap_weight * ema_delta) + (live_weight * live_delta)
    """

    def __init__(self, alpha=None, lap_weight=None, live_weight=None):
        self.alpha = alpha if alpha is not None else config.EMA_ALPHA
        self.lap_weight = lap_weight if lap_weight is not None else config.LAP_WEIGHT
        self.live_weight = live_weight if live_weight is not None else config.LIVE_WEIGHT

        self._ema_pace = {}           # car_idx -> current EMA pace (single float)
        self._last_lap_num = {}       # car_idx -> last seen lap number
        self._lap_count = {}          # car_idx -> number of laps recorded
        self._rejected_laps = {}      # car_idx -> consecutive laps the filter dropped

        # Live gap tracking: (timestamp, gap) per car pair
        self._gap_history = {}
        self._gap_history_max = config.GAP_HISTORY_MAX

    def record_lap(self, car_idx, lap_num, lap_time):
        """Record a completed lap time and update the EMA pace.

        P_n = alpha * L_n + (1 - alpha) * P_(n-1)
        First lap: P_0 = L_0 (no history to smooth against)
        """
        if lap_time is None or lap_time <= 0:
            return

        last = self._last_lap_num.get(car_idx)
        if last is not None and lap_num == last:
            return

        self._last_lap_num[car_idx] = lap_num

        # Filter obviously broken laps BEFORE updating EMA.
        # Some sessions emit tiny/invalid lap times (pit reset, teleport, timing glitches).
        if lap_time < config.LAP_TIME_FILTER_MIN_S:
            return

        # Keep the existing slow-lap filter, and add a "too fast to be real" guard.
        if car_idx in self._ema_pace:
            ema = self._ema_pace[car_idx]
            is_outlier = (lap_time > ema * config.LAP_TIME_FILTER_MAX_FACTOR or
                          lap_time < ema * config.LAP_TIME_FILTER_MIN_FACTOR)
            if is_outlier:
                rejected = self._rejected_laps.get(car_idx, 0) + 1
                if rejected < config.LAP_FILTER_MAX_REJECTS:
                    self._rejected_laps[car_idx] = rejected
                    return  # Discard — don't let it poison the pace estimate
                # Several outliers in a row are not outliers: the pace has
                # changed for good (rain, damage, tyres). Without this the
                # estimate would stay frozen at the old pace forever.
                self._rejected_laps[car_idx] = 0
                self._ema_pace[car_idx] = lap_time
                self._lap_count[car_idx] = self._lap_count.get(car_idx, 0) + 1
                return
            self._rejected_laps[car_idx] = 0

        if car_idx not in self._ema_pace:
            # First lap — initialize EMA
            self._ema_pace[car_idx] = lap_time
            self._lap_count[car_idx] = 1
        else:
            # EMA update: P_n = alpha * L_n + (1 - alpha) * P_(n-1)
            self._ema_pace[car_idx] = (
                self.alpha * lap_time +
                (1 - self.alpha) * self._ema_pace[car_idx]
            )
            self._lap_count[car_idx] += 1

    def get_pace(self, car_idx):
        """Get the current EMA pace estimate for a car."""
        return self._ema_pace.get(car_idx)

    def record_gap(self, player_idx, other_idx, gap_seconds):
        """Record a live gap measurement for trend calculation."""
        if gap_seconds is None or gap_seconds <= 0:
            return

        key = (player_idx, other_idx)
        now = time.time()

        if key not in self._gap_history:
            self._gap_history[key] = []

        # Reject impossible one-sample spikes (commonly caused by S/F wrap in EstTime).
        if self._gap_history[key]:
            prev_t, prev_gap = self._gap_history[key][-1]
            dt = now - prev_t
            if 0 < dt <= 2.0:
                gap_rate = abs(gap_seconds - prev_gap) / dt
                if gap_rate > config.GAP_RATE_MAX:
                    return

        history = self._gap_history[key]
        history.append((now, gap_seconds))

        # The window is defined in time, not samples, so the trend covers the
        # same span whether gaps arrive at 1 Hz or 10 Hz.
        cutoff = now - config.GAP_HISTORY_WINDOW_S
        if history[0][0] < cutoff or len(history) > self._gap_history_max:
            history = [s for s in history if s[0] >= cutoff]
            self._gap_history[key] = history[-self._gap_history_max:]

    def get_live_delta_per_second(self, player_idx, other_idx):
        """How fast the gap is changing (seconds/second).

        Least-squares slope of the gap over the last GAP_HISTORY_WINDOW_S
        seconds, refitted once without outliers. Fitting a line through all
        samples is far less noisy than averaging sample-to-sample
        differences, which amplify measurement noise.
        Positive = gap shrinking (catching). Negative = gap growing.
        """
        key = (player_idx, other_idx)
        samples = self._gap_history.get(key)
        if not samples or len(samples) < 3:
            return None

        cutoff = time.time() - config.GAP_HISTORY_WINDOW_S
        recent = [(t, g) for t, g in samples if t >= cutoff]
        if len(recent) < 3:
            return None
        if recent[-1][0] - recent[0][0] < config.GAP_TREND_MIN_SPAN_S:
            return None  # too short a baseline for a meaningful trend

        fit = _fit_line(recent)
        if fit is None:
            return None
        slope, intercept, origin = fit

        # One robust pass: drop samples far off the line, then refit.
        residuals = [abs(g - (intercept + slope * (t - origin))) for t, g in recent]
        scale = 1.4826 * sorted(residuals)[len(residuals) // 2]
        limit = 3.0 * max(scale, config.GAP_TREND_MIN_NOISE_S)
        inliers = [s for s, r in zip(recent, residuals) if r <= limit]
        if 3 <= len(inliers) < len(recent):
            refit = _fit_line(inliers)
            if refit is not None:
                slope = refit[0]

        # Positive => catching (gap shrinking)
        rate = -slope
        # Ignore physically implausible rates from telemetry spikes.
        if abs(rate) > config.GAP_RATE_MAX:
            return None
        return rate

    def calc_catch_time(self, gap_seconds, player_idx, other_idx, my_pace, other_pace):
        """Calculate catch time using blended EMA pace + live gap trend.

        Returns dict with gap info, or None if insufficient data.
        """
        if gap_seconds is None or gap_seconds <= 0:
            return None

        # Source 1: EMA pace delta
        ema_delta_per_lap = None
        if my_pace is not None and other_pace is not None:
            ema_delta_per_lap = other_pace - my_pace  # positive = I'm faster

        # Source 2: Live gap trend
        live_delta_per_sec = self.get_live_delta_per_second(player_idx, other_idx)

        live_delta_per_lap = None
        if live_delta_per_sec is not None and my_pace is not None and my_pace > 0:
            live_delta_per_lap = live_delta_per_sec * my_pace

        # Blend
        if ema_delta_per_lap is not None and live_delta_per_lap is not None:
            blended = (self.lap_weight * ema_delta_per_lap +
                       self.live_weight * live_delta_per_lap)
        elif ema_delta_per_lap is not None:
            blended = ema_delta_per_lap
        elif live_delta_per_lap is not None:
            blended = live_delta_per_lap
        else:
            return {
                'laps_to_catch': None, 'seconds_to_catch': None,
                'gaining': False, 'per_lap_delta': 0.0,
                'live_delta_per_sec': None, 'gap': round(gap_seconds, 2),
            }

        # Safety clamp against rare outliers so the UI doesn't show nonsense
        # like +/- 80s per lap due to a single bad telemetry sample.
        blended = max(-config.DELTA_CLAMP, min(config.DELTA_CLAMP, blended))

        if abs(blended) < config.DELTA_DEADBAND:
            return {
                'laps_to_catch': None, 'seconds_to_catch': None,
                'gaining': False, 'per_lap_delta': round(blended, 3),
                'live_delta_per_sec': (round(live_delta_per_sec, 4)
                                       if live_delta_per_sec is not None else None),
                'gap': round(gap_seconds, 2),
            }

        laps_to_catch = gap_seconds / blended
        ref_pace = my_pace if my_pace and my_pace > 0 else 90
        seconds_to_catch = laps_to_catch * ref_pace if laps_to_catch > 0 else None

        return {
            'laps_to_catch': round(laps_to_catch, 1) if laps_to_catch > 0 else None,
            'seconds_to_catch': round(seconds_to_catch, 0) if seconds_to_catch and seconds_to_catch > 0 else None,
            'gaining': blended > 0,
            'per_lap_delta': round(blended, 3),
            'live_delta_per_sec': (round(live_delta_per_sec, 4)
                                       if live_delta_per_sec is not None else None),
            'gap': round(gap_seconds, 2),
        }


class TimingMonitor:
    """Reads lap times and positions, tracks cars ahead and behind."""

    def __init__(self, connection, sector_splits=None):
        self.conn = connection
        self.sector_tracker = SectorTracker(sector_splits)
        self.catch_calc = CatchCalculator()
        gap_mode = os.getenv('IRACING_GAP_MODE', config.GAP_MODE_DEFAULT).strip().lower()
        if gap_mode not in config.GAP_MODES_VALID:
            gap_mode = config.GAP_MODE_DEFAULT
        self._gap_mode = gap_mode

    def get_player_idx(self):
        return self.conn.get('PlayerCarIdx')

    def get_positions(self):
        """Return CarIdxPosition array."""
        return self.conn.get('CarIdxPosition')

    def find_car_at_position(self, positions, target_pos):
        """Find car_idx that has the given race position."""
        if positions is None:
            return None
        for car_idx, pos in enumerate(positions):
            if pos == target_pos and pos > 0:
                return car_idx
        return None

    def get_driver_name(self, car_idx):
        """Get driver name from cached DriverInfo."""
        try:
            drivers = self.conn.driver_info['Drivers']
            for d in drivers:
                if d['CarIdx'] == car_idx:
                    return d.get('UserName', f'#{car_idx}')
            return f'#{car_idx}'
        except (TypeError, KeyError):
            return f'#{car_idx}'

    def get_car_number(self, car_idx):
        """Get car number from cached DriverInfo."""
        try:
            drivers = self.conn.driver_info['Drivers']
            for d in drivers:
                if d['CarIdx'] == car_idx:
                    return d.get('CarNumber', '?')
            return '?'
        except (TypeError, KeyError):
            return '?'

    def update_sectors(self):
        """Update sector tracking for all relevant cars."""
        lap_dist_pcts = self.conn.get('CarIdxLapDistPct')
        laps = self.conn.get('CarIdxLap')
        if lap_dist_pcts is None or laps is None:
            return

        positions = self.get_positions()
        if positions is None:
            return

        # The sim clock belongs to the same sample as the positions; the wall
        # clock would add our own polling jitter to every sector time.
        now = self.conn.get('SessionTime')

        for car_idx, pos in enumerate(positions):
            if pos is None or pos <= 0:
                continue
            pct = _safe_idx(lap_dist_pcts, car_idx)
            lap = _safe_idx(laps, car_idx)
            if pct is None or lap is None:
                continue
            self.sector_tracker.update(car_idx, pct, lap, now=now)

    def update_catch_calculator(self):
        """Feed latest lap times into the catch calculator for all cars."""
        last_lap_times = self.conn.get('CarIdxLastLapTime')
        laps = self.conn.get('CarIdxLap')
        positions = self.get_positions()

        if last_lap_times is None or laps is None or positions is None:
            return

        for car_idx, pos in enumerate(positions):
            if pos is None or pos <= 0:
                continue
            llt = _safe_idx(last_lap_times, car_idx)
            lap = _safe_idx(laps, car_idx)
            if llt is None or lap is None or llt <= 0:
                continue
            self.catch_calc.record_lap(car_idx, lap, llt)

    def _get_gap_to_car(self, player_idx, other_idx):
        """Estimate gap in seconds between two cars.

        Uses lap progress as the primary source (stable across start/finish wrap),
        then blends with CarIdxEstTime only if both sources roughly agree.
        """
        if self._gap_mode == 'legacy':
            return self._get_gap_to_car_legacy(player_idx, other_idx)

        pcts = self.conn.get('CarIdxLapDistPct')
        laps = self.conn.get('CarIdxLap')
        last_times = self.conn.get('CarIdxLastLapTime')
        best_times = self.conn.get('CarIdxBestLapTime')

        my_pct = _safe_idx(pcts, player_idx)
        other_pct = _safe_idx(pcts, other_idx)
        my_lap = _safe_idx(laps, player_idx)
        other_lap = _safe_idx(laps, other_idx)

        gap_progress = None
        signed_progress = None  # seconds, positive = other car is ahead
        ref_time = None
        if (my_pct is not None and other_pct is not None and
                my_lap is not None and other_lap is not None and
                my_pct >= 0 and other_pct >= 0):

            # Prefer the filtered pace: a single slow lap (spin, traffic)
            # would otherwise inflate every gap for a whole lap.
            my_pace = self.catch_calc.get_pace(player_idx)
            my_last = _safe_idx(last_times, player_idx)
            my_best = _safe_idx(best_times, player_idx)
            if my_pace is not None and my_pace > 0:
                ref_time = my_pace
            elif my_last is not None and my_last > 0:
                ref_time = my_last
            elif my_best is not None and my_best > 0:
                ref_time = my_best

            if ref_time is not None:
                pct_diff = (other_lap + other_pct) - (my_lap + my_pct)
                signed_progress = pct_diff * ref_time
                gap_progress = abs(signed_progress)

        gap_est = None
        est_times = self.conn.get('CarIdxEstTime')
        my_est = _safe_idx(est_times, player_idx)
        other_est = _safe_idx(est_times, other_idx)
        if (my_est is not None and other_est is not None and
                my_est > 0 and other_est > 0):
            est_diff = other_est - my_est
            if signed_progress is not None:
                # EstTime restarts at the S/F line; without unwrapping the
                # difference is off by a whole lap while only one of the two
                # cars has crossed it.
                est_diff = _unwrap_est_gap(
                    est_diff, signed_progress,
                    self._get_est_lap_time(player_idx) or ref_time)
            gap_est = abs(est_diff)

        if self._gap_mode == 'progress':
            return gap_progress

        if gap_progress is not None and gap_est is not None:
            # CarIdxEstTime can jump by ~1 lap near the line; trust progress on mismatch.
            if abs(gap_est - gap_progress) > max(4.0, gap_progress * 0.6):
                return gap_progress
            return (0.6 * gap_progress) + (0.4 * gap_est)

        if gap_progress is not None:
            return gap_progress
        return gap_est

    def _get_est_lap_time(self, car_idx):
        """Lap time the sim's CarIdxEstTime is scaled to for this car."""
        try:
            info = self.conn.driver_info
            for d in info['Drivers']:
                if d['CarIdx'] == car_idx:
                    est = d.get('CarClassEstLapTime')
                    if est and est > 0:
                        return est
                    break
            est = info.get('DriverCarEstLapTime')
            if est and est > 0:
                return est
        except (TypeError, KeyError, AttributeError):
            pass
        return None

    def _get_gap_to_car_legacy(self, player_idx, other_idx):
        """Previous gap estimator kept as fallback for safe rollout."""
        # Try iRacing's estimated time first
        est_times = self.conn.get('CarIdxEstTime')
        my_est = _safe_idx(est_times, player_idx)
        other_est = _safe_idx(est_times, other_idx)
        if (my_est is not None and other_est is not None and
                my_est > 0 and other_est > 0):
            gap = abs(other_est - my_est)
            if gap > 0:
                return gap

        # Fallback: use lap dist pct difference × last lap time
        pcts = self.conn.get('CarIdxLapDistPct')
        laps = self.conn.get('CarIdxLap')
        last_times = self.conn.get('CarIdxLastLapTime')

        my_pct = _safe_idx(pcts, player_idx)
        other_pct = _safe_idx(pcts, other_idx)
        my_lap = _safe_idx(laps, player_idx)
        other_lap = _safe_idx(laps, other_idx)
        ref_time = _safe_idx(last_times, player_idx)

        if (my_pct is None or other_pct is None or
                my_lap is None or other_lap is None or
                ref_time is None or ref_time <= 0):
            return None

        # Calculate distance difference considering lap difference
        pct_diff = (other_lap + other_pct) - (my_lap + my_pct)
        return abs(pct_diff * ref_time)

    def get_timing_data(self):
        """Get full timing data: player, car ahead, car behind, plus catch info."""
        player_idx = self.get_player_idx()
        if player_idx is None:
            return None

        positions = self.get_positions()
        if positions is None:
            return None

        my_pos = _safe_idx(positions, player_idx)
        if my_pos is None or my_pos == 0:
            return None

        last_lap_times = self.conn.get('CarIdxLastLapTime')
        best_lap_times = self.conn.get('CarIdxBestLapTime')

        # Update catch calculator with latest data
        self.update_catch_calculator()

        def build_entry(car_idx, label):
            if car_idx is None:
                return None
            last_lap = _safe_idx(last_lap_times, car_idx)
            if last_lap is None or last_lap <= 0:
                last_lap = None
            best_lap = _safe_idx(best_lap_times, car_idx)
            if best_lap is None or best_lap <= 0:
                best_lap = None
            return {
                'label': label,
                'car_idx': car_idx,
                'car_number': self.get_car_number(car_idx),
                'driver_name': self.get_driver_name(car_idx),
                'position': _safe_idx(positions, car_idx),
                'last_lap': last_lap,
                'best_lap': best_lap,
                'sectors': self.sector_tracker.get_last_lap_sectors(car_idx),
            }

        ahead_idx = self.find_car_at_position(positions, my_pos - 1) if my_pos > 1 else None
        behind_idx = self.find_car_at_position(positions, my_pos + 1)

        # Feed live gap data for real-time trend tracking
        if ahead_idx is not None:
            gap_ahead = self._get_gap_to_car(player_idx, ahead_idx)
            if gap_ahead is not None:
                self.catch_calc.record_gap(player_idx, ahead_idx, gap_ahead)
        else:
            gap_ahead = None

        if behind_idx is not None:
            gap_behind = self._get_gap_to_car(player_idx, behind_idx)
            if gap_behind is not None:
                self.catch_calc.record_gap(behind_idx, player_idx, gap_behind)
        else:
            gap_behind = None

        # Calculate catch data using blended pace
        my_pace = self.catch_calc.get_pace(player_idx)
        catch_ahead = None
        catch_behind = None

        if ahead_idx is not None:
            ahead_pace = self.catch_calc.get_pace(ahead_idx)
            catch_ahead = self.catch_calc.calc_catch_time(
                gap_ahead, player_idx, ahead_idx, my_pace, ahead_pace
            )

        if behind_idx is not None:
            behind_pace = self.catch_calc.get_pace(behind_idx)
            # Flip perspective: the car behind is trying to catch ME
            catch_behind = self.catch_calc.calc_catch_time(
                gap_behind, behind_idx, player_idx, behind_pace, my_pace
            )

        return {
            'ahead': build_entry(ahead_idx, 'FAHRER VOR MIR'),
            'player': build_entry(player_idx, 'ICH'),
            'behind': build_entry(behind_idx, 'FAHRER HINTER MIR'),
            'catch_ahead': catch_ahead,
            'catch_behind': catch_behind,
        }
