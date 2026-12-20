"""Verified CS2 Vanilla (无涂装) and complete China-region (zh-CN / BUFF) knife catalog."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import sys
from typing import Any

from src.models import ItemInfo

# All 20 CS2 Vanilla (无涂装) ★ knives verified against NetEase BUFF API.
VANILLA_KNIVES: tuple[ItemInfo, ...] = (
    ItemInfo(42530, "蝴蝶刀（★）", "★ Butterfly Knife", "匕首", True),
    ItemInfo(42961, "爪子刀（★）", "★ Karambit", "匕首", True),
    ItemInfo(43052, "M9 刺刀（★）", "★ M9 Bayonet", "匕首", True),
    ItemInfo(759326, "锯齿爪刀（★）", "★ Talon Knife", "匕首", True),
    ItemInfo(42349, "刺刀（★）", "★ Bayonet", "匕首", True),
    ItemInfo(775988, "骷髅匕首（★）", "★ Skeleton Knife", "匕首", True),
    ItemInfo(759509, "短剑（★）", "★ Stiletto Knife", "匕首", True),
    ItemInfo(773696, "海豹短刀（★）", "★ Classic Knife", "匕首", True),
    ItemInfo(42682, "折叠刀（★）", "★ Flip Knife", "匕首", True),
    ItemInfo(776583, "流浪者匕首（★）", "★ Nomad Knife", "匕首", True),
    ItemInfo(42891, "猎杀者匕首（★）", "★ Huntsman Knife", "匕首", True),
    ItemInfo(44002, "弯刀（★）", "★ Falchion Knife", "匕首", True),
    ItemInfo(956645, "廓尔喀刀（★）", "★ Kukri Knife", "匕首", True),
    ItemInfo(42461, "鲍伊猎刀（★）", "★ Bowie Knife", "匕首", True),
    ItemInfo(759460, "熊刀（★）", "★ Ursus Knife", "匕首", True),
    ItemInfo(43162, "暗影双匕（★）", "★ Shadow Daggers", "匕首", True),
    ItemInfo(42779, "穿肠刀（★）", "★ Gut Knife", "匕首", True),
    ItemInfo(776671, "系绳匕首（★）", "★ Paracord Knife", "匕首", True),
    ItemInfo(776261, "求生匕首（★）", "★ Survival Knife", "匕首", True),
    ItemInfo(759383, "折刀（★）", "★ Navaja Knife", "匕首", True),
)

_VANILLA_BY_ID: dict[int, ItemInfo] = {item.goods_id: item for item in VANILLA_KNIVES}

# Ordered list of knife base names matching VANILLA_KNIVES popularity order.
_KNIFE_CN_ORDER: tuple[str, ...] = (
    "蝴蝶刀",
    "爪子刀",
    "M9 刺刀",
    "锯齿爪刀",
    "刺刀",
    "骷髅匕首",
    "短剑",
    "海豹短刀",
    "折叠刀",
    "流浪者匕首",
    "猎杀者匕首",
    "弯刀",
    "廓尔喀刀",
    "鲍伊猎刀",
    "熊刀",
    "暗影双匕",
    "穿肠刀",
    "系绳匕首",
    "求生匕首",
    "折刀",
)

_WEAR_ORDER: dict[str, int] = {
    "无涂装": 0,
    "崭新出厂": 1,
    "略有磨损": 2,
    "久经沙场": 3,
    "破损不堪": 4,
    "战痕累累": 5,
}

# Common Chinese & English shorthand aliases for knife types.
_ALIASES: dict[int, tuple[str, ...]] = {
    42530: ("蝴蝶", "蝴蝶刀", "butterfly", "bfk", "无涂装蝴蝶"),
    42961: ("爪子", "爪子刀", "karambit", "kara", "无涂装爪子"),
    43052: ("m9", "m9刺刀", "m9 bayonet", "大刺"),
    759326: ("锯齿", "锯齿爪", "talon", "小爪"),
    42349: ("刺刀", "bayonet", "普通刺刀"),
    775988: ("骷髅", "骷髅匕首", "skeleton"),
    759509: ("短剑", "stiletto", "牙签"),
    773696: ("海豹", "海豹短刀", "classic", "cs1.6"),
    42682: ("折叠", "折叠刀", "flip"),
    776583: ("流浪者", "流浪", "nomad"),
    42891: ("猎杀", "猎杀者", "huntsman"),
    44002: ("弯刀", "falchion"),
    956645: ("廓尔喀", "尼泊尔", "kukri"),
    42461: ("鲍伊", "bowie"),
    759460: ("熊刀", "ursus"),
    43162: ("暗影双匕", "双匕", "shadow daggers", "buttplugs"),
    42779: ("穿肠", "穿肠刀", "gut"),
    776671: ("系绳", "系绳匕首", "paracord"),
    776261: ("求生", "求生匕首", "survival"),
    759383: ("折刀", "navaja", "指甲刀"),
}

_KNIFE_TYPE_ALIASES: dict[str, tuple[str, ...]] = {
    "蝴蝶刀": ("蝴蝶", "butterfly", "bfk"),
    "爪子刀": ("爪子", "karambit", "kara"),
    "M9 刺刀": ("m9", "m9刺刀", "大刺"),
    "锯齿爪刀": ("锯齿", "锯齿爪", "talon", "小爪"),
    "刺刀": ("刺刀", "bayonet"),
    "骷髅匕首": ("骷髅", "skeleton"),
    "短剑": ("短剑", "stiletto", "牙签"),
    "海豹短刀": ("海豹", "classic"),
    "折叠刀": ("折叠", "flip"),
    "流浪者匕首": ("流浪", "nomad"),
    "猎杀者匕首": ("猎杀", "huntsman"),
    "弯刀": ("弯刀", "falchion"),
    "廓尔喀刀": ("廓尔喀", "尼泊尔", "kukri"),
    "鲍伊猎刀": ("鲍伊", "bowie"),
    "熊刀": ("熊刀", "ursus"),
    "暗影双匕": ("双匕", "shadow daggers"),
    "穿肠刀": ("穿肠", "gut"),
    "系绳匕首": ("系绳", "paracord"),
    "求生匕首": ("求生", "survival"),
    "折刀": ("折刀", "navaja", "指甲刀"),
}

# Normalize informal Chinese search terms to official China-region (zh-CN / BUFF) names.
_INFORMAL_QUERY_REWRITES: dict[str, str] = {
    "大理石花纹": "渐变大理石",
    "大理石": "渐变大理石",
    "表面生锈": "外表生锈",
    "生锈": "外表生锈",
    "城市伪装": "都市伪装",
    "暗金": "stattrak",
    "崭新": "崭新出厂",
    "略磨": "略有磨损",
    "久经": "久经沙场",
    "破损": "破损不堪",
    "战痕": "战痕累累",
    "红网": "深红之网",
    "淬火": "表面淬火",
    "紫罗兰": "致命紫罗兰",
    "大马士革": "大马士革钢",
    "层压板": "黑色层压板",
    "黑层压": "黑色层压板",
    "伽马": "伽玛多普勒",
    "m9刺刀": "m9 刺刀",
}


@dataclass(frozen=True)
class KnifeEntry:
    """One verified CS2 knife SKU in the bundled China-region (zh-CN / BUFF) catalog."""

    goods_id: int
    knife_cn: str
    knife_en: str
    finish_cn: str
    finish_en: str
    wear_cn: str
    wear_en: str
    is_stattrak: bool
    is_vanilla: bool
    name_cn: str
    market_hash_name: str
    icon_url: str = ""

    def to_item_info(self) -> ItemInfo:
        """Convert this catalog record to an ItemInfo instance."""
        return ItemInfo(
            goods_id=self.goods_id,
            name_cn=self.name_cn,
            name_en=self.market_hash_name,
            category="匕首",
            is_vanilla=self.is_vanilla and not self.is_stattrak,
            icon_url=self.icon_url,
        )


def _resolve_knives_data_path() -> Path | None:
    candidates = [
        Path(__file__).resolve().parent / "data" / "knives_cn.json",
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "src" / "data" / "knives_cn.json")
        candidates.append(Path(meipass) / "data" / "knives_cn.json")
    for p in candidates:
        if p.exists():
            return p
    return None


def get_bundled_icon_path(goods_id: int) -> Path | None:
    """Return path to a pre-bundled Vanilla WebP icon if present (source or PyInstaller)."""
    gid = int(goods_id)
    candidates = [Path(__file__).resolve().parent / "data" / "icons" / f"{gid}.webp"]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "src" / "data" / "icons" / f"{gid}.webp")
        candidates.append(Path(meipass) / "data" / "icons" / f"{gid}.webp")
    for p in candidates:
        if p.is_file():
            return p
    return None


@lru_cache(maxsize=1)
def load_knife_catalog() -> tuple[KnifeEntry, ...]:
    """Load the bundled complete CS2 knife & finish catalog (official zh-CN / BUFF names)."""
    path = _resolve_knives_data_path()
    if path is None:
        return tuple(
            KnifeEntry(
                goods_id=item.goods_id,
                knife_cn=item.name_cn.replace("（★）", ""),
                knife_en=item.name_en.replace("★ ", ""),
                finish_cn="无涂装",
                finish_en="Vanilla",
                wear_cn="无涂装",
                wear_en="Vanilla",
                is_stattrak=False,
                is_vanilla=True,
                name_cn=item.name_cn,
                market_hash_name=item.name_en,
                icon_url=item.icon_url,
            )
            for item in VANILLA_KNIVES
        )

    raw = json.loads(path.read_text(encoding="utf-8"))
    entries = [
        KnifeEntry(
            goods_id=int(row["goods_id"]),
            knife_cn=str(row["knife_cn"]),
            knife_en=str(row["knife_en"]),
            finish_cn=str(row["finish_cn"]),
            finish_en=str(row["finish_en"]),
            wear_cn=str(row["wear_cn"]),
            wear_en=str(row["wear_en"]),
            is_stattrak=bool(row["is_stattrak"]),
            is_vanilla=bool(row["is_vanilla"]),
            name_cn=str(row["name_cn"]),
            market_hash_name=str(row["market_hash_name"]),
            icon_url=str(row.get("icon_url") or ""),
        )
        for row in raw
    ]
    return tuple(entries)


@lru_cache(maxsize=1)
def _knife_entry_index() -> dict[int, KnifeEntry]:
    return {entry.goods_id: entry for entry in load_knife_catalog()}


def get_knife_entry_by_id(goods_id: int) -> KnifeEntry | None:
    """Look up any knife SKU (Vanilla or painted) by BUFF goods_id."""
    return _knife_entry_index().get(int(goods_id))


def get_all_knife_types() -> list[str]:
    """Return all 20 CS2 knife base names in official China-region Chinese."""
    present = {entry.knife_cn for entry in load_knife_catalog()}
    ordered = [name for name in _KNIFE_CN_ORDER if name in present]
    extras = sorted(present - set(ordered))
    return ordered + extras


def get_finishes_for_knife(knife_cn: str) -> list[str]:
    """Return all official zh-CN finish names available for `knife_cn`, with 无涂装 first."""
    finishes = {entry.finish_cn for entry in load_knife_catalog() if entry.knife_cn == knife_cn}
    ordered: list[str] = []
    if "无涂装" in finishes:
        ordered.append("无涂装")
        finishes.remove("无涂装")
    ordered.extend(sorted(finishes))
    return ordered


def get_wears_for_knife_finish(
    knife_cn: str,
    finish_cn: str,
    is_stattrak: bool | None = None,
) -> list[KnifeEntry]:
    """Return all wear/StatTrak variants for `(knife_cn, finish_cn)` in standard wear order."""
    matches = [
        entry
        for entry in load_knife_catalog()
        if entry.knife_cn == knife_cn
        and entry.finish_cn == finish_cn
        and (is_stattrak is None or entry.is_stattrak == is_stattrak)
    ]
    matches.sort(key=lambda e: (1 if e.is_stattrak else 0, _WEAR_ORDER.get(e.wear_cn, 99), e.goods_id))
    return matches


def find_knife_entry(
    knife_cn: str,
    finish_cn: str,
    wear_cn: str,
    is_stattrak: bool = False,
) -> KnifeEntry | None:
    """Find a specific knife SKU by `(knife_cn, finish_cn, wear_cn, is_stattrak)`."""
    for entry in load_knife_catalog():
        if (
            entry.knife_cn == knife_cn
            and entry.finish_cn == finish_cn
            and entry.wear_cn == wear_cn
            and entry.is_stattrak == is_stattrak
        ):
            return entry
    return None


def _normalize_knife_query(query: str) -> list[str]:
    q = query.strip().lower()
    for src, dst in _INFORMAL_QUERY_REWRITES.items():
        if src in q and dst not in q:
            q = q.replace(src, f" {dst} ")
    q = q.replace("|", " ").replace("（", " ").replace("）", " ").replace("(", " ").replace(")", " ")
    return [tok for tok in q.split() if tok]


def search_knife_catalog(
    query: str,
    limit: int = 50,
    knife_cn: str | None = None,
    finish_cn: str | None = None,
    wear_cn: str | None = None,
    is_stattrak: bool | None = None,
) -> list[ItemInfo]:
    """Search the complete bundled CS2 knife catalog in official zh-CN/EN without network calls."""
    entries = load_knife_catalog()
    tokens = _normalize_knife_query(query) if query.strip() else []

    scored: list[tuple[tuple[int, int, int, int], ItemInfo]] = []
    for entry in entries:
        if knife_cn and entry.knife_cn != knife_cn:
            continue
        if finish_cn and entry.finish_cn != finish_cn:
            continue
        if wear_cn and entry.wear_cn != wear_cn:
            continue
        if is_stattrak is not None and entry.is_stattrak != is_stattrak:
            continue

        if tokens:
            aliases = _KNIFE_TYPE_ALIASES.get(entry.knife_cn, ())
            haystack = " ".join(
                [
                    str(entry.goods_id),
                    entry.name_cn.lower(),
                    entry.market_hash_name.lower(),
                    entry.knife_cn.lower(),
                    entry.knife_en.lower(),
                    entry.finish_cn.lower(),
                    entry.finish_en.lower(),
                    entry.wear_cn.lower(),
                    entry.wear_en.lower(),
                    "stattrak" if entry.is_stattrak else "",
                    *aliases,
                ]
            )
            if not all(tok in haystack for tok in tokens):
                continue

        # Sort priority: non-StatTrak first, Vanilla first, standard wear order, knife order
        knife_rank = _KNIFE_CN_ORDER.index(entry.knife_cn) if entry.knife_cn in _KNIFE_CN_ORDER else 99
        key = (
            1 if entry.is_stattrak else 0,
            0 if entry.is_vanilla else 1,
            _WEAR_ORDER.get(entry.wear_cn, 99),
            knife_rank,
        )
        scored.append((key, entry.to_item_info()))

    scored.sort(key=lambda pair: (pair[0], pair[1].goods_id))
    return [item for _, item in scored[: max(1, limit)]]


def get_vanilla_knives() -> list[ItemInfo]:
    """Return a list of all 20 CS2 Vanilla (★) knives."""
    return list(VANILLA_KNIVES)


def get_vanilla_by_id(goods_id: int) -> ItemInfo | None:
    """Look up a known Vanilla knife by BUFF goods_id."""
    return _VANILLA_BY_ID.get(int(goods_id))


def search_vanilla_catalog(query: str) -> list[ItemInfo]:
    """Search the built-in Vanilla knife catalog by ID, Chinese/English name, or alias."""
    q = query.strip().lower()
    if not q:
        return get_vanilla_knives()

    # Strip common generic terms so "无涂装 蝴蝶" matches "蝴蝶刀（★）"
    tokens = [t for t in q.replace("无涂装", "").replace("vanilla", "").split() if t]
    if not tokens:
        return get_vanilla_knives()

    matches: list[ItemInfo] = []
    for item in VANILLA_KNIVES:
        aliases = _ALIASES.get(item.goods_id, ())
        haystack = " ".join(
            [str(item.goods_id), item.name_cn.lower(), item.name_en.lower(), *aliases]
        )
        if all(tok in haystack for tok in tokens):
            matches.append(item)
    return matches


def is_vanilla_tag(goods_data: dict[str, Any]) -> bool:
    """Return True if a BUFF goods payload represents a Vanilla (无涂装) item."""
    if not isinstance(goods_data, dict):
        return False
    goods_info = goods_data.get("goods_info") or {}
    info = goods_info.get("info") or {}
    tags = info.get("tags") or {}
    exterior = tags.get("exterior") or {}
    ext_internal = str(exterior.get("internal_name", "")).lower()
    ext_local = str(exterior.get("localized_name", ""))
    if ext_internal == "wearcategoryna" or ext_local == "无涂装":
        return True

    market_hash_name = str(goods_data.get("market_hash_name", ""))
    name_cn = str(goods_data.get("name", ""))
    if "★" in market_hash_name and "|" not in market_hash_name:
        return True
    if "（★）" in name_cn and "|" not in name_cn:
        return True
    return False
