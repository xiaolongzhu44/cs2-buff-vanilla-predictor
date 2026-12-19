"""Rent-vs-buy cost-effectiveness analyzer comparing rental fees against predicted price declines."""

from __future__ import annotations

import math

from src.models import ForecastResult, MarketSnapshot, RentalRecord, RentVsBuyAnalysis


def _finite_non_negative(value: float | None, default: float = 0.0) -> float:
    """Return float value if finite and >= 0, else default."""
    if value is None:
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num) or num < 0.0:
        return default
    return num


def _finite_positive(value: float | None) -> float | None:
    """Return float value if finite and > 0, else None."""
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num <= 0.0:
        return None
    return num


def select_effective_daily_rent(
    rental: RentalRecord,
    horizon_days: int,
    use_long_term_rent: bool = True,
) -> float:
    """Select the applicable daily rent for the given holding horizon.

    Uses ``long_term_daily_rent`` when ``use_long_term_rent`` is True and
    ``horizon_days >= 30`` and set (>0), ``short_term_daily_rent`` when
    ``horizon_days <= 15`` and set (>0), and falls back to ``daily_rent``.
    """
    h = max(1, int(horizon_days))
    if use_long_term_rent and h >= 30:
        long_rent = _finite_positive(rental.long_term_daily_rent)
        if long_rent is not None:
            return long_rent
    if h <= 15:
        short_rent = _finite_positive(rental.short_term_daily_rent)
        if short_rent is not None:
            return short_rent
    return _finite_non_negative(rental.daily_rent, 0.0)


def _resolve_horizon_prices(
    snapshot: MarketSnapshot,
    forecast: ForecastResult,
    horizon_days: int,
) -> tuple[float, list[float], list[float]]:
    """Resolve current anchor price and daily floor/median curves of length horizon_days."""
    current_price = (
        _finite_positive(forecast.current_price)
        or _finite_positive(snapshot.sell_min_price)
        or _finite_positive(snapshot.buy_max_price)
        or 1.0
    )

    if forecast.daily_floor and len(forecast.daily_floor) >= horizon_days:
        floor_curve = [
            _finite_positive(p) or current_price
            for p in forecast.daily_floor[:horizon_days]
        ]
    else:
        end_floor = _finite_positive(forecast.predicted_floor_90d) or (current_price * 0.88)
        floor_curve = [
            max(0.01, current_price + (end_floor - current_price) * (t / horizon_days))
            for t in range(1, horizon_days + 1)
        ]

    if forecast.daily_median and len(forecast.daily_median) >= horizon_days:
        median_curve = [
            _finite_positive(p) or current_price
            for p in forecast.daily_median[:horizon_days]
        ]
    else:
        end_median = _finite_positive(forecast.predicted_median_90d) or current_price
        median_curve = [
            max(0.01, current_price + (end_median - current_price) * (t / horizon_days))
            for t in range(1, horizon_days + 1)
        ]

    return current_price, floor_curve, median_curve


def _score_and_recommend(
    effective_daily_rent: float,
    total_rent_cost: float,
    rent_savings_floor: float,
    rent_savings_median: float,
    current_price: float,
    horizon_days: int,
) -> tuple[float, str]:
    """Compute recommendation_score in [-100, 100] (higher = favors renting) and label."""
    if effective_daily_rent <= 0.0 and total_rent_cost <= 0.0:
        return 100.0, "建议租赁"

    denom = max(1.0, total_rent_cost, current_price * 0.01 * (horizon_days / 90.0))
    rel_floor = max(-1.5, min(1.5, rent_savings_floor / denom))
    rel_median = max(-1.5, min(1.5, rent_savings_median / denom))

    # Weight downside/floor protection at 60% and median expected outcome at 40%.
    weighted_rel = 0.60 * rel_floor + 0.40 * rel_median
    score = round(max(-100.0, min(100.0, weighted_rel * 80.0)), 1)

    if score >= 40.0:
        label = "建议租赁"
    elif score >= 15.0:
        label = "偏建议租赁"
    elif score > -15.0:
        label = "租买接近"
    elif score > -40.0:
        label = "偏建议购买"
    else:
        label = "建议购买"
    return score, label


def analyze_rent_vs_buy(
    snapshot: MarketSnapshot,
    forecast: ForecastResult,
    rental: RentalRecord,
    horizon_days: int = 90,
    sell_fee_rate: float = 0.025,
    annual_capital_rate: float = 0.02,
    use_long_term_rent: bool = True,
) -> RentVsBuyAnalysis:
    """Compare total rental cost against buying downside/median costs over ``horizon_days``."""
    max_days = len(forecast.daily_floor) if forecast.daily_floor else 90
    h = max(1, min(int(horizon_days), max_days))

    fee_rate = min(0.50, _finite_non_negative(sell_fee_rate, 0.025))
    cap_rate = min(0.50, _finite_non_negative(annual_capital_rate, 0.02))
    deposit = _finite_non_negative(rental.deposit, 0.0)

    current_price, floor_curve, median_curve = _resolve_horizon_prices(
        snapshot, forecast, h
    )
    floor_price = floor_curve[h - 1]
    median_price = median_curve[h - 1]

    effective_daily_rent = select_effective_daily_rent(
        rental, h, use_long_term_rent=use_long_term_rent
    )

    daily_cum_rent: list[float] = []
    daily_buy_downside_cost: list[float] = []
    daily_buy_median_cost: list[float] = []

    for day_idx in range(1, h + 1):
        cap_factor = cap_rate * (day_idx / 365.0)
        cum_rent = effective_daily_rent * day_idx + deposit * cap_factor
        f_p = floor_curve[day_idx - 1]
        m_p = median_curve[day_idx - 1]
        buy_down = (current_price - f_p) + f_p * fee_rate + current_price * cap_factor
        buy_med = (current_price - m_p) + m_p * fee_rate + current_price * cap_factor

        daily_cum_rent.append(round(cum_rent, 2))
        daily_buy_downside_cost.append(round(buy_down, 2))
        daily_buy_median_cost.append(round(buy_med, 2))

    cap_factor_h = cap_rate * (h / 365.0)
    total_rent_cost = effective_daily_rent * h + deposit * cap_factor_h
    buy_downside_cost = (
        (current_price - floor_price) + floor_price * fee_rate + current_price * cap_factor_h
    )
    buy_median_net_cost = (
        (current_price - median_price) + median_price * fee_rate + current_price * cap_factor_h
    )

    annualized_rent_yield_pct = (effective_daily_rent * 365.0 / current_price) * 100.0
    rent_savings_floor = buy_downside_cost - total_rent_cost
    rent_savings_median = buy_median_net_cost - total_rent_cost

    # Exact fractional price drop d where buy cost == total_rent_cost:
    # current_price * [d * (1 - fee_rate) + fee_rate + cap_factor_h] = total_rent_cost
    raw_breakeven_drop = (
        (total_rent_cost / current_price) - fee_rate - cap_factor_h
    ) / max(0.01, 1.0 - fee_rate)
    breakeven_drop_pct = round(max(-50.0, min(95.0, raw_breakeven_drop * 100.0)), 2)

    if effective_daily_rent > 0.0:
        breakeven_days_at_floor: float | None = round(
            max(0.0, buy_downside_cost / effective_daily_rent), 1
        )
    else:
        breakeven_days_at_floor = None

    recommendation_score, recommendation = _score_and_recommend(
        effective_daily_rent=effective_daily_rent,
        total_rent_cost=total_rent_cost,
        rent_savings_floor=rent_savings_floor,
        rent_savings_median=rent_savings_median,
        current_price=current_price,
        horizon_days=h,
    )

    floor_drop_pct = max(0.0, (current_price - floor_price) / current_price * 100.0)
    median_change_pct = (median_price - current_price) / current_price * 100.0

    if breakeven_drop_pct <= 0.0:
        breakeven_desc = (
            f"即使{h}天内饰品不跌或小幅上涨不超过{abs(breakeven_drop_pct):.2f}%，"
            f"租用仍优于直接买卖（免去{fee_rate * 100:.1f}%卖出手续费与资金占用）"
        )
    else:
        breakeven_desc = (
            f"若未来{h}天跌幅超过{breakeven_drop_pct:.2f}%，租用比买入更省钱"
            f"（当前模型预估底价跌幅为-{floor_drop_pct:.2f}%）"
        )

    days_desc = (
        f"，底价情景下约{breakeven_days_at_floor:.1f}天租金等于买入潜在亏损"
        if breakeven_days_at_floor is not None
        else ""
    )

    summary_text = (
        f"【{h}天租买结论：{recommendation}（评分{recommendation_score:+.1f}）】"
        f"按{rental.platform}日租¥{effective_daily_rent:.2f}/天计算，{h}天总租金约¥{total_rent_cost:.2f}"
        f"（年化租售比{annualized_rent_yield_pct:.1f}%）；"
        f"若当前¥{current_price:.2f}买入并在{h}天后卖出（含{fee_rate * 100:.1f}%手续费），"
        f"底价情景(¥{floor_price:.2f})综合成本约¥{buy_downside_cost:.2f}（租比买"
        f"{'省' if rent_savings_floor >= 0 else '多花'}¥{abs(rent_savings_floor):.2f}），"
        f"中位情景(¥{median_price:.2f}, {median_change_pct:+.2f}%)净成本约¥{buy_median_net_cost:.2f}（租比买"
        f"{'省' if rent_savings_median >= 0 else '多花'}¥{abs(rent_savings_median):.2f}）。"
        f"{breakeven_desc}{days_desc}。"
    )

    return RentVsBuyAnalysis(
        goods_id=snapshot.goods_id,
        horizon_days=h,
        current_price=round(current_price, 2),
        predicted_floor_price=round(floor_price, 2),
        predicted_median_price=round(median_price, 2),
        effective_daily_rent=round(effective_daily_rent, 2),
        total_rent_cost=round(total_rent_cost, 2),
        sell_fee_rate=round(fee_rate, 4),
        buy_downside_cost=round(buy_downside_cost, 2),
        buy_median_net_cost=round(buy_median_net_cost, 2),
        annualized_rent_yield_pct=round(annualized_rent_yield_pct, 2),
        rent_savings_floor=round(rent_savings_floor, 2),
        rent_savings_median=round(rent_savings_median, 2),
        breakeven_drop_pct=breakeven_drop_pct,
        breakeven_days_at_floor=breakeven_days_at_floor,
        recommendation=recommendation,
        recommendation_score=recommendation_score,
        summary_text=summary_text,
        daily_cum_rent=daily_cum_rent,
        daily_buy_downside_cost=daily_buy_downside_cost,
        daily_buy_median_cost=daily_buy_median_cost,
    )


def compare_horizons(
    snapshot: MarketSnapshot,
    forecast: ForecastResult,
    rental: RentalRecord,
    horizons: tuple[int, ...] = (30, 60, 90),
    sell_fee_rate: float = 0.025,
    annual_capital_rate: float = 0.02,
    use_long_term_rent: bool = True,
) -> list[RentVsBuyAnalysis]:
    """Run ``analyze_rent_vs_buy`` across multiple holding horizons (default 30/60/90 days)."""
    return [
        analyze_rent_vs_buy(
            snapshot=snapshot,
            forecast=forecast,
            rental=rental,
            horizon_days=h,
            sell_fee_rate=sell_fee_rate,
            annual_capital_rate=annual_capital_rate,
            use_long_term_rent=use_long_term_rent,
        )
        for h in horizons
    ]
