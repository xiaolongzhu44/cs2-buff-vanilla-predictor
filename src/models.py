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
    """User-recorded rental price entry for a CS2 item."""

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
