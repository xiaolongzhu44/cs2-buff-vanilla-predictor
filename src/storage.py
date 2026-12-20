"""Local SQLite persistence and JSON configuration storage."""

from __future__ import annotations

from dataclasses import replace
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from src.models import ItemInfo, MarketSnapshot, PositionRecord, PricePoint, RentalRecord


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

                    CREATE TABLE IF NOT EXISTS rental_records (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        goods_id INTEGER NOT NULL,
                        item_name_cn TEXT NOT NULL,
                        daily_rent REAL NOT NULL,
                        short_term_daily_rent REAL,
                        long_term_daily_rent REAL,
                        deposit REAL NOT NULL DEFAULT 0.0,
                        platform TEXT NOT NULL DEFAULT '悠悠有品',
                        note TEXT NOT NULL DEFAULT '',
                        recorded_at INTEGER NOT NULL,
                        is_live INTEGER NOT NULL DEFAULT 0,
                        source_detail TEXT NOT NULL DEFAULT ''
                    );
                    CREATE INDEX IF NOT EXISTS idx_rental_records_goods_time
                        ON rental_records (goods_id, recorded_at DESC, id DESC);

                    CREATE TABLE IF NOT EXISTS positions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        goods_id INTEGER NOT NULL,
                        item_name_cn TEXT NOT NULL,
                        buy_price REAL NOT NULL,
                        bought_at INTEGER NOT NULL,
                        quantity INTEGER NOT NULL DEFAULT 1,
                        platform TEXT NOT NULL DEFAULT '网易BUFF',
                        sell_fee_rate REAL NOT NULL DEFAULT 0.015,
                        withdraw_fee_rate REAL NOT NULL DEFAULT 0.01,
                        stop_loss_pct REAL NOT NULL DEFAULT 0.12,
                        note TEXT NOT NULL DEFAULT ''
                    );
                    CREATE INDEX IF NOT EXISTS idx_positions_goods_time
                        ON positions (goods_id, bought_at DESC, id DESC);
                    """
                )
                cols = {r["name"] for r in conn.execute("PRAGMA table_info(snapshots)").fetchall()}
                if "price_source" not in cols:
                    conn.execute(
                        "ALTER TABLE snapshots ADD COLUMN price_source TEXT NOT NULL DEFAULT 'buff_live'"
                    )
                rental_cols = {
                    r["name"] for r in conn.execute("PRAGMA table_info(rental_records)").fetchall()
                }
                if "is_live" not in rental_cols:
                    conn.execute(
                        "ALTER TABLE rental_records ADD COLUMN is_live INTEGER NOT NULL DEFAULT 0"
                    )
                if "source_detail" not in rental_cols:
                    conn.execute(
                        "ALTER TABLE rental_records ADD COLUMN source_detail TEXT NOT NULL DEFAULT ''"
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

    def get_theme(self) -> str:
        """Return saved UI theme ('dark' or 'light', defaulting to 'dark')."""
        theme = str(self.load_config().get("theme", "dark")).strip().lower()
        return theme if theme in ("dark", "light") else "dark"

    def set_theme(self, theme: str) -> None:
        """Persist UI theme ('dark' or 'light') in local config."""
        cleaned = str(theme).strip().lower()
        if cleaned not in ("dark", "light"):
            cleaned = "dark"
        cfg = self.load_config()
        cfg["theme"] = cleaned
        self.save_config(cfg)

    def get_ui_prefs(self) -> dict[str, Any]:
        """Return UI analysis & refresh preferences with safe defaults."""
        cfg = self.load_config()
        raw_horizon = cfg.get("horizon_days", 90)
        try:
            horizon = int(raw_horizon)
        except (TypeError, ValueError):
            horizon = 90
        if horizon not in (30, 60, 90):
            horizon = 90

        raw_fee = cfg.get("sell_fee_rate", 0.015)
        try:
            sell_fee = float(raw_fee)
        except (TypeError, ValueError):
            sell_fee = 0.015
        if not (0.0 <= sell_fee <= 0.25):
            sell_fee = 0.015

        raw_auto = cfg.get("auto_refresh_sec", cfg.get("refresh_interval_sec", 60))
        try:
            auto_sec = int(raw_auto)
        except (TypeError, ValueError):
            auto_sec = 60
        if auto_sec < 0:
            auto_sec = 60

        return {
            "horizon_days": horizon,
            "sell_fee_rate": sell_fee,
            "use_long_term_rent": bool(cfg.get("use_long_term_rent", True)),
            "auto_refresh_sec": auto_sec,
        }

    def save_ui_prefs(self, prefs: dict[str, Any]) -> None:
        """Persist UI analysis & refresh preferences into local config."""
        cfg = self.load_config()
        if "horizon_days" in prefs:
            try:
                h = int(prefs["horizon_days"])
                if h in (30, 60, 90):
                    cfg["horizon_days"] = h
            except (TypeError, ValueError):
                pass
        if "sell_fee_rate" in prefs:
            try:
                f = float(prefs["sell_fee_rate"])
                if 0.0 <= f <= 0.25:
                    cfg["sell_fee_rate"] = f
            except (TypeError, ValueError):
                pass
        if "use_long_term_rent" in prefs:
            cfg["use_long_term_rent"] = bool(prefs["use_long_term_rent"])
        if "auto_refresh_sec" in prefs:
            try:
                sec = max(0, int(prefs["auto_refresh_sec"]))
                cfg["auto_refresh_sec"] = sec
                cfg["refresh_interval_sec"] = sec
            except (TypeError, ValueError):
                pass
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

    def update_watchlist_icon(self, goods_id: int, icon_url: str) -> None:
        """Update cached icon_url for a watchlist item if non-empty (no-op if absent)."""
        cleaned = str(icon_url).strip()
        if not cleaned:
            return
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE watchlist SET icon_url = ? WHERE goods_id = ?",
                    (cleaned, int(goods_id)),
                )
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

    # ------------------------------------------------------------------
    # Rental Price Records Management
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_rental_record(row: sqlite3.Row) -> RentalRecord:
        return RentalRecord(
            record_id=int(row["id"]),
            goods_id=int(row["goods_id"]),
            item_name_cn=str(row["item_name_cn"]),
            daily_rent=float(row["daily_rent"]),
            short_term_daily_rent=(
                float(row["short_term_daily_rent"])
                if row["short_term_daily_rent"] is not None
                else None
            ),
            long_term_daily_rent=(
                float(row["long_term_daily_rent"])
                if row["long_term_daily_rent"] is not None
                else None
            ),
            deposit=float(row["deposit"]),
            platform=str(row["platform"]),
            note=str(row["note"]),
            recorded_at=int(row["recorded_at"]),
            is_live=bool(row["is_live"]) if "is_live" in row.keys() else False,
            source_detail=str(row["source_detail"]) if "source_detail" in row.keys() else "",
        )

    def add_rental_record(self, record: RentalRecord) -> RentalRecord:
        """Persist a new RentalRecord and return a copy with its generated record_id."""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO rental_records (
                        goods_id, item_name_cn, daily_rent,
                        short_term_daily_rent, long_term_daily_rent,
                        deposit, platform, note, recorded_at,
                        is_live, source_detail
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(record.goods_id),
                        str(record.item_name_cn),
                        float(record.daily_rent),
                        float(record.short_term_daily_rent)
                        if record.short_term_daily_rent is not None
                        else None,
                        float(record.long_term_daily_rent)
                        if record.long_term_daily_rent is not None
                        else None,
                        float(record.deposit),
                        str(record.platform),
                        str(record.note),
                        int(record.recorded_at),
                        1 if record.is_live else 0,
                        str(record.source_detail),
                    ),
                )
                conn.commit()
                new_id = int(cur.lastrowid) if cur.lastrowid is not None else None
            finally:
                conn.close()
        return replace(record, record_id=new_id)

    def update_rental_record(self, record: RentalRecord) -> None:
        """Update an existing RentalRecord matched by record.record_id."""
        if record.record_id is None:
            raise ValueError("Cannot update RentalRecord without record_id")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE rental_records
                    SET goods_id = ?,
                        item_name_cn = ?,
                        daily_rent = ?,
                        short_term_daily_rent = ?,
                        long_term_daily_rent = ?,
                        deposit = ?,
                        platform = ?,
                        note = ?,
                        recorded_at = ?,
                        is_live = ?,
                        source_detail = ?
                    WHERE id = ?
                    """,
                    (
                        int(record.goods_id),
                        str(record.item_name_cn),
                        float(record.daily_rent),
                        float(record.short_term_daily_rent)
                        if record.short_term_daily_rent is not None
                        else None,
                        float(record.long_term_daily_rent)
                        if record.long_term_daily_rent is not None
                        else None,
                        float(record.deposit),
                        str(record.platform),
                        str(record.note),
                        int(record.recorded_at),
                        1 if record.is_live else 0,
                        str(record.source_detail),
                        int(record.record_id),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def delete_rental_record(self, record_id: int) -> None:
        """Delete a rental record by primary key id."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM rental_records WHERE id = ?", (int(record_id),))
                conn.commit()
            finally:
                conn.close()

    def get_rental_records(
        self,
        goods_id: int | None = None,
        limit: int = 200,
    ) -> list[RentalRecord]:
        """Return saved rental records ordered newest-first (`recorded_at DESC, id DESC`)."""
        with self._lock:
            conn = self._connect()
            try:
                if goods_id is not None:
                    rows = conn.execute(
                        """
                        SELECT id, goods_id, item_name_cn, daily_rent,
                               short_term_daily_rent, long_term_daily_rent,
                               deposit, platform, note, recorded_at,
                               is_live, source_detail
                        FROM rental_records
                        WHERE goods_id = ?
                        ORDER BY recorded_at DESC, id DESC
                        LIMIT ?
                        """,
                        (int(goods_id), max(1, int(limit))),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT id, goods_id, item_name_cn, daily_rent,
                               short_term_daily_rent, long_term_daily_rent,
                               deposit, platform, note, recorded_at,
                               is_live, source_detail
                        FROM rental_records
                        ORDER BY recorded_at DESC, id DESC
                        LIMIT ?
                        """,
                        (max(1, int(limit)),),
                    ).fetchall()
                return [self._row_to_rental_record(r) for r in rows]
            finally:
                conn.close()

    def get_latest_rental(self, goods_id: int) -> RentalRecord | None:
        """Return the most recent RentalRecord for `goods_id`, or None."""
        records = self.get_rental_records(goods_id=goods_id, limit=1)
        return records[0] if records else None

    def get_latest_rental_map(self) -> dict[int, RentalRecord]:
        """Return a mapping of `goods_id -> latest RentalRecord` across all recorded items."""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, goods_id, item_name_cn, daily_rent,
                           short_term_daily_rent, long_term_daily_rent,
                           deposit, platform, note, recorded_at,
                           is_live, source_detail
                    FROM rental_records
                    ORDER BY recorded_at DESC, id DESC
                    """
                ).fetchall()
            finally:
                conn.close()

        latest: dict[int, RentalRecord] = {}
        for r in rows:
            gid = int(r["goods_id"])
            if gid not in latest:
                latest[gid] = self._row_to_rental_record(r)
        return latest

    # ------------------------------------------------------------------
    # Purchased Positions Management
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_position_record(row: sqlite3.Row) -> PositionRecord:
        return PositionRecord(
            position_id=int(row["id"]),
            goods_id=int(row["goods_id"]),
            item_name_cn=str(row["item_name_cn"]),
            buy_price=float(row["buy_price"]),
            bought_at=int(row["bought_at"]),
            quantity=max(1, int(row["quantity"])),
            platform=str(row["platform"]),
            sell_fee_rate=float(row["sell_fee_rate"]),
            withdraw_fee_rate=float(row["withdraw_fee_rate"]),
            stop_loss_pct=float(row["stop_loss_pct"]),
            note=str(row["note"]),
        )

    def add_position(self, position: PositionRecord) -> PositionRecord:
        """Persist a new PositionRecord and return a copy with its generated position_id."""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO positions (
                        goods_id, item_name_cn, buy_price, bought_at,
                        quantity, platform, sell_fee_rate, withdraw_fee_rate,
                        stop_loss_pct, note
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(position.goods_id),
                        str(position.item_name_cn),
                        float(position.buy_price),
                        int(position.bought_at),
                        max(1, int(position.quantity)),
                        str(position.platform),
                        float(position.sell_fee_rate),
                        float(position.withdraw_fee_rate),
                        float(position.stop_loss_pct),
                        str(position.note),
                    ),
                )
                conn.commit()
                new_id = int(cur.lastrowid) if cur.lastrowid is not None else None
            finally:
                conn.close()
        return replace(position, position_id=new_id)

    def update_position(self, position: PositionRecord) -> None:
        """Update an existing PositionRecord matched by position.position_id."""
        if position.position_id is None:
            raise ValueError("Cannot update PositionRecord without position_id")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE positions
                    SET goods_id = ?,
                        item_name_cn = ?,
                        buy_price = ?,
                        bought_at = ?,
                        quantity = ?,
                        platform = ?,
                        sell_fee_rate = ?,
                        withdraw_fee_rate = ?,
                        stop_loss_pct = ?,
                        note = ?
                    WHERE id = ?
                    """,
                    (
                        int(position.goods_id),
                        str(position.item_name_cn),
                        float(position.buy_price),
                        int(position.bought_at),
                        max(1, int(position.quantity)),
                        str(position.platform),
                        float(position.sell_fee_rate),
                        float(position.withdraw_fee_rate),
                        float(position.stop_loss_pct),
                        str(position.note),
                        int(position.position_id),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def delete_position(self, position_id: int) -> None:
        """Delete a purchased position record by primary key id."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM positions WHERE id = ?", (int(position_id),))
                conn.commit()
            finally:
                conn.close()

    def get_positions(
        self,
        goods_id: int | None = None,
        limit: int = 200,
    ) -> list[PositionRecord]:
        """Return saved position records ordered newest-first (`bought_at DESC, id DESC`)."""
        with self._lock:
            conn = self._connect()
            try:
                if goods_id is not None:
                    rows = conn.execute(
                        """
                        SELECT id, goods_id, item_name_cn, buy_price, bought_at,
                               quantity, platform, sell_fee_rate, withdraw_fee_rate,
                               stop_loss_pct, note
                        FROM positions
                        WHERE goods_id = ?
                        ORDER BY bought_at DESC, id DESC
                        LIMIT ?
                        """,
                        (int(goods_id), max(1, int(limit))),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT id, goods_id, item_name_cn, buy_price, bought_at,
                               quantity, platform, sell_fee_rate, withdraw_fee_rate,
                               stop_loss_pct, note
                        FROM positions
                        ORDER BY bought_at DESC, id DESC
                        LIMIT ?
                        """,
                        (max(1, int(limit)),),
                    ).fetchall()
                return [self._row_to_position_record(r) for r in rows]
            finally:
                conn.close()

    def get_position_by_goods_id(self, goods_id: int) -> PositionRecord | None:
        """Return the most recent PositionRecord for `goods_id`, or None."""
        rows = self.get_positions(goods_id=goods_id, limit=1)
        return rows[0] if rows else None

    def get_active_position_map(self) -> dict[int, PositionRecord]:
        """Return a mapping of `goods_id -> latest PositionRecord` across all held items."""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, goods_id, item_name_cn, buy_price, bought_at,
                           quantity, platform, sell_fee_rate, withdraw_fee_rate,
                           stop_loss_pct, note
                    FROM positions
                    ORDER BY bought_at DESC, id DESC
                    """
                ).fetchall()
            finally:
                conn.close()

        active: dict[int, PositionRecord] = {}
        for r in rows:
            gid = int(r["goods_id"])
            if gid not in active:
                active[gid] = self._row_to_position_record(r)
        return active
