"""Smoke tests for src/charts.py and src/app.py (catalog, rental live-fetch, position dialog, 3 chart tabs, CSV)."""

from __future__ import annotations

import csv
from pathlib import Path
import time
import tkinter as tk
from unittest.mock import MagicMock

from src.app import BuffMonitorApp, KnifeCatalogDialog, PositionDialog, RentalRecordDialog
from src.charts import ForecastChartPanel
from src.models import MarketSnapshot, PositionRecord, PricePoint, RentalRecord
from src.position_analyzer import analyze_position
from src.predictor import predict_3m_floor
from src.rental_analyzer import analyze_rent_vs_buy
from src.storage import Storage


def test_chart_and_app_smoke(tmp_storage: Storage, tmp_path: Path) -> None:
    now = int(time.time())
    snap = MarketSnapshot(
        goods_id=42530,
        name_cn="蝴蝶刀（★）",
        sell_min_price=6500.0,
        buy_max_price=6320.0,
        sell_num=150,
        buy_num=40,
        steam_price_cny=7100.0,
        fetched_at=now,
        history=[
            PricePoint(timestamp=now - 5 * 86400, price=6200.0, source="buff_history"),
            PricePoint(timestamp=now - 2 * 86400, price=6380.0, source="buff_history"),
        ],
        recent_trades=[PricePoint(timestamp=now - 1800, price=6480.0, source="buff_trade")],
        data_note="smoke-test",
        is_live=True,
        price_source="buff_live",
    )
    tmp_storage.save_snapshot(snap)
    tmp_storage.add_rental_record(
        RentalRecord(
            goods_id=42530,
            item_name_cn="蝴蝶刀（★）",
            daily_rent=4.8,
            short_term_daily_rent=5.2,
            long_term_daily_rent=4.5,
            deposit=7200.0,
            platform="网易BUFF",
            note="initial",
            recorded_at=now,
            is_live=True,
        )
    )
    tmp_storage.add_position(
        PositionRecord(
            goods_id=42530,
            item_name_cn="蝴蝶刀（★）",
            buy_price=6100.0,
            bought_at=now - 5 * 86400,
            quantity=1,
            platform="网易BUFF",
            sell_fee_rate=0.015,
            withdraw_fee_rate=0.01,
            stop_loss_pct=0.12,
            note="smoke-pos",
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

    mock_rental_client = MagicMock()
    mock_rental_client.fetch_live_rental.return_value = (
        RentalRecord(
            goods_id=42961,
            item_name_cn="爪子刀（★）",
            daily_rent=4.5,
            short_term_daily_rent=4.9,
            long_term_daily_rent=4.2,
            deposit=6000.0,
            platform="网易BUFF",
            note="live-mock",
            recorded_at=now,
            is_live=True,
        ),
        "已实时获取网易BUFF出租行情：3笔在租，最低¥4.50/天",
    )

    root = tk.Tk()
    root.withdraw()
    try:
        app = BuffMonitorApp(
            root,
            storage=tmp_storage,
            client=mock_client,
            rental_client=mock_rental_client,
            auto_start_refresh=False,
        )
        assert len(app.watchlist) == 20
        assert 42530 in app.forecasts
        assert 42530 in app.rent_analyses
        assert 42530 in app.position_analyses
        assert isinstance(app.chart_panel, ForecastChartPanel)
        assert "实时联网已更新" in app.live_badge_var.get()
        assert "网易BUFF" in app.live_badge_var.get()

        # Table includes rental and position columns
        tree_cols = list(app.tree["columns"])
        assert "daily_rent" in tree_cols
        assert "rent_advice" in tree_cols
        assert "position_status" in tree_cols
        bfk_vals = app.tree.item("42530", "values")
        assert any("¥4.50/天" in str(v) for v in bfk_vals)

        # Render all 3 chart modes (forecast, rent_vs_buy, position)
        app.chart_panel.update_chart(snap, fc, "蝴蝶刀（★）")
        analysis = analyze_rent_vs_buy(snap, fc, tmp_storage.get_latest_rental(42530), horizon_days=90)
        app.chart_panel.update_rent_vs_buy_chart(analysis, "蝴蝶刀（★）")
        pos_analysis = analyze_position(tmp_storage.get_position_by_goods_id(42530), snap, fc)  # type: ignore[arg-type]
        app.chart_panel.update_position_chart(pos_analysis, fc, "蝴蝶刀（★）")
        app.chart_panel.update_position_chart(None, fc, "蝴蝶刀（★）")

        app._switch_chart_mode("rent_vs_buy")
        app.horizon_var.set("60天")
        app._on_rent_params_changed()
        assert app._selected_horizon_days() == 60
        app._switch_chart_mode("position")
        app._switch_tab("positions")
        assert len(app.tree.get_children()) == 1
        app._switch_tab("vanilla")
        app._switch_chart_mode("forecast")
        app.chart_panel.clear()

        # Smoke test CSV export with rental + position/breakeven columns
        csv_path = tmp_path / "export_full.csv"
        app._export_csv(str(csv_path))
        assert csv_path.exists()
        with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        for expected_col in (
            "日租金(¥)",
            "90天总租金(¥)",
            "年化租售比(%)",
            "盈亏平衡跌幅(%)",
            "租买建议",
            "购入价(¥)",
            "BUFF保本价(¥)",
            "RMB回本价(¥)",
            "浮动盈亏(¥)",
            "止损建议",
        ):
            assert expected_col in rows[0]
        assert len(rows) >= 2

        # Smoke test RentalRecordDialog live-fetch worker + queue polling + CRUD
        rdlg = RentalRecordDialog(
            root,
            tmp_storage,
            app.watchlist,
            preselect_goods_id=42961,
            rental_client=mock_rental_client,
        )
        rdlg.withdraw()
        rdlg._on_fetch_live_rental()
        deadline = time.monotonic() + 2.0
        while rdlg.daily_rent_var.get() != "4.50" and time.monotonic() < deadline:
            rdlg._poll_live_queue()
            root.update()
            time.sleep(0.02)
        assert rdlg.daily_rent_var.get() == "4.50"
        assert rdlg.platform_var.get() == "网易BUFF"
        assert rdlg.changed is True
        rdlg.destroy()

        # Smoke test PositionDialog CRUD
        pdlg = PositionDialog(root, tmp_storage, app.watchlist, preselect_goods_id=42961)
        pdlg.withdraw()
        pdlg.buy_price_var.set("5400.00")
        pdlg.quantity_var.set("1")
        pdlg.note_var.set("pos-smoke-add")
        pdlg._save_new()
        assert pdlg.changed is True
        kara_pos = tmp_storage.get_position_by_goods_id(42961)
        assert kara_pos is not None and kara_pos.buy_price == 5400.0

        pdlg.tree.selection_set(str(kara_pos.position_id))
        pdlg._load_selected_into_form()
        pdlg.buy_price_var.set("5350.00")
        pdlg._update_existing()
        kara_updated = tmp_storage.get_position_by_goods_id(42961)
        assert kara_updated is not None and kara_updated.buy_price == 5350.0

        pdlg.tree.selection_set(str(kara_updated.position_id))
        pdlg._delete_selected()
        assert tmp_storage.get_position_by_goods_id(42961) is None
        pdlg.destroy()

        # Smoke test cascading KnifeCatalogDialog
        dlg = KnifeCatalogDialog(root)
        dlg.withdraw()
        dlg.knife_var.set("蝴蝶刀")
        dlg._on_knife_changed()
        assert "渐变大理石" in list(dlg.finish_combo["values"])
        dlg.finish_var.set("渐变大理石")
        dlg.wear_var.set("崭新出厂")
        dlg.stattrak_var.set("仅普通")
        dlg._apply_filters()
        assert len(dlg._current_items) == 1
        dlg.destroy()

        root.update_idletasks()
        app.shutdown()
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
