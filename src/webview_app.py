"""PyWebView + Edge WebView2 desktop host and JS-Python BridgeApi for BUFF Lens."""

from __future__ import annotations

import csv
import ctypes
from dataclasses import fields, is_dataclass
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import math
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any
from urllib.parse import unquote, urlparse
import webbrowser

from src.buff_client import BuffAPIError, BuffClient
from src.image_cache import ImageCache
from src.models import (
    ForecastResult,
    ItemInfo,
    MarketSnapshot,
    PositionAnalysis,
    PositionRecord,
    RentalRecord,
    RentVsBuyAnalysis,
)
from src.position_analyzer import analyze_position
from src.predictor import predict_3m_floor
from src.rental_analyzer import analyze_rent_vs_buy, compare_horizons
from src.rental_client import RentalClient
from src.storage import Storage
from src.vanilla_catalog import (
    get_all_knife_types,
    get_finishes_for_knife,
    get_knife_entry_by_id,
    get_vanilla_by_id,
    get_vanilla_knives,
    load_knife_catalog,
)

APP_WINDOW_TITLE = "BUFF Lens — CS2 无涂装饰品监控与底价预测"
WEAR_FILTER_LIST = [
    "无涂装",
    "崭新出厂",
    "略有磨损",
    "久经沙场",
    "破损不堪",
    "战痕累累",
]

_MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/x-icon",
}


def _resolve_web_dir() -> Path:
    """Resolve `src/web` across source checkouts and PyInstaller `_MEIPASS` bundles."""
    candidates = [Path(__file__).resolve().parent / "web"]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "src" / "web")
        candidates.append(Path(meipass) / "web")
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    raise FileNotFoundError(f"Unable to locate src/web/index.html in {candidates}")


def _json_safe(value: Any) -> Any:
    """Recursively convert dataclasses and sanitize non-finite floats for JSON bridges."""
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _json_safe(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return value
    return value


def _mask_cookie(cookie: str) -> str:
    s = cookie.strip()
    if not s:
        return ""
    if len(s) <= 18:
        return s[:4] + "..." + s[-2:]
    return s[:10] + " ... " + s[-6:]


def _apply_dwm_dark_flag(hwnd: int, is_dark: bool) -> None:
    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi
    flag = ctypes.c_int(1 if is_dark else 0)
    res = dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(flag), ctypes.sizeof(flag))
    if res != 0:
        dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(flag), ctypes.sizeof(flag))
    swp_flags = 0x0001 | 0x0002 | 0x0004 | 0x0020  # SWP_NOSIZE|SWP_NOMOVE|SWP_NOZORDER|SWP_FRAMECHANGED
    user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, swp_flags)


def _sync_windows_titlebar_theme(title_substr: str, is_dark: bool, window: Any = None) -> None:
    """Update Windows DWM dark titlebar flag for the WinForms Form HWND."""
    if os.name != "nt":
        return
    try:
        native = getattr(window, "native", None) if window is not None else None
        if native is not None and hasattr(native, "Handle"):
            hwnd = int(native.Handle.ToInt64())
            if hwnd:
                _apply_dwm_dark_flag(hwnd, is_dark)
                return

        from ctypes import wintypes

        user32 = ctypes.windll.user32
        current_pid = os.getpid()
        enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd: int, _lparam: int) -> bool:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == current_pid and user32.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, buf, 256)
                if not title_substr or title_substr in buf.value or buf.value:
                    _apply_dwm_dark_flag(hwnd, is_dark)
            return True

        user32.EnumWindows(enum_proc(callback), 0)
    except Exception:
        pass


def _parse_bought_at(raw_val: Any) -> int:
    if isinstance(raw_val, (int, float)) and math.isfinite(float(raw_val)) and int(raw_val) > 0:
        val = int(raw_val)
        return val // 1000 if val > 10_000_000_000 else val
    if isinstance(raw_val, str) and raw_val.strip():
        s = raw_val.strip()
        if s.isdigit():
            val = int(s)
            return val // 1000 if val > 10_000_000_000 else val
        for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
            try:
                return int(datetime.strptime(s, fmt).timestamp())
            except ValueError:
                continue
    return int(time.time())


class BridgeApi:
    """Thread-safe pywebview JS API bridge exposing BUFF data, forecasts, rentals, positions, and icons."""

    def __init__(
        self,
        storage: Storage | None = None,
        buff_client: BuffClient | None = None,
        rental_client: RentalClient | None = None,
        image_cache: ImageCache | None = None,
    ) -> None:
        self.storage = storage if storage is not None else Storage()
        saved_cookie = self.storage.get_buff_cookie()
        self.buff_client = (
            buff_client
            if buff_client is not None
            else BuffClient(storage=self.storage, cookie=saved_cookie)
        )
        self.rental_client = (
            rental_client
            if rental_client is not None
            else RentalClient(self.buff_client, storage=self.storage)
        )
        self.image_cache = image_cache if image_cache is not None else ImageCache()

        self._window: Any = None
        self._state_lock = threading.RLock()
        self._stop_event = threading.Event()

        self.storage.seed_watchlist_if_empty(get_vanilla_knives())

        prefs = self.storage.get_ui_prefs()
        self._horizon_days: int = int(prefs.get("horizon_days", 90) or 90)
        self._sell_fee_rate: float = float(prefs.get("sell_fee_rate", 0.015) or 0.015)
        self._use_long_term_rent: bool = bool(prefs.get("use_long_term_rent", True))
        self._auto_refresh_sec: int = int(prefs.get("auto_refresh_sec", 60))

        self._snapshots: dict[int, MarketSnapshot] = {}
        self._forecasts: dict[int, ForecastResult] = {}
        self._icon_url_hints: dict[int, str] = {}

        self._refresh_status: dict[str, Any] = {
            "running": False,
            "task": "",
            "progress": 0,
            "total": 0,
            "current_name": "",
            "message": "",
            "completed_at": 0,
        }

        self._load_cached_snapshots()

    def set_window(self, window: Any) -> None:
        self._window = window

    def stop(self) -> None:
        self._stop_event.set()

    # ------------------------------------------------------------------
    # Internal Helpers
    # ------------------------------------------------------------------

    def _load_cached_snapshots(self) -> None:
        watchlist = self.storage.get_watchlist()
        with self._state_lock:
            for item in watchlist:
                if item.icon_url:
                    self._icon_url_hints[item.goods_id] = item.icon_url
                snap = self.storage.get_latest_snapshot(item.goods_id)
                if snap is not None:
                    self._snapshots[item.goods_id] = snap
                    self._forecasts[item.goods_id] = predict_3m_floor(snap)

    def _resolve_item_name(self, goods_id: int) -> tuple[str, str]:
        """Resolve (name_cn, name_en) from watchlist, bundled catalog, or buff_client."""
        gid = int(goods_id)
        for item in self.storage.get_watchlist():
            if item.goods_id == gid:
                return item.name_cn, item.name_en
        entry = get_knife_entry_by_id(gid)
        if entry is not None:
            return entry.name_cn, entry.market_hash_name
        known = get_vanilla_by_id(gid)
        if known is not None:
            return known.name_cn, known.name_en
        meta = self.buff_client.resolve_item_metadata(gid)
        if isinstance(meta, ItemInfo):
            return str(meta.name_cn or f"BUFF#{gid}"), str(meta.name_en or "")
        return f"BUFF#{gid}", ""

    def get_icon_urls(self, goods_id: int) -> tuple[str, str]:
        """Return (preferred_buff_url, fallback_catalog_url) for a goods_id."""
        gid = int(goods_id)
        preferred = ""
        with self._state_lock:
            preferred = self._icon_url_hints.get(gid, "")
        if not preferred:
            for item in self.storage.get_watchlist():
                if item.goods_id == gid and item.icon_url:
                    preferred = item.icon_url
                    break
        entry = get_knife_entry_by_id(gid)
        fallback = entry.icon_url if entry is not None else ""
        if preferred and preferred == fallback:
            preferred = ""
        return preferred, fallback

    def _status_payload(self) -> dict[str, Any]:
        rl = self.buff_client.get_rate_limit_status()
        last_source = str(rl.get("last_price_source", "未刷新"))
        last_live_at = int(rl.get("last_live_at", 0) or 0)

        # If not refreshed in this session yet, reflect cached snapshot state accurately.
        if last_source == "未刷新":
            with self._state_lock:
                if self._snapshots:
                    last_source = "sqlite_cache"
                    last_live_at = max((s.fetched_at for s in self._snapshots.values()), default=0)

        return {
            "last_price_source": last_source,
            "last_live_at": last_live_at,
            "last_live_error": str(rl.get("last_live_error", "")),
            "rate_limit_status": str(rl.get("status", "正常")),
            "request_count": int(rl.get("requests", 0) or 0),
            "has_cookie": bool(rl.get("has_cookie", False)),
        }

    def _enrich_item(
        self,
        item: ItemInfo,
        rental: RentalRecord | None,
        position: PositionRecord | None,
        horizon_days: int,
        sell_fee_rate: float,
        use_long_term_rent: bool,
    ) -> dict[str, Any]:
        gid = int(item.goods_id)
        entry = get_knife_entry_by_id(gid)
        if item.icon_url:
            with self._state_lock:
                self._icon_url_hints[gid] = item.icon_url

        with self._state_lock:
            snap = self._snapshots.get(gid)
            fc = self._forecasts.get(gid)
        if snap is None:
            snap = self.storage.get_latest_snapshot(gid)
            if snap is not None:
                fc = predict_3m_floor(snap)
                with self._state_lock:
                    self._snapshots[gid] = snap
                    self._forecasts[gid] = fc

        rent_analysis: RentVsBuyAnalysis | None = None
        rent_horizons: dict[str, Any] | None = None
        if snap is not None and fc is not None and rental is not None:
            rent_analysis = analyze_rent_vs_buy(
                snapshot=snap,
                forecast=fc,
                rental=rental,
                horizon_days=horizon_days,
                sell_fee_rate=sell_fee_rate,
                use_long_term_rent=use_long_term_rent,
            )
            multi = compare_horizons(
                snapshot=snap,
                forecast=fc,
                rental=rental,
                horizons=(30, 60, 90),
                sell_fee_rate=sell_fee_rate,
                use_long_term_rent=use_long_term_rent,
            )
            rent_horizons = {str(a.horizon_days): _json_safe(a) for a in multi}

        pos_analysis: PositionAnalysis | None = None
        if snap is not None and fc is not None and position is not None:
            pos_analysis = analyze_position(position=position, snapshot=snap, forecast=fc)

        return {
            "goods_id": gid,
            "name_cn": item.name_cn,
            "name_en": item.name_en,
            "category": item.category,
            "is_vanilla": bool(item.is_vanilla),
            "is_stattrak": bool(entry.is_stattrak) if entry is not None else ("stattrak" in item.name_en.lower()),
            "wear_cn": entry.wear_cn if entry is not None else ("无涂装" if item.is_vanilla else ""),
            "finish_cn": entry.finish_cn if entry is not None else ("无涂装" if item.is_vanilla else ""),
            "icon_url": f"/api/icon/{gid}",
            "snapshot": _json_safe(snap) if snap is not None else None,
            "forecast": _json_safe(fc) if fc is not None else None,
            "rental": _json_safe(rental) if rental is not None else None,
            "rent_analysis": _json_safe(rent_analysis) if rent_analysis is not None else None,
            "rent_horizons": rent_horizons,
            "position": _json_safe(position) if position is not None else None,
            "position_analysis": _json_safe(pos_analysis) if pos_analysis is not None else None,
        }

    def _build_all_items(
        self,
        horizon_days: int | None = None,
        sell_fee_rate: float | None = None,
        use_long_term_rent: bool | None = None,
    ) -> list[dict[str, Any]]:
        h = int(horizon_days if horizon_days is not None else self._horizon_days)
        fee = float(sell_fee_rate if sell_fee_rate is not None else self._sell_fee_rate)
        use_long = bool(use_long_term_rent if use_long_term_rent is not None else self._use_long_term_rent)

        watchlist = self.storage.get_watchlist()
        rental_map = self.storage.get_latest_rental_map()
        pos_map = self.storage.get_active_position_map()

        return [
            self._enrich_item(
                item=item,
                rental=rental_map.get(item.goods_id),
                position=pos_map.get(item.goods_id),
                horizon_days=h,
                sell_fee_rate=fee,
                use_long_term_rent=use_long,
            )
            for item in watchlist
        ]

    def _build_single_item(self, goods_id: int) -> dict[str, Any] | None:
        gid = int(goods_id)
        watchlist = self.storage.get_watchlist()
        target = next((it for it in watchlist if it.goods_id == gid), None)
        if target is None:
            entry = get_knife_entry_by_id(gid)
            if entry is not None:
                target = entry.to_item_info()
            else:
                known = get_vanilla_by_id(gid)
                target = known
        if target is None:
            return None
        rental = self.storage.get_latest_rental(gid)
        position = self.storage.get_position_by_goods_id(gid)
        return self._enrich_item(
            item=target,
            rental=rental,
            position=position,
            horizon_days=self._horizon_days,
            sell_fee_rate=self._sell_fee_rate,
            use_long_term_rent=self._use_long_term_rent,
        )

    # ------------------------------------------------------------------
    # Public JS Bridge API
    # ------------------------------------------------------------------

    def get_bootstrap(self) -> dict[str, Any]:
        try:
            items = self._build_all_items()
            return {
                "ok": True,
                "theme": self.storage.get_theme(),
                "cookie_set": bool(self.storage.get_buff_cookie()),
                "auto_refresh_sec": self._auto_refresh_sec,
                "sell_fee_rate": self._sell_fee_rate,
                "horizon_days": self._horizon_days,
                "use_long_term_rent": self._use_long_term_rent,
                "status": self._status_payload(),
                "items": items,
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def set_theme(self, theme: str) -> dict[str, Any]:
        try:
            cleaned = str(theme).strip().lower()
            if cleaned not in ("dark", "light"):
                cleaned = "dark"
            self.storage.set_theme(cleaned)
            _sync_windows_titlebar_theme(APP_WINDOW_TITLE, cleaned == "dark", window=self._window)
            return {"ok": True, "theme": cleaned}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def save_analysis_prefs(
        self,
        horizon_days: int = 90,
        sell_fee_rate: float = 0.015,
        use_long_term_rent: bool = True,
        auto_refresh_sec: int = 60,
    ) -> dict[str, Any]:
        try:
            self._horizon_days = int(horizon_days) if int(horizon_days) in (30, 60, 90) else 90
            self._sell_fee_rate = max(0.0, min(0.25, float(sell_fee_rate)))
            self._use_long_term_rent = bool(use_long_term_rent)
            self._auto_refresh_sec = int(auto_refresh_sec) if int(auto_refresh_sec) in (0, 30, 60, 180) else 60
            self.storage.save_ui_prefs(
                {
                    "horizon_days": self._horizon_days,
                    "sell_fee_rate": self._sell_fee_rate,
                    "use_long_term_rent": self._use_long_term_rent,
                    "auto_refresh_sec": self._auto_refresh_sec,
                }
            )
            return {
                "ok": True,
                "horizon_days": self._horizon_days,
                "sell_fee_rate": self._sell_fee_rate,
                "use_long_term_rent": self._use_long_term_rent,
                "auto_refresh_sec": self._auto_refresh_sec,
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_items(
        self,
        horizon_days: int | None = None,
        sell_fee_rate: float | None = None,
        use_long_term_rent: bool | None = None,
    ) -> dict[str, Any]:
        try:
            if horizon_days is not None and int(horizon_days) in (30, 60, 90):
                self._horizon_days = int(horizon_days)
            if sell_fee_rate is not None:
                self._sell_fee_rate = max(0.0, min(0.25, float(sell_fee_rate)))
            if use_long_term_rent is not None:
                self._use_long_term_rent = bool(use_long_term_rent)
            items = self._build_all_items(
                horizon_days=self._horizon_days,
                sell_fee_rate=self._sell_fee_rate,
                use_long_term_rent=self._use_long_term_rent,
            )
            return {"ok": True, "items": items, "status": self._status_payload()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def refresh_all(self, force: bool = False) -> dict[str, Any]:
        try:
            with self._state_lock:
                if self._refresh_status["running"]:
                    return {"ok": True, "started": False, "message": "后台任务正在运行中"}
                targets = self.storage.get_watchlist()
                if not targets:
                    return {"ok": False, "error": "监控列表为空，请先添加饰品"}
                self._refresh_status = {
                    "running": True,
                    "task": "refresh_all",
                    "progress": 0,
                    "total": len(targets),
                    "current_name": targets[0].name_cn,
                    "message": f"正在同步 {len(targets)} 个饰品实时行情…",
                    "completed_at": 0,
                }

            def worker() -> None:
                ok_cnt = 0
                err_cnt = 0
                last_err = ""
                total = len(targets)
                try:
                    for idx, item in enumerate(targets, start=1):
                        if self._stop_event.is_set():
                            break
                        with self._state_lock:
                            self._refresh_status["current_name"] = item.name_cn
                            self._refresh_status["message"] = f"正在刷新 ({idx}/{total}): {item.name_cn}"
                        try:
                            snap = self.buff_client.fetch_market_snapshot(
                                item.goods_id,
                                include_orderbook=(idx == 1),
                                force_refresh=bool(force),
                            )
                            fc = predict_3m_floor(snap)
                            with self._state_lock:
                                self._snapshots[item.goods_id] = snap
                                self._forecasts[item.goods_id] = fc
                            ok_cnt += 1
                        except Exception as exc:
                            err_cnt += 1
                            last_err = str(exc)
                        with self._state_lock:
                            self._refresh_status["progress"] = idx
                finally:
                    msg = (
                        f"已刷新 {ok_cnt}/{total} 个饰品实时行情"
                        if err_cnt == 0
                        else f"刷新完成：成功 {ok_cnt} 项，异常 {err_cnt} 项 ({last_err})"
                    )
                    with self._state_lock:
                        self._refresh_status["running"] = False
                        self._refresh_status["current_name"] = ""
                        self._refresh_status["message"] = msg
                        self._refresh_status["completed_at"] = int(time.time())

            threading.Thread(target=worker, daemon=True).start()
            return {"ok": True, "started": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def start_batch_rentals(self) -> dict[str, Any]:
        try:
            with self._state_lock:
                if self._refresh_status["running"]:
                    return {"ok": True, "started": False, "message": "后台任务正在运行中"}
                targets = self.storage.get_watchlist()
                if not targets:
                    return {"ok": False, "error": "监控列表为空，请先添加饰品"}
                self._refresh_status = {
                    "running": True,
                    "task": "batch_rentals",
                    "progress": 0,
                    "total": len(targets),
                    "current_name": targets[0].name_cn,
                    "message": f"正在抓取 {len(targets)} 个饰品 BUFF 在租价格…",
                    "completed_at": 0,
                }

            def worker() -> None:
                ok_cnt = 0
                gated_msg = ""
                total = len(targets)

                def on_step(
                    idx: int,
                    _total: int,
                    item: ItemInfo,
                    rec: RentalRecord | None,
                    msg: str,
                ) -> None:
                    nonlocal ok_cnt, gated_msg
                    if rec is not None:
                        ok_cnt += 1
                    elif "需要登录" in msg or "限流" in msg or "429" in msg:
                        gated_msg = msg
                    with self._state_lock:
                        self._refresh_status["progress"] = idx
                        self._refresh_status["current_name"] = item.name_cn
                        self._refresh_status["message"] = f"抓取租金 ({idx}/{total}) {item.name_cn}: {msg}"

                try:
                    self.rental_client.fetch_live_rentals(
                        items=targets,
                        save_to_storage=True,
                        force_refresh=True,
                        progress_callback=on_step,
                    )
                finally:
                    summary = (
                        f"批量抓取租金结束：成功 {ok_cnt}/{total} 项（受限提示：{gated_msg}）"
                        if gated_msg
                        else f"批量抓取租金完成：成功更新 {ok_cnt}/{total} 项网易BUFF日租金"
                    )
                    with self._state_lock:
                        self._refresh_status["running"] = False
                        self._refresh_status["current_name"] = ""
                        self._refresh_status["message"] = summary
                        self._refresh_status["completed_at"] = int(time.time())

            threading.Thread(target=worker, daemon=True).start()
            return {"ok": True, "started": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_refresh_status(self) -> dict[str, Any]:
        try:
            with self._state_lock:
                snap_status = dict(self._refresh_status)
            return {
                "ok": True,
                **snap_status,
                "status": self._status_payload(),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def refresh_item(self, goods_id: int, include_orderbook: bool = True) -> dict[str, Any]:
        try:
            gid = int(goods_id)
            snap = self.buff_client.fetch_market_snapshot(
                gid,
                include_orderbook=bool(include_orderbook),
                force_refresh=True,
            )
            fc = predict_3m_floor(snap)
            with self._state_lock:
                self._snapshots[gid] = snap
                self._forecasts[gid] = fc
            enriched = self._build_single_item(gid)
            src_label = (
                "网易BUFF实时"
                if snap.price_source == "buff_live"
                else ("Waxpeer备用实盘" if snap.price_source == "waxpeer_live" else "本地缓存")
            )
            return {
                "ok": True,
                "item": enriched,
                "status": self._status_payload(),
                "message": f"已更新 {snap.name_cn}（{src_label}）",
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def add_watchlist_items(self, goods_ids: list[int]) -> dict[str, Any]:
        try:
            added = 0
            for raw_gid in goods_ids:
                gid = int(raw_gid)
                entry = get_knife_entry_by_id(gid)
                item: ItemInfo | None = entry.to_item_info() if entry is not None else get_vanilla_by_id(gid)
                if item is None:
                    try:
                        item, _ = self.buff_client.fetch_item_info(gid)
                    except BuffAPIError:
                        item = self.buff_client.resolve_item_metadata(gid)
                if item is not None:
                    self.storage.add_to_watchlist(item)
                    if item.icon_url:
                        with self._state_lock:
                            self._icon_url_hints[gid] = item.icon_url
                    added += 1
            return {"ok": True, "added_count": added, "items": self._build_all_items()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def remove_watchlist_item(self, goods_id: int) -> dict[str, Any]:
        try:
            self.storage.remove_from_watchlist(int(goods_id))
            return {"ok": True, "items": self._build_all_items()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def restore_vanilla_watchlist(self) -> dict[str, Any]:
        try:
            for item in get_vanilla_knives():
                entry = get_knife_entry_by_id(item.goods_id)
                self.storage.add_to_watchlist(entry.to_item_info() if entry is not None else item)
            return {"ok": True, "items": self._build_all_items()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_catalog_filters(self) -> dict[str, Any]:
        try:
            knives = get_all_knife_types()
            finishes_by_knife = {k: get_finishes_for_knife(k) for k in knives}
            all_set: set[str] = set()
            for flist in finishes_by_knife.values():
                all_set.update(flist)
            all_finishes = ["无涂装"] if "无涂装" in all_set else []
            all_set.discard("无涂装")
            all_finishes.extend(sorted(all_set))
            return {
                "ok": True,
                "knives": knives,
                "finishes_by_knife": finishes_by_knife,
                "all_finishes": all_finishes,
                "wears": list(WEAR_FILTER_LIST),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def search_catalog(
        self,
        query: str = "",
        knife_cn: str = "",
        finish_cn: str = "",
        wear_cn: str = "",
        stattrak: str = "all",
        offset: int = 0,
        limit: int = 48,
    ) -> dict[str, Any]:
        try:
            entries = load_knife_catalog()
            q = str(query or "").strip()
            k_filter = str(knife_cn or "").strip() or None
            f_filter = str(finish_cn or "").strip() or None
            w_filter = str(wear_cn or "").strip() or None
            st_mode = str(stattrak or "all").strip().lower()
            is_st: bool | None = None
            if st_mode in ("normal", "false", "0"):
                is_st = False
            elif st_mode in ("stattrak", "true", "1"):
                is_st = True

            # Use vanilla_catalog's query normalization and ordering so page 1 shows bundled Vanilla icons first
            from src.vanilla_catalog import (
                _KNIFE_CN_ORDER,
                _KNIFE_TYPE_ALIASES,
                _WEAR_ORDER,
                _normalize_knife_query,
            )

            knife_rank_map = {name: idx for idx, name in enumerate(_KNIFE_CN_ORDER)}
            tokens = _normalize_knife_query(q) if q else []
            matched: list[tuple[tuple[int, int, int, int, int], Any]] = []
            for entry in entries:
                if k_filter and entry.knife_cn != k_filter:
                    continue
                if f_filter and entry.finish_cn != f_filter:
                    continue
                if w_filter and entry.wear_cn != w_filter:
                    continue
                if is_st is not None and entry.is_stattrak != is_st:
                    continue
                if tokens:
                    aliases = " ".join(_KNIFE_TYPE_ALIASES.get(entry.knife_cn, ()))
                    st_text = "stattrak 暗金" if entry.is_stattrak else "普通"
                    hay = (
                        f"{entry.goods_id} {entry.name_cn} {entry.market_hash_name} "
                        f"{entry.knife_cn} {entry.finish_cn} {entry.wear_cn} {aliases} {st_text}"
                    ).lower()
                    if not all(tok in hay for tok in tokens):
                        continue

                vanilla_rank = 0 if (entry.is_vanilla and not entry.is_stattrak) else (1 if entry.is_vanilla else 2)
                st_rank = 1 if entry.is_stattrak else 0
                wear_rank = _WEAR_ORDER.get(entry.wear_cn, 99)
                knife_rank = knife_rank_map.get(entry.knife_cn, 99)
                matched.append(((vanilla_rank, st_rank, wear_rank, knife_rank, entry.goods_id), entry))

            matched.sort(key=lambda pair: pair[0])

            total = len(matched)
            start = max(0, int(offset))
            size = max(1, min(200, int(limit)))
            page = [pair[1] for pair in matched[start : start + size]]
            watched_ids = {it.goods_id for it in self.storage.get_watchlist()}

            # Warm icon cache asynchronously for this page without blocking UI response.
            prefetch_targets = [(e.goods_id, "", e.icon_url) for e in page if e.icon_url]
            if prefetch_targets and not self._stop_event.is_set():
                threading.Thread(
                    target=self.image_cache.prefetch_icons,
                    args=(prefetch_targets,),
                    kwargs={"max_workers": 4},
                    daemon=True,
                ).start()

            items_out = [
                {
                    "goods_id": e.goods_id,
                    "name_cn": e.name_cn,
                    "name_en": e.market_hash_name,
                    "market_hash_name": e.market_hash_name,
                    "knife_cn": e.knife_cn,
                    "finish_cn": e.finish_cn,
                    "wear_cn": e.wear_cn,
                    "is_stattrak": e.is_stattrak,
                    "is_vanilla": e.is_vanilla and not e.is_stattrak,
                    "icon_url": f"/api/icon/{e.goods_id}",
                    "in_watchlist": e.goods_id in watched_ids,
                }
                for e in page
            ]
            return {"ok": True, "total": total, "items": items_out}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def search_remote_items(self, query: str) -> dict[str, Any]:
        try:
            q = str(query or "").strip()
            if not q:
                return {"ok": True, "items": [], "message": "请输入搜索关键词、Goods ID 或 BUFF 链接"}
            found = self.buff_client.search_items(q, limit=24, enrich_live=True)
            watched_ids = {it.goods_id for it in self.storage.get_watchlist()}
            items_out = []
            for item in found:
                if item.icon_url:
                    with self._state_lock:
                        self._icon_url_hints[item.goods_id] = item.icon_url
                items_out.append(
                    {
                        "goods_id": item.goods_id,
                        "name_cn": item.name_cn,
                        "name_en": item.name_en,
                        "category": item.category,
                        "is_vanilla": item.is_vanilla,
                        "icon_url": f"/api/icon/{item.goods_id}",
                        "in_watchlist": item.goods_id in watched_ids,
                    }
                )
            msg = f"找到 {len(items_out)} 个匹配饰品" if items_out else "未找到匹配饰品"
            return {"ok": True, "items": items_out, "message": msg}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def fetch_live_rental(self, goods_id: int) -> dict[str, Any]:
        try:
            gid = int(goods_id)
            name_cn, name_en = self._resolve_item_name(gid)
            rec, msg = self.rental_client.fetch_live_rental(
                goods_id=gid,
                item_name_cn=name_cn,
                market_hash_name=name_en,
                save_to_storage=True,
                force_refresh=True,
            )
            if rec is None:
                return {"ok": False, "error": msg, "rental": None, "message": msg}
            return {
                "ok": True,
                "rental": _json_safe(rec),
                "message": msg,
                "item": self._build_single_item(gid),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_rental_records(self, goods_id: int | None = None) -> dict[str, Any]:
        try:
            gid = int(goods_id) if goods_id is not None else None
            records = self.storage.get_rental_records(goods_id=gid, limit=250)
            return {"ok": True, "records": [_json_safe(r) for r in records]}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def save_rental_record(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            gid = int(payload["goods_id"])
            daily_rent = float(payload["daily_rent"])
            if not math.isfinite(daily_rent) or daily_rent <= 0:
                return {"ok": False, "error": "标准日租金必须大于 0"}

            def _opt_pos(val: Any) -> float | None:
                if val is None or str(val).strip() == "":
                    return None
                f = float(val)
                return round(f, 2) if math.isfinite(f) and f > 0 else None

            short_rent = _opt_pos(payload.get("short_term_daily_rent"))
            long_rent = _opt_pos(payload.get("long_term_daily_rent"))
            deposit = max(0.0, float(payload.get("deposit") or 0.0))
            platform = str(payload.get("platform") or "悠悠有品").strip() or "悠悠有品"
            note = str(payload.get("note") or "").strip()

            name_cn = str(payload.get("item_name_cn") or "").strip()
            if not name_cn:
                name_cn, _ = self._resolve_item_name(gid)

            rid = payload.get("record_id")
            rec = RentalRecord(
                record_id=int(rid) if rid else None,
                goods_id=gid,
                item_name_cn=name_cn,
                daily_rent=round(daily_rent, 2),
                short_term_daily_rent=short_rent,
                long_term_daily_rent=long_rent,
                deposit=round(deposit, 2),
                platform=platform,
                note=note,
                recorded_at=int(time.time()),
                is_live=bool(payload.get("is_live", False)),
                source_detail=str(payload.get("source_detail") or ""),
            )
            if rec.record_id is not None:
                self.storage.update_rental_record(rec)
            else:
                rec = self.storage.add_rental_record(rec)

            return {
                "ok": True,
                "record": _json_safe(rec),
                "item": self._build_single_item(gid),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def delete_rental_record(self, record_id: int) -> dict[str, Any]:
        try:
            self.storage.delete_rental_record(int(record_id))
            return {"ok": True, "items": self._build_all_items()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_positions(self) -> dict[str, Any]:
        try:
            positions = self.storage.get_positions(limit=250)
            out: list[dict[str, Any]] = []
            for pos in positions:
                d = _json_safe(pos)
                d["icon_url"] = f"/api/icon/{pos.goods_id}"
                with self._state_lock:
                    snap = self._snapshots.get(pos.goods_id)
                    fc = self._forecasts.get(pos.goods_id)
                if snap is None:
                    snap = self.storage.get_latest_snapshot(pos.goods_id)
                if snap is not None:
                    if fc is None:
                        fc = predict_3m_floor(snap)
                    d["position_analysis"] = _json_safe(analyze_position(pos, snap, fc))
                else:
                    d["position_analysis"] = None
                out.append(d)
            return {"ok": True, "positions": out}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def save_position(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            gid = int(payload["goods_id"])
            buy_price = float(payload["buy_price"])
            if not math.isfinite(buy_price) or buy_price <= 0:
                return {"ok": False, "error": "买入单价必须大于 0"}

            quantity = max(1, int(payload.get("quantity") or 1))
            bought_at = _parse_bought_at(payload.get("bought_at"))
            platform = str(payload.get("platform") or "网易BUFF").strip() or "网易BUFF"
            sell_fee_rate = max(0.0, min(0.5, float(payload.get("sell_fee_rate", 0.015))))
            withdraw_fee_rate = max(0.0, min(0.5, float(payload.get("withdraw_fee_rate", 0.01))))
            stop_loss_pct = max(0.01, min(0.9, float(payload.get("stop_loss_pct", 0.12))))
            note = str(payload.get("note") or "").strip()

            name_cn = str(payload.get("item_name_cn") or "").strip()
            if not name_cn:
                name_cn, _ = self._resolve_item_name(gid)

            pid = payload.get("position_id")
            pos = PositionRecord(
                position_id=int(pid) if pid else None,
                goods_id=gid,
                item_name_cn=name_cn,
                buy_price=round(buy_price, 2),
                bought_at=bought_at,
                quantity=quantity,
                platform=platform,
                sell_fee_rate=round(sell_fee_rate, 5),
                withdraw_fee_rate=round(withdraw_fee_rate, 5),
                stop_loss_pct=round(stop_loss_pct, 5),
                note=note,
            )
            if pos.position_id is not None:
                self.storage.update_position(pos)
            else:
                pos = self.storage.add_position(pos)

            return {
                "ok": True,
                "position": _json_safe(pos),
                "item": self._build_single_item(gid),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def delete_position(self, position_id: int) -> dict[str, Any]:
        try:
            self.storage.delete_position(int(position_id))
            return {"ok": True, "items": self._build_all_items()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_cookie_preview(self) -> dict[str, Any]:
        try:
            cookie = self.storage.get_buff_cookie()
            return {"ok": True, "cookie_set": bool(cookie), "masked": _mask_cookie(cookie)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def set_cookie(self, cookie: str) -> dict[str, Any]:
        try:
            cleaned = str(cookie or "").strip()
            self.storage.set_buff_cookie(cleaned)
            self.buff_client.set_cookie(cleaned)
            return {"ok": True, "cookie_set": bool(cleaned), "masked": _mask_cookie(cleaned)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def export_csv(
        self,
        horizon_days: int = 90,
        sell_fee_rate: float = 0.015,
        use_long_term_rent: bool = True,
        filepath: str | None = None,
    ) -> dict[str, Any]:
        try:
            items = self._build_all_items(
                horizon_days=int(horizon_days),
                sell_fee_rate=float(sell_fee_rate),
                use_long_term_rent=bool(use_long_term_rent),
            )
            if not items:
                return {"ok": False, "error": "当前监控列表为空，无可导出数据"}

            target_path = filepath
            if target_path is None:
                default_name = f"CS2_BUFF_监控分析报告_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
                if self._window is not None:
                    import webview

                    dialog_type = getattr(getattr(webview, "FileDialog", None), "SAVE", webview.SAVE_DIALOG)
                    selected = self._window.create_file_dialog(
                        dialog_type,
                        save_filename=default_name,
                        file_types=("CSV 文件 (*.csv)", "所有文件 (*.*)"),
                    )
                    if not selected:
                        return {"ok": True, "cancelled": True, "path": ""}
                    target_path = selected[0] if isinstance(selected, (list, tuple)) else str(selected)
                else:
                    return {"ok": False, "error": "未提供导出文件路径"}

            headers = [
                "Goods ID",
                "饰品名称",
                "英文名称",
                "是否无涂装",
                "是否实时",
                "数据来源",
                "实时最低在售(¥)",
                "最高求购(¥)",
                "在售量",
                "求购量",
                "Steam参考价(¥)",
                "预估3个月底价(¥)",
                "预估3个月中位(¥)",
                "预估3个月上沿(¥)",
                "预估涨跌幅(%)",
                "下行风险(%)",
                "关键支撑位(¥)",
                "日租金(¥)",
                f"{int(horizon_days)}天总租金(¥)",
                "年化租售比(%)",
                "盈亏平衡跌幅(%)",
                "租买建议",
                "购入价(¥)",
                "BUFF保本价(¥)",
                "RMB回本价(¥)",
                "浮动盈亏(¥)",
                "止损建议",
                "置信度",
                "预测方法与风险说明",
                "数据备注",
                "更新时间",
            ]

            with open(target_path, "w", newline="", encoding="utf-8-sig") as fh:
                writer = csv.writer(fh)
                writer.writerow(headers)
                for row in items:
                    snap = row.get("snapshot") or {}
                    fc = row.get("forecast") or {}
                    rv = row.get("rent_analysis") or {}
                    pos = row.get("position") or {}
                    pa = row.get("position_analysis") or {}
                    ts = int(snap.get("fetched_at") or 0)
                    writer.writerow(
                        [
                            row["goods_id"],
                            row["name_cn"],
                            row["name_en"],
                            "是" if row["is_vanilla"] else "否",
                            ("是" if snap.get("is_live") else "否") if snap else "",
                            snap.get("price_source", ""),
                            f"{snap['sell_min_price']:.2f}" if snap else "",
                            f"{snap['buy_max_price']:.2f}" if snap else "",
                            snap.get("sell_num", ""),
                            snap.get("buy_num", ""),
                            f"{snap['steam_price_cny']:.2f}" if snap.get("steam_price_cny") else "",
                            f"{fc['predicted_floor_90d']:.2f}" if fc else "",
                            f"{fc['predicted_median_90d']:.2f}" if fc else "",
                            f"{fc['predicted_high_90d']:.2f}" if fc else "",
                            f"{fc['expected_change_pct']:.2f}" if fc else "",
                            f"{fc['downside_risk_pct']:.2f}" if fc else "",
                            f"{fc['support_level']:.2f}" if fc else "",
                            f"{rv['effective_daily_rent']:.2f}" if rv else "",
                            f"{rv['total_rent_cost']:.2f}" if rv else "",
                            f"{rv['annualized_rent_yield_pct']:.2f}" if rv else "",
                            f"{rv['breakeven_drop_pct']:.2f}" if rv else "",
                            rv.get("recommendation", ""),
                            f"{pos['buy_price']:.2f}" if pos else "",
                            f"{pa['buff_breakeven_price']:.2f}" if pa else "",
                            f"{pa['rmb_breakeven_price']:.2f}" if pa else "",
                            f"{pa['unrealized_pnl_cny']:.2f}" if pa else "",
                            pa.get("action_signal", ""),
                            fc.get("confidence", ""),
                            fc.get("method_summary", ""),
                            snap.get("data_note", ""),
                            datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts > 0 else "",
                        ]
                    )

            return {"ok": True, "cancelled": False, "path": str(target_path)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def open_buff_url(self, goods_id: int) -> dict[str, Any]:
        try:
            webbrowser.open(f"https://buff.163.com/goods/{int(goods_id)}")
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


def _make_http_handler(web_dir: Path, bridge: BridgeApi) -> type[BaseHTTPRequestHandler]:
    resolved_root = web_dir.resolve()

    class LocalWebHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _write_response(self, status: HTTPStatus, mime: str, data: bytes, cache_control: str) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", cache_control)
                self.end_headers()
                self.wfile.write(data)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                pass

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            raw_path = unquote(parsed.path or "/")

            if raw_path.startswith("/api/icon/"):
                id_part = raw_path[len("/api/icon/") :].split("/")[0].split(".")[0]
                if not id_part.isdigit():
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid goods_id")
                    return
                gid = int(id_part)
                preferred, fallback = bridge.get_icon_urls(gid)
                data, mime = bridge.image_cache.get_icon_bytes(
                    gid,
                    preferred_url=preferred,
                    fallback_url=fallback,
                )
                self._write_response(HTTPStatus.OK, mime, data, "public, max-age=86400")
                return

            rel = "index.html" if raw_path in ("", "/") else raw_path.lstrip("/")
            candidate = (resolved_root / rel).resolve()
            if not str(candidate).startswith(str(resolved_root)) or not candidate.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "Not found")
                return

            data = candidate.read_bytes()
            mime = _MIME_TYPES.get(candidate.suffix.lower(), "application/octet-stream")
            self._write_response(HTTPStatus.OK, mime, data, "no-store")

    return LocalWebHandler


def start_local_server(bridge: BridgeApi, web_dir: Path | None = None) -> tuple[ThreadingHTTPServer, int]:
    """Start an embedded loopback HTTP server on an ephemeral port and return (server, port)."""
    root_dir = web_dir if web_dir is not None else _resolve_web_dir()
    handler = _make_http_handler(root_dir, bridge)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    port = int(server.server_address[1])
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, port


def run_webview_app(
    storage: Storage | None = None,
    buff_client: BuffClient | None = None,
    debug: bool = False,
) -> None:
    """Launch the Google/Antigravity-inspired PyWebView Edge WebView2 desktop application."""
    import webview

    store = storage if storage is not None else Storage()
    bridge = BridgeApi(storage=store, buff_client=buff_client)
    server, port = start_local_server(bridge)

    theme = store.get_theme()
    is_dark = theme == "dark"
    bg_color = "#0B0F17" if is_dark else "#F4F7FC"

    window = webview.create_window(
        APP_WINDOW_TITLE,
        url=f"http://127.0.0.1:{port}/index.html",
        js_api=bridge,
        width=1480,
        height=920,
        min_size=(1240, 760),
        background_color=bg_color,
        text_select=False,
    )
    bridge.set_window(window)

    def on_shown() -> None:
        _sync_windows_titlebar_theme(APP_WINDOW_TITLE, is_dark, window=window)

    try:
        window.events.shown += on_shown
    except Exception:
        pass

    try:
        try:
            webview.start(on_shown, gui="edgechromium", debug=debug)
        except TypeError:
            webview.start(on_shown, debug=debug)
    finally:
        bridge.stop()
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
