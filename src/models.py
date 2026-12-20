"""Shared data models for CS2 BUFF monitor and 3-month floor price predictor."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ItemInfo:
    """Metadata describing a CS2 item on NetEase BUFF."""

    goods_id: int
    name_cn: str
    name_en: str
    category: str
    is_vanilla: bool
    icon_url: str = ""


@dataclass
class PricePoint:
    """A single price observation at a Unix timestamp (seconds)."""

    timestamp: int
    price: float
    source: str = "buff"


@dataclass
class MarketSnapshot:
    """Real-time order-book snapshot and available price history for an item."""

    goods_id: int
    name_cn: str
    sell_min_price: float
    buy_max_price: float
    sell_num: int
    buy_num: int
    steam_price_cny: float | None
    fetched_at: int
    history: list[PricePoint] = field(default_factory=list)
    recent_trades: list[PricePoint] = field(default_factory=list)
    data_note: str = ""
    is_live: bool = True
    price_source: str = "buff_live"
    live_error: str = ""


@dataclass
class ForecastResult:
    """3-month (90-day) floor price forecast output."""

    goods_id: int
    current_price: float
    predicted_floor_90d: float
    predicted_median_90d: float
    predicted_high_90d: float
    expected_change_pct: float
    downside_risk_pct: float
    support_level: float
    confidence: str
    method_summary: str
    daily_dates: list[str] = field(default_factory=list)
    daily_floor: list[float] = field(default_factory=list)
    daily_median: list[float] = field(default_factory=list)
    daily_upper: list[float] = field(default_factory=list)


@dataclass
class RentalRecord:
    """User-recorded or live-fetched rental price entry for a CS2 item."""

    goods_id: int
    item_name_cn: str
    daily_rent: float
    recorded_at: int
    record_id: int | None = None
    short_term_daily_rent: float | None = None
    long_term_daily_rent: float | None = None
    deposit: float = 0.0
    platform: str = "悠悠有品"
    note: str = ""
    is_live: bool = False
    source_detail: str = ""


@dataclass
class RentVsBuyAnalysis:
    """Cost-effectiveness comparison between renting and buying over a forecast horizon."""

    goods_id: int
    horizon_days: int
    current_price: float
    predicted_floor_price: float
    predicted_median_price: float
    effective_daily_rent: float
    total_rent_cost: float
    sell_fee_rate: float
    buy_downside_cost: float
    buy_median_net_cost: float
    annualized_rent_yield_pct: float
    rent_savings_floor: float
    rent_savings_median: float
    breakeven_drop_pct: float
    breakeven_days_at_floor: float | None
    recommendation: str
    recommendation_score: float
    summary_text: str
    daily_cum_rent: list[float] = field(default_factory=list)
    daily_buy_downside_cost: list[float] = field(default_factory=list)
    daily_buy_median_cost: list[float] = field(default_factory=list)


@dataclass
class PositionRecord:
    """Purchased CS2 item position record for fee breakeven and stop-loss tracking."""

    goods_id: int
    item_name_cn: str
    buy_price: float
    bought_at: int
    position_id: int | None = None
    quantity: int = 1
    platform: str = "网易BUFF"
    sell_fee_rate: float = 0.015
    withdraw_fee_rate: float = 0.01
    stop_loss_pct: float = 0.12
    note: str = ""


@dataclass
class PositionAnalysis:
    """Breakeven, unrealized PnL, and daily-trend stop-loss analysis for a purchased item."""

    goods_id: int
    item_name_cn: str
    quantity: int
    buy_price: float
    current_sell_min: float
    current_buy_max: float
    sell_fee_rate: float
    withdraw_fee_rate: float
    buff_breakeven_price: float
    rmb_breakeven_price: float
    net_proceeds_sell_min: float
    net_proceeds_buy_max: float
    buff_balance_sell_min: float
    unrealized_pnl_cny: float
    unrealized_pnl_pct: float
    needed_gain_to_rmb_breakeven_pct: float
    drawdown_from_buy_pct: float
    drawdown_from_peak_pct: float
    peak_price_since_buy: float
    trend_status: str
    daily_change_pct: float | None
    change_7d_pct: float | None
    change_30d_pct: float | None
    consecutive_down_days: int
    support_price: float
    stop_loss_price: float
    action_signal: str
    risk_score: float
    estimated_stop_window: str
    summary_text: str
    history_dates: list[str] = field(default_factory=list)
    history_prices: list[float] = field(default_factory=list)
