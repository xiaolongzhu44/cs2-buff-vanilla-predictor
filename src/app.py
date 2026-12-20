"""Main Tkinter desktop GUI for CS2 BUFF Vanilla Series Monitor & 3-Month Floor Forecast."""

from __future__ import annotations

import csv
import ctypes
from datetime import datetime
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser
from typing import Any

from src.buff_client import BuffClient
from src.charts import ForecastChartPanel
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
from src.rental_analyzer import (
    analyze_rent_vs_buy,
    compare_horizons,
    select_effective_daily_rent,
)
from src.rental_client import RentalClient
from src.storage import Storage
from src.vanilla_catalog import (
    get_all_knife_types,
    get_finishes_for_knife,
    get_vanilla_knives,
    load_knife_catalog,
    search_knife_catalog,
)

APP_TITLE = "CS2 BUFF 无涂装饰品实时监控与3个月底价预估"
APP_SUBTITLE = "CS2 ★ 无涂装系列 & 全刀具涂装实时监控 · 网易BUFF / 备用实盘源 · 90天蒙特卡洛底价预测"

# Dark financial terminal color palette
BG_ROOT = "#0d1117"
BG_SURFACE = "#161b22"
BG_ELEVATED = "#21262d"
BG_HOVER = "#30363d"
BORDER = "#30363d"
TEXT_PRIMARY = "#e6edf3"
TEXT_SECONDARY = "#8b949e"
ACCENT_BLUE = "#58a6ff"
ACCENT_GREEN = "#3fb950"
ACCENT_RED = "#f85149"
ACCENT_AMBER = "#d29922"
ACCENT_PURPLE = "#d2a8ff"

UI_FONT = ("Microsoft YaHei UI", 9)
UI_FONT_BOLD = ("Microsoft YaHei UI", 9, "bold")
TITLE_FONT = ("Microsoft YaHei UI", 13, "bold")
KPI_VALUE_FONT = ("Microsoft YaHei UI", 11, "bold")

WEAR_FILTER_OPTIONS = (
    "全部磨损",
    "无涂装",
    "崭新出厂",
    "略有磨损",
    "久经沙场",
    "破损不堪",
    "战痕累累",
)


def _enable_windows_dpi_awareness() -> None:
    """Enable crisp high-DPI rendering on Windows if supported."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _fmt_cny(val: float | None) -> str:
    if val is None or val <= 0:
        return "--"
    return f"¥{val:,.2f}" if val < 100 else f"¥{val:,.1f}"


def _fmt_time(ts: int) -> str:
    if ts <= 0:
        return "--"
    dt = datetime.fromtimestamp(ts)
    if dt.date() == datetime.now().date():
        return dt.strftime("%H:%M:%S")
    return dt.strftime("%m-%d %H:%M")


def _describe_price_source(snapshot: MarketSnapshot) -> str:
    if not snapshot.is_live or snapshot.price_source == "sqlite_cache":
        return "本地缓存 (非实时)"
    if snapshot.price_source == "buff_live":
        return "网易BUFF实时"
    if snapshot.price_source == "waxpeer_live":
        return "Waxpeer备用实盘(实时折算)"
    return snapshot.price_source


class CookieSettingsDialog(tk.Toplevel):
    """Modal dialog for configuring optional NetEase BUFF Cookie."""

    def __init__(self, parent: tk.Misc, current_cookie: str) -> None:
        super().__init__(parent)
        self.title("BUFF Cookie 设置（可选）")
        self.configure(bg=BG_SURFACE)
        self.resizable(True, False)
        self.transient(parent)
        self.grab_set()
        self.result_cookie: str | None = None

        self.geometry("620x330")
        container = ttk.Frame(self, style="Surface.TFrame", padding=16)
        container.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            container,
            text="NetEase BUFF 登录 Cookie 设置（可选）",
            style="SectionTitle.TLabel",
        ).pack(anchor="w")

        desc = (
            "说明：\n"
            "• 不填写 Cookie 也可正常使用公开盘口模式：实时获取最低在售、最高求购、在售/求购量及Steam参考价，"
            "当 BUFF 匿名接口触发限流时会自动切换 Waxpeer 备用实盘源保持价格实时联网。\n"
            "• 若您希望获取 BUFF 官方 90 天历史 K 线及近期成交记录（以提升预测置信度），"
            "可从浏览器登录 buff.163.com 后复制请求头中的 Cookie 粘贴到下方。"
        )
        ttk.Label(
            container,
            text=desc,
            style="Muted.TLabel",
            wraplength=580,
            justify="left",
        ).pack(anchor="w", pady=(6, 10))

        self.text = tk.Text(
            container,
            height=5,
            wrap="word",
            bg=BG_ROOT,
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT_BLUE,
            font=("Consolas", 9),
            padx=8,
            pady=6,
        )
        self.text.pack(fill=tk.BOTH, expand=True)
        if current_cookie:
            self.text.insert("1.0", current_cookie)

        btn_row = ttk.Frame(container, style="Surface.TFrame")
        btn_row.pack(fill=tk.X, pady=(12, 0))

        ttk.Button(btn_row, text="清空 Cookie", command=self._on_clear).pack(side=tk.LEFT)
        ttk.Button(btn_row, text="取消", command=self.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(
            btn_row,
            text="保存并应用",
            style="Accent.TButton",
            command=self._on_save,
        ).pack(side=tk.RIGHT)

        self.bind("<Escape>", lambda _e: self.destroy())
        self.wait_visibility()
        self.focus_set()

    def _on_clear(self) -> None:
        self.text.delete("1.0", tk.END)

    def _on_save(self) -> None:
        self.result_cookie = self.text.get("1.0", tk.END).strip()
        self.destroy()


class SearchResultsDialog(tk.Toplevel):
    """Modal picker when BUFF/catalog search returns multiple candidate items."""

    def __init__(self, parent: tk.Misc, query: str, items: list[ItemInfo]) -> None:
        super().__init__(parent)
        self.title(f"搜索结果：{query}")
        self.configure(bg=BG_SURFACE)
        self.geometry("820x460")
        self.transient(parent)
        self.grab_set()
        self.selected_items: list[ItemInfo] = []
        self._items = items

        container = ttk.Frame(self, style="Surface.TFrame", padding=14)
        container.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            container,
            text=f"找到 {len(items)} 个匹配饰品（官方国服/BUFF中文名，可多选或双击直接添加）",
            style="SectionTitle.TLabel",
        ).pack(anchor="w", pady=(0, 8))

        cols = ("goods_id", "name_cn", "name_en", "category", "vanilla")
        self.tree = ttk.Treeview(container, columns=cols, show="headings", selectmode="extended")
        self.tree.heading("goods_id", text="Goods ID")
        self.tree.heading("name_cn", text="官方中文名称")
        self.tree.heading("name_en", text="英文 Market Hash Name")
        self.tree.heading("category", text="类别")
        self.tree.heading("vanilla", text="系列")

        self.tree.column("goods_id", width=80, anchor="center")
        self.tree.column("name_cn", width=260, anchor="w")
        self.tree.column("name_en", width=280, anchor="w")
        self.tree.column("category", width=70, anchor="center")
        self.tree.column("vanilla", width=90, anchor="center")

        vsb = ttk.Scrollbar(container, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        for idx, item in enumerate(items):
            self.tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(
                    item.goods_id,
                    item.name_cn,
                    item.name_en,
                    item.category,
                    "★ 无涂装" if item.is_vanilla else "涂装/常规",
                ),
            )

        if items:
            self.tree.selection_set("0")

        self.tree.bind("<Double-1>", lambda _e: self._on_confirm())

        footer = ttk.Frame(self, style="Surface.TFrame", padding=(14, 0, 14, 12))
        footer.pack(fill=tk.X)
        ttk.Button(footer, text="全选", command=self._select_all).pack(side=tk.LEFT)
        ttk.Button(footer, text="取消", command=self.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(
            footer,
            text="添加到监控列表",
            style="Accent.TButton",
            command=self._on_confirm,
        ).pack(side=tk.RIGHT)

        self.bind("<Escape>", lambda _e: self.destroy())

    def _select_all(self) -> None:
        all_ids = self.tree.get_children()
        if all_ids:
            self.tree.selection_set(all_ids)

    def _on_confirm(self) -> None:
        chosen = self.tree.selection()
        if not chosen:
            messagebox.showinfo("提示", "请先在列表中选择至少一个饰品。", parent=self)
            return
        self.selected_items = [self._items[int(iid)] for iid in chosen]
        self.destroy()


class KnifeCatalogDialog(tk.Toplevel):
    """Cascading CS2 knife/finish/wear picker backed by the complete official zh-CN catalog."""

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent)
        self.title("浏览并添加 CS2 全系列刀具涂装（国服/网易BUFF官方译名）")
        self.configure(bg=BG_SURFACE)
        self.geometry("980x580")
        self.minsize(820, 480)
        self.transient(parent)
        self.grab_set()
        self.selected_items: list[ItemInfo] = []
        self._current_items: list[ItemInfo] = []

        self._catalog = load_knife_catalog()
        self._all_knives = get_all_knife_types()
        self._all_finishes = self._collect_all_finishes()

        self.knife_var = tk.StringVar(value="全部刀具")
        self.finish_var = tk.StringVar(value="全部涂装")
        self.wear_var = tk.StringVar(value="全部磨损")
        self.stattrak_var = tk.StringVar(value="全部")
        self.query_var = tk.StringVar(value="")
        self.count_var = tk.StringVar(value="")

        self._build_ui()
        self._update_finish_options()
        self._apply_filters()

        self.bind("<Escape>", lambda _e: self.destroy())

    def _collect_all_finishes(self) -> list[str]:
        finishes = {entry.finish_cn for entry in self._catalog}
        ordered = ["无涂装"] if "无涂装" in finishes else []
        finishes.discard("无涂装")
        ordered.extend(sorted(finishes))
        return ordered

    def _build_ui(self) -> None:
        container = ttk.Frame(self, style="Surface.TFrame", padding=14)
        container.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            container,
            text=f"CS2 刀具全涂装目录（内置 {len(self._catalog)} 个已映射 BUFF Goods ID 的国服标准译名条目）",
            style="SectionTitle.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            container,
            text="按 刀具型号 → 涂装系列 → 磨损等级 → 暗金 快速筛选；支持“渐变大理石 / 噩梦之夜 / 夜色 / 外表生锈 / 都市伪装”等全涂装及模糊搜索。",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 10))

        filter_bar = ttk.Frame(container, style="Card.TFrame", padding=10)
        filter_bar.pack(fill=tk.X, pady=(0, 10))

        # Row 1: Cascading selectors
        ttk.Label(filter_bar, text="刀具型号:", style="KpiTitle.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.knife_combo = ttk.Combobox(
            filter_bar,
            textvariable=self.knife_var,
            values=["全部刀具", *self._all_knives],
            width=14,
            state="readonly",
        )
        self.knife_combo.grid(row=0, column=1, sticky="w", padx=(0, 10))
        self.knife_combo.bind("<<ComboboxSelected>>", self._on_knife_changed)

        ttk.Label(filter_bar, text="涂装系列:", style="KpiTitle.TLabel").grid(row=0, column=2, sticky="w", padx=(0, 4))
        self.finish_combo = ttk.Combobox(
            filter_bar,
            textvariable=self.finish_var,
            values=["全部涂装", *self._all_finishes],
            width=16,
            state="readonly",
        )
        self.finish_combo.grid(row=0, column=3, sticky="w", padx=(0, 10))
        self.finish_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_filters())

        ttk.Label(filter_bar, text="磨损:", style="KpiTitle.TLabel").grid(row=0, column=4, sticky="w", padx=(0, 4))
        self.wear_combo = ttk.Combobox(
            filter_bar,
            textvariable=self.wear_var,
            values=list(WEAR_FILTER_OPTIONS),
            width=10,
            state="readonly",
        )
        self.wear_combo.grid(row=0, column=5, sticky="w", padx=(0, 10))
        self.wear_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_filters())

        ttk.Label(filter_bar, text="暗金:", style="KpiTitle.TLabel").grid(row=0, column=6, sticky="w", padx=(0, 4))
        self.st_combo = ttk.Combobox(
            filter_bar,
            textvariable=self.stattrak_var,
            values=["全部", "仅普通", "仅 StatTrak™"],
            width=12,
            state="readonly",
        )
        self.st_combo.grid(row=0, column=7, sticky="w", padx=(0, 10))
        self.st_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_filters())

        # Row 2: Keyword search + count
        ttk.Label(filter_bar, text="关键词/ID:", style="KpiTitle.TLabel").grid(row=1, column=0, sticky="w", pady=(8, 0))
        q_entry = ttk.Entry(filter_bar, textvariable=self.query_var, width=32)
        q_entry.grid(row=1, column=1, columnspan=3, sticky="we", pady=(8, 0), padx=(0, 10))
        self.query_var.trace_add("write", lambda *_: self._apply_filters())

        ttk.Button(filter_bar, text="重置筛选", command=self._reset_filters).grid(
            row=1, column=4, columnspan=2, sticky="w", pady=(8, 0)
        )
        ttk.Label(filter_bar, textvariable=self.count_var, style="Muted.TLabel").grid(
            row=1, column=6, columnspan=2, sticky="e", pady=(8, 0)
        )

        # Results Treeview
        tree_wrap = ttk.Frame(container, style="Surface.TFrame")
        tree_wrap.pack(fill=tk.BOTH, expand=True)

        cols = ("goods_id", "name_cn", "name_en", "vanilla")
        self.tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", selectmode="extended")
        self.tree.heading("goods_id", text="BUFF ID")
        self.tree.heading("name_cn", text="官方中文名称 (国服/BUFF)")
        self.tree.heading("name_en", text="英文 Market Hash Name")
        self.tree.heading("vanilla", text="系列属性")

        self.tree.column("goods_id", width=90, anchor="center")
        self.tree.column("name_cn", width=340, anchor="w")
        self.tree.column("name_en", width=360, anchor="w")
        self.tree.column("vanilla", width=110, anchor="center")

        vsb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        self.tree.bind("<Double-1>", lambda _e: self._on_confirm())

        footer = ttk.Frame(container, style="Surface.TFrame", padding=(0, 10, 0, 0))
        footer.pack(fill=tk.X)
        ttk.Button(footer, text="全选当前列表", command=self._select_all).pack(side=tk.LEFT)
        ttk.Button(footer, text="取消", command=self.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(
            footer,
            text="添加选中饰品到监控并获取实时价格",
            style="Accent.TButton",
            command=self._on_confirm,
        ).pack(side=tk.RIGHT)

    def _on_knife_changed(self, _event: Any = None) -> None:
        self._update_finish_options()
        self._apply_filters()

    def _update_finish_options(self) -> None:
        knife = self.knife_var.get()
        if knife == "全部刀具":
            finishes = self._all_finishes
        else:
            finishes = get_finishes_for_knife(knife)
        values = ["全部涂装", *finishes]
        self.finish_combo.configure(values=values)
        if self.finish_var.get() not in values:
            self.finish_var.set("全部涂装")

    def _reset_filters(self) -> None:
        self.knife_var.set("全部刀具")
        self._update_finish_options()
        self.finish_var.set("全部涂装")
        self.wear_var.set("全部磨损")
        self.stattrak_var.set("全部")
        self.query_var.set("")
        self._apply_filters()

    def _apply_filters(self) -> None:
        knife = None if self.knife_var.get() == "全部刀具" else self.knife_var.get()
        finish = None if self.finish_var.get() == "全部涂装" else self.finish_var.get()
        wear = None if self.wear_var.get() == "全部磨损" else self.wear_var.get()
        st_raw = self.stattrak_var.get()
        is_st = None if st_raw == "全部" else (st_raw == "仅 StatTrak™")

        items = search_knife_catalog(
            query=self.query_var.get(),
            limit=250,
            knife_cn=knife,
            finish_cn=finish,
            wear_cn=wear,
            is_stattrak=is_st,
        )
        self._current_items = items

        for iid in self.tree.get_children():
            self.tree.delete(iid)
        for idx, item in enumerate(items):
            self.tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(
                    item.goods_id,
                    item.name_cn,
                    item.name_en,
                    "★ 无涂装" if item.is_vanilla else "涂装刀具",
                ),
            )
        if items:
            self.tree.selection_set("0")
        self.count_var.set(f"显示 {len(items)} 项（上限250）")

    def _select_all(self) -> None:
        all_ids = self.tree.get_children()
        if all_ids:
            self.tree.selection_set(all_ids)

    def _on_confirm(self) -> None:
        chosen = self.tree.selection()
        if not chosen:
            messagebox.showinfo("提示", "请先在目录中选择至少一个刀具饰品。", parent=self)
            return
        self.selected_items = [self._current_items[int(iid)] for iid in chosen]
        self.destroy()


RENTAL_PLATFORMS = ("悠悠有品", "网易BUFF", "C5", "其他")


class RentalRecordDialog(tk.Toplevel):
    """Modal dialog for recording, live-fetching, editing, and managing CS2 item rental rates."""

    def __init__(
        self,
        parent: tk.Misc,
        storage: Storage,
        watchlist: list[ItemInfo],
        preselect_goods_id: int | None = None,
        rental_client: RentalClient | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("饰品租金记录与管理（支持网易BUFF实盘读取 & 租买性价比对比）")
        self.configure(bg=BG_SURFACE)
        self.geometry("980x620")
        self.minsize(800, 520)
        self.transient(parent)
        self.grab_set()

        self.storage = storage
        self.watchlist = list(watchlist)
        self.rental_client = rental_client
        self.changed = False
        self._editing_record_id: int | None = None
        self._records_by_id: dict[int, RentalRecord] = {}
        self._live_queue: queue.Queue[tuple[bool, RentalRecord | None, str]] = queue.Queue()
        self._live_poll_id: str | None = None
        self._closed = False

        self._label_to_item: dict[str, ItemInfo] = {}
        item_labels: list[str] = []
        default_label = ""
        for item in self.watchlist:
            lbl = f"{item.name_cn} ({item.goods_id})"
            self._label_to_item[lbl] = item
            item_labels.append(lbl)
            if preselect_goods_id is not None and item.goods_id == preselect_goods_id:
                default_label = lbl
        if not default_label and item_labels:
            default_label = item_labels[0]

        self.item_var = tk.StringVar(value=default_label)
        self.daily_rent_var = tk.StringVar(value="")
        self.short_rent_var = tk.StringVar(value="")
        self.long_rent_var = tk.StringVar(value="")
        self.deposit_var = tk.StringVar(value="0")
        self.platform_var = tk.StringVar(value="悠悠有品")
        self.note_var = tk.StringVar(value="")
        self.only_current_var = tk.BooleanVar(value=False)
        self.history_count_var = tk.StringVar(value="")
        self.editing_hint_var = tk.StringVar(value="当前模式：新增记录")
        self.live_status_var = tk.StringVar(value="")

        self._build_ui(item_labels)
        self._refresh_history_table()
        self.bind("<Escape>", lambda _e: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._live_poll_id = self.after(100, self._poll_live_queue)

    def destroy(self) -> None:
        self._closed = True
        if self._live_poll_id is not None:
            try:
                self.after_cancel(self._live_poll_id)
            except tk.TclError:
                pass
            self._live_poll_id = None
        super().destroy()

    def _build_ui(self, item_labels: list[str]) -> None:
        container = ttk.Frame(self, style="Surface.TFrame", padding=14)
        container.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            container,
            text="饰品租金记录与管理（支持实时抓取网易BUFF出租盘口 / 手动记录悠悠有品等平台）",
            style="SectionTitle.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            container,
            text="点击“实时读取租金 (BUFF)”可免登录读取网易BUFF当前最低日租、短租/长租及押金；保存后自动更新租买对比。",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 10))

        form = ttk.Frame(container, style="Card.TFrame", padding=12)
        form.pack(fill=tk.X, pady=(0, 10))

        # Row 0: Item + Platform + Deposit
        ttk.Label(form, text="选择饰品:", style="KpiTitle.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.item_combo = ttk.Combobox(
            form,
            textvariable=self.item_var,
            values=item_labels,
            width=34,
            state="readonly" if item_labels else "normal",
        )
        self.item_combo.grid(row=0, column=1, columnspan=3, sticky="we", padx=(0, 12))
        self.item_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_item_changed())

        ttk.Label(form, text="租借平台:", style="KpiTitle.TLabel").grid(row=0, column=4, sticky="w", padx=(0, 4))
        ttk.Combobox(
            form,
            textvariable=self.platform_var,
            values=list(RENTAL_PLATFORMS),
            width=12,
        ).grid(row=0, column=5, sticky="w", padx=(0, 12))

        ttk.Label(form, text="押金 (¥):", style="KpiTitle.TLabel").grid(row=0, column=6, sticky="w", padx=(0, 4))
        ttk.Entry(form, textvariable=self.deposit_var, width=12).grid(row=0, column=7, sticky="w")

        # Row 1: Daily rent, short-term, long-term
        ttk.Label(form, text="标准日租金 (¥/天)*:", style="KpiTitle.TLabel").grid(row=1, column=0, sticky="w", pady=(8, 0), padx=(0, 4))
        ttk.Entry(form, textvariable=self.daily_rent_var, width=12).grid(row=1, column=1, sticky="w", pady=(8, 0), padx=(0, 12))

        ttk.Label(form, text="短租日租 (可选,≤15天):", style="KpiTitle.TLabel").grid(row=1, column=2, sticky="w", pady=(8, 0), padx=(0, 4))
        ttk.Entry(form, textvariable=self.short_rent_var, width=12).grid(row=1, column=3, sticky="w", pady=(8, 0), padx=(0, 12))

        ttk.Label(form, text="长租日租 (可选,≥30天):", style="KpiTitle.TLabel").grid(row=1, column=4, sticky="w", pady=(8, 0), padx=(0, 4))
        ttk.Entry(form, textvariable=self.long_rent_var, width=12).grid(row=1, column=5, sticky="w", pady=(8, 0), padx=(0, 12))

        ttk.Label(form, text="备注:", style="KpiTitle.TLabel").grid(row=1, column=6, sticky="w", pady=(8, 0), padx=(0, 4))
        ttk.Entry(form, textvariable=self.note_var, width=18).grid(row=1, column=7, sticky="we", pady=(8, 0))

        # Row 2: Action buttons + Live Fetch button
        btn_bar = ttk.Frame(form, style="Card.TFrame")
        btn_bar.grid(row=2, column=0, columnspan=8, sticky="we", pady=(10, 0))

        self.live_fetch_btn = ttk.Button(
            btn_bar,
            text="实时读取租金 (BUFF)",
            style="Accent.TButton",
            command=self._on_fetch_live_rental,
        )
        self.live_fetch_btn.pack(side=tk.LEFT, padx=(0, 8))
        if self.rental_client is None:
            self.live_fetch_btn.configure(state="disabled")

        ttk.Button(btn_bar, text="保存为新记录", command=self._save_new).pack(side=tk.LEFT, padx=(0, 8))
        self.update_btn = ttk.Button(btn_bar, text="更新选中记录", command=self._update_existing, state="disabled")
        self.update_btn.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(btn_bar, text="清空表单", command=self._clear_form).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Label(btn_bar, textvariable=self.editing_hint_var, style="KpiTitle.TLabel").pack(side=tk.LEFT)

        ttk.Label(form, textvariable=self.live_status_var, style="KpiAmber.TLabel", wraplength=900).grid(
            row=3, column=0, columnspan=8, sticky="w", pady=(6, 0)
        )

        # History filter bar
        filter_row = ttk.Frame(container, style="Surface.TFrame")
        filter_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Checkbutton(
            filter_row,
            text="仅显示当前选中饰品的历史记录",
            variable=self.only_current_var,
            command=self._refresh_history_table,
        ).pack(side=tk.LEFT)
        ttk.Label(filter_row, textvariable=self.history_count_var, style="Muted.TLabel").pack(side=tk.RIGHT)

        # History Treeview
        tree_wrap = ttk.Frame(container, style="Surface.TFrame")
        tree_wrap.pack(fill=tk.BOTH, expand=True)

        cols = ("id", "item_name", "daily_rent", "tier_rents", "deposit", "platform", "source", "note", "recorded_at")
        self.tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", selectmode="browse")
        specs = [
            ("id", "ID", 45, "center"),
            ("item_name", "饰品名称", 190, "w"),
            ("daily_rent", "标准日租(¥)", 90, "e"),
            ("tier_rents", "短租 / 长租(¥)", 115, "center"),
            ("deposit", "押金(¥)", 80, "e"),
            ("platform", "平台", 80, "center"),
            ("source", "来源", 75, "center"),
            ("note", "备注", 130, "w"),
            ("recorded_at", "记录时间", 125, "center"),
        ]
        for cid, heading, width, anchor in specs:
            self.tree.heading(cid, text=heading)
            self.tree.column(cid, width=width, anchor=anchor)

        vsb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<Double-1>", lambda _e: self._load_selected_into_form())

        footer = ttk.Frame(container, style="Surface.TFrame", padding=(0, 10, 0, 0))
        footer.pack(fill=tk.X)
        ttk.Button(footer, text="载入选中记录到表单 (Quick-fill)", command=self._load_selected_into_form).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(footer, text="删除选中记录", command=self._delete_selected).pack(side=tk.LEFT)
        ttk.Button(footer, text="完成并关闭", style="Accent.TButton", command=self.destroy).pack(side=tk.RIGHT)

    def _on_fetch_live_rental(self) -> None:
        item = self._selected_item()
        if item is None or self.rental_client is None:
            return
        self.live_fetch_btn.configure(state="disabled")
        self.live_status_var.set(f"正在实时读取 {item.name_cn} 的网易BUFF出租盘口...")

        def worker() -> None:
            try:
                rec, msg = self.rental_client.fetch_live_rental(
                    goods_id=item.goods_id,
                    item_name_cn=item.name_cn,
                    market_hash_name=item.name_en,
                    save_to_storage=True,
                    force_refresh=True,
                )
                self._live_queue.put((rec is not None, rec, msg))
            except Exception as exc:
                self._live_queue.put((False, None, f"实时读取失败：{exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _poll_live_queue(self) -> None:
        if self._closed:
            return
        try:
            while True:
                ok, rec, msg = self._live_queue.get_nowait()
                self.live_fetch_btn.configure(state="normal" if self.rental_client is not None else "disabled")
                self.live_status_var.set(msg)
                if ok and rec is not None:
                    self.daily_rent_var.set(f"{rec.daily_rent:.2f}")
                    self.short_rent_var.set(f"{rec.short_term_daily_rent:.2f}" if rec.short_term_daily_rent else "")
                    self.long_rent_var.set(f"{rec.long_term_daily_rent:.2f}" if rec.long_term_daily_rent else "")
                    self.deposit_var.set(f"{rec.deposit:.2f}")
                    self.platform_var.set(rec.platform or "网易BUFF")
                    self.note_var.set(rec.note or "")
                    self.changed = True
                    self._refresh_history_table()
        except queue.Empty:
            pass
        if not self._closed:
            self._live_poll_id = self.after(100, self._poll_live_queue)

    def _on_item_changed(self) -> None:
        if self.only_current_var.get():
            self._refresh_history_table()

    def _selected_item(self) -> ItemInfo | None:
        return self._label_to_item.get(self.item_var.get())

    @staticmethod
    def _parse_optional_positive(raw: str, label: str) -> float | None:
        s = raw.strip()
        if not s:
            return None
        try:
            val = float(s)
        except ValueError as exc:
            raise ValueError(f"{label} 必须是数字") from exc
        if val <= 0:
            raise ValueError(f"{label} 必须大于 0（若不设置请留空）")
        return val

    def _build_record_from_form(self, record_id: int | None = None) -> RentalRecord:
        item = self._selected_item()
        if item is None:
            raise ValueError("请先选择一个饰品")
        try:
            daily_rent = float(self.daily_rent_var.get().strip())
        except ValueError as exc:
            raise ValueError("标准日租金必须是有效的数字") from exc
        if daily_rent <= 0:
            raise ValueError("标准日租金必须大于 0")

        short_rent = self._parse_optional_positive(self.short_rent_var.get(), "短租日租")
        long_rent = self._parse_optional_positive(self.long_rent_var.get(), "长租日租")

        dep_raw = self.deposit_var.get().strip() or "0"
        try:
            deposit = float(dep_raw)
        except ValueError as exc:
            raise ValueError("押金必须是数字") from exc
        if deposit < 0:
            raise ValueError("押金不能为负数")

        platform = self.platform_var.get().strip() or "悠悠有品"
        note = self.note_var.get().strip()

        return RentalRecord(
            record_id=record_id,
            goods_id=item.goods_id,
            item_name_cn=item.name_cn,
            daily_rent=round(daily_rent, 2),
            short_term_daily_rent=round(short_rent, 2) if short_rent is not None else None,
            long_term_daily_rent=round(long_rent, 2) if long_rent is not None else None,
            deposit=round(deposit, 2),
            platform=platform,
            note=note,
            recorded_at=int(time.time()),
        )

    def _save_new(self) -> None:
        try:
            rec = self._build_record_from_form(record_id=None)
        except ValueError as exc:
            messagebox.showwarning("输入校验失败", str(exc), parent=self)
            return
        self.storage.add_rental_record(rec)
        self.changed = True
        self._clear_form()
        self._refresh_history_table()

    def _update_existing(self) -> None:
        if self._editing_record_id is None:
            return
        try:
            rec = self._build_record_from_form(record_id=self._editing_record_id)
        except ValueError as exc:
            messagebox.showwarning("输入校验失败", str(exc), parent=self)
            return
        self.storage.update_rental_record(rec)
        self.changed = True
        self._clear_form()
        self._refresh_history_table()

    def _clear_form(self) -> None:
        self._editing_record_id = None
        self.daily_rent_var.set("")
        self.short_rent_var.set("")
        self.long_rent_var.set("")
        self.deposit_var.set("0")
        self.note_var.set("")
        self.update_btn.configure(state="disabled")
        self.editing_hint_var.set("当前模式：新增记录")

    def _load_selected_into_form(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        rid = int(sel[0])
        rec = self._records_by_id.get(rid)
        if rec is None:
            return

        for lbl, it in self._label_to_item.items():
            if it.goods_id == rec.goods_id:
                self.item_var.set(lbl)
                break
        self.daily_rent_var.set(f"{rec.daily_rent:.2f}")
        self.short_rent_var.set(f"{rec.short_term_daily_rent:.2f}" if rec.short_term_daily_rent else "")
        self.long_rent_var.set(f"{rec.long_term_daily_rent:.2f}" if rec.long_term_daily_rent else "")
        self.deposit_var.set(f"{rec.deposit:.2f}")
        self.platform_var.set(rec.platform or "悠悠有品")
        self.note_var.set(rec.note or "")
        self._editing_record_id = rec.record_id
        self.update_btn.configure(state="normal")
        self.editing_hint_var.set(f"当前模式：正在编辑记录 #{rec.record_id}")

    def _delete_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("提示", "请先在下方记录列表中选择要删除的条目。", parent=self)
            return
        rid = int(sel[0])
        self.storage.delete_rental_record(rid)
        if self._editing_record_id == rid:
            self._clear_form()
        self.changed = True
        self._refresh_history_table()

    def _refresh_history_table(self) -> None:
        gid: int | None = None
        if self.only_current_var.get():
            item = self._selected_item()
            gid = item.goods_id if item is not None else None
        records = self.storage.get_rental_records(goods_id=gid, limit=200)
        self._records_by_id = {r.record_id: r for r in records if r.record_id is not None}

        for iid in self.tree.get_children():
            self.tree.delete(iid)

        for r in records:
            if r.record_id is None:
                continue
            short_s = f"{r.short_term_daily_rent:.2f}" if r.short_term_daily_rent else "--"
            long_s = f"{r.long_term_daily_rent:.2f}" if r.long_term_daily_rent else "--"
            t_str = datetime.fromtimestamp(r.recorded_at).strftime("%Y-%m-%d %H:%M") if r.recorded_at > 0 else "--"
            src_s = "实盘抓取" if r.is_live else "手动录入"
            self.tree.insert(
                "",
                "end",
                iid=str(r.record_id),
                values=(
                    r.record_id,
                    r.item_name_cn,
                    f"¥{r.daily_rent:.2f}",
                    f"{short_s} / {long_s}",
                    f"¥{r.deposit:,.0f}",
                    r.platform,
                    src_s,
                    r.note,
                    t_str,
                ),
            )
        self.history_count_var.set(f"共 {len(records)} 条租金记录")


POSITION_PLATFORMS = ("网易BUFF", "悠悠有品", "C5", "Steam", "其他")


class PositionDialog(tk.Toplevel):
    """Modal dialog for recording and managing purchased CS2 knife positions."""

    def __init__(
        self,
        parent: tk.Misc,
        storage: Storage,
        watchlist: list[ItemInfo],
        preselect_goods_id: int | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("我的持仓管理（BUFF费率回本 & 止损分析）")
        self.configure(bg=BG_SURFACE)
        self.geometry("980x620")
        self.minsize(820, 520)
        self.transient(parent)
        self.grab_set()

        self.storage = storage
        self.watchlist = list(watchlist)
        self.changed = False
        self._editing_position_id: int | None = None
        self._positions_by_id: dict[int, PositionRecord] = {}

        self._label_to_item: dict[str, ItemInfo] = {}
        item_labels: list[str] = []
        default_label = ""
        for item in self.watchlist:
            lbl = f"{item.name_cn} ({item.goods_id})"
            self._label_to_item[lbl] = item
            item_labels.append(lbl)
            if preselect_goods_id is not None and item.goods_id == preselect_goods_id:
                default_label = lbl
        if not default_label and item_labels:
            default_label = item_labels[0]

        self.item_var = tk.StringVar(value=default_label)
        self.buy_price_var = tk.StringVar(value="")
        self.quantity_var = tk.StringVar(value="1")
        self.bought_date_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        self.platform_var = tk.StringVar(value="网易BUFF")
        self.sell_fee_pct_var = tk.StringVar(value="1.5")
        self.withdraw_fee_pct_var = tk.StringVar(value="1.0")
        self.stop_loss_pct_var = tk.StringVar(value="12.0")
        self.note_var = tk.StringVar(value="")
        self.only_current_var = tk.BooleanVar(value=False)
        self.count_var = tk.StringVar(value="")
        self.editing_hint_var = tk.StringVar(value="当前模式：新增持仓")

        self._build_ui(item_labels)
        self._refresh_table()
        self.bind("<Escape>", lambda _e: self.destroy())

    def _build_ui(self, item_labels: list[str]) -> None:
        container = ttk.Frame(self, style="Surface.TFrame", padding=14)
        container.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            container,
            text="已购买饰品持仓管理（按网易BUFF 1.5%出售手续费 + 1%提现手续费测算回本与止损）",
            style="SectionTitle.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            container,
            text="输入购入单价与止损容忍度后，系统将自动计算 BUFF余额保本价、RMB实际到手回本价，并结合近期走势给出止损/持有建议。",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 10))

        form = ttk.Frame(container, style="Card.TFrame", padding=12)
        form.pack(fill=tk.X, pady=(0, 10))

        # Row 0: Item + Buy price + Qty + Bought date
        ttk.Label(form, text="饰品:", style="KpiTitle.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.item_combo = ttk.Combobox(
            form,
            textvariable=self.item_var,
            values=item_labels,
            width=30,
            state="readonly" if item_labels else "normal",
        )
        self.item_combo.grid(row=0, column=1, columnspan=2, sticky="we", padx=(0, 12))
        self.item_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_item_changed())

        ttk.Label(form, text="买入单价 (¥)*:", style="KpiTitle.TLabel").grid(row=0, column=3, sticky="w", padx=(0, 4))
        ttk.Entry(form, textvariable=self.buy_price_var, width=12).grid(row=0, column=4, sticky="w", padx=(0, 12))

        ttk.Label(form, text="数量:", style="KpiTitle.TLabel").grid(row=0, column=5, sticky="w", padx=(0, 4))
        ttk.Entry(form, textvariable=self.quantity_var, width=6).grid(row=0, column=6, sticky="w", padx=(0, 12))

        ttk.Label(form, text="购入日期:", style="KpiTitle.TLabel").grid(row=0, column=7, sticky="w", padx=(0, 4))
        ttk.Entry(form, textvariable=self.bought_date_var, width=12).grid(row=0, column=8, sticky="w")

        # Row 1: Platform + Fees + Stop-loss + Note
        ttk.Label(form, text="购入平台:", style="KpiTitle.TLabel").grid(row=1, column=0, sticky="w", pady=(8, 0), padx=(0, 4))
        ttk.Combobox(
            form,
            textvariable=self.platform_var,
            values=list(POSITION_PLATFORMS),
            width=12,
        ).grid(row=1, column=1, sticky="w", pady=(8, 0), padx=(0, 12))

        ttk.Label(form, text="卖出费率(%):", style="KpiTitle.TLabel").grid(row=1, column=2, sticky="e", pady=(8, 0), padx=(0, 4))
        ttk.Entry(form, textvariable=self.sell_fee_pct_var, width=7).grid(row=1, column=3, sticky="w", pady=(8, 0))

        ttk.Label(form, text="提现费率(%):", style="KpiTitle.TLabel").grid(row=1, column=4, sticky="e", pady=(8, 0), padx=(0, 4))
        ttk.Entry(form, textvariable=self.withdraw_fee_pct_var, width=7).grid(row=1, column=5, sticky="w", pady=(8, 0))

        ttk.Label(form, text="止损阈值(%):", style="KpiTitle.TLabel").grid(row=1, column=6, sticky="e", pady=(8, 0), padx=(0, 4))
        ttk.Entry(form, textvariable=self.stop_loss_pct_var, width=7).grid(row=1, column=7, sticky="w", pady=(8, 0))

        ttk.Entry(form, textvariable=self.note_var, width=18).grid(row=1, column=8, sticky="we", pady=(8, 0))

        # Row 2: Action buttons
        btn_bar = ttk.Frame(form, style="Card.TFrame")
        btn_bar.grid(row=2, column=0, columnspan=9, sticky="we", pady=(10, 0))

        ttk.Button(btn_bar, text="保存为新持仓", style="Accent.TButton", command=self._save_new).pack(side=tk.LEFT, padx=(0, 8))
        self.update_btn = ttk.Button(btn_bar, text="更新选中持仓", command=self._update_existing, state="disabled")
        self.update_btn.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(btn_bar, text="清空表单", command=self._clear_form).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Label(btn_bar, textvariable=self.editing_hint_var, style="KpiTitle.TLabel").pack(side=tk.LEFT)

        # Filter bar
        filter_row = ttk.Frame(container, style="Surface.TFrame")
        filter_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Checkbutton(
            filter_row,
            text="仅显示当前选中饰品的持仓记录",
            variable=self.only_current_var,
            command=self._refresh_table,
        ).pack(side=tk.LEFT)
        ttk.Label(filter_row, textvariable=self.count_var, style="Muted.TLabel").pack(side=tk.RIGHT)

        # Positions Treeview
        tree_wrap = ttk.Frame(container, style="Surface.TFrame")
        tree_wrap.pack(fill=tk.BOTH, expand=True)

        cols = ("id", "item_name", "buy_price", "qty", "bought_at", "fees", "stop_loss", "platform", "note")
        self.tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", selectmode="browse")
        specs = [
            ("id", "ID", 45, "center"),
            ("item_name", "饰品名称", 210, "w"),
            ("buy_price", "买入单价(¥)", 100, "e"),
            ("qty", "数量", 55, "center"),
            ("bought_at", "购入日期", 100, "center"),
            ("fees", "卖/提费率", 95, "center"),
            ("stop_loss", "止损线", 70, "center"),
            ("platform", "平台", 85, "center"),
            ("note", "备注", 145, "w"),
        ]
        for cid, heading, width, anchor in specs:
            self.tree.heading(cid, text=heading)
            self.tree.column(cid, width=width, anchor=anchor)

        vsb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<Double-1>", lambda _e: self._load_selected_into_form())

        footer = ttk.Frame(container, style="Surface.TFrame", padding=(0, 10, 0, 0))
        footer.pack(fill=tk.X)
        ttk.Button(footer, text="载入选中持仓到表单 (编辑)", command=self._load_selected_into_form).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(footer, text="删除选中持仓", command=self._delete_selected).pack(side=tk.LEFT)
        ttk.Button(footer, text="完成并关闭", style="Accent.TButton", command=self.destroy).pack(side=tk.RIGHT)

    def _on_item_changed(self) -> None:
        if self.only_current_var.get():
            self._refresh_table()

    def _selected_item(self) -> ItemInfo | None:
        return self._label_to_item.get(self.item_var.get())

    def _build_position_from_form(self, position_id: int | None = None) -> PositionRecord:
        item = self._selected_item()
        if item is None:
            raise ValueError("请先选择一个饰品")
        try:
            buy_price = float(self.buy_price_var.get().strip())
        except ValueError as exc:
            raise ValueError("买入单价必须是有效的数字") from exc
        if buy_price <= 0:
            raise ValueError("买入单价必须大于 0")

        try:
            qty = int(self.quantity_var.get().strip() or "1")
        except ValueError as exc:
            raise ValueError("数量必须是整数") from exc
        if qty < 1:
            raise ValueError("数量至少为 1")

        date_str = self.bought_date_var.get().strip()
        if date_str:
            try:
                dt = datetime.strptime(date_str, "%Y-%m-%d")
                bought_at = int(dt.timestamp())
            except ValueError as exc:
                raise ValueError("购入日期格式应为 YYYY-MM-DD（例如 2026-12-19）") from exc
        else:
            bought_at = int(time.time())

        try:
            sell_pct = float(self.sell_fee_pct_var.get().strip() or "1.5")
            withdraw_pct = float(self.withdraw_fee_pct_var.get().strip() or "1.0")
            sl_pct = float(self.stop_loss_pct_var.get().strip() or "12.0")
        except ValueError as exc:
            raise ValueError("费率与止损阈值必须是有效数字") from exc
        if not (0.0 <= sell_pct <= 50.0 and 0.0 <= withdraw_pct <= 50.0):
            raise ValueError("卖出费率与提现费率应在 0% ~ 50% 之间")
        if not (1.0 <= sl_pct <= 90.0):
            raise ValueError("止损阈值应在 1% ~ 90% 之间")

        return PositionRecord(
            position_id=position_id,
            goods_id=item.goods_id,
            item_name_cn=item.name_cn,
            buy_price=round(buy_price, 2),
            bought_at=bought_at,
            quantity=qty,
            platform=self.platform_var.get().strip() or "网易BUFF",
            sell_fee_rate=round(sell_pct / 100.0, 5),
            withdraw_fee_rate=round(withdraw_pct / 100.0, 5),
            stop_loss_pct=round(sl_pct / 100.0, 5),
            note=self.note_var.get().strip(),
        )

    def _save_new(self) -> None:
        try:
            pos = self._build_position_from_form(position_id=None)
        except ValueError as exc:
            messagebox.showwarning("输入校验失败", str(exc), parent=self)
            return
        self.storage.add_position(pos)
        self.changed = True
        self._clear_form()
        self._refresh_table()

    def _update_existing(self) -> None:
        if self._editing_position_id is None:
            return
        try:
            pos = self._build_position_from_form(position_id=self._editing_position_id)
        except ValueError as exc:
            messagebox.showwarning("输入校验失败", str(exc), parent=self)
            return
        self.storage.update_position(pos)
        self.changed = True
        self._clear_form()
        self._refresh_table()

    def _clear_form(self) -> None:
        self._editing_position_id = None
        self.buy_price_var.set("")
        self.quantity_var.set("1")
        self.bought_date_var.set(datetime.now().strftime("%Y-%m-%d"))
        self.sell_fee_pct_var.set("1.5")
        self.withdraw_fee_pct_var.set("1.0")
        self.stop_loss_pct_var.set("12.0")
        self.note_var.set("")
        self.update_btn.configure(state="disabled")
        self.editing_hint_var.set("当前模式：新增持仓")

    def _load_selected_into_form(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        pid = int(sel[0])
        pos = self._positions_by_id.get(pid)
        if pos is None:
            return

        for lbl, it in self._label_to_item.items():
            if it.goods_id == pos.goods_id:
                self.item_var.set(lbl)
                break
        self.buy_price_var.set(f"{pos.buy_price:.2f}")
        self.quantity_var.set(str(pos.quantity))
        self.bought_date_var.set(
            datetime.fromtimestamp(pos.bought_at).strftime("%Y-%m-%d") if pos.bought_at > 0 else ""
        )
        self.platform_var.set(pos.platform or "网易BUFF")
        self.sell_fee_pct_var.set(f"{pos.sell_fee_rate * 100.0:.2f}".rstrip("0").rstrip("."))
        self.withdraw_fee_pct_var.set(f"{pos.withdraw_fee_rate * 100.0:.2f}".rstrip("0").rstrip("."))
        self.stop_loss_pct_var.set(f"{pos.stop_loss_pct * 100.0:.1f}")
        self.note_var.set(pos.note or "")
        self._editing_position_id = pos.position_id
        self.update_btn.configure(state="normal")
        self.editing_hint_var.set(f"当前模式：正在编辑持仓 #{pos.position_id}")

    def _delete_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("提示", "请先在下方列表选择要删除的持仓记录。", parent=self)
            return
        pid = int(sel[0])
        self.storage.delete_position(pid)
        if self._editing_position_id == pid:
            self._clear_form()
        self.changed = True
        self._refresh_table()

    def _refresh_table(self) -> None:
        gid: int | None = None
        if self.only_current_var.get():
            item = self._selected_item()
            gid = item.goods_id if item is not None else None
        records = self.storage.get_positions(goods_id=gid, limit=200)
        self._positions_by_id = {p.position_id: p for p in records if p.position_id is not None}

        for iid in self.tree.get_children():
            self.tree.delete(iid)

        for p in records:
            if p.position_id is None:
                continue
            dt_s = datetime.fromtimestamp(p.bought_at).strftime("%Y-%m-%d") if p.bought_at > 0 else "--"
            fees_s = f"{p.sell_fee_rate * 100:.1f}% / {p.withdraw_fee_rate * 100:.1f}%"
            self.tree.insert(
                "",
                "end",
                iid=str(p.position_id),
                values=(
                    p.position_id,
                    p.item_name_cn,
                    f"¥{p.buy_price:,.2f}",
                    p.quantity,
                    dt_s,
                    fees_s,
                    f"-{p.stop_loss_pct * 100:.0f}%",
                    p.platform,
                    p.note,
                ),
            )
        self.count_var.set(f"共 {len(records)} 条持仓记录")


class BuffMonitorApp:
    """Main application controller managing Tkinter UI, background fetching, and forecasts."""

    def __init__(
        self,
        root: tk.Tk,
        storage: Storage | None = None,
        client: BuffClient | None = None,
        auto_start_refresh: bool = True,
        rental_client: RentalClient | None = None,
    ) -> None:
        self.root = root
        self.storage = storage if storage is not None else Storage()
        saved_cookie = self.storage.get_buff_cookie()
        self.client = client if client is not None else BuffClient(storage=self.storage, cookie=saved_cookie)
        self.rental_client = (
            rental_client
            if rental_client is not None
            else RentalClient(self.client, storage=self.storage)
        )

        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._stop_event = threading.Event()
        self._closing = False
        self._is_refreshing = False
        self._is_fetching_rentals = False
        self._after_poll_id: str | None = None
        self._after_tick_id: str | None = None

        # Application state keyed by goods_id
        self.watchlist: list[ItemInfo] = self.storage.seed_watchlist_if_empty(get_vanilla_knives())
        self.items_by_id: dict[int, ItemInfo] = {item.goods_id: item for item in self.watchlist}
        self.snapshots: dict[int, MarketSnapshot] = {}
        self.forecasts: dict[int, ForecastResult] = {}
        self.rentals: dict[int, RentalRecord] = self.storage.get_latest_rental_map()
        self.rent_analyses: dict[int, RentVsBuyAnalysis] = {}
        self.positions: dict[int, PositionRecord] = self.storage.get_active_position_map()
        self.position_analyses: dict[int, PositionAnalysis] = {}

        self.active_tab: str = "vanilla"
        self.chart_mode: str = "forecast"
        self.selected_goods_id: int | None = None
        self.sort_col: str = "sell_min"
        self.sort_reverse: bool = True
        self._countdown_sec: int = 0

        cfg = self.storage.load_config()
        default_interval = int(cfg.get("refresh_interval_sec", 60) or 60)
        if default_interval not in (30, 60, 180):
            default_interval = 60

        self.auto_refresh_var = tk.BooleanVar(value=True)
        self.interval_var = tk.StringVar(value=f"{default_interval}秒")
        self.horizon_var = tk.StringVar(value="90天")
        self.fee_var = tk.StringVar(value="2.5%")
        self.use_long_term_var = tk.BooleanVar(value=True)
        self.filter_var = tk.StringVar(value="")
        self.search_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="就绪：已加载 CS2 无涂装系列基准列表")
        self.live_badge_var = tk.StringVar(value="● 等待连接实时价格源...")
        self.rate_status_var = tk.StringVar(value="")
        self.progress_var = tk.DoubleVar(value=0.0)

        self._configure_window()
        self._configure_styles()
        self._build_layout()
        self._load_cached_snapshots()
        self._recompute_rental_analyses()
        self._recompute_position_analyses()
        self._refresh_tab_counts()
        self._rebuild_table()
        self._update_rate_limit_indicator()

        # Select first item if available
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(children[0])
            self._on_tree_select()

        self._after_poll_id = self.root.after(100, self._poll_queue)
        self._after_tick_id = self.root.after(1000, self._on_second_tick)

        if auto_start_refresh:
            self.root.after(250, lambda: self.start_batch_refresh(force_refresh=False))

    # ------------------------------------------------------------------
    # Window & Style Setup
    # ------------------------------------------------------------------

    def _configure_window(self) -> None:
        self.root.title(APP_TITLE)
        self.root.configure(bg=BG_ROOT)
        self.root.geometry("1380x880")
        self.root.minsize(1100, 700)
        self.root.protocol("WM_DELETE_WINDOW", self.shutdown)

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(".", background=BG_ROOT, foreground=TEXT_PRIMARY, font=UI_FONT)
        style.configure("Root.TFrame", background=BG_ROOT)
        style.configure("Surface.TFrame", background=BG_SURFACE)
        style.configure("Card.TFrame", background=BG_ELEVATED)

        style.configure("AppTitle.TLabel", background=BG_SURFACE, foreground=TEXT_PRIMARY, font=TITLE_FONT)
        style.configure("SectionTitle.TLabel", background=BG_SURFACE, foreground=TEXT_PRIMARY, font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("Muted.TLabel", background=BG_SURFACE, foreground=TEXT_SECONDARY, font=UI_FONT)
        style.configure("Status.TLabel", background=BG_ROOT, foreground=TEXT_SECONDARY, font=UI_FONT)
        style.configure("RateOk.TLabel", background=BG_SURFACE, foreground=ACCENT_GREEN, font=UI_FONT_BOLD)
        style.configure("RateWarn.TLabel", background=BG_SURFACE, foreground=ACCENT_AMBER, font=UI_FONT_BOLD)

        style.configure("LiveBuff.TLabel", background=BG_ELEVATED, foreground=ACCENT_GREEN, font=UI_FONT_BOLD, padding=(10, 4))
        style.configure("LiveFallback.TLabel", background=BG_ELEVATED, foreground=ACCENT_BLUE, font=UI_FONT_BOLD, padding=(10, 4))
        style.configure("LiveCache.TLabel", background=BG_ELEVATED, foreground=ACCENT_AMBER, font=UI_FONT_BOLD, padding=(10, 4))
        style.configure("LivePending.TLabel", background=BG_ELEVATED, foreground=TEXT_SECONDARY, font=UI_FONT_BOLD, padding=(10, 4))

        style.configure("KpiTitle.TLabel", background=BG_ELEVATED, foreground=TEXT_SECONDARY, font=("Microsoft YaHei UI", 8))
        style.configure("KpiVal.TLabel", background=BG_ELEVATED, foreground=TEXT_PRIMARY, font=KPI_VALUE_FONT)
        style.configure("KpiRed.TLabel", background=BG_ELEVATED, foreground=ACCENT_RED, font=KPI_VALUE_FONT)
        style.configure("KpiGreen.TLabel", background=BG_ELEVATED, foreground=ACCENT_GREEN, font=KPI_VALUE_FONT)
        style.configure("KpiAmber.TLabel", background=BG_ELEVATED, foreground=ACCENT_AMBER, font=KPI_VALUE_FONT)

        style.configure(
            "TButton",
            background=BG_ELEVATED,
            foreground=TEXT_PRIMARY,
            bordercolor=BORDER,
            focusthickness=0,
            padding=(10, 5),
        )
        style.map(
            "TButton",
            background=[("active", BG_HOVER), ("disabled", BG_SURFACE)],
            foreground=[("disabled", TEXT_SECONDARY)],
        )

        style.configure(
            "Accent.TButton",
            background="#1f6feb",
            foreground="#ffffff",
            bordercolor="#388bfd",
            font=UI_FONT_BOLD,
            padding=(12, 5),
        )
        style.map(
            "Accent.TButton",
            background=[("active", "#388bfd"), ("disabled", BG_ELEVATED)],
        )

        style.configure(
            "Tab.TButton",
            background=BG_SURFACE,
            foreground=TEXT_SECONDARY,
            bordercolor=BORDER,
            padding=(11, 5),
        )
        style.configure(
            "TabActive.TButton",
            background="#1f6feb",
            foreground="#ffffff",
            bordercolor="#388bfd",
            font=UI_FONT_BOLD,
            padding=(11, 5),
        )

        style.configure(
            "TEntry",
            fieldbackground=BG_ROOT,
            foreground=TEXT_PRIMARY,
            insertcolor=TEXT_PRIMARY,
            bordercolor=BORDER,
            padding=(6, 4),
        )
        style.configure(
            "TCombobox",
            fieldbackground=BG_ROOT,
            background=BG_ELEVATED,
            foreground=TEXT_PRIMARY,
            arrowcolor=TEXT_PRIMARY,
            bordercolor=BORDER,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", BG_ROOT)],
            foreground=[("readonly", TEXT_PRIMARY)],
        )

        style.configure(
            "TCheckbutton",
            background=BG_SURFACE,
            foreground=TEXT_PRIMARY,
            focuscolor=BG_SURFACE,
        )
        style.map("TCheckbutton", background=[("active", BG_SURFACE)])

        style.configure(
            "Treeview",
            background=BG_ROOT,
            fieldbackground=BG_ROOT,
            foreground=TEXT_PRIMARY,
            bordercolor=BORDER,
            rowheight=28,
            font=UI_FONT,
        )
        style.configure(
            "Treeview.Heading",
            background=BG_ELEVATED,
            foreground=TEXT_PRIMARY,
            bordercolor=BORDER,
            font=UI_FONT_BOLD,
            padding=(6, 6),
        )
        style.map(
            "Treeview",
            background=[("selected", "#1f6feb")],
            foreground=[("selected", "#ffffff")],
        )
        style.map("Treeview.Heading", background=[("active", BG_HOVER)])

        style.configure(
            "Horizontal.TProgressbar",
            troughcolor=BG_ROOT,
            background=ACCENT_BLUE,
            bordercolor=BORDER,
            thickness=6,
        )

    # ------------------------------------------------------------------
    # Layout Construction
    # ------------------------------------------------------------------

    def _build_layout(self) -> None:
        # 1. Top Header Bar
        header = ttk.Frame(self.root, style="Surface.TFrame", padding=(14, 10))
        header.pack(fill=tk.X, padx=10, pady=(10, 6))

        title_col = ttk.Frame(header, style="Surface.TFrame")
        title_col.pack(side=tk.LEFT, fill=tk.X, expand=True)

        title_top = ttk.Frame(title_col, style="Surface.TFrame")
        title_top.pack(anchor="w", fill=tk.X)
        ttk.Label(title_top, text=APP_TITLE, style="AppTitle.TLabel").pack(side=tk.LEFT)
        self.live_badge_label = ttk.Label(title_top, textvariable=self.live_badge_var, style="LivePending.TLabel")
        self.live_badge_label.pack(side=tk.LEFT, padx=(12, 0))

        ttk.Label(title_col, text=APP_SUBTITLE, style="Muted.TLabel").pack(anchor="w", pady=(3, 0))

        ctrl_col = ttk.Frame(header, style="Surface.TFrame")
        ctrl_col.pack(side=tk.RIGHT)

        ttk.Checkbutton(
            ctrl_col,
            text="自动刷新",
            variable=self.auto_refresh_var,
            command=self._on_auto_refresh_toggle,
        ).pack(side=tk.LEFT, padx=(0, 6))

        self.interval_combo = ttk.Combobox(
            ctrl_col,
            textvariable=self.interval_var,
            values=["30秒", "60秒", "180秒"],
            width=6,
            state="readonly",
        )
        self.interval_combo.pack(side=tk.LEFT, padx=(0, 10))
        self.interval_combo.bind("<<ComboboxSelected>>", self._on_interval_changed)

        self.refresh_btn = ttk.Button(
            ctrl_col,
            text="立即刷新",
            style="Accent.TButton",
            command=lambda: self.start_batch_refresh(force_refresh=True),
        )
        self.refresh_btn.pack(side=tk.LEFT, padx=(0, 6))

        ttk.Button(ctrl_col, text="Cookie设置", command=self._open_cookie_dialog).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(ctrl_col, text="导出CSV报告", command=self._export_csv).pack(side=tk.LEFT)

        # 2. Toolbar (2 compact rows: Tabs + Tools | Filter + Search)
        toolbar = ttk.Frame(self.root, style="Surface.TFrame", padding=(12, 8))
        toolbar.pack(fill=tk.X, padx=10, pady=(0, 6))

        toolbar_top = ttk.Frame(toolbar, style="Surface.TFrame")
        toolbar_top.pack(fill=tk.X)

        tab_frame = ttk.Frame(toolbar_top, style="Surface.TFrame")
        tab_frame.pack(side=tk.LEFT)

        self.tab_buttons: dict[str, ttk.Button] = {}
        for tab_key, label in (
            ("vanilla", "无涂装刀具 (★)"),
            ("positions", "我的持仓 (0)"),
            ("all", "全部关注"),
            ("custom", "其他涂装/饰品"),
        ):
            btn = ttk.Button(
                tab_frame,
                text=label,
                style="TabActive.TButton" if tab_key == self.active_tab else "Tab.TButton",
                command=lambda k=tab_key: self._switch_tab(k),
            )
            btn.pack(side=tk.LEFT, padx=(0, 6))
            self.tab_buttons[tab_key] = btn

        tool_btns = ttk.Frame(toolbar_top, style="Surface.TFrame")
        tool_btns.pack(side=tk.RIGHT)

        self.catalog_btn = ttk.Button(
            tool_btns,
            text="浏览/添加刀具涂装",
            style="Accent.TButton",
            command=self._open_knife_catalog_dialog,
        )
        self.catalog_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.rental_mgr_btn = ttk.Button(
            tool_btns,
            text="租金记录/管理",
            command=self._open_rental_dialog,
        )
        self.rental_mgr_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.batch_rent_btn = ttk.Button(
            tool_btns,
            text="批量抓取租金",
            command=self._start_batch_rental_fetch,
        )
        self.batch_rent_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.position_mgr_btn = ttk.Button(
            tool_btns,
            text="我的持仓/止损",
            command=self._open_position_dialog,
        )
        self.position_mgr_btn.pack(side=tk.LEFT)

        # Row 2: Quick filter + BUFF Search & Watchlist Actions
        toolbar_bot = ttk.Frame(toolbar, style="Surface.TFrame")
        toolbar_bot.pack(fill=tk.X, pady=(6, 0))

        filter_left = ttk.Frame(toolbar_bot, style="Surface.TFrame")
        filter_left.pack(side=tk.LEFT)
        ttk.Label(filter_left, text="列表筛选:", style="Muted.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        filter_entry = ttk.Entry(filter_left, textvariable=self.filter_var, width=18)
        filter_entry.pack(side=tk.LEFT)
        self.filter_var.trace_add("write", lambda *_: self._rebuild_table())

        search_frame = ttk.Frame(toolbar_bot, style="Surface.TFrame")
        search_frame.pack(side=tk.RIGHT)

        ttk.Label(search_frame, text="搜索添加:", style="Muted.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        self.search_entry = ttk.Entry(search_frame, textvariable=self.search_var, width=26)
        self.search_entry.pack(side=tk.LEFT, padx=(0, 6))
        self.search_entry.bind("<Return>", lambda _e: self._on_search_add())

        self.search_btn = ttk.Button(search_frame, text="搜索并添加", command=self._on_search_add)
        self.search_btn.pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(search_frame, text="移出选中", command=self._remove_selected_item).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(search_frame, text="恢复无涂装", command=self._restore_vanilla_defaults).pack(side=tk.LEFT)

        # 3. Main Split Pane (Top: Table, Bottom: Detail + Chart)
        paned = ttk.PanedWindow(self.root, orient=tk.VERTICAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 6))

        # Top Pane: Treeview Table
        table_card = ttk.Frame(paned, style="Surface.TFrame", padding=8)
        paned.add(table_card, weight=5)

        columns = (
            "name",
            "sell_min",
            "buy_max",
            "volume",
            "floor_90d",
            "downside_support",
            "daily_rent",
            "rent_advice",
            "position_status",
            "confidence",
            "updated",
        )
        self.tree = ttk.Treeview(table_card, columns=columns, show="headings", selectmode="browse")

        col_specs = [
            ("name", "饰品名称", 195, "w"),
            ("sell_min", "实时最低在售(¥)", 105, "e"),
            ("buy_max", "最高求购(¥)", 95, "e"),
            ("volume", "在售/求购量", 85, "center"),
            ("floor_90d", "预估3个月底价(¥)", 115, "e"),
            ("downside_support", "预估跌幅/支撑位", 135, "center"),
            ("daily_rent", "日租金(¥)", 82, "e"),
            ("rent_advice", "租买建议", 82, "center"),
            ("position_status", "持仓/止损", 125, "center"),
            ("confidence", "置信度", 135, "w"),
            ("updated", "更新时间", 120, "center"),
        ]
        for col_id, heading, width, anchor in col_specs:
            self.tree.heading(col_id, text=heading, command=lambda c=col_id: self._on_sort_column(c))
            self.tree.column(col_id, width=width, minwidth=65, anchor=anchor)

        self.tree.tag_configure("even", background="#0d1117")
        self.tree.tag_configure("odd", background="#121821")
        self.tree.tag_configure("high_risk", foreground="#ff7b72")
        self.tree.tag_configure("cached_row", foreground="#d29922")

        vsb = ttk.Scrollbar(table_card, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._on_tree_select())
        self.tree.bind("<Button-3>", self._show_context_menu)

        self.context_menu = tk.Menu(self.root, tearoff=0, bg=BG_ELEVATED, fg=TEXT_PRIMARY)
        self.context_menu.add_command(label="深度刷新此饰品（含盘口）", command=self._refresh_selected_deep)
        self.context_menu.add_command(label="录入 / 管理此饰品租金", command=self._open_rental_dialog)
        self.context_menu.add_command(label="录入 / 编辑持仓购入价", command=self._open_position_dialog)
        self.context_menu.add_command(label="在 BUFF 网页中打开", command=self._open_selected_in_browser)
        self.context_menu.add_separator()
        self.context_menu.add_command(label="从监控列表移除", command=self._remove_selected_item)

        # Bottom Pane: Left Chart (with 3 tabs + horizon/fee controls) + Right Chinese Summary & Metrics
        detail_pane = ttk.PanedWindow(paned, orient=tk.HORIZONTAL)
        paned.add(detail_pane, weight=6)

        chart_card = ttk.Frame(detail_pane, style="Surface.TFrame", padding=6)
        detail_pane.add(chart_card, weight=7)

        chart_top_bar = ttk.Frame(chart_card, style="Surface.TFrame", padding=(4, 2, 4, 6))
        chart_top_bar.pack(fill=tk.X)

        self.chart_tab_buttons: dict[str, ttk.Button] = {}
        for mode_key, mode_label in (
            ("forecast", "90天底价预估走势"),
            ("rent_vs_buy", "租买性价比对比"),
            ("position", "持仓止损与回本"),
        ):
            mbtn = ttk.Button(
                chart_top_bar,
                text=mode_label,
                style="TabActive.TButton" if mode_key == self.chart_mode else "Tab.TButton",
                command=lambda m=mode_key: self._switch_chart_mode(m),
            )
            mbtn.pack(side=tk.LEFT, padx=(0, 6))
            self.chart_tab_buttons[mode_key] = mbtn

        rv_ctrl = ttk.Frame(chart_top_bar, style="Surface.TFrame")
        rv_ctrl.pack(side=tk.RIGHT)
        ttk.Label(rv_ctrl, text="分析周期:", style="Muted.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        self.horizon_combo = ttk.Combobox(
            rv_ctrl,
            textvariable=self.horizon_var,
            values=["30天", "60天", "90天"],
            width=6,
            state="readonly",
        )
        self.horizon_combo.pack(side=tk.LEFT, padx=(0, 8))
        self.horizon_combo.bind("<<ComboboxSelected>>", self._on_rent_params_changed)

        ttk.Label(rv_ctrl, text="卖出费率:", style="Muted.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        self.fee_combo = ttk.Combobox(
            rv_ctrl,
            textvariable=self.fee_var,
            values=["0%", "1.5%", "2.0%", "2.5%", "3.0%", "5.0%"],
            width=6,
        )
        self.fee_combo.pack(side=tk.LEFT, padx=(0, 8))
        self.fee_combo.bind("<<ComboboxSelected>>", self._on_rent_params_changed)
        self.fee_combo.bind("<Return>", self._on_rent_params_changed)

        ttk.Checkbutton(
            rv_ctrl,
            text="优先长租价",
            variable=self.use_long_term_var,
            command=self._on_rent_params_changed,
        ).pack(side=tk.LEFT)

        self.chart_panel = ForecastChartPanel(chart_card)
        self.chart_panel.pack(fill=tk.BOTH, expand=True)

        info_card = ttk.Frame(detail_pane, style="Surface.TFrame", padding=12)
        detail_pane.add(info_card, weight=4)
        self._build_detail_info_panel(info_card)

        # 4. Bottom Status Bar
        status_bar = ttk.Frame(self.root, style="Root.TFrame", padding=(12, 2, 12, 8))
        status_bar.pack(fill=tk.X)

        ttk.Label(status_bar, textvariable=self.status_var, style="Status.TLabel").pack(side=tk.LEFT)

        self.progress_bar = ttk.Progressbar(
            status_bar,
            variable=self.progress_var,
            maximum=100.0,
            length=160,
            mode="determinate",
        )
        self.progress_bar.pack(side=tk.RIGHT, padx=(10, 0))

        self.rate_label = ttk.Label(status_bar, textvariable=self.rate_status_var, style="RateOk.TLabel")
        self.rate_label.pack(side=tk.RIGHT, padx=(10, 4))

    def _build_detail_info_panel(self, parent: ttk.Frame) -> None:
        self.detail_title_var = tk.StringVar(value="未选择饰品")
        self.detail_sub_var = tk.StringVar(value="请在上方列表点击任意饰品查看详细预测指标")

        ttk.Label(parent, textvariable=self.detail_title_var, style="SectionTitle.TLabel").pack(anchor="w")
        ttk.Label(parent, textvariable=self.detail_sub_var, style="Muted.TLabel", wraplength=410).pack(
            anchor="w", pady=(2, 8)
        )

        # 2x3 KPI grid
        kpi_grid = ttk.Frame(parent, style="Surface.TFrame")
        kpi_grid.pack(fill=tk.X, pady=(0, 8))
        for col in range(2):
            kpi_grid.columnconfigure(col, weight=1, uniform="kpi")

        self.kpi_vars: dict[str, tk.StringVar] = {}
        self.kpi_labels: dict[str, ttk.Label] = {}
        specs = [
            ("sell_min", "实时最低在售", "KpiVal.TLabel"),
            ("buy_max", "最高求购 / 盘口价差", "KpiVal.TLabel"),
            ("steam", "Steam参考价 / 折价率", "KpiVal.TLabel"),
            ("floor_90d", "预估3个月底价 (下行风险)", "KpiRed.TLabel"),
            ("median_high", "预估3个月中位 / 上沿", "KpiGreen.TLabel"),
            ("support_conf", "关键支撑位 / 置信度", "KpiAmber.TLabel"),
        ]
        for idx, (key, title, val_style) in enumerate(specs):
            r, c = divmod(idx, 2)
            box = ttk.Frame(kpi_grid, style="Card.TFrame", padding=(8, 6))
            box.grid(row=r, column=c, sticky="nsew", padx=(0 if c == 0 else 4, 4 if c == 0 else 0), pady=3)
            ttk.Label(box, text=title, style="KpiTitle.TLabel").pack(anchor="w")
            var = tk.StringVar(value="--")
            lbl = ttk.Label(box, textvariable=var, style=val_style)
            lbl.pack(anchor="w", pady=(2, 0))
            self.kpi_vars[key] = var
            self.kpi_labels[key] = lbl

        # Action buttons for selected item
        action_row = ttk.Frame(parent, style="Surface.TFrame")
        action_row.pack(fill=tk.X, pady=(4, 8))
        self.deep_refresh_btn = ttk.Button(
            action_row,
            text="深度刷新此饰品(含盘口)",
            command=self._refresh_selected_deep,
        )
        self.deep_refresh_btn.pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(action_row, text="录入租金", command=self._open_rental_dialog).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(action_row, text="录入购入价", command=self._open_position_dialog).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(action_row, text="在BUFF网页打开", command=self._open_selected_in_browser).pack(side=tk.LEFT)

        # Rent-vs-Buy comparison summary card
        rv_card = ttk.Frame(parent, style="Card.TFrame", padding=(10, 6))
        rv_card.pack(fill=tk.X, pady=(0, 6))

        rv_header = ttk.Frame(rv_card, style="Card.TFrame")
        rv_header.pack(fill=tk.X)
        ttk.Label(rv_header, text="租买性价比对比评估", style="KpiTitle.TLabel").pack(side=tk.LEFT)
        self.rv_verdict_var = tk.StringVar(value="未录入租金")
        self.rv_verdict_label = ttk.Label(rv_header, textvariable=self.rv_verdict_var, style="KpiAmber.TLabel")
        self.rv_verdict_label.pack(side=tk.RIGHT)

        self.rv_cost_var = tk.StringVar(value="请点击“录入租金”记录日租金")
        self.rv_metrics_var = tk.StringVar(value="年化租售比: --  |  盈亏平衡跌幅: --")
        self.rv_horizons_var = tk.StringVar(value="30/60/90天对比: --")

        ttk.Label(rv_card, textvariable=self.rv_cost_var, style="KpiVal.TLabel").pack(anchor="w", pady=(3, 1))
        ttk.Label(rv_card, textvariable=self.rv_metrics_var, style="KpiTitle.TLabel").pack(anchor="w")
        ttk.Label(rv_card, textvariable=self.rv_horizons_var, style="KpiTitle.TLabel", wraplength=400).pack(
            anchor="w", pady=(1, 0)
        )

        # Position PnL & Stop-loss summary card
        pos_card = ttk.Frame(parent, style="Card.TFrame", padding=(10, 6))
        pos_card.pack(fill=tk.X, pady=(0, 6))

        pos_header = ttk.Frame(pos_card, style="Card.TFrame")
        pos_header.pack(fill=tk.X)
        ttk.Label(pos_header, text="持仓盈亏与止损评估", style="KpiTitle.TLabel").pack(side=tk.LEFT)
        self.pos_signal_var = tk.StringVar(value="未录入持仓")
        self.pos_signal_label = ttk.Label(pos_header, textvariable=self.pos_signal_var, style="KpiAmber.TLabel")
        self.pos_signal_label.pack(side=tk.RIGHT)

        self.pos_pnl_var = tk.StringVar(value="点击“录入购入价”可测算BUFF/RMB回本价与止损")
        self.pos_breakeven_var = tk.StringVar(value="BUFF保本: --  |  RMB回本: --")
        self.pos_stop_var = tk.StringVar(value="参考止损价: --  |  趋势: --")

        ttk.Label(pos_card, textvariable=self.pos_pnl_var, style="KpiVal.TLabel").pack(anchor="w", pady=(3, 1))
        ttk.Label(pos_card, textvariable=self.pos_breakeven_var, style="KpiTitle.TLabel").pack(anchor="w")
        ttk.Label(pos_card, textvariable=self.pos_stop_var, style="KpiTitle.TLabel", wraplength=400).pack(
            anchor="w", pady=(1, 0)
        )

        ttk.Label(parent, text="预测 / 租买 / 止损决策说明", style="SectionTitle.TLabel").pack(anchor="w", pady=(2, 4))

        self.summary_text = tk.Text(
            parent,
            height=5,
            wrap="word",
            bg=BG_ROOT,
            fg=TEXT_PRIMARY,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            font=UI_FONT,
            padx=8,
            pady=6,
            state="disabled",
        )
        self.summary_text.pack(fill=tk.BOTH, expand=True)

    # ------------------------------------------------------------------
    # Data Loading & Table Management
    # ------------------------------------------------------------------

    def _load_cached_snapshots(self) -> None:
        for item in self.watchlist:
            snap = self.storage.get_latest_snapshot(item.goods_id)
            if snap is not None:
                self.snapshots[item.goods_id] = snap
                self.forecasts[item.goods_id] = predict_3m_floor(snap)

    def _visible_items(self) -> list[ItemInfo]:
        q = self.filter_var.get().strip().lower()
        items: list[ItemInfo] = []
        for item in self.watchlist:
            if self.active_tab == "vanilla" and not item.is_vanilla:
                continue
            if self.active_tab == "positions" and item.goods_id not in self.positions:
                continue
            if self.active_tab == "custom" and item.is_vanilla:
                continue
            if q:
                hay = f"{item.goods_id} {item.name_cn} {item.name_en} {item.category}".lower()
                if q not in hay:
                    continue
            items.append(item)

        items.sort(key=self._sort_key_for_item, reverse=self.sort_reverse)
        return items

    def _selected_horizon_days(self) -> int:
        raw = self.horizon_var.get().replace("天", "").strip()
        try:
            val = int(raw)
            return val if val in (30, 60, 90) else 90
        except ValueError:
            return 90

    def _selected_sell_fee_rate(self) -> float:
        raw = self.fee_var.get().replace("%", "").strip()
        try:
            pct = float(raw)
        except ValueError:
            pct = 2.5
        pct = max(0.0, min(25.0, pct))
        return pct / 100.0

    def _recompute_rental_analyses(self, goods_id: int | None = None) -> None:
        fee_rate = self._selected_sell_fee_rate()
        use_long = bool(self.use_long_term_var.get())
        target_ids = [goods_id] if goods_id is not None else list(self.items_by_id.keys())
        for gid in target_ids:
            snap = self.snapshots.get(gid)
            fc = self.forecasts.get(gid)
            rental = self.rentals.get(gid)
            if snap is not None and fc is not None and rental is not None:
                self.rent_analyses[gid] = analyze_rent_vs_buy(
                    snapshot=snap,
                    forecast=fc,
                    rental=rental,
                    horizon_days=90,
                    sell_fee_rate=fee_rate,
                    use_long_term_rent=use_long,
                )
            else:
                self.rent_analyses.pop(gid, None)

    def _current_item_analysis(self, goods_id: int) -> RentVsBuyAnalysis | None:
        snap = self.snapshots.get(goods_id)
        fc = self.forecasts.get(goods_id)
        rental = self.rentals.get(goods_id)
        if snap is None or fc is None or rental is None:
            return None
        return analyze_rent_vs_buy(
            snapshot=snap,
            forecast=fc,
            rental=rental,
            horizon_days=self._selected_horizon_days(),
            sell_fee_rate=self._selected_sell_fee_rate(),
            use_long_term_rent=bool(self.use_long_term_var.get()),
        )

    def _recompute_position_analyses(self, goods_id: int | None = None) -> None:
        target_ids = [goods_id] if goods_id is not None else list(self.items_by_id.keys())
        for gid in target_ids:
            snap = self.snapshots.get(gid)
            fc = self.forecasts.get(gid)
            pos = self.positions.get(gid)
            if snap is not None and fc is not None and pos is not None:
                self.position_analyses[gid] = analyze_position(
                    position=pos,
                    snapshot=snap,
                    forecast=fc,
                )
            else:
                self.position_analyses.pop(gid, None)

    def _switch_chart_mode(self, mode: str) -> None:
        self.chart_mode = mode
        for key, btn in self.chart_tab_buttons.items():
            btn.configure(style="TabActive.TButton" if key == mode else "Tab.TButton")
        if self.selected_goods_id is not None:
            self._render_detail_panel(self.selected_goods_id)
        else:
            self.chart_panel.clear()

    def _on_rent_params_changed(self, _event: Any = None) -> None:
        self._recompute_rental_analyses()
        self._rebuild_table()
        if self.selected_goods_id is not None:
            self._render_detail_panel(self.selected_goods_id)

    def _open_rental_dialog(self) -> None:
        dlg = RentalRecordDialog(
            self.root,
            storage=self.storage,
            watchlist=self.watchlist,
            preselect_goods_id=self.selected_goods_id,
            rental_client=self.rental_client,
        )
        self.root.wait_window(dlg)
        if dlg.changed:
            self.rentals = self.storage.get_latest_rental_map()
            self._recompute_rental_analyses()
            self._rebuild_table()
            if self.selected_goods_id is not None:
                self._render_detail_panel(self.selected_goods_id)
            self.status_var.set("已更新饰品租金记录并重新计算租买性价比对比")

    def _open_position_dialog(self) -> None:
        dlg = PositionDialog(
            self.root,
            storage=self.storage,
            watchlist=self.watchlist,
            preselect_goods_id=self.selected_goods_id,
        )
        self.root.wait_window(dlg)
        if dlg.changed:
            self.positions = self.storage.get_active_position_map()
            self._recompute_position_analyses()
            self._refresh_tab_counts()
            self._rebuild_table()
            if self.selected_goods_id is not None:
                self._render_detail_panel(self.selected_goods_id)
            self.status_var.set("已更新持仓购入记录并重新计算BUFF回本与止损分析")

    def _start_batch_rental_fetch(self) -> None:
        if self._is_fetching_rentals or self._closing:
            return
        targets = self._visible_items() or list(self.watchlist)
        if not targets:
            self.status_var.set("当前列表为空，无法抓取租金")
            return

        self._is_fetching_rentals = True
        self.batch_rent_btn.configure(state="disabled")
        self.progress_var.set(0.0)
        self.status_var.set(f"正在从网易BUFF实时抓取 {len(targets)} 个饰品出租日租金...")

        def worker() -> None:
            ok_count = 0
            gated_msg = ""

            def on_step(idx: int, total: int, item: ItemInfo, rec: RentalRecord | None, msg: str) -> None:
                nonlocal ok_count, gated_msg
                if rec is not None:
                    ok_count += 1
                elif "需要登录" in msg or "限流" in msg or "429" in msg:
                    gated_msg = msg
                self._queue.put(("rent_progress", (idx, total, item, rec, msg)))

            self.rental_client.fetch_live_rentals(
                items=targets,
                save_to_storage=True,
                force_refresh=True,
                progress_callback=on_step,
            )
            self._queue.put(("rent_batch_done", (ok_count, len(targets), gated_msg)))

        threading.Thread(target=worker, daemon=True).start()

    def _sort_key_for_item(self, item: ItemInfo) -> Any:
        snap = self.snapshots.get(item.goods_id)
        fc = self.forecasts.get(item.goods_id)
        rental = self.rentals.get(item.goods_id)
        rv = self.rent_analyses.get(item.goods_id)
        pa = self.position_analyses.get(item.goods_id)
        col = self.sort_col

        if col == "name":
            return item.name_cn
        if col == "sell_min":
            return snap.sell_min_price if snap else -1.0
        if col == "buy_max":
            return snap.buy_max_price if snap else -1.0
        if col == "volume":
            return snap.sell_num if snap else -1
        if col == "floor_90d":
            return fc.predicted_floor_90d if fc else -1.0
        if col == "downside_support":
            return fc.downside_risk_pct if fc else -1.0
        if col == "daily_rent":
            if rental is None:
                return -1.0
            return select_effective_daily_rent(rental, 90, bool(self.use_long_term_var.get()))
        if col == "rent_advice":
            return rv.recommendation_score if rv else -999.0
        if col == "position_status":
            return pa.risk_score if pa else -1.0
        if col == "confidence":
            return fc.confidence if fc else ""
        if col == "updated":
            return snap.fetched_at if snap else 0
        return item.goods_id

    def _on_sort_column(self, col: str) -> None:
        if self.sort_col == col:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_col = col
            self.sort_reverse = col != "name"
        self._rebuild_table()

    def _refresh_tab_counts(self) -> None:
        total = len(self.watchlist)
        vanilla = sum(1 for it in self.watchlist if it.is_vanilla)
        pos_cnt = sum(1 for it in self.watchlist if it.goods_id in self.positions)
        custom = total - vanilla
        self.tab_buttons["vanilla"].configure(text=f"无涂装刀具 ({vanilla})")
        self.tab_buttons["positions"].configure(text=f"我的持仓 ({pos_cnt})")
        self.tab_buttons["all"].configure(text=f"全部关注 ({total})")
        self.tab_buttons["custom"].configure(text=f"其他涂装/饰品 ({custom})")

    def _switch_tab(self, tab_key: str) -> None:
        self.active_tab = tab_key
        for key, btn in self.tab_buttons.items():
            btn.configure(style="TabActive.TButton" if key == tab_key else "Tab.TButton")
        self._rebuild_table()

    @staticmethod
    def _format_updated_cell(snap: MarketSnapshot) -> str:
        t_str = _fmt_time(snap.fetched_at)
        if not snap.is_live or snap.price_source == "sqlite_cache":
            return f"缓存 {t_str}"
        if snap.price_source == "waxpeer_live":
            return f"备用实盘 {t_str}"
        return f"BUFF实时 {t_str}"

    def _row_values(self, item: ItemInfo) -> tuple[str, ...]:
        snap = self.snapshots.get(item.goods_id)
        fc = self.forecasts.get(item.goods_id)
        rental = self.rentals.get(item.goods_id)
        rv = self.rent_analyses.get(item.goods_id)
        pos = self.positions.get(item.goods_id)
        pa = self.position_analyses.get(item.goods_id)
        display_name = item.name_cn

        if rental is not None:
            eff_rent = select_effective_daily_rent(rental, 90, bool(self.use_long_term_var.get()))
            rent_txt = f"¥{eff_rent:.2f}/天"
        else:
            rent_txt = "未记录"
        advice_txt = rv.recommendation if rv is not None else "-"

        if pa is not None:
            pos_txt = f"{pa.unrealized_pnl_pct:+.1f}% {pa.action_signal}"
        elif pos is not None:
            pos_txt = f"买¥{pos.buy_price:,.0f}"
        else:
            pos_txt = "-"

        if snap is None or fc is None:
            return (display_name, "待刷新", "--", "--", "--", "--", rent_txt, advice_txt, pos_txt, "--", "--")

        downside_txt = f"-{fc.downside_risk_pct:.1f}% / {_fmt_cny(fc.support_level)}"
        vol_txt = f"{snap.sell_num} / {snap.buy_num}" if (snap.sell_num or snap.buy_num) else "0 / 0"
        return (
            display_name,
            _fmt_cny(snap.sell_min_price),
            _fmt_cny(snap.buy_max_price),
            vol_txt,
            _fmt_cny(fc.predicted_floor_90d),
            downside_txt,
            rent_txt,
            advice_txt,
            pos_txt,
            fc.confidence,
            self._format_updated_cell(snap),
        )

    def _row_tags(self, idx: int, snap: MarketSnapshot | None, fc: ForecastResult | None) -> tuple[str, ...]:
        tags = ["even" if idx % 2 == 0 else "odd"]
        if snap is not None and (not snap.is_live or snap.price_source == "sqlite_cache"):
            tags.append("cached_row")
        elif fc is not None and fc.downside_risk_pct >= 15.0:
            tags.append("high_risk")
        return tuple(tags)

    def _rebuild_table(self) -> None:
        prev_selected = self.selected_goods_id
        for iid in self.tree.get_children():
            self.tree.delete(iid)

        for idx, item in enumerate(self._visible_items()):
            snap = self.snapshots.get(item.goods_id)
            fc = self.forecasts.get(item.goods_id)
            self.tree.insert(
                "",
                "end",
                iid=str(item.goods_id),
                values=self._row_values(item),
                tags=self._row_tags(idx, snap, fc),
            )

        if prev_selected is not None and self.tree.exists(str(prev_selected)):
            self.tree.selection_set(str(prev_selected))
            self.tree.see(str(prev_selected))

    def _update_single_row(self, goods_id: int) -> None:
        item = self.items_by_id.get(goods_id)
        if item is None:
            return
        iid = str(goods_id)
        if self.tree.exists(iid):
            snap = self.snapshots.get(goods_id)
            fc = self.forecasts.get(goods_id)
            idx = self.tree.index(iid)
            self.tree.item(iid, values=self._row_values(item), tags=self._row_tags(idx, snap, fc))

    # ------------------------------------------------------------------
    # Detail Panel & Chart Updates
    # ------------------------------------------------------------------

    def _on_tree_select(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        goods_id = int(sel[0])
        self.selected_goods_id = goods_id
        self._render_detail_panel(goods_id)

    def _render_detail_panel(self, goods_id: int) -> None:
        item = self.items_by_id.get(goods_id)
        if item is None:
            return
        snap = self.snapshots.get(goods_id)
        fc = self.forecasts.get(goods_id)

        badge = "★ 无涂装系列" if item.is_vanilla else item.category
        self.detail_title_var.set(f"{item.name_cn}  ({badge})")

        if snap is None or fc is None:
            self.detail_sub_var.set(f"{item.name_en}  |  BUFF Goods ID: {item.goods_id}  |  状态: 待刷新")
            for var in self.kpi_vars.values():
                var.set("--")
            self.rv_verdict_var.set("待刷新价格")
            self.rv_verdict_label.configure(style="KpiAmber.TLabel")
            self.rv_cost_var.set("等待行情刷新后计算租买对比")
            self.rv_metrics_var.set("年化租售比: --  |  盈亏平衡跌幅: --")
            self.rv_horizons_var.set("30/60/90天对比: --")
            self.pos_signal_var.set("待刷新价格")
            self.pos_signal_label.configure(style="KpiAmber.TLabel")
            self.pos_pnl_var.set("等待行情刷新后计算持仓盈亏与止损")
            self.pos_breakeven_var.set("BUFF保本: --  |  RMB回本: --")
            self.pos_stop_var.set("参考止损价: --  |  趋势: --")
            self._set_summary_text("暂无该饰品的实时行情缓存，请点击右上角“立即刷新”或下方“深度刷新此饰品”。")
            if self.chart_mode == "rent_vs_buy":
                self.chart_panel.update_rent_vs_buy_chart(None, item.name_cn)
            elif self.chart_mode == "position":
                self.chart_panel.update_position_chart(None, None, item.name_cn)
            else:
                self.chart_panel.update_chart(None, None, item.name_cn)
            return

        src_desc = _describe_price_source(snap)
        self.detail_sub_var.set(
            f"{item.name_en}  |  ID: {item.goods_id}  |  来源: {src_desc} ({_fmt_time(snap.fetched_at)})"
        )

        spread_pct = (
            ((snap.sell_min_price - snap.buy_max_price) / snap.sell_min_price) * 100.0
            if snap.sell_min_price > 0 and snap.buy_max_price > 0
            else 0.0
        )
        self.kpi_vars["sell_min"].set(f"{_fmt_cny(snap.sell_min_price)}  (在售 {snap.sell_num})")
        if snap.buy_max_price > 0:
            self.kpi_vars["buy_max"].set(f"{_fmt_cny(snap.buy_max_price)}  (价差 {spread_pct:.1f}%)")
        else:
            self.kpi_vars["buy_max"].set("-- (备用实盘无求购盘口)")

        if snap.steam_price_cny and snap.steam_price_cny > 0 and snap.sell_min_price > 0:
            ratio = snap.sell_min_price / snap.steam_price_cny * 100.0
            self.kpi_vars["steam"].set(f"{_fmt_cny(snap.steam_price_cny)}  (约{ratio:.0f}%)")
        else:
            self.kpi_vars["steam"].set("--")

        self.kpi_vars["floor_90d"].set(f"{_fmt_cny(fc.predicted_floor_90d)}  (-{fc.downside_risk_pct:.1f}%)")
        sign = "+" if fc.expected_change_pct >= 0 else ""
        self.kpi_vars["median_high"].set(
            f"{_fmt_cny(fc.predicted_median_90d)} ({sign}{fc.expected_change_pct:.1f}%) / {_fmt_cny(fc.predicted_high_90d)}"
        )
        self.kpi_vars["support_conf"].set(f"{_fmt_cny(fc.support_level)}  |  {fc.confidence}")

        rental = self.rentals.get(goods_id)
        analysis = self._current_item_analysis(goods_id)
        if rental is not None and analysis is not None:
            if analysis.recommendation in ("建议租赁", "偏建议租赁"):
                self.rv_verdict_label.configure(style="KpiGreen.TLabel")
            elif analysis.recommendation == "租买接近":
                self.rv_verdict_label.configure(style="KpiAmber.TLabel")
            else:
                self.rv_verdict_label.configure(style="KpiRed.TLabel")
            self.rv_verdict_var.set(f"{analysis.recommendation} (评分 {analysis.recommendation_score:+.0f})")
            self.rv_cost_var.set(
                f"{analysis.horizon_days}天总租金 {_fmt_cny(analysis.total_rent_cost)}  vs  "
                f"底价买入成本 {_fmt_cny(analysis.buy_downside_cost)}"
            )
            be_days = f"{analysis.breakeven_days_at_floor:.0f}天" if analysis.breakeven_days_at_floor is not None else "--"
            self.rv_metrics_var.set(
                f"生效日租 ¥{analysis.effective_daily_rent:.2f}/天 ({rental.platform})  |  "
                f"年化租售比 {analysis.annualized_rent_yield_pct:.1f}%  |  "
                f"盈亏平衡跌幅 {analysis.breakeven_drop_pct:.1f}% (底价平衡 {be_days})"
            )
            multi = compare_horizons(
                snapshot=snap,
                forecast=fc,
                rental=rental,
                horizons=(30, 60, 90),
                sell_fee_rate=self._selected_sell_fee_rate(),
                use_long_term_rent=bool(self.use_long_term_var.get()),
            )
            self.rv_horizons_var.set(
                "30/60/90天结论: " + "  |  ".join(f"{a.horizon_days}天:{a.recommendation}" for a in multi)
            )
        else:
            self.rv_verdict_var.set("未录入租金")
            self.rv_verdict_label.configure(style="KpiAmber.TLabel")
            self.rv_cost_var.set("请点击“录入租金”填写日租/长租价格")
            self.rv_metrics_var.set("年化租售比: --  |  盈亏平衡跌幅: --")
            self.rv_horizons_var.set("30/60/90天对比: --")

        pos_rec = self.positions.get(goods_id)
        pos_analysis = self.position_analyses.get(goods_id)
        if pos_rec is not None and pos_analysis is None:
            pos_analysis = analyze_position(pos_rec, snap, fc)
            self.position_analyses[goods_id] = pos_analysis

        if pos_analysis is not None:
            if pos_analysis.action_signal in ("上涨持有", "浮盈持有"):
                self.pos_signal_label.configure(style="KpiGreen.TLabel")
            elif pos_analysis.action_signal in ("回调观望", "警惕下跌趋势"):
                self.pos_signal_label.configure(style="KpiAmber.TLabel")
            else:
                self.pos_signal_label.configure(style="KpiRed.TLabel")
            self.pos_signal_var.set(f"{pos_analysis.action_signal} (风险 {pos_analysis.risk_score:.0f})")
            buy_max_net = (
                f" | 求购即出 {_fmt_cny(pos_analysis.net_proceeds_buy_max)}"
                if pos_analysis.net_proceeds_buy_max > 0
                else ""
            )
            self.pos_pnl_var.set(
                f"买入 ¥{pos_analysis.buy_price * pos_analysis.quantity:,.1f} → "
                f"现净到手 {_fmt_cny(pos_analysis.net_proceeds_sell_min)} "
                f"({pos_analysis.unrealized_pnl_cny:+.1f} / {pos_analysis.unrealized_pnl_pct:+.1f}%){buy_max_net}"
            )
            self.pos_breakeven_var.set(
                f"BUFF保本 ¥{pos_analysis.buff_breakeven_price:,.1f}  |  "
                f"RMB回本 ¥{pos_analysis.rmb_breakeven_price:,.1f} "
                f"(还需涨 {pos_analysis.needed_gain_to_rmb_breakeven_pct:.1f}%)"
            )
            self.pos_stop_var.set(
                f"参考止损价 ¥{pos_analysis.stop_loss_price:,.1f}  |  "
                f"{pos_analysis.trend_status} (连跌{pos_analysis.consecutive_down_days}天)  |  "
                f"{pos_analysis.estimated_stop_window}"
            )
        else:
            self.pos_signal_var.set("未录入持仓")
            self.pos_signal_label.configure(style="KpiAmber.TLabel")
            self.pos_pnl_var.set("点击“录入购入价”可测算BUFF/RMB回本价与止损")
            self.pos_breakeven_var.set("BUFF保本: --  |  RMB回本: --")
            self.pos_stop_var.set("参考止损价: --  |  趋势: --")

        summary_lines = []
        if pos_analysis is not None:
            summary_lines.append(f"【持仓止损分析】{pos_analysis.summary_text}")
        if analysis is not None:
            summary_lines.append(f"【租买决策建议】{analysis.summary_text}")
        summary_lines.extend([
            f"【实时性状态】{src_desc}（采集时间：{datetime.fromtimestamp(snap.fetched_at).strftime('%Y-%m-%d %H:%M:%S') if snap.fetched_at > 0 else '--'}）"
            + (f"；异常说明：{snap.live_error}" if snap.live_error else ""),
            f"【预测模型】{fc.method_summary}",
            f"【数据来源】{snap.data_note or '实时公开盘口'}",
            "【风险提示】“预估3个月底价”基于未来90天模拟运行最小值的低分位与历史/盘口支撑位综合测算，仅作量化参考，不构成交易建议。",
        ])
        self._set_summary_text("\n\n".join(summary_lines))
        if self.chart_mode == "rent_vs_buy":
            self.chart_panel.update_rent_vs_buy_chart(analysis, item.name_cn)
        elif self.chart_mode == "position":
            self.chart_panel.update_position_chart(pos_analysis, fc, item.name_cn)
        else:
            self.chart_panel.update_chart(snap, fc, item.name_cn)

    def _set_summary_text(self, content: str) -> None:
        self.summary_text.configure(state="normal")
        self.summary_text.delete("1.0", tk.END)
        self.summary_text.insert("1.0", content)
        self.summary_text.configure(state="disabled")

    # ------------------------------------------------------------------
    # Background Refresh, Catalog Picker & Search Workers
    # ------------------------------------------------------------------

    def start_batch_refresh(self, force_refresh: bool = False) -> None:
        """Start a non-blocking background refresh of all watchlist items."""
        if self._is_refreshing or self._closing:
            return
        targets = list(self.watchlist)
        if not targets:
            self.status_var.set("监控列表为空，请先添加饰品或点击“恢复无涂装”")
            return

        self._is_refreshing = True
        self.refresh_btn.configure(state="disabled")
        self.progress_var.set(0.0)
        self.status_var.set(f"正在联网刷新 {len(targets)} 个饰品实时价格...")
        self.live_badge_var.set("● 正在连接实时数据源...")
        self.live_badge_label.configure(style="LivePending.TLabel")

        def worker() -> None:
            ok_count = 0
            err_count = 0
            last_err = ""
            total = len(targets)

            for idx, item in enumerate(targets, start=1):
                if self._stop_event.is_set():
                    break
                try:
                    deep = item.goods_id == self.selected_goods_id
                    snap = self.client.fetch_market_snapshot(
                        item.goods_id,
                        include_orderbook=deep,
                        force_refresh=force_refresh,
                    )
                    fc = predict_3m_floor(snap)
                    ok_count += 1
                    self._queue.put(("progress", (idx, total, item, snap, fc)))
                except Exception as exc:
                    err_count += 1
                    last_err = str(exc)
                    self._queue.put(("progress_err", (idx, total, item, last_err)))

            self._queue.put(("refresh_done", (ok_count, err_count, last_err)))

        threading.Thread(target=worker, daemon=True).start()

    def _refresh_selected_deep(self) -> None:
        if self.selected_goods_id is None or self._closing:
            return
        goods_id = self.selected_goods_id
        item = self.items_by_id.get(goods_id)
        if item is None:
            return

        self.status_var.set(f"正在深度刷新 {item.name_cn}（含前10档买卖盘口）...")
        self.deep_refresh_btn.configure(state="disabled")

        def worker() -> None:
            try:
                snap = self.client.fetch_market_snapshot(
                    goods_id,
                    include_orderbook=True,
                    force_refresh=True,
                )
                fc = predict_3m_floor(snap)
                self._queue.put(("item_refreshed", (item, snap, fc)))
            except Exception as exc:
                self._queue.put(("item_error", (item, str(exc))))

        threading.Thread(target=worker, daemon=True).start()

    def _open_knife_catalog_dialog(self) -> None:
        dlg = KnifeCatalogDialog(self.root)
        self.root.wait_window(dlg)
        if dlg.selected_items:
            self._add_items_and_fetch(dlg.selected_items)

    def _on_search_add(self) -> None:
        query = self.search_var.get().strip()
        if not query:
            messagebox.showinfo("提示", "请输入饰品中文/英文名称、BUFF goods_id 或商品链接。", parent=self.root)
            return

        self.search_btn.configure(state="disabled")
        self.status_var.set(f"正在搜索饰品“{query}”...")

        def worker() -> None:
            try:
                items = self.client.search_items(query, limit=30, enrich_live=True)
                self._queue.put(("search_results", (query, items)))
            except Exception as exc:
                self._queue.put(("search_error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _handle_search_results(self, query: str, items: list[ItemInfo]) -> None:
        self.search_btn.configure(state="normal")
        if not items:
            self.status_var.set(f"未找到与“{query}”匹配的饰品")
            messagebox.showinfo(
                "未找到匹配饰品",
                "未查询到匹配饰品。\n\n"
                "提示：您可以：\n"
                "• 点击工具栏“浏览/添加刀具涂装”直接按刀具与涂装挑选\n"
                "• 输入中文饰品名（如 蝴蝶刀 渐变大理石、爪子刀 噩梦之夜、AK-47 红线）\n"
                "• 直接输入 BUFF goods_id 或 BUFF 商品链接（如 42530）",
                parent=self.root,
            )
            return

        chosen: list[ItemInfo]
        if len(items) == 1:
            chosen = items
        else:
            dlg = SearchResultsDialog(self.root, query, items)
            self.root.wait_window(dlg)
            chosen = dlg.selected_items

        if not chosen:
            self.status_var.set("已取消添加搜索结果")
            return

        self._add_items_and_fetch(chosen)

    def _add_items_and_fetch(self, chosen: list[ItemInfo]) -> None:
        for item in chosen:
            self.storage.add_to_watchlist(item)

        self.watchlist = self.storage.get_watchlist()
        self.items_by_id = {it.goods_id: it for it in self.watchlist}
        self._refresh_tab_counts()

        first = chosen[0]
        if not first.is_vanilla and self.active_tab == "vanilla":
            self._switch_tab("all")
        elif first.is_vanilla and self.active_tab == "custom":
            self._switch_tab("all")
        else:
            self._rebuild_table()

        self.selected_goods_id = first.goods_id
        if self.tree.exists(str(first.goods_id)):
            self.tree.selection_set(str(first.goods_id))
            self.tree.see(str(first.goods_id))

        self.status_var.set(f"已添加 {len(chosen)} 个饰品，正在联网获取实时价格与预测...")

        def fetch_new() -> None:
            for item in chosen:
                if self._stop_event.is_set():
                    break
                try:
                    snap = self.client.fetch_market_snapshot(
                        item.goods_id,
                        include_orderbook=(item.goods_id == first.goods_id),
                        force_refresh=True,
                    )
                    fc = predict_3m_floor(snap)
                    self._queue.put(("item_refreshed", (item, snap, fc)))
                except Exception as exc:
                    self._queue.put(("item_error", (item, str(exc))))

        threading.Thread(target=fetch_new, daemon=True).start()

    # ------------------------------------------------------------------
    # Queue Polling & Auto-refresh Timer
    # ------------------------------------------------------------------

    def _poll_queue(self) -> None:
        if self._closing:
            return
        try:
            while True:
                msg_type, payload = self._queue.get_nowait()
                if msg_type == "progress":
                    idx, total, item, snap, fc = payload
                    self.snapshots[item.goods_id] = snap
                    self.forecasts[item.goods_id] = fc
                    self._recompute_rental_analyses(item.goods_id)
                    self._recompute_position_analyses(item.goods_id)
                    self._update_single_row(item.goods_id)
                    if self.selected_goods_id == item.goods_id:
                        self._render_detail_panel(item.goods_id)
                    self.progress_var.set((idx / max(1, total)) * 100.0)
                    src_tag = _describe_price_source(snap)
                    self.status_var.set(f"正在刷新 ({idx}/{total}) [{src_tag}]: {item.name_cn}")

                elif msg_type == "progress_err":
                    idx, total, item, err_msg = payload
                    self.progress_var.set((idx / max(1, total)) * 100.0)
                    self.status_var.set(f"刷新失败 ({idx}/{total}) {item.name_cn}: {err_msg}")

                elif msg_type == "refresh_done":
                    ok_count, err_count, last_err = payload
                    self._is_refreshing = False
                    self.refresh_btn.configure(state="normal")
                    self._recompute_rental_analyses()
                    self._recompute_position_analyses()
                    self._rebuild_table()
                    if self.selected_goods_id is not None:
                        self._render_detail_panel(self.selected_goods_id)
                    self._reset_countdown()
                    now_str = datetime.now().strftime("%H:%M:%S")
                    if err_count == 0:
                        self.status_var.set(f"刷新完成 ({ok_count} 项) · 更新时间 {now_str}")
                    else:
                        self.status_var.set(f"刷新完成：成功 {ok_count} 项，失败 {err_count} 项 ({last_err})")

                elif msg_type == "item_refreshed":
                    item, snap, fc = payload
                    self.deep_refresh_btn.configure(state="normal")
                    self.snapshots[item.goods_id] = snap
                    self.forecasts[item.goods_id] = fc
                    self._recompute_rental_analyses(item.goods_id)
                    self._recompute_position_analyses(item.goods_id)
                    self._update_single_row(item.goods_id)
                    if self.selected_goods_id == item.goods_id:
                        self._render_detail_panel(item.goods_id)
                    self.status_var.set(f"已更新 {item.name_cn} [{_describe_price_source(snap)}] 与 3 个月底价预测")

                elif msg_type == "rent_progress":
                    idx, total, item, rec, msg = payload
                    self.progress_var.set((idx / max(1, total)) * 100.0)
                    if rec is not None:
                        self.rentals[item.goods_id] = rec
                        self._recompute_rental_analyses(item.goods_id)
                        self._update_single_row(item.goods_id)
                        if self.selected_goods_id == item.goods_id:
                            self._render_detail_panel(item.goods_id)
                    self.status_var.set(f"抓取租金 ({idx}/{total}) {item.name_cn}: {msg}")

                elif msg_type == "rent_batch_done":
                    ok_cnt, total_cnt, gated_msg = payload
                    self._is_fetching_rentals = False
                    self.batch_rent_btn.configure(state="normal")
                    self._recompute_rental_analyses()
                    self._rebuild_table()
                    if self.selected_goods_id is not None:
                        self._render_detail_panel(self.selected_goods_id)
                    if gated_msg:
                        self.status_var.set(f"批量抓取租金结束：成功 {ok_cnt}/{total_cnt} 项（受限提示：{gated_msg}）")
                    else:
                        self.status_var.set(f"批量抓取租金完成：成功更新 {ok_cnt}/{total_cnt} 项网易BUFF在租日租金")

                elif msg_type == "item_error":
                    item, err_msg = payload
                    self.deep_refresh_btn.configure(state="normal")
                    self.status_var.set(f"{item.name_cn} 刷新失败: {err_msg}")

                elif msg_type == "search_results":
                    query, items = payload
                    self._handle_search_results(query, items)

                elif msg_type == "search_error":
                    self.search_btn.configure(state="normal")
                    self.status_var.set(f"搜索失败: {payload}")
                    messagebox.showerror("搜索出错", f"无法查询饰品：\n{payload}", parent=self.root)
        except queue.Empty:
            pass

        self._update_rate_limit_indicator()
        if not self._closing:
            self._after_poll_id = self.root.after(120, self._poll_queue)

    def _on_second_tick(self) -> None:
        if self._closing:
            return
        self._update_rate_limit_indicator()

        if self.auto_refresh_var.get() and not self._is_refreshing:
            if self._countdown_sec <= 0:
                self._reset_countdown()
            else:
                self._countdown_sec -= 1
                if self._countdown_sec == 0:
                    self.start_batch_refresh(force_refresh=True)

        if not self._closing:
            self._after_tick_id = self.root.after(1000, self._on_second_tick)

    def _selected_interval_sec(self) -> int:
        raw = self.interval_var.get().replace("秒", "").strip()
        try:
            val = int(raw)
            return val if val in (30, 60, 180) else 60
        except ValueError:
            return 60

    def _reset_countdown(self) -> None:
        self._countdown_sec = self._selected_interval_sec()

    def _on_auto_refresh_toggle(self) -> None:
        if self.auto_refresh_var.get():
            self._reset_countdown()
            self.status_var.set(f"已开启自动刷新（每 {self._selected_interval_sec()} 秒）")
        else:
            self.status_var.set("已暂停自动刷新")

    def _on_interval_changed(self, _event: Any = None) -> None:
        sec = self._selected_interval_sec()
        cfg = self.storage.load_config()
        cfg["refresh_interval_sec"] = sec
        self.storage.save_config(cfg)
        self._reset_countdown()
        self.status_var.set(f"自动刷新周期已设为 {sec} 秒")

    def _update_rate_limit_indicator(self) -> None:
        rl = self.client.get_rate_limit_status()
        status_text = str(rl.get("status", "正常"))
        reqs = int(rl.get("requests", 0))
        mode = "Cookie认证模式" if rl.get("has_cookie") else "公开盘口模式"
        last_source = str(rl.get("last_price_source", "未刷新"))
        last_live_at = int(rl.get("last_live_at", 0) or 0)
        countdown = (
            f" | 下次自动刷新 {self._countdown_sec}s"
            if (self.auto_refresh_var.get() and not self._is_refreshing and self._countdown_sec > 0)
            else ""
        )
        self.rate_status_var.set(f"接口: {status_text} | 请求:{reqs} | {mode}{countdown}")

        is_warn = ("限流" in status_text) or ("重试" in status_text)
        self.rate_label.configure(style="RateWarn.TLabel" if is_warn else "RateOk.TLabel")

        # Update prominent live-source status pill in header
        if self._is_refreshing and last_source == "未刷新":
            self.live_badge_var.set("● 正在实时联网采集...")
            self.live_badge_label.configure(style="LivePending.TLabel")
        elif last_source == "buff_live":
            t_str = _fmt_time(last_live_at) if last_live_at > 0 else datetime.now().strftime("%H:%M:%S")
            self.live_badge_var.set(f"● 实时联网已更新 (来源: 网易BUFF | {t_str})")
            self.live_badge_label.configure(style="LiveBuff.TLabel")
        elif last_source == "waxpeer_live":
            t_str = _fmt_time(last_live_at) if last_live_at > 0 else datetime.now().strftime("%H:%M:%S")
            self.live_badge_var.set(f"● 实时联网已更新 (备用实盘源: Waxpeer | {t_str})")
            self.live_badge_label.configure(style="LiveFallback.TLabel")
        elif last_source == "sqlite_cache":
            self.live_badge_var.set("● 使用本地缓存 (BUFF匿名受限且备用源离线，非实时)")
            self.live_badge_label.configure(style="LiveCache.TLabel")
        elif any(s.price_source == "sqlite_cache" for s in self.snapshots.values()):
            self.live_badge_var.set("● 已加载本地历史缓存，等待实时联网刷新")
            self.live_badge_label.configure(style="LiveCache.TLabel")
        else:
            self.live_badge_var.set("● 等待实时联网刷新")
            self.live_badge_label.configure(style="LivePending.TLabel")

    # ------------------------------------------------------------------
    # Settings, Watchlist Edits, Export & Cleanup
    # ------------------------------------------------------------------

    def _open_cookie_dialog(self) -> None:
        dlg = CookieSettingsDialog(self.root, self.storage.get_buff_cookie())
        self.root.wait_window(dlg)
        if dlg.result_cookie is None:
            return
        self.storage.set_buff_cookie(dlg.result_cookie)
        self.client.set_cookie(dlg.result_cookie)
        self._update_rate_limit_indicator()
        if dlg.result_cookie:
            self.status_var.set("已保存 BUFF Cookie，下次刷新将尝试读取官方 K 线与近期成交")
        else:
            self.status_var.set("已清空 BUFF Cookie，当前使用公开盘口模式")

    def _remove_selected_item(self) -> None:
        if self.selected_goods_id is None:
            return
        gid = self.selected_goods_id
        item = self.items_by_id.get(gid)
        if item is None:
            return
        self.storage.remove_from_watchlist(gid)
        self.watchlist = self.storage.get_watchlist()
        self.items_by_id = {it.goods_id: it for it in self.watchlist}
        self.selected_goods_id = None
        self._refresh_tab_counts()
        self._rebuild_table()
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(children[0])
            self._on_tree_select()
        else:
            self.chart_panel.clear()
        self.status_var.set(f"已将 {item.name_cn} 从监控列表移除")

    def _restore_vanilla_defaults(self) -> None:
        for item in get_vanilla_knives():
            self.storage.add_to_watchlist(item)
        self.watchlist = self.storage.get_watchlist()
        self.items_by_id = {it.goods_id: it for it in self.watchlist}
        self._refresh_tab_counts()
        self._rebuild_table()
        self.status_var.set("已恢复全部 20 把 CS2 ★ 无涂装刀具到监控列表")

    def _open_selected_in_browser(self) -> None:
        if self.selected_goods_id is None:
            return
        webbrowser.open(f"https://buff.163.com/goods/{self.selected_goods_id}")

    def _show_context_menu(self, event: tk.Event) -> None:
        row_id = self.tree.identify_row(event.y)
        if row_id:
            self.tree.selection_set(row_id)
            self._on_tree_select()
            self.context_menu.tk_popup(event.x_root, event.y_root)

    def _export_csv(self, filepath: str | None = None) -> None:
        items = self._visible_items()
        if not items:
            messagebox.showinfo("提示", "当前列表没有可导出的数据。", parent=self.root)
            return

        interactive = filepath is None
        if filepath is None:
            default_name = f"CS2_BUFF_无涂装底价预测_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
            filepath = filedialog.asksaveasfilename(
                parent=self.root,
                title="导出 CSV 预测报告",
                defaultextension=".csv",
                initialfile=default_name,
                filetypes=[("CSV 文件 (*.csv)", "*.csv"), ("所有文件", "*.*")],
            )
            if not filepath:
                return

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
            "90天总租金(¥)",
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

        try:
            with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(headers)
                for item in items:
                    snap = self.snapshots.get(item.goods_id)
                    fc = self.forecasts.get(item.goods_id)
                    rental = self.rentals.get(item.goods_id)
                    rv = self.rent_analyses.get(item.goods_id)
                    pa = self.position_analyses.get(item.goods_id)
                    pos = self.positions.get(item.goods_id)
                    eff_rent = (
                        select_effective_daily_rent(rental, 90, bool(self.use_long_term_var.get()))
                        if rental is not None
                        else None
                    )
                    writer.writerow([
                        item.goods_id,
                        item.name_cn,
                        item.name_en,
                        "是" if item.is_vanilla else "否",
                        ("是" if snap.is_live else "否") if snap else "",
                        _describe_price_source(snap) if snap else "",
                        f"{snap.sell_min_price:.2f}" if snap else "",
                        f"{snap.buy_max_price:.2f}" if snap else "",
                        snap.sell_num if snap else "",
                        snap.buy_num if snap else "",
                        f"{snap.steam_price_cny:.2f}" if (snap and snap.steam_price_cny) else "",
                        f"{fc.predicted_floor_90d:.2f}" if fc else "",
                        f"{fc.predicted_median_90d:.2f}" if fc else "",
                        f"{fc.predicted_high_90d:.2f}" if fc else "",
                        f"{fc.expected_change_pct:.2f}" if fc else "",
                        f"{fc.downside_risk_pct:.2f}" if fc else "",
                        f"{fc.support_level:.2f}" if fc else "",
                        f"{eff_rent:.2f}" if eff_rent is not None else "",
                        f"{rv.total_rent_cost:.2f}" if rv else "",
                        f"{rv.annualized_rent_yield_pct:.2f}" if rv else "",
                        f"{rv.breakeven_drop_pct:.2f}" if rv else "",
                        rv.recommendation if rv else "",
                        f"{pos.buy_price:.2f}" if pos else "",
                        f"{pa.buff_breakeven_price:.2f}" if pa else "",
                        f"{pa.rmb_breakeven_price:.2f}" if pa else "",
                        f"{pa.unrealized_pnl_cny:.2f}" if pa else "",
                        pa.action_signal if pa else "",
                        fc.confidence if fc else "",
                        fc.method_summary if fc else "",
                        snap.data_note if snap else "",
                        datetime.fromtimestamp(snap.fetched_at).strftime("%Y-%m-%d %H:%M:%S")
                        if (snap and snap.fetched_at > 0)
                        else "",
                    ])
            self.status_var.set(f"已导出 CSV 报告至 {filepath}")
            if interactive:
                messagebox.showinfo("导出成功", f"预测报告已成功导出到：\n{filepath}", parent=self.root)
        except OSError as exc:
            if interactive:
                messagebox.showerror("导出失败", f"写入 CSV 文件失败：\n{exc}", parent=self.root)
            else:
                raise

    def shutdown(self) -> None:
        """Stop background work, cancel timers, and destroy the Tk window cleanly."""
        if self._closing:
            return
        self._closing = True
        self._stop_event.set()
        for after_id in (self._after_poll_id, self._after_tick_id):
            if after_id is not None:
                try:
                    self.root.after_cancel(after_id)
                except tk.TclError:
                    pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass


def run_app(auto_start_refresh: bool = True) -> None:
    """Create the Tk root window and launch the BUFF Monitor GUI."""
    _enable_windows_dpi_awareness()
    root = tk.Tk()
    BuffMonitorApp(root, auto_start_refresh=auto_start_refresh)
    root.mainloop()
