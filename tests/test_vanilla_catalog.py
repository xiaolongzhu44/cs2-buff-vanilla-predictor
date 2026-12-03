"""Unit tests for src/vanilla_catalog.py and bundled China-region knife catalog."""

from __future__ import annotations

from src.vanilla_catalog import (
    VANILLA_KNIVES,
    find_knife_entry,
    get_all_knife_types,
    get_finishes_for_knife,
    get_knife_entry_by_id,
    get_vanilla_by_id,
    get_vanilla_knives,
    get_wears_for_knife_finish,
    is_vanilla_tag,
    load_knife_catalog,
    search_knife_catalog,
    search_vanilla_catalog,
)


def test_vanilla_knives_catalog_completeness() -> None:
    knives = get_vanilla_knives()
    assert len(knives) == 20
    assert len(VANILLA_KNIVES) == 20
    # Returns a fresh list copy
    knives.pop()
    assert len(get_vanilla_knives()) == 20

    ids = [item.goods_id for item in VANILLA_KNIVES]
    assert len(set(ids)) == 20
    assert all(gid > 0 for gid in ids)
    assert all(item.is_vanilla for item in VANILLA_KNIVES)
    assert all("★" in item.name_cn and "★" in item.name_en for item in VANILLA_KNIVES)


def test_get_vanilla_by_id() -> None:
    bfk = get_vanilla_by_id(42530)
    assert bfk is not None
    assert bfk.name_cn == "蝴蝶刀（★）"
    assert bfk.name_en == "★ Butterfly Knife"

    kara = get_vanilla_by_id(42961)
    assert kara is not None
    assert "Karambit" in kara.name_en

    assert get_vanilla_by_id(99999999) is None


def test_search_vanilla_catalog_queries_and_aliases() -> None:
    assert len(search_vanilla_catalog("")) == 20
    assert len(search_vanilla_catalog("无涂装")) == 20
    assert len(search_vanilla_catalog("vanilla")) == 20

    # Chinese name & alias
    bfk_hits = search_vanilla_catalog("蝴蝶刀")
    assert any(item.goods_id == 42530 for item in bfk_hits)

    bfk_alias = search_vanilla_catalog("无涂装 bfk")
    assert [item.goods_id for item in bfk_alias] == [42530]

    # English and ID
    assert [item.goods_id for item in search_vanilla_catalog("karambit")] == [42961]
    assert [item.goods_id for item in search_vanilla_catalog("43052")] == [43052]
    assert [item.goods_id for item in search_vanilla_catalog("牙签")] == [759509]

    # Non-vanilla item should not match
    assert search_vanilla_catalog("AWP Dragon Lore") == []


def test_is_vanilla_tag() -> None:
    # By BUFF exterior internal_name
    assert is_vanilla_tag(
        {
            "goods_info": {
                "info": {"tags": {"exterior": {"internal_name": "wearcategoryna", "localized_name": "无涂装"}}}
            }
        }
    )
    # By market_hash_name fallback
    assert is_vanilla_tag({"market_hash_name": "★ Karambit", "name": "爪子刀（★）"})
    assert is_vanilla_tag({"name": "蝴蝶刀（★）"})

    # Painted knives must NOT be treated as vanilla
    assert not is_vanilla_tag(
        {
            "name": "蝴蝶刀（★） | 渐变之色 (崭新出厂)",
            "market_hash_name": "★ Butterfly Knife | Fade (Factory New)",
            "goods_info": {
                "info": {"tags": {"exterior": {"internal_name": "wearcategory0", "localized_name": "崭新出厂"}}}
            },
        }
    )
    assert not is_vanilla_tag({"name": "AK-47 | 红线 (久经沙场)", "market_hash_name": "AK-47 | Redline (Field-Tested)"})
    assert not is_vanilla_tag(None)  # type: ignore[arg-type]


def test_complete_knife_catalog_and_zh_cn_translations() -> None:
    catalog = load_knife_catalog()
    assert len(catalog) >= 3400
    goods_ids = [e.goods_id for e in catalog]
    assert len(set(goods_ids)) == len(catalog)

    knife_types = get_all_knife_types()
    assert len(knife_types) == 20
    assert knife_types[0] == "蝴蝶刀"

    # Official China-region (zh-CN / BUFF) names must be used; no legacy mistranslations
    all_finishes = {e.finish_cn for e in catalog}
    expected_official = {
        "无涂装",
        "渐变大理石",
        "噩梦之夜",
        "夜色",
        "外表生锈",
        "都市伪装",
        "深红之网",
        "伽玛多普勒",
        "多普勒",
        "自动化",
        "自由之手",
        "澄澈之水",
        "致命紫罗兰",
        "大马士革钢",
        "蓝钢",
        "虎牙",
        "屠夫",
        "传说",
        "表面淬火",
        "渐变之色",
        "黑色层压板",
    }
    assert expected_official.issubset(all_finishes)
    for bad_name in ("大理石花纹", "表面生锈", "城市伪装"):
        assert bad_name not in all_finishes
        assert not any(bad_name in e.name_cn for e in catalog)

    # Cascading helpers
    bfk_finishes = get_finishes_for_knife("蝴蝶刀")
    assert bfk_finishes[0] == "无涂装"
    assert "渐变大理石" in bfk_finishes
    assert "渐变之色" in bfk_finishes

    wears = get_wears_for_knife_finish("蝴蝶刀", "渐变大理石", is_stattrak=False)
    assert len(wears) >= 2
    assert wears[0].wear_cn == "崭新出厂"

    entry = find_knife_entry("蝴蝶刀", "渐变大理石", "崭新出厂", is_stattrak=False)
    assert entry is not None
    assert entry.name_cn == "蝴蝶刀（★） | 渐变大理石 (崭新出厂)"
    assert get_knife_entry_by_id(entry.goods_id) == entry


def test_search_knife_catalog_official_and_informal_queries() -> None:
    hits = search_knife_catalog("蝴蝶刀 渐变大理石 崭新出厂", is_stattrak=False)
    assert hits
    assert hits[0].name_cn == "蝴蝶刀（★） | 渐变大理石 (崭新出厂)"

    # Informal query terms rewrite cleanly to official zh-CN names
    informal_hits = search_knife_catalog("蝴蝶 大理石花纹", is_stattrak=False)
    assert any("渐变大理石" in item.name_cn for item in informal_hits)

    rust_hits = search_knife_catalog("刺刀 表面生锈", is_stattrak=False)
    assert any("外表生锈" in item.name_cn for item in rust_hits)

    urban_hits = search_knife_catalog("蝴蝶 城市伪装", is_stattrak=False)
    assert any("都市伪装" in item.name_cn for item in urban_hits)
