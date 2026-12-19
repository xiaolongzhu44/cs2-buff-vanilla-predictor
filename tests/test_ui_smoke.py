"""Smoke tests for src/charts.py and src/app.py (catalog, rental dialog, rent-vs-buy chart, CSV export)."""

from __future__ import annotations

import csv
from pathlib import Path
import time
import tkinter as tk
from unittest.mock import MagicMock

from src.app import BuffMonitorApp, KnifeCatalogDialog, RentalRecordDialog
from src.charts import ForecastChartPanel
from src.models import MarketSnapshot, PricePoint, RentalRecord
from src.predictor import predict_3m_floor
from src.rental_analyzer import analyze_rent_vs_buy
from src.storage import Storage


def test_chart_and_app_smoke(tmp_storage: Storage, tmp_path: Path) -> None:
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
    tmp_storage.add_rental_record(
        RentalRecord(
            goods_id=42530,
            item_name_cn="蝴蝶刀（★）",
            daily_rent=3.5,
            short_term_daily_rent=4.2,
            long_term_daily_rent=2.8,
            deposit=5600.0,
            platform="悠悠有品",
            note="initial",
            recorded_at=now,
        )
    )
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
        assert 42530 in app.rent_analyses
        assert isinstance(app.chart_panel, ForecastChartPanel)
        assert "实时联网已更新" in app.live_badge_var.get()
        assert "网易BUFF" in app.live_badge_var.get()

        # Table includes rental columns (日租金(¥) & 租买建议)
        tree_cols = list(app.tree["columns"])
        assert "daily_rent" in tree_cols
        assert "rent_advice" in tree_cols
        bfk_vals = app.tree.item("42530", "values")
        assert any("¥2.80/天" in str(v) for v in bfk_vals)

        # Render forecast chart and rent-vs-buy chart modes
        app.chart_panel.update_chart(snap, fc, "蝴蝶刀（★）")
        analysis = analyze_rent_vs_buy(snap, fc, tmp_storage.get_latest_rental(42530), horizon_days=90)
        app.chart_panel.update_rent_vs_buy_chart(analysis, "蝴蝶刀（★）")
        app.chart_panel.update_rent_vs_buy_chart(None, "蝴蝶刀（★）")
        app._switch_chart_mode("rent_vs_buy")
        app.horizon_var.set("60天")
        app._on_rent_params_changed()
        assert app._selected_horizon_days() == 60
        app._switch_chart_mode("forecast")
        app.chart_panel.clear()

        # Smoke test CSV export with rental columns
        csv_path = tmp_path / "export_rental.csv"
        app._export_csv(str(csv_path))
        assert csv_path.exists()
        with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        assert "日租金(¥)" in rows[0]
        assert "90天总租金(¥)" in rows[0]
        assert "年化租售比(%)" in rows[0]
        assert "盈亏平衡跌幅(%)" in rows[0]
        assert "租买建议" in rows[0]
        assert len(rows) >= 2

        # Smoke test RentalRecordDialog CRUD
        rdlg = RentalRecordDialog(root, tmp_storage, app.watchlist, preselect_goods_id=42961)
        rdlg.withdraw()
        rdlg.daily_rent_var.set("4.10")
        rdlg.short_rent_var.set("5.00")
        rdlg.long_rent_var.set("3.50")
        rdlg.deposit_var.set("4500")
        rdlg.note_var.set("ui-smoke-add")
        rdlg._save_new()
        assert rdlg.changed is True
        kara_latest = tmp_storage.get_latest_rental(42961)
        assert kara_latest is not None and kara_latest.daily_rent == 4.10

        # Load into form and update
        rdlg.tree.selection_set(str(kara_latest.record_id))
        rdlg._load_selected_into_form()
        rdlg.daily_rent_var.set("3.90")
        rdlg._update_existing()
        kara_updated = tmp_storage.get_latest_rental(42961)
        assert kara_updated is not None and kara_updated.daily_rent == 3.90

        # Delete the created record
        rdlg.tree.selection_set(str(kara_updated.record_id))
        rdlg._delete_selected()
        assert tmp_storage.get_latest_rental(42961) is None
        rdlg.destroy()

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
