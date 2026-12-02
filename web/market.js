/* 美國景氣循環儀表板：技術面分頁（台股、美股大盤 K 線與規則判定）
   資料：site/market-data.js（window.MARKET），第一次打開分頁時才載入；載入失敗只影響本分頁。 */
(function () {
  "use strict";
  const $ = (s, el) => (el || document).querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* 無痕模式等 */ } },
  };
  const num = (v, d = 2) => (v == null ? "—" : (+v).toLocaleString("zh-TW", { minimumFractionDigits: d, maximumFractionDigits: d }));
  const SIG = {
    bull: ["偏多", "▲", "sig-bull"], bear: ["偏空", "▼", "sig-bear"], weak: ["轉弱", "◢", "sig-weak"],
    neutral: ["中性", "—", "sig-neutral"], na: ["不適用", "·", "sig-na"], missing: ["資料缺漏", "?", "sig-na"],
  };
  const RANGES = [["3 個月", 3], ["6 個月", 6], ["1 年", 12], ["全部", 0]];
  const MAS = [["5", "--s1", false], ["10", "--s2", false], ["20", "--s3", false], ["60", "--s4", false], ["120", "--muted", true], ["240", "--ink-2", true]];

  // ── 總覽「資料狀態」：加上大盤 K 線來源（資料在 data.js，不必等技術面資料載入）──
  const D = window.DASHBOARD;
  if (D && D.market_status && D.market_status.length && $("#health")) {
    const rows = D.market_status.map((s) =>
      `<span class="badge ${s.failed || s.missing ? "fail" : "ok"}">${s.failed || s.missing ? "✕" : "✓"} ${esc(s.name)}</span>`).join(" ");
    const srcs = [...new Set(D.market_status.map((s) => s.source + (s.unofficial ? "（非官方介面）" : "")))].join("、");
    const last = D.market_status.filter((s) => s.last_success).map((s) => s.last_success).sort().pop();
    $("#health").insertAdjacentHTML("beforeend",
      `<div class="health-row"><span>大盤 K 線（技術面）</span><span>${rows}</span></div>` +
      `<div class="health-row"><span>K 線來源</span><span class="small">${esc(srcs)}${last ? `｜最後更新 ${esc(last)}` : ""}</span></div>`);
  }

  const root = $("#market-root");
  const panel = $("#market");
  if (!root || !panel) return;
  let loaded = false, M = null, st = { market: store.get("mkMarket") || "tw", sym: {}, range: 6, ma: { 120: false, 240: false } };

  function load() {
    if (loaded) return;
    loaded = true;
    const src = ($("#market-data-src") || {}).dataset?.src || "market-data.js";
    const s = document.createElement("script");
    s.src = src;
    s.onload = () => { M = window.MARKET; render(); };
    s.onerror = () => { root.innerHTML = `<div class="card"><h2>資料缺漏</h2><p class="muted">技術面資料檔載入失敗，其他分頁不受影響。請稍後重新整理。</p></div>`; };
    document.body.appendChild(s);
  }

  // 分頁切換：打開「技術面」時才載入資料與畫圖
  document.querySelectorAll('.tabs button[data-tab="market"]').forEach((b) => b.addEventListener("click", () => setTimeout(onShow, 0)));
  function onShow() { if (!panel.hidden) { load(); if (M) { drawChart(); drawCross(); } } }
  onShow();

  function sigBadge(sig) {
    const [t, i, c] = SIG[sig] || SIG.na;
    return `<span class="sig-badge ${c}"><span aria-hidden="true">${i}</span>${t}</span>`;
  }

  function fmtVal(v) {
    if (v == null) return "—";
    if (Array.isArray(v)) return v.map((x) => (Array.isArray(x) ? x.map(fmtVal).join(" ") : fmtVal(x))).join("；");
    if (typeof v === "number") return Math.abs(v) >= 1000 ? num(v, 2) : (+v).toLocaleString("zh-TW", { maximumFractionDigits: 2 });
    if (v === true) return "是"; if (v === false) return "否";
    return esc(v);
  }

  function render() {
    if (!M || M.error) {
      root.innerHTML = `<div class="card"><h2>資料缺漏</h2><p class="muted">${esc(M ? M.error : "技術面資料尚未產生")}</p></div>`;
      return;
    }
    if (!M.markets.find((m) => m.key === st.market)) st.market = M.markets[0].key;
    const mk = M.markets.find((m) => m.key === st.market);
    const head = `<div class="mk-head">
      <div class="seg" data-role="market">${M.markets.map((m) => `<button aria-pressed="${m.key === st.market}" data-k="${esc(m.key)}">${esc(m.name)}</button>`).join("")}</div>
      <span class="small muted">資料更新：${esc(M.generated)}（台灣時間）</span></div>`;
    const intro = mk.key === "tw"
      ? `<p class="small muted">規則出處市場（台股分析師），全部規則都顯示；加權指數附回測結果作為對照。定義見 <a href="https://github.com/Janine1217/us-business-cycle-tracker/blob/main/docs/%E6%8A%80%E8%A1%93%E9%9D%A2%E8%A6%8F%E6%A0%BC%E6%B1%BA%E7%AD%96.md" target="_blank" rel="noopener">決策紀錄</a>。</p>`
      : `<p class="small muted">通用規則源自台股，每個美股指數只顯示自己回測有效的訊號（三段期間中至少兩段優於基準）；規則 1 進場不看量。回測：<a href="https://github.com/Janine1217/us-business-cycle-tracker/blob/main/docs/%E6%8A%80%E8%A1%93%E9%9D%A2%E5%9B%9E%E6%B8%AC.md" target="_blank" rel="noopener">技術面回測報告</a>${M.backtest_generated ? `（${esc(M.backtest_generated)}）` : ""}。</p>`;
    // 總表
    const KEYS = ["R1", "R2", "L2", "L3", "L4"];
    const NAMES = { R1: "一條線", R2: "缺口", L2: "5/10/20MA", L3: "季線", L4: "20 週線" };
    const table = `<div class="tbl-wrap"><table class="tbl mk-tbl"><thead><tr><th>標的</th><th class="num">收盤</th><th class="num">漲跌</th>${KEYS.map((k) => `<th>${NAMES[k]}</th>`).join("")}</tr></thead><tbody>` +
      mk.symbols.map((s) => {
        if (s.error) return `<tr data-k="${esc(s.key)}"><td>${esc(s.name)}</td><td colspan="${2 + KEYS.length}" class="fail">${esc(s.error)}</td></tr>`;
        const cells = KEYS.map((k) => {
          const r = s.rules.find((x) => x.id === k);
          if (!r) return `<td class="muted small">回測無效</td>`;
          if (r.hidden_state) return `<td class="muted small">—</td>`;
          return `<td>${sigBadge(r.signal)}</td>`;
        }).join("");
        const dir = s.chg > 0 ? "k-up" : s.chg < 0 ? "k-down" : "";
        return `<tr data-k="${esc(s.key)}" class="${s.key === curSym(mk).key ? "on" : ""}"><td><button class="link-btn">${esc(s.name)}</button></td>` +
          `<td class="num">${num(s.close)}</td><td class="num ${dir}">${s.chg >= 0 ? "+" : ""}${num(s.chg)}（${s.chg_pct >= 0 ? "+" : ""}${num(s.chg_pct)}%）</td>${cells}</tr>`;
      }).join("") + `</tbody></table></div>`;
    root.innerHTML = head + `<div class="card">${intro}${table}<p class="small muted">點標的名稱看 K 線與每條規則的數值。紅色為上漲／偏多、綠色為下跌／偏空（台股慣例）。</p></div>` +
      (mk.key === "tw" ? crossHtml(mk) : "") +
      `<div id="mk-detail"></div>` + (mk.key === "us" ? monday() : "") +
      `<p class="disclaimer-inline">技術面判讀整理自台股分析師影片的規則，屬分析參考；僅供參考，非投資建議。</p>`;
    renderDetail();
    drawCross();
  }

  // ── 台股：跨市場與籌碼 ─────────────────────────────
  function crossHtml(mk) {
    const X = mk.cross;
    if (!X) return "";
    if (X.error) return `<div class="card"><h2>跨市場與籌碼指標</h2><p class="fail">資料缺漏：${esc(X.error)}</p></div>`;
    const cs = mk.cross_status || {};
    const stLine = [["USDTWD", "新台幣匯率（Yahoo，非官方介面）"], ["MARGIN", "融資維持率（證交所、櫃買中心）"], ["BREADTH", "上市漲跌家數（證交所）"]]
      .map(([k, n]) => { const s = cs[k] || {}; return `${esc(n)}：${s.failed ? `<span class="fail">✕ 更新失敗，資料停在 ${esc(s.last_obs_date || "—")}</span>` : `最後成功更新 ${esc(s.last_success || "—")}`}${s.note ? `（${esc(s.note)}）` : ""}`; }).join("<br>");
    const ch = X.charts || {};
    const tabs = [["margin", "融資維持率"], ["fx", "美元兌新台幣"]].filter(([k]) => ch[k]);
    return `<div class="card"><h2>跨市場與籌碼指標</h2>
      <p class="small muted">規格 1.3 跨市場連動與大盤籌碼指標。費半、NASDAQ、VIX 為美國資料（費半、NASDAQ：Yahoo，非官方介面；VIX：FRED VIXCLS）。</p>
      ${X.rules.map(ruleHtml).join("")}
      ${tabs.length ? `<div class="chart-controls"><div class="seg" data-role="xchart">${tabs.map(([k, n], i) => `<button aria-pressed="${k === (st.xchart || tabs[0][0])}" data-k="${k}">${n}</button>`).join("")}</div></div>
      <div class="plot x-plot" id="x-plot"></div>` : ""}
      <div class="chart-src">${stLine}</div>
      <p class="disclaimer-inline">僅供參考，非投資建議。</p></div>`;
  }

  function drawCross() {
    const el = $("#x-plot");
    const mk = M && M.markets.find((m) => m.key === st.market);
    if (!el || !window.Plotly || panel.hidden || !mk || !mk.cross || !mk.cross.charts) return;
    const ch = mk.cross.charts;
    const k = st.xchart && ch[st.xchart] ? st.xchart : (ch.margin ? "margin" : "fx");
    const c = ch[k];
    const axis = { gridcolor: css("--grid"), linecolor: css("--axis"), zerolinecolor: css("--axis"), tickfont: { color: css("--muted"), size: 11 } };
    const shapes = (c.lines || []).map((y) => ({ type: "line", xref: "paper", x0: 0, x1: 1, yref: "y", y0: y, y1: y, line: { color: css("--axis"), width: 1, dash: "dash" } }));
    const annotations = (c.lines || []).map((y) => ({ xref: "paper", x: 0, yref: "y", y, text: y + "%", showarrow: false, xanchor: "left", yanchor: "bottom", font: { size: 11, color: css("--muted") } }));
    Plotly.react(el, [{ type: "scatter", mode: "lines", x: c.x, y: c.y, name: c.name, line: { color: css("--s1"), width: 2 },
      hovertemplate: `%{y:,.2f}<extra>${esc(c.name)}</extra>` }], {
      paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      font: { family: getComputedStyle(document.body).fontFamily, color: css("--ink-2"), size: 12 },
      margin: { l: 52, r: 12, t: 8, b: 28 }, hovermode: "x unified", showlegend: false,
      hoverlabel: { bgcolor: css("--surface"), bordercolor: css("--border"), font: { color: css("--ink") } },
      xaxis: { ...axis, type: "date", showgrid: false }, yaxis: { ...axis, title: { text: c.name, font: { size: 11 } } }, shapes, annotations,
    }, { responsive: true, displayModeBar: false, locale: "zh-TW" });
  }

  function curSym(mk) {
    const k = st.sym[mk.key] || store.get("mkSym_" + mk.key);
    return mk.symbols.find((s) => s.key === k) || mk.symbols[0];
  }

  function renderDetail() {
    const mk = M.markets.find((m) => m.key === st.market);
    const s = curSym(mk);
    const el = $("#mk-detail");
    const stt = s.status || {};
    const srcLine = `來源：${esc(s.source)}${s.unofficial ? "（非官方介面）" : ""}${s.symbol ? `｜${esc(s.symbol)}` : ""}` +
      (s.source_url ? `｜<a href="${esc(s.source_url)}" target="_blank" rel="noopener">原始資料</a>` : "") +
      `｜最後成功更新 ${esc(stt.last_success || "—")}` +
      (stt.failed ? ` <span class="fail">✕ 最近一次更新失敗，資料停在 ${esc(stt.last_obs_date || "—")}：${esc(stt.last_error || "")}</span>` : "") +
      (stt.note ? ` <span class="muted">（${esc(stt.note)}）</span>` : "");
    if (s.error) {
      el.innerHTML = `<section class="chart-card"><h3>${esc(s.name)}</h3><p class="fail">${esc(s.error)}</p><div class="chart-src">${srcLine}</div></section>`;
      return;
    }
    const dir = s.chg > 0 ? "k-up" : s.chg < 0 ? "k-down" : "";
    const controls = `<div class="chart-controls">
      <div class="seg" data-role="range">${RANGES.map(([n, m]) => `<button aria-pressed="${m === st.range}" data-m="${m}">${n}</button>`).join("")}</div>
      <div class="seg seg-multi" data-role="ma">${MAS.map(([n, c, off]) => `<button aria-pressed="${off ? !!st.ma[n] : st.ma[n] !== false}" data-n="${n}"><i class="sw-line" style="background:var(${c})"></i>${n}MA</button>`).join("")}</div></div>`;
    const notes = [];
    if (s.no_volume) notes.push("此指數沒有成交量資料：帶量條件一律略過，天量規則不適用。");
    if (s.gaps && s.gaps.length) notes.push(`虛線：60 日內未回補的多方缺口下緣（${s.gaps.map((g) => `${esc(g[0])} ${fmtVal(g[1])}`).join("、")}）。`);
    if (s.bt_missing) notes.push("尚未產生回測結果，暫時顯示全部規則。");
    const rules = s.rules.map(ruleHtml).join("");
    const hidden = s.hidden_rules && s.hidden_rules.length
      ? `<p class="small muted">以下規則在此指數回測無效，未顯示：${s.hidden_rules.map(esc).join("、")}</p>` : "";
    el.innerHTML = `<section class="chart-card">
      <h3>${esc(s.name)} <span class="mk-price">${num(s.close)} <span class="${dir}">${s.chg >= 0 ? "+" : ""}${num(s.chg)}（${s.chg_pct >= 0 ? "+" : ""}${num(s.chg_pct)}%）</span></span>
        <span class="small muted">${esc(s.date)}</span></h3>
      ${controls}<div class="plot mk-plot" id="mk-plot"></div>
      ${notes.length ? `<ul class="chart-notes">${notes.map((n) => `<li>${n}</li>`).join("")}</ul>` : ""}
      <div class="chart-src">${srcLine}</div></section>
      <div class="card"><h2>規則判定（${esc(s.date)}）</h2>
      <p class="small muted">每條規則列出觸發的狀態、用到的數值與規格原文，可點開檢查。</p>${rules}${hidden}
      <p class="disclaimer-inline">操作說明照規格原文呈現，僅供參考，非投資建議。</p></div>`;
    drawChart();
  }

  function ruleHtml(r) {
    const vals = Object.entries(r.values || {}).filter(([, v]) => v != null)
      .map(([k, v]) => `<tr><th>${esc(k)}</th><td>${fmtVal(v)}</td></tr>`).join("");
    const bt = (r.bt || []).length
      ? `<div class="small muted">回測（${r.bt.length ? "三段中通過段數" : ""}）：${r.bt.map((b) => `${esc(b.title)} ${b.passed ? "✅" : "✕"} ${esc(b.score)}`).join("；")}</div>` : "";
    if (r.hidden_state) {
      return `<div class="sig rule"><div class="sig-head">${sigBadge("na")}<b>${esc(r.name)}</b></div>
        <div class="small muted">目前狀態對應的訊號「${esc(r.hidden_state)}」在此指數回測無效，不顯示判定。</div>${bt}</div>`;
    }
    return `<details class="sig rule"><summary class="sig-head">${sigBadge(r.signal)}<b>${esc(r.name)}</b>
        <span>${esc(r.action_zh || r.action)}</span>${r.since ? `<span class="small muted">自 ${esc(r.since)}</span>` : ""}</summary>
      ${r.text ? `<p class="rule-text">規格：「${esc(r.text)}」</p>` : ""}
      ${vals ? `<div class="tbl-wrap"><table class="tbl rule-vals">${vals}</table></div>` : ""}
      ${r.note ? `<div class="small muted">註：${esc(r.note)}</div>` : ""}${bt}</details>`;
  }

  function monday() {
    const m = M.monday;
    if (!m) return "";
    const pct = (a, b) => (b ? Math.round((a / b) * 100) + "%" : "—");
    return `<div class="card"><h2>歷史統計：S&amp;P 500 週一單日大漲逾 2%（1993 年起）</h2>
      <div class="bt-grid"><div class="bt-sum"><div class="bt-name">事件次數</div><div class="bt-nums"><b>${m.n}</b> 次</div></div>
      <div class="bt-sum"><div class="bt-name">1 年後上漲機率</div><div class="bt-nums"><b>${pct(m.y1_up, m.y1_n)}</b>（${m.y1_up}/${m.y1_n}）｜平均 ${m.y1_mean == null ? "—" : (m.y1_mean >= 0 ? "+" : "") + num(m.y1_mean, 1) + "%"}</div></div>
      <div class="bt-sum"><div class="bt-name">3 個月內跌破前週五低點</div><div class="bt-nums"><b>${pct(m.q_break_low, m.q_n)}</b>（盤中 ${m.q_break_low}/${m.q_n}）｜收盤 ${pct(m.q_break_close, m.q_n)}</div></div></div>
      <p class="small muted">單日暴漲不代表 V 型反轉：短線仍常再度破底，長線多數上漲。口徑：週一收盤比前一交易日漲 &gt; 2%；1 年＝252 個交易日；3 個月＝63 個交易日；前週五低點＝前一交易日最低價。資料：Yahoo Finance（非官方介面），重算結果每日更新。</p>
      <p class="small muted">最近幾次：${m.last.map((e) => `${esc(e.date)}（+${num(e.chg)}%）`).join("、")}</p></div>`;
  }

  function drawChart() {
    const el = $("#mk-plot");
    if (!el || !window.Plotly || panel.hidden) return;
    const mk = M.markets.find((m) => m.key === st.market);
    const s = curSym(mk);
    if (!s || s.error) return;
    const B = s.bars, last = B.d[B.d.length - 1];
    let x0 = B.d[0];
    if (st.range) { const d = new Date(last); d.setMonth(d.getMonth() - st.range); const iso = d.toISOString().slice(0, 10); if (iso > x0) x0 = iso; }
    const up = css("--k-up"), down = css("--k-down");
    const traces = [{
      type: "candlestick", name: s.name, x: B.d, open: B.o, high: B.h, low: B.l, close: B.c, yaxis: "y",
      increasing: { line: { color: up, width: 1 }, fillcolor: up }, decreasing: { line: { color: down, width: 1 }, fillcolor: down },
      hoverlabel: { bgcolor: css("--surface") }, showlegend: false,
    }];
    MAS.forEach(([n, c, off]) => {
      const on = off ? !!st.ma[n] : st.ma[n] !== false;
      if (!on) return;
      traces.push({ type: "scatter", mode: "lines", name: n + "MA", x: B.d, y: s.ma[n], yaxis: "y",
        line: { color: css(c), width: 1.5, dash: off ? "dot" : "solid" }, hovertemplate: `%{y:,.2f}<extra>${n}MA</extra>` });
    });
    const hasVol = !!B.v;
    if (hasVol) {
      traces.push({ type: "bar", name: s.volume_label, x: B.d, y: B.v, yaxis: "y2", showlegend: false,
        marker: { color: B.c.map((c, i) => (i && c < B.c[i - 1] ? down : up)), opacity: 0.55 },
        hovertemplate: `%{y:,.0f}<extra>${esc(s.volume_label)}</extra>` });
    }
    // y 軸範圍：只看可見區間
    let lo = Infinity, hi = -Infinity;
    B.d.forEach((d, i) => { if (d >= x0) { if (B.l[i] < lo) lo = B.l[i]; if (B.h[i] > hi) hi = B.h[i]; } });
    const pad = (hi - lo) * 0.06;
    let vmax = 0; if (hasVol) B.d.forEach((d, i) => { if (d >= x0 && B.v[i] > vmax) vmax = B.v[i]; });
    const axis = { gridcolor: css("--grid"), linecolor: css("--axis"), zerolinecolor: css("--axis"), tickfont: { color: css("--muted"), size: 11 } };
    const shapes = (s.gaps || []).map((g) => ({ type: "line", xref: "x", x0: g[0], x1: last, yref: "y", y0: g[1], y1: g[1],
      line: { color: css("--ink-2"), width: 1, dash: "dash" } }));
    const layout = {
      paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      font: { family: getComputedStyle(document.body).fontFamily, color: css("--ink-2"), size: 12 },
      margin: { l: 56, r: 12, t: 8, b: 48 }, hovermode: "x unified", dragmode: "pan",
      hoverlabel: { bgcolor: css("--surface"), bordercolor: css("--border"), font: { color: css("--ink") } },
      legend: { orientation: "h", x: 0, y: -0.12, font: { size: 11 } },
      xaxis: { ...axis, type: "date", range: [x0, last], showgrid: false, rangeslider: { visible: false },
        rangebreaks: [{ bounds: ["sat", "mon"] }] },
      yaxis: { ...axis, domain: hasVol ? [0.26, 1] : [0, 1], range: [lo - pad, hi + pad], tickformat: ",.0f" },
      shapes,
    };
    if (hasVol) layout.yaxis2 = { ...axis, domain: [0, 0.2], range: [0, vmax * 1.1], showgrid: false, tickformat: "~s" };
    Plotly.react(el, traces, layout, { responsive: true, displayModeBar: false, locale: "zh-TW" });
  }

  root.addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    const role = b.parentElement.dataset.role;
    if (role === "market") { st.market = b.dataset.k; store.set("mkMarket", st.market); render(); drawChart(); return; }
    if (role === "xchart") { st.xchart = b.dataset.k; b.parentElement.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b)); drawCross(); return; }
    if (role === "range") { st.range = +b.dataset.m; b.parentElement.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b)); drawChart(); return; }
    if (role === "ma") {
      const n = b.dataset.n, def = MAS.find((m) => m[0] === n)[2];
      const on = def ? !!st.ma[n] : st.ma[n] !== false;
      st.ma[n] = !on; b.setAttribute("aria-pressed", !on); drawChart(); return;
    }
    const row = b.closest("tr[data-k]");
    if (row) {
      st.sym[st.market] = row.dataset.k; store.set("mkSym_" + st.market, row.dataset.k);
      root.querySelectorAll(".mk-tbl tr[data-k]").forEach((r) => r.classList.toggle("on", r === row));
      renderDetail();
      $("#mk-detail").scrollIntoView({ behavior: "smooth", block: "start" });
    }
  });

  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (M) { drawChart(); drawCross(); } });
})();
