"""Purchased item position tracking, BUFF fee breakeven math, and stop-loss trend analysis."""

from __future__ import annotations

import math
import statistics
import time
from datetime import datetime, timezone

from src.models import (
    ForecastResult,
    MarketSnapshot,
    PositionAnalysis,
    PositionRecord,
    PricePoint,
)

SECONDS_PER_DAY = 86400
BUFF_MIN_WITHDRAW_FEE_CNY = 2.0


def _finite_non_negative(value: float | None, default: float = 0.0) -> float:
    """Return value as float if finite and >= 0, else default."""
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
    """Return value as float if finite and > 0, else None."""
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num <= 0.0:
        return None
    return num


def _normalize_timestamp(ts: int | float) -> int:
    """Convert millisecond Unix timestamps to seconds if needed."""
    val = int(ts)
    if val > 10_000_000_000:
        val //= 1000
    return max(0, val)


def compute_net_proceeds(
    gross_sell_price: float,
    quantity: int = 1,
    sell_fee_rate: float = 0.015,
    withdraw_fee_rate: float = 0.01,
    min_withdraw_fee: float = BUFF_MIN_WITHDRAW_FEE_CNY,
) -> tuple[float, float]:
    """Compute (buff_balance, net_rmb_proceeds) after BUFF sell fee and withdrawal fee.

    NetEase BUFF charges ``sell_fee_rate`` (default 1.5%) on sale, and
    ``withdraw_fee_rate`` (default 1.0%, minimum ¥2.00 when > 0) upon RMB withdrawal.
    """
    qty = max(1, int(quantity))
    gross = _finite_non_negative(gross_sell_price, 0.0) * qty
    if gross <= 0.0:
        return 0.0, 0.0

    s_rate = min(0.50, _finite_non_negative(sell_fee_rate, 0.015))
    w_rate = min(0.50, _finite_non_negative(withdraw_fee_rate, 0.01))
    min_fee = _finite_non_negative(min_withdraw_fee, BUFF_MIN_WITHDRAW_FEE_CNY)

    buff_balance = gross * (1.0 - s_rate)
    if w_rate > 0.0 and buff_balance > 0.0:
        withdraw_fee = max(buff_balance * w_rate, min_fee)
        net_rmb = max(0.0, buff_balance - withdraw_fee)
    else:
        net_rmb = buff_balance
    return buff_balance, net_rmb


def compute_breakeven_prices(
    buy_price: float,
    sell_fee_rate: float = 0.015,
    withdraw_fee_rate: float = 0.01,
    quantity: int = 1,
    min_withdraw_fee: float = BUFF_MIN_WITHDRAW_FEE_CNY,
) -> tuple[float, float]:
    """Compute per-unit (buff_breakeven_price, rmb_breakeven_price).

    - ``buff_breakeven_price``: gross listing price recovering ``buy_price`` in BUFF balance.
    - ``rmb_breakeven_price``: gross listing price recovering ``buy_price`` in withdrawn RMB,
      accounting for both ``sell_fee_rate`` and ``withdraw_fee_rate`` (with ¥2 min fee).
    """
    unit_buy = _finite_positive(buy_price) or 1.0
    qty = max(1, int(quantity))
    s_rate = min(0.50, _finite_non_negative(sell_fee_rate, 0.015))
    w_rate = min(0.50, _finite_non_negative(withdraw_fee_rate, 0.01))
    min_fee = _finite_non_negative(min_withdraw_fee, BUFF_MIN_WITHDRAW_FEE_CNY)

    buff_be = unit_buy / max(0.01, 1.0 - s_rate)

    total_cost = unit_buy * qty
    if w_rate > 0.0:
        required_balance = max(
            total_cost / max(0.01, 1.0 - w_rate),
            total_cost + min_fee,
        )
    else:
        required_balance = total_cost

    total_gross_req = required_balance / max(0.01, 1.0 - s_rate)
    rmb_be = total_gross_req / qty
    return buff_be, rmb_be


def _extract_daily_series(
    snapshot: MarketSnapshot,
    current_sell_min: float,
) -> list[tuple[int, float]]:
    """Build sorted daily (day_index, median_price) points including live snapshot anchor."""
    buckets: dict[int, list[float]] = {}
    source_points: list[PricePoint] = list(snapshot.history)
    if not source_points and snapshot.recent_trades:
        source_points = list(snapshot.recent_trades)

    for pt in source_points:
        price = _finite_positive(pt.price)
        ts = _normalize_timestamp(pt.timestamp)
        if price is None or ts <= 0:
            continue
        buckets.setdefault(ts // SECONDS_PER_DAY, []).append(price)

    daily_map: dict[int, float] = {
        day: float(statistics.median(vals)) for day, vals in buckets.items()
    }

    anchor_ts = _normalize_timestamp(snapshot.fetched_at)
    if anchor_ts <= 0:
        anchor_ts = int(time.time())
    anchor_day = anchor_ts // SECONDS_PER_DAY
    if current_sell_min > 0.0:
        daily_map[anchor_day] = current_sell_min

    return sorted(daily_map.items(), key=lambda item: item[0])


def _lookup_lookback_change(
    daily_series: list[tuple[int, float]],
    target_days: int,
    min_span_days: int,
) -> float | None:
    """Compute percentage change over approximately ``target_days`` calendar days."""
    if len(daily_series) < 2:
        return None
    last_day, last_price = daily_series[-1]
    first_day, _ = daily_series[0]
    if last_day - first_day < min_span_days or last_price <= 0.0:
        return None

    target_day = last_day - target_days
    # Find point closest in time to target_day, strictly earlier than last_day.
    best_day, best_price = min(
        daily_series[:-1],
        key=lambda item: abs(item[0] - target_day),
    )
    if best_price <= 0.0 or best_day >= last_day:
        return None
    return round(((last_price - best_price) / best_price) * 100.0, 2)


def _count_consecutive_down_days(daily_series: list[tuple[int, float]]) -> int:
    """Count strictly consecutive declining daily closes ending at the latest day."""
    if len(daily_series) < 2:
        return 0
    count = 0
    for idx in range(len(daily_series) - 1, 0, -1):
        prev_p = daily_series[idx - 1][1]
        curr_p = daily_series[idx][1]
        if prev_p > 0.0 and curr_p < prev_p * (1.0 - 1e-4):
            count += 1
        else:
            break
    return count


def _classify_trend(
    daily_series: list[tuple[int, float]],
    daily_change_pct: float | None,
    change_7d_pct: float | None,
    consecutive_down_days: int,
) -> str:
    """Classify short/medium-term daily price trend in Chinese."""
    if len(daily_series) < 4:
        if daily_change_pct is not None and daily_change_pct <= -2.5:
            return "短期回落(样本较少)"
        if daily_change_pct is not None and daily_change_pct >= 2.5:
            return "短期走强(样本较少)"
        return "数据积累中"

    prices = [p for _, p in daily_series]
    ma7 = statistics.mean(prices[-min(7, len(prices)) :])
    ma20 = statistics.mean(prices[-min(20, len(prices)) :])
    curr = prices[-1]
    c7 = change_7d_pct if change_7d_pct is not None else 0.0
    c1 = daily_change_pct if daily_change_pct is not None else 0.0

    if consecutive_down_days >= 3 and (c7 <= -3.0 or curr < ma7 * 0.98):
        return "连续阴跌"
    if c7 <= -4.0 or (c1 <= -3.0 and curr < ma7):
        return "明显下跌"
    if (c7 >= 3.0 and consecutive_down_days == 0) or (curr > ma7 > ma20 * 1.01 and c1 >= 0.0):
        return "明显上涨"
    if (c7 >= 1.0 or ma7 > ma20 * 1.005) and consecutive_down_days <= 1:
        return "温和上涨"
    if c7 <= -1.0 or consecutive_down_days >= 2 or curr < ma7 * 0.985:
        return "弱势回调"
    return "横盘震荡"


def analyze_position(
    position: PositionRecord,
    snapshot: MarketSnapshot,
    forecast: ForecastResult,
) -> PositionAnalysis:
    """Evaluate BUFF/RMB breakeven prices, unrealized PnL, and stop-loss trend signals."""
    qty = max(1, int(position.quantity or 1))
    buy_price = _finite_positive(position.buy_price) or 1.0
    s_rate = min(0.50, _finite_non_negative(position.sell_fee_rate, 0.015))
    w_rate = min(0.50, _finite_non_negative(position.withdraw_fee_rate, 0.01))
    stop_loss_tol = min(0.60, max(0.02, _finite_non_negative(position.stop_loss_pct, 0.12)))

    current_sell_min = (
        _finite_positive(snapshot.sell_min_price)
        or _finite_positive(forecast.current_price)
        or buy_price
    )
    current_buy_max = _finite_non_negative(snapshot.buy_max_price, 0.0)

    buff_be_raw, rmb_be_raw = compute_breakeven_prices(
        buy_price=buy_price,
        sell_fee_rate=s_rate,
        withdraw_fee_rate=w_rate,
        quantity=qty,
    )
    buff_balance_sell_min_raw, net_sell_min_raw = compute_net_proceeds(
        gross_sell_price=current_sell_min,
        quantity=qty,
        sell_fee_rate=s_rate,
        withdraw_fee_rate=w_rate,
    )
    _, net_buy_max_raw = compute_net_proceeds(
        gross_sell_price=current_buy_max,
        quantity=qty,
        sell_fee_rate=s_rate,
        withdraw_fee_rate=w_rate,
    )

    total_cost = buy_price * qty
    unrealized_pnl_cny = round(net_sell_min_raw - total_cost, 2)
    unrealized_pnl_pct = round((unrealized_pnl_cny / total_cost) * 100.0, 2)
    needed_gain_pct = round(
        max(0.0, ((rmb_be_raw - current_sell_min) / current_sell_min) * 100.0), 2
    )
    drawdown_from_buy_pct = round(
        max(0.0, ((buy_price - current_sell_min) / buy_price) * 100.0), 2
    )

    daily_series = _extract_daily_series(snapshot, current_sell_min)
    recent_slice = daily_series[-90:]
    history_dates = [
        datetime.fromtimestamp(day * SECONDS_PER_DAY, tz=timezone.utc).date().isoformat()
        for day, _ in recent_slice
    ]
    history_prices = [round(price, 2) for _, price in recent_slice]

    bought_ts = _normalize_timestamp(position.bought_at)
    bought_day = bought_ts // SECONDS_PER_DAY if bought_ts > 0 else 0
    prices_since_buy = [
        price for day, price in daily_series if bought_day <= 0 or day >= bought_day
    ]
    peak_price_since_buy = max([buy_price, current_sell_min, *prices_since_buy])
    drawdown_from_peak_pct = round(
        max(0.0, ((peak_price_since_buy - current_sell_min) / peak_price_since_buy) * 100.0),
        2,
    )

    daily_change_pct: float | None = None
    if len(daily_series) >= 2 and daily_series[-2][1] > 0.0:
        daily_change_pct = round(
            ((daily_series[-1][1] - daily_series[-2][1]) / daily_series[-2][1]) * 100.0,
            2,
        )
    change_7d_pct = _lookup_lookback_change(daily_series, target_days=7, min_span_days=4)
    change_30d_pct = _lookup_lookback_change(daily_series, target_days=30, min_span_days=18)
    consecutive_down_days = _count_consecutive_down_days(daily_series)

    trend_status = _classify_trend(
        daily_series=daily_series,
        daily_change_pct=daily_change_pct,
        change_7d_pct=change_7d_pct,
        consecutive_down_days=consecutive_down_days,
    )

    support_price = _finite_positive(forecast.support_level) or round(current_sell_min * 0.90, 2)
    hard_stop = buy_price * (1.0 - stop_loss_tol)
    if peak_price_since_buy > buy_price * 1.05:
        trailing_stop = peak_price_since_buy * (1.0 - max(0.08, stop_loss_tol * 0.85))
        base_stop = max(hard_stop, trailing_stop)
    else:
        base_stop = hard_stop

    # If structural support sits just slightly above hard_stop, protect just beneath support.
    if hard_stop < support_price <= hard_stop * 1.04 and support_price < current_sell_min:
        stop_loss_price = round(support_price * 0.985, 2)
    else:
        stop_loss_price = round(max(0.01, base_stop), 2)

    is_rising_trend = trend_status in ("明显上涨", "温和上涨")
    is_profitable_rmb = net_sell_min_raw >= total_cost

    if is_profitable_rmb:
        # Profitable in RMB: never recommend panic stop-loss.
        base_risk = 8.0 if trend_status == "明显上涨" else 14.0
        if drawdown_from_peak_pct >= 8.0 and consecutive_down_days >= 2:
            risk_score = min(44.0, base_risk + drawdown_from_peak_pct * 1.5 + consecutive_down_days * 3.0)
        else:
            risk_score = max(5.0, base_risk - max(0.0, unrealized_pnl_pct) * 0.3)
        risk_score = round(risk_score, 1)

        if (is_rising_trend or unrealized_pnl_pct >= 2.0) and drawdown_from_peak_pct < 8.0:
            action_signal = "上涨持有"
        else:
            action_signal = "浮盈持有"

        if drawdown_from_peak_pct >= 8.0 and consecutive_down_days >= 2:
            lock_price = max(rmb_be_raw, round(peak_price_since_buy * 0.90, 2))
            estimated_stop_window = (
                f"当前仍处于净盈利状态，建议将移动止盈保护设在 ¥{lock_price:.0f} 附近，无需恐慌卖出"
            )
        else:
            estimated_stop_window = (
                f"当前盈利走势稳健，可继续持有；若后续有效跌破 ¥{stop_loss_price:.0f} 再评估离场"
            )
    elif current_sell_min >= buy_price * 0.985 and is_rising_trend:
        # Slight fee gap only while actively rising: hold patiently.
        risk_score = round(max(12.0, 24.0 - (change_7d_pct or 0.0)), 1)
        action_signal = "上涨持有"
        estimated_stop_window = (
            f"价格正向上修复手续费空间（距RMB回本仅差 {needed_gain_pct:.2f}%），建议继续持有观察"
        )
    else:
        # Underwater or weakening: score downside momentum and stop-loss proximity.
        score = 15.0
        loss_ratio = drawdown_from_buy_pct / max(1.0, stop_loss_tol * 100.0)
        score += min(38.0, loss_ratio * 28.0)
        if current_sell_min <= stop_loss_price:
            score += 14.0

        score += min(18.0, consecutive_down_days * 4.5)
        if change_7d_pct is not None and change_7d_pct < 0.0:
            score += min(15.0, abs(change_7d_pct) * 1.5)
        if daily_change_pct is not None and daily_change_pct < -1.0:
            score += min(8.0, abs(daily_change_pct) * 1.4)
        if current_sell_min < support_price:
            score += 8.0
        if forecast.downside_risk_pct >= 15.0:
            score += 6.0
        if current_buy_max > 0.0 and (current_sell_min - current_buy_max) / current_sell_min > 0.08:
            score += 5.0
        if is_rising_trend:
            score -= 12.0

        risk_score = round(min(100.0, max(5.0, score)), 1)

        if current_sell_min <= stop_loss_price and (
            consecutive_down_days >= 3
            or drawdown_from_buy_pct >= stop_loss_tol * 100.0 * 1.15
            or risk_score >= 78.0
        ):
            action_signal = "建议立即止损"
            estimated_stop_window = (
                f"已触发止损位(¥{stop_loss_price:.0f})且呈现{trend_status}，"
                f"建议尽快挂低或按买一求购价(¥{current_buy_max:.0f})止损离场"
                if current_buy_max > 0.0
                else f"已触发止损位(¥{stop_loss_price:.0f})且处于下跌趋势，建议尽快挂低止损离场"
            )
        elif risk_score >= 60.0:
            action_signal = "建议减仓止损"
            estimated_stop_window = (
                f"已逼近或跌破止损位(¥{stop_loss_price:.0f})，若未来 1-3 天未能重回支撑位 ¥{support_price:.0f} 上方建议止损"
            )
        elif risk_score >= 40.0:
            action_signal = "警惕下跌趋势"
            estimated_stop_window = (
                f"当前{trend_status}，若未来 3-5 天跌破 ¥{stop_loss_price:.0f} 或连跌延续，建议果断止损"
            )
        else:
            action_signal = "回调观望"
            estimated_stop_window = (
                f"当前小幅回调，关注支撑位 ¥{support_price:.0f} 与止损线 ¥{stop_loss_price:.0f}，跌破前暂持观望"
            )

    buff_be_rounded = round(buff_be_raw, 2)
    rmb_be_rounded = round(rmb_be_raw, 2)
    net_sell_min_rounded = round(net_sell_min_raw, 2)
    net_buy_max_rounded = round(net_buy_max_raw, 2)
    buff_balance_rounded = round(buff_balance_sell_min_raw, 2)

    c1_str = f"{daily_change_pct:+.2f}%" if daily_change_pct is not None else "样本不足"
    c7_str = f"{change_7d_pct:+.2f}%" if change_7d_pct is not None else "样本不足"
    sparse_note = (
        f"（注：当前仅有 {len(daily_series)} 天历史点，趋势置信度偏低，随每日运行积累快照将更精准）"
        if len(daily_series) <= 3
        else ""
    )

    buy_max_note = (
        f"；若按最高求购¥{current_buy_max:.2f}立即出货，实际到手约¥{net_buy_max_rounded:.2f}"
        if current_buy_max > 0.0
        else ""
    )
    breakeven_note = (
        f"已超RMB回本价（净浮盈 {unrealized_pnl_pct:+.2f}% / ¥{unrealized_pnl_cny:+.2f}）"
        if is_profitable_rmb
        else f"需上涨 {needed_gain_pct:.2f}% 才可RMB回本（当前净浮亏 ¥{abs(unrealized_pnl_cny):.2f} / {unrealized_pnl_pct:.2f}%）"
    )

    summary_text = (
        f"【持仓结论：{action_signal}（风险评分 {risk_score:.1f}/100）】"
        f"购入单价¥{buy_price:.2f}×{qty}件（总投入¥{total_cost:.2f}），"
        f"按卖出费率{s_rate * 100:.1f}%+提现费率{w_rate * 100:.1f}%(最低¥2)："
        f"BUFF余额保本价 ¥{buff_be_rounded:.2f}，提现RMB到手回本价 ¥{rmb_be_rounded:.2f}。"
        f"当前最低在售¥{current_sell_min:.2f}（卖出提现净到手¥{net_sell_min_rounded:.2f}），"
        f"{breakeven_note}{buy_max_note}。"
        f"日走势：{trend_status}（单日{c1_str}，7日{c7_str}，连跌{consecutive_down_days}天，距高点回撤{drawdown_from_peak_pct:.2f}%），"
        f"支撑位¥{support_price:.2f}，参考止损位¥{stop_loss_price:.2f}。{estimated_stop_window}。{sparse_note}"
    )

    return PositionAnalysis(
        goods_id=position.goods_id,
        item_name_cn=position.item_name_cn or snapshot.name_cn,
        quantity=qty,
        buy_price=round(buy_price, 2),
        current_sell_min=round(current_sell_min, 2),
        current_buy_max=round(current_buy_max, 2),
        sell_fee_rate=round(s_rate, 4),
        withdraw_fee_rate=round(w_rate, 4),
        buff_breakeven_price=buff_be_rounded,
        rmb_breakeven_price=rmb_be_rounded,
        net_proceeds_sell_min=net_sell_min_rounded,
        net_proceeds_buy_max=net_buy_max_rounded,
        buff_balance_sell_min=buff_balance_rounded,
        unrealized_pnl_cny=unrealized_pnl_cny,
        unrealized_pnl_pct=unrealized_pnl_pct,
        needed_gain_to_rmb_breakeven_pct=needed_gain_pct,
        drawdown_from_buy_pct=drawdown_from_buy_pct,
        drawdown_from_peak_pct=drawdown_from_peak_pct,
        peak_price_since_buy=round(peak_price_since_buy, 2),
        trend_status=trend_status,
        daily_change_pct=daily_change_pct,
        change_7d_pct=change_7d_pct,
        change_30d_pct=change_30d_pct,
        consecutive_down_days=consecutive_down_days,
        support_price=round(support_price, 2),
        stop_loss_price=stop_loss_price,
        action_signal=action_signal,
        risk_score=risk_score,
        estimated_stop_window=estimated_stop_window,
        summary_text=summary_text,
        history_dates=history_dates,
        history_prices=history_prices,
    )
