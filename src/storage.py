"""Local SQLite persistence and JSON configuration storage."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from src.models import ItemInfo, MarketSnapshot, PricePoint


def get_default_data_dir() -> Path:
    """Return a writable per-user directory for SQLite DB and config files."""
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        path = Path(base) / "CS2BuffMonitor"
    else:
        path = Path.home() / ".cs2_buff_monitor"
    path.mkdir(parents=True, exist_ok=True)
    return path


class Storage:
    """Thread-safe SQLite storage for market snapshots, price history, watchlist, and config."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        config_path: str | Path | None = None,
    ) -> None:
        data_dir = get_default_data_dir() if (db_path is None or config_path is None) else None
        self.db_path = Path(db_path) if db_path is not None else data_dir / "market_history.db"
        self.config_path = Path(config_path) if config_path is not None else data_dir / "config.json"

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS snapshots (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        goods_id INTEGER NOT NULL,
                        name_cn TEXT NOT NULL,
                        sell_min_price REAL NOT NULL,
                        buy_max_price REAL NOT NULL,
                        sell_num INTEGER NOT NULL,
                        buy_num INTEGER NOT NULL,
                        steam_price_cny REAL,
                        fetched_at INTEGER NOT NULL,
                        data_note TEXT NOT NULL DEFAULT '',
                        price_source TEXT NOT NULL DEFAULT 'buff_live'
                    );
                    CREATE INDEX IF NOT EXISTS idx_snapshots_goods_time
                        ON snapshots (goods_id, fetched_at DESC);

                    CREATE TABLE IF NOT EXISTS price_points (
                        goods_id INTEGER NOT NULL,
                        timestamp INTEGER NOT NULL,
                        price REAL NOT NULL,
                        source TEXT NOT NULL,
                        PRIMARY KEY (goods_id, timestamp, source)
                    );
                    CREATE INDEX IF NOT EXISTS idx_price_points_goods_time
                        ON price_points (goods_id, timestamp ASC);

                    CREATE TABLE IF NOT EXISTS watchlist (
                        goods_id INTEGER PRIMARY KEY,
                        name_cn TEXT NOT NULL,
                        name_en TEXT NOT NULL,
                        category TEXT NOT NULL,
                        is_vanilla INTEGER NOT NULL,
                        icon_url TEXT NOT NULL DEFAULT '',
                        added_at INTEGER NOT NULL
                    );
                    """
                )
                cols = {r["name"] for r in conn.execute("PRAGMA table_info(snapshots)").fetchall()}
                if "price_source" not in cols:
                    conn.execute(
                        "ALTER TABLE snapshots ADD COLUMN price_source TEXT NOT NULL DEFAULT 'buff_live'"
                    )
                conn.commit()
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Configuration (BUFF cookie, refresh interval, etc.)
    # ------------------------------------------------------------------

    def load_config(self) -> dict[str, Any]:
        """Load JSON config from disk, returning defaults if absent or invalid."""
        with self._lock:
            if not self.config_path.exists():
                return {"buff_cookie": "", "refresh_interval_sec": 60}
            try:
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, json.JSONDecodeError):
                pass
            return {"buff_cookie": "", "refresh_interval_sec": 60}

    def save_config(self, config: dict[str, Any]) -> None:
        """Persist configuration dictionary as JSON."""
        with self._lock:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            self.config_path.write_text(
                json.dumps(config, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

    def get_buff_cookie(self) -> str:
        """Return the saved BUFF Cookie header string (empty if unset)."""
        return str(self.load_config().get("buff_cookie", "")).strip()

    def set_buff_cookie(self, cookie: str) -> None:
        """Save or clear the BUFF Cookie header string in local config."""
        cfg = self.load_config()
        cfg["buff_cookie"] = cookie.strip()
        self.save_config(cfg)

    # ------------------------------------------------------------------
    # Snapshot & Historical Price Accumulation
    # ------------------------------------------------------------------

    def save_snapshot(self, snapshot: MarketSnapshot) -> None:
        """Persist a live MarketSnapshot and record its price observations for long-term history."""
        if not snapshot.is_live:
            return
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO snapshots (
                        goods_id, name_cn, sell_min_price, buy_max_price,
                        sell_num, buy_num, steam_price_cny, fetched_at, data_note, price_source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot.goods_id,
                        snapshot.name_cn,
                        snapshot.sell_min_price,
                        snapshot.buy_max_price,
                        snapshot.sell_num,
                        snapshot.buy_num,
                        snapshot.steam_price_cny,
                        snapshot.fetched_at,
                        snapshot.data_note,
                        snapshot.price_source,
                    ),
                )

                points_to_store: list[tuple[int, int, float, str]] = []
                snap_source = "waxpeer_snapshot" if snapshot.price_source == "waxpeer_live" else "buff_snapshot"
                if snapshot.sell_min_price > 0:
                    points_to_store.append(
                        (snapshot.goods_id, snapshot.fetched_at, float(snapshot.sell_min_price), snap_source)
                    )

                for pt in snapshot.history:
                    if pt.price > 0 and pt.timestamp > 0:
                        points_to_store.append((snapshot.goods_id, int(pt.timestamp), float(pt.price), pt.source))

                for pt in snapshot.recent_trades:
                    if pt.price > 0 and pt.timestamp > 0:
                        points_to_store.append((snapshot.goods_id, int(pt.timestamp), float(pt.price), pt.source))

                if points_to_store:
                    conn.executemany(
                        """
                        INSERT OR REPLACE INTO price_points (goods_id, timestamp, price, source)
                        VALUES (?, ?, ?, ?)
                        """,
                        points_to_store,
                    )
                conn.commit()
            finally:
                conn.close()

    def save_price_points(self, goods_id: int, points: list[PricePoint]) -> None:
        """Insert or update a batch of PricePoint rows for a goods_id."""
        rows = [
            (goods_id, int(pt.timestamp), float(pt.price), pt.source)
            for pt in points
            if pt.price > 0 and pt.timestamp > 0
        ]
        if not rows:
            return
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO price_points (goods_id, timestamp, price, source)
                    VALUES (?, ?, ?, ?)
                    """,
                    rows,
                )
                conn.commit()
            finally:
                conn.close()

    def get_accumulated_history(
        self,
        goods_id: int,
        days: int = 90,
        sources: tuple[str, ...] | None = None,
    ) -> list[PricePoint]:
        """Return chronological PricePoints stored locally for `goods_id` within `days`."""
        cutoff = int(time.time()) - max(1, days) * 86400
        with self._lock:
            conn = self._connect()
            try:
                if sources:
                    placeholders = ",".join("?" for _ in sources)
                    query = (
                        f"SELECT timestamp, price, source FROM price_points "
                        f"WHERE goods_id = ? AND timestamp >= ? AND source IN ({placeholders}) "
                        f"ORDER BY timestamp ASC"
                    )
                    params: tuple[Any, ...] = (goods_id, cutoff, *sources)
                else:
                    query = (
                        "SELECT timestamp, price, source FROM price_points "
                        "WHERE goods_id = ? AND timestamp >= ? "
                        "ORDER BY timestamp ASC"
                    )
                    params = (goods_id, cutoff)

                rows = conn.execute(query, params).fetchall()
                return [
                    PricePoint(timestamp=int(r["timestamp"]), price=float(r["price"]), source=str(r["source"]))
                    for r in rows
                ]
            finally:
                conn.close()

    def get_latest_snapshot(self, goods_id: int) -> MarketSnapshot | None:
        """Return the most recently persisted MarketSnapshot for `goods_id`, or None."""
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT goods_id, name_cn, sell_min_price, buy_max_price,
                           sell_num, buy_num, steam_price_cny, fetched_at, data_note, price_source
                    FROM snapshots
                    WHERE goods_id = ?
                    ORDER BY fetched_at DESC, id DESC
                    LIMIT 1
                    """,
                    (goods_id,),
                ).fetchone()
                if row is None:
                    return None
            finally:
                conn.close()

        history = self.get_accumulated_history(goods_id, days=90)
        return MarketSnapshot(
            goods_id=int(row["goods_id"]),
            name_cn=str(row["name_cn"]),
            sell_min_price=float(row["sell_min_price"]),
            buy_max_price=float(row["buy_max_price"]),
            sell_num=int(row["sell_num"]),
            buy_num=int(row["buy_num"]),
            steam_price_cny=float(row["steam_price_cny"]) if row["steam_price_cny"] is not None else None,
            fetched_at=int(row["fetched_at"]),
            history=history,
            recent_trades=[],
            data_note=str(row["data_note"]),
            is_live=False,
            price_source="sqlite_cache",
            live_error="",
        )

    def get_snapshot_history(self, goods_id: int, limit: int = 500) -> list[MarketSnapshot]:
        """Return recent saved snapshots for `goods_id` ordered oldest-to-newest."""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT goods_id, name_cn, sell_min_price, buy_max_price,
                           sell_num, buy_num, steam_price_cny, fetched_at, data_note, price_source
                    FROM snapshots
                    WHERE goods_id = ?
                    ORDER BY fetched_at DESC, id DESC
                    LIMIT ?
                    """,
                    (goods_id, max(1, limit)),
                ).fetchall()
            finally:
                conn.close()

        result = [
            MarketSnapshot(
                goods_id=int(r["goods_id"]),
                name_cn=str(r["name_cn"]),
                sell_min_price=float(r["sell_min_price"]),
                buy_max_price=float(r["buy_max_price"]),
                sell_num=int(r["sell_num"]),
                buy_num=int(r["buy_num"]),
                steam_price_cny=float(r["steam_price_cny"]) if r["steam_price_cny"] is not None else None,
                fetched_at=int(r["fetched_at"]),
                history=[],
                recent_trades=[],
                data_note=str(r["data_note"]),
                is_live=False,
                price_source=str(r["price_source"] or "sqlite_cache"),
                live_error="",
            )
            for r in rows
        ]
        result.reverse()
        return result

    # ------------------------------------------------------------------
    # Watchlist Management
    # ------------------------------------------------------------------

    def get_watchlist(self) -> list[ItemInfo]:
        """Return all items in the local watchlist."""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT goods_id, name_cn, name_en, category, is_vanilla, icon_url
                    FROM watchlist
                    ORDER BY is_vanilla DESC, added_at ASC, goods_id ASC
                    """
                ).fetchall()
                return [
                    ItemInfo(
                        goods_id=int(r["goods_id"]),
                        name_cn=str(r["name_cn"]),
                        name_en=str(r["name_en"]),
                        category=str(r["category"]),
                        is_vanilla=bool(r["is_vanilla"]),
                        icon_url=str(r["icon_url"]),
                    )
                    for r in rows
                ]
            finally:
                conn.close()

    def add_to_watchlist(self, item: ItemInfo) -> None:
        """Insert or update an item in the watchlist."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO watchlist (
                        goods_id, name_cn, name_en, category, is_vanilla, icon_url, added_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.goods_id,
                        item.name_cn,
                        item.name_en,
                        item.category,
                        1 if item.is_vanilla else 0,
                        item.icon_url,
                        int(time.time()),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def remove_from_watchlist(self, goods_id: int) -> None:
        """Remove an item from the watchlist by goods_id."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM watchlist WHERE goods_id = ?", (goods_id,))
                conn.commit()
            finally:
                conn.close()

    def seed_watchlist_if_empty(self, items: list[ItemInfo]) -> list[ItemInfo]:
        """Populate the watchlist with default items if currently empty, then return it."""
        existing = self.get_watchlist()
        if existing:
            return existing
        for item in items:
            self.add_to_watchlist(item)
        return self.get_watchlist()
