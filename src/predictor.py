"""3-month (90-day) floor price predictor for CS2 items (tuned for BUFF Vanilla series)."""

from __future__ import annotations

import math
import random
import statistics
import time
from datetime import datetime, timedelta, timezone

try:
    import numpy as np
except ImportError:  # pragma: no cover - fallback when numpy is absent
    np = None  # type: ignore[assignment]

from src.models import ForecastResult, MarketSnapshot, PricePoint

FORECAST_HORIZON_DAYS = 90
DEFAULT_MIN_DAILY_VOL = 0.0085
DEFAULT_MAX_DAILY_VOL = 0.042
MC_PATHS_NUMPY = 2000
MC_PATHS_PYTHON = 800
SECONDS_PER_DAY = 86400


def _normalize_timestamp(ts: int | float) -> int:
    """Convert millisecond timestamps to seconds if needed."""
    val = int(ts)
    if val > 10_000_000_000:
        val //= 1000
    return max(0, val)


def _safe_positive(value: float | None) -> float | None:
    """Return value as float if finite and strictly positive, else None."""
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f <= 0.0:
        return None
    return f


def _resolve_current_price(snapshot: MarketSnapshot) -> float:
    """Determine the best strictly positive anchor price for the snapshot."""
    for candidate in (snapshot.sell_min_price, snapshot.buy_max_price):
        valid = _safe_positive(candidate)
        if valid is not None:
            return valid

    for series in (snapshot.recent_trades, snapshot.history):
        valid_points = [
            (_normalize_timestamp(p.timestamp), _safe_positive(p.price))
            for p in series
        ]
        valid_points = [(t, p) for t, p in valid_points if p is not None]
        if valid_points:
            valid_points.sort(key=lambda item: item[0])
            return float(valid_points[-1][1])

    steam = _safe_positive(snapshot.steam_price_cny)
    if steam is not None:
        return round(steam * 0.72, 2)

    return 1.0


def _aggregate_daily_series(
    history: list[PricePoint],
    recent_trades: list[PricePoint],
    current_price: float,
    fetched_at: int,
) -> tuple[list[tuple[int, float]], int, int]:
    """Aggregate price observations into sorted daily (day_index, median_price) points.

    Returns:
        (daily_points, observed_history_days, span_days)
    """
    hist_buckets: dict[int, list[float]] = {}
    for pt in history:
        price = _safe_positive(pt.price)
        ts = _normalize_timestamp(pt.timestamp)
        if price is None or ts <= 0:
            continue
        day_idx = ts // SECONDS_PER_DAY
        hist_buckets.setdefault(day_idx, []).append(price)

    trade_buckets: dict[int, list[float]] = {}
    for pt in recent_trades:
        price = _safe_positive(pt.price)
        ts = _normalize_timestamp(pt.timestamp)
        if price is None or ts <= 0:
            continue
        day_idx = ts // SECONDS_PER_DAY
        trade_buckets.setdefault(day_idx, []).append(price)

    merged_buckets: dict[int, list[float]] = {
        day: list(vals) for day, vals in hist_buckets.items()
    }
    for day, vals in trade_buckets.items():
        if day not in merged_buckets:
            merged_buckets[day] = list(vals)

    observed_days = len(merged_buckets)

    anchor_ts = _normalize_timestamp(fetched_at)
    if anchor_ts <= 0:
        anchor_ts = int(time.time())
    anchor_day = anchor_ts // SECONDS_PER_DAY

    daily_map: dict[int, float] = {
        day: float(statistics.median(vals))
        for day, vals in merged_buckets.items()
    }
    # Anchor today's observation to the live sell_min_price when reasonable.
    daily_map[anchor_day] = current_price

    sorted_points = sorted(daily_map.items(), key=lambda item: item[0])
    if len(sorted_points) >= 2:
        span_days = max(1, sorted_points[-1][0] - sorted_points[0][0] + 1)
    else:
        span_days = 1

    return sorted_points, observed_days, span_days


def _interpolate_daily_grid(daily_points: list[tuple[int, float]]) -> list[float]:
    """Fill calendar day gaps via log-linear interpolation for smoothing models."""
    if not daily_points:
        return []
    if len(daily_points) == 1:
        return [daily_points[0][1]]

    # Cap interpolation span to 180 days to prevent pathological memory/runtime
    # if a corrupt ancient timestamp is supplied.
    last_day = daily_points[-1][0]
    first_day = max(daily_points[0][0], last_day - 180)
    filtered = [(d, p) for d, p in daily_points if d >= first_day]
    if len(filtered) < 2:
        return [p for _, p in daily_points]

    grid: list[float] = []
    for idx in range(len(filtered) - 1):
        d0, p0 = filtered[idx]
        d1, p1 = filtered[idx + 1]
        grid.append(p0)
        gap = d1 - d0
        if gap > 1:
            log0 = math.log(p0)
            log1 = math.log(p1)
            for step in range(1, gap):
                frac = step / gap
                grid.append(math.exp(log0 + frac * (log1 - log0)))
    grid.append(filtered[-1][1])
    return _despike_series(grid)


def _despike_series(prices: list[float]) -> list[float]:
    """Suppress isolated 1-day outlier spikes using local 3-point median checks."""
    if len(prices) < 3:
        return prices
    cleaned = list(prices)
    for i in range(1, len(prices) - 1):
        neighbor_mid = 0.5 * (prices[i - 1] + prices[i + 1])
        # Replace isolated >35% spikes that immediately revert to neighbors.
        if abs(prices[i - 1] - prices[i + 1]) <= 0.20 * neighbor_mid:
            if prices[i] > 1.35 * neighbor_mid or prices[i] < 0.70 * neighbor_mid:
                cleaned[i] = neighbor_mid
    return cleaned


def _analyze_order_book(
    snapshot: MarketSnapshot,
    current_price: float,
) -> dict[str, float]:
    """Extract bid-ask spread, liquidity score, order-book support, and Steam anchor."""
    sell_min = _safe_positive(snapshot.sell_min_price) or current_price
    buy_max = _safe_positive(snapshot.buy_max_price)
    sell_num = max(0, int(snapshot.sell_num or 0))
    buy_num = max(0, int(snapshot.buy_num or 0))

    if buy_max is not None and buy_max <= sell_min:
        spread = (sell_min - buy_max) / sell_min
    elif buy_max is not None and buy_max > sell_min:
        # Crossed book edge case: treat spread as tight.
        spread = 0.015
        buy_max = sell_min * 0.985
    else:
        spread = 0.075

    spread = min(0.40, max(0.005, spread))
    buy_sell_ratio = buy_num / max(1, sell_num)

    depth_factor = min(
        1.0,
        0.52 * (math.log1p(sell_num) / math.log1p(300))
        + 0.48 * (math.log1p(buy_num) / math.log1p(35)),
    )
    spread_factor = max(0.0, 1.0 - spread / 0.18)
    liquidity_score = min(1.0, max(0.0, 0.55 * depth_factor + 0.45 * spread_factor))

    if buy_max is not None:
        cushion = min(0.14, 0.50 * spread + 0.025 * (1.0 - liquidity_score))
        ob_support = buy_max * (1.0 - cushion)
    else:
        ob_support = current_price * (0.87 - 0.07 * (1.0 - liquidity_score))
    ob_support = max(0.01, min(current_price, ob_support))

    steam_price = _safe_positive(snapshot.steam_price_cny)
    steam_ratio = (current_price / steam_price) if steam_price is not None else 0.0
    steam_drift_90d = 0.0
    if steam_ratio > 0.0:
        # Typical CS2 Vanilla BUFF/Steam ratio lies around 0.72-0.80.
        if steam_ratio > 0.83:
            steam_drift_90d = -min(0.06, 0.22 * (steam_ratio - 0.80))
        elif steam_ratio < 0.64:
            steam_drift_90d = min(0.03, 0.12 * (0.66 - steam_ratio))

    # Mild order-book imbalance tilt over 90 days.
    imbalance_drift_90d = 0.0
    if sell_num > 0 and buy_num > 0:
        if buy_sell_ratio >= 0.20:
            imbalance_drift_90d += 0.01
        elif buy_num <= 3 and spread > 0.08:
            imbalance_drift_90d -= 0.02
    elif buy_num == 0:
        imbalance_drift_90d -= 0.025

    return {
        "spread": spread,
        "buy_sell_ratio": buy_sell_ratio,
        "liquidity_score": liquidity_score,
        "ob_support": ob_support,
        "steam_ratio": steam_ratio,
        "steam_drift_90d": steam_drift_90d,
        "imbalance_drift_90d": imbalance_drift_90d,
    }


def _winsorized_log_returns(daily_points: list[tuple[int, float]]) -> list[float]:
    """Compute dt-normalized daily log returns with outlier clipping."""
    if len(daily_points) < 2:
        return []

    raw_returns: list[float] = []
    for i in range(1, len(daily_points)):
        d0, p0 = daily_points[i - 1]
        d1, p1 = daily_points[i]
        dt = max(1, d1 - d0)
        if p0 > 0.0 and p1 > 0.0:
            raw_returns.append(math.log(p1 / p0) / math.sqrt(dt))

    if len(raw_returns) < 5:
        return [min(0.15, max(-0.15, r)) for r in raw_returns]

    med = statistics.median(raw_returns)
    abs_devs = [abs(r - med) for r in raw_returns]
    mad = statistics.median(abs_devs)
    scale = max(1e-4, 1.4826 * mad)
    bound = max(0.04, 3.5 * scale)
    return [min(med + bound, max(med - bound, r)) for r in raw_returns]


def _estimate_daily_volatility(
    daily_points: list[tuple[int, float]],
    recent_trades: list[PricePoint],
    order_book: dict[str, float],
    observed_days: int,
) -> float:
    """Estimate daily log-return volatility across rich and sparse data regimes."""
    liq = order_book["liquidity_score"]
    spread = order_book["spread"]

    # Prior volatility tailored for CS2 Vanilla liquidity & spread regime.
    prior_vol = 0.0095 + 0.0055 * (1.0 - liq) + 0.045 * min(spread, 0.20)

    returns = _winsorized_log_returns(daily_points)
    realized_vol: float | None = None
    if len(returns) >= 4:
        sample_var = statistics.variance(returns)
        # RiskMetrics-style EWMA variance on returns.
        lam = 0.94
        ewma_var = sample_var
        for r in returns:
            ewma_var = lam * ewma_var + (1.0 - lam) * (r * r)
        realized_vol = math.sqrt(max(0.0, 0.55 * ewma_var + 0.45 * sample_var))

    trade_vol: float | None = None
    valid_trades = [
        _safe_positive(pt.price) for pt in recent_trades if _safe_positive(pt.price) is not None
    ]
    if len(valid_trades) >= 3:
        log_trades = [math.log(p) for p in valid_trades if p is not None]
        if len(log_trades) >= 3:
            trade_disp = statistics.stdev(log_trades)
            # Intraday/recent trade dispersion slightly under- or over-states 1-day vol.
            trade_vol = min(0.032, max(0.008, trade_disp * 0.80))

    if observed_days >= 25 and realized_vol is not None:
        sigma = 0.85 * realized_vol + 0.15 * prior_vol
    elif observed_days >= 7 and realized_vol is not None:
        weight_hist = min(0.70, 0.30 + 0.025 * observed_days)
        base_prior = (0.65 * prior_vol + 0.35 * trade_vol) if trade_vol is not None else prior_vol
        sigma = weight_hist * realized_vol + (1.0 - weight_hist) * base_prior
        sigma *= 1.05
    else:
        # Sparse regime: anchor on liquidity prior + recent trade dispersion + uncertainty buffer.
        if trade_vol is not None:
            sigma = 0.65 * prior_vol + 0.35 * trade_vol
        else:
            sigma = prior_vol
        if realized_vol is not None:
            sigma = 0.75 * sigma + 0.25 * realized_vol
        sigma *= 1.08

    return min(DEFAULT_MAX_DAILY_VOL, max(DEFAULT_MIN_DAILY_VOL, sigma))


def _fit_damped_holt_log(
    log_series: list[float],
    alpha: float,
    beta: float,
    phi: float,
) -> tuple[float, float, float]:
    """Run damped Holt smoothing on a log-price series, returning (sse, level, trend)."""
    level = log_series[0]
    trend = 0.0
    if len(log_series) >= 3:
        trend = (log_series[min(3, len(log_series) - 1)] - log_series[0]) / min(3, len(log_series) - 1)
        trend = min(0.01, max(-0.01, trend))

    sse = 0.0
    for idx in range(1, len(log_series)):
        pred = level + phi * trend
        err = log_series[idx] - pred
        sse += err * err
        new_level = alpha * log_series[idx] + (1.0 - alpha) * pred
        new_trend = beta * (new_level - level) + (1.0 - beta) * phi * trend
        level, trend = new_level, new_trend

    return sse, level, trend


def _build_median_curve(
    grid_prices: list[float],
    current_price: float,
    observed_days: int,
    order_book: dict[str, float],
    horizon: int = FORECAST_HORIZON_DAYS,
) -> list[float]:
    """Build the 90-day expected median trajectory using damped Holt + EWMA reversion."""
    if observed_days >= 10 and len(grid_prices) >= 10:
        log_series = [math.log(p) for p in grid_prices if p > 0.0]
        if len(log_series) >= 12:
            best_params = (0.30, 0.10, 0.88)
            best_sse = float("inf")
            for a in (0.20, 0.35, 0.50):
                for b in (0.05, 0.12, 0.20):
                    for p in (0.82, 0.88, 0.92):
                        sse, _, _ = _fit_damped_holt_log(log_series, a, b, p)
                        if sse < best_sse:
                            best_sse = sse
                            best_params = (a, b, p)
            _, level, trend = _fit_damped_holt_log(log_series, *best_params)
            phi = best_params[2]
        else:
            _, level, trend = _fit_damped_holt_log(log_series, 0.30, 0.10, 0.86)
            phi = 0.86

        # Bound initial daily drift to avoid runaway extrapolation on short windows.
        trend = min(0.0035, max(-0.0040, trend))

        # Long-window EWMA level acts as soft mean-reversion target.
        ewma_alpha = 2.0 / (min(30, len(log_series)) + 1.0)
        ewma_log = log_series[0]
        for val in log_series[1:]:
            ewma_log = ewma_alpha * val + (1.0 - ewma_alpha) * ewma_log

        anchor_log = math.log(current_price)
        # Reconcile smoothed level with current live price so curve starts cleanly from today.
        start_log = 0.65 * anchor_log + 0.35 * level

        curve: list[float] = []
        phi_sum = 0.0
        for t in range(1, horizon + 1):
            phi_sum += phi ** t
            holt_log = start_log + trend * phi_sum
            reversion_weight = min(0.28, 0.28 * (t / horizon))
            steam_adj = order_book["steam_drift_90d"] * (t / horizon) * 0.5
            target_log = (1.0 - reversion_weight) * holt_log + reversion_weight * ewma_log + steam_adj
            curve.append(math.exp(target_log))
        return curve

    # Sparse / moderate-short history: bid-ask midpoint + Steam ratio + order-book imbalance.
    total_drift_90d = order_book["steam_drift_90d"] + order_book["imbalance_drift_90d"]
    if len(grid_prices) >= 3:
        # Very mild damped short-term direction if a few days exist.
        short_ret = math.log(grid_prices[-1] / grid_prices[0]) / max(1, len(grid_prices) - 1)
        short_drift = min(0.025, max(-0.035, short_ret * 6.0))
        total_drift_90d = 0.60 * total_drift_90d + 0.40 * short_drift

    # Slight bid-ask caution for ask-side sell_min_price when spread is wide.
    spread_caution = -min(0.03, 0.25 * order_book["spread"])
    total_drift_90d = min(0.03, max(-0.10, total_drift_90d + spread_caution))

    anchor_log = math.log(current_price)
    curve = []
    for t in range(1, horizon + 1):
        # Concave damping over 90 days.
        frac = (1.0 - 0.88 ** t) / (1.0 - 0.88 ** horizon)
        curve.append(math.exp(anchor_log + total_drift_90d * frac))
    return curve


def _estimate_support_level(
    daily_points: list[tuple[int, float]],
    recent_trades: list[PricePoint],
    current_price: float,
    ob_support: float,
    buy_max_price: float | None,
) -> tuple[float, str]:
    """Identify structural price support from local minima clustering, quantiles, and order book."""
    hist_prices = [p for _, p in daily_points if p > 0.0]
    trade_prices = [
        p for p in (_safe_positive(pt.price) for pt in recent_trades) if p is not None
    ]

    if len(hist_prices) >= 10:
        # 1. Local minima in a 5-point window.
        local_mins: list[float] = []
        radius = 2
        for i in range(radius, len(hist_prices) - radius):
            window = hist_prices[i - radius : i + radius + 1]
            if hist_prices[i] <= min(window):
                local_mins.append(hist_prices[i])

        candidates = [p for p in local_mins if p <= current_price * 1.02]
        cluster_support: float | None = None
        if candidates:
            # Cluster minima within 2.5% bandwidth and pick strongest cluster below current price.
            best_score = -1.0
            for center in candidates:
                members = [p for p in candidates if abs(p - center) <= center * 0.025]
                cluster_val = statistics.median(members)
                # Prefer clusters with multiple touches and closer to recent support band.
                score = len(members) + (0.25 if cluster_val <= current_price else 0.0)
                if score > best_score:
                    best_score = score
                    cluster_support = cluster_val

        sorted_hist = sorted(hist_prices[-90:])
        q15_idx = max(0, int(0.15 * (len(sorted_hist) - 1)))
        hist_q15 = sorted_hist[q15_idx]

        if cluster_support is not None:
            hist_support = 0.55 * cluster_support + 0.45 * hist_q15
            note = "历史局部低点聚类+分位数支撑+盘口买盘"
        else:
            hist_support = hist_q15
            note = "历史15%分位数+盘口买盘支撑"

        support = 0.70 * hist_support + 0.30 * ob_support
    else:
        if trade_prices:
            sorted_trades = sorted(trade_prices)
            t_q15 = sorted_trades[max(0, int(0.15 * (len(sorted_trades) - 1)))]
            if buy_max_price is not None:
                support = 0.50 * ob_support + 0.25 * buy_max_price + 0.25 * t_q15
            else:
                support = 0.65 * ob_support + 0.35 * t_q15
            note = "实时买一深度+近期成交低位支撑"
        else:
            if buy_max_price is not None:
                support = 0.65 * ob_support + 0.35 * buy_max_price
            else:
                support = ob_support
            note = "实时买卖盘口价差与挂单深度估算"

    support = min(current_price, max(current_price * 0.45, support))
    return max(0.01, support), note


def _percentile(sorted_vals: list[float], q: float) -> float:
    """Compute linear-interpolated percentile q in [0, 100] from a sorted list."""
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (q / 100.0) * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def _simulate_90d_paths(
    current_price: float,
    median_curve: list[float],
    sigma_daily: float,
    support_level: float,
    observed_days: int,
    seed: int,
    horizon: int = FORECAST_HORIZON_DAYS,
) -> tuple[list[float], list[float], list[float]]:
    """Simulate fat-tailed log-price paths and extract running-min floor, median, and upper curves."""
    step_drifts: list[float] = []
    prev = current_price
    for target in median_curve:
        step_drifts.append(math.log(max(0.01, target) / max(0.01, prev)))
        prev = target

    # Weight toward structural support when computing final floor trajectory.
    support_weight = 0.32 if observed_days >= 25 else 0.24

    if np is not None:
        rng = np.random.default_rng(seed)
        # Student-t(df=7) scaled to unit variance captures realistic CS2 tail drawdowns.
        df = 7.0
        scale_t = math.sqrt((df - 2.0) / df)
        t_shocks = rng.standard_t(df, size=(MC_PATHS_NUMPY, horizon)) * scale_t
        drifts_arr = np.asarray(step_drifts, dtype=np.float64)[None, :]
        log_steps = drifts_arr + sigma_daily * t_shocks
        log_paths = math.log(current_price) + np.cumsum(log_steps, axis=1)
        price_paths = np.exp(log_paths)
        running_min_paths = np.minimum.accumulate(price_paths, axis=1)

        p12_runmin = np.percentile(running_min_paths, 12.0, axis=0)
        p15_point = np.percentile(price_paths, 15.0, axis=0)
        p50_point = np.percentile(price_paths, 50.0, axis=0)
        p85_point = np.percentile(price_paths, 85.0, axis=0)

        floor_list: list[float] = []
        median_list: list[float] = []
        upper_list: list[float] = []
        for idx in range(horizon):
            # Combine running-min tail with point quantile and anchor softly to support.
            mc_floor = 0.70 * float(p12_runmin[idx]) + 0.30 * float(p15_point[idx])
            blended_floor = (1.0 - support_weight) * mc_floor + support_weight * min(
                support_level, mc_floor * 1.12
            )
            med_val = 0.50 * float(p50_point[idx]) + 0.50 * median_curve[idx]
            up_val = float(p85_point[idx])

            med_val = max(0.01, med_val)
            blended_floor = max(0.01, min(blended_floor, med_val))
            up_val = max(med_val, up_val)

            floor_list.append(blended_floor)
            median_list.append(med_val)
            upper_list.append(up_val)
    else:
        py_rng = random.Random(seed)
        # Collect per-day cross sections across MC_PATHS_PYTHON paths.
        prices_by_day: list[list[float]] = [[] for _ in range(horizon)]
        runmins_by_day: list[list[float]] = [[] for _ in range(horizon)]
        start_log = math.log(current_price)

        for _ in range(MC_PATHS_PYTHON):
            cur_log = start_log
            run_min = current_price
            for idx in range(horizon):
                # Approximate mild fat tails with 10% 1.8x-vol mixture (unit variance).
                mix_scale = 1.65 if py_rng.random() < 0.12 else 0.875
                z = py_rng.gauss(0.0, 1.0) * mix_scale
                cur_log += step_drifts[idx] + sigma_daily * z
                price = math.exp(cur_log)
                if price < run_min:
                    run_min = price
                prices_by_day[idx].append(price)
                runmins_by_day[idx].append(run_min)

        floor_list = []
        median_list = []
        upper_list = []
        for idx in range(horizon):
            day_prices = sorted(prices_by_day[idx])
            day_mins = sorted(runmins_by_day[idx])
            p12_runmin = _percentile(day_mins, 12.0)
            p15_point = _percentile(day_prices, 15.0)
            p50_point = _percentile(day_prices, 50.0)
            p85_point = _percentile(day_prices, 85.0)

            mc_floor = 0.70 * p12_runmin + 0.30 * p15_point
            blended_floor = (1.0 - support_weight) * mc_floor + support_weight * min(
                support_level, mc_floor * 1.12
            )
            med_val = max(0.01, 0.50 * p50_point + 0.50 * median_curve[idx])
            blended_floor = max(0.01, min(blended_floor, med_val))
            up_val = max(med_val, p85_point)

            floor_list.append(blended_floor)
            median_list.append(med_val)
            upper_list.append(up_val)

    # Ensure daily_floor represents a non-increasing downside envelope over the 90-day horizon
    # so day-90 floor is consistent with the lowest predicted floor across the 3-month window.
    running_floor = floor_list[0]
    for idx in range(horizon):
        running_floor = min(running_floor, floor_list[idx])
        f_rounded = round(max(0.01, running_floor), 2)
        m_rounded = round(max(f_rounded, median_list[idx]), 2)
        u_rounded = round(max(m_rounded, upper_list[idx]), 2)
        floor_list[idx] = f_rounded
        median_list[idx] = m_rounded
        upper_list[idx] = u_rounded

    return floor_list, median_list, upper_list


def _classify_confidence(
    observed_days: int,
    span_days: int,
    recent_trades_count: int,
    order_book: dict[str, float],
    has_live_book: bool,
) -> str:
    """Assign a human-readable Chinese confidence label based on data richness."""
    if not has_live_book and observed_days == 0 and recent_trades_count == 0:
        return "低 (数据不足)"
    if observed_days >= 45 and span_days >= 45 and order_book["liquidity_score"] >= 0.45:
        return "高"
    if observed_days >= 25:
        return "中" if order_book["liquidity_score"] >= 0.35 else "中 (盘口深度偏薄)"
    if observed_days >= 14:
        return "中 (历史样本有限)"
    if observed_days >= 7:
        return "中低 (短期积累数据)"
    if recent_trades_count >= 3 or observed_days >= 2:
        return "低 (仅实时盘口与近期成交)"
    return "低 (仅实时盘口与Steam锚定)"


def _build_daily_dates(fetched_at: int, horizon: int = FORECAST_HORIZON_DAYS) -> list[str]:
    """Generate ISO YYYY-MM-DD date strings for days 1..horizon after fetched_at."""
    ts = _normalize_timestamp(fetched_at)
    if ts <= 0:
        ts = int(time.time())
    start_date = datetime.fromtimestamp(ts, tz=timezone.utc).date()
    return [(start_date + timedelta(days=offset)).isoformat() for offset in range(1, horizon + 1)]


def predict_3m_floor(snapshot: MarketSnapshot) -> ForecastResult:
    """Estimate the 3-month (90-day) floor price and trajectory for a CS2 item.

    Adapts automatically between rich historical series (damped Holt trend, EWMA
    mean-reversion, local-minima support clustering, and fat-tailed Monte Carlo
    running-minimum quantiles) and sparse real-time order-book snapshots
    (bid-ask floor anchoring, depth-based liquidity risk, Steam/BUFF ratio,
    and conservative drawdown bands).
    """
    current_price = _resolve_current_price(snapshot)
    has_live_book = _safe_positive(snapshot.sell_min_price) is not None

    daily_points, observed_days, span_days = _aggregate_daily_series(
        history=snapshot.history,
        recent_trades=snapshot.recent_trades,
        current_price=current_price,
        fetched_at=snapshot.fetched_at,
    )
    grid_prices = _interpolate_daily_grid(daily_points)
    order_book = _analyze_order_book(snapshot, current_price)
    sigma_daily = _estimate_daily_volatility(
        daily_points=daily_points,
        recent_trades=snapshot.recent_trades,
        order_book=order_book,
        observed_days=observed_days,
    )

    buy_max = _safe_positive(snapshot.buy_max_price)
    support_level, support_note = _estimate_support_level(
        daily_points=daily_points,
        recent_trades=snapshot.recent_trades,
        current_price=current_price,
        ob_support=order_book["ob_support"],
        buy_max_price=buy_max,
    )

    median_curve = _build_median_curve(
        grid_prices=grid_prices,
        current_price=current_price,
        observed_days=observed_days,
        order_book=order_book,
        horizon=FORECAST_HORIZON_DAYS,
    )

    seed = (int(snapshot.goods_id) * 1_000_003 + int(round(current_price * 100))) & 0xFFFFFFFF
    daily_floor, daily_median, daily_upper = _simulate_90d_paths(
        current_price=current_price,
        median_curve=median_curve,
        sigma_daily=sigma_daily,
        support_level=support_level,
        observed_days=observed_days,
        seed=seed,
        horizon=FORECAST_HORIZON_DAYS,
    )

    predicted_floor_90d = daily_floor[-1]
    predicted_median_90d = daily_median[-1]
    predicted_high_90d = daily_upper[-1]

    current_rounded = round(current_price, 2)
    expected_change_pct = round(
        ((predicted_median_90d - current_price) / current_price) * 100.0, 2
    )
    downside_risk_pct = round(
        max(0.0, ((current_price - predicted_floor_90d) / current_price) * 100.0), 2
    )
    support_rounded = round(support_level, 2)

    confidence = _classify_confidence(
        observed_days=observed_days,
        span_days=span_days,
        recent_trades_count=len(snapshot.recent_trades),
        order_book=order_book,
        has_live_book=has_live_book,
    )

    spread_pct = order_book["spread"] * 100.0
    vol_annual_pct = sigma_daily * math.sqrt(365.0) * 100.0
    steam_text = (
        f"BUFF/Steam比={order_book['steam_ratio']:.2f}"
        if order_book["steam_ratio"] > 0.0
        else "无Steam参考价"
    )

    if observed_days >= 25:
        regime_desc = (
            f"历史数据充足({observed_days}天): 阻尼Holt趋势+EWMA均值回归"
            f"+t分布蒙特卡洛90日运行最小值(12%分位)"
        )
    elif observed_days >= 7:
        regime_desc = (
            f"短期积累数据({observed_days}天): 阻尼趋势+盘口流动性修正"
            f"+蒙特卡洛90日下行分位路径"
        )
    else:
        regime_desc = (
            f"稀疏历史({observed_days}天/{len(snapshot.recent_trades)}笔近期成交): "
            f"买卖价差锚定+保守波动率90日回撤模拟"
        )

    method_summary = (
        f"{regime_desc}；{support_note}(¥{support_rounded:.2f})；"
        f"盘口价差{spread_pct:.1f}%、年化波动率约{vol_annual_pct:.1f}%、{steam_text}。"
    )

    return ForecastResult(
        goods_id=snapshot.goods_id,
        current_price=current_rounded,
        predicted_floor_90d=predicted_floor_90d,
        predicted_median_90d=predicted_median_90d,
        predicted_high_90d=predicted_high_90d,
        expected_change_pct=expected_change_pct,
        downside_risk_pct=downside_risk_pct,
        support_level=support_rounded,
        confidence=confidence,
        method_summary=method_summary,
        daily_dates=_build_daily_dates(snapshot.fetched_at, FORECAST_HORIZON_DAYS),
        daily_floor=daily_floor,
        daily_median=daily_median,
        daily_upper=daily_upper,
    )
