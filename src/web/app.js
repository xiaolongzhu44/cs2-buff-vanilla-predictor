/* BUFF Lens — Frontend Controller
 * Connects the Google Material 3 / Antigravity UI to window.pywebview.api.
 * Zero external CDN dependencies.
 */
(function () {
  "use strict";

  const FALLBACK_KNIFE_SVG =
    "data:image/svg+xml;charset=utf-8," +
    encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 64">' +
        '<path d="M12 43l17-6 18 4 46-21 15-3-10 9-47 22-17-3-18 6z" fill="#64748B" fill-opacity="0.35" stroke="#94A3B8" stroke-opacity="0.6" stroke-width="2" stroke-linejoin="round"/>' +
        '<circle cx="29" cy="40" r="2.5" fill="#94A3B8" fill-opacity="0.65"/>' +
      "</svg>"
    );

  const VIEW_TITLES = {
    overview: "总览监控",
    gallery: "刀具涂装库",
    rentals: "租金管理",
    positions: "我的持仓",
  };

  const GALLERY_PAGE_SIZE = 48;

  const state = {
    theme: "dark",
    view: "overview",
    chartTab: "forecast",
    horizonDays: 90,
    sellFeeRate: 0.015,
    useLongTermRent: true,
    autoRefreshSec: 60,
    cookieSet: false,
    status: {},
    items: [],
    selectedGoodsId: null,
    overviewCategory: "vanilla",
    overviewSearch: "",
    overviewSort: { key: "sell_min", dir: "desc" },

    // Gallery
    catalogFiltersLoaded: false,
    catalogFilters: { knives: [], finishes_by_knife: {}, all_finishes: [], wears: [] },
    galleryQuery: "",
    galleryKnife: "",
    galleryFinish: "",
    galleryWear: "",
    galleryStattrak: "all",
    galleryOffset: 0,
    galleryTotal: 0,
    galleryItems: [],

    // Rentals
    rentalRecords: [],
    rentalsSourceFilter: "all",
    rentalsSearch: "",

    // Positions
    positionsExtra: [],
    positionsFilter: "all",
    positionsSort: "risk",

    // Modals
    editingRental: null,
    editingPosition: null,

    // Background polling
    pollTimer: null,
    autoRefreshTimer: null,
    isTaskRunning: false,
    booted: false,
  };

  let chartRenderer = null;

  // ---------- Utilities ----------

  function $(id) {
    return document.getElementById(id);
  }

  function esc(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function num(v, fallback) {
    const n = Number(v);
    return Number.isFinite(n) ? n : fallback;
  }

  function fmtCny(v, forceDec) {
    if (v == null || !Number.isFinite(Number(v)) || Number(v) <= 0) return "--";
    const n = Number(v);
    const digits = forceDec != null ? forceDec : n >= 1000 ? 0 : n >= 100 ? 1 : 2;
    return "¥" + n.toLocaleString("zh-CN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  }

  function fmtSignedCny(v) {
    if (v == null || !Number.isFinite(Number(v))) return "--";
    const n = Number(v);
    const abs = Math.abs(n);
    const digits = abs >= 1000 ? 0 : abs >= 100 ? 1 : 2;
    const str = abs.toLocaleString("zh-CN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
    return (n > 0 ? "+¥" : n < 0 ? "-¥" : "¥") + str;
  }

  function fmtPct(v, signed) {
    if (v == null || !Number.isFinite(Number(v))) return "--";
    const n = Number(v);
    return `${signed && n > 0 ? "+" : ""}${n.toFixed(1)}%`;
  }

  function fmtTime(ts) {
    if (!ts) return "--:--:--";
    const ms = Number(ts) > 1e10 ? Number(ts) : Number(ts) * 1000;
    const d = new Date(ms);
    if (Number.isNaN(d.getTime())) return "--:--:--";
    return d.toTimeString().slice(0, 8);
  }

  function fmtDateTime(ts) {
    if (!ts) return "--";
    const ms = Number(ts) > 1e10 ? Number(ts) : Number(ts) * 1000;
    const d = new Date(ms);
    if (Number.isNaN(d.getTime())) return "--";
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${d.getFullYear()}-${m}-${day} ${d.toTimeString().slice(0, 5)}`;
  }

  function fmtDateInput(ts) {
    const ms = ts ? (Number(ts) > 1e10 ? Number(ts) : Number(ts) * 1000) : Date.now();
    const d = new Date(ms);
    if (Number.isNaN(d.getTime())) return new Date().toISOString().slice(0, 10);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  function resolveIconUrl(itemOrId) {
    if (typeof itemOrId === "number" || typeof itemOrId === "string") {
      return `/api/icon/${encodeURIComponent(itemOrId)}`;
    }
    if (!itemOrId) return FALLBACK_KNIFE_SVG;
    const url = String(itemOrId.icon_url || "");
    if (url.startsWith("/api/") || url.startsWith("http://127.0.0.1")) return url;
    if (itemOrId.goods_id) return `/api/icon/${encodeURIComponent(itemOrId.goods_id)}`;
    return FALLBACK_KNIFE_SVG;
  }

  function attachImgFallback(img) {
    if (!img || img.dataset.fbBound) return;
    img.dataset.fbBound = "1";
    img.addEventListener("error", () => {
      if (img.src !== FALLBACK_KNIFE_SVG) {
        img.src = FALLBACK_KNIFE_SVG;
      }
    });
  }

  function bindAllImgFallbacks(root) {
    (root || document).querySelectorAll("img").forEach(attachImgFallback);
  }

  function getApi() {
    return window.pywebview && window.pywebview.api ? window.pywebview.api : null;
  }

  async function callApi(method, ...args) {
    const api = getApi();
    if (!api || typeof api[method] !== "function") {
      return { ok: false, error: `本地接口不可用: ${method}` };
    }
    try {
      const res = await api[method](...args);
      return res || { ok: false, error: "接口返回为空" };
    } catch (err) {
      return { ok: false, error: err && err.message ? err.message : String(err) };
    }
  }

  function toast(message, kind) {
    const stack = $("toast-stack");
    if (!stack) return;
    const el = document.createElement("div");
    el.className = `toast toast-${kind || "info"}`;
    el.innerHTML = `<span class="toast-dot"></span><span>${esc(message)}</span>`;
    stack.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transform = "translateY(8px)";
      el.style.transition = "all 180ms ease";
      setTimeout(() => el.remove(), 200);
    }, 3400);
  }

  function getItemById(gid) {
    const id = Number(gid);
    return state.items.find((it) => Number(it.goods_id) === id) || null;
  }

  function isWatched(gid) {
    return Boolean(getItemById(gid));
  }

  function upsertItem(updated) {
    if (!updated || !updated.goods_id) return;
    const idx = state.items.findIndex((it) => Number(it.goods_id) === Number(updated.goods_id));
    if (idx >= 0) {
      state.items[idx] = updated;
    } else {
      state.items.push(updated);
    }
  }

  function resolveRentAnalysis(item) {
    if (!item) return null;
    if (item.rent_horizons && item.rent_horizons[String(state.horizonDays)]) {
      return item.rent_horizons[String(state.horizonDays)];
    }
    return item.rent_analysis || null;
  }

  function rentPillClass(label) {
    if (!label) return "pill-muted";
    if (label.includes("建议租赁")) return "pill-emerald";
    if (label.includes("偏建议租赁")) return "pill-emerald";
    if (label.includes("租买接近")) return "pill-amber";
    if (label.includes("偏建议购买")) return "pill-blue";
    if (label.includes("建议购买")) return "pill-blue";
    return "pill-muted";
  }

  function signalPillClass(signal) {
    if (!signal) return "pill-muted";
    if (signal.includes("上涨持有") || signal.includes("浮盈持有")) return "pill-emerald";
    if (signal.includes("回调观望")) return "pill-blue";
    if (signal.includes("警惕")) return "pill-amber";
    if (signal.includes("减仓") || signal.includes("立即止损")) return "pill-coral";
    return "pill-muted";
  }

  function sourceMeta(snap) {
    const src = String((snap && snap.price_source) || "").toLowerCase();
    if (src.includes("buff") && snap && snap.is_live) {
      return { text: "网易BUFF", cls: "pill-emerald", dot: "var(--emerald)" };
    }
    if (src.includes("waxpeer") || src.includes("csfloat") || src.includes("fallback")) {
      return { text: "备用实盘", cls: "pill-blue", dot: "var(--accent)" };
    }
    if (snap && snap.is_live) {
      return { text: "实盘", cls: "pill-emerald", dot: "var(--emerald)" };
    }
    return { text: "本地缓存", cls: "pill-amber", dot: "var(--amber)" };
  }

  // ---------- Theme & Preferences ----------

  function applyTheme(theme, persist) {
    const next = theme === "light" ? "light" : "dark";
    state.theme = next;
    document.documentElement.setAttribute("data-theme", next);
    const moon = $("icon-moon");
    const sun = $("icon-sun");
    const lbl = $("theme-label");
    if (next === "dark") {
      if (moon) moon.hidden = false;
      if (sun) sun.hidden = true;
      if (lbl) lbl.textContent = "深色";
    } else {
      if (moon) moon.hidden = true;
      if (sun) sun.hidden = false;
      if (lbl) lbl.textContent = "浅色";
    }
    if (chartRenderer) {
      chartRenderer.render();
    }
    if (persist) {
      callApi("set_theme", next);
    }
  }

  async function savePrefsAndReload() {
    $("sidebar-sell-fee").textContent = `${(state.sellFeeRate * 100).toFixed(1)}%`;
    $("sidebar-horizon").textContent = `${state.horizonDays}天`;
    callApi(
      "save_analysis_prefs",
      state.horizonDays,
      state.sellFeeRate,
      state.useLongTermRent,
      state.autoRefreshSec
    );
    const res = await callApi("get_items", state.horizonDays, state.sellFeeRate, state.useLongTermRent);
    if (res.ok && Array.isArray(res.items)) {
      state.items = res.items;
      if (res.status) state.status = res.status;
      renderAll();
    }
  }

  function configureAutoRefresh() {
    if (state.autoRefreshTimer) {
      clearInterval(state.autoRefreshTimer);
      state.autoRefreshTimer = null;
    }
    const sec = Number(state.autoRefreshSec) || 0;
    if (sec > 0) {
      state.autoRefreshTimer = setInterval(() => {
        if (!state.isTaskRunning && state.booted) {
          startBatchRefresh(false);
        }
      }, sec * 1000);
    }
  }

  // ---------- Header & Status ----------

  function renderStatusHeader() {
    const st = state.status || {};
    const pill = $("live-status-pill");
    const txt = $("live-status-text");
    const src = String(st.last_price_source || "").toLowerCase();
    const timeStr = st.last_live_at ? fmtTime(st.last_live_at) : "";

    let cls = "status-cache";
    let label = "本地缓存";
    if (src.includes("buff") && st.last_live_at) {
      cls = "status-live";
      label = `实时联网 · 网易BUFF${timeStr ? " · " + timeStr : ""}`;
    } else if (src.includes("waxpeer") || src.includes("fallback") || src.includes("csfloat")) {
      cls = "status-fallback";
      label = `备用实盘 · ${src.includes("waxpeer") ? "Waxpeer" : "第三方"}${timeStr ? " · " + timeStr : ""}`;
    } else if (st.last_live_error && !st.last_live_at) {
      cls = "status-error";
      label = "离线 / 本地缓存";
    } else if (timeStr) {
      cls = "status-cache";
      label = `本地缓存 · ${timeStr}`;
    }
    pill.className = `status-pill ${cls}`;
    txt.textContent = label;
    pill.title = st.last_live_error
      ? `最近提示: ${st.last_live_error}`
      : `请求计数: ${st.request_count || 0} · 限流状态: ${st.rate_limit_status || "正常"}`;

    const cdot = $("cookie-dot");
    if (cdot) {
      cdot.className = `indicator-dot ${state.cookieSet ? "dot-emerald" : "dot-amber"}`;
    }

    // Sidebar badges
    const heldCount = state.items.filter((it) => Boolean(it.position)).length;
    const rentCount = state.rentalRecords.length || state.items.filter((it) => Boolean(it.rental)).length;
    $("nav-badge-overview").textContent = String(state.items.length);
    $("nav-badge-rentals").textContent = String(rentCount);
    $("nav-badge-positions").textContent = String(heldCount);

    $("sidebar-sell-fee").textContent = `${(state.sellFeeRate * 100).toFixed(1)}%`;
    $("sidebar-horizon").textContent = `${state.horizonDays}天`;
    $("auto-refresh-select").value = String(state.autoRefreshSec);
  }

  // ---------- View Switching ----------

  function setView(viewName) {
    const target = VIEW_TITLES[viewName] ? viewName : "overview";
    state.view = target;
    $("view-title").textContent = VIEW_TITLES[target];

    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === target);
    });
    document.querySelectorAll(".view").forEach((sec) => {
      sec.classList.toggle("active", sec.id === `view-${target}`);
    });

    if (target === "overview") {
      renderOverview();
      requestAnimationFrame(() => {
        if (chartRenderer) {
          chartRenderer.resize();
          chartRenderer.render();
        }
      });
    } else if (target === "gallery") {
      ensureGalleryLoaded();
    } else if (target === "rentals") {
      loadAndRenderRentals();
    } else if (target === "positions") {
      loadAndRenderPositions();
    }
  }

  // ---------- KPI Rendering ----------

  function renderOverviewKpis() {
    const items = state.items;
    const total = items.length;
    const liveCount = items.filter((it) => it.snapshot && it.snapshot.is_live).length;
    const livePct = total > 0 ? Math.round((liveCount / total) * 100) : 0;
    $("kpi-watched-value").textContent = `${total} 款 · ${livePct}%`;
    $("kpi-watched-sub").textContent = `实盘在线 ${liveCount} 款 / 缓存 ${total - liveCount} 款`;

    const rentItems = items.filter((it) => it.rental && num(it.rental.daily_rent, 0) > 0);
    const yields = rentItems
      .map((it) => resolveRentAnalysis(it))
      .filter((ra) => ra && Number.isFinite(Number(ra.annualized_rent_yield_pct)))
      .map((ra) => Number(ra.annualized_rent_yield_pct));
    const avgYield = yields.length ? yields.reduce((a, b) => a + b, 0) / yields.length : null;
    $("kpi-rent-value").textContent = avgYield != null ? `${rentItems.length} 款 · ${avgYield.toFixed(1)}%` : `${rentItems.length} 款`;
    $("kpi-rent-sub").textContent = avgYield != null ? "均年化租买比（越高越宜买/留意溢价）" : "点击「批量抓租金」获取实盘报价";

    const held = items.filter((it) => it.position && it.position_analysis);
    let totalCost = 0;
    let totalNet = 0;
    let alertCount = 0;
    held.forEach((it) => {
      const pa = it.position_analysis;
      const qty = Math.max(1, num(it.position.quantity, 1));
      totalCost += num(pa.buy_price, 0) * qty;
      totalNet += num(pa.net_proceeds_sell_min, 0);
      if (num(pa.risk_score, 0) >= 60 || (num(pa.current_sell_min, 0) > 0 && num(pa.current_sell_min, 0) <= num(pa.stop_loss_price, 0))) {
        alertCount += 1;
      }
    });
    const pnl = totalNet - totalCost;
    const pnlPct = totalCost > 0 ? (pnl / totalCost) * 100 : 0;
    $("kpi-portfolio-value").textContent = held.length ? fmtCny(totalNet) : "¥0";
    const pSub = $("kpi-portfolio-sub");
    if (held.length) {
      pSub.textContent = `成本 ${fmtCny(totalCost)} · 盈亏 ${fmtSignedCny(pnl)} (${pnlPct >= 0 ? "+" : ""}${pnlPct.toFixed(1)}%)`;
      pSub.className = `kpi-sub tabular ${pnl >= 0 ? "emerald" : "coral"}`;
    } else {
      pSub.textContent = "尚未录入持仓饰品";
      pSub.className = "kpi-sub tabular";
    }

    const alertEl = $("kpi-alert-value");
    alertEl.textContent = `${alertCount} 笔`;
    alertEl.className = `kpi-value tabular ${alertCount > 0 ? "coral" : "emerald"}`;
    $("kpi-alert-sub").textContent = alertCount > 0 ? "风险分 ≥ 60 或已触及止损线" : "当前持仓风险可控";
  }

  // ---------- Overview Table & Inspector ----------

  function filteredOverviewItems() {
    const q = state.overviewSearch.trim().toLowerCase();
    const cat = state.overviewCategory;
    let list = state.items.filter((it) => {
      if (cat === "vanilla" && !it.is_vanilla) return false;
      if (cat === "held" && !it.position) return false;
      if (cat === "other" && it.is_vanilla) return false;
      if (q) {
        const hay = `${it.goods_id} ${it.name_cn || ""} ${it.name_en || ""} ${it.finish_cn || ""} ${it.wear_cn || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const { key, dir } = state.overviewSort;
    const mul = dir === "asc" ? 1 : -1;
    list.sort((a, b) => {
      let va = 0;
      let vb = 0;
      switch (key) {
        case "name":
          return String(a.name_cn || "").localeCompare(String(b.name_cn || ""), "zh-CN") * mul;
        case "sell_min":
          va = num(a.snapshot && a.snapshot.sell_min_price, -1);
          vb = num(b.snapshot && b.snapshot.sell_min_price, -1);
          break;
        case "buy_max":
          va = num(a.snapshot && a.snapshot.buy_max_price, -1);
          vb = num(b.snapshot && b.snapshot.buy_max_price, -1);
          break;
        case "floor_90d":
          va = num(a.forecast && a.forecast.predicted_floor_90d, -1);
          vb = num(b.forecast && b.forecast.predicted_floor_90d, -1);
          break;
        case "rent":
          va = num(a.rental && a.rental.daily_rent, -1);
          vb = num(b.rental && b.rental.daily_rent, -1);
          break;
        case "risk":
          va = num(a.position_analysis && a.position_analysis.risk_score, -1);
          vb = num(b.position_analysis && b.position_analysis.risk_score, -1);
          break;
        default:
          break;
      }
      return (va - vb) * mul;
    });
    return list;
  }

  function renderWatchlistTable() {
    const tbody = $("watchlist-tbody");
    const list = filteredOverviewItems();

    document.querySelectorAll("#watchlist-table thead th.sortable").forEach((th) => {
      th.classList.toggle("sort-active", th.dataset.sort === state.overviewSort.key);
    });

    if (!list.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="table-empty">当前筛选下没有饰品</td></tr>`;
      return;
    }

    if (!state.selectedGoodsId || !getItemById(state.selectedGoodsId)) {
      state.selectedGoodsId = list[0].goods_id;
    }

    tbody.innerHTML = list
      .map((it) => {
        const snap = it.snapshot || {};
        const fc = it.forecast || {};
        const ra = resolveRentAnalysis(it);
        const pa = it.position_analysis;
        const sm = sourceMeta(snap);
        const selected = Number(it.goods_id) === Number(state.selectedGoodsId);

        const tags = [];
        if (it.is_vanilla) tags.push('<span class="pill pill-violet">无涂装</span>');
        if (it.is_stattrak) tags.push('<span class="pill pill-amber">暗金</span>');
        if (!it.is_vanilla && it.wear_cn) tags.push(`<span class="pill pill-muted">${esc(it.wear_cn)}</span>`);

        const downside = num(fc.downside_risk_pct, null);
        const downsideHtml =
          downside != null
            ? `<span class="${downside >= 12 ? "coral" : downside >= 6 ? "amber" : "emerald"}">-${downside.toFixed(1)}%</span>`
            : "--";

        const rentHtml =
          it.rental && num(it.rental.daily_rent, 0) > 0
            ? `<div class="cell-main tabular">¥${num(it.rental.daily_rent, 0).toFixed(2)}/天</div>
               <div class="cell-sub"><span class="pill ${rentPillClass(ra && ra.recommendation)}">${esc((ra && ra.recommendation) || "已录")}</span></div>`
            : `<div class="cell-main muted">--</div><div class="cell-sub">未录租金</div>`;

        const posHtml = pa
          ? `<span class="pill ${signalPillClass(pa.action_signal)}">${esc(pa.action_signal)}</span>`
          : `<span class="muted">—</span>`;

        return `
          <tr data-gid="${esc(it.goods_id)}" class="${selected ? "selected" : ""}">
            <td>
              <div class="item-cell">
                <div class="item-thumb-wrap">
                  <img loading="lazy" src="${esc(resolveIconUrl(it))}" alt="${esc(it.name_cn)}" />
                </div>
                <div class="item-meta">
                  <div class="item-name-row">
                    <span class="item-cn">${esc(it.name_cn)}</span>
                    ${tags.slice(0, 2).join("")}
                  </div>
                  <div class="item-en">${esc(it.name_en || ("ID " + it.goods_id))}</div>
                </div>
              </div>
            </td>
            <td class="num-col">
              <div class="cell-main tabular">${fmtCny(snap.sell_min_price)}</div>
              <div class="cell-sub"><span class="live-mini-dot" style="background:${sm.dot}"></span><span>${fmtTime(snap.fetched_at).slice(0, 5)}</span></div>
            </td>
            <td class="num-col col-orderbook">
              <div class="cell-main tabular">${fmtCny(snap.buy_max_price)}</div>
              <div class="cell-sub tabular">卖${num(snap.sell_num, 0)} / 买${num(snap.buy_num, 0)}</div>
            </td>
            <td class="num-col">
              <div class="cell-main tabular">${fmtCny(fc.predicted_floor_90d)}</div>
              <div class="cell-sub tabular">风险 ${downsideHtml}</div>
            </td>
            <td class="num-col">${rentHtml}</td>
            <td class="center-col">${posHtml}</td>
          </tr>`;
      })
      .join("");

    bindAllImgFallbacks(tbody);
    tbody.querySelectorAll("tr[data-gid]").forEach((tr) => {
      tr.addEventListener("click", () => {
        selectItem(Number(tr.dataset.gid));
      });
    });
  }

  function renderInspector() {
    const item = getItemById(state.selectedGoodsId);
    const emptyEl = $("inspector-empty");
    const contentEl = $("inspector-content");
    if (!item) {
      emptyEl.hidden = false;
      contentEl.hidden = true;
      if (chartRenderer) chartRenderer.update({ item: null, tab: state.chartTab, horizonDays: state.horizonDays });
      return;
    }
    emptyEl.hidden = true;
    contentEl.hidden = false;

    const snap = item.snapshot || {};
    const fc = item.forecast || {};
    const ra = resolveRentAnalysis(item);
    const pa = item.position_analysis;
    const sm = sourceMeta(snap);

    // Hero Banner
    const heroImg = $("hero-image");
    heroImg.src = resolveIconUrl(item);
    heroImg.alt = item.name_cn || "";
    attachImgFallback(heroImg);

    const pills = [];
    if (item.is_vanilla) pills.push('<span class="pill pill-violet">无涂装</span>');
    if (item.is_stattrak) pills.push('<span class="pill pill-amber">StatTrak™</span>');
    if (item.wear_cn && !item.is_vanilla) pills.push(`<span class="pill pill-blue">${esc(item.wear_cn)}</span>`);
    if (item.finish_cn && !item.is_vanilla) pills.push(`<span class="pill pill-muted">${esc(item.finish_cn)}</span>`);
    $("hero-pills").innerHTML = pills.join("");

    $("hero-source-pill").textContent = `${sm.text} · ${fmtTime(snap.fetched_at)}`;
    $("hero-name-cn").textContent = item.name_cn || "--";
    $("hero-name-en").textContent = item.name_en || "";
    $("hero-goods-id").textContent = `ID ${item.goods_id}`;

    // 2x3 Metric Tiles
    $("m-sell-min").textContent = fmtCny(snap.sell_min_price);
    $("m-sell-num").textContent = `在售 ${num(snap.sell_num, 0)} 件`;

    $("m-buy-max").textContent = fmtCny(snap.buy_max_price);
    const sellMin = num(snap.sell_min_price, 0);
    const buyMax = num(snap.buy_max_price, 0);
    const spreadPct = sellMin > 0 && buyMax > 0 ? ((sellMin - buyMax) / sellMin) * 100 : null;
    $("m-spread").textContent = spreadPct != null ? `价差 ${spreadPct.toFixed(1)}% · 求购 ${num(snap.buy_num, 0)}` : `求购 ${num(snap.buy_num, 0)} 件`;

    $("m-steam").textContent = fmtCny(snap.steam_price_cny);
    const steam = num(snap.steam_price_cny, 0);
    const discount = steam > 0 && sellMin > 0 ? (sellMin / steam) * 100 : null;
    $("m-discount").textContent = discount != null ? `约为 Steam ${discount.toFixed(1)}%` : "暂无 Steam 参考价";

    $("m-floor").textContent = fmtCny(fc.predicted_floor_90d);
    const ds = num(fc.downside_risk_pct, null);
    const dsEl = $("m-downside");
    dsEl.textContent = ds != null ? `下行风险 -${ds.toFixed(1)}%` : "--";
    dsEl.className = `metric-sub tabular ${ds != null && ds >= 12 ? "coral" : ds != null && ds >= 6 ? "amber" : "emerald"}`;

    $("m-median").textContent = fmtCny(fc.predicted_median_90d);
    $("m-high").textContent = `上沿 ${fmtCny(fc.predicted_high_90d)}`;

    $("m-support").textContent = fmtCny(fc.support_level);
    const rawConf = String(fc.confidence || "").trim();
    const shortConf = rawConf ? rawConf.split(/[（(]/)[0].trim() : "--";
    const confEl = $("m-confidence");
    confEl.textContent = `置信度: ${shortConf || "--"}`;
    confEl.title = rawConf || "";

    // Chart Controls Sync
    document.querySelectorAll("#chart-tabs .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === state.chartTab);
    });
    document.querySelectorAll("#horizon-chips .chip-btn").forEach((b) => {
      b.classList.toggle("active", Number(b.dataset.horizon) === state.horizonDays);
    });
    document.querySelectorAll("#fee-chips .chip-btn").forEach((b) => {
      b.classList.toggle("active", Math.abs(Number(b.dataset.fee) - state.sellFeeRate) < 0.0005);
    });
    $("toggle-long-term").checked = Boolean(state.useLongTermRent);

    // Chart Render
    if (chartRenderer) {
      chartRenderer.update({
        tab: state.chartTab,
        item,
        horizonDays: state.horizonDays,
        onEmptyAction: (tab, targetItem) => {
          if (!targetItem) return;
          if (tab === "rent") openRentalModal(targetItem);
          if (tab === "position") openPositionModal(targetItem);
        },
      });
    }

    // Decision Cards
    const rentBadge = $("dec-rent-badge");
    if (ra) {
      rentBadge.textContent = `${ra.recommendation} · ${num(ra.recommendation_score, 0).toFixed(0)}分`;
      rentBadge.className = `pill ${rentPillClass(ra.recommendation)}`;
      $("dec-rent-text").textContent = ra.summary_text || `有效日租 ¥${num(ra.effective_daily_rent, 0).toFixed(2)}，${state.horizonDays}天总租金 ${fmtCny(ra.total_rent_cost)}，年化租买比 ${num(ra.annualized_rent_yield_pct, 0).toFixed(1)}%。`;
    } else {
      rentBadge.textContent = "未录租金";
      rentBadge.className = "pill pill-muted";
      $("dec-rent-text").textContent = "点击「实时读租金」或「录租金」，自动对比租赁总成本与底价下行风险。";
    }

    const posBadge = $("dec-pos-badge");
    if (pa) {
      posBadge.textContent = `${pa.action_signal} · 风险${num(pa.risk_score, 0).toFixed(0)}`;
      posBadge.className = `pill ${signalPillClass(pa.action_signal)}`;
      $("dec-pos-text").textContent = pa.summary_text || pa.estimated_stop_window || "";
    } else {
      posBadge.textContent = "未持有";
      posBadge.className = "pill pill-muted";
      $("dec-pos-text").textContent = "点击「录入持仓」，自动计算 BUFF 余额回本价、RMB 提现回本价及动态止损建议。";
    }

    const modelBadge = $("dec-model-badge");
    modelBadge.textContent = shortConf && shortConf !== "--" ? `置信度 ${shortConf}` : "模型";
    modelBadge.title = rawConf || "";
    $("dec-model-text").textContent = [rawConf && rawConf !== shortConf ? `置信度：${rawConf}` : "", fc.method_summary, snap.data_note].filter(Boolean).join(" · ") || "基于本地历史价格分布与波动率估算。";
  }

  function renderOverview() {
    renderOverviewKpis();
    renderWatchlistTable();
    renderInspector();
  }

  function selectItem(goodsId) {
    state.selectedGoodsId = Number(goodsId);
    document.querySelectorAll("#watchlist-tbody tr[data-gid]").forEach((tr) => {
      tr.classList.toggle("selected", Number(tr.dataset.gid) === state.selectedGoodsId);
    });
    renderInspector();
  }

  // ---------- View 2: Knife Gallery ----------

  async function ensureGalleryLoaded() {
    if (!state.catalogFiltersLoaded) {
      const res = await callApi("get_catalog_filters");
      if (res.ok) {
        state.catalogFilters = res;
        state.catalogFiltersLoaded = true;
        populateGallerySelects();
      }
    }
    await fetchGalleryPage();
  }

  function populateGallerySelects() {
    const cf = state.catalogFilters;
    const knifeSel = $("gallery-knife");
    knifeSel.innerHTML =
      '<option value="">全部刀型</option>' +
      (cf.knives || []).map((k) => `<option value="${esc(k)}">${esc(k)}</option>`).join("");
    knifeSel.value = state.galleryKnife;

    populateFinishSelect();

    const wearSel = $("gallery-wear");
    wearSel.innerHTML =
      '<option value="">全部磨损</option>' +
      (cf.wears || []).map((w) => `<option value="${esc(w)}">${esc(w)}</option>`).join("");
    wearSel.value = state.galleryWear;
  }

  function populateFinishSelect() {
    const cf = state.catalogFilters;
    const finishSel = $("gallery-finish");
    const list =
      state.galleryKnife && cf.finishes_by_knife && cf.finishes_by_knife[state.galleryKnife]
        ? cf.finishes_by_knife[state.galleryKnife]
        : cf.all_finishes || [];
    if (state.galleryFinish && !list.includes(state.galleryFinish)) {
      state.galleryFinish = "";
    }
    finishSel.innerHTML =
      '<option value="">全部涂装</option>' +
      list.map((f) => `<option value="${esc(f)}">${esc(f)}</option>`).join("");
    finishSel.value = state.galleryFinish;
  }

  async function fetchGalleryPage() {
    const res = await callApi(
      "search_catalog",
      state.galleryQuery,
      state.galleryKnife,
      state.galleryFinish,
      state.galleryWear,
      state.galleryStattrak,
      state.galleryOffset,
      GALLERY_PAGE_SIZE
    );
    if (!res.ok) {
      toast(res.error || "加载刀具涂装库失败", "error");
      return;
    }
    state.galleryTotal = num(res.total, 0);
    state.galleryItems = Array.isArray(res.items) ? res.items : [];
    renderGallery();
  }

  function renderGallery() {
    const grid = $("gallery-grid");
    const empty = $("gallery-empty");
    $("gallery-count").textContent = `共 ${state.galleryTotal.toLocaleString("zh-CN")} 款官方国服刀具 SKU`;
    $("nav-badge-gallery").textContent = String(state.galleryTotal || 3427);

    const totalPages = Math.max(1, Math.ceil(state.galleryTotal / GALLERY_PAGE_SIZE));
    const currentPage = Math.min(totalPages, Math.floor(state.galleryOffset / GALLERY_PAGE_SIZE) + 1);
    $("gallery-page-info").textContent = `第 ${currentPage} / ${totalPages} 页`;
    $("btn-gal-prev").disabled = currentPage <= 1;
    $("btn-gal-next").disabled = currentPage >= totalPages;

    if (!state.galleryItems.length) {
      grid.innerHTML = "";
      empty.hidden = false;
      return;
    }
    empty.hidden = true;

    grid.innerHTML = state.galleryItems
      .map((sku) => {
        const watched = isWatched(sku.goods_id);
        const badges = [];
        if (sku.is_vanilla) badges.push('<span class="pill pill-violet">无涂装</span>');
        if (sku.is_stattrak) badges.push('<span class="pill pill-amber">暗金</span>');
        if (sku.wear_cn && !sku.is_vanilla) badges.push(`<span class="pill pill-muted">${esc(sku.wear_cn)}</span>`);

        const enName = sku.market_hash_name || sku.name_en || "";
        return `
          <article class="sku-card">
            <div class="sku-stage is-loading">
              <div class="sku-stage-badges">${badges.join("")}</div>
              <span class="sku-placeholder" aria-hidden="true">
                <svg viewBox="0 0 120 64" width="76" height="40">
                  <path d="M12 43l17-6 18 4 46-21 15-3-10 9-47 22-17-3-18 6z" fill="currentColor" stroke="currentColor" stroke-opacity="0.65" stroke-width="1.5" stroke-linejoin="round"/>
                  <circle cx="29" cy="40" r="2.2" fill="currentColor"/>
                </svg>
              </span>
              <img loading="lazy" src="${esc(resolveIconUrl(sku))}" alt="${esc(sku.name_cn)}" />
            </div>
            <div class="sku-body">
              <div class="sku-name" title="${esc(sku.name_cn)}">${esc(sku.name_cn)}</div>
              <div class="sku-en" title="${esc(enName)}">${esc(enName)}</div>
              <div class="sku-foot">
                <span class="sku-id mono">#${esc(sku.goods_id)}</span>
                <button class="btn ${watched ? "btn-ghost" : "btn-tonal"} btn-sm" data-add-sku="${esc(sku.goods_id)}" ${watched ? "disabled" : ""} type="button">
                  ${watched ? "✓ 已关注" : "+ 添加关注"}
                </button>
              </div>
            </div>
          </article>`;
      })
      .join("");

    bindAllImgFallbacks(grid);
    grid.querySelectorAll(".sku-stage").forEach((stage) => {
      const img = stage.querySelector("img");
      if (!img) {
        stage.classList.remove("is-loading");
        return;
      }
      const finish = () => stage.classList.remove("is-loading");
      if (img.complete && img.naturalWidth > 0) {
        finish();
      } else {
        img.addEventListener("load", finish, { once: true });
        img.addEventListener("error", finish, { once: true });
      }
    });
    grid.querySelectorAll("button[data-add-sku]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const gid = Number(btn.dataset.addSku);
        btn.disabled = true;
        btn.textContent = "添加中…";
        const res = await callApi("add_watchlist_items", [gid]);
        if (res.ok) {
          if (Array.isArray(res.items)) state.items = res.items;
          toast(`已添加关注 #${gid}`, "success");
          btn.className = "btn btn-ghost btn-sm";
          btn.textContent = "✓ 已关注";
          renderStatusHeader();
          renderOverviewKpis();
        } else {
          btn.disabled = false;
          btn.textContent = "+ 添加关注";
          toast(res.error || "添加失败", "error");
        }
      });
    });
  }

  // ---------- View 3: Rentals Management ----------

  async function loadAndRenderRentals() {
    const res = await callApi("get_rental_records", null);
    if (res.ok && Array.isArray(res.records)) {
      state.rentalRecords = res.records;
    }
    renderRentals();
    renderStatusHeader();
  }

  function renderRentals() {
    const records = state.rentalRecords || [];
    const liveCount = records.filter((r) => Boolean(r.is_live)).length;
    const manualCount = records.length - liveCount;
    $("rent-kpi-count").textContent = String(records.length);
    $("rent-kpi-live-split").textContent = `实盘 ${liveCount} · 手动 ${manualCount}`;

    const analyzed = state.items
      .map((it) => ({ it, ra: resolveRentAnalysis(it) }))
      .filter((x) => x.ra);
    const avgYield = analyzed.length
      ? analyzed.reduce((s, x) => s + num(x.ra.annualized_rent_yield_pct, 0), 0) / analyzed.length
      : null;
    const favorRent = analyzed.filter((x) => String(x.ra.recommendation || "").includes("租赁")).length;
    $("rent-kpi-yield").textContent = avgYield != null ? `${avgYield.toFixed(1)}%` : "--";
    $("rent-kpi-favor").textContent = `${favorRent} 款`;
    $("rent-kpi-horizon-note").textContent = `基于 ${state.horizonDays} 天底价预测`;

    const q = state.rentalsSearch.trim().toLowerCase();
    const srcFilter = state.rentalsSourceFilter;
    const rows = records.filter((r) => {
      if (srcFilter === "live" && !r.is_live) return false;
      if (srcFilter === "manual" && r.is_live) return false;
      if (q) {
        const hay = `${r.goods_id} ${r.item_name_cn || ""} ${r.platform || ""} ${r.note || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const tbody = $("rentals-tbody");
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="9" class="table-empty">暂无匹配的租金记录，点击「一键批量抓取 BUFF 租金」快速获取实盘报价</td></tr>';
      return;
    }

    tbody.innerHTML = rows
      .map((r) => {
        const item = getItemById(r.goods_id);
        const ra = resolveRentAnalysis(item);
        const shortStr = r.short_term_daily_rent != null ? `¥${num(r.short_term_daily_rent, 0).toFixed(2)}` : "--";
        const longStr = r.long_term_daily_rent != null ? `¥${num(r.long_term_daily_rent, 0).toFixed(2)}` : "--";
        const srcBadge = r.is_live
          ? '<span class="pill pill-emerald">实盘抓取</span>'
          : '<span class="pill pill-amber">手动录入</span>';
        const recHtml = ra
          ? `<span class="pill ${rentPillClass(ra.recommendation)}">${esc(ra.recommendation)}</span>`
          : '<span class="muted">--</span>';

        return `
          <tr>
            <td>
              <div class="item-cell">
                <div class="item-thumb-wrap">
                  <img loading="lazy" src="${esc(resolveIconUrl(item || r.goods_id))}" alt="${esc(r.item_name_cn)}" />
                </div>
                <div class="item-meta">
                  <div class="item-cn">${esc(r.item_name_cn || (item && item.name_cn) || ("#" + r.goods_id))}</div>
                  <div class="item-en mono">ID ${esc(r.goods_id)}</div>
                </div>
              </div>
            </td>
            <td class="num-col"><strong class="tabular">¥${num(r.daily_rent, 0).toFixed(2)}/天</strong></td>
            <td class="num-col tabular"><span class="muted">${shortStr} / ${longStr}</span></td>
            <td class="num-col tabular">${num(r.deposit, 0) > 0 ? fmtCny(r.deposit, 0) : "--"}</td>
            <td>
              <div>${esc(r.platform || "--")}</div>
              <div class="cell-sub" style="justify-content:flex-start">${srcBadge}</div>
            </td>
            <td class="center-col">${recHtml}</td>
            <td class="mono muted" style="font-size:11px;white-space:nowrap">${fmtDateTime(r.recorded_at)}</td>
            <td class="muted" style="max-width:150px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(r.note || r.source_detail || "")}">${esc(r.note || r.source_detail || "--")}</td>
            <td class="right-col">
              <div class="row-actions">
                <button class="btn btn-tonal btn-sm" data-refetch-rent="${esc(r.goods_id)}" type="button">重抓</button>
                <button class="btn btn-ghost btn-sm" data-edit-rent="${esc(r.record_id)}" type="button">编辑</button>
                <button class="btn btn-ghost btn-sm btn-danger-ghost" data-del-rent="${esc(r.record_id)}" type="button">删除</button>
              </div>
            </td>
          </tr>`;
      })
      .join("");

    bindAllImgFallbacks(tbody);
    tbody.querySelectorAll("button[data-refetch-rent]").forEach((b) => {
      b.addEventListener("click", () => fetchLiveRentForItem(Number(b.dataset.refetchRent)));
    });
    tbody.querySelectorAll("button[data-edit-rent]").forEach((b) => {
      b.addEventListener("click", () => {
        const rec = state.rentalRecords.find((x) => Number(x.record_id) === Number(b.dataset.editRent));
        if (rec) openRentalModal(getItemById(rec.goods_id) || { goods_id: rec.goods_id, name_cn: rec.item_name_cn }, rec);
      });
    });
    tbody.querySelectorAll("button[data-del-rent]").forEach((b) => {
      b.addEventListener("click", async () => {
        const id = Number(b.dataset.delRent);
        const res = await callApi("delete_rental_record", id);
        if (res.ok) {
          if (Array.isArray(res.items)) state.items = res.items;
          toast("已删除租金记录", "info");
          await loadAndRenderRentals();
          renderOverviewKpis();
        } else {
          toast(res.error || "删除失败", "error");
        }
      });
    });
  }

  // ---------- View 4: Portfolio Positions ----------

  async function loadAndRenderPositions() {
    const res = await callApi("get_positions");
    if (res.ok && Array.isArray(res.positions)) {
      state.positionsExtra = res.positions;
    }
    renderPositions();
    renderStatusHeader();
  }

  function renderPositions() {
    const heldItems = state.items.filter((it) => it.position && it.position_analysis);
    let totalCost = 0;
    let totalNet = 0;
    let totalQty = 0;
    let alerts = 0;
    heldItems.forEach((it) => {
      const pa = it.position_analysis;
      const qty = Math.max(1, num(it.position.quantity, 1));
      totalQty += qty;
      totalCost += num(pa.buy_price, 0) * qty;
      totalNet += num(pa.net_proceeds_sell_min, 0);
      if (num(pa.risk_score, 0) >= 60 || String(pa.action_signal || "").includes("止损")) alerts += 1;
    });
    const pnl = totalNet - totalCost;
    const pnlPct = totalCost > 0 ? (pnl / totalCost) * 100 : 0;

    $("pos-kpi-cost").textContent = fmtCny(totalCost);
    $("pos-kpi-count").textContent = `共 ${heldItems.length} 笔持仓 / ${totalQty} 件`;
    $("pos-kpi-net").textContent = fmtCny(totalNet);
    const pnlEl = $("pos-kpi-pnl");
    pnlEl.textContent = fmtSignedCny(pnl);
    pnlEl.className = `kpi-value tabular ${pnl >= 0 ? "emerald" : "coral"}`;
    const pctEl = $("pos-kpi-pnl-pct");
    pctEl.textContent = heldItems.length ? `收益率 ${pnlPct >= 0 ? "+" : ""}${pnlPct.toFixed(2)}%` : "收益率 --";
    pctEl.className = `kpi-sub tabular ${pnl >= 0 ? "emerald" : "coral"}`;
    const alEl = $("pos-kpi-alerts");
    alEl.textContent = String(alerts);
    alEl.className = `kpi-value tabular ${alerts > 0 ? "coral" : "emerald"}`;

    const pf = state.positionsFilter;
    let filtered = heldItems.filter((it) => {
      const sig = String(it.position_analysis.action_signal || "");
      if (pf === "hold") return sig.includes("持有");
      if (pf === "watch") return sig.includes("观望") || sig.includes("警惕");
      if (pf === "stop") return sig.includes("止损");
      return true;
    });

    const sortKey = state.positionsSort;
    filtered.sort((a, b) => {
      const pa = a.position_analysis;
      const pb = b.position_analysis;
      if (sortKey === "pnl_desc") return num(pb.unrealized_pnl_pct, 0) - num(pa.unrealized_pnl_pct, 0);
      if (sortKey === "pnl_asc") return num(pa.unrealized_pnl_pct, 0) - num(pb.unrealized_pnl_pct, 0);
      if (sortKey === "cost_desc") {
        return num(pb.buy_price, 0) * num(b.position.quantity, 1) - num(pa.buy_price, 0) * num(a.position.quantity, 1);
      }
      return num(pb.risk_score, 0) - num(pa.risk_score, 0);
    });

    const grid = $("positions-grid");
    const empty = $("positions-empty");
    if (!filtered.length) {
      grid.innerHTML = "";
      empty.hidden = false;
      return;
    }
    empty.hidden = true;

    grid.innerHTML = filtered
      .map((it) => {
        const pos = it.position;
        const pa = it.position_analysis;
        const risk = Math.max(0, Math.min(100, num(pa.risk_score, 0)));
        const riskColor = risk >= 65 ? "var(--coral)" : risk >= 40 ? "var(--amber)" : "var(--emerald)";
        const pnlPos = num(pa.unrealized_pnl_cny, 0) >= 0;

        // Track min/max for threshold progress bar
        const pts = [pa.stop_loss_price, pa.buy_price, pa.buff_breakeven_price, pa.rmb_breakeven_price, pa.current_sell_min]
          .filter((v) => Number.isFinite(Number(v)) && Number(v) > 0)
          .map(Number);
        const minP = Math.min(...pts) * 0.96;
        const maxP = Math.max(...pts) * 1.04;
        const pctOf = (v) => `${Math.max(2, Math.min(98, ((Number(v) - minP) / Math.max(1e-6, maxP - minP)) * 100)).toFixed(1)}%`;

        const dPill = (label, v) => {
          if (v == null || !Number.isFinite(Number(v))) return `<span class="pill pill-muted">${label} --</span>`;
          const n = Number(v);
          return `<span class="pill ${n >= 0 ? "pill-emerald" : "pill-coral"} tabular">${label} ${n >= 0 ? "+" : ""}${n.toFixed(1)}%</span>`;
        };

        return `
          <article class="pos-card">
            <div class="pos-head">
              <div class="pos-thumb">
                <img loading="lazy" src="${esc(resolveIconUrl(it))}" alt="${esc(it.name_cn)}" />
              </div>
              <div class="pos-title-block">
                <div class="pos-name">${esc(it.name_cn)}</div>
                <div class="pos-meta-line">
                  <span class="pill pill-muted tabular">数量 ×${num(pos.quantity, 1)}</span>
                  <span>${esc(pos.platform || "网易BUFF")}</span>
                  <span class="mono">${fmtDateInput(pos.bought_at)}</span>
                </div>
              </div>
              <span class="pill ${signalPillClass(pa.action_signal)}">${esc(pa.action_signal)}</span>
            </div>

            <div class="threshold-box">
              <div class="threshold-legend-row">
                <div class="th-stat">
                  <div class="th-label">止损位</div>
                  <div class="th-val tabular coral">${fmtCny(pa.stop_loss_price)}</div>
                </div>
                <div class="th-stat">
                  <div class="th-label">买入单价</div>
                  <div class="th-val tabular">${fmtCny(pa.buy_price)}</div>
                </div>
                <div class="th-stat">
                  <div class="th-label">BUFF回本</div>
                  <div class="th-val tabular amber">${fmtCny(pa.buff_breakeven_price)}</div>
                </div>
                <div class="th-stat">
                  <div class="th-label">RMB回本</div>
                  <div class="th-val tabular blue">${fmtCny(pa.rmb_breakeven_price)}</div>
                </div>
              </div>
              <div class="threshold-track" title="圆点代表当前最低在售 ${fmtCny(pa.current_sell_min)}">
                <span class="th-tick stop" style="left:${pctOf(pa.stop_loss_price)}"></span>
                <span class="th-tick buy" style="left:${pctOf(pa.buy_price)}"></span>
                <span class="th-tick buff" style="left:${pctOf(pa.buff_breakeven_price)}"></span>
                <span class="th-tick rmb" style="left:${pctOf(pa.rmb_breakeven_price)}"></span>
                <span class="th-current" style="left:${pctOf(pa.current_sell_min)}"></span>
              </div>
            </div>

            <div class="pos-metrics-row">
              <div class="pos-mini-tile">
                <div class="pos-mini-label">当前最低在售</div>
                <div class="pos-mini-val tabular">${fmtCny(pa.current_sell_min)}</div>
              </div>
              <div class="pos-mini-tile">
                <div class="pos-mini-label">卖一净得 (RMB)</div>
                <div class="pos-mini-val tabular">${fmtCny(pa.net_proceeds_sell_min)}</div>
              </div>
              <div class="pos-mini-tile">
                <div class="pos-mini-label">未实现盈亏</div>
                <div class="pos-mini-val tabular ${pnlPos ? "emerald" : "coral"}">${fmtSignedCny(pa.unrealized_pnl_cny)} (${fmtPct(pa.unrealized_pnl_pct, true)})</div>
              </div>
            </div>

            <div class="urgency-row">
              <span class="urgency-label tabular">止损紧急度 ${risk.toFixed(0)}/100</span>
              <div class="urgency-track">
                <div class="urgency-fill" style="width:${risk}%;background:${riskColor}"></div>
              </div>
              <span class="pill pill-muted">${esc(pa.trend_status || "--")}</span>
            </div>

            <div class="pos-deltas">
              ${dPill("1日", pa.daily_change_pct)}
              ${dPill("7日", pa.change_7d_pct)}
              ${dPill("30日", pa.change_30d_pct)}
              <span class="pill pill-muted tabular">距RMB回本需 ${num(pa.needed_gain_to_rmb_breakeven_pct, 0) > 0 ? "+" + num(pa.needed_gain_to_rmb_breakeven_pct, 0).toFixed(1) + "%" : "已回本"}</span>
            </div>

            <div class="pos-advice">${esc(pa.estimated_stop_window || pa.summary_text || "")}</div>

            <div class="pos-foot">
              <button class="btn btn-tonal btn-sm" data-jump-chart="${esc(it.goods_id)}" type="button">查看止损图表</button>
              <div class="row-actions">
                <button class="btn btn-ghost btn-sm" data-pos-refresh="${esc(it.goods_id)}" type="button">刷新行情</button>
                <button class="btn btn-ghost btn-sm" data-pos-edit="${esc(it.goods_id)}" type="button">编辑</button>
                <button class="btn btn-ghost btn-sm btn-danger-ghost" data-pos-del="${esc(pos.position_id)}" type="button">删除</button>
              </div>
            </div>
          </article>`;
      })
      .join("");

    bindAllImgFallbacks(grid);
    grid.querySelectorAll("button[data-jump-chart]").forEach((b) => {
      b.addEventListener("click", () => {
        const gid = Number(b.dataset.jumpChart);
        state.selectedGoodsId = gid;
        state.chartTab = "position";
        setView("overview");
      });
    });
    grid.querySelectorAll("button[data-pos-refresh]").forEach((b) => {
      b.addEventListener("click", () => refreshSingleItem(Number(b.dataset.posRefresh), true));
    });
    grid.querySelectorAll("button[data-pos-edit]").forEach((b) => {
      b.addEventListener("click", () => {
        const it = getItemById(Number(b.dataset.posEdit));
        if (it) openPositionModal(it);
      });
    });
    grid.querySelectorAll("button[data-pos-del]").forEach((b) => {
      b.addEventListener("click", async () => {
        const res = await callApi("delete_position", Number(b.dataset.posDel));
        if (res.ok) {
          if (Array.isArray(res.items)) state.items = res.items;
          toast("已删除持仓记录", "info");
          renderPositions();
          renderOverviewKpis();
          renderStatusHeader();
        } else {
          toast(res.error || "删除持仓失败", "error");
        }
      });
    });
  }

  // ---------- Background Refresh & Item Actions ----------

  function setProgressUI(running, progress, total, text) {
    state.isTaskRunning = running;
    const bar = $("topbar-progress");
    const fill = $("topbar-progress-fill");
    const banner = $("task-banner");
    const btn = $("btn-refresh-all");
    btn.disabled = running;
    $("btn-batch-rent-overview").disabled = running;
    $("btn-batch-rent-view").disabled = running;

    if (!running) {
      bar.hidden = true;
      banner.hidden = true;
      return;
    }
    bar.hidden = false;
    banner.hidden = false;
    $("task-banner-text").textContent = text || "后台任务执行中…";
    $("task-banner-count").textContent = total > 0 ? `${progress}/${total}` : "…";
    if (total > 0) {
      bar.classList.remove("indeterminate");
      fill.style.width = `${Math.max(4, Math.min(100, (progress / total) * 100))}%`;
    } else {
      bar.classList.add("indeterminate");
    }
  }

  function startPollingTask() {
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollTimer = setInterval(async () => {
      const res = await callApi("get_refresh_status");
      if (!res.ok) return;
      if (res.status) state.status = res.status;
      if (res.running) {
        setProgressUI(true, num(res.progress, 0), num(res.total, 0), res.message || res.current_name || "正在同步数据…");
      } else {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
        setProgressUI(false, 0, 0, "");
        const itemsRes = await callApi("get_items", state.horizonDays, state.sellFeeRate, state.useLongTermRent);
        if (itemsRes.ok && Array.isArray(itemsRes.items)) {
          state.items = itemsRes.items;
          if (itemsRes.status) state.status = itemsRes.status;
        }
        renderAll();
        if (state.view === "rentals") await loadAndRenderRentals();
        if (state.view === "positions") await loadAndRenderPositions();
        toast(res.message || "后台刷新完成", "success");
      }
    }, 600);
  }

  async function startBatchRefresh(force) {
    setProgressUI(true, 0, state.items.length, "正在启动全量行情刷新…");
    const res = await callApi("refresh_all", Boolean(force));
    if (!res.ok) {
      setProgressUI(false, 0, 0, "");
      toast(res.error || "刷新启动失败", "error");
      return;
    }
    startPollingTask();
  }

  async function startBatchRentals() {
    setProgressUI(true, 0, state.items.length, "正在启动 BUFF 实盘租金抓取…");
    const res = await callApi("start_batch_rentals");
    if (!res.ok) {
      setProgressUI(false, 0, 0, "");
      toast(res.error || "批量抓取租金启动失败", "error");
      return;
    }
    startPollingTask();
  }

  async function refreshSingleItem(gid, includeOrderbook) {
    toast(`正在深度刷新 #${gid}…`, "info");
    const res = await callApi("refresh_item", Number(gid), Boolean(includeOrderbook));
    if (!res.ok) {
      toast(res.error || "刷新失败", "error");
      return;
    }
    if (res.item) upsertItem(res.item);
    if (res.status) state.status = res.status;
    renderAll();
    if (state.view === "positions") renderPositions();
    toast(res.message || "已更新最新行情", "success");
  }

  async function fetchLiveRentForItem(gid) {
    toast(`正在实时抓取 #${gid} BUFF 租金…`, "info");
    const res = await callApi("fetch_live_rental", Number(gid));
    if (!res.ok) {
      toast(res.error || "未获取到实盘租金报价", "warning");
      return null;
    }
    if (res.item) upsertItem(res.item);
    renderAll();
    if (state.view === "rentals") await loadAndRenderRentals();
    toast(res.message || "已抓取最新 BUFF 实盘租金", "success");
    return res.rental || null;
  }

  // ---------- Modals ----------

  function openModal(id) {
    const el = $(id);
    if (el) el.hidden = false;
  }

  function closeModal(id) {
    const el = $(id);
    if (el) el.hidden = true;
  }

  async function openCookieModal() {
    openModal("modal-cookie");
    const res = await callApi("get_cookie_preview");
    if (res.ok) {
      state.cookieSet = Boolean(res.cookie_set);
      $("cookie-preview-box").textContent = res.cookie_set ? res.masked || "已配置 Cookie" : "当前未配置 Cookie";
    }
    $("input-cookie").value = "";
    renderStatusHeader();
  }

  function openRentalModal(item, existingRec) {
    const targetItem = item || getItemById(state.selectedGoodsId);
    const rec = existingRec || (targetItem ? targetItem.rental : null);
    state.editingRental = {
      record_id: rec ? rec.record_id : null,
      goods_id: targetItem ? Number(targetItem.goods_id) : rec ? Number(rec.goods_id) : null,
      item_name_cn: (targetItem && targetItem.name_cn) || (rec && rec.item_name_cn) || "",
    };

    const selGroup = $("rent-item-select-group");
    const sel = $("rent-select-goods");
    if (!targetItem) {
      selGroup.hidden = false;
      sel.innerHTML = state.items.map((it) => `<option value="${esc(it.goods_id)}">${esc(it.name_cn)} (#${esc(it.goods_id)})</option>`).join("");
      if (state.items.length) {
        const first = state.items[0];
        state.editingRental.goods_id = Number(first.goods_id);
        state.editingRental.item_name_cn = first.name_cn;
        sel.value = String(first.goods_id);
      }
    } else {
      selGroup.hidden = true;
    }

    const active = getItemById(state.editingRental.goods_id);
    $("rent-modal-img").src = resolveIconUrl(active || state.editingRental.goods_id);
    attachImgFallback($("rent-modal-img"));
    $("rent-modal-name").textContent = state.editingRental.item_name_cn || "选择饰品";
    $("rent-modal-id").textContent = state.editingRental.goods_id ? `ID ${state.editingRental.goods_id}` : "ID --";

    $("rent-daily").value = rec && rec.daily_rent != null ? rec.daily_rent : "";
    $("rent-short").value = rec && rec.short_term_daily_rent != null ? rec.short_term_daily_rent : "";
    $("rent-long").value = rec && rec.long_term_daily_rent != null ? rec.long_term_daily_rent : "";
    $("rent-deposit").value = rec && rec.deposit != null ? rec.deposit : "";
    $("rent-platform").value = (rec && rec.platform) || "悠悠有品";
    $("rent-note").value = (rec && rec.note) || "";
    openModal("modal-rental");
  }

  function updatePositionLivePreview() {
    const buyPrice = num($("pos-buy-price").value, 0);
    const qty = Math.max(1, Math.round(num($("pos-qty").value, 1)));
    const sRate = Math.max(0, Math.min(0.5, num($("pos-sell-fee").value, 1.5) / 100));
    const wRate = Math.max(0, Math.min(0.5, num($("pos-withdraw-fee").value, 1.0) / 100));
    const stopPct = Math.max(0.01, Math.min(0.6, num($("pos-stop-pct").value, 12.0) / 100));
    const minFee = 2.0;

    if (buyPrice <= 0) {
      $("lp-buff-be").textContent = "--";
      $("lp-rmb-be").textContent = "--";
      $("lp-stop-price").textContent = "--";
      $("lp-net-pnl").textContent = "--";
      return;
    }

    const buffBe = buyPrice / Math.max(0.01, 1 - sRate);
    const totalCost = buyPrice * qty;
    const reqBal = wRate > 0 ? Math.max(totalCost / Math.max(0.01, 1 - wRate), totalCost + minFee) : totalCost;
    const rmbBe = reqBal / Math.max(0.01, 1 - sRate) / qty;
    const stopPrice = buyPrice * (1 - stopPct);

    $("lp-buff-be").textContent = fmtCny(buffBe, 2);
    $("lp-rmb-be").textContent = fmtCny(rmbBe, 2);
    $("lp-stop-price").textContent = fmtCny(stopPrice, 2);

    const active = state.editingPosition ? getItemById(state.editingPosition.goods_id) : null;
    const sellMin = num(active && active.snapshot && active.snapshot.sell_min_price, 0);
    const pnlEl = $("lp-net-pnl");
    if (sellMin > 0) {
      const gross = sellMin * qty;
      const bal = gross * (1 - sRate);
      const wFee = wRate > 0 ? Math.max(bal * wRate, minFee) : 0;
      const netRmb = Math.max(0, bal - wFee);
      const pnl = netRmb - totalCost;
      pnlEl.textContent = fmtSignedCny(pnl);
      pnlEl.className = `lp-value tabular ${pnl >= 0 ? "emerald" : "coral"}`;
    } else {
      pnlEl.textContent = "--";
      pnlEl.className = "lp-value tabular";
    }
  }

  function openPositionModal(item) {
    const targetItem = item || null;
    const pos = targetItem ? targetItem.position : null;
    state.editingPosition = {
      position_id: pos ? pos.position_id : null,
      goods_id: targetItem ? Number(targetItem.goods_id) : state.items.length ? Number(state.items[0].goods_id) : null,
      item_name_cn: targetItem ? targetItem.name_cn : state.items.length ? state.items[0].name_cn : "",
    };

    const selGroup = $("pos-item-select-group");
    const sel = $("pos-select-goods");
    if (!targetItem) {
      selGroup.hidden = false;
      sel.innerHTML = state.items.map((it) => `<option value="${esc(it.goods_id)}">${esc(it.name_cn)} (#${esc(it.goods_id)})</option>`).join("");
      if (state.editingPosition.goods_id) sel.value = String(state.editingPosition.goods_id);
    } else {
      selGroup.hidden = true;
    }

    const active = getItemById(state.editingPosition.goods_id);
    const sellMin = num(active && active.snapshot && active.snapshot.sell_min_price, 0);
    $("pos-modal-img").src = resolveIconUrl(active || state.editingPosition.goods_id);
    attachImgFallback($("pos-modal-img"));
    $("pos-modal-name").textContent = (active && active.name_cn) || state.editingPosition.item_name_cn || "选择饰品";
    $("pos-modal-id").textContent = state.editingPosition.goods_id ? `ID ${state.editingPosition.goods_id}` : "ID --";
    $("pos-modal-mkt-price").textContent = sellMin > 0 ? `当前卖一 ${fmtCny(sellMin)}` : "当前卖一 --";

    $("pos-buy-price").value = pos ? pos.buy_price : sellMin > 0 ? Math.round(sellMin) : "";
    $("pos-qty").value = pos ? pos.quantity : 1;
    $("pos-date").value = pos ? fmtDateInput(pos.bought_at) : fmtDateInput(Date.now());
    $("pos-platform").value = (pos && pos.platform) || "网易BUFF";
    $("pos-sell-fee").value = pos ? (num(pos.sell_fee_rate, state.sellFeeRate) * 100).toFixed(1) : (state.sellFeeRate * 100).toFixed(1);
    $("pos-withdraw-fee").value = pos ? (num(pos.withdraw_fee_rate, 0.01) * 100).toFixed(1) : "1.0";
    $("pos-stop-pct").value = pos ? (num(pos.stop_loss_pct, 0.12) * 100).toFixed(1) : "12.0";
    $("pos-note").value = (pos && pos.note) || "";
    updatePositionLivePreview();
    openModal("modal-position");
  }

  function extractBuffId(raw) {
    const text = String(raw || "").trim();
    if (/^\d{4,9}$/.test(text)) return Number(text);
    const m = text.match(/\/goods\/(\d{4,9})/);
    return m ? Number(m[1]) : null;
  }

  function renderAddResults(list, label) {
    $("add-results-label").textContent = label || "";
    const box = $("add-results-list");
    if (!list.length) {
      box.innerHTML = '<div class="table-empty">未找到匹配结果，可尝试输入 BUFF ID 或点击「联网搜BUFF」</div>';
      return;
    }
    box.innerHTML = list
      .map((it) => {
        const watched = isWatched(it.goods_id);
        return `
          <div class="add-result-row">
            <img loading="lazy" src="${esc(resolveIconUrl(it))}" alt="${esc(it.name_cn)}" />
            <div class="add-result-meta">
              <div class="add-result-name">${esc(it.name_cn)}</div>
              <div class="add-result-sub">${esc(it.market_hash_name || it.name_en || "")} · <span class="mono">#${esc(it.goods_id)}</span></div>
            </div>
            <button class="btn ${watched ? "btn-ghost" : "btn-tonal"} btn-sm" data-modal-add="${esc(it.goods_id)}" ${watched ? "disabled" : ""} type="button">
              ${watched ? "✓ 已关注" : "+ 添加"}
            </button>
          </div>`;
      })
      .join("");
    bindAllImgFallbacks(box);
    box.querySelectorAll("button[data-modal-add]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const gid = Number(btn.dataset.modalAdd);
        btn.disabled = true;
        btn.textContent = "添加中…";
        const res = await callApi("add_watchlist_items", [gid]);
        if (res.ok) {
          if (Array.isArray(res.items)) state.items = res.items;
          btn.className = "btn btn-ghost btn-sm";
          btn.textContent = "✓ 已关注";
          renderAll();
          toast(`已添加关注 #${gid}`, "success");
        } else {
          btn.disabled = false;
          btn.textContent = "+ 添加";
          toast(res.error || "添加失败", "error");
        }
      });
    });
  }

  async function runAddLocalSearch() {
    const q = $("add-query-input").value.trim();
    const id = extractBuffId(q);
    const direct = $("add-direct-bar");
    if (id) {
      direct.hidden = false;
      $("add-direct-label").textContent = `识别到 BUFF goods_id: ${id}`;
      $("btn-add-direct-id").dataset.gid = String(id);
    } else {
      direct.hidden = true;
    }
    const res = await callApi("search_catalog", q, "", "", "", "all", 0, 24);
    if (res.ok) {
      renderAddResults(res.items || [], `本地库匹配 ${num(res.total, 0)} 款（展示前 ${(res.items || []).length} 款）`);
    } else {
      toast(res.error || "本地搜索失败", "error");
    }
  }

  async function runAddRemoteSearch() {
    const q = $("add-query-input").value.trim();
    if (!q) {
      toast("请输入搜索关键词或 ID", "warning");
      return;
    }
    $("add-results-label").textContent = "正在联网搜索网易 BUFF…";
    const res = await callApi("search_remote_items", q);
    if (res.ok) {
      renderAddResults(res.items || [], res.message || `联网返回 ${(res.items || []).length} 条结果`);
    } else {
      $("add-results-label").textContent = res.error || "联网搜索失败";
      toast(res.error || "联网搜索失败", "warning");
    }
  }

  function renderAll() {
    renderStatusHeader();
    renderOverview();
  }

  // ---------- Event Binding ----------

  function bindEvents() {
    // Sidebar navigation
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => setView(btn.dataset.view));
    });

    // Top bar actions
    $("btn-theme-toggle").addEventListener("click", () => {
      applyTheme(state.theme === "dark" ? "light" : "dark", true);
    });
    $("btn-refresh-all").addEventListener("click", () => startBatchRefresh(true));
    $("auto-refresh-select").addEventListener("change", (e) => {
      state.autoRefreshSec = Number(e.target.value) || 0;
      configureAutoRefresh();
      callApi("save_analysis_prefs", state.horizonDays, state.sellFeeRate, state.useLongTermRent, state.autoRefreshSec);
      toast(state.autoRefreshSec > 0 ? `已设自动刷新：每 ${state.autoRefreshSec} 秒` : "已关闭自动刷新", "info");
    });
    $("btn-cookie").addEventListener("click", openCookieModal);
    $("btn-export-csv").addEventListener("click", async () => {
      const res = await callApi("export_csv", state.horizonDays, state.sellFeeRate, state.useLongTermRent);
      if (res.cancelled) return;
      if (res.ok) toast(`已导出 CSV：${res.path || "保存成功"}`, "success");
      else toast(res.error || "导出 CSV 失败", "error");
    });

    // Overview filters & sorting
    document.querySelectorAll("#overview-category-pills .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.overviewCategory = btn.dataset.cat;
        document.querySelectorAll("#overview-category-pills .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        renderWatchlistTable();
      });
    });
    $("overview-search").addEventListener("input", (e) => {
      state.overviewSearch = e.target.value;
      renderWatchlistTable();
    });
    document.querySelectorAll("#watchlist-table thead th.sortable").forEach((th) => {
      th.addEventListener("click", () => {
        const key = th.dataset.sort;
        if (state.overviewSort.key === key) {
          state.overviewSort.dir = state.overviewSort.dir === "asc" ? "desc" : "asc";
        } else {
          state.overviewSort = { key, dir: key === "name" ? "asc" : "desc" };
        }
        renderWatchlistTable();
      });
    });
    $("btn-open-add-modal").addEventListener("click", () => {
      openModal("modal-add-item");
      runAddLocalSearch();
    });
    $("btn-batch-rent-overview").addEventListener("click", startBatchRentals);

    // Inspector actions
    $("btn-deep-refresh").addEventListener("click", () => {
      if (state.selectedGoodsId) refreshSingleItem(state.selectedGoodsId, true);
    });
    $("btn-fetch-rent-item").addEventListener("click", () => {
      if (state.selectedGoodsId) fetchLiveRentForItem(state.selectedGoodsId);
    });
    $("btn-edit-rent-item").addEventListener("click", () => {
      const it = getItemById(state.selectedGoodsId);
      if (it) openRentalModal(it);
    });
    $("btn-edit-pos-item").addEventListener("click", () => {
      const it = getItemById(state.selectedGoodsId);
      if (it) openPositionModal(it);
    });
    $("btn-open-buff").addEventListener("click", () => {
      if (state.selectedGoodsId) callApi("open_buff_url", state.selectedGoodsId);
    });
    $("btn-remove-item").addEventListener("click", async () => {
      if (!state.selectedGoodsId) return;
      const gid = state.selectedGoodsId;
      const res = await callApi("remove_watchlist_item", gid);
      if (res.ok) {
        if (Array.isArray(res.items)) state.items = res.items;
        state.selectedGoodsId = state.items.length ? state.items[0].goods_id : null;
        renderAll();
        toast(`已移出关注 #${gid}`, "info");
      } else {
        toast(res.error || "移出失败", "error");
      }
    });

    // Chart tabs & controls
    document.querySelectorAll("#chart-tabs .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.chartTab = btn.dataset.tab;
        renderInspector();
      });
    });
    document.querySelectorAll("#horizon-chips .chip-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.horizonDays = Number(btn.dataset.horizon) || 90;
        savePrefsAndReload();
      });
    });
    document.querySelectorAll("#fee-chips .chip-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.sellFeeRate = Number(btn.dataset.fee) || 0.015;
        savePrefsAndReload();
      });
    });
    $("toggle-long-term").addEventListener("change", (e) => {
      state.useLongTermRent = Boolean(e.target.checked);
      savePrefsAndReload();
    });

    // Gallery filters
    let galTimer = null;
    $("gallery-search").addEventListener("input", (e) => {
      state.galleryQuery = e.target.value;
      state.galleryOffset = 0;
      clearTimeout(galTimer);
      galTimer = setTimeout(fetchGalleryPage, 220);
    });
    $("gallery-knife").addEventListener("change", (e) => {
      state.galleryKnife = e.target.value;
      state.galleryOffset = 0;
      populateFinishSelect();
      fetchGalleryPage();
    });
    $("gallery-finish").addEventListener("change", (e) => {
      state.galleryFinish = e.target.value;
      state.galleryOffset = 0;
      fetchGalleryPage();
    });
    $("gallery-wear").addEventListener("change", (e) => {
      state.galleryWear = e.target.value;
      state.galleryOffset = 0;
      fetchGalleryPage();
    });
    $("gallery-stattrak").addEventListener("change", (e) => {
      state.galleryStattrak = e.target.value;
      state.galleryOffset = 0;
      fetchGalleryPage();
    });
    $("btn-gallery-reset").addEventListener("click", () => {
      state.galleryQuery = "";
      state.galleryKnife = "";
      state.galleryFinish = "";
      state.galleryWear = "";
      state.galleryStattrak = "all";
      state.galleryOffset = 0;
      $("gallery-search").value = "";
      $("gallery-knife").value = "";
      $("gallery-wear").value = "";
      $("gallery-stattrak").value = "all";
      populateFinishSelect();
      fetchGalleryPage();
    });
    $("btn-gal-prev").addEventListener("click", () => {
      state.galleryOffset = Math.max(0, state.galleryOffset - GALLERY_PAGE_SIZE);
      fetchGalleryPage();
    });
    $("btn-gal-next").addEventListener("click", () => {
      if (state.galleryOffset + GALLERY_PAGE_SIZE < state.galleryTotal) {
        state.galleryOffset += GALLERY_PAGE_SIZE;
        fetchGalleryPage();
      }
    });

    // Rentals view
    document.querySelectorAll("#rentals-source-filter .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.rentalsSourceFilter = btn.dataset.src;
        document.querySelectorAll("#rentals-source-filter .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        renderRentals();
      });
    });
    $("rentals-search").addEventListener("input", (e) => {
      state.rentalsSearch = e.target.value;
      renderRentals();
    });
    $("btn-batch-rent-view").addEventListener("click", startBatchRentals);
    $("btn-new-rental-record").addEventListener("click", () => openRentalModal(null, null));

    // Positions view
    document.querySelectorAll("#positions-filter-pills .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.positionsFilter = btn.dataset.pf;
        document.querySelectorAll("#positions-filter-pills .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        renderPositions();
      });
    });
    $("positions-sort").addEventListener("change", (e) => {
      state.positionsSort = e.target.value;
      renderPositions();
    });
    $("btn-new-position").addEventListener("click", () => openPositionModal(null));
    $("btn-empty-add-position").addEventListener("click", () => openPositionModal(null));

    // Modal close buttons & backdrop click
    document.querySelectorAll("[data-close-modal]").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
    });
    document.querySelectorAll(".modal-backdrop").forEach((bd) => {
      bd.addEventListener("click", (e) => {
        if (e.target === bd) bd.hidden = true;
      });
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        document.querySelectorAll(".modal-backdrop").forEach((bd) => {
          bd.hidden = true;
        });
      }
    });

    // Cookie modal
    $("btn-save-cookie").addEventListener("click", async () => {
      const val = $("input-cookie").value.trim();
      const res = await callApi("set_cookie", val);
      if (res.ok) {
        state.cookieSet = Boolean(res.cookie_set);
        $("cookie-preview-box").textContent = res.cookie_set ? res.masked || "已配置" : "未配置 Cookie";
        renderStatusHeader();
        closeModal("modal-cookie");
        toast(res.cookie_set ? "已保存 BUFF Cookie 凭据" : "已清除 Cookie", "success");
      } else {
        toast(res.error || "保存 Cookie 失败", "error");
      }
    });
    $("btn-clear-cookie").addEventListener("click", async () => {
      const res = await callApi("set_cookie", "");
      if (res.ok) {
        state.cookieSet = false;
        $("cookie-preview-box").textContent = "当前未配置 Cookie";
        $("input-cookie").value = "";
        renderStatusHeader();
        toast("已清除 Cookie", "info");
      }
    });

    // Rental modal
    $("rent-select-goods").addEventListener("change", (e) => {
      const it = getItemById(Number(e.target.value));
      if (it && state.editingRental) {
        state.editingRental.goods_id = Number(it.goods_id);
        state.editingRental.item_name_cn = it.name_cn;
        $("rent-modal-img").src = resolveIconUrl(it);
        $("rent-modal-name").textContent = it.name_cn;
        $("rent-modal-id").textContent = `ID ${it.goods_id}`;
      }
    });
    $("btn-modal-fetch-live-rent").addEventListener("click", async () => {
      const gid = state.editingRental && state.editingRental.goods_id;
      if (!gid) return;
      const rental = await fetchLiveRentForItem(gid);
      if (rental) {
        $("rent-daily").value = rental.daily_rent != null ? rental.daily_rent : "";
        $("rent-short").value = rental.short_term_daily_rent != null ? rental.short_term_daily_rent : "";
        $("rent-long").value = rental.long_term_daily_rent != null ? rental.long_term_daily_rent : "";
        $("rent-deposit").value = rental.deposit != null ? rental.deposit : "";
        if (rental.platform) $("rent-platform").value = rental.platform;
      }
    });
    $("btn-save-rental").addEventListener("click", async () => {
      const daily = num($("rent-daily").value, NaN);
      const gid = state.editingRental && state.editingRental.goods_id;
      if (!gid) { toast("请先选择饰品", "warning"); return; }
      if (!Number.isFinite(daily) || daily < 0) { toast("请输入有效的日租金金额", "warning"); return; }
      const shortRaw = $("rent-short").value.trim();
      const longRaw = $("rent-long").value.trim();
      const payload = {
        goods_id: gid,
        item_name_cn: state.editingRental.item_name_cn || "",
        daily_rent: daily,
        short_term_daily_rent: shortRaw === "" ? null : num(shortRaw, null),
        long_term_daily_rent: longRaw === "" ? null : num(longRaw, null),
        deposit: Math.max(0, num($("rent-deposit").value, 0)),
        platform: $("rent-platform").value || "悠悠有品",
        note: $("rent-note").value.trim(),
      };
      if (state.editingRental.record_id) payload.record_id = state.editingRental.record_id;
      const res = await callApi("save_rental_record", payload);
      if (res.ok) {
        if (res.item) upsertItem(res.item);
        closeModal("modal-rental");
        renderAll();
        if (state.view === "rentals") await loadAndRenderRentals();
        toast("已保存租金记录", "success");
      } else {
        toast(res.error || "保存租金失败", "error");
      }
    });

    // Position modal
    $("pos-select-goods").addEventListener("change", (e) => {
      const it = getItemById(Number(e.target.value));
      if (it && state.editingPosition) {
        state.editingPosition.goods_id = Number(it.goods_id);
        state.editingPosition.item_name_cn = it.name_cn;
        $("pos-modal-img").src = resolveIconUrl(it);
        $("pos-modal-name").textContent = it.name_cn;
        $("pos-modal-id").textContent = `ID ${it.goods_id}`;
        const sm = num(it.snapshot && it.snapshot.sell_min_price, 0);
        $("pos-modal-mkt-price").textContent = sm > 0 ? `当前卖一 ${fmtCny(sm)}` : "当前卖一 --";
        updatePositionLivePreview();
      }
    });
    ["pos-buy-price", "pos-qty", "pos-sell-fee", "pos-withdraw-fee", "pos-stop-pct"].forEach((id) => {
      $(id).addEventListener("input", updatePositionLivePreview);
    });
    $("btn-save-position").addEventListener("click", async () => {
      const gid = state.editingPosition && state.editingPosition.goods_id;
      const buyPrice = num($("pos-buy-price").value, NaN);
      if (!gid) { toast("请先选择饰品", "warning"); return; }
      if (!Number.isFinite(buyPrice) || buyPrice <= 0) { toast("请输入有效的买入单价", "warning"); return; }
      const dateStr = $("pos-date").value;
      const boughtAt = dateStr ? Math.floor(new Date(dateStr + "T12:00:00").getTime() / 1000) : Math.floor(Date.now() / 1000);
      const payload = {
        goods_id: gid,
        item_name_cn: state.editingPosition.item_name_cn || "",
        buy_price: buyPrice,
        quantity: Math.max(1, Math.round(num($("pos-qty").value, 1))),
        bought_at: Number.isFinite(boughtAt) ? boughtAt : Math.floor(Date.now() / 1000),
        platform: $("pos-platform").value || "网易BUFF",
        sell_fee_rate: Math.max(0, Math.min(0.5, num($("pos-sell-fee").value, 1.5) / 100)),
        withdraw_fee_rate: Math.max(0, Math.min(0.5, num($("pos-withdraw-fee").value, 1.0) / 100)),
        stop_loss_pct: Math.max(0.01, Math.min(0.6, num($("pos-stop-pct").value, 12.0) / 100)),
        note: $("pos-note").value.trim(),
      };
      if (state.editingPosition.position_id) payload.position_id = state.editingPosition.position_id;
      const res = await callApi("save_position", payload);
      if (res.ok) {
        if (res.item) upsertItem(res.item);
        closeModal("modal-position");
        renderAll();
        if (state.view === "positions") await loadAndRenderPositions();
        toast("已保存持仓记录", "success");
      } else {
        toast(res.error || "保存持仓失败", "error");
      }
    });

    // Add item modal
    $("add-query-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter") runAddLocalSearch();
    });
    $("btn-add-search-local").addEventListener("click", runAddLocalSearch);
    $("btn-add-search-remote").addEventListener("click", runAddRemoteSearch);
    $("btn-add-direct-id").addEventListener("click", async (e) => {
      const gid = Number(e.target.dataset.gid);
      if (!gid) return;
      const res = await callApi("add_watchlist_items", [gid]);
      if (res.ok) {
        if (Array.isArray(res.items)) state.items = res.items;
        renderAll();
        toast(`已添加关注 #${gid}`, "success");
        closeModal("modal-add-item");
      } else {
        toast(res.error || "添加失败", "error");
      }
    });
    $("btn-restore-vanilla").addEventListener("click", async () => {
      const res = await callApi("restore_vanilla_watchlist");
      if (res.ok) {
        if (Array.isArray(res.items)) state.items = res.items;
        renderAll();
        toast("已恢复全部 20 款无涂装刀具", "success");
        closeModal("modal-add-item");
      } else {
        toast(res.error || "恢复失败", "error");
      }
    });
  }

  // ---------- Debug Helper for Automated Screenshot Verification ----------

  window.__appDebug = {
    setView: (view) => setView(view),
    setTheme: (theme) => applyTheme(theme, true),
    selectItem: (goodsId) => selectItem(goodsId),
    setChartTab: (tab) => {
      state.chartTab = tab;
      renderInspector();
    },
    openModal: (modalId) => {
      if (modalId === "modal-cookie") openCookieModal();
      else if (modalId === "modal-rental") openRentalModal(getItemById(state.selectedGoodsId));
      else if (modalId === "modal-position") openPositionModal(getItemById(state.selectedGoodsId));
      else if (modalId === "modal-add-item") { openModal("modal-add-item"); runAddLocalSearch(); }
      else openModal(modalId);
    },
    closeModal: (modalId) => closeModal(modalId),
    getState: () => ({
      theme: state.theme,
      view: state.view,
      chartTab: state.chartTab,
      selectedGoodsId: state.selectedGoodsId,
      itemsCount: state.items.length,
      galleryTotal: state.galleryTotal,
    }),
  };

  // ---------- Bootstrap ----------

  async function bootstrap() {
    if (state.booted) return;
    const bootStatus = $("boot-status");
    if (bootStatus) bootStatus.textContent = "正在加载关注列表与本地行情…";

    const res = await callApi("get_bootstrap");
    if (!res.ok) {
      if (bootStatus) bootStatus.textContent = res.error || "连接本地引擎失败";
      toast(res.error || "初始化失败", "error");
      // Hide overlay after short pause so UI remains inspectable
      setTimeout(() => $("boot-overlay").classList.add("hidden"), 900);
      return;
    }

    state.booted = true;
    state.theme = res.theme === "light" ? "light" : "dark";
    state.cookieSet = Boolean(res.cookie_set);
    state.autoRefreshSec = res.auto_refresh_sec != null ? num(res.auto_refresh_sec, 60) : 60;
    state.sellFeeRate = res.sell_fee_rate != null ? num(res.sell_fee_rate, 0.015) : 0.015;
    state.horizonDays = res.horizon_days != null ? num(res.horizon_days, 90) : 90;
    state.useLongTermRent = res.use_long_term_rent !== false;
    state.status = res.status || {};
    state.items = Array.isArray(res.items) ? res.items : [];

    if (state.items.length) {
      state.selectedGoodsId = state.items[0].goods_id;
    }

    applyTheme(state.theme, false);
    renderAll();
    configureAutoRefresh();

    // Load rental count quietly for sidebar badge
    callApi("get_rental_records", null).then((rr) => {
      if (rr.ok && Array.isArray(rr.records)) {
        state.rentalRecords = rr.records;
        renderStatusHeader();
      }
    });

    // Check if a background task is already running
    callApi("get_refresh_status").then((st) => {
      if (st.ok && st.running) startPollingTask();
    });

    setTimeout(() => {
      $("boot-overlay").classList.add("hidden");
      if (chartRenderer) {
        chartRenderer.resize();
        chartRenderer.render();
      }
    }, 180);
  }

  function init() {
    chartRenderer = new window.BuffChartRenderer(
      $("detail-chart"),
      $("chart-tooltip"),
      $("chart-legend"),
      $("chart-empty-cta"),
      $("chart-empty-text"),
      $("chart-empty-btn")
    );
    bindEvents();
    bindAllImgFallbacks(document);

    if (getApi()) {
      bootstrap();
    } else {
      window.addEventListener("pywebviewready", () => bootstrap(), { once: true });
      // Gentle fallback notice if opened directly outside pywebview
      setTimeout(() => {
        if (!state.booted && !getApi()) {
          $("boot-status").textContent = "未检测到桌面壳 (pywebview)，请通过主程序启动";
        }
      }, 4500);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
