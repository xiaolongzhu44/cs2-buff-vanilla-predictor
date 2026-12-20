/* BUFF Lens — Offline HiDPI Canvas Chart Engine
 * Renders:
 *  1. forecast — Historical prices + 90-day floor/median/upper fan & support line
 *  2. rent     — Cumulative rent vs buy downside/median cost with crossover marker
 *  3. position — Holding price curve + buy/BUFF BE/RMB BE/stop-loss/support reference lines
 */
(function (global) {
  "use strict";

  function readTokens() {
    const cs = getComputedStyle(document.documentElement);
    const get = (name, fallback) => cs.getPropertyValue(name).trim() || fallback;
    const isLight = document.documentElement.getAttribute("data-theme") === "light";
    return {
      isLight,
      inkPrimary: get("--ink-primary", isLight ? "#0F172A" : "#E8EDF7"),
      inkSecondary: get("--ink-secondary", isLight ? "#475569" : "#9AA5B8"),
      inkMuted: get("--ink-muted", isLight ? "#64748B" : "#6B778D"),
      cardBg: get("--bg-card", isLight ? "#FFFFFF" : "#151C29"),
      gridLine: get("--grid-line", isLight ? "rgba(15,23,42,0.07)" : "rgba(255,255,255,0.06)"),
      border: get("--border-strong", isLight ? "#CBD5E1" : "rgba(255,255,255,0.16)"),
      accent: get("--accent", isLight ? "#1A73E8" : "#8AB4F8"),
      accentSolid: get("--accent-solid", isLight ? "#1A73E8" : "#4F8BFF"),
      emerald: get("--emerald", isLight ? "#059669" : "#34D399"),
      amber: get("--amber", isLight ? "#D97706" : "#FBBF24"),
      coral: get("--coral", isLight ? "#DC2626" : "#F87171"),
      violet: get("--violet", isLight ? "#7C3AED" : "#A78BFA"),
      fontSans: get("--font-sans", '"Segoe UI", "Microsoft YaHei UI", sans-serif'),
      fontMono: get("--font-mono", '"Cascadia Code", Consolas, monospace'),
    };
  }

  function hexToRgba(color, alpha) {
    if (!color) return `rgba(138,180,248,${alpha})`;
    const c = color.trim();
    if (c.startsWith("#")) {
      let hex = c.slice(1);
      if (hex.length === 3) {
        hex = hex.split("").map((ch) => ch + ch).join("");
      }
      if (hex.length === 6) {
        const r = parseInt(hex.slice(0, 2), 16);
        const g = parseInt(hex.slice(2, 4), 16);
        const b = parseInt(hex.slice(4, 6), 16);
        return `rgba(${r},${g},${b},${alpha})`;
      }
    }
    const rgb = c.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/);
    if (rgb) return `rgba(${rgb[1]},${rgb[2]},${rgb[3]},${alpha})`;
    return c;
  }

  function isFiniteNum(v) {
    return typeof v === "number" && Number.isFinite(v);
  }

  function fmtCny(v) {
    if (!isFiniteNum(v)) return "--";
    const abs = Math.abs(v);
    const digits = abs >= 1000 ? 0 : abs >= 100 ? 1 : 2;
    return "¥" + v.toLocaleString("zh-CN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  }

  function fmtDateShort(raw) {
    if (!raw) return "";
    if (typeof raw === "string") {
      const m = raw.match(/(\d{4})-(\d{2})-(\d{2})/);
      if (m) return `${m[2]}/${m[3]}`;
      return raw.slice(0, 6);
    }
    const ts = raw > 1e10 ? raw : raw * 1000;
    const d = new Date(ts);
    if (Number.isNaN(d.getTime())) return "";
    return `${String(d.getMonth() + 1).padStart(2, "0")}/${String(d.getDate()).padStart(2, "0")}`;
  }

  function niceBounds(values, padRatio) {
    const clean = values.filter(isFiniteNum);
    if (!clean.length) return { min: 0, max: 100 };
    let min = Math.min(...clean);
    let max = Math.max(...clean);
    if (min === max) {
      const pad = Math.max(10, Math.abs(min) * 0.08);
      return { min: Math.max(0, min - pad), max: max + pad };
    }
    const span = max - min;
    const r = padRatio == null ? 0.12 : padRatio;
    min = min - span * r;
    max = max + span * r;
    if (min < 0 && Math.min(...clean) >= 0) min = 0;
    return { min, max };
  }

  function resolveRentAnalysis(item, horizonDays) {
    if (!item) return null;
    if (item.rent_horizons && item.rent_horizons[String(horizonDays)]) {
      return item.rent_horizons[String(horizonDays)];
    }
    return item.rent_analysis || null;
  }

  function escapeHtml(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  class BuffChartRenderer {
    constructor(canvas, tooltipEl, legendEl, emptyCtaEl, emptyTextEl, emptyBtnEl) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.tooltipEl = tooltipEl;
      this.legendEl = legendEl;
      this.emptyCtaEl = emptyCtaEl;
      this.emptyTextEl = emptyTextEl;
      this.emptyBtnEl = emptyBtnEl;

      this.state = {
        tab: "forecast",
        item: null,
        horizonDays: 90,
        hoverIndex: null,
        onEmptyAction: null,
      };
      this.geometry = null;
      this.width = 0;
      this.height = 0;
      this.dpr = 1;

      this._bindEvents();
      this._observeResize();
    }

    _bindEvents() {
      this.canvas.addEventListener("mousemove", (e) => {
        if (!this.geometry || !this.geometry.pointsCount) return;
        const rect = this.canvas.getBoundingClientRect();
        const x = e.clientX - rect.left;
        const { plotLeft, plotRight, pointsCount } = this.geometry;
        if (x < plotLeft - 8 || x > plotRight + 8) {
          if (this.state.hoverIndex !== null) {
            this.state.hoverIndex = null;
            this._hideTooltip();
            this.render();
          }
          return;
        }
        const ratio = Math.max(0, Math.min(1, (x - plotLeft) / Math.max(1, plotRight - plotLeft)));
        const idx = pointsCount <= 1 ? 0 : Math.round(ratio * (pointsCount - 1));
        if (idx !== this.state.hoverIndex) {
          this.state.hoverIndex = idx;
          this.render();
        }
      });

      this.canvas.addEventListener("mouseleave", () => {
        if (this.state.hoverIndex !== null) {
          this.state.hoverIndex = null;
          this._hideTooltip();
          this.render();
        }
      });

      if (this.emptyBtnEl) {
        this.emptyBtnEl.addEventListener("click", () => {
          if (typeof this.state.onEmptyAction === "function") {
            this.state.onEmptyAction(this.state.tab, this.state.item);
          }
        });
      }
    }

    _observeResize() {
      if (typeof ResizeObserver !== "undefined" && this.canvas.parentElement) {
        this._ro = new ResizeObserver(() => {
          this.resize();
          this.render();
        });
        this._ro.observe(this.canvas.parentElement);
      }
      window.addEventListener("resize", () => {
        this.resize();
        this.render();
      });
    }

    resize() {
      const parent = this.canvas.parentElement;
      if (!parent) return;
      const rect = parent.getBoundingClientRect();
      const w = Math.max(240, Math.floor(rect.width));
      const h = Math.max(160, Math.floor(rect.height));
      const dpr = Math.min(2.5, window.devicePixelRatio || 1);
      if (w !== this.width || h !== this.height || dpr !== this.dpr) {
        this.width = w;
        this.height = h;
        this.dpr = dpr;
        this.canvas.width = Math.floor(w * dpr);
        this.canvas.height = Math.floor(h * dpr);
        this.canvas.style.width = w + "px";
        this.canvas.style.height = h + "px";
      }
    }

    update({ tab, item, horizonDays, onEmptyAction }) {
      const tabChanged = tab && tab !== this.state.tab;
      const itemChanged = item !== this.state.item;
      if (tab) this.state.tab = tab;
      if (item !== undefined) this.state.item = item;
      if (horizonDays) this.state.horizonDays = horizonDays;
      if (onEmptyAction !== undefined) this.state.onEmptyAction = onEmptyAction;
      if (tabChanged || itemChanged) {
        this.state.hoverIndex = null;
        this._hideTooltip();
      }
      this.resize();
      this.render();
    }

    _hideTooltip() {
      if (this.tooltipEl) this.tooltipEl.hidden = true;
    }

    _showTooltip(anchorX, anchorY, title, rows) {
      if (!this.tooltipEl) return;
      const rowsHtml = rows
        .map(
          (r) =>
            `<div class="tt-row"><span class="tt-key"><span class="tt-dot" style="background:${escapeHtml(r.color)}"></span>${escapeHtml(r.label)}</span><span class="tt-val tabular">${escapeHtml(r.value)}</span></div>`
        )
        .join("");
      this.tooltipEl.innerHTML = `<div class="tt-title tabular">${escapeHtml(title)}</div>${rowsHtml}`;
      this.tooltipEl.hidden = false;

      const ttW = this.tooltipEl.offsetWidth || 168;
      const ttH = this.tooltipEl.offsetHeight || 72;
      let left = anchorX + 14;
      if (left + ttW > this.width - 8) left = anchorX - ttW - 14;
      left = Math.max(8, Math.min(this.width - ttW - 8, left));
      let top = Math.max(8, Math.min(this.height - ttH - 8, anchorY - ttH / 2));
      this.tooltipEl.style.left = left + "px";
      this.tooltipEl.style.top = top + "px";
    }

    _setLegend(items) {
      if (!this.legendEl) return;
      this.legendEl.innerHTML = items
        .map(
          (it) =>
            `<span class="legend-item"><span class="legend-swatch${it.dashed ? " dashed" : ""}" style="${
              it.dashed ? `border-color:${escapeHtml(it.color)}` : `background:${escapeHtml(it.color)}`
            }"></span><span>${escapeHtml(it.label)}</span></span>`
        )
        .join("");
    }

    _setEmpty(show, text, btnText) {
      if (!this.emptyCtaEl) return;
      this.emptyCtaEl.hidden = !show;
      if (show) {
        if (this.emptyTextEl) this.emptyTextEl.textContent = text || "暂无可用图表数据";
        if (this.emptyBtnEl) {
          this.emptyBtnEl.hidden = !btnText;
          if (btnText) this.emptyBtnEl.textContent = btnText;
        }
      }
    }

    render() {
      const ctx = this.ctx;
      if (!ctx || this.width <= 0 || this.height <= 0) return;

      const tokens = readTokens();
      ctx.save();
      ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      ctx.clearRect(0, 0, this.width, this.height);

      // Clean subtle backdrop
      ctx.fillStyle = tokens.cardBg;
      ctx.fillRect(0, 0, this.width, this.height);

      this.geometry = null;
      const item = this.state.item;
      if (!item) {
        this._hideTooltip();
        this._setLegend([]);
        this._setEmpty(true, "请先选择一件饰品", "");
        ctx.restore();
        return;
      }

      if (this.state.tab === "forecast") {
        this._renderForecast(ctx, tokens, item);
      } else if (this.state.tab === "rent") {
        this._renderRent(ctx, tokens, item);
      } else {
        this._renderPosition(ctx, tokens, item);
      }
      ctx.restore();
    }

    _drawAxes(ctx, tokens, plot, minVal, maxVal, xLabels, yFormatter) {
      const ticks = 4;
      ctx.font = `500 10.5px ${tokens.fontMono}`;
      ctx.textBaseline = "middle";
      ctx.textAlign = "right";

      for (let i = 0; i <= ticks; i++) {
        const ratio = i / ticks;
        const y = plot.top + plot.height * (1 - ratio);
        const val = minVal + (maxVal - minVal) * ratio;

        ctx.beginPath();
        ctx.setLineDash(i === 0 ? [] : [3, 4]);
        ctx.strokeStyle = i === 0 ? tokens.border : tokens.gridLine;
        ctx.lineWidth = 1;
        ctx.moveTo(plot.left, y);
        ctx.lineTo(plot.right, y);
        ctx.stroke();

        ctx.setLineDash([]);
        ctx.fillStyle = tokens.inkMuted;
        ctx.fillText(yFormatter ? yFormatter(val) : fmtCny(val), plot.left - 7, y);
      }

      // X labels
      if (xLabels && xLabels.length) {
        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        ctx.fillStyle = tokens.inkMuted;
        const step = Math.max(1, Math.ceil((xLabels.length - 1) / 4));
        const used = [];
        for (let i = 0; i < xLabels.length; i++) {
          const isEdge = i === 0 || i === xLabels.length - 1;
          if (!isEdge && i % step !== 0) continue;
          const x =
            xLabels.length <= 1
              ? plot.left + plot.width / 2
              : plot.left + (i / (xLabels.length - 1)) * plot.width;
          if (!isEdge && used.some((ux) => Math.abs(ux - x) < 46)) continue;
          if (i === 0) ctx.textAlign = "left";
          else if (i === xLabels.length - 1) ctx.textAlign = "right";
          else ctx.textAlign = "center";
          ctx.fillText(xLabels[i], x, plot.bottom + 8);
          used.push(x);
        }
      }
    }

    _drawRefLines(ctx, tokens, plot, yOf, refLines) {
      // Collision-avoidance solver so right-side tag pills never overlap
      const placed = refLines
        .filter((r) => isFiniteNum(r.value))
        .map((r) => ({
          ...r,
          rawY: yOf(r.value),
          tagY: yOf(r.value),
        }))
        .filter((r) => r.rawY >= plot.top - 10 && r.rawY <= plot.bottom + 10)
        .sort((a, b) => a.rawY - b.rawY);

      const minGap = 16;
      for (let i = 1; i < placed.length; i++) {
        if (placed[i].tagY - placed[i - 1].tagY < minGap) {
          placed[i].tagY = placed[i - 1].tagY + minGap;
        }
      }
      // Push back up if bottom overflowed
      for (let i = placed.length - 1; i >= 0; i--) {
        if (placed[i].tagY > plot.bottom - 7) {
          placed[i].tagY = plot.bottom - 7;
        }
        if (i > 0 && placed[i].tagY - placed[i - 1].tagY < minGap) {
          placed[i - 1].tagY = placed[i].tagY - minGap;
        }
      }
      // Clamp top
      for (let i = 0; i < placed.length; i++) {
        if (placed[i].tagY < plot.top + 8) {
          placed[i].tagY = plot.top + 8;
        }
      }

      ctx.font = `600 10px ${tokens.fontSans}`;
      for (const line of placed) {
        ctx.save();
        ctx.beginPath();
        ctx.setLineDash(line.dash || [5, 4]);
        ctx.strokeStyle = line.color;
        ctx.lineWidth = line.width || 1.3;
        ctx.globalAlpha = 0.88;
        ctx.moveTo(plot.left, line.rawY);
        ctx.lineTo(plot.right, line.rawY);
        ctx.stroke();
        ctx.restore();

        const label = `${line.label} ${fmtCny(line.value)}`;
        const tw = ctx.measureText(label).width;
        const padX = 5;
        const boxW = tw + padX * 2;
        const boxH = 15;
        const bx = plot.right + 6;
        const by = line.tagY - boxH / 2;

        ctx.save();
        ctx.fillStyle = hexToRgba(line.color, tokens.isLight ? 0.13 : 0.2);
        ctx.strokeStyle = hexToRgba(line.color, 0.55);
        ctx.lineWidth = 1;
        this._roundRect(ctx, bx, by, boxW, boxH, 4);
        ctx.fill();
        ctx.stroke();

        ctx.fillStyle = line.color;
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        ctx.fillText(label, bx + padX, line.tagY + 0.5);
        ctx.restore();
      }
    }

    _roundRect(ctx, x, y, w, h, r) {
      ctx.beginPath();
      ctx.moveTo(x + r, y);
      ctx.lineTo(x + w - r, y);
      ctx.quadraticCurveTo(x + w, y, x + w, y + r);
      ctx.lineTo(x + w, y + h - r);
      ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
      ctx.lineTo(x + r, y + h);
      ctx.quadraticCurveTo(x, y + h, x, y + h - r);
      ctx.lineTo(x, y + r);
      ctx.quadraticCurveTo(x, y, x + r, y);
      ctx.closePath();
    }

    _renderForecast(ctx, tokens, item) {
      const fc = item.forecast;
      const snap = item.snapshot;
      if (!fc || !Array.isArray(fc.daily_floor) || fc.daily_floor.length === 0) {
        this._hideTooltip();
        this._setLegend([]);
        this._setEmpty(true, "暂无底价预测序列，点击深度刷新获取", "");
        return;
      }
      this._setEmpty(false);

      const h = Math.max(1, Math.min(this.state.horizonDays || 90, fc.daily_floor.length));
      const fDates = (fc.daily_dates || []).slice(0, h);
      const fFloor = fc.daily_floor.slice(0, h);
      const fMedian = (fc.daily_median || []).slice(0, h);
      const fUpper = (fc.daily_upper || []).slice(0, h);

      // Include recent history (up to 30 pts) to give crisp visual continuity into today
      let hist = [];
      if (snap && Array.isArray(snap.history) && snap.history.length >= 2) {
        hist = snap.history
          .filter((p) => p && isFiniteNum(p.price) && p.price > 0)
          .slice(-30);
      }

      const histCount = hist.length;
      const labels = [];
      const seriesHist = [];
      const seriesFloor = [];
      const seriesMedian = [];
      const seriesUpper = [];

      hist.forEach((p) => {
        labels.push(fmtDateShort(p.timestamp));
        seriesHist.push(p.price);
        seriesFloor.push(null);
        seriesMedian.push(null);
        seriesUpper.push(null);
      });

      const anchorPrice = isFiniteNum(fc.current_price) && fc.current_price > 0
        ? fc.current_price
        : (snap && isFiniteNum(snap.sell_min_price) ? snap.sell_min_price : fMedian[0]);

      // Today divider index is histCount - 1 (connect history end to forecast start)
      if (histCount > 0) {
        seriesFloor[histCount - 1] = anchorPrice;
        seriesMedian[histCount - 1] = anchorPrice;
        seriesUpper[histCount - 1] = anchorPrice;
      }

      for (let i = 0; i < h; i++) {
        labels.push(fmtDateShort(fDates[i]) || `D+${i + 1}`);
        seriesHist.push(null);
        seriesFloor.push(fFloor[i]);
        seriesMedian.push(fMedian[i] != null ? fMedian[i] : fFloor[i]);
        seriesUpper.push(fUpper[i] != null ? fUpper[i] : fMedian[i]);
      }

      const totalPts = labels.length;
      const allVals = [
        ...seriesHist,
        ...seriesFloor,
        ...seriesMedian,
        ...seriesUpper,
        fc.support_level,
      ].filter(isFiniteNum);
      const { min, max } = niceBounds(allVals, 0.11);

      const hasSupport = isFiniteNum(fc.support_level) && fc.support_level > 0;
      let rightPad = 16;
      if (hasSupport) {
        ctx.font = `600 10px ${tokens.fontSans}`;
        rightPad = Math.max(92, Math.ceil(ctx.measureText(`支撑 ${fmtCny(fc.support_level)}`).width) + 22);
      }
      const plot = {
        left: 60,
        right: this.width - rightPad,
        top: 16,
        bottom: this.height - 28,
      };
      plot.width = Math.max(80, plot.right - plot.left);
      plot.height = Math.max(80, plot.bottom - plot.top);

      const xOf = (i) => (totalPts <= 1 ? plot.left : plot.left + (i / (totalPts - 1)) * plot.width);
      const yOf = (v) => plot.top + ((max - v) / Math.max(1e-6, max - min)) * plot.height;

      this._drawAxes(ctx, tokens, plot, min, max, labels, fmtCny);

      // Forecast fan band (floor -> upper)
      const fStart = histCount > 0 ? histCount - 1 : 0;
      if (totalPts - fStart >= 2) {
        const fanGrad = ctx.createLinearGradient(0, plot.top, 0, plot.bottom);
        fanGrad.addColorStop(0, hexToRgba(tokens.accentSolid, tokens.isLight ? 0.16 : 0.22));
        fanGrad.addColorStop(1, hexToRgba(tokens.coral, tokens.isLight ? 0.08 : 0.12));

        ctx.beginPath();
        let started = false;
        for (let i = fStart; i < totalPts; i++) {
          const v = seriesUpper[i];
          if (!isFiniteNum(v)) continue;
          if (!started) { ctx.moveTo(xOf(i), yOf(v)); started = true; }
          else ctx.lineTo(xOf(i), yOf(v));
        }
        for (let i = totalPts - 1; i >= fStart; i--) {
          const v = seriesFloor[i];
          if (!isFiniteNum(v)) continue;
          ctx.lineTo(xOf(i), yOf(v));
        }
        ctx.closePath();
        ctx.fillStyle = fanGrad;
        ctx.fill();
      }

      // Today divider
      if (histCount > 0) {
        const tx = xOf(histCount - 1);
        ctx.save();
        ctx.setLineDash([3, 3]);
        ctx.strokeStyle = hexToRgba(tokens.inkMuted, 0.55);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(tx, plot.top);
        ctx.lineTo(tx, plot.bottom);
        ctx.stroke();
        ctx.fillStyle = tokens.inkMuted;
        ctx.font = `600 9.5px ${tokens.fontSans}`;
        ctx.textAlign = "center";
        ctx.fillText("今日", tx, plot.top - 5);
        ctx.restore();
      }

      // Support reference line
      if (hasSupport) {
        this._drawRefLines(ctx, tokens, plot, yOf, [
          { label: "支撑", value: fc.support_level, color: tokens.emerald, dash: [4, 4] },
        ]);
      }

      // Draw history line
      if (histCount > 1) {
        this._strokeSeries(ctx, seriesHist, xOf, yOf, tokens.inkSecondary, 1.8, []);
      }

      // Draw upper dashed line
      this._strokeSeries(ctx, seriesUpper, xOf, yOf, hexToRgba(tokens.violet, 0.8), 1.25, [4, 3]);
      // Draw median curve
      this._strokeSeries(ctx, seriesMedian, xOf, yOf, tokens.accent, 2.2, [], !tokens.isLight);
      // Draw floor curve
      this._strokeSeries(ctx, seriesFloor, xOf, yOf, tokens.coral, 2.1, []);

      // Anchor dot
      if (isFiniteNum(anchorPrice)) {
        const ax = xOf(fStart);
        const ay = yOf(anchorPrice);
        ctx.beginPath();
        ctx.arc(ax, ay, 4, 0, Math.PI * 2);
        ctx.fillStyle = tokens.cardBg;
        ctx.fill();
        ctx.lineWidth = 2.2;
        ctx.strokeStyle = tokens.accent;
        ctx.stroke();
      }

      // Hover crosshair + tooltip
      this.geometry = { plotLeft: plot.left, plotRight: plot.right, pointsCount: totalPts };
      const hi = this.state.hoverIndex;
      if (hi !== null && hi >= 0 && hi < totalPts) {
        const hx = xOf(hi);
        ctx.save();
        ctx.strokeStyle = hexToRgba(tokens.accent, 0.5);
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(hx, plot.top);
        ctx.lineTo(hx, plot.bottom);
        ctx.stroke();
        ctx.restore();

        const rows = [];
        let anchorY = plot.top + plot.height * 0.4;
        if (isFiniteNum(seriesHist[hi])) {
          rows.push({ color: tokens.inkSecondary, label: "历史价格", value: fmtCny(seriesHist[hi]) });
          this._dot(ctx, hx, yOf(seriesHist[hi]), tokens.inkSecondary, tokens.cardBg);
          anchorY = yOf(seriesHist[hi]);
        }
        if (isFiniteNum(seriesUpper[hi])) {
          rows.push({ color: tokens.violet, label: "预估上沿", value: fmtCny(seriesUpper[hi]) });
          this._dot(ctx, hx, yOf(seriesUpper[hi]), tokens.violet, tokens.cardBg);
        }
        if (isFiniteNum(seriesMedian[hi])) {
          const med = seriesMedian[hi];
          const pct = anchorPrice > 0 ? ((med - anchorPrice) / anchorPrice) * 100 : 0;
          rows.push({ color: tokens.accent, label: "预估中位", value: `${fmtCny(med)} (${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%)` });
          this._dot(ctx, hx, yOf(med), tokens.accent, tokens.cardBg);
          anchorY = yOf(med);
        }
        if (isFiniteNum(seriesFloor[hi])) {
          const fl = seriesFloor[hi];
          const pct = anchorPrice > 0 ? ((fl - anchorPrice) / anchorPrice) * 100 : 0;
          rows.push({ color: tokens.coral, label: "预估底价", value: `${fmtCny(fl)} (${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%)` });
          this._dot(ctx, hx, yOf(fl), tokens.coral, tokens.cardBg);
        }
        this._showTooltip(hx, anchorY, labels[hi] || `第 ${hi + 1} 点`, rows);
      } else {
        this._hideTooltip();
      }

      this._setLegend([
        ...(histCount > 1 ? [{ color: tokens.inkSecondary, label: "历史走势" }] : []),
        { color: tokens.violet, label: "预估上沿", dashed: true },
        { color: tokens.accent, label: "预估中位" },
        { color: tokens.coral, label: `${h}天预估底价` },
        ...(hasSupport ? [{ color: tokens.emerald, label: "关键支撑位", dashed: true }] : []),
      ]);
    }

    _renderRent(ctx, tokens, item) {
      const ra = resolveRentAnalysis(item, this.state.horizonDays || 90);
      if (!ra || !Array.isArray(ra.daily_cum_rent) || ra.daily_cum_rent.length === 0) {
        this._hideTooltip();
        this._setLegend([]);
        this._setEmpty(true, "尚未录入或抓取租金报价", "立即录入/抓取租金");
        return;
      }
      this._setEmpty(false);

      const h = Math.max(1, ra.daily_cum_rent.length);
      const rentCurve = ra.daily_cum_rent.slice(0, h);
      const buyFloorCurve = (ra.daily_buy_downside_cost || []).slice(0, h);
      const buyMedCurve = (ra.daily_buy_median_cost || []).slice(0, h);
      const labels = Array.from({ length: h }, (_, i) => `D${i + 1}`);

      const allVals = [...rentCurve, ...buyFloorCurve, ...buyMedCurve, 0].filter(isFiniteNum);
      const { min, max } = niceBounds(allVals, 0.14);

      const plot = {
        left: 56,
        right: this.width - 18,
        top: 18,
        bottom: this.height - 28,
      };
      plot.width = Math.max(80, plot.right - plot.left);
      plot.height = Math.max(80, plot.bottom - plot.top);

      const xOf = (i) => (h <= 1 ? plot.left : plot.left + (i / (h - 1)) * plot.width);
      const yOf = (v) => plot.top + ((max - v) / Math.max(1e-6, max - min)) * plot.height;

      this._drawAxes(ctx, tokens, plot, min, max, labels, fmtCny);

      // Zero line if negative values exist (e.g. buying could profit in median case)
      if (min < 0 && max > 0) {
        const y0 = yOf(0);
        ctx.save();
        ctx.strokeStyle = hexToRgba(tokens.inkMuted, 0.45);
        ctx.setLineDash([2, 3]);
        ctx.beginPath();
        ctx.moveTo(plot.left, y0);
        ctx.lineTo(plot.right, y0);
        ctx.stroke();
        ctx.restore();
      }

      // Soft gradient under cumulative rent
      const areaGrad = ctx.createLinearGradient(0, plot.top, 0, plot.bottom);
      areaGrad.addColorStop(0, hexToRgba(tokens.emerald, tokens.isLight ? 0.18 : 0.24));
      areaGrad.addColorStop(1, hexToRgba(tokens.emerald, 0.01));
      ctx.beginPath();
      rentCurve.forEach((v, i) => {
        if (i === 0) ctx.moveTo(xOf(i), yOf(v));
        else ctx.lineTo(xOf(i), yOf(v));
      });
      ctx.lineTo(xOf(h - 1), yOf(Math.max(min, 0)));
      ctx.lineTo(xOf(0), yOf(Math.max(min, 0)));
      ctx.closePath();
      ctx.fillStyle = areaGrad;
      ctx.fill();

      this._strokeSeries(ctx, buyFloorCurve, xOf, yOf, tokens.coral, 2.0, [5, 3]);
      this._strokeSeries(ctx, buyMedCurve, xOf, yOf, tokens.accent, 2.0, []);
      this._strokeSeries(ctx, rentCurve, xOf, yOf, tokens.emerald, 2.3, [], !tokens.isLight);

      // Detect crossover day where cumulative rent intersects buy downside cost
      let crossIdx = null;
      for (let i = 1; i < Math.min(rentCurve.length, buyFloorCurve.length); i++) {
        const prevDiff = rentCurve[i - 1] - buyFloorCurve[i - 1];
        const currDiff = rentCurve[i] - buyFloorCurve[i];
        if ((prevDiff <= 0 && currDiff >= 0) || (prevDiff >= 0 && currDiff <= 0)) {
          crossIdx = i;
          break;
        }
      }
      if (crossIdx !== null) {
        const cx = xOf(crossIdx);
        const cy = yOf(rentCurve[crossIdx]);
        this._dot(ctx, cx, cy, tokens.amber, tokens.cardBg, 5);
        const tag = `第${crossIdx + 1}天交叉`;
        ctx.font = `600 10px ${tokens.fontSans}`;
        const tw = ctx.measureText(tag).width + 10;
        const bx = Math.max(plot.left + 4, Math.min(plot.right - tw - 4, cx - tw / 2));
        const by = Math.max(plot.top + 3, cy - 23);
        ctx.fillStyle = hexToRgba(tokens.amber, tokens.isLight ? 0.16 : 0.22);
        ctx.strokeStyle = hexToRgba(tokens.amber, 0.7);
        this._roundRect(ctx, bx, by, tw, 16, 4);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = tokens.amber;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(tag, bx + tw / 2, by + 8.5);
      }

      // Hover crosshair + tooltip
      this.geometry = { plotLeft: plot.left, plotRight: plot.right, pointsCount: h };
      const hi = this.state.hoverIndex;
      if (hi !== null && hi >= 0 && hi < h) {
        const hx = xOf(hi);
        ctx.save();
        ctx.strokeStyle = hexToRgba(tokens.emerald, 0.5);
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(hx, plot.top);
        ctx.lineTo(hx, plot.bottom);
        ctx.stroke();
        ctx.restore();

        const rVal = rentCurve[hi];
        const fVal = buyFloorCurve[hi];
        const mVal = buyMedCurve[hi];
        const rows = [
          { color: tokens.emerald, label: "累计租赁成本", value: fmtCny(rVal) },
        ];
        if (isFiniteNum(fVal)) {
          rows.push({ color: tokens.coral, label: "买入底价亏损+费", value: fmtCny(fVal) });
          this._dot(ctx, hx, yOf(fVal), tokens.coral, tokens.cardBg);
        }
        if (isFiniteNum(mVal)) {
          rows.push({ color: tokens.accent, label: "买入中位净成本", value: fmtCny(mVal) });
          this._dot(ctx, hx, yOf(mVal), tokens.accent, tokens.cardBg);
        }
        if (isFiniteNum(fVal)) {
          const save = fVal - rVal;
          rows.push({
            color: save >= 0 ? tokens.emerald : tokens.coral,
            label: save >= 0 ? "租赁较底价省" : "购买较租赁省",
            value: fmtCny(Math.abs(save)),
          });
        }
        this._dot(ctx, hx, yOf(rVal), tokens.emerald, tokens.cardBg);
        this._showTooltip(hx, yOf(rVal), `持有第 ${hi + 1} 天 (${ra.recommendation || ""})`, rows);
      } else {
        this._hideTooltip();
      }

      this._setLegend([
        { color: tokens.emerald, label: "累计租赁成本" },
        { color: tokens.coral, label: "买入底价亏损+手续费", dashed: true },
        { color: tokens.accent, label: "买入中位预期净成本" },
      ]);
    }

    _renderPosition(ctx, tokens, item) {
      const pa = item.position_analysis;
      if (!pa || !item.position) {
        this._hideTooltip();
        this._setLegend([]);
        this._setEmpty(true, "当前饰品尚未录入持仓", "录入持仓成本");
        return;
      }
      this._setEmpty(false);

      let dates = Array.isArray(pa.history_dates) ? pa.history_dates.slice() : [];
      let prices = Array.isArray(pa.history_prices) ? pa.history_prices.slice() : [];
      const curSell = isFiniteNum(pa.current_sell_min) ? pa.current_sell_min : (item.snapshot ? item.snapshot.sell_min_price : pa.buy_price);
      if (prices.length === 0) {
        dates = ["购入", "当前"];
        prices = [pa.buy_price, curSell];
      } else if (prices.length === 1) {
        dates = ["购入", dates[0] || "当前"];
        prices = [pa.buy_price, prices[0]];
      }

      const labels = dates.map((d) => fmtDateShort(d) || String(d));
      const n = prices.length;

      const refs = [
        { label: "买入", value: pa.buy_price, color: tokens.inkSecondary, dash: [4, 3] },
        { label: "BUFF回本", value: pa.buff_breakeven_price, color: tokens.amber, dash: [5, 3] },
        { label: "RMB回本", value: pa.rmb_breakeven_price, color: tokens.accent, dash: [5, 3] },
        { label: "止损线", value: pa.stop_loss_price, color: tokens.coral, dash: [6, 3], width: 1.7 },
        { label: "支撑", value: pa.support_price, color: tokens.emerald, dash: [2, 3] },
      ];

      const allVals = [...prices, curSell, ...refs.map((r) => r.value)].filter(isFiniteNum);
      const { min, max } = niceBounds(allVals, 0.14);

      ctx.font = `600 10px ${tokens.fontSans}`;
      const maxTagW = refs.reduce((mx, r) => {
        if (!isFiniteNum(r.value)) return mx;
        return Math.max(mx, ctx.measureText(`${r.label} ${fmtCny(r.value)}`).width);
      }, 64);
      const plot = {
        left: 60,
        right: this.width - Math.max(106, Math.ceil(maxTagW) + 22),
        top: 16,
        bottom: this.height - 28,
      };
      plot.width = Math.max(80, plot.right - plot.left);
      plot.height = Math.max(80, plot.bottom - plot.top);

      const xOf = (i) => (n <= 1 ? plot.left : plot.left + (i / (n - 1)) * plot.width);
      const yOf = (v) => plot.top + ((max - v) / Math.max(1e-6, max - min)) * plot.height;

      this._drawAxes(ctx, tokens, plot, min, max, labels, fmtCny);

      // Area under price history
      const profitable = pa.unrealized_pnl_cny >= 0;
      const lineColor = profitable ? tokens.emerald : tokens.coral;
      const areaGrad = ctx.createLinearGradient(0, plot.top, 0, plot.bottom);
      areaGrad.addColorStop(0, hexToRgba(lineColor, tokens.isLight ? 0.18 : 0.22));
      areaGrad.addColorStop(1, hexToRgba(lineColor, 0.01));
      ctx.beginPath();
      prices.forEach((v, i) => {
        if (i === 0) ctx.moveTo(xOf(i), yOf(v));
        else ctx.lineTo(xOf(i), yOf(v));
      });
      ctx.lineTo(xOf(n - 1), plot.bottom);
      ctx.lineTo(xOf(0), plot.bottom);
      ctx.closePath();
      ctx.fillStyle = areaGrad;
      ctx.fill();

      // Reference lines with non-overlapping right-side pill tags
      this._drawRefLines(ctx, tokens, plot, yOf, refs);

      // Price series line
      this._strokeSeries(ctx, prices, xOf, yOf, lineColor, 2.25, [], !tokens.isLight);

      // Glowing live marker at rightmost point
      const lx = xOf(n - 1);
      const ly = yOf(prices[n - 1]);
      ctx.beginPath();
      ctx.arc(lx, ly, 7.5, 0, Math.PI * 2);
      ctx.fillStyle = hexToRgba(lineColor, 0.24);
      ctx.fill();
      this._dot(ctx, lx, ly, lineColor, tokens.cardBg, 4.2);

      // Hover crosshair + tooltip
      this.geometry = { plotLeft: plot.left, plotRight: plot.right, pointsCount: n };
      const hi = this.state.hoverIndex;
      if (hi !== null && hi >= 0 && hi < n) {
        const hx = xOf(hi);
        const hv = prices[hi];
        ctx.save();
        ctx.strokeStyle = hexToRgba(lineColor, 0.5);
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(hx, plot.top);
        ctx.lineTo(hx, plot.bottom);
        ctx.stroke();
        ctx.restore();

        const diffBuy = pa.buy_price > 0 ? ((hv - pa.buy_price) / pa.buy_price) * 100 : 0;
        const diffRmb = pa.rmb_breakeven_price > 0 ? ((hv - pa.rmb_breakeven_price) / pa.rmb_breakeven_price) * 100 : 0;
        const diffStop = pa.stop_loss_price > 0 ? ((hv - pa.stop_loss_price) / pa.stop_loss_price) * 100 : 0;
        this._dot(ctx, hx, yOf(hv), lineColor, tokens.cardBg, 4.5);
        this._showTooltip(hx, yOf(hv), labels[hi] || `点 ${hi + 1}`, [
          { color: lineColor, label: "价格", value: fmtCny(hv) },
          { color: tokens.inkSecondary, label: "较买入价", value: `${diffBuy >= 0 ? "+" : ""}${diffBuy.toFixed(2)}%` },
          { color: tokens.accent, label: "距RMB回本", value: `${diffRmb >= 0 ? "+" : ""}${diffRmb.toFixed(2)}%` },
          { color: tokens.coral, label: "距止损线", value: `${diffStop >= 0 ? "+" : ""}${diffStop.toFixed(2)}%` },
        ]);
      } else {
        this._hideTooltip();
      }

      this._setLegend([
        { color: lineColor, label: "持仓走势" },
        { color: tokens.inkSecondary, label: "买入单价", dashed: true },
        { color: tokens.amber, label: "BUFF回本", dashed: true },
        { color: tokens.accent, label: "RMB回本", dashed: true },
        { color: tokens.coral, label: "止损线", dashed: true },
        { color: tokens.emerald, label: "支撑位", dashed: true },
      ]);
    }

    _strokeSeries(ctx, vals, xOf, yOf, color, lineWidth, dash, glow) {
      ctx.save();
      ctx.beginPath();
      ctx.strokeStyle = color;
      ctx.lineWidth = lineWidth;
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      ctx.setLineDash(dash || []);
      if (glow) {
        ctx.shadowColor = color;
        ctx.shadowBlur = 7;
      }
      let started = false;
      for (let i = 0; i < vals.length; i++) {
        const v = vals[i];
        if (!isFiniteNum(v)) { started = false; continue; }
        if (!started) {
          ctx.moveTo(xOf(i), yOf(v));
          started = true;
        } else {
          ctx.lineTo(xOf(i), yOf(v));
        }
      }
      ctx.stroke();
      ctx.restore();
    }

    _dot(ctx, x, y, color, ringBg, radius) {
      const r = radius || 3.8;
      ctx.save();
      ctx.beginPath();
      ctx.arc(x, y, r, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
      ctx.lineWidth = 1.8;
      ctx.strokeStyle = ringBg;
      ctx.stroke();
      ctx.restore();
    }
  }

  global.BuffChartRenderer = BuffChartRenderer;
})(window);
