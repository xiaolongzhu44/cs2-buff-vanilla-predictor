"""Thread-safe CS2 item icon cache with pre-bundled Vanilla WebP icons, URL+ID disk cache, and SVG fallback."""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import sys
import threading
from typing import Iterable

import requests

from src.storage import get_default_data_dir

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "image/webp,image/png,image/jpeg,image/*;q=0.8,*/*;q=0.5",
}

# Theme-neutral translucent silhouette SVG used only when offline & uncached.
_SVG_PLACEHOLDER: bytes = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 90" fill="none">'
    '<rect width="120" height="90" rx="12" fill="rgba(148,163,184,0.08)"/>'
    '<path d="M24 64 L54 44 L88 22 C93 19 98 21 96 27 C91 39 77 50 61 56 L50 54 L32 68 '
    'C29 70 25 69 24 66 Z" fill="rgba(148,163,184,0.34)" '
    'stroke="rgba(148,163,184,0.55)" stroke-width="2" stroke-linejoin="round"/>'
    "</svg>"
).encode("utf-8")


def _resolve_bundled_icons_dir() -> Path | None:
    """Locate pre-bundled Vanilla WebP icons across source tree and PyInstaller _MEIPASS."""
    candidates = [Path(__file__).resolve().parent / "data" / "icons"]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "src" / "data" / "icons")
        candidates.append(Path(meipass) / "data" / "icons")
    for path in candidates:
        if path.is_dir():
            return path
    return None


def _ext_and_mime_from_content_type(content_type: str, url: str) -> tuple[str, str]:
    ct = content_type.split(";")[0].strip().lower()
    if ct == "image/webp" or url.lower().endswith(".webp"):
        return ".webp", "image/webp"
    if ct == "image/png" or url.lower().endswith(".png"):
        return ".png", "image/png"
    if ct in ("image/jpeg", "image/jpg") or url.lower().endswith((".jpg", ".jpeg")):
        return ".jpg", "image/jpeg"
    if ct.startswith("image/"):
        return ".img", ct
    return ".png", "image/png"


def _url_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]


class ImageCache:
    """Thread-safe icon loader: bundled WebP -> ID/URL disk+LRU cache -> single-flight CDN -> SVG."""

    def __init__(
        self,
        cache_dir: str | Path | None = None,
        session: requests.Session | None = None,
        max_memory_items: int = 256,
        timeout_sec: float = 8.0,
    ) -> None:
        self.cache_dir = (
            Path(cache_dir)
            if cache_dir is not None
            else get_default_data_dir() / "image_cache"
        )
        self.url_cache_dir = self.cache_dir / "by_url"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.url_cache_dir.mkdir(parents=True, exist_ok=True)

        self.session = session or requests.Session()
        self.session.headers.update(_DEFAULT_HEADERS)
        self.max_memory_items = max(16, int(max_memory_items))
        self.timeout_sec = float(timeout_sec)

        self._mem_lock = threading.Lock()
        self._mem_cache: OrderedDict[int, tuple[bytes, str]] = OrderedDict()
        self._url_mem_cache: OrderedDict[str, tuple[bytes, str, str]] = OrderedDict()
        self._inflight_guard = threading.Lock()
        self._item_locks: dict[int, threading.Lock] = {}
        self._url_locks: dict[str, threading.Lock] = {}

    def _get_item_lock(self, goods_id: int) -> threading.Lock:
        with self._inflight_guard:
            lock = self._item_locks.get(goods_id)
            if lock is None:
                lock = threading.Lock()
                self._item_locks[goods_id] = lock
            return lock

    def _get_url_lock(self, url: str) -> threading.Lock:
        with self._inflight_guard:
            lock = self._url_locks.get(url)
            if lock is None:
                lock = threading.Lock()
                self._url_locks[url] = lock
            return lock

    def _mem_get(self, goods_id: int) -> tuple[bytes, str] | None:
        with self._mem_lock:
            hit = self._mem_cache.get(goods_id)
            if hit is not None:
                self._mem_cache.move_to_end(goods_id)
            return hit

    def _mem_put(self, goods_id: int, data: bytes, mime: str) -> None:
        with self._mem_lock:
            self._mem_cache[goods_id] = (data, mime)
            self._mem_cache.move_to_end(goods_id)
            while len(self._mem_cache) > self.max_memory_items:
                self._mem_cache.popitem(last=False)

    def _url_mem_get(self, url: str) -> tuple[bytes, str, str] | None:
        with self._mem_lock:
            hit = self._url_mem_cache.get(url)
            if hit is not None:
                self._url_mem_cache.move_to_end(url)
            return hit

    def _url_mem_put(self, url: str, data: bytes, ext: str, mime: str) -> None:
        with self._mem_lock:
            self._url_mem_cache[url] = (data, ext, mime)
            self._url_mem_cache.move_to_end(url)
            while len(self._url_mem_cache) > self.max_memory_items:
                self._url_mem_cache.popitem(last=False)

    @staticmethod
    def _atomic_write(target: Path, data: bytes) -> None:
        tmp_target = target.with_name(target.name + ".tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp_target.write_bytes(data)
            os.replace(tmp_target, target)
        except OSError:
            try:
                if tmp_target.exists():
                    tmp_target.unlink()
            except OSError:
                pass

    def _read_disk_cache(self, goods_id: int) -> tuple[bytes, str] | None:
        for ext, mime in ((".webp", "image/webp"), (".png", "image/png"), (".jpg", "image/jpeg")):
            candidate = self.cache_dir / f"{goods_id}{ext}"
            if candidate.is_file():
                try:
                    data = candidate.read_bytes()
                    if len(data) > 100:
                        return data, mime
                except OSError:
                    continue
        return None

    def _read_url_disk_cache(self, url: str) -> tuple[bytes, str, str] | None:
        key = _url_hash(url)
        for ext, mime in ((".webp", "image/webp"), (".png", "image/png"), (".jpg", "image/jpeg")):
            candidate = self.url_cache_dir / f"{key}{ext}"
            if candidate.is_file():
                try:
                    data = candidate.read_bytes()
                    if len(data) > 100:
                        return data, ext, mime
                except OSError:
                    continue
        return None

    def _read_bundled_icon(self, goods_id: int) -> tuple[bytes, str] | None:
        icons_dir = _resolve_bundled_icons_dir()
        if icons_dir is None:
            return None
        for ext, mime in ((".webp", "image/webp"), (".png", "image/png")):
            candidate = icons_dir / f"{goods_id}{ext}"
            if candidate.is_file():
                try:
                    data = candidate.read_bytes()
                    if len(data) > 100:
                        return data, mime
                except OSError:
                    continue
        return None

    def _fetch_url_cached(self, url: str) -> tuple[bytes, str, str] | None:
        """Fetch an icon URL once across all variants sharing it, caching by URL hash."""
        mem_hit = self._url_mem_get(url)
        if mem_hit is not None:
            return mem_hit

        disk_hit = self._read_url_disk_cache(url)
        if disk_hit is not None:
            self._url_mem_put(url, disk_hit[0], disk_hit[1], disk_hit[2])
            return disk_hit

        url_lock = self._get_url_lock(url)
        with url_lock:
            mem_hit = self._url_mem_get(url)
            if mem_hit is not None:
                return mem_hit
            disk_hit = self._read_url_disk_cache(url)
            if disk_hit is not None:
                self._url_mem_put(url, disk_hit[0], disk_hit[1], disk_hit[2])
                return disk_hit

            try:
                resp = self.session.get(url, timeout=self.timeout_sec)
            except requests.RequestException:
                return None
            if resp.status_code != 200:
                return None
            raw_ct = str(resp.headers.get("Content-Type", "")).lower()
            if raw_ct and not raw_ct.startswith("image/"):
                return None
            data = resp.content
            if not data or len(data) <= 100:
                return None

            ext, mime = _ext_and_mime_from_content_type(raw_ct, url)
            self._atomic_write(self.url_cache_dir / f"{_url_hash(url)}{ext}", data)
            self._url_mem_put(url, data, ext, mime)
            return data, ext, mime

    def get_icon_bytes(
        self,
        goods_id: int,
        preferred_url: str = "",
        fallback_url: str = "",
    ) -> tuple[bytes, str]:
        """Return `(image_bytes, content_type)` for `goods_id`, never raising on network failure."""
        gid = int(goods_id)

        # 1. Pre-bundled Vanilla icons (zero network, instantaneous)
        bundled = self._read_bundled_icon(gid)
        if bundled is not None:
            return bundled

        # 2. In-memory LRU by goods_id
        mem_hit = self._mem_get(gid)
        if mem_hit is not None:
            return mem_hit

        # 3. Persistent disk cache by goods_id
        disk_hit = self._read_disk_cache(gid)
        if disk_hit is not None:
            self._mem_put(gid, disk_hit[0], disk_hit[1])
            return disk_hit

        # 4. Single-flight URL cache / download (preferred BUFF WebP -> fallback Steam CDN)
        urls: list[str] = []
        for candidate in (preferred_url.strip(), fallback_url.strip()):
            if candidate and candidate not in urls:
                urls.append(candidate)

        if not urls:
            return _SVG_PLACEHOLDER, "image/svg+xml"

        item_lock = self._get_item_lock(gid)
        with item_lock:
            mem_hit = self._mem_get(gid)
            if mem_hit is not None:
                return mem_hit
            disk_hit = self._read_disk_cache(gid)
            if disk_hit is not None:
                self._mem_put(gid, disk_hit[0], disk_hit[1])
                return disk_hit

            for url in urls:
                fetched = self._fetch_url_cached(url)
                if fetched is None:
                    continue
                data, ext, mime = fetched
                self._atomic_write(self.cache_dir / f"{gid}{ext}", data)
                self._mem_put(gid, data, mime)
                return data, mime

        return _SVG_PLACEHOLDER, "image/svg+xml"

    def prefetch_icons(
        self,
        items: Iterable[tuple[int, str, str]],
        max_workers: int = 4,
    ) -> None:
        """Warm the disk/memory icon cache concurrently for `(goods_id, preferred_url, fallback_url)` tuples."""
        targets = list(items)
        if not targets:
            return
        workers = max(1, min(8, int(max_workers)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(self.get_icon_bytes, gid, pref, fb)
                for gid, pref, fb in targets
            ]
            for fut in futures:
                try:
                    fut.result()
                except Exception:
                    pass
