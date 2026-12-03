"""Smoke tests for src/charts.py and src/app.py (including KnifeCatalogDialog and live status badge)."""

from __future__ import annotations

import time
import tkinter as tk
from unittest.mock import MagicMock

from src.app import BuffMonitorApp, KnifeCatalogDialog
from src.charts import ForecastChartPanel
from src.models import MarketSnapshot, PricePoint
from src.predictor import predict_3m_floor
from src.storage import Storage


def test_chart_and_app_smoke(tmp_storage: Storage) -> None:
    now = int(time.time())
    snap = MarketSnapshot(
        goods_id=42530,
        name_cn="蝴蝶刀（★）",
        sell_min_price=5580.0,
        buy_max_price=5450.0,
        sell_num=150,
        buy_num=40,
        steam_price_cny=6200.0,
        fetched_at=now,
        history=[
            PricePoint(timestamp=now - 5 * 86400, price=5500.0, source="buff_history"),
            PricePoint(timestamp=now - 2 * 86400, price=5540.0, source="buff_history"),
        ],
        recent_trades=[PricePoint(timestamp=now - 1800, price=5560.0, source="buff_trade")],
        data_note="smoke-test",
        is_live=True,
        price_source="buff_live",
    )
    tmp_storage.save_snapshot(snap)
    fc = predict_3m_floor(snap)

    mock_client = MagicMock()
    mock_client.get_rate_limit_status.return_value = {
        "status": "正常",
        "requests": 1,
        "has_cookie": False,
        "min_interval_sec": 0.5,
        "last_price_source": "buff_live",
        "last_live_at": now,
        "last_live_error": "",
    }

    root = tk.Tk()
    root.withdraw()
    try:
        app = BuffMonitorApp(
            root,
            storage=tmp_storage,
            client=mock_client,
            auto_start_refresh=False,
        )
        assert len(app.watchlist) == 20
        assert 42530 in app.forecasts
        assert isinstance(app.chart_panel, ForecastChartPanel)
        assert "实时联网已更新" in app.live_badge_var.get()
        assert "网易BUFF" in app.live_badge_var.get()

        # Render chart explicitly with populated snapshot + forecast and then clear
        app.chart_panel.update_chart(snap, fc, "蝴蝶刀（★）")
        app.chart_panel.clear()

        # Smoke test cascading KnifeCatalogDialog with official zh-CN names
        dlg = KnifeCatalogDialog(root)
        dlg.withdraw()
        dlg.knife_var.set("蝴蝶刀")
        dlg._on_knife_changed()
        assert "渐变大理石" in list(dlg.finish_combo["values"])
        assert "噩梦之夜" in list(dlg.finish_combo["values"])
        dlg.finish_var.set("渐变大理石")
        dlg.wear_var.set("崭新出厂")
        dlg.stattrak_var.set("仅普通")
        dlg._apply_filters()
        assert len(dlg._current_items) == 1
        assert dlg._current_items[0].name_cn == "蝴蝶刀（★） | 渐变大理石 (崭新出厂)"
        dlg.destroy()

        root.update_idletasks()
        app.shutdown()
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
