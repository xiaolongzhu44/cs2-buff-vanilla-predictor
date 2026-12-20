"""NetEase BUFF API client with polite rate limiting, backoff retries, TTL caching, and real-time fallbacks."""

from __future__ import annotations

from datetime import datetime
import json
import re
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import requests

from src.models import ItemInfo, MarketSnapshot, PricePoint
from src.storage import Storage, get_default_data_dir
from src.vanilla_catalog import (
    get_knife_entry_by_id,
    get_vanilla_by_id,
    get_vanilla_knives,
    is_vanilla_tag,
    search_knife_catalog,
    search_vanilla_catalog,
)

BUFF_BASE_URL = "https://buff.163.com"
CS2_MARKETPLACE_IDS_URL = (
    "https://raw.githubusercontent.com/ModestSerhat/cs2-marketplace-ids/main/cs2_marketplaceids.json"
)
WAXPEER_PRICES_URL = "https://api.waxpeer.com/v1/prices?game=csgo"
USD_CNY_FX_URL = "https://open.er-api.com/v6/latest/USD"

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://buff.163.com/market/csgo",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

# Official China-region (zh-CN / BUFF) CN -> EN tokens + common informal aliases.
_CN_EN_HINTS: dict[str, str] = {
    # 20 CS2 Knives
    "蝴蝶刀": "Butterfly Knife",
    "爪子刀": "Karambit",
    "m9刺刀": "M9 Bayonet",
    "m9 刺刀": "M9 Bayonet",
    "刺刀": "Bayonet",
    "锯齿爪刀": "Talon Knife",
    "骷髅匕首": "Skeleton Knife",
    "短剑": "Stiletto Knife",
    "折叠刀": "Flip Knife",
    "海豹短刀": "Classic Knife",
    "流浪者匕首": "Nomad Knife",
    "猎杀者匕首": "Huntsman Knife",
    "弯刀": "Falchion Knife",
    "廓尔喀刀": "Kukri Knife",
    "鲍伊猎刀": "Bowie Knife",
    "熊刀": "Ursus Knife",
    "暗影双匕": "Shadow Daggers",
    "穿肠刀": "Gut Knife",
    "系绳匕首": "Paracord Knife",
    "求生匕首": "Survival Knife",
    "折刀": "Navaja Knife",
    # All 25 CS2 Knife Finishes (Official zh-CN + informal aliases)
    "人工染色": "Stained",
    "传说": "Lore",
    "伽玛多普勒": "Gamma Doppler",
    "北方森林": "Boreal Forest",
    "噩梦之夜": "Night",
    "外表生锈": "Rust Coat",
    "表面生锈": "Rust Coat",
    "多普勒": "Doppler",
    "夜色": "Night Stripe",
    "大马士革钢": "Damascus Steel",
    "屠夫": "Slaughter",
    "枯焦之色": "Scorched",
    "森林ddpat": "Forest DDPAT",
    "森林 ddpat": "Forest DDPAT",
    "深红之网": "Crimson Web",
    "渐变之色": "Fade",
    "渐变大理石": "Marble Fade",
    "大理石花纹": "Marble Fade",
    "澄澈之水": "Bright Water",
    "狩猎网格": "Safari Mesh",
    "自动化": "Autotronic",
    "自由之手": "Freehand",
    "致命紫罗兰": "Ultraviolet",
    "蓝钢": "Blue Steel",
    "虎牙": "Tiger Tooth",
    "表面淬火": "Case Hardened",
    "都市伪装": "Urban Masked",
    "城市伪装": "Urban Masked",
    "黑色层压板": "Black Laminate",
    "无涂装": "★",
    # Popular Gun / Glove Skins
    "二西莫夫": "Asiimov",
    "火神": "Vulcan",
    "红线": "Redline",
    "印花集": "Printstream",
    "龙狙": "Dragon Lore",
    "巨龙传说": "Dragon Lore",
    "咆哮": "Howl",
    "血腥运动": "Bloodsport",
    "燃料喷射器": "Fuel Injector",
    "暴怒野兽": "Hyper Beast",
    "运动手套": "Sport Gloves",
    "专业手套": "Specialist Gloves",
    "驾驶手套": "Driver Gloves",
    "摩托手套": "Moto Gloves",
    # Wears & StatTrak
    "崭新出厂": "Factory New",
    "略有磨损": "Minimal Wear",
    "久经沙场": "Field-Tested",
    "破损不堪": "Well-Worn",
    "战痕累累": "Battle-Scarred",
    "暗金": "StatTrak",
}


class BuffAPIError(RuntimeError):
    """Raised when a BUFF API call fails after retries."""


class BuffRateLimitError(BuffAPIError):
    """Raised when BUFF actively rate-limits or rejects requests."""


def _safe_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _normalize_timestamp(ts: Any) -> int:
    val = _safe_int(ts, 0)
    if val > 10_000_000_000:
        val //= 1000
    return val


def extract_goods_id(text: str) -> int | None:
    """Extract a numeric BUFF goods_id from plain digits or a BUFF item URL."""
    s = text.strip()
    if s.isdigit():
        gid = int(s)
        return gid if gid > 0 else None
    m = re.search(r"buff\.163\.com/goods/(\d+)", s)
    if m:
        return int(m.group(1))
    m2 = re.search(r"[?&]goods_id=(\d+)", s)
    if m2:
        return int(m2.group(1))
    return None


class _TTLCache:
    """Simple thread-safe in-memory TTL cache."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._store: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Any | None:
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if now >= expires_at:
                self._store.pop(key, None)
                return None
            return value

    def set(self, key: str, value: Any, ttl_sec: float) -> None:
        if ttl_sec <= 0:
            return
        with self._lock:
            self._store[key] = (time.monotonic() + ttl_sec, value)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()


class _RateLimiter:
    """Thread-safe minimum-interval rate limiter with dynamic cooldown support."""

    def __init__(self, min_interval_sec: float = 0.5) -> None:
        self.min_interval_sec = max(0.0, float(min_interval_sec))
        self._lock = threading.Lock()
        self._next_allowed = 0.0
        self.request_count = 0
        self.last_status = "正常"

    def wait_turn(self) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                wait_for = self._next_allowed - now
                if wait_for <= 0:
                    self._next_allowed = now + self.min_interval_sec
                    self.request_count += 1
                    return
            time.sleep(min(wait_for, 1.0))

    def backoff(self, delay_sec: float, reason: str) -> None:
        with self._lock:
            target = time.monotonic() + max(0.0, delay_sec)
            if target > self._next_allowed:
                self._next_allowed = target
            self.last_status = reason

    def mark_ok(self) -> None:
        with self._lock:
            self.last_status = "正常"


class BuffClient:
    """Client for NetEase BUFF CS2 endpoints with SQLite accumulation and real-time fallback."""

    def __init__(
        self,
        storage: Storage | None = None,
        cookie: str | None = None,
        session: requests.Session | None = None,
        min_interval_sec: float = 0.5,
        timeout_sec: float = 12.0,
        max_retries: int = 3,
        backoff_base_sec: float = 1.0,
        snapshot_cache_ttl_sec: float = 25.0,
        history_cache_ttl_sec: float = 300.0,
    ) -> None:
        self.storage = storage
        self._explicit_cookie = cookie
        self.session = session or requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)
        self.timeout_sec = timeout_sec
        self.max_retries = max(1, int(max_retries))
        self.backoff_base_sec = max(0.0, float(backoff_base_sec))
        self.snapshot_cache_ttl_sec = snapshot_cache_ttl_sec
        self.history_cache_ttl_sec = history_cache_ttl_sec

        self._limiter = _RateLimiter(min_interval_sec=min_interval_sec)
        self._cache = _TTLCache()
        self._marketplace_ids_cache: dict[str, int] | None = None
        self._marketplace_lock = threading.Lock()
        self._waxpeer_lock = threading.Lock()
        self._status_lock = threading.Lock()
        self._last_price_source = "未刷新"
        self._last_live_at = 0
        self._last_live_error = ""

    @property
    def cookie(self) -> str:
        if self._explicit_cookie is not None:
            return self._explicit_cookie.strip()
        if self.storage is not None:
            return self.storage.get_buff_cookie()
        return ""

    def set_cookie(self, cookie: str) -> None:
        """Update the BUFF Cookie used for authenticated endpoints and clear caches."""
        cleaned = cookie.strip()
        self._explicit_cookie = cleaned
        if self.storage is not None:
            self.storage.set_buff_cookie(cleaned)
        self._cache.clear()

    def clear_cache(self) -> None:
        """Clear in-memory response caches."""
        self._cache.clear()

    def get_rate_limit_status(self) -> dict[str, Any]:
        """Return current rate-limit, auth, and live-source statistics for UI display."""
        with self._status_lock:
            last_source = self._last_price_source
            last_live_at = self._last_live_at
            last_error = self._last_live_error
        return {
            "status": self._limiter.last_status,
            "requests": self._limiter.request_count,
            "has_cookie": bool(self.cookie),
            "min_interval_sec": self._limiter.min_interval_sec,
            "last_price_source": last_source,
            "last_live_at": last_live_at,
            "last_live_error": last_error,
        }

    def _record_source_status(self, price_source: str, fetched_at: int, live_error: str = "") -> None:
        with self._status_lock:
            self._last_price_source = price_source
            if fetched_at > 0 and price_source in ("buff_live", "waxpeer_live"):
                self._last_live_at = fetched_at
            self._last_live_error = live_error

    # ------------------------------------------------------------------
    # Low-level HTTP + Retry + Backoff
    # ------------------------------------------------------------------

    def _request_json(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        use_cookie: bool = True,
        allow_login_required: bool = False,
    ) -> dict[str, Any]:
        url = path if path.startswith("http") else f"{BUFF_BASE_URL}{path}"
        headers: dict[str, str] = {}
        cookie_val = self.cookie if use_cookie else ""
        if cookie_val:
            headers["Cookie"] = cookie_val

        last_err: Exception | None = None
        for attempt in range(self.max_retries):
            self._limiter.wait_turn()
            try:
                resp = self.session.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=self.timeout_sec,
                )
            except requests.RequestException as exc:
                last_err = exc
                delay = self.backoff_base_sec * (2**attempt)
                self._limiter.backoff(delay, f"网络重试({attempt + 1}/{self.max_retries})")
                if attempt + 1 < self.max_retries and delay > 0:
                    time.sleep(delay)
                continue

            if resp.status_code == 429 or resp.status_code >= 500:
                retry_after = _safe_float(resp.headers.get("Retry-After"), 0.0)
                delay = max(retry_after, self.backoff_base_sec * (2**attempt))
                last_err = BuffRateLimitError(f"HTTP {resp.status_code} from {path}")
                self._limiter.backoff(delay, f"限流退避 HTTP {resp.status_code}")
                if attempt + 1 < self.max_retries and delay > 0:
                    time.sleep(delay)
                continue

            if resp.status_code in (401, 403):
                if allow_login_required:
                    return {"code": "Login Required", "msg": f"HTTP {resp.status_code}"}
                raise BuffAPIError(f"HTTP {resp.status_code} on {path}")

            try:
                payload = resp.json()
            except ValueError as exc:
                last_err = exc
                delay = self.backoff_base_sec * (2**attempt)
                if attempt + 1 < self.max_retries and delay > 0:
                    time.sleep(delay)
                continue

            code = str(payload.get("code", ""))
            if code == "OK":
                self._limiter.mark_ok()
                return payload

            if code == "Login Required":
                self._limiter.mark_ok()
                if allow_login_required:
                    return payload
                raise BuffAPIError(f"BUFF endpoint requires login: {path}")

            # Handle BUFF soft rate limit / busy codes with backoff.
            if code in ("Too Many Requests", "Action Forbidden", "Busy"):
                delay = self.backoff_base_sec * (2 ** (attempt + 1))
                last_err = BuffRateLimitError(f"BUFF code={code}: {payload.get('msg', '')}")
                self._limiter.backoff(delay, f"BUFF限流: {code}")
                if attempt + 1 < self.max_retries and delay > 0:
                    time.sleep(delay)
                continue

            raise BuffAPIError(f"BUFF error on {path}: code={code}, msg={payload.get('msg', '')}")

        if isinstance(last_err, BuffRateLimitError):
            raise BuffRateLimitError(
                f"BUFF request failed after {self.max_retries} attempts: {last_err}"
            ) from last_err
        raise BuffAPIError(f"BUFF request failed after {self.max_retries} attempts: {last_err}")

    # ------------------------------------------------------------------
    # Parsing Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def parse_item_info(goods_data: dict[str, Any]) -> ItemInfo:
        """Convert BUFF `goods/info` data payload into ItemInfo."""
        goods_id = _safe_int(goods_data.get("id") or goods_data.get("goods_id"))
        known = get_vanilla_by_id(goods_id)
        if known is None:
            entry = get_knife_entry_by_id(goods_id)
            if entry is not None:
                known = entry.to_item_info()

        name_cn = str(goods_data.get("name") or goods_data.get("short_name") or (known.name_cn if known else ""))
        name_en = str(goods_data.get("market_hash_name") or (known.name_en if known else ""))

        goods_info = goods_data.get("goods_info") or {}
        info = goods_info.get("info") or {}
        tags = info.get("tags") or {}
        type_tag = tags.get("type") or {}
        category = str(type_tag.get("localized_name") or (known.category if known else "其他"))
        icon_url = str(goods_info.get("icon_url") or goods_data.get("icon_url") or "")
        vanilla = is_vanilla_tag(goods_data) or (get_vanilla_by_id(goods_id) is not None)

        return ItemInfo(
            goods_id=goods_id,
            name_cn=name_cn,
            name_en=name_en,
            category=category,
            is_vanilla=vanilla,
            icon_url=icon_url,
        )

    @staticmethod
    def parse_price_history(payload: dict[str, Any]) -> list[PricePoint]:
        """Parse `/api/market/goods/price_history/buff` response into chronological PricePoints."""
        data = payload.get("data") or {}
        raw_points = data.get("price_history") or []
        points: list[PricePoint] = []
        for entry in raw_points:
            ts = 0
            price = 0.0
            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                ts = _normalize_timestamp(entry[0])
                price = _safe_float(entry[1], 0.0)
            elif isinstance(entry, dict):
                ts = _normalize_timestamp(entry.get("timestamp") or entry.get("time") or entry.get("t"))
                price = _safe_float(entry.get("price") or entry.get("p"), 0.0)
            if ts > 0 and price > 0:
                points.append(PricePoint(timestamp=ts, price=price, source="buff_history"))
        points.sort(key=lambda p: p.timestamp)
        return points

    @staticmethod
    def parse_bill_orders(payload: dict[str, Any]) -> list[PricePoint]:
        """Parse `/api/market/goods/bill_order` recent deals into PricePoints."""
        data = payload.get("data") or {}
        items = data.get("items") or []
        trades: list[PricePoint] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            price = _safe_float(item.get("price"), 0.0)
            ts = _normalize_timestamp(
                item.get("transact_time") or item.get("updated_at") or item.get("created_at")
            )
            if price > 0 and ts > 0:
                trades.append(PricePoint(timestamp=ts, price=price, source="buff_trade"))
        trades.sort(key=lambda p: p.timestamp)
        return trades

    @staticmethod
    def parse_orderbook_summary(
        sell_payload: dict[str, Any] | None,
        buy_payload: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Extract depth metrics from public `sell_order` and `buy_order` page 1."""
        sell_prices: list[float] = []
        bargain_floors: list[float] = []
        if sell_payload and sell_payload.get("code") == "OK":
            for item in (sell_payload.get("data") or {}).get("items") or []:
                p = _safe_float(item.get("price"), 0.0)
                if p > 0:
                    sell_prices.append(p)
                bp = _safe_float(item.get("lowest_bargain_price"), 0.0)
                if bp > 0:
                    bargain_floors.append(bp)

        buy_prices: list[float] = []
        buy_depth_qty = 0
        if buy_payload and buy_payload.get("code") == "OK":
            for item in (buy_payload.get("data") or {}).get("items") or []:
                p = _safe_float(item.get("price"), 0.0)
                num = max(1, _safe_int(item.get("num"), 1))
                if p > 0:
                    buy_prices.append(p)
                    buy_depth_qty += num

        return {
            "top_sell_prices": sell_prices,
            "top_sell_avg": round(sum(sell_prices) / len(sell_prices), 2) if sell_prices else None,
            "lowest_bargain_price": min(bargain_floors) if bargain_floors else None,
            "top_buy_prices": buy_prices,
            "top_buy_max": max(buy_prices) if buy_prices else None,
            "top_buy_qty": buy_depth_qty,
        }

    # ------------------------------------------------------------------
    # Public API Methods
    # ------------------------------------------------------------------

    def resolve_item_metadata(self, goods_id: int) -> ItemInfo | None:
        """Resolve local ItemInfo metadata (including market_hash_name) by goods_id."""
        known = get_vanilla_by_id(goods_id)
        if known is not None:
            return known
        entry = get_knife_entry_by_id(goods_id)
        if entry is not None:
            return entry.to_item_info()
        if self.storage is not None:
            for item in self.storage.get_watchlist():
                if item.goods_id == int(goods_id):
                    return item
        return None

    def fetch_item_info(self, goods_id: int, force_refresh: bool = False) -> tuple[ItemInfo, dict[str, Any]]:
        """Fetch raw `goods/info` payload and parsed `ItemInfo` for a BUFF goods_id."""
        cache_key = f"goods_info:{goods_id}"
        if not force_refresh:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached

        payload = self._request_json(
            "/api/market/goods/info",
            params={"game": "csgo", "goods_id": int(goods_id)},
            use_cookie=True,
        )
        data = payload.get("data") or {}
        item_info = self.parse_item_info(data)
        if item_info.icon_url and self.storage is not None:
            try:
                self.storage.update_watchlist_icon(item_info.goods_id, item_info.icon_url)
            except Exception:
                pass
        result = (item_info, data)
        self._cache.set(cache_key, result, self.snapshot_cache_ttl_sec)
        return result

    def fetch_rent_orders(self, goods_id: int, force_refresh: bool = False) -> dict[str, Any]:
        """Fetch public page-1 BUFF lease listings (`/api/market/goods/rent_order`)."""
        cache_key = f"rent_order:{int(goods_id)}"
        if not force_refresh:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached

        payload = self._request_json(
            "/api/market/goods/rent_order",
            params={"game": "csgo", "goods_id": int(goods_id), "page_num": 1},
            use_cookie=True,
            allow_login_required=True,
        )
        if payload.get("code") == "OK":
            self._cache.set(cache_key, payload, self.snapshot_cache_ttl_sec)
        return payload

    def fetch_market_snapshot(
        self,
        goods_id: int,
        days: int = 90,
        include_orderbook: bool = True,
        force_refresh: bool = False,
        save_to_storage: bool = True,
        allow_fallback: bool = True,
    ) -> MarketSnapshot:
        """Fetch live market snapshot from BUFF, falling back to Waxpeer live or SQLite cache."""
        cache_key = f"snapshot:{goods_id}:{days}:{int(include_orderbook)}"
        if not force_refresh:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached

        try:
            item_info, data = self.fetch_item_info(goods_id, force_refresh=force_refresh)
        except BuffAPIError as buff_err:
            if not allow_fallback:
                raise
            return self._fallback_snapshot(
                goods_id=goods_id,
                days=days,
                buff_err=buff_err,
                save_to_storage=save_to_storage,
            )

        fetched_at = int(time.time())
        sell_min_price = _safe_float(data.get("sell_min_price"), 0.0)
        buy_max_price = _safe_float(data.get("buy_max_price"), 0.0)
        sell_num = _safe_int(data.get("sell_num"), 0)
        buy_num = _safe_int(data.get("buy_num"), 0)
        quick_price = _safe_float(data.get("quick_price"), 0.0)
        steam_raw = (data.get("goods_info") or {}).get("steam_price_cny")
        steam_price_cny = _safe_float(steam_raw, 0.0)
        steam_cny: float | None = steam_price_cny if steam_price_cny > 0 else None

        notes: list[str] = []

        # Optional public order-book depth (strictly page_num=1, no extra params)
        if include_orderbook:
            sell_payload = self._try_public_orderbook("/api/market/goods/sell_order", goods_id)
            buy_payload = self._try_public_orderbook("/api/market/goods/buy_order", goods_id)
            ob = self.parse_orderbook_summary(sell_payload, buy_payload)
            if ob["top_buy_max"] and ob["top_buy_max"] > buy_max_price and buy_max_price <= 0:
                buy_max_price = float(ob["top_buy_max"])
            ob_parts: list[str] = []
            if ob["top_sell_avg"]:
                ob_parts.append(f"前{len(ob['top_sell_prices'])}档卖单均价¥{ob['top_sell_avg']:.2f}")
            if ob["lowest_bargain_price"]:
                ob_parts.append(f"最低可还价¥{ob['lowest_bargain_price']:.2f}")
            if quick_price > 0:
                ob_parts.append(f"极速价¥{quick_price:.2f}")
            if ob_parts:
                notes.append("盘口参考(" + "，".join(ob_parts) + ")")

        # Authenticated history + bill_order when Cookie is configured
        history: list[PricePoint] = []
        recent_trades: list[PricePoint] = []
        cookie_expired = False

        if self.cookie:
            hist_cache_key = f"hist:{goods_id}:{days}"
            cached_hist = None if force_refresh else self._cache.get(hist_cache_key)
            if cached_hist is not None:
                history, recent_trades, cookie_expired = cached_hist
            else:
                hist_payload = self._request_json(
                    "/api/market/goods/price_history/buff",
                    params={
                        "game": "csgo",
                        "goods_id": int(goods_id),
                        "days": int(days),
                        "currency": "CNY",
                    },
                    use_cookie=True,
                    allow_login_required=True,
                )
                if hist_payload.get("code") == "OK":
                    history = self.parse_price_history(hist_payload)
                elif hist_payload.get("code") == "Login Required":
                    cookie_expired = True

                bill_payload = self._request_json(
                    "/api/market/goods/bill_order",
                    params={"game": "csgo", "goods_id": int(goods_id), "page_num": 1},
                    use_cookie=True,
                    allow_login_required=True,
                )
                if bill_payload.get("code") == "OK":
                    recent_trades = self.parse_bill_orders(bill_payload)
                elif bill_payload.get("code") == "Login Required":
                    cookie_expired = True

                self._cache.set(
                    hist_cache_key,
                    (history, recent_trades, cookie_expired),
                    self.history_cache_ttl_sec,
                )

        # Merge locally accumulated SQLite points (real observations saved over time)
        if self.storage is not None:
            local_points = self.storage.get_accumulated_history(goods_id, days=days)
            history = self._merge_history_points(history, local_points)

        if cookie_expired:
            notes.append("BUFF Cookie已失效(需重新配置)，已降级为公开盘口模式")
        elif not self.cookie:
            notes.append("公开接口模式(无Cookie)：BUFF历史K线与成交记录需登录")

        if history:
            notes.append(f"可用历史点{len(history)}条")
        else:
            notes.append("暂无历史K线，将随监控运行在本地SQLite自动累计")

        if recent_trades:
            notes.append(f"近期成交{len(recent_trades)}条")

        snapshot = MarketSnapshot(
            goods_id=item_info.goods_id,
            name_cn=item_info.name_cn,
            sell_min_price=sell_min_price,
            buy_max_price=buy_max_price,
            sell_num=sell_num,
            buy_num=buy_num,
            steam_price_cny=steam_cny,
            fetched_at=fetched_at,
            history=history,
            recent_trades=recent_trades,
            data_note="；".join(notes),
            is_live=True,
            price_source="buff_live",
            live_error="",
        )

        if save_to_storage and self.storage is not None:
            self.storage.save_snapshot(snapshot)
            if not snapshot.history and sell_min_price > 0:
                snapshot = replace(
                    snapshot,
                    history=[PricePoint(timestamp=fetched_at, price=sell_min_price, source="buff_snapshot")],
                )

        self._record_source_status("buff_live", fetched_at, "")
        self._cache.set(cache_key, snapshot, self.snapshot_cache_ttl_sec)
        return snapshot

    def fetch_vanilla_snapshots(
        self,
        items: list[ItemInfo] | None = None,
        include_orderbook: bool = False,
        force_refresh: bool = False,
        progress_callback: Any = None,
    ) -> list[MarketSnapshot]:
        """Batch-fetch snapshots for Vanilla knives or a custom item list with polite pacing."""
        targets = items if items is not None else get_vanilla_knives()
        snapshots: list[MarketSnapshot] = []
        total = len(targets)
        for idx, item in enumerate(targets, start=1):
            snap = self.fetch_market_snapshot(
                item.goods_id,
                include_orderbook=include_orderbook,
                force_refresh=force_refresh,
            )
            snapshots.append(snap)
            if progress_callback is not None:
                progress_callback(idx, total, item, snap)
        return snapshots

    def search_items(self, query: str, limit: int = 30, enrich_live: bool = True) -> list[ItemInfo]:
        """Search CS2 items by goods_id, BUFF URL, bundled Chinese knife catalog, BUFF API, or ID index."""
        q = query.strip()
        if not q:
            return get_vanilla_knives()[:limit]

        cache_key = f"search:{q.lower()}:{limit}:{int(enrich_live)}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        results: dict[int, ItemInfo] = {}

        # 1. Direct goods_id or BUFF URL
        direct_id = extract_goods_id(q)
        if direct_id is not None:
            local_item = self.resolve_item_metadata(direct_id)
            if enrich_live:
                try:
                    info, _ = self.fetch_item_info(direct_id)
                    results[info.goods_id] = info
                except BuffAPIError:
                    if local_item is not None:
                        results[local_item.goods_id] = local_item
            elif local_item is not None:
                results[local_item.goods_id] = local_item

        # 2. Built-in Vanilla catalog + complete bundled zh-CN knife & finish catalog (3,427 SKUs)
        for item in search_vanilla_catalog(q):
            results.setdefault(item.goods_id, item)
        if len(results) < limit:
            for item in search_knife_catalog(q, limit=limit):
                results.setdefault(item.goods_id, item)
                if len(results) >= limit:
                    break

        # 3. Authenticated BUFF search if Cookie is present
        if self.cookie and len(results) < limit:
            try:
                payload = self._request_json(
                    "/api/market/goods",
                    params={"game": "csgo", "search": q, "page_num": 1, "page_size": min(20, limit)},
                    use_cookie=True,
                    allow_login_required=True,
                )
                if payload.get("code") == "OK":
                    for raw in (payload.get("data") or {}).get("items") or []:
                        info = self.parse_item_info(raw)
                        if info.goods_id > 0:
                            results.setdefault(info.goods_id, info)
            except BuffAPIError:
                pass

        # 4. Fallback: non-knife lookup in cs2_marketplaceids.json -> live goods/info (with offline fallback)
        if len(results) < limit and direct_id is None:
            max_remote = min(8, max(1, limit - len(results))) if enrich_live else max(1, limit - len(results))
            candidate_pairs = self._search_marketplace_id_index(q, max_hits=max_remote)
            for gid, market_hash_name in candidate_pairs:
                if gid in results:
                    continue
                knife_entry = get_knife_entry_by_id(gid)
                if knife_entry is not None:
                    results[gid] = knife_entry.to_item_info()
                elif enrich_live:
                    try:
                        info, _ = self.fetch_item_info(gid)
                        results[info.goods_id] = info
                    except BuffAPIError:
                        results[gid] = ItemInfo(
                            goods_id=gid,
                            name_cn=market_hash_name,
                            name_en=market_hash_name,
                            category="其他",
                            is_vanilla=False,
                        )
                else:
                    results[gid] = ItemInfo(
                        goods_id=gid,
                        name_cn=market_hash_name,
                        name_en=market_hash_name,
                        category="其他",
                        is_vanilla=False,
                    )
                if len(results) >= limit:
                    break

        out = list(results.values())[:limit]
        self._cache.set(cache_key, out, 120.0)
        return out

    # ------------------------------------------------------------------
    # Real-Time Fallback (Waxpeer Public API + SQLite Cache)
    # ------------------------------------------------------------------

    def _fallback_snapshot(
        self,
        goods_id: int,
        days: int,
        buff_err: BuffAPIError,
        save_to_storage: bool,
    ) -> MarketSnapshot:
        """Try live Waxpeer public pricing, then SQLite historical cache, else raise buff_err."""
        item_info = self.resolve_item_metadata(goods_id)
        if item_info is not None and item_info.name_en:
            wax_snap = self._try_waxpeer_snapshot(
                item_info=item_info,
                days=days,
                buff_err=buff_err,
                save_to_storage=save_to_storage,
            )
            if wax_snap is not None:
                return wax_snap

        if self.storage is not None:
            cached_snap = self.storage.get_latest_snapshot(goods_id)
            if cached_snap is not None:
                ts_str = datetime.fromtimestamp(cached_snap.fetched_at).strftime("%Y-%m-%d %H:%M:%S")
                err_msg = str(buff_err)
                prefix = f"[离线缓存] 实时联网失败({err_msg})，当前展示 {ts_str} 本地历史快照"
                note = f"{prefix}；{cached_snap.data_note}" if cached_snap.data_note else prefix
                self._record_source_status("sqlite_cache", cached_snap.fetched_at, err_msg)
                return replace(
                    cached_snap,
                    data_note=note,
                    is_live=False,
                    price_source="sqlite_cache",
                    live_error=err_msg,
                )

        self._record_source_status("unavailable", 0, str(buff_err))
        raise buff_err

    def _try_waxpeer_snapshot(
        self,
        item_info: ItemInfo,
        days: int,
        buff_err: BuffAPIError,
        save_to_storage: bool,
    ) -> MarketSnapshot | None:
        prices_map = self._fetch_waxpeer_prices()
        entry = prices_map.get(item_info.name_en)
        if not entry:
            return None

        min_milli = _safe_float(entry.get("min"), 0.0)
        if min_milli <= 0:
            return None

        fx_rate = self._fetch_usd_cny_rate()
        sell_min_cny = round((min_milli / 1000.0) * fx_rate, 2)
        steam_milli = _safe_float(entry.get("steam_price"), 0.0)
        steam_cny = round((steam_milli / 1000.0) * fx_rate, 2) if steam_milli > 0 else None
        sell_num = _safe_int(entry.get("count"), 0)
        fetched_at = int(time.time())

        history: list[PricePoint] = []
        if self.storage is not None:
            history = self.storage.get_accumulated_history(item_info.goods_id, days=days)

        err_reason = str(buff_err)
        note_parts = [
            f"BUFF实时接口受限({err_reason})，已自动切换至 Waxpeer 实时公开行情(汇率 1 USD≈{fx_rate:.2f} CNY)",
            "注：Waxpeer不含BUFF求购单",
            f"可用历史点{len(history)}条" if history else "暂无历史K线，将随监控运行在本地SQLite自动累计",
        ]
        snapshot = MarketSnapshot(
            goods_id=item_info.goods_id,
            name_cn=item_info.name_cn,
            sell_min_price=sell_min_cny,
            buy_max_price=0.0,
            sell_num=sell_num,
            buy_num=0,
            steam_price_cny=steam_cny,
            fetched_at=fetched_at,
            history=history,
            recent_trades=[],
            data_note="；".join(note_parts),
            is_live=True,
            price_source="waxpeer_live",
            live_error=err_reason,
        )
        if save_to_storage and self.storage is not None:
            self.storage.save_snapshot(snapshot)
            if not snapshot.history and sell_min_cny > 0:
                snapshot = replace(
                    snapshot,
                    history=[PricePoint(timestamp=fetched_at, price=sell_min_cny, source="waxpeer_snapshot")],
                )
        self._record_source_status("waxpeer_live", fetched_at, err_reason)
        return snapshot

    def _fetch_waxpeer_prices(self) -> dict[str, dict[str, Any]]:
        with self._waxpeer_lock:
            cached = self._cache.get("waxpeer:prices")
            if cached is not None:
                return cached
            try:
                resp = self.session.get(WAXPEER_PRICES_URL, timeout=max(10.0, self.timeout_sec))
                if resp.status_code != 200:
                    return {}
                payload = resp.json()
                items = payload.get("items") if isinstance(payload, dict) else None
                if not isinstance(items, list):
                    return {}
                mapping = {
                    str(it["name"]): it
                    for it in items
                    if isinstance(it, dict) and it.get("name")
                }
                self._cache.set("waxpeer:prices", mapping, 60.0)
                return mapping
            except (requests.RequestException, ValueError, TypeError, KeyError):
                return {}

    def _fetch_usd_cny_rate(self) -> float:
        cached = self._cache.get("fx:usd_cny")
        if cached is not None:
            return float(cached)
        rate = 7.2
        try:
            resp = self.session.get(USD_CNY_FX_URL, timeout=6.0)
            if resp.status_code == 200:
                payload = resp.json()
                cny = _safe_float(((payload.get("rates") or {}) if isinstance(payload, dict) else {}).get("CNY"), 0.0)
                if 4.0 <= cny <= 12.0:
                    rate = cny
        except (requests.RequestException, ValueError, TypeError):
            pass
        self._cache.set("fx:usd_cny", rate, 3600.0)
        return rate

    # ------------------------------------------------------------------
    # Internal Helpers
    # ------------------------------------------------------------------

    def _try_public_orderbook(self, path: str, goods_id: int) -> dict[str, Any] | None:
        try:
            return self._request_json(
                path,
                params={"game": "csgo", "goods_id": int(goods_id), "page_num": 1},
                use_cookie=False,
                allow_login_required=True,
            )
        except BuffAPIError:
            return None

    @staticmethod
    def _merge_history_points(
        primary: list[PricePoint],
        secondary: list[PricePoint],
    ) -> list[PricePoint]:
        """Merge price points by timestamp, preferring `primary` (e.g. official BUFF history)."""
        merged: dict[tuple[int, str], PricePoint] = {}
        for pt in secondary:
            if pt.price > 0 and pt.timestamp > 0:
                merged[(pt.timestamp, pt.source)] = pt
        for pt in primary:
            if pt.price > 0 and pt.timestamp > 0:
                merged[(pt.timestamp, pt.source)] = pt
        result = list(merged.values())
        result.sort(key=lambda p: p.timestamp)
        return result

    def _load_marketplace_id_index(self) -> dict[str, int]:
        """Load cached `market_hash_name -> buff163_goods_id` map, downloading once if needed."""
        with self._marketplace_lock:
            if self._marketplace_ids_cache is not None:
                return self._marketplace_ids_cache

            cache_dir = self.storage.db_path.parent if self.storage is not None else get_default_data_dir()
            cache_file = cache_dir / "cs2_marketplaceids.json"

            raw_items: dict[str, Any] | None = None
            if cache_file.exists():
                age = time.time() - cache_file.stat().st_mtime
                if age < 7 * 86400:
                    try:
                        parsed = json.loads(cache_file.read_text(encoding="utf-8"))
                        raw_items = parsed.get("items") if isinstance(parsed, dict) else None
                    except (OSError, json.JSONDecodeError):
                        raw_items = None

            if raw_items is None:
                try:
                    resp = self.session.get(CS2_MARKETPLACE_IDS_URL, timeout=6.0)
                    if resp.status_code == 200:
                        parsed = resp.json()
                        if isinstance(parsed, dict) and isinstance(parsed.get("items"), dict):
                            raw_items = parsed["items"]
                            try:
                                cache_file.parent.mkdir(parents=True, exist_ok=True)
                                cache_file.write_text(resp.text, encoding="utf-8")
                            except OSError:
                                pass
                except (requests.RequestException, ValueError):
                    raw_items = None

            mapping: dict[str, int] = {}
            if isinstance(raw_items, dict):
                for name, meta in raw_items.items():
                    if isinstance(meta, dict):
                        gid = _safe_int(meta.get("buff163_goods_id"), 0)
                        if gid > 0:
                            mapping[str(name)] = gid

            self._marketplace_ids_cache = mapping
            return mapping

    def _search_marketplace_id_index(self, query: str, max_hits: int = 8) -> list[tuple[int, str]]:
        """Translate common CN tokens to EN and match against cached CS2 market_hash_names."""
        translated = query.strip().lower()
        for cn, en in _CN_EN_HINTS.items():
            if cn in translated:
                translated = translated.replace(cn, f" {en.lower()} ")
        tokens = [t for t in re.split(r"[\s|,，]+", translated) if t]
        if not tokens:
            return []

        ascii_tokens = [t for t in tokens if t.isascii()]
        if not ascii_tokens:
            return []

        index = self._load_marketplace_id_index()
        if not index:
            return []

        exact_hits: list[tuple[int, str]] = []
        partial_hits: list[tuple[int, str]] = []
        for name, gid in index.items():
            lname = name.lower()
            if all(tok in lname for tok in ascii_tokens):
                if lname == " ".join(ascii_tokens):
                    exact_hits.append((gid, name))
                else:
                    partial_hits.append((gid, name))
                if len(exact_hits) + len(partial_hits) >= max_hits * 2:
                    break

        return (exact_hits + partial_hits)[:max_hits]
