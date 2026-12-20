"""Unit tests for src/image_cache.py, catalog icon_urls, bundled WebP icons, and Storage theme/prefs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image
import requests

from src.image_cache import ImageCache
from src.storage import Storage
from src.vanilla_catalog import (
    VANILLA_KNIVES,
    get_bundled_icon_path,
    load_knife_catalog,
)


class _FakeIconResp:
    def __init__(self, content: bytes, status_code: int = 200, content_type: str = "image/webp") -> None:
        self.content = content
        self.status_code = status_code
        self.headers = {"Content-Type": content_type}


class _FakeIconSession:
    def __init__(self, handler: Any) -> None:
        self.headers: dict[str, str] = {}
        self.calls: list[str] = []
        self._handler = handler

    def get(self, url: str, timeout: float | None = None) -> _FakeIconResp:
        del timeout
        self.calls.append(url)
        return self._handler(url)


def test_catalog_icon_urls_and_bundled_vanilla_webp_icons() -> None:
    catalog = load_knife_catalog()
    assert len(catalog) >= 3427
    assert all(entry.icon_url.startswith("http") for entry in catalog)
    sample_info = catalog[0].to_item_info()
    assert sample_info.icon_url == catalog[0].icon_url

    for knife in VANILLA_KNIVES:
        icon_path = get_bundled_icon_path(knife.goods_id)
        assert icon_path is not None and icon_path.is_file()
        with Image.open(icon_path) as img:
            assert img.format == "WEBP"
            assert img.width > 0 and img.height > 0


def test_image_cache_bundled_disk_live_and_svg_fallback(tmp_path: Path) -> None:
    calls: list[str] = []
    valid_payload = b"RIFF" + b"0" * 150

    def handler(url: str) -> _FakeIconResp:
        calls.append(url)
        if "preferred-fail" in url:
            raise requests.ConnectionError("timeout")
        if "fallback-ok" in url:
            return _FakeIconResp(valid_payload, status_code=200, content_type="image/png")
        if "bad-html" in url:
            return _FakeIconResp(b"<html>not image</html>" * 20, status_code=200, content_type="text/html")
        return _FakeIconResp(b"", status_code=404, content_type="text/plain")

    cache = ImageCache(
        cache_dir=tmp_path / "img_cache",
        session=_FakeIconSession(handler),  # type: ignore[arg-type]
    )

    # 1. Bundled Vanilla icon hit (zero network calls)
    data, mime = cache.get_icon_bytes(42530, preferred_url="https://example.com/should-not-call")
    assert mime == "image/webp"
    assert len(data) > 100
    assert calls == []

    # 2. Live download fallback from preferred_url failure -> fallback_url + atomic disk save
    gid_custom = 999001
    d2, m2 = cache.get_icon_bytes(
        gid_custom,
        preferred_url="https://example.com/preferred-fail.webp",
        fallback_url="https://example.com/fallback-ok.png",
    )
    assert d2 == valid_payload
    assert m2 == "image/png"
    assert len(calls) == 2
    saved_file = tmp_path / "img_cache" / f"{gid_custom}.png"
    assert saved_file.is_file()
    assert not (tmp_path / "img_cache" / f"{gid_custom}.png.tmp").exists()

    # 3. Fresh ImageCache instance hits disk cache with zero HTTP calls
    calls.clear()
    cache2 = ImageCache(
        cache_dir=tmp_path / "img_cache",
        session=_FakeIconSession(handler),  # type: ignore[arg-type]
    )
    d3, m3 = cache2.get_icon_bytes(gid_custom, fallback_url="https://example.com/fallback-ok.png")
    assert d3 == valid_payload
    assert m3 == "image/png"
    assert calls == []

    # 4. Shared URL across different goods_ids downloads only once via URL-level cache
    calls.clear()
    d_share_1, m_share_1 = cache2.get_icon_bytes(
        999003, fallback_url="https://example.com/fallback-ok.png?shared=1"
    )
    d_share_2, m_share_2 = cache2.get_icon_bytes(
        999004, fallback_url="https://example.com/fallback-ok.png?shared=1"
    )
    assert d_share_1 == d_share_2 == valid_payload
    assert m_share_1 == m_share_2 == "image/png"
    assert len(calls) == 1

    # 5. Completely offline / invalid content falls back to SVG placeholder
    d4, m4 = cache2.get_icon_bytes(999002, preferred_url="https://example.com/bad-html")
    assert m4 == "image/svg+xml"
    assert b"<svg" in d4


def test_storage_theme_ui_prefs_and_watchlist_icon(tmp_storage: Storage) -> None:
    assert tmp_storage.get_theme() == "dark"
    tmp_storage.set_theme("light")
    assert tmp_storage.get_theme() == "light"
    tmp_storage.set_theme("invalid-theme")
    assert tmp_storage.get_theme() == "dark"

    prefs = tmp_storage.get_ui_prefs()
    assert prefs["horizon_days"] == 90
    assert prefs["sell_fee_rate"] == 0.015
    assert prefs["use_long_term_rent"] is True
    assert prefs["auto_refresh_sec"] == 60

    tmp_storage.save_ui_prefs({"horizon_days": 60, "sell_fee_rate": 0.02, "use_long_term_rent": False, "auto_refresh_sec": 30})
    updated = tmp_storage.get_ui_prefs()
    assert updated["horizon_days"] == 60
    assert updated["sell_fee_rate"] == 0.02
    assert updated["use_long_term_rent"] is False
    assert updated["auto_refresh_sec"] == 30

    tmp_storage.seed_watchlist_if_empty([VANILLA_KNIVES[0]])
    tmp_storage.update_watchlist_icon(42530, "https://market.fp.ps.netease.com/file/test.webp")
    wl = tmp_storage.get_watchlist()
    assert wl[0].icon_url == "https://market.fp.ps.netease.com/file/test.webp"
