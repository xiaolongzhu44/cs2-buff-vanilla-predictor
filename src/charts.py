"""Matplotlib chart widget for CS2 BUFF price history and 90-day floor forecast."""

from __future__ import annotations

from datetime import datetime
import tkinter as tk
from tkinter import ttk

import matplotlib
matplotlib.use("TkAgg")

from matplotlib import pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import matplotlib.dates as mdates
from matplotlib.figure import Figure
import matplotlib.ticker as mticker

from src.models import (
    ForecastResult,
    MarketSnapshot,
    PositionAnalysis,
    RentVsBuyAnalysis,
)

# Dark financial terminal palette shared with app.py
BG_PANEL = "#161b22"
BG_PLOT = "#0d1117"
BORDER_COLOR = "#30363d"
TEXT_PRIMARY = "#e6edf3"
TEXT_MUTED = "#8b949e"
COLOR_HISTORY = "#58a6ff"
COLOR_TRADE = "#d2a8ff"
COLOR_MEDIAN = "#3fb950"
COLOR_FLOOR = "#f85149"
COLOR_UPPER = "#8b949e"
COLOR_BAND = "#f85149"
COLOR_SUPPORT = "#d29922"
COLOR_BUY = "#2ea043"
COLOR_SELL = "#79c0ff"


def configure_matplotlib_fonts() -> None:
    """Configure matplotlib to render Chinese characters and minus signs cleanly."""
    plt.rcParams["font.sans-serif"] = [
        "Microsoft YaHei",
        "SimHei",
        "SimSun",
        "KaiTi",
        "DejaVu Sans",
    ]
    plt.rcParams["axes.unicode_minus"] = False


configure_matplotlib_fonts()


def _parse_date_str(date_str: str) -> datetime:
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(date_str, fmt)
        except ValueError:
            continue
    return datetime.now()


class ForecastChartPanel(ttk.Frame):
    """Embedded matplotlib panel plotting history/order-book and 90-day forecast band."""

    def __init__(self, master: tk.Misc, **kwargs) -> None:
        super().__init__(master, **kwargs)
        configure_matplotlib_fonts()

        self.figure = Figure(figsize=(6.8, 3.8), dpi=100, facecolor=BG_PANEL)
        self.ax = self.figure.add_subplot(111)
        self.figure.subplots_adjust(left=0.11, right=0.96, top=0.86, bottom=0.16)

        self.canvas = FigureCanvasTkAgg(self.figure, master=self)
        self.canvas_widget = self.canvas.get_tk_widget()
        self.canvas_widget.configure(bg=BG_PANEL, highlightthickness=0)
        self.canvas_widget.pack(fill=tk.BOTH, expand=True)

        self.clear()

    def clear(self, message: str = "请在上方列表中选择任意饰品，查看历史走势与未来3个月底价预测") -> None:
        """Reset chart with an informational placeholder message."""
        self.ax.clear()
        self._style_axes()
        self.ax.text(
            0.5,
            0.5,
            message,
            transform=self.ax.transAxes,
            ha="center",
            va="center",
            color=TEXT_MUTED,
            fontsize=11,
        )
        self.ax.set_xticks([])
        self.ax.set_yticks([])
        self.canvas.draw_idle()

    def _style_axes(self) -> None:
        self.ax.set_facecolor(BG_PLOT)
        for spine in self.ax.spines.values():
            spine.set_color(BORDER_COLOR)
            spine.set_linewidth(0.8)
        self.ax.tick_params(colors=TEXT_MUTED, labelsize=8.5)
        self.ax.grid(True, linestyle="--", linewidth=0.5, color=BORDER_COLOR, alpha=0.65)

    def update_chart(
        self,
        snapshot: MarketSnapshot | None,
        forecast: ForecastResult | None,
        item_name: str = "",
    ) -> None:
        """Render historical points, bid/ask anchors, and 90-day floor forecast band."""
        if snapshot is None or forecast is None:
            self.clear("暂无该饰品的预测数据，请点击“立即刷新”获取实时盘口")
            return

        self.ax.clear()
        self._style_axes()

        title_name = item_name or snapshot.name_cn or f"Goods #{snapshot.goods_id}"
        now_dt = datetime.fromtimestamp(snapshot.fetched_at) if snapshot.fetched_at > 0 else datetime.now()

        # 1. Historical price series (if available)
        hist_points = sorted(snapshot.history, key=lambda p: p.timestamp)
        all_prices: list[float] = []

        if len(hist_points) >= 2:
            hist_dates = [datetime.fromtimestamp(p.timestamp) for p in hist_points]
            hist_prices = [p.price for p in hist_points]
            all_prices.extend(hist_prices)
            self.ax.plot(
                hist_dates,
                hist_prices,
                color=COLOR_HISTORY,
                linewidth=1.8,
                label=f"历史走势 ({len(hist_points)}点)",
                zorder=4,
            )
        elif len(hist_points) == 1:
            dt = datetime.fromtimestamp(hist_points[0].timestamp)
            all_prices.append(hist_points[0].price)
            self.ax.scatter(
                [dt],
                [hist_points[0].price],
                color=COLOR_HISTORY,
                s=36,
                label="历史快照",
                zorder=5,
            )

        # 2. Recent trades scatter (if available)
        trades = sorted(snapshot.recent_trades, key=lambda p: p.timestamp)
        if trades:
            t_dates = [datetime.fromtimestamp(p.timestamp) for p in trades]
            t_prices = [p.price for p in trades]
            all_prices.extend(t_prices)
            self.ax.scatter(
                t_dates,
                t_prices,
                color=COLOR_TRADE,
                s=22,
                alpha=0.85,
                marker="o",
                label=f"近期成交 ({len(trades)}笔)",
                zorder=5,
            )

        # 3. Current sell_min & buy_max point markers
        if snapshot.sell_min_price > 0:
            all_prices.append(snapshot.sell_min_price)
            self.ax.scatter(
                [now_dt],
                [snapshot.sell_min_price],
                color=COLOR_SELL,
                s=45,
                marker="D",
                label=f"当前最低在售 ¥{snapshot.sell_min_price:,.0f}",
                zorder=6,
            )
        if snapshot.buy_max_price > 0:
            all_prices.append(snapshot.buy_max_price)
            self.ax.scatter(
                [now_dt],
                [snapshot.buy_max_price],
                color=COLOR_BUY,
                s=40,
                marker="^",
                label=f"当前最高求购 ¥{snapshot.buy_max_price:,.0f}",
                zorder=6,
            )

        # 4. 90-day forecast band
        if forecast.daily_dates and forecast.daily_floor and forecast.daily_median and forecast.daily_upper:
            f_dates = [_parse_date_str(d) for d in forecast.daily_dates]
            n = min(len(f_dates), len(forecast.daily_floor), len(forecast.daily_median), len(forecast.daily_upper))
            f_dates = f_dates[:n]
            f_floor = forecast.daily_floor[:n]
            f_median = forecast.daily_median[:n]
            f_upper = forecast.daily_upper[:n]

            all_prices.extend(f_floor)
            all_prices.extend(f_upper)

            # Anchor lines from now_dt to first forecast date so chart looks continuous
            if f_dates and forecast.current_price > 0:
                conn_dates = [now_dt, f_dates[0]]
                self.ax.plot(conn_dates, [forecast.current_price, f_median[0]], color=COLOR_MEDIAN, linewidth=1.2, alpha=0.6)
                self.ax.plot(conn_dates, [forecast.current_price, f_floor[0]], color=COLOR_FLOOR, linewidth=1.1, linestyle="--", alpha=0.6)

            self.ax.fill_between(
                f_dates,
                f_floor,
                f_upper,
                color=COLOR_BAND,
                alpha=0.14,
                label="90天预测区间 (底价-上沿)",
                zorder=2,
            )
            self.ax.plot(
                f_dates,
                f_upper,
                color=COLOR_UPPER,
                linewidth=1.0,
                linestyle=":",
                alpha=0.85,
                label="预估上沿",
                zorder=3,
            )
            self.ax.plot(
                f_dates,
                f_median,
                color=COLOR_MEDIAN,
                linewidth=1.8,
                label=f"预估中位 ¥{forecast.predicted_median_90d:,.0f}",
                zorder=4,
            )
            self.ax.plot(
                f_dates,
                f_floor,
                color=COLOR_FLOOR,
                linewidth=1.9,
                linestyle="--",
                label=f"预估3个月底价 ¥{forecast.predicted_floor_90d:,.0f}",
                zorder=5,
            )

            # Annotate final 90-day floor at right edge
            self.ax.annotate(
                f"底价 ¥{forecast.predicted_floor_90d:,.0f}",
                xy=(f_dates[-1], f_floor[-1]),
                xytext=(-65, -14),
                textcoords="offset points",
                color=COLOR_FLOOR,
                fontsize=8.5,
                fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.2", fc=BG_PANEL, ec=COLOR_FLOOR, alpha=0.9),
            )

        # 5. Support level line
        if forecast.support_level > 0:
            all_prices.append(forecast.support_level)
            self.ax.axhline(
                forecast.support_level,
                color=COLOR_SUPPORT,
                linewidth=1.1,
                linestyle="-.",
                alpha=0.85,
                label=f"关键支撑位 ¥{forecast.support_level:,.0f}",
                zorder=3,
            )

        # Vertical divider for "Today"
        self.ax.axvline(now_dt, color=TEXT_MUTED, linewidth=0.9, linestyle=":", alpha=0.7)

        # Y-axis formatting & padding
        if all_prices:
            p_min = min(all_prices)
            p_max = max(all_prices)
            span = max(p_max - p_min, p_max * 0.08, 10.0)
            self.ax.set_ylim(max(0.0, p_min - span * 0.14), p_max + span * 0.16)

        self.ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"¥{x:,.0f}"))
        self.ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=8))
        self.ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))

        source_tag = {
            "buff_live": "网易BUFF实时",
            "waxpeer_live": "Waxpeer实时折算",
            "sqlite_cache": "本地缓存(非实时)",
        }.get(getattr(snapshot, "price_source", "buff_live"), "实时盘口")
        if not getattr(snapshot, "is_live", True):
            source_tag = "本地缓存(非实时)"

        self.ax.set_title(
            f"{title_name}  |  90天底价预估走势图 [{source_tag}]",
            color=TEXT_PRIMARY,
            fontsize=10.5,
            fontweight="bold",
            pad=10,
            loc="left",
        )

        legend = self.ax.legend(
            loc="upper left",
            fontsize=7.8,
            facecolor=BG_PANEL,
            edgecolor=BORDER_COLOR,
            labelcolor=TEXT_PRIMARY,
            framealpha=0.88,
            ncol=2,
        )
        legend.set_zorder(10)

        self.canvas.draw_idle()

    def update_position_chart(
        self,
        analysis: PositionAnalysis | None,
        forecast: ForecastResult | None = None,
        item_name: str = "",
    ) -> None:
        """Plot daily history + forecast alongside buy, BUFF/RMB breakeven, stop-loss, and support lines."""
        if analysis is None:
            title_prefix = f"【{item_name}】" if item_name else "当前饰品"
            self.clear(
                f"{title_prefix}尚未录入购入持仓记录\n"
                "请点击上方“我的持仓/止损”或右侧“录入购入价”，即可查看每日走势、回本线与止损线"
            )
            return

        self.ax.clear()
        self._style_axes()

        all_prices: list[float] = [
            analysis.buy_price,
            analysis.buff_breakeven_price,
            analysis.rmb_breakeven_price,
            analysis.stop_loss_price,
            analysis.support_price,
        ]
        if analysis.current_sell_min > 0:
            all_prices.append(analysis.current_sell_min)

        hist_dates = [_parse_date_str(d) for d in analysis.history_dates]
        hist_prices = list(analysis.history_prices)
        n_hist = min(len(hist_dates), len(hist_prices))
        hist_dates = hist_dates[:n_hist]
        hist_prices = hist_prices[:n_hist]
        all_prices.extend(p for p in hist_prices if p > 0)

        now_dt = hist_dates[-1] if hist_dates else datetime.now()
        if n_hist >= 2:
            self.ax.plot(
                hist_dates,
                hist_prices,
                color=COLOR_HISTORY,
                linewidth=2.0,
                marker="o",
                markersize=3.2,
                label=f"每日价格走势 ({n_hist}天)",
                zorder=5,
            )
        elif n_hist == 1:
            self.ax.scatter(
                hist_dates,
                hist_prices,
                color=COLOR_HISTORY,
                s=45,
                label=f"当前在售 ¥{hist_prices[0]:,.0f}",
                zorder=6,
            )

        # Optional 90-day forecast band on the right
        if (
            forecast is not None
            and forecast.daily_dates
            and forecast.daily_median
            and forecast.daily_floor
        ):
            f_dates = [_parse_date_str(d) for d in forecast.daily_dates]
            nf = min(len(f_dates), len(forecast.daily_median), len(forecast.daily_floor))
            f_dates = f_dates[:nf]
            f_med = forecast.daily_median[:nf]
            f_flr = forecast.daily_floor[:nf]
            if nf > 0:
                all_prices.extend(f_med)
                all_prices.extend(f_flr)
                if hist_dates:
                    self.ax.plot(
                        [now_dt, f_dates[0]],
                        [hist_prices[-1], f_med[0]],
                        color=COLOR_TRADE,
                        linewidth=1.1,
                        alpha=0.6,
                    )
                self.ax.fill_between(
                    f_dates,
                    f_flr,
                    f_med,
                    color=COLOR_TRADE,
                    alpha=0.10,
                    label="未来90天底价-中位预测区间",
                    zorder=2,
                )
                self.ax.plot(
                    f_dates,
                    f_med,
                    color=COLOR_TRADE,
                    linewidth=1.3,
                    linestyle=":",
                    alpha=0.85,
                    label="未来90天中位预测",
                    zorder=3,
                )

        # Reference lines: Buy, BUFF breakeven, RMB breakeven, Stop-loss, Support
        self.ax.axhline(
            analysis.rmb_breakeven_price,
            color=COLOR_MEDIAN,
            linewidth=1.9,
            linestyle="-",
            label=f"RMB到手回本价 ¥{analysis.rmb_breakeven_price:,.0f}",
            zorder=4,
        )
        self.ax.axhline(
            analysis.buff_breakeven_price,
            color=COLOR_SUPPORT,
            linewidth=1.3,
            linestyle="-.",
            label=f"BUFF余额回本价 ¥{analysis.buff_breakeven_price:,.0f}",
            zorder=4,
        )
        self.ax.axhline(
            analysis.buy_price,
            color=TEXT_PRIMARY,
            linewidth=1.1,
            linestyle=":",
            alpha=0.85,
            label=f"买入单价 ¥{analysis.buy_price:,.0f}",
            zorder=3,
        )
        self.ax.axhline(
            analysis.stop_loss_price,
            color=COLOR_FLOOR,
            linewidth=1.8,
            linestyle="--",
            label=f"参考止损价 ¥{analysis.stop_loss_price:,.0f}",
            zorder=4,
        )
        if analysis.support_price > 0:
            self.ax.axhline(
                analysis.support_price,
                color=COLOR_TRADE,
                linewidth=1.1,
                linestyle=":",
                alpha=0.8,
                label=f"关键支撑位 ¥{analysis.support_price:,.0f}",
                zorder=3,
            )

        # Subtle profit vs stop-loss shading
        valid_prices = [p for p in all_prices if p > 0]
        if valid_prices:
            p_min = min(valid_prices)
            p_max = max(valid_prices)
            span = max(p_max - p_min, p_max * 0.08, 20.0)
            y_lo = max(0.0, p_min - span * 0.14)
            y_hi = p_max + span * 0.18
            self.ax.set_ylim(y_lo, y_hi)
            if y_hi > analysis.rmb_breakeven_price:
                self.ax.axhspan(
                    analysis.rmb_breakeven_price,
                    y_hi,
                    color=COLOR_MEDIAN,
                    alpha=0.05,
                    zorder=1,
                )
            if analysis.stop_loss_price > y_lo:
                self.ax.axhspan(
                    y_lo,
                    analysis.stop_loss_price,
                    color=COLOR_FLOOR,
                    alpha=0.06,
                    zorder=1,
                )

        if analysis.current_sell_min > 0:
            self.ax.scatter(
                [now_dt],
                [analysis.current_sell_min],
                color=COLOR_SELL,
                s=46,
                marker="D",
                zorder=7,
            )

        self.ax.axvline(now_dt, color=TEXT_MUTED, linewidth=0.9, linestyle=":", alpha=0.7)
        self.ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"¥{x:,.0f}"))
        self.ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=8))
        self.ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))

        title_name = item_name or analysis.item_name_cn or f"Goods #{analysis.goods_id}"
        self.ax.set_title(
            f"{title_name}  |  持仓止损与回本分析 [{analysis.action_signal} · 风险{analysis.risk_score:.0f}]",
            color=TEXT_PRIMARY,
            fontsize=10.5,
            fontweight="bold",
            pad=10,
            loc="left",
        )

        legend = self.ax.legend(
            loc="upper left",
            fontsize=7.6,
            facecolor=BG_PANEL,
            edgecolor=BORDER_COLOR,
            labelcolor=TEXT_PRIMARY,
            framealpha=0.88,
            ncol=2,
        )
        legend.set_zorder(10)

        self.canvas.draw_idle()

    def update_rent_vs_buy_chart(
        self,
        analysis: RentVsBuyAnalysis | None,
        item_name: str = "",
    ) -> None:
        """Plot cumulative rent cost vs buy downside/median net costs across the horizon."""
        if analysis is None or not analysis.daily_cum_rent:
            title_prefix = f"【{item_name}】" if item_name else "当前饰品"
            self.clear(
                f"{title_prefix}暂无租金记录\n"
                "请点击上方“租金记录/管理”或右侧“录入租金”填写日租金，即可对比租买性价比曲线"
            )
            return

        self.ax.clear()
        self._style_axes()

        n = min(
            len(analysis.daily_cum_rent),
            len(analysis.daily_buy_downside_cost),
            len(analysis.daily_buy_median_cost),
        )
        if n <= 0:
            self.clear("暂无有效的租买对比曲线数据")
            return

        days = list(range(1, n + 1))
        cum_rent = analysis.daily_cum_rent[:n]
        buy_floor = analysis.daily_buy_downside_cost[:n]
        buy_median = analysis.daily_buy_median_cost[:n]

        # Shading between cumulative rent and floor-scenario buy cost
        self.ax.fill_between(
            days,
            cum_rent,
            buy_floor,
            where=[r <= b for r, b in zip(cum_rent, buy_floor)],
            interpolate=True,
            color=COLOR_MEDIAN,
            alpha=0.12,
            label="租赁省钱区间 (底价情景)",
            zorder=2,
        )
        self.ax.fill_between(
            days,
            cum_rent,
            buy_floor,
            where=[r > b for r, b in zip(cum_rent, buy_floor)],
            interpolate=True,
            color=COLOR_FLOOR,
            alpha=0.10,
            label="买断省钱区间 (底价情景)",
            zorder=2,
        )

        self.ax.plot(
            days,
            cum_rent,
            color=COLOR_SUPPORT,
            linewidth=2.2,
            label=f"累计租金成本 (¥{analysis.total_rent_cost:,.0f})",
            zorder=5,
        )
        self.ax.plot(
            days,
            buy_floor,
            color=COLOR_FLOOR,
            linewidth=2.0,
            linestyle="--",
            label=f"买入底价情景成本 (¥{analysis.buy_downside_cost:,.0f})",
            zorder=4,
        )
        self.ax.plot(
            days,
            buy_median,
            color=COLOR_MEDIAN,
            linewidth=1.8,
            linestyle="-.",
            label=f"买入中位情景净成本 (¥{analysis.buy_median_net_cost:,.0f})",
            zorder=4,
        )

        self.ax.axhline(0.0, color=TEXT_MUTED, linewidth=0.9, linestyle=":", alpha=0.75)

        # Highlight crossover point where cumulative rent crosses floor buy cost
        cross_day: int | None = None
        for idx in range(1, n):
            prev_diff = cum_rent[idx - 1] - buy_floor[idx - 1]
            curr_diff = cum_rent[idx] - buy_floor[idx]
            if (prev_diff <= 0 <= curr_diff) or (prev_diff >= 0 >= curr_diff):
                cross_day = days[idx]
                break

        if cross_day is not None:
            cross_cost = cum_rent[cross_day - 1]
            self.ax.axvline(cross_day, color=COLOR_HISTORY, linewidth=1.1, linestyle=":", alpha=0.85, zorder=3)
            self.ax.scatter([cross_day], [cross_cost], color=COLOR_HISTORY, s=46, zorder=6)
            self.ax.annotate(
                f"成本交叉 第{cross_day}天 (¥{cross_cost:,.0f})",
                xy=(cross_day, cross_cost),
                xytext=(8, 10),
                textcoords="offset points",
                color=COLOR_HISTORY,
                fontsize=8.5,
                fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.2", fc=BG_PANEL, ec=COLOR_HISTORY, alpha=0.92),
            )
        elif analysis.breakeven_days_at_floor is not None and 0 < analysis.breakeven_days_at_floor <= n:
            b_day = analysis.breakeven_days_at_floor
            self.ax.axvline(b_day, color=COLOR_HISTORY, linewidth=1.1, linestyle=":", alpha=0.85, zorder=3)
            self.ax.annotate(
                f"底价盈亏平衡 ≈{b_day:.0f}天",
                xy=(b_day, cum_rent[min(n - 1, max(0, int(round(b_day)) - 1))]),
                xytext=(8, -16),
                textcoords="offset points",
                color=COLOR_HISTORY,
                fontsize=8.5,
                fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.2", fc=BG_PANEL, ec=COLOR_HISTORY, alpha=0.92),
            )

        all_vals = cum_rent + buy_floor + buy_median + [0.0]
        v_min = min(all_vals)
        v_max = max(all_vals)
        span = max(v_max - v_min, 50.0)
        self.ax.set_ylim(v_min - span * 0.12, v_max + span * 0.18)
        self.ax.set_xlim(1, max(2, n))

        self.ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"¥{x:,.0f}"))
        self.ax.xaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"第{int(x)}天"))
        self.ax.xaxis.set_major_locator(mticker.MaxNLocator(integer=True, nbins=7))

        title_name = item_name or f"Goods #{analysis.goods_id}"
        self.ax.set_title(
            f"{title_name}  |  {analysis.horizon_days}天租买累计成本对比 [{analysis.recommendation}]",
            color=TEXT_PRIMARY,
            fontsize=10.5,
            fontweight="bold",
            pad=10,
            loc="left",
        )

        legend = self.ax.legend(
            loc="upper left",
            fontsize=7.8,
            facecolor=BG_PANEL,
            edgecolor=BORDER_COLOR,
            labelcolor=TEXT_PRIMARY,
            framealpha=0.88,
            ncol=2,
        )
        legend.set_zorder(10)

        self.canvas.draw_idle()

    def update_position_chart(
        self,
        analysis: PositionAnalysis | None,
        forecast: ForecastResult | None = None,
        item_name: str = "",
    ) -> None:
        """Plot daily history + forecast alongside buy, BUFF/RMB breakeven, stop-loss, and support lines."""
        if analysis is None:
            title_prefix = f"【{item_name}】" if item_name else "当前饰品"
            self.clear(
                f"{title_prefix}尚未录入购入持仓记录\n"
                "请点击上方“我的持仓/止损”或右侧“录入购入价”，即可查看每日走势、回本线与止损线"
            )
            return

        self.ax.clear()
        self._style_axes()

        all_prices: list[float] = [
            analysis.buy_price,
            analysis.buff_breakeven_price,
            analysis.rmb_breakeven_price,
            analysis.stop_loss_price,
            analysis.support_price,
        ]
        if analysis.current_sell_min > 0:
            all_prices.append(analysis.current_sell_min)

        hist_dates = [_parse_date_str(d) for d in analysis.history_dates]
        hist_prices = list(analysis.history_prices)
        n_hist = min(len(hist_dates), len(hist_prices))
        hist_dates = hist_dates[:n_hist]
        hist_prices = hist_prices[:n_hist]
        all_prices.extend(p for p in hist_prices if p > 0)

        now_dt = hist_dates[-1] if hist_dates else datetime.now()
        if n_hist >= 2:
            self.ax.plot(
                hist_dates,
                hist_prices,
                color=COLOR_HISTORY,
                linewidth=2.0,
                marker="o",
                markersize=3.2,
                label=f"每日价格走势 ({n_hist}天)",
                zorder=5,
            )
        elif n_hist == 1:
            self.ax.scatter(
                hist_dates,
                hist_prices,
                color=COLOR_HISTORY,
                s=45,
                label=f"当前在售 ¥{hist_prices[0]:,.0f}",
                zorder=6,
            )

        # Optional 90-day forecast band on the right
        if (
            forecast is not None
            and forecast.daily_dates
            and forecast.daily_median
            and forecast.daily_floor
        ):
            f_dates = [_parse_date_str(d) for d in forecast.daily_dates]
            nf = min(len(f_dates), len(forecast.daily_median), len(forecast.daily_floor))
            f_dates = f_dates[:nf]
            f_med = forecast.daily_median[:nf]
            f_flr = forecast.daily_floor[:nf]
            if nf > 0:
                all_prices.extend(f_med)
                all_prices.extend(f_flr)
                if hist_dates:
                    self.ax.plot(
                        [now_dt, f_dates[0]],
                        [hist_prices[-1], f_med[0]],
                        color=COLOR_TRADE,
                        linewidth=1.1,
                        alpha=0.6,
                    )
                self.ax.fill_between(
                    f_dates,
                    f_flr,
                    f_med,
                    color=COLOR_TRADE,
                    alpha=0.10,
                    label="未来90天底价-中位预测区间",
                    zorder=2,
                )
                self.ax.plot(
                    f_dates,
                    f_med,
                    color=COLOR_TRADE,
                    linewidth=1.3,
                    linestyle=":",
                    alpha=0.85,
                    label="未来90天中位预测",
                    zorder=3,
                )

        # Reference lines: Buy, BUFF breakeven, RMB breakeven, Stop-loss, Support
        self.ax.axhline(
            analysis.rmb_breakeven_price,
            color=COLOR_MEDIAN,
            linewidth=1.9,
            linestyle="-",
            label=f"RMB到手回本价 ¥{analysis.rmb_breakeven_price:,.0f}",
            zorder=4,
        )
        self.ax.axhline(
            analysis.buff_breakeven_price,
            color=COLOR_SUPPORT,
            linewidth=1.3,
            linestyle="-.",
            label=f"BUFF余额回本价 ¥{analysis.buff_breakeven_price:,.0f}",
            zorder=4,
        )
        self.ax.axhline(
            analysis.buy_price,
            color=TEXT_PRIMARY,
            linewidth=1.1,
            linestyle=":",
            alpha=0.85,
            label=f"买入单价 ¥{analysis.buy_price:,.0f}",
            zorder=3,
        )
        self.ax.axhline(
            analysis.stop_loss_price,
            color=COLOR_FLOOR,
            linewidth=1.8,
            linestyle="--",
            label=f"参考止损价 ¥{analysis.stop_loss_price:,.0f}",
            zorder=4,
        )
        if analysis.support_price > 0:
            self.ax.axhline(
                analysis.support_price,
                color=COLOR_TRADE,
                linewidth=1.1,
                linestyle=":",
                alpha=0.8,
                label=f"关键支撑位 ¥{analysis.support_price:,.0f}",
                zorder=3,
            )

        # Subtle profit vs stop-loss shading
        valid_prices = [p for p in all_prices if p > 0]
        if valid_prices:
            p_min = min(valid_prices)
            p_max = max(valid_prices)
            span = max(p_max - p_min, p_max * 0.08, 20.0)
            y_lo = max(0.0, p_min - span * 0.14)
            y_hi = p_max + span * 0.18
            self.ax.set_ylim(y_lo, y_hi)
            if y_hi > analysis.rmb_breakeven_price:
                self.ax.axhspan(
                    analysis.rmb_breakeven_price,
                    y_hi,
                    color=COLOR_MEDIAN,
                    alpha=0.05,
                    zorder=1,
                )
            if analysis.stop_loss_price > y_lo:
                self.ax.axhspan(
                    y_lo,
                    analysis.stop_loss_price,
                    color=COLOR_FLOOR,
                    alpha=0.06,
                    zorder=1,
                )

        if analysis.current_sell_min > 0:
            self.ax.scatter(
                [now_dt],
                [analysis.current_sell_min],
                color=COLOR_SELL,
                s=46,
                marker="D",
                zorder=7,
            )

        self.ax.axvline(now_dt, color=TEXT_MUTED, linewidth=0.9, linestyle=":", alpha=0.7)
        self.ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"¥{x:,.0f}"))
        self.ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=8))
        self.ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))

        title_name = item_name or analysis.item_name_cn or f"Goods #{analysis.goods_id}"
        self.ax.set_title(
            f"{title_name}  |  持仓止损与回本分析 [{analysis.action_signal} · 风险{analysis.risk_score:.0f}]",
            color=TEXT_PRIMARY,
            fontsize=10.5,
            fontweight="bold",
            pad=10,
            loc="left",
        )

        legend = self.ax.legend(
            loc="upper left",
            fontsize=7.6,
            facecolor=BG_PANEL,
            edgecolor=BORDER_COLOR,
            labelcolor=TEXT_PRIMARY,
            framealpha=0.88,
            ncol=2,
        )
        legend.set_zorder(10)

        self.canvas.draw_idle()
