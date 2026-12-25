/* ST v5 前端：组合 + 选股 */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const state = {
  view: "portfolio",
  account: "all",
  base: "USD",
  accounts: [],
  fx: null,
  posRows: [],
  sortKey: null,
  sortDir: -1,
  lastScreenQuery: "",
  symbol: null,
  chartNav: null,
  chartMkt: null,
  chartSym: null,
  chartBridge: null,
  warmTimer: null,
};

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error((data.detail && (data.detail.message || data.detail.error)) || data.message || r.status);
  return data;
}

function banner(msg) {
  const el = $("#banner");
  if (!msg) { el.classList.add("hidden"); el.textContent = ""; return; }
  el.textContent = msg;
  el.classList.remove("hidden");
}
function setStatus(t) { $("#status").textContent = t; }

const nf = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });
const nf0 = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const mny2 = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function decimals(ccy) {
  if (ccy === "IDR" || ccy === "JPY" || ccy === "KRW") return 0;
  return 2;
}
function money(v, ccy = "USD") {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const d = decimals(ccy);
  return (ccy && ccy !== "USD" ? ccy + " " : "$") + (d ? mny2.format(v) : nf0.format(v));
}
function num(v, d = 2) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return new Intl.NumberFormat("en-US", { maximumFractionDigits: d }).format(v);
}
function pct(v, d = 2) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return (v * 100).toFixed(d) + "%";
}
function signCls(v) { return v == null ? "" : v > 0 ? "up" : v < 0 ? "down" : ""; }
function signed(v, ccy = "USD") {
  if (v === null || v === undefined) return "—";
  const s = money(Math.abs(v), ccy);
  return (v > 0 ? "+" : v < 0 ? "−" : "") + s;
}
function chip(text, cls = "") { return `<span class="chip ${cls}">${text}</span>`; }

/* 折算：USD 是记账本位，只在前端换算展示，避免改后端口径 */
function rate() {
  if (state.base === "USD" || !state.fx) return 1;
  return state.fx[state.base] || 1;
}
function toBase(usd) {
  if (usd === null || usd === undefined) return null;
  return usd / rate();
}
function moneyB(usd) { return money(toBase(usd), state.base); }
function signedB(usd) { return signed(toBase(usd), state.base); }
function ccSym() { return state.base === "USD" ? "$" : state.base === "HKD" ? "HK$" : state.base === "SGD" ? "S$" : "Rp"; }
function shortTime(s) {
  if (!s) return "—";
  const m = String(s).replace("T", " ").match(/(\d{4})-(\d{2})-(\d{2})[ ]?(\d{2}:\d{2})?/);
  if (!m) return String(s);
  return `${m[2]}-${m[3]} ${m[4] || ""}`.trim();
}

/* ============ 导航 ============ */
function goView(name) {
  const b = $$("#tabs button").find(x => x.dataset.view === name);
  if (b) b.click();
}

$$("#tabs button").forEach(b => b.addEventListener("click", () => {
  $$("#tabs button").forEach(x => x.classList.toggle("active", x === b));
  $$(".view").forEach(v => v.classList.toggle("active", v.id === "view-" + b.dataset.view));
  state.view = b.dataset.view;
  if (state.view === "analysis") loadInsights();
  if (state.view === "risk") loadRisk();
}));

$("#accountSel").addEventListener("change", e => { state.account = e.target.value; loadPortfolio(); });
$("#baseSel").addEventListener("change", e => { state.base = e.target.value; loadPortfolio(); });
$("#refreshBtn").addEventListener("click", () => loadPortfolio(true));
$$("#posTable th.sortable").forEach(th => th.addEventListener("click", () => {
  const k = th.dataset.key;
  state.sortDir = state.sortKey === k ? -state.sortDir : -1;
  state.sortKey = k;
  $$("#posTable th").forEach(x => x.classList.remove("sort-asc", "sort-desc"));
  th.classList.add(state.sortDir === 1 ? "sort-asc" : "sort-desc");
  renderPositions(state.posRows);
}));

/* ============ 组合 ============ */
async function loadPortfolio(refresh = false) {
  setStatus(refresh ? "连接富途并更新…" : "载入…");
  banner("");
  if (refresh) {
    // 先连富途：采集最新流水/持仓并入账；静态站没有该接口，返回 501 直接忽略
    try {
      const r = await api("/api/sync/futu", { method: "POST" });
      if (r.quarantine_open) {
        banner(`有 ${r.quarantine_open} 行流水在隔离区待确认，其余已入账。`);
      } else if (r.flows) {
        banner(`富途已更新：入账 ${r.flows} 行流水，快照 ${r.snapshot}。`);
      }
    } catch (e) {
      banner("富途更新未成功：" + e.message);
    }
    // 再强刷报价：跳过服务端 5 分钟缓存，重新向 Yahoo 拉一遍持仓报价；静态站会返回 501，忽略即可
    try { await api("/api/prices/refresh", { method: "POST" }); } catch (e) { /* 忽略 */ }
  }
  try {
    const [ov, pos, recon, syms, nav, legacy] = await Promise.all([
      api(`/api/overview?base=${state.base}&account=${state.account}`),
      api(`/api/positions?account=${state.account}`),
      api("/api/recon"),
      api("/api/symbols?limit=200"),
      api(`/api/nav?account=${state.account}`),
      api(`/api/positions/legacy?account=${state.account}`),
    ]);
    state.accounts = ov.accounts;
    state.fx = ov.fx;
    state.posRows = pos;
    renderAccounts(ov);
    renderKpis(ov);
    renderReconStrip(ov);
    renderLedgerStrip(ov);
    renderPositions(pos);
    renderLegacy(legacy, ov);
    renderRecon(recon);
    renderSymbols(syms);
    renderNav(nav);
    renderMarkets(ov.markets);
    renderMix(ov);
    syncAccountSelect(ov.accounts);
    loadAlerts();
    setStatus("已更新 · " + (ov.as_of || "").slice(11));
    $("#footMeta").textContent = `台账生成 ${ov.st_reference?.as_of || "—"} · 折算 ${ov.fx_note ? "实时汇率" : ""}`;
  } catch (e) {
    banner("载入失败：" + e.message);
    setStatus("失败");
  }
}

function syncAccountSelect(accounts) {
  const sel = $("#accountSel");
  if (sel.dataset.ready === "1") return;
  accounts.forEach(a => {
    const o = document.createElement("option");
    o.value = a.id; o.textContent = a.name;
    sel.appendChild(o);
  });
  sel.dataset.ready = "1";
  const sim = $("#simAccount");
  sim.innerHTML = accounts.filter(a => a.status === "active")
    .map(a => `<option value="${a.id}">${a.name}</option>`).join("");
}

function renderAccounts(ov) {
  const box = $("#acctCards");
  const rc = ov.recon || {};
  const corr = rc.equity_est != null && Math.abs(rc.adjust_usd || 0) > 100 ? rc : null;
  box.innerHTML = ov.accounts.map(a => {
    const status = a.status === "active" ? chip("active", "on") : a.status === "closed" ? chip("已关闭", "off") : chip(a.status);
    const mks = a.markets.map(m => {
      const mm = ov.markets.find(x => x.code === m) || { name: m, tradable: 1 };
      return chip(mm.name + (mm.tradable ? "" : " · 参考"), mm.tradable ? "" : "ref");
    }).join(" ");
    const adjHere = corr && a.id === "futu_main" ? corr : null;
    const equityShown = adjHere ? adjHere.equity_est : a.equity_usd;
    const eq = a.status === "closed"
      ? `<div class="equity">0 <small>已关闭 ${a.closed_at || ""} · 权益按 ST 口径归零</small></div>`
      : a.data_gap
        ? `<div class="equity">0 <small>无当前持仓数据</small></div>`
        : `<div class="equity">${moneyB(equityShown)} <small>${state.base} 折算${adjHere && Math.abs(adjHere.adjust_usd || 0) > 100 ? ` · 已按券商流水校正（台账 ${money(adjHere.equity_ledger)}）` : ""}</small></div>`;
    const rows = [];
    if (a.status !== "closed") {
      rows.push(`<div><span>持仓市值（实时）</span><b>${moneyB(a.positions_usd)}</b></div>`);
      rows.push(`<div><span>现金（券商期末）</span><b class="${signCls(a.cash_usd)}">${moneyB(a.cash_usd)}</b></div>`);
      if (a.suspended_usd) {
        rows.push(`<div><span title="停牌期间卖不掉，不计入可交易权益">停牌持仓 ${(a.suspended_symbols || []).join("、")}</span><b class="down">${moneyB(a.suspended_usd)}</b></div>`);
      }
      if (a.other_assets_usd) {
        rows.push(`<div><span title="${a.other_assets_note || ""}">货基 + 待交收</span><b>${moneyB(a.other_assets_usd)}</b></div>`);
      }
      rows.push(`<div><span>浮动盈亏</span><b class="${signCls(a.floating_usd)}">${signedB(a.floating_usd)}</b></div>`);
      if (adjHere && Math.abs(adjHere.adjust_usd || 0) > 100) {
        rows.push(`<div><span>9-24 后成交未同步</span><b class="down">${signedB(adjHere.adjust_usd)}</b></div>`);
      }
    }
    rows.push(`<div><span>已实现${a.realized_detail_usd != null && Math.abs(a.realized_detail_usd - a.realized_usd) > 1 ? "（对账口径）" : ""}</span>
        <b class="${signCls(a.realized_usd)}">${signedB(a.realized_usd)}</b></div>`);
    if (a.realized_detail_usd != null && Math.abs(a.realized_detail_usd - a.realized_usd) > 1) {
      rows.push(`<div><span>逐笔明细合计（旧台账）</span><b class="${signCls(a.realized_detail_usd)}">${signedB(a.realized_detail_usd)}</b></div>`);
      rows.push(`<div><span>差额原因</span><b class="muted">资金矩阵 vs 逐笔（ST 已解释）</b></div>`);
    }
    if (a.legacy_positions_count) {
      rows.push(`<div><span>台账留档 ${a.legacy_positions_count} 行</span><b>${moneyB(a.legacy_positions_usd)}</b></div>`);
    }
    rows.push(`<div><span>记账币 · 当前持仓</span><b>${a.base_ccy} · ${a.positions_count}</b></div>`);
    const feedTxt = a.feed
      ? `<div class="feed"><span class="feed-dot ${a.feed_status === "live" ? "live" : "arch"}"></span>${a.feed}</div>`
      : "";
    return `
      <div class="card ${a.status === 'closed' ? 'closed' : ''}">
        <div class="card-top">
          <div>
            <div class="name">${a.name}</div>
            <div class="entity">${a.entity || a.broker}</div>
          </div>
          <div>${status}</div>
        </div>
        ${eq}
        <div class="card-rows">${rows.join("")}</div>
        <div>${mks}</div>
        ${feedTxt}
        <div class="card-note">${a.note || ""}${a.status === "closed" ? " 台账持仓只留档，不计入合并权益。" : ""}</div>
      </div>`;
  }).join("");
}

function renderKpis(ov) {
  const scopeTxt = ov.scope && ov.scope !== "all" ? "本账户" : "三账户合并";
  const rc = ov.recon || {};
  const useEst = rc.equity_est != null && Math.abs(rc.adjust_usd || 0) > 100;
  const equity = useEst ? rc.equity_est : ov.total_equity_usd;
  const lev = equity ? Math.abs(ov.total_positions_usd) / equity : null;
  const items = [
    ["权益", moneyB(equity), useEst ? `台账 ${money(rc.equity_ledger)} · 校正 ${signed(rc.adjust_usd)}` : `${scopeTxt} · ${state.base}`, useEst ? "ref" : ""],
    ["持仓市值", moneyB(ov.total_positions_usd), `数量取券商 ${(rc.positions_snapshot || "").slice(0, 10) || "最新"} 快照 · 空头为负`, ""],
    ["现金", moneyB(ov.total_cash_usd), `券商 ${(rc.cash_broker_asof || "").slice(0, 10) || "最新"} 期末余额`, ov.total_cash_usd < 0 ? "down" : ""],
    ["浮动盈亏", signedB(ov.total_floating_usd), "现价 vs FIFO 成本", signCls(ov.total_floating_usd)],
    ["净盈亏", signedB(ov.total_net_usd), "已实现 + 浮动", signCls(ov.total_net_usd)],
    ["杠杆", lev == null ? "—" : lev.toFixed(2) + "x", useEst ? "持仓 / 校正权益" : "持仓 / 权益", lev && lev > 1.5 ? "ref" : ""],
  ];
  $("#kpis").innerHTML = items.map(([k, v, s, cls]) => `
    <div class="kpi"><div class="k">${k}</div><div class="v ${cls}">${v}</div><div class="s">${s}</div></div>`).join("");
}

function renderReconStrip(ov) {
  const rc = ov.recon || {};
  const el = $("#reconStrip");
  if (rc.equity_est == null) { el.innerHTML = ""; return; }
  const snap = (rc.positions_snapshot || "").slice(0, 10);
  const pxGap = rc.mv_broker == null || rc.market_value_usd == null ? null : rc.market_value_usd - rc.mv_broker;
  el.innerHTML = `
    <span class="ledger-tag">券商核对</span>
    <span>现金 ${money(rc.cash_broker_usd)} <span class="muted">（${(rc.cash_broker_asof || "").slice(0, 10)} 流水期末）</span></span>
    <span>·</span>
    <span>持仓 ${money(rc.mv_broker)} <span class="muted">（${snap} 快照价）</span></span>
    <span>·</span>
    <span class="${rc.equity_est < 0 ? "down" : ""}">实时权益 ${money(rc.equity_est)}</span>
    <span class="muted">数量已与券商逐行对齐${pxGap == null ? "" : `；报价时点差 ${signed(pxGap)}`}</span>`;
}

function renderLedgerStrip(ov) {
  const st = ov.st_reference || {};
  const el = $("#ledgerStrip");
  if (!st.equity_usd) { el.innerHTML = ""; return; }
  const rc = ov.recon || {};
  const live = rc.equity_est != null && Math.abs(rc.adjust_usd || 0) > 100 ? rc.equity_est : ov.total_equity_usd;
  const d = st.delta_usd == null ? null : live - st.equity_usd;
  const deltaHtml = d == null
    ? `<span class="muted">台账是三账户合计，本账户视图不比较</span>`
    : `<span class="${signCls(d)}">${d > 0 ? "+" : "−"}${moneyB(Math.abs(d))}</span>
       <span class="muted">· 行情变动 + 9-24 后成交，不是数据错误</span>`;
  el.innerHTML = `
    <span class="ledger-tag">台账定稿</span>
    <span>${(st.as_of || "").slice(0, 10)} · 权益 ${money(st.equity_usd)} · 已实现 ${signed(st.pnl_tradeview_usd)}</span>
    <span class="ledger-delta">实时差额 ${deltaHtml}</span>
    <button class="btn-mini" id="ledgerJump">看台账 →</button>`;
  $("#ledgerJump").addEventListener("click", () => {
    document.getElementById("legacyTable").scrollIntoView({ behavior: "smooth", block: "start" });
  });
}

function renderLegacy(rows, ov) {
  $("#legacyHint").textContent = `${rows.length} 行台账（无证券代码）· 合计 ${money(ov.legacy?.value_usd)} · 不计入权益`;
  $("#legacyTable tbody").innerHTML = rows.map((r, i) => {
    const abnormal = (r.qty != null && Math.abs(r.qty) < 1) || r.avg_cost == null || r.price == null;
    return `<tr>
      <td>${r.account_name}</td><td>${r.id.split(":").pop()}</td><td>${r.market}</td>
      <td class="num">${num(r.qty, 4)}</td>
      <td class="num">${r.avg_cost == null ? "—" : num(r.avg_cost, 4)}</td>
      <td class="num">${r.price == null ? "—" : num(r.price, decimals(r.ccy))}</td>
      <td class="num">${r.value_native == null ? "—" : money(r.value_native, r.ccy)}</td>
      <td class="num ${signCls(r.pnl_native)}">${r.pnl_native == null ? "—" : signed(r.pnl_native, r.ccy)}</td>
      <td>${abnormal ? '<span class="chip off">台账异常行</span>' : '<span class="chip">历史</span>'}</td>
    </tr>`;
  }).join("") || `<tr><td colspan="9" class="muted">当前筛选没有台账行</td></tr>`;
}

function renderPositions(rows) {
  const tbody = $("#posTable tbody");
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="13" class="muted">当前筛选下没有持仓</td></tr>`;
    $("#posHint").textContent = state.account === "all" ? "无持仓" : "本账户在当前行情数据下无持仓";
    return;
  }
  let list = rows;
  if (state.sortKey) {
    const k = state.sortKey, d = state.sortDir;
    list = [...rows].sort((a, b) => {
      const va = a[k], vb = b[k];
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      return (va - vb) * d;
    });
  }
  const groups = {};
  list.forEach(r => {
    if (!r.symbol) return;
    const k = r.market + "|" + r.symbol;
    (groups[k] = groups[k] || []).push(r);
  });

  let html = "";
  list.forEach(r => {
    const priceTag = r.price_source === "manual"
      ? `<span class="tag manual">手动价</span>` : r.price_source === "live"
        ? `<span class="tag live">◐ 5m</span>` : r.price_source === "close"
          ? `<span class="tag stale">收盘价</span>` : r.price_source === "st"
            ? `<span class="tag stale">台账价</span>` : `<span class="tag">无价</span>`;
    html += `<tr>
      <td>${r.account_name || r.account}</td>
      <td class="sym">${r.symbol || "—"}${r.suspended ? ` <span class="chip danger tag-mini" title="${(r.suspend_note || "").replace(/"/g, "&quot;")}">停牌 ${r.suspended_since || ""}</span>` : ""}</td>
      <td>${r.name || (r.source === "manual" ? "手工录入" : '<span class="muted">台账未记名</span>')}</td>
      <td>${r.market}</td>
      <td>${r.side === "SHORT" ? '<span class="down">空</span>' : "多"}</td>
      <td class="num">${num(r.qty, 0)}</td>
      <td class="num">${r.avg_cost == null ? "—" : (r.avg_cost < 0 ? `<span class="muted" title="券商成本价为负（${num(r.avg_cost, 4)}）：累计已实现收益已超过剩余持仓成本，这是券商原始口径，不是录入错误">负成本</span>` : num(r.avg_cost, 4))}</td>
      <td class="num" title="${r.price_asof || ""}">${num(r.price, decimals(r.ccy))} ${priceTag}</td>
      <td class="num">${money(r.value_native, r.ccy)}<span class="unit">${r.ccy}</span>${state.base !== "USD" && r.value_usd != null ? `<span class="unit">≈ ${moneyB(r.value_usd)}</span>` : ""}</td>
      <td class="num ${signCls(r.pnl_native)}">${signed(r.pnl_native, r.ccy)}</td>
      <td class="num">${pct(r.weight, 1)}</td>
      <td class="advice-cell">${(r.advice || []).map(a => `<span class="chip ${a.level} tag-mini">${a.text}</span>`).join("") || '<span class="muted">—</span>'}</td>
      <td><div class="row-actions">
        <button class="btn-mini ghost" data-price="${r.id}">价</button>
        <button class="btn-mini ghost" data-edit="${r.id}">改</button>
        <button class="btn-mini ghost" data-delpos="${r.id}" data-sym="${r.symbol || ""}">删</button>
      </div></td>
    </tr>`;
    const k = r.market + "|" + r.symbol;
    const peers = groups[k];
    if (peers && peers.length > 1 && r.merged && peers[peers.length - 1] === r) {
      const qty = peers.reduce((a, x) => a + (x.qty || 0), 0);
      const val = peers.reduce((a, x) => a + (x.value_usd || 0), 0);
      const pnl = peers.reduce((a, x) => a + (x.pnl_usd || 0), 0);
      const w = peers.reduce((a, x) => a + (x.weight || 0), 0);
      html += `<tr class="merged-row">
        <td>合并</td><td class="sym">${r.symbol}</td>
        <td>${r.name || ""}<span class="tag">${peers.length} 个账户</span></td>
        <td>${r.market}</td><td>—</td>
        <td class="num">${num(qty, 0)}</td><td class="num">—</td><td class="num">—</td>
        <td class="num">${moneyB(val)}</td>
        <td class="num ${signCls(pnl)}">${signedB(pnl)}</td>
        <td class="num">${pct(w, 1)}</td><td></td><td></td></tr>`;
    }
  });
  tbody.innerHTML = html;
  const live = rows.filter(r => r.price_source === "live").length;
  const manual = rows.filter(r => r.price_source === "manual").length;
  const closeN = rows.filter(r => r.price_source === "close").length;
  const parts = [`${rows.length} 行`];
  if (live) parts.push(`${live} 实时`);
  if (manual) parts.push(`${manual} 手动`);
  if (closeN) parts.push(`${closeN} 收盘价`);
  const other = rows.length - live - manual - closeN;
  if (other) parts.push(`${other} 台账价`);
  $("#posHint").textContent = parts.join(" · ") + " · 空头市值记为负";
}

function renderRecon(checks) {
  const cls = { pass: "on", warn: "ref", info: "" };
  $("#reconTable tbody").innerHTML = checks.map(c => `
    <tr>
      <td>${c.name}</td><td>${c.scope}</td>
      <td>${chip(c.status, cls[c.status] || "")}</td>
      <td class="muted">${c.value || ""}</td>
    </tr>`).join("");
}

function renderSymbols(rows) {
  $("#symTable tbody").innerHTML = rows.map(r => `
    <tr>
      <td class="sym">${r.symbol}</td><td>${r.name || "—"}</td>
      <td class="num">${r.n || 0}</td>
      <td class="num ${signCls(r.realized_usd)}">${signed(r.realized_usd)}</td>
      <td class="num">${num(r.open_long, 0)}</td>
      <td class="num">${num(r.open_short, 0)}</td>
      <td class="num">${r.events ? Math.round((r.wins / r.events) * 100) + "%" : "—"}</td>
    </tr>`).join("");
}

const VIZ_COLORS = ["#4f8cff", "#2ee6a8", "#ffb454", "#a78bfa", "#59c3e6", "#ff6b6b", "#8b9bb4"];

function renderNav(points) {
  if (!state.chartNav) state.chartNav = echarts.init($("#navChart"));
  const poems = points.filter(p => p.account_id === "poems_sg").sort((a, b) => a.as_of.localeCompare(b.as_of));
  const x = poems.map(p => p.as_of);
  const pv = poems.map(p => toBase(p.equity));
  const opt = {
    backgroundColor: "transparent",
    animation: false,
    tooltip: {
      trigger: "axis",
      backgroundColor: "#101826",
      borderColor: "#243247",
      textStyle: { color: "#dbe6f5", fontSize: 11 },
      valueFormatter: v => (v == null ? "—" : ccSym() + nf.format(v)),
    },
    legend: { show: true, data: ["POEMS 月度权益"], textStyle: { color: "#8b9bb4", fontSize: 11 }, top: 0, right: 4 },
    grid: { left: 10, right: 96, top: 36, bottom: 28, containLabel: true },
    xAxis: { type: "category", data: x, boundaryGap: false, axisLine: { lineStyle: { color: "#1f2a3a" } },
      axisTick: { show: false },
      axisLabel: { color: "#5f6f88", fontSize: 10, hideOverlap: false,
        interval: (i) => i === 0 || i === x.length - 1 || String(x[i]).slice(0, 4) !== String(x[i - 1]).slice(0, 4) } },
    yAxis: { type: "value", scale: true, axisLabel: { color: "#5f6f88", fontSize: 10 },
      splitLine: { lineStyle: { color: "#17202e" } } },
    series: [
      { name: "POEMS 月度权益", type: "line", smooth: true, symbol: "circle", symbolSize: 5,
        data: pv,
        lineStyle: { color: "#4f8cff", width: 2 }, itemStyle: { color: "#4f8cff" },
        areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          { offset: 0, color: "rgba(79,140,255,0.30)" }, { offset: 1, color: "rgba(79,140,255,0.02)" }]) },
        endLabel: { show: true, color: "#dbe6f5", fontSize: 11, fontWeight: 600, distance: 6,
          formatter: p => ccSym() + nf0.format(p.value) } },
    ],
  };
  state.chartNav.setOption(opt, true);
  $("#navChart").dataset.dbg = JSON.stringify({ points: points.length, poems: poems.length,
    x: x.length, d0: pv.slice(0, 3) });
}
function renderMarkets(markets) {
  const el = $("#mktChart");
  if (!state.chartMkt) state.chartMkt = echarts.init(el);
  const rows = markets.map((m, i) => ({
    name: m.name,
    usd: m.value_usd,
    abs: Math.abs(toBase(m.value_usd)),
    color: VIZ_COLORS[i % VIZ_COLORS.length],
  })).filter(r => r.abs > 0.005);
  const total = rows.reduce((s, r) => s + r.abs, 0) || 1;
  const opt = {
    backgroundColor: "transparent",
    animation: false,
    tooltip: {
      backgroundColor: "#101826", borderColor: "#243247",
      textStyle: { color: "#dbe6f5", fontSize: 11 },
      formatter: p => `${p.name}<br/>${ccSym()}${nf.format(p.value)} · ${(p.value / total * 100).toFixed(1)}%`,
    },
    series: [{
      type: "pie", radius: ["54%", "80%"], center: ["50%", "50%"], avoidLabelOverlap: true,
      itemStyle: { borderColor: "#0d1420", borderWidth: 2 },
      label: { show: false }, labelLine: { show: false },
      data: rows.map(r => ({ name: r.name, value: r.abs, itemStyle: { color: r.color } })),
    }],
  };
  state.chartMkt.setOption(opt, true);
  const c = $("#mktCenter");
  if (c) {
    const sumUsd = rows.reduce((s, r) => s + r.usd, 0);
    const nfB = state.base === "IDR" ? nf0 : mny2;
    c.innerHTML = `<span class="dc-k">持仓市值 · ${state.base}</span><b class="dc-v">${nfB.format(toBase(sumUsd))}</b>`;
  }
  const lg = $("#mktLegend");
  if (lg) lg.innerHTML = rows.map(r => `
    <div class="lg-row">
      <i style="background:${r.color}"></i>
      <span class="lg-name">${r.name}</span>
      <b class="lg-val">${moneyB(r.usd)}</b>
      <span class="lg-pct">${(r.abs / total * 100).toFixed(1)}%</span>
    </div>`).join("");
  $("#mktChart").dataset.dbg = JSON.stringify({ n: markets.length, d: rows.map(r => r.abs) });
}

function renderMix(ov) {
  const el = $("#mixChart");
  if (!el) return;
  const acts = (ov.accounts || []).filter(a => a.status !== "closed" && !a.data_gap);
  const rows = acts.map(a => ({ name: a.name, cash: toBase(a.cash_usd || 0), pos: toBase(a.positions_usd || 0) }));
  const tot = rows.reduce((s, r) => ({ cash: s.cash + r.cash, pos: s.pos + r.pos }), { cash: 0, pos: 0 });
  const scale = Math.max(...rows.map(r => Math.max(0, r.cash) + Math.max(0, r.pos)), 1);
  const one = (r, cls = "") => {
    const c = Math.max(0, r.cash), p = Math.max(0, r.pos), t = c + p;
    return `<div class="mix-row ${cls}">
      <div class="mix-name">${r.name}</div>
      <div class="mix-track" title="现金 ${money(r.cash, state.base)} · 持仓 ${money(r.pos, state.base)}">
        <i class="seg cash" style="width:${(c / scale * 100).toFixed(2)}%"></i>
        <i class="seg pos" style="width:${(p / scale * 100).toFixed(2)}%"></i>
      </div>
      <div class="mix-nums"><b>${money(r.cash + r.pos, state.base)}</b>
        <span class="muted">现金 ${money(r.cash, state.base)} · 持仓 ${money(r.pos, state.base)}</span></div>
    </div>`;
  };
  el.innerHTML = rows.map(r => one(r)).join("")
    + (rows.length > 1 ? one({ name: "三账户合计", cash: tot.cash, pos: tot.pos }, "total") : "");
  const h = $("#mixHint");
  if (h) h.textContent = `各账户 · 现金 / 持仓（${state.base} 折算，同一比例尺）`;
  const lg = $("#mixLegend");
  if (lg) lg.innerHTML = `<span class="lg-dot" style="background:#2ee6a8"></span>现金 ${money(tot.cash, state.base)}
    <span class="lg-dot" style="background:#4f8cff"></span>持仓 ${money(tot.pos, state.base)}
    <span class="muted">合计 ${money(tot.cash + tot.pos, state.base)}</span>`;
}
function renderWaterfall(br) {
  const el = $("#bridgeChart");
  if (!el || !br) return;
  const groups = br.groups || [];
  if (!groups.length || br.verified == null) return;
  if (!state.chartBridge) state.chartBridge = echarts.init(el);
  const labels = [], base = [], delta = [], colors = [], raw = [];
  let cum = 0;
  // 每个账户一根柱，账户内的段不进图（段太多、会把图读成「四个账户」）
  groups.forEach(g => {
    const short = g.name.replace(/（.*?）/g, "");
    labels.push(short);
    base.push(toBase(Math.min(cum, cum + g.v)));
    delta.push(Math.abs(toBase(g.v)));
    raw.push({ k: g.name, v: g.v, n: g.basis });
    colors.push(g.v >= 0 ? "#2ee6a8" : "#ff6b6b");
    cum += g.v;
  });
  labels.push("三账户合计");
  base.push(toBase(Math.min(0, br.verified)));
  delta.push(Math.abs(toBase(br.verified)));
  raw.push({ k: "三账户合计", v: br.verified, n: "富途 + SG + ID" });
  colors.push("#4f8cff");
  cum = br.verified;
  if (br.memory != null) {
    labels.push("记忆 −5 万");
    base.push(toBase(Math.min(0, br.memory)));
    delta.push(Math.abs(toBase(br.memory)));
    raw.push({ k: "记忆（只作方向）", v: br.memory, n: `与合计差 ${signed(br.gap)}` });
    colors.push("#7b8aa6");
  }
  const opt = {
    backgroundColor: "transparent",
    animation: false,
    tooltip: {
      trigger: "item",
      backgroundColor: "#101826", borderColor: "#243247", textStyle: { color: "#dbe6f5", fontSize: 11 },
      formatter: p => {
        const r = raw[p.dataIndex];
        return `<b>${r.k}</b><br/>${signedB(r.v)}<br/><span style="color:#8b9bb4">${r.n || ""}</span>`;
      },
    },
    grid: { left: 8, right: 18, top: 30, bottom: 30, containLabel: true },
    xAxis: { type: "category", data: labels,
      axisLine: { lineStyle: { color: "#1f2a3a" } }, axisTick: { show: false },
      axisLabel: { color: "#c3cddd", fontSize: 11, interval: 0, lineHeight: 14 } },
    yAxis: { type: "value",
      splitLine: { lineStyle: { color: "#17202e" } },
      axisLabel: { color: "#5f6f88", fontSize: 10, formatter: v => (v === 0 ? "0" : (v > 0 ? "+" : "−") + nf0.format(Math.abs(v))) } },
    series: [
      { name: "base", type: "bar", stack: "wf", silent: true, barWidth: 34,
        itemStyle: { color: "transparent", borderWidth: 0 }, data: base, tooltip: { show: false } },
      { name: "delta", type: "bar", stack: "wf", barWidth: 34,
        data: delta.map((d, i) => ({ value: d, itemStyle: { color: colors[i], borderRadius: 3 } })),
        label: { show: true, position: "top", color: "#dbe6f5", fontSize: 10, fontWeight: 600,
          formatter: p => signedB(raw[p.dataIndex].v) },
        markLine: { silent: true, symbol: "none", lineStyle: { color: "#2a3a52", type: "dashed" },
          data: [{ yAxis: 0 }], label: { show: false } } },
    ],
  };
  state.chartBridge.setOption(opt, true);
}

/* ============ 选股 ============ */
$("#searchBtn").addEventListener("click", doSearch);
$("#q").addEventListener("keydown", e => { if (e.key === "Enter") doSearch(); });

async function doSearch() {
  const q = $("#q").value.trim();
  if (!q) return;
  setStatus("搜索…");
  try {
    const rows = await api("/api/search?q=" + encodeURIComponent(q) + "&limit=12");
    renderSearch(rows);
    setStatus(`命中 ${rows.length} 条`);
  } catch (e) { banner("搜索失败：" + e.message); }
}

function renderSearch(rows) {
  const box = $("#searchResults");
  if (!rows.length) { box.innerHTML = `<div class="muted" style="padding:8px">没有找到可交易的标的</div>`; return; }
  box.innerHTML = rows.map(r => {
    const mkTxt = [r.market_name, r.exchDisp].filter(Boolean).join(" · ");
    return `
    <div class="res-item">
      <span class="sym">${r.symbol}</span>
      <span class="nm">${r.shortname || ""}</span>
      <span class="mk">${mkTxt}</span>
      ${r.tradable ? "" : '<span class="chip ref">参考</span>'}
      <button class="btn-mini" data-sym="${r.symbol}" data-mk="${r.market}">查看</button>
    </div>`;
  }).join("");
  $$(".res-item button", box).forEach(b => b.addEventListener("click", () => showSymbol(b.dataset.sym, b.dataset.mk)));
}

async function showSymbol(symbol, marketCode) {
  state.symbol = { symbol, market: marketCode };
  $("#symbolPanel").style.display = "";
  $("#symTitle").textContent = symbol;
  $("#symAsOf").textContent = "载入中…";
  setStatus("载入单票…");
  try {
    const info = await api(`/api/info?symbol=${encodeURIComponent(symbol)}&market_code=${marketCode}`);
    const raw = info.raw || {};
    $("#symAsOf").textContent = raw.fetched_at || "";
    const cards = [
      ["价格", num(raw.currentPrice, decimals(raw.currency)) + " " + (raw.currency || ""), ""],
      ["市值", raw.marketCap ? (raw.marketCap > 1e12 ? (raw.marketCap / 1e12).toFixed(2) + "T" : (raw.marketCap / 1e9).toFixed(1) + "B") : "—", ""],
      ["PE", num(info.pe, 2), ""],
      ["PB", num(info.pb, 2), ""],
      ["股息率", info.div_yield == null ? "—" : num(info.div_yield, 2) + "%", ""],
      ["ROE", info.roe == null ? "—" : num(info.roe, 2) + "%", ""],
    ];
    $("#symKpis").innerHTML = cards.map(([k, v]) => `<div class="kpi"><div class="k">${k}</div><div class="v">${v}</div></div>`).join("");
    // 只列出能交易该市场的活跃账户，避免选了必报错
    const eligible = state.accounts.filter(a => a.status === "active" && (a.markets || []).includes(marketCode));
    $("#simAccount").innerHTML = eligible.map(a => `<option value="${a.id}">${a.name}</option>`).join("");
    const simBtn = $("#simBtn");
    simBtn.disabled = !eligible.length;
    $("#simOut").textContent = eligible.length ? "" : "没有活跃账户能交易该市场";
    state.symInfo = info;
    state.symBars = [];
    if (!state.suspensions) state.suspensions = await api("/api/suspensions").catch(() => []);
    $("#oddsHint").textContent = "载入行情…";
    const hist = await api(`/api/history?symbol=${encodeURIComponent(symbol)}&market_code=${marketCode}&period=1y&interval=1d`);
    renderSymbolChart(hist.bars || []);
    state.symBars = hist.bars || [];
    initOdds();
    setStatus("就绪");
  } catch (e) { banner("单票载入失败：" + e.message); }
}

function renderSymbolChart(bars) {
  if (!state.chartSym) state.chartSym = echarts.init($("#symChart"));
  state.chartSym.setOption({
    backgroundColor: "transparent",
    animation: false,
    tooltip: { trigger: "axis" },
    grid: { left: 56, right: 16, top: 16, bottom: 24 },
    xAxis: { type: "category", data: bars.map(b => b.t), axisLabel: { color: "#5f6f88", fontSize: 10 }, axisLine: { lineStyle: { color: "#1f2a3a" } } },
    yAxis: { scale: true, axisLabel: { color: "#5f6f88", fontSize: 10 }, splitLine: { lineStyle: { color: "#17202e" } } },
    series: [{
      type: "line", data: bars.map(b => b.c), showSymbol: false, smooth: false,
      lineStyle: { color: "#4f8cff", width: 1.6 },
      areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
        { offset: 0, color: "rgba(79,140,255,.28)" }, { offset: 1, color: "rgba(79,140,255,0)" }]) },
    }],
  }, true);
}

/* ---------- 多空胜率（算法在 odds.js） ---------- */
const ODDS = { side: "LONG", op: null };

function initOdds() {
  const s = state.symbol;
  const halt = (state.suspensions || []).find(x => x.active && x.symbol === String(s.symbol).toUpperCase().replace(/\.(JK|HK|SS|SZ)$/, ""));
  ODDS.op = Odds.operability(s.market, state.accounts, { ...(state.symInfo || {}), suspended: halt || null }, s.symbol);
  $$("#oddsSide button").forEach(b => {
    const o = ODDS.op[b.dataset.side === "LONG" ? "long" : "short"];
    // 参考市场两边都能看（仅参考）；做空不可操作时禁用按钮，理由放在 title 和下方提示里
    b.disabled = b.dataset.side === "SHORT" && !o.ok;
    b.title = o.reasons.join("；");
  });
  ODDS.side = "LONG";                             // 默认做多
  $$("#oddsSide button").forEach(b => b.classList.toggle("active", b.dataset.side === ODDS.side));
  $("#oddsStop").value = ""; $("#oddsTarget").value = "";
  renderOdds();
}

function oddsParams(side) {
  const v = id => { const x = parseFloat($(id).value); return x > 0 ? x / 100 : null; };
  return { side, horizon: parseInt($("#oddsH").value, 10), stop: v("#oddsStop"), target: v("#oddsTarget") };
}

function oddsCtx() {
  const info = state.symInfo || {};
  const dy = info.div_yield == null ? 0 : Number(info.div_yield) / 100;
  return { market: state.symbol.market, symbol: state.symbol.symbol, info, divYield: dy };
}

function syncOddsAccounts() {
  const op = ODDS.op[ODDS.side === "LONG" ? "long" : "short"];
  const ids = op.accounts.length ? op.accounts : [];
  const prev = $("#oddsAcct").value;
  const opts = state.accounts.filter(a => ids.includes(a.id));
  $("#oddsAcct").innerHTML = opts.length
    ? opts.map(a => `<option value="${a.id}">${a.name} · 权益 ${money(a.equity_usd)}</option>`).join("")
    : `<option value="">（无可用账户，按合并权益估算）</option>`;
  if (opts.some(a => a.id === prev)) $("#oddsAcct").value = prev;
}

const VERDICT = { positive: ["正期望", "ok"], negative: ["负期望", "danger"], flat: ["不显著", "warn"] };
const pc = (v, d = 1) => v == null ? "—" : (v * 100).toFixed(d) + "%";
const spc = (v, d = 2) => v == null ? "—" : (v >= 0 ? "+" : "") + (v * 100).toFixed(d) + "%";

function renderOdds() {
  if (!state.symbol || !ODDS.op) return;
  const bars = state.symBars || [];
  const side = ODDS.side;
  const op = ODDS.op[side === "LONG" ? "long" : "short"];
  syncOddsAccounts();
  const lvl = { ok: "ok", warn: "warn", danger: "danger", off: "info" };
  const head = side === "LONG"
    ? (op.ok ? chip("可做多", "ok") : chip("做多仅参考", "info"))
    : (op.ok ? chip(op.level === "ok" ? "可做空" : "可做空（有条件）", lvl[op.level]) : chip("不可做空", "danger"));
  const other = ODDS.op[side === "LONG" ? "short" : "long"];
  $("#oddsOp").innerHTML = head + op.reasons.map(r => chip(r, lvl[op.level] === "ok" ? "info" : lvl[op.level])).join("")
    + (side === "LONG" && !other.ok ? chip("做空不可用：" + other.reasons[0], "info") : "");

  const ctx = oddsCtx();
  const r = Odds.analyze(bars, oddsParams(side), ctx);
  if (r.error) {
    $("#oddsHint").textContent = r.error;
    $("#oddsKpis").innerHTML = ""; $("#oddsSize").innerHTML = ""; $("#oddsCompare").innerHTML = "";
    return;
  }
  ODDS.last = r;
  if (r.warnings && r.warnings.length) {
    $("#oddsOp").innerHTML += r.warnings.map(w => chip(w, "danger")).join("");
  }
  if (!$("#oddsStop").value) $("#oddsStop").placeholder = (r.stop * 100).toFixed(1) + "（自动）";
  if (!$("#oddsTarget").value) $("#oddsTarget").placeholder = (r.target * 100).toFixed(1) + "（自动）";
  $("#oddsHint").textContent = `基于 ${r.bars} 个交易日（至 ${r.last}）· 波动尺度 ${pc(r.atr, 2)} · 历史权重 ${(r.weightHist * 100).toFixed(0)}%`
    + (op.ok ? "" : " · 当前方向不可操作，数字仅供参考");
  const [vt, vc] = VERDICT[r.verdict];
  const kp = [
    ["止盈先到", pc(r.pWin), `+${pc(r.target)} · 历史 ${pc(r.hist.pWin)}（95% ${pc(r.hist.ci[0], 0)}–${pc(r.hist.ci[1], 0)}）/ 模拟 ${pc(r.mc.pWin)}`, "up"],
    ["止损先到", pc(r.pLoss), `−${pc(r.stop)} · 历史 ${pc(r.hist.pLoss)} / 模拟 ${pc(r.mc.pLoss)}`, "down"],
    ["到期未触发", pc(r.pTime), `平均 ${spc(r.timeRet)}（${r.horizon} 日后平仓）`, ""],
    ["每笔净期望", spc(r.evNet), `${chip(vt, vc)} 毛 ${spc(r.evGross)} − 成本 ${pc(r.cost, 2)} · 标准误 ${pc(r.se, 2)}`, signCls(r.evNet)],
    ["胜率 vs 盈亏平衡", `${pc(r.pWin / Math.max(1e-9, r.pWin + r.pLoss))} / ${pc(r.breakeven)}`, `赔率 ${r.payoff.toFixed(2)} · 优势 ${spc(r.edge, 1)}`, signCls(r.edge)],
    ["凯利 / 半凯利", r.kelly > 0 ? `${pc(r.kelly)} / ${pc(r.halfKelly)}` : "不下注", r.kelly > 0 ? "以账户权益计的最优仓位上限" : "条件胜率不足以覆盖赔率", r.kelly > 0 ? "" : "down"],
  ];
  $("#oddsKpis").innerHTML = kp.map(([k, v, s, cls]) =>
    `<div class="kpi"><div class="k">${k}</div><div class="v ${cls}">${v}</div><div class="s">${s}</div></div>`).join("")
    + `<div class="kpi" style="grid-column:1/-1"><div class="k">结局分布（单笔收益 5% / 50% / 95% 分位：${spc(r.p05, 1)} / ${spc(r.p50, 1)} / ${spc(r.p95, 1)}；平均持有 ${r.days.toFixed(1)} 天）</div>
        <div class="odds-bar"><i style="width:${r.pWin * 100}%;background:var(--green)"></i><i style="width:${r.pTime * 100}%;background:#59708f"></i><i style="width:${r.pLoss * 100}%;background:var(--red)"></i></div></div>`;

  // 输赢面：按单笔风险反推仓位
  const acct = state.accounts.find(a => a.id === $("#oddsAcct").value);
  const equity = acct ? acct.equity_usd : state.accounts.reduce((s, a) => s + (a.status === "active" ? a.equity_usd || 0 : 0), 0);
  const raw = (state.symInfo && state.symInfo.raw) || {};
  const price = bars.length ? bars[bars.length - 1].c : Number(raw.currentPrice);
  const ccy = raw.currency || { US: "USD", HK: "HKD", ID: "IDR", CN: "CNY" }[state.symbol.market] || "USD";
  const fx = (state.fx && state.fx[ccy]) || 1;
  const m = Odds.MARKETS[state.symbol.market] || {};
  const caps = [{ usd: equity * 0.30, label: "单票集中度 30%" }];
  if (acct && !acct.margin_enabled) caps.push({ usd: Math.max(0, acct.cash_usd || 0), label: "现金户可用现金" });
  const sz = Odds.sizing(r, { equityUsd: equity, riskPct: (parseFloat($("#oddsRisk").value) || 2) / 100, price, fx, lot: m.lot, caps });
  ODDS.size = sz;
  if (sz) {
    const lotNote = m.lot ? `每手 ${m.lot} 股` : "港股每手股数因股而异，下单前按券商每手取整";
    const cells = [
      ["建议数量", `${nf0.format(sz.qty)} 股`, `${side === "LONG" ? "买入" : "卖空"} @ ${num(price, decimals(ccy))} ${ccy} · ${lotNote}`],
      ["名义金额", money(sz.notionalUsd), `占所选账户权益 ${pc(sz.weightOfEquity)} · 受「${sz.boundBy}」约束`],
      ["若止盈", `<span class="up">${signed(sz.winUsd)}</span>`, `概率 ${pc(r.pWin)}`],
      ["若止损", `<span class="down">${signed(sz.lossUsd)}</span>`, `概率 ${pc(r.pLoss)} · 风险预算 ${money(sz.riskUsd)}（跳空可能更多）`],
      ["若到期平仓", `<span class="${signCls(sz.timeUsd)}">${signed(sz.timeUsd)}</span>`, `概率 ${pc(r.pTime)}（平均情形）`],
      ["期望金额 / 笔", `<span class="${signCls(sz.evUsd)}">${signed(sz.evUsd)}</span>`, `做 10 笔约 ${signed(sz.evUsd * 10)}`],
    ];
    $("#oddsSize").innerHTML = sz.qty > 0 ? cells.map(([k, v, s]) =>
      `<div class="cell"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${s}</div></div>`).join("")
      : `<div class="cell"><div class="k">输赢面</div><div class="v">不足 1 手</div><div class="s">按 ${$("#oddsRisk").value}% 风险与当前止损，买不起最小单位</div></div>`;
  } else { $("#oddsSize").innerHTML = ""; }

  // 多空对照（同一组参数）
  const rows = ["LONG", "SHORT"].map(sd => {
    const o = ODDS.op[sd === "LONG" ? "long" : "short"];
    const x = sd === side ? r : Odds.analyze(bars, { ...oddsParams(sd) }, ctx);
    if (x.error) return "";
    const [t, c] = VERDICT[x.verdict];
    return `<tr class="${sd === side ? "active-row" : ""}"><td>${sd === "LONG" ? "做多" : "做空"}${o.ok ? "" : ' <span class="chip info tag-mini">不可操作 · 仅参考</span>'}</td>
      <td class="num up">${pc(x.pWin)}</td><td class="num down">${pc(x.pLoss)}</td><td class="num">${pc(x.pTime)}</td>
      <td class="num">${pc(x.breakeven)}</td><td class="num">${pc(x.cost, 2)}</td>
      <td class="num ${signCls(x.evNet)}">${spc(x.evNet)}</td><td>${chip(t, c)}</td></tr>`;
  }).join("");
  $("#oddsCompare").innerHTML = `<thead><tr><th>方向（同参数）</th><th class="num">止盈先到</th><th class="num">止损先到</th>
    <th class="num">到期</th><th class="num">盈亏平衡</th><th class="num">成本</th><th class="num">净期望/笔</th><th>判定</th></tr></thead><tbody>${rows}</tbody>`;
}

$$("#oddsSide button").forEach(b => b.addEventListener("click", () => {
  if (b.disabled) return;
  ODDS.side = b.dataset.side;
  $$("#oddsSide button").forEach(x => x.classList.toggle("active", x === b));
  renderOdds();
}));
["#oddsH", "#oddsStop", "#oddsTarget", "#oddsRisk", "#oddsAcct"].forEach(id =>
  $(id).addEventListener("change", () => renderOdds()));
$("#oddsAuto").addEventListener("click", () => { $("#oddsStop").value = ""; $("#oddsTarget").value = ""; renderOdds(); });
$("#oddsPlan").addEventListener("click", async () => {
  const r = ODDS.last, sz = ODDS.size;
  if (!r || !sz || !sz.qty) { $("#oddsPlanOut").textContent = "先算出仓位再记"; return; }
  try {
    await api("/api/plans/log", { method: "POST", body: JSON.stringify({
      account: $("#oddsAcct").value, symbol: state.symbol.symbol, side: r.side, qty: sz.qty,
      note: `持有 ${r.horizon} 日 · 止损 ${pc(r.stop)} · 止盈 ${pc(r.target)} · 胜率 ${pc(r.pWin)} · 净期望 ${spc(r.evNet)}`,
      verdict: r.verdict }) });
    $("#oddsPlanOut").textContent = "已记为计划：3 天内同代码成交会被判为计划内";
  } catch (e) { $("#oddsPlanOut").textContent = window.ST_STATIC ? "静态站只读：请在本机服务上记录计划" : "记录失败：" + e.message; }
});

$("#watchBtn").addEventListener("click", async () => {
  if (!state.symbol) return;
  try {
    await api("/api/watchlist", {
      method: "POST",
      body: JSON.stringify({ symbol: state.symbol.symbol.replace(/\.(HK|JK|SS|SZ)/, ""), market: state.symbol.market }),
    });
    await loadWatch();
    setStatus("已加入观察池");
  } catch (e) { banner("加入失败：" + e.message); }
});

$("#simBtn").addEventListener("click", async () => {
  if (!state.symbol) return;
  const account = $("#simAccount").value;
  const qty = parseFloat($("#simQty").value || "0");
  try {
    const r = await api("/api/simulate", {
      method: "POST",
      body: JSON.stringify({ account, symbol: state.symbol.symbol, qty }),
    });
    $("#simOut").innerHTML = `
      <div>${r.symbol} × ${num(r.qty, 0)} @ ${num(r.price, decimals(r.ccy))} ${r.ccy}</div>
      <div>新增市值 <b>$${nf.format(r.add_usd)}</b> · 占合并组合 ${r.weight_before == null ? "—" : (r.weight_before * 100).toFixed(2) + "%"}</div>
      <div>该市场持仓将变为 $${nf.format(r.market_value_after_usd)}</div>
      <div class="muted">${r.cash_note}</div>`;
  } catch (e) { $("#simOut").innerHTML = `<span class="down">${e.message}</span>`; }
});

/* ---------- 筛选 ---------- */
$("#screenForm").addEventListener("submit", async e => {
  e.preventDefault();
  await runScreen();
});

function buildScreenParams() {
  const f = new FormData($("#screenForm"));
  const markets = $$('input[name=market]:checked').map(x => x.value).join(",");
  const params = new URLSearchParams({ markets_q: markets || "US,HK,ID", allow_missing: $("#allowMissing").checked ? "true" : "false" });
  [["pe_max", "pe_max"], ["pb_max", "pb_max"], ["div_min", "div_min"],
   ["roe_min", "roe_min"], ["mcap_min", "mcap_min"], ["price_max", "price_max"]].forEach(([n, p]) => {
    const v = f.get(n);
    if (v !== null && v !== "") params.set(p, v);
  });
  return params;
}

async function runScreen() {
  const params = buildScreenParams();
  state.lastScreenQuery = params.toString();
  setStatus("筛选中…");
  try {
    const r = await api("/api/screen?" + state.lastScreenQuery);
    renderScreen(r);
    setStatus(r.rules && r.rules.length ? `命中 ${r.matched} / 可评估 ${r.evaluated}` : `未设条件 · 列出 ${r.evaluated} 只`);
  } catch (e) { banner("筛选失败：" + e.message); }
}

$("#exportBtn").addEventListener("click", () => {
  const q = state.lastScreenQuery || buildScreenParams().toString();
  const a = document.createElement("a");
  a.href = "/api/screen/export.csv?" + q;
  a.download = "st-screen.csv";
  document.body.appendChild(a);
  a.click();
  setTimeout(() => a.remove(), 0);
});

function fmtMcap(v, ccy) {
  if (v == null) return "—";
  if (v >= 1e12) return (v / 1e12).toFixed(2) + "T";
  if (v >= 1e9) return (v / 1e9).toFixed(1) + "B";
  return (v / 1e6).toFixed(1) + "M";
}

function renderScreen(r) {
  const cov = r.coverage || { fields: {} };
  const rulesCount = (r.rules || []).length;
  $("#coverageHint").textContent = rulesCount
    ? `股票池 ${r.coverage?.total || 0} 只 · 命中 ${r.matched} / 可评估 ${r.evaluated}`
    : `股票池 ${r.coverage?.total || 0} 只 · 未设条件，按市场列出`;
  const covHtml = Object.entries(cov.fields || {}).map(([k, v]) =>
    `<span>${({ pe: "PE", pb: "PB", div_yield: "股息率", roe: "ROE", mcap: "市值", price: "价格" })[k]} 覆盖 ${v.pct}%</span>`).join("");
  const warm = r.warm || {};
  const warmNote = warm.running ? `预热中 ${warm.done}/${warm.total}` : (warm.total ? `缓存 ${warm.done}/${warm.total}` : "尚未预热");
  $("#screenOut").innerHTML = `
    <div class="coverage">${covHtml}<span>${warmNote}</span></div>
    ${r.rows.length ? `<div class="table-wrap"><table class="grid"><thead>
      <tr><th>代码</th><th>名称</th><th>市场</th><th class="num">价格</th><th class="num">PE</th>
      <th class="num">PB</th><th class="num">股息率</th><th class="num">ROE</th><th class="num">市值</th>${rulesCount ? '<th class="num">命中</th>' : ""}</tr>
    </thead><tbody>${r.rows.map(x => `<tr>
      <td class="sym">${x.symbol}</td><td>${x.name || "—"}</td>
      <td>${x.market_name}${x.tradable ? "" : ' <span class="chip ref">参考</span>'}</td>
      <td class="num">${num(x.price, decimals(x.ccy))}</td>
      <td class="num">${x.pe == null ? (x.pe_note ? `<span title="${x.pe_note}">—</span>` : "—") : num(x.pe, 2)}</td>
      <td class="num">${x.pb == null ? (x.pb_note ? `<span title="${x.pb_note}">—</span>` : "—") : num(x.pb, 2)}</td>
      <td class="num">${x.div_yield == null ? "—" : num(x.div_yield, 2) + "%"}</td>
      <td class="num">${x.roe == null ? "—" : num(x.roe, 2) + "%"}</td>
      <td class="num">${fmtMcap(x.mcap)}${x.mcap != null && x.ccy ? ' <span class="unit">' + x.ccy + "</span>" : ""}</td>${rulesCount ? `<td class="num">${x.hits}</td>` : ""}</tr>`).join("")}</tbody></table></div>`
    : `<div class="muted" style="padding:8px">没有满足条件的标的。若刚启动，先点「预热数据」把基本面拉一遍。</div>`}
    <div class="hint" style="margin-top:8px">${r.note || ""}</div>`;
}

$("#warmBtn").addEventListener("click", async () => {
  try {
    const s = await api("/api/screen/warm", { method: "POST" });
    $("#warmStatus").textContent = `预热中 ${s.done}/${s.total}`;
    if (state.warmTimer) clearInterval(state.warmTimer);
    state.warmTimer = setInterval(async () => {
      const st = await api("/api/screen/warm/status");
      $("#warmStatus").textContent = st.running ? `预热中 ${st.done}/${st.total}` : `完成 ${st.done}/${st.total}（失败 ${st.errors}）`;
      if (!st.running) { clearInterval(state.warmTimer); state.warmTimer = null; runScreen(); }
    }, 2000);
  } catch (e) { banner("预热失败：" + e.message); }
});

/* ---------- 观察池 ---------- */
async function loadWatch() {
  try {
    const rows = await api("/api/watchlist");
    $("#watchList").innerHTML = rows.length ? rows.map(r => `
      <div class="res-item">
        <span class="sym">${r.symbol}</span>
        <span class="nm">${r.note || ""}</span>
        <span class="mk">${r.created_at || ""}</span>
        <button class="btn-mini" data-del="${r.symbol}">移除</button>
      </div>`).join("") : `<div class="muted" style="padding:6px">观察池为空。搜到感兴趣的标的，点「加入观察池」。</div>`;
    $$("[data-del]").forEach(b => b.addEventListener("click", async () => {
      await api("/api/watchlist/" + encodeURIComponent(b.dataset.del), { method: "DELETE" });
      loadWatch();
    }));
  } catch (e) { /* 静默 */ }
}

window.addEventListener("resize", () => {
  [state.chartNav, state.chartMkt, state.chartSym, state.chartPnl, state.chartBridge].forEach(c => c && c.resize());
});

/* ============ 持仓增 / 改 / 删 ============ */
let editingId = null;
let lastCheck = null;
let confirmArmed = false;
let checkTimer = null;

function resetCheckUI() {
  lastCheck = null;
  confirmArmed = false;
  $("#fCheck").innerHTML = "";
  $("#posModalSave").textContent = "保存";
}

function scheduleCheck() {
  clearTimeout(checkTimer);
  checkTimer = setTimeout(runCheck, 450);
}

async function runCheck() {
  const symbol = $("#fSymbol").value.trim().toUpperCase();
  const qty = parseFloat($("#fQty").value || "0");
  const cost = parseFloat($("#fCost").value || "0");
  if (!symbol || !(qty > 0) || !(cost > 0)) { $("#fCheck").innerHTML = ""; lastCheck = null; return; }
  const body = {
    account: editingId ? (state.posRows.find(r => r.id === editingId) || {}).account : $("#fAccount").value,
    symbol, side: $("#fSide").value, qty, avg_cost: cost,
  };
  if (editingId) body.exclude_id = editingId;
  try {
    const res = await api("/api/positions/check", { method: "POST", body: JSON.stringify(body) });
    lastCheck = res;
    confirmArmed = false;
    $("#posModalSave").textContent = res.requires_confirm ? "确认超限保存" : "保存";
    const lv = { pass: "ok", warn: "warn", danger: "danger" };
    $("#fCheck").innerHTML = `
      <div class="check-head">纪律预检 · 名义 ${res.notional_usd.toLocaleString()} · 账本权益将变为 ${res.equity_after.toLocaleString()} · 总敞口 ${res.leverage_after.toFixed(2)}x</div>
      ${(res.checks || []).map(c => `<div class="check-row ${c.level}">
        <span class="chip ${lv[c.level] || "info"}">${c.level === "pass" ? "通过" : c.level === "warn" ? "超限" : "失效"}</span>
        <span>${c.text}</span></div>`).join("")}`;
  } catch (e) {
    $("#fCheck").innerHTML = `<div class="check-row danger"><span class="chip danger">失效</span><span>${e.message}</span></div>`;
    lastCheck = null;
  }
}

function openPosModal(row) {
  editingId = row ? row.id : null;
  resetCheckUI();
  $("#posModalTitle").textContent = row ? `修改持仓 · ${row.symbol}` : "新增持仓";
  $("#fErr").textContent = "";
  const active = state.accounts.filter(a => a.status === "active");
  $("#fAccount").innerHTML = active.map(a => `<option value="${a.id}">${a.name}（${a.markets.join("/")}）</option>`).join("");
  if (row) {
    $("#fAccount").value = row.account;
    $("#fAccount").disabled = true;
    $("#fSymbol").value = row.symbol || "";
    $("#fName").value = row.name || "";
    $("#fSide").value = row.side || "LONG";
    $("#fQty").value = row.qty ?? "";
    $("#fCost").value = row.avg_cost ?? "";
    $("#fOpen").value = (row.price_asof || "").slice(0, 10) || "";
    $("#fNote").value = row.note || "";
    $("#fTip").textContent = `当前现价 ${money(row.price, row.ccy)} · 市值 ${money(row.value_native, row.ccy)} · 权重 ${pct(row.weight, 1)}`;
  } else {
    $("#fAccount").disabled = false;
    $("#fSymbol").value = "";
    $("#fName").value = "";
    $("#fSide").value = "LONG";
    $("#fQty").value = "";
    $("#fCost").value = "";
    $("#fOpen").value = new Date().toISOString().slice(0, 10);
    $("#fNote").value = "";
    $("#fTip").textContent = "新增会立即计入组合权益与权重（现金不变，相当于建仓金额由保证金/自有资金承担）。";
  }
  $("#posModal").classList.remove("hidden");
  if (!row) setTimeout(() => $("#fSymbol").focus(), 30);
  else setTimeout(scheduleCheck, 60);
}

function closePosModal() { $("#posModal").classList.add("hidden"); editingId = null; resetCheckUI(); }

["fSymbol", "fQty", "fCost", "fSide", "fAccount"].forEach(id => {
  const el = $("#" + id);
  el.addEventListener("input", scheduleCheck);
  el.addEventListener("change", scheduleCheck);
});

$("#addPosBtn").addEventListener("click", () => openPosModal(null));
$("#posModalClose").addEventListener("click", closePosModal);
$("#posModalCancel").addEventListener("click", closePosModal);
$("#posModal").addEventListener("click", e => { if (e.target.id === "posModal") closePosModal(); });
$("#posModalSave").addEventListener("click", async () => {
  if (lastCheck && lastCheck.requires_confirm && !confirmArmed) {
    confirmArmed = true;
    $("#posModalSave").textContent = "仍要保存（已超纪律）";
    $("#fErr").textContent = "预检有「失效」项，再点一次才会写入。";
    return;
  }
  const payload = {
    account: $("#fAccount").value,
    symbol: $("#fSymbol").value.trim().toUpperCase(),
    name: $("#fName").value.trim(),
    side: $("#fSide").value,
    qty: parseFloat($("#fQty").value || "0"),
    avg_cost: parseFloat($("#fCost").value || "0"),
    opened_at: $("#fOpen").value || undefined,
    note: $("#fNote").value,
  };
  $("#fErr").textContent = "";
  const wasEdit = !!editingId;
  try {
    if (wasEdit) {
      delete payload.account;
      await api("/api/positions/" + encodeURIComponent(editingId), { method: "PUT", body: JSON.stringify(payload) });
    } else {
      await api("/api/positions", { method: "POST", body: JSON.stringify(payload) });
    }
    closePosModal();
    await loadPortfolio();
    setStatus(wasEdit ? "已修改持仓" : "已新增持仓");
  } catch (e) { $("#fErr").textContent = e.message; }
});

$("#posTable tbody").addEventListener("click", async e => {
  const priceBtn = e.target.closest("[data-price]");
  const editBtn = e.target.closest("[data-edit]");
  const delBtn = e.target.closest("[data-delpos]");
  if (priceBtn) {
    const row = state.posRows.find(r => r.id === priceBtn.dataset.price);
    if (row) openPriceModal(row);
    return;
  }
  if (editBtn) {
    const row = state.posRows.find(r => r.id === editBtn.dataset.edit);
    if (row) openPosModal(row);
    return;
  }
  if (delBtn) {
    const sym = delBtn.dataset.sym || "该持仓";
    if (!confirm(`删除 ${sym} 这一行？删除后立即从权益与权重里剔除（原始行不保留，可重新新增）。`)) return;
    try {
      await api("/api/positions/" + encodeURIComponent(delBtn.dataset.delpos), { method: "DELETE" });
      await loadPortfolio();
      setStatus("已删除持仓");
    } catch (err) { banner("删除失败：" + err.message); }
  }
});

/* ============ 手动定价 ============ */
let pricingRow = null;

function openPriceModal(row) {
  pricingRow = row;
  $("#pSymbol").textContent = `手动定价 · ${row.symbol} ${row.name || ""}`;
  $("#pPrice").value = row.price ?? "";
  $("#pNote").value = "";
  $("#pErr").textContent = "";
  $("#pClear").style.display = row.price_source === "manual" ? "" : "none";
  $("#pTip").textContent = `当前来源：${{ manual: "手动", live: "实时", close: "收盘价", st: "台账价", none: "无价" }[row.price_source] || row.price_source}（${row.price_asof || "—"}）· 币种 ${row.ccy}。保存后该标的的市值、盈亏、权重、风控全部按新价格重算，直到清除。`;
  $("#priceModal").classList.remove("hidden");
  setTimeout(() => $("#pPrice").focus(), 30);
}

function closePriceModal() {
  $("#priceModal").classList.add("hidden");
  pricingRow = null;
}

$("#pClose").addEventListener("click", closePriceModal);
$("#pCancel").addEventListener("click", closePriceModal);
$("#priceModal").addEventListener("click", e => { if (e.target.id === "priceModal") closePriceModal(); });

$("#pSave").addEventListener("click", async () => {
  if (!pricingRow) return;
  const price = parseFloat($("#pPrice").value || "NaN");
  if (!(price > 0)) { $("#pErr").textContent = "请输入大于 0 的价格"; return; }
  const symLabel = pricingRow.symbol;
  try {
    await api("/api/prices/manual", {
      method: "POST",
      body: JSON.stringify({
        symbol: pricingRow.symbol, market: pricingRow.market,
        price, note: $("#pNote").value.trim(),
      }),
    });
    closePriceModal();
    await loadPortfolio();
    setStatus(`已手动定价 ${symLabel}`);
  } catch (e) { $("#pErr").textContent = "保存失败：" + e.message; }
});

$("#pClear").addEventListener("click", async () => {
  if (!pricingRow) return;
  try {
    await api(`/api/prices/manual?symbol=${encodeURIComponent(pricingRow.symbol)}&market_code=${encodeURIComponent(pricingRow.market || "")}`,
      { method: "DELETE" });
    closePriceModal();
    await loadPortfolio();
    setStatus("已清除手动价，恢复自动取价");
  } catch (e) { $("#pErr").textContent = "清除失败：" + e.message; }
});

$("#pPrice").addEventListener("keydown", e => { if (e.key === "Enter") $("#pSave").click(); });

/* ============ 分析页 ============ */
const LEVEL_TXT = { danger: "高", warn: "中", info: "提示" };

/* ================= 交易关键指标 ================= */
let mxFlowOffset = 0;

const nf2 = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
function money2(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return (v < 0 ? "−" : "") + "$" + nf2.format(Math.abs(v));
}
function signed2(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return (v > 0 ? "+" : v < 0 ? "−" : "") + "$" + nf2.format(Math.abs(v));
}

function mxCcyTag(a) {
  return a.id === "futu_main" ? "USD · 券商流水" : (a.id === "poems_sg" ? "USD 结算 · SG 活跃（2 期单据）" : "IDR · 印尼活跃");
}

function renderMetrics(m) {
  const ov = m.overall || {};
  const accs = m.accounts || [];
  const recon = m.recon || {};
  const futu = accs.find(a => a.id === "futu_main") || {};
  const sg = accs.find(a => a.id === "poems_sg") || {};
  const pi = accs.find(a => a.id === "poems_id") || {};
  const br = m.pnl_bridge || {};

  const warnCnt = (m.recon_rows || []).filter(r => r.level !== "ok").length;
  $("#mxHint").textContent =
    `${ov.start || "—"} → ${ov.end || "—"} · ${ov.years || 0} 年 · 三账户各自独立结算 · 对账 ${warnCnt} 项待解释`;

  // Hero：每一项都只指向一个口径，绝不把三个账户的不同口径相加后当「总数」
  const hero = [
    ["三账户累计盈亏", `${signed(br.verified)}`,
      `富途 ${signed(futu.lifetime_usd)} · SG ${signed(sg.lifetime_usd)} · ID ${signed(pi.lifetime_usd)}`,
      signCls(br.verified || 0)],
    ["你的记忆（只作方向）", `${signed(br.memory)}`,
      `与三账户合计差 ${signed(br.gap)} · 逐项拆解见下方「亏损差额拆解」`,
      "warn"],
    ["交易期间", `${ov.years || 0} 年`, `${ov.start || "—"} → ${ov.end || "—"} · ${nf0.format(ov.days || 0)} 天`, ""],
    ["平仓 / 事件笔数", nf0.format(ov.closed_trades || 0),
      `富途 ${nf0.format(futu.trade_events || 0)} 事件 · SG ${nf0.format(sg.closed_trades || 0)} 批次 · ID ${nf0.format(pi.closed_trades || 0)} 批次`, ""],
    ["富途净外部投入（全历史）", money2(futu.net_external_usd),
      `存入 ${money2(futu.deposit_usd)} · 取出 ${money2(futu.withdraw_usd)} · 其他 ${money2(futu.other_inflow_usd)}（内部迁移不算入金）`, ""],
    ["平均持仓（SG / ID）",
      `${sg.avg_hold_days == null ? "—" : num(sg.avg_hold_days, 1)} / ${pi.avg_hold_days == null ? "—" : num(pi.avg_hold_days, 1)} 天`,
      "分账户计算，不合并；富途事件只记平仓日、无开仓日", ""],
  ];
  $("#mxHero").innerHTML = hero.map(([k, v, s, cls]) => `
    <div class="kpi"><div class="k">${k}</div><div class="v ${cls}">${v}</div><div class="s">${s}</div></div>`).join("");

  const realizedLabel = { futu_main: "已实现（综合户事件）", poems_sg: "已实现（旧户台账）", poems_id: "已实现（平仓批次）" };
  $("#mxAccounts").innerHTML = accs.map(a => {
    const life = a.lifetime_usd;
    const rows = [
      ["交易期间", `${a.start || "—"} → ${a.end || "—"}`, `${nf0.format(a.days || 0)} 天`],
      ["笔数", a.closed_trades ? `${nf0.format(a.closed_trades)} 笔平仓` : `${nf0.format(a.trade_events || 0)} 笔平仓`,
        `胜率 ${a.win_rate == null ? "—" : pct(a.win_rate, 1)}`],
      [realizedLabel[a.id] || "已实现", a.realized_usd == null ? "—" : signed(a.realized_usd),
        a.id === "poems_sg" && a.realized_detail_usd ? `逐笔毛口径 ${signed(a.realized_detail_usd)}（含费用差）` : "仅平仓口径，与左侧累计不同源"],
      ["出入金", a.net_external_usd == null ? "台账未记" : `净 ${signed(a.net_external_usd)}`,
        a.deposit_usd == null ? "无流水" : `入 ${money2(a.deposit_usd)} / 出 ${money2(a.withdraw_usd)}`],
      ["持仓时长", a.avg_hold_days == null ? "缺开仓日" : `${num(a.avg_hold_days, 1)} 天`,
        a.avg_hold_days == null ? "事件只记平仓日" : "平均值"],
      ["回报率", a.avg_month_return == null ? (a.capital_weighted_annual == null ? "—" : pct(a.capital_weighted_annual, 1) + " / 年") : pct(a.avg_month_return, 2) + " / 月",
        a.annual_return == null ? "资金加权口径" : pct(a.annual_return, 1) + " / 年" + (a.return_basis ? ` · ${a.return_basis}` : "")],
    ];
    const zero = !(a.closed_trades || a.trade_events || a.net_external_usd);
    const lv = { ok: "ok", warn: "warn", danger: "off" }[a.level] || "info";
    const lb = { ok: "凭证完整", warn: "口径注意", danger: "对不上" }[a.level] || "";
    const segs = (a.segments || []).map(s => `<div class="mx-seg"><span>${s.k}</span>
      <b class="${s.v >= 0 ? "up" : "down"}">${signed(s.v)}</b></div>`).join("");
    return `<div class="mx-acc ${zero ? "muted" : ""}">
      <div class="mx-top"><span class="mx-name">${a.name}${lb ? " " + chip(lb, lv) : ""}</span>
        <span class="mx-period">${mxCcyTag(a)}</span></div>
      <div class="mx-basis">${a.lifetime_basis || ""}</div>
      <div class="mx-big ${signCls(life || 0)}">${life == null ? "—" : signed(life)}<small>全历史累计</small></div>
      <div class="mx-rows">${rows.map(([k, v, s]) => `<div><span>${k}</span><b>${v}<span class="muted"> · ${s}</span></b></div>`).join("")}</div>
      <div class="mx-segs">${segs}</div>
      <div class="mx-tags">${(a.tags || []).map(t => chip(`${t.k} ${t.v}`, "tag-mini " + (t.k.includes("缺") ? "warn" : "info"))).join("")}</div>
    </div>`;
  }).join("");

  $("#mxRecon").querySelector("tbody").innerHTML = (m.recon_rows || []).map(r => `
    <tr><td>${r.acct ? `<span class="muted">${r.acct} · </span>` : ""}${r.item} ${chip({ ok: "通过", warn: "待解释", danger: "差异大" }[r.level] || r.level, r.level === "ok" ? "ok" : r.level)}<div class="mx-note-mob">${r.note}</div></td>
      <td>${r.broker}</td><td>${r.ledger}</td>
      <td class="num ${r.level === "danger" ? "down" : ""}">${r.diff}</td>
      <td class="mx-note-col">${r.note}</td></tr>`).join("");

  const st = m.statement || {};
  $("#mxBridgeTag").textContent = `三账户 ${signed(br.verified || 0)} · 记忆 ${signed(br.memory || 0)} · 差 ${signed(br.gap || 0)}`;
  $("#mxBridge").querySelector("tbody").innerHTML = (br.rows || []).map(r => {
    const lv = { ok: "ok", warn: "warn", danger: "off", ref: "info" }[r.level] || "info";
    const lb = { ok: "凭证完整", warn: "口径注意", danger: "对不上", ref: "合计" }[r.level] || r.level;
    if (r.grp) {
      const cls = r.level === "ref" ? "grp-ref" : "grp";
      return `<tr class="${cls}"><td>${r.k} ${chip(lb, lv)}<div class="mx-note-mob">${r.n || ""}</div></td>
        <td class="num ${r.v < 0 ? "down" : "up"}">${signed(r.v)}</td><td class="mx-note-col">${r.n}</td></tr>`;
    }
    return `<tr class="sub"><td>${r.k} ${chip(lb, lv)}<div class="mx-note-mob">${r.n || ""}</div></td>
      <td class="num ${r.v < 0 ? "down" : "up"}">${signed(r.v)}</td><td class="mx-note-col">${r.n}</td></tr>`;
  }).join("");
  if ($("#mxBridgeNote")) {
    $("#mxBridgeNote").innerHTML = (br.coverage || []).map(c => `<span>${c}</span>`).join("");
  }

  const gb = m.gap_bridge || { rows: [] };
  if ($("#mxGap")) {
    const KIND = { ok: ["已核实", "ok"], warn: ["口径外", "warn"], ref: ["参照", "info"],
                   none: ["账本外", "off"], gap: ["无凭证", "off"] };
    $("#mxGap").querySelector("tbody").innerHTML = (gb.rows || []).map(r => {
      const [lb, lv] = KIND[r.kind] || ["", "info"];
      const amt = r.v == null ? "—" : signed(r.v);
      const cls = (r.kind === "ref") ? "grp-ref" : (r.kind === "none" || r.kind === "gap") ? "sub" : "";
      return `<tr class="${cls}"><td>${r.k}<div class="mx-note-mob">${r.n}</div></td>
        <td class="num ${r.v == null ? "" : (r.v < 0 ? "down" : "up")}">${amt}</td>
        <td><span class="chip tag-mini ${lv}">${lb}</span></td>
        <td class="mx-note-col">${r.n}</td></tr>`;
    }).join("");
    if ($("#mxGapTag")) {
      $("#mxGapTag").textContent =
        `账簿 ${signed(gb.verified || 0)} · 记忆 ${signed(gb.memory || 0)} · 无凭证 ${signed(gb.gap || 0)}`;
    }
  }
  renderWaterfall(br);
  const buckets = [
    ["外部存入", st.deposit?.usd, "银行转存", "in"],
    ["外部取出", st.withdraw?.usd, "银行转取", "out"],
    ["同号资产迁移/换汇", st.migration?.usd, "综合户内部 USD/HKD 互转净额（非入金）", st.migration?.usd >= 0 ? "in" : "out"],
    ["交易净额", st.trading_net?.usd, `成交 ${nf0.format(st.trade_count || 0)} 笔（买卖+费用）`, st.trading_net?.usd >= 0 ? "in" : "out"],
    ["股息与税", st.income?.usd, "现金分红 - 预扣税", st.income?.usd >= 0 ? "in" : "out"],
    ["利息/融券", st.cost?.usd, "融资利息 + 融券费", "out"],
    ["基金申赎", st.fund_flow?.usd, "货币基金", st.fund_flow?.usd >= 0 ? "in" : "out"],
    ["期末现金", recon.cash_broker_usd, `${(recon.cash_broker_asof || "").slice(0, 10)} 余额`, "in"],
  ];
  const maxAbs = Math.max(...buckets.map(b => Math.abs(b[1] || 0)), 1);
  $("#mxBuckets").innerHTML = buckets.map(([k, v, s, dir]) => `
    <div class="mx-bucket"><div class="bk">${k}</div>
      <div class="bv ${v == null ? "" : (v >= 0 ? "up" : "down")}">${signed2(v)}</div>
      <div class="bs">${s}</div>
      <div class="mx-bar"><i class="${dir === "out" ? "neg" : ""}" style="width:${Math.min(100, Math.abs(v || 0) / maxAbs * 100)}%"></i></div>
    </div>`).join("");

  $("#mxStTag").textContent = `富途 综合户 · ${st.rows ? nf0.format(st.rows) : 0} 行 · ${(st.period_start || "").slice(0, 10)} 起`;
  const api = m.recon_api || {};
  if ($("#mxApiTag")) {
    if (api.rows) {
      $("#mxApiTag").textContent = `API 直连 · ${api.rows.toLocaleString()} 行 · 同步 ${api.generated_at.slice(5, 16)}`;
      $("#mxApiTag").style.display = "";
    } else {
      $("#mxApiTag").style.display = "none";
    }
  }
  loadFlows(true);
}

async function loadFlows(reset) {
  if (reset) mxFlowOffset = 0;
  try {
    const r = await api(`/api/statement/rows?limit=50&offset=${mxFlowOffset}`);
    const tb = $("#mxFlows").querySelector("tbody");
    const html = r.rows.map(x => `<tr>
      <td>${(x.occurred_at || "").slice(5, 16)}</td>
      <td>${x.trade_type}${x.symbol && x.symbol !== "--" ? `<span class="fx">${x.symbol}</span>` : ""}</td>
      <td class="num ${x.amount >= 0 ? "up" : "down"}">${x.ccy === "USD" ? signed2(x.amount) : signed(x.amount, x.ccy)}</td>
      <td class="num">${nf2.format(x.balance)}</td><td>${x.ccy}</td></tr>`).join("");
    tb.innerHTML = reset ? html : tb.innerHTML + html;
    mxFlowOffset += r.rows.length;
    $("#mxFlowHint").textContent = `倒序 · 已载 ${mxFlowOffset} / ${nf0.format(r.total)} 条`;
    $("#mxFlowMore").style.display = mxFlowOffset >= r.total ? "none" : "";
  } catch (e) { $("#mxFlowHint").textContent = "流水载入失败： " + e.message; }
}

/* ============ 交易历程 · 风格时间线 ============ */
const STORY_COLORS = ["#4f8cff", "#2ee6a8", "#ffc857", "#a78bfa", "#ff8f5e", "#5ec8e8", "#ef9ac0", "#9bd35f"];
function storyColor(key) {
  const i = Math.max(0, parseInt(String(key || "p1").slice(1), 10) - 1);
  return STORY_COLORS[i % STORY_COLORS.length];
}

function storyUnitHint(p) {
  if (p.trades_kind === "平仓批次") return `${nf0.format(p.trades)} 平仓批次`;
  const ac = (p.account_counts || []).filter(x => x.n)
    .map(x => `${x.name}${x.sub ? "·" + x.sub : ""} ${nf0.format(x.n)}`).join(" · ");
  return ac || `${nf0.format(p.trades)} 笔`;
}

function storyResult(p) {
  if (p.realized_usd != null) {
    const cls = p.realized_usd >= 0 ? "ok" : "danger";
    return `<span class="chip ${cls}" style="font-size:12px;padding:3px 9px">已实现 ${signed(p.realized_usd)}</span>` +
      `<span class="muted">胜率 ${p.win_rate == null ? "—" : pct(p.win_rate, 1)} · 中位持有 ${p.hold_median == null ? "—" : p.hold_median + " 天"}</span>` +
      (p.quality_note ? `<span class="muted">· ${p.quality_note}</span>` : "");
  }
  return `<span class="chip warn" style="font-size:12px;padding:3px 9px">阶段盈亏不可细分</span>` +
    `<span class="muted">${p.realized_hint || p.realized_kind}</span>`;
}

function renderStory(s) {
  if (!s || !s.phases || !$("#storyPhases")) return;
  const sm = s.summary || {};
  $("#storyHint").textContent = `${sm.start} → ${sm.end} · ${sm.months} 个月（活跃 ${sm.active_months}）· 金额 USD`;
  const kpis = [
    ["成交笔数", nf0.format(sm.trades || 0), `另有 SG 旧户 ${nf0.format(sm.sg_lots || 0)} 条平仓批次`],
    ["峰值月份", sm.peak_month || "—", `单月 ${nf0.format(sm.peak_units || 0)} 笔（含批次）`],
    ["平均单笔", money2(sm.avg_ticket_usd), `累计成交 ${money2(sm.turnover_usd)}`],
    ["交易费用", money2(sm.fees_usd), `${num(sm.fee_bp, 1)} bp / 成交额`],
    ["中位持有", sm.hold_median == null ? "—" : sm.hold_median + " 天", "只算有开平仓日期的批次"],
    ["覆盖标的", nf0.format(sm.symbols || 0), "按代码去重（SG 旧户无代码）"],
  ];
  $("#storyKpis").innerHTML = kpis.map(([k, v, sub]) =>
    `<div class="kpi"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${sub}</div></div>`).join("");

  $("#storyPhases").innerHTML = s.phases.map((p, i) => {
    const c = storyColor(p.key);
    const tag = (p.accounts || []).map(a => chip(a, "info tag-mini")).join(" ");
    const metrics = [
      ["频率", `${num(p.trades_per_month, 0)} 笔/月`, storyUnitHint(p)],
      ["单笔", p.avg_ticket_usd == null ? "—" : money2(p.avg_ticket_usd), `成交额 ${money2(p.turnover_usd)}`],
      ["集中度", p.symbols == null ? "无代码" : `${nf0.format(p.symbols)} 个标的`,
        p.top3_share == null ? "批次表无标的字段" : `前三占 ${pct(p.top3_share, 0)}`],
      ["费用", `${num(p.fee_bp, 1)} bp`, `$${nf0.format(p.fees_usd)} · 活跃 ${nf0.format(p.active_days)} 天`],
    ];
    return `<div class="tl-item" style="--c:${c}">
      <div class="tl-rail"><span class="tl-dot">${String(i + 1).padStart(2, "0")}</span></div>
      <div class="tl-card">
        <div class="tl-head">
          <div><b>${p.title}</b> <span class="muted" style="font-size:11px">${tag}</span></div>
          <div class="tl-span">${p.span_label} · ${p.months} 个月</div>
        </div>
        <p class="tl-behavior">${p.behavior}</p>
        <div class="tl-metrics">${metrics.map(([k, v, sub]) =>
          `<div><span>${k}</span><b>${v}</b><i>${sub}</i></div>`).join("")}</div>
        <div class="tl-result">${storyResult(p)}</div>
      </div>
    </div>`;
  }).join("");
  $("#storyNotes").textContent = (s.notes || []).join(" ");

  const el = $("#storyChart");
  if (!el) return;
  if (!state.chartStory) state.chartStory = echarts.init(el);
  const xs = s.monthly.map(m => m.m);
  const data = s.monthly.map(m => ({
    value: m.units,
    itemStyle: { color: storyColor(m.phase), borderRadius: [3, 3, 0, 0] },
    m,
  }));
  const bands = s.phases.map(p => {
    const idx = s.monthly.map((m, i) => (m.phase === p.key ? i : -1)).filter(i => i >= 0);
    if (!idx.length) return null;
    const first = idx[0], last = idx[idx.length - 1];
    return [
      { xAxis: xs[first], itemStyle: { color: storyColor(p.key) + "16" } },
      { xAxis: xs[Math.min(last + 1, xs.length - 1)] },
    ];
  }).filter(Boolean);
  state.chartStory.setOption({
    grid: { left: 8, right: 12, top: 14, bottom: 8, containLabel: true },
    tooltip: {
      trigger: "axis", backgroundColor: "#0f1622", borderColor: "#1f2a3a", textStyle: { color: "#e6edf7" },
      formatter: (ps) => {
        const d = (ps[0] || {}).data || {};
        const m = d.m || {};
        const ph = s.phases.find(p => p.key === m.phase);
        const per = m.units ? (m.turnover_usd / m.units) : 0;
        return `<b>${m.m}</b> · ${ph ? ph.title : "空窗"}<br/>成交 ${nf0.format(m.units)} 笔`
          + (m.lots ? `（批次 ${m.lots}）` : "")
          + `<br/>成交额 ${money2(m.turnover_usd)} · 单笔 ${money2(per)}`
          + (m.symbols ? ` · ${m.symbols} 个标的` : "");
      },
    },
    xAxis: {
      type: "category", data: xs, boundaryGap: true,
      axisLine: { lineStyle: { color: "#1f2a3a" } },
      axisLabel: { color: "#5f6f88", fontSize: 10, interval: 11, formatter: (v) => v.slice(0, 4) },
      axisTick: { show: false },
    },
    yAxis: {
      type: "value", splitLine: { lineStyle: { color: "#182233" } },
      axisLabel: { color: "#5f6f88", fontSize: 10 },
    },
    series: [{
      type: "bar", data, barMaxWidth: 9,
      markArea: { silent: true, data: bands, label: { show: false } },
    }],
  }, true);
  state.chartStory.resize();
}

async function loadStory(force) {
  if (!$("#storyPhases")) return;
  try {
    const s = await api("/api/story", force ? { cache: "no-store" } : {});
    renderStory(s);
  } catch (e) {
    $("#storyHint").textContent = "时间线载入失败：" + e.message;
  }
}

async function loadMetrics(force) {
  $("#mxHint").textContent = "重算中…";
  try {
    const m = await api("/api/metrics", force ? { cache: "no-store" } : {});
    renderMetrics(m);
  } catch (e) {
    $("#mxHint").textContent = "指标载入失败：" + e.message;
    banner("指标载入失败：" + e.message);
  }
}

async function loadPoems(force) {
  try {
    const p = await api("/api/poems", force ? { cache: "no-store" } : {});
    renderPoems(p);
  } catch (e) {
    $("#pmTag").textContent = "台账载入失败：" + e.message;
  }
}

function renderPoems(p) {
  if (!p || p.error) { $("#pmTag").textContent = "POEMS 台账缺失"; return; }
  const v = p.valuation || {}, fl = p.flows || {}, mf = p.mf || {};
  const trs = p.trades || [], lots = p.closed_lots || [];
  const realized = lots.reduce((s, c) => s + (c.pnl || 0), 0);
  const wins = lots.filter(c => (c.pnl || 0) > 0).length;
  const winRate = lots.length ? wins / lots.length : null;
  $("#pmTag").textContent = `${p.meta.poems_id} · ${p.meta.ccy} · ${lots.length} 个平仓批次`;

  const hero = [
    ["交易期间", `${(p.period || "").includes("→") ? p.period.split("→")[1].trim() : "—"} 为止`, p.period || "", ""],
    ["成交笔数", nf0.format(trs.length), `买入 ${trs.filter(t => t.side === "B").length} · 卖出 ${trs.filter(t => t.side === "S").length}（单侧）`, ""],
    ["已实现盈亏", nf0.format(realized), `胜率 ${winRate == null ? "—" : pct(winRate, 1)} · ${lots.length} 个批次`, signCls(realized)],
    ["账户现金", nf0.format(v.cash_idr || 0), "9-30 对账 + 10–11 月成交净额", ""],
    ["货币基金", nf0.format(mf.units || 0) + " 份", `NAV ${num(mf.nav, 2)} · ${(mf.period_end || "").slice(0, 7)}`, ""],
    ["账户总资产", nf0.format(v.total_idr || 0), `股票 ${nf0.format(v.stocks_idr || 0)} + 基金 ${nf0.format(v.mf_idr || 0)}（IDR）`, ""],
  ];
  $("#pmHero").innerHTML = hero.map(([k, val, sub, cls]) => `
    <div class="kpi"><div class="k">${k}</div><div class="v ${cls}">${val}</div><div class="s">${sub}</div></div>`).join("");

  const pos = p.positions || [];
  $("#pmPosHint").textContent = `${pos.length} 行 · 现价随行情刷新`;
  $("#pmPos tbody").innerHTML = pos.map(r => `
    <tr><td>${r.symbol.replace(".JK", "")} <span class="muted">${(r.name || "").slice(0, 14)}</span></td>
      <td class="num">${nf0.format(r.qty)}</td>
      <td class="num">${num(r.avg_cost, 2)}</td>
      <td class="num">${num(r.price, 2)}</td>
      <td class="num">${nf0.format(r.value_native || 0)}</td>
      <td class="num ${(r.pnl_native || 0) >= 0 ? "up" : "down"}">${nf0.format(r.pnl_native || 0)}</td>
      <td>${chip(r.price_source === "live" ? "实时" : r.price_source === "manual" ? "人工" : r.price_source === "close" ? "收盘" : "台账", "tag-mini info")}</td></tr>`).join("");

  $("#pmTr tbody").innerHTML = trs.slice(-10).reverse().map(t => `
    <tr><td>${t.date}</td>
      <td>${chip(t.side === "B" ? "买入" : "卖出", "tag-mini " + (t.side === "B" ? "info" : "ok"))}</td>
      <td>${t.code}</td><td class="num">${nf0.format(t.qty)}</td>
      <td class="num">${num(t.price, 2)}</td>
      <td class="num ${t.net >= 0 ? "up" : "down"}">${nf0.format(t.net)}</td></tr>`).join("");

  $("#pmMonth tbody").innerHTML = (p.monthly || []).filter(m => m.cash != null || (m.holdings || []).length || m.tc_trades).slice(-9).map(m => {
    const held = (m.holdings || []).length;
    return `<tr><td>${(m.period_end || "").slice(0, 7)}</td>
      <td class="num">${m.cash == null ? "—" : nf0.format(m.cash)}</td>
      <td class="num">${held}</td>
      <td class="num">${nf0.format(m.tc_trades || 0)}</td>
      <td class="num">${m.deposit ? nf0.format(m.deposit) : "—"}</td>
      <td class="num">${m.withdraw ? nf0.format(m.withdraw) : "—"}</td>
      <td class="num">${m.dividend ? nf0.format(m.dividend) : "—"}</td></tr>`;
  }).join("");

  $("#pmChecks").innerHTML = (p.checks || []).map(c =>
    `<span class="chip ${c.status === "ok" ? "ok" : c.status === "warn" ? "warn" : "danger"}">${c.item}：${c.note}</span>`).join("");

  const st = $("#pmBtn");
  if (st) st.dataset.ready = "1";
}

async function loadPoemsSg(force) {
  try {
    const p = await api("/api/poems/sg", force ? { cache: "no-store" } : {});
    renderPoemsSg(p);
  } catch (e) {
    $("#psTag").textContent = "SG 月结单载入失败：" + e.message;
  }
}

function renderPoemsSg(p) {
  if (!p || p.error) { $("#psTag").textContent = "POEMS SG 台账缺失"; return; }
  const cur = p.current || {}, v = p.valuation || {}, dv = p.dividends || {};
  const mf = cur.mmf || {}, cash = cur.cash || {};
  $("#psTag").textContent = `${p.meta.acct_no} · ${p.meta.ac_type} · ${p.meta.docs || 0} 份单据`;

  const eq = cur.equities || [];
  const hero = [
    ["账户权益", money(v.total_usd || 0), `${nf0.format(v.total_sgd || 0)} SGD · ${cur.as_of || ""}`, ""],
    ["持仓市值", money(v.stocks_usd || 0), eq.length ? `${nf0.format(eq[0].qty)} 股 ${eq[0].symbol}（实时价）` : "无股票持仓", ""],
    ["现金", money(v.cash_usd || 0), `${cash.ccy || "USD"} · 月结单期末`, ""],
    ["货币基金", nf0.format(mf.units || 0) + " 份", `NAV ${num(mf.nav, 4)} · ${money(mf.value_usd || 0)}`, ""],
    ["2025 股息", money((dv.totals || {}).net_usd || 0), `税前 ${money((dv.totals || {}).gross_usd || 0)} · 预扣 30%`, ""],
    ["单据覆盖", `${p.meta.docs || 0} 份`, p.meta.gap || "", "warn"],
  ];
  $("#psHero").innerHTML = hero.map(([k, val, sub, cls]) => `
    <div class="kpi"><div class="k">${k}</div><div class="v ${cls}">${val}</div><div class="s">${sub}</div></div>`).join("");

  const pos = p.positions || [];
  $("#psPosHint").textContent = `${pos.length} 行 · ${cur.as_of || ""} 月结单`;
  $("#psPos tbody").innerHTML = pos.map(r => `
    <tr><td>${r.symbol.replace(".SG", "")} <span class="muted">${(r.name || "").slice(0, 18)}</span></td>
      <td class="num">${num(r.qty, 4)}</td>
      <td class="num">${num(r.avg_cost, 4)}</td>
      <td class="num">${num(r.price, 4)}</td>
      <td class="num">${nf0.format(r.value_usd || 0)}</td>
      <td class="num ${(r.pnl_usd || 0) >= 0 ? "up" : "down"}">${nf0.format(r.pnl_usd || 0)}</td>
      <td>${chip(r.price_source === "live" ? "实时" : r.price_source === "manual" ? "人工" : r.price_source === "close" ? "收盘" : "台账", "tag-mini info")}</td></tr>`).join("");

  const snaps = p.snapshots || [];
  if (snaps.length >= 2) {
    const a = snaps[0], b = snaps[snaps.length - 1];
    const ea = a.equities[0], eb = b.equities[0];
    const ta = a.cash.amount + a.mmf.value_usd + ea.mv_usd;
    const tb = b.cash.amount + b.mmf.value_usd + eb.mv_usd;
    const line = (label, x, y, fmt) => {
      const d = (y || 0) - (x || 0);
      return `<tr><td>${label}</td><td class="num">${fmt(x)}</td><td class="num">${fmt(y)}</td>
        <td class="num ${d >= 0 ? "up" : "down"}">${d >= 0 ? "+" : ""}${fmt(d)}</td></tr>`;
    };
    $("#psSnap tbody").innerHTML = [
      line("现金 USD", a.cash.amount, b.cash.amount, x => num(x, 2)),
      line("基金 USD", a.mmf.value_usd, b.mmf.value_usd, x => num(x, 2)),
      line("SQQQ 股数", ea.qty, eb.qty, x => nf0.format(x)),
      line("SQQQ 市值 USD", ea.mv_usd, eb.mv_usd, x => nf0.format(x)),
      line("合计 USD", ta, tb, x => num(x, 2)),
      line("合计 SGD（对账单口径）", a.total.mv_sgd, b.total.mv_sgd, x => nf0.format(x)),
      line("未实现盈亏 SGD", a.total.unreal_sgd, b.total.unreal_sgd, x => nf0.format(x)),
    ].join("");
  }

  const rows = dv.rows || [];
  $("#psDivHint").textContent = dv.totals
    ? `${rows.length} 笔 · 净入账 ${money(dv.totals.credited_usd)}（${nf0.format(dv.totals.credited_sgd)} SGD）`
    : "—";
  $("#psDiv tbody").innerHTML = rows.map(r => `
    <tr><td>${r.pay_date}</td><td>SQQQ</td>
      <td class="num">${nf0.format(r.shares)}</td>
      <td class="num">${num(r.rate, 6)}</td>
      <td class="num">${num(r.gross, 2)}</td>
      <td class="num down">−${num(r.tax, 2)}</td>
      <td class="num up">${num(r.credited_usd, 2)}</td></tr>`).join("");

  $("#psChecks").innerHTML = (p.checks || []).map(c =>
    `<span class="chip ${c.status === "ok" ? "ok" : c.status === "warn" ? "warn" : "danger"}">${c.k}：${c.detail}</span>`).join("");

  const btn = $("#psBtn");
  if (btn) btn.dataset.ready = "1";
}

async function loadInsights() {
  setStatus("分析中…");
  try {
    const [ins, hyg, disc] = await Promise.all([
      api("/api/insights"), api("/api/hygiene"), api("/api/discipline")]);
    loadMetrics();
    loadStory();
    loadPoems();
    loadPoemsSg();
    loadAttribution();
    renderHygiene(hyg);
    renderTimeline(ins.timeline);
    renderProfile(ins.profile);
    renderDiscipline(disc);
    renderActions(ins.actions);
    renderRisks(ins.risks);
    setStatus("分析完成 · " + (ins.as_of || "").slice(11));
  } catch (e) { banner("分析失败：" + e.message); }
}

/* ============ 状态灯：纪律 / 同步新鲜度 / 计划外交易 ============ */
async function loadAlerts() {
  const get = p => api(p).catch(() => null);
  const [disc, sync, plan] = await Promise.all([get("/api/discipline"), get("/api/sync/status"), get("/api/plans")]);
  let meta = null;
  if (window.ST_STATIC) {
    try { meta = await (await fetch("snapshot-meta.json?t=" + Date.now(), { cache: "no-store" })).json(); } catch (e) { /* 忽略 */ }
  }
  renderAlerts(disc, sync, plan, meta);
}

function renderAlerts(disc, sync, plan, meta) {
  const rows = [];
  // 1) 数据新鲜度：静态站按快照生成时间算（导出时的 age 到了浏览器里已经过时）
  let ageH = sync ? sync.age_hours : null;
  let when = sync && sync.last ? (sync.last.last_ok_at || sync.last.finished) : null;
  if (meta && meta.generated_at) {
    ageH = (Date.now() - new Date(meta.generated_at).getTime()) / 3600000;
    when = meta.generated_at;
  }
  const syncLights = ((sync && sync.lights) || []).filter(l => !(meta && /没有成功同步/.test(l.text)));
  if (ageH != null && ageH > 36) {
    syncLights.unshift({ level: "danger", text: `数据已 ${(ageH / 24).toFixed(1)} 天没有更新（最后成功 ${(when || "").slice(0, 16).replace("T", " ")}）` });
  }
  if (syncLights.length) {
    const lv = syncLights.some(l => l.level === "danger") ? "danger" : "warn";
    rows.push(`<div class="alert-row ${lv}"><span class="a-title">数据同步</span>
      <div class="a-items">${syncLights.map(l => chip(l.text, l.level)).join("")}</div></div>`);
  }
  // 2) 纪律：超限项逐条列出
  if (disc && disc.rules) {
    const bad = disc.rules.filter(r => r.status === "danger" || r.status === "warn")
      .sort((a, b) => (a.status === "danger" ? 0 : 1) - (b.status === "danger" ? 0 : 1));
    if (bad.length) {
      const lv = bad.some(r => r.status === "danger") ? "danger" : "warn";
      rows.push(`<div class="alert-row ${lv}"><span class="a-title">纪律红灯 ${bad.length} 项</span>
        <div class="a-items">${bad.map(r => chip(`${r.label}：${r.actual.split("（")[0]}（上限 ${r.limit}）`, r.status)).join("")}</div>
        <a class="a-link" href="#" data-goview="analysis">查看纪律检查 →</a></div>`);
    }
  }
  // 2b) 停牌持仓：按最后价记账，但卖不掉
  if (disc && disc.suspended && disc.suspended.length) {
    const tot = disc.equity_total || 0, h = disc.suspended_usd || 0;
    const sc = [0, 0.5, 1].map(k => `${k * 100}% → ${money(tot - h * (1 - k))}`).join(" · ");
    rows.push(`<div class="alert-row warn"><span class="a-title">停牌持仓</span>
      <div class="a-items">${disc.suspended.map(s => chip(`${s.symbol} 自 ${s.since || "?"} · ${money(s.value_usd)}`, "danger")).join("")}
      ${chip(`复牌估值情景（总权益）：${sc}`, "info")}${chip(`纪律检查按可交易权益 ${money(disc.equity)} 计`, "info")}</div></div>`);
  }
  // 3) 计划外交易
  if (plan && plan.unplanned) {
    rows.push(`<div class="alert-row warn"><span class="a-title">计划外成交 ${plan.unplanned} 笔</span>
      <div class="a-items">${chip(`自 ${(plan.since || "").slice(0, 10)} 起 ${plan.trades} 笔成交，计划内 ${plan.planned} 笔`, "info")}</div>
      <a class="a-link" href="#" data-goview="analysis">查看明细 →</a></div>`);
  }
  if (!rows.length) {
    const fresh = ageH == null ? "" : ` · 数据 ${ageH < 1 ? "1 小时内" : Math.round(ageH) + " 小时前"}更新`;
    rows.push(`<div class="alert-row"><span class="a-title">状态正常</span><span class="muted">纪律全部通过${fresh}</span></div>`);
  }
  const el = $("#alertStrip");
  el.innerHTML = rows.join("");
  $$("[data-goview]", el).forEach(a => a.addEventListener("click", e => { e.preventDefault(); goView(a.dataset.goview); }));
}

/* ============ 交易归因 ============ */
async function loadAttribution() {
  $("#attrHint").textContent = "计算中…（首次需拉指数行情，约 10–30 秒）";
  try {
    const [a, rv] = await Promise.all([api("/api/attribution"), api("/api/reviews").catch(() => null)]);
    renderAttribution(a);
    renderReviews(rv);
    $("#attrHint").textContent = "更新于 " + (a.as_of || "").slice(0, 16).replace("T", " ");
  } catch (e) {
    $("#attrHint").textContent = "载入失败：" + e.message;
  }
}

function attrTable(rows, head) {
  const pct0 = v => v == null ? "—" : (v * 100).toFixed(0) + "%";
  return `<table class="grid compact"><thead><tr><th>${head}</th><th class="num">笔数</th><th class="num">胜率</th>
    <th class="num">赔率</th><th class="num">期望/笔</th><th class="num">合计 USD</th></tr></thead><tbody>
    ${(rows || []).map(r => `<tr><td>${r.key}</td><td class="num">${r.n}</td><td class="num">${pct0(r.win_rate)}</td>
      <td class="num">${r.payoff == null ? "—" : r.payoff.toFixed(2)}</td>
      <td class="num ${signCls(r.expectancy)}">${r.expectancy == null ? "—" : signed2(r.expectancy)}</td>
      <td class="num ${signCls(r.pnl_usd)}">${signed2(r.pnl_usd)}</td></tr>`).join("")}</tbody></table>`;
}

function renderAttribution(a) {
  const bt = a.by_type || {};
  if (bt.error) {
    $("#attrGroups").innerHTML = `<p class="muted">归因计算失败：${bt.error}</p>`;
  } else {
    $("#attrFindings").innerHTML = (bt.findings || []).map(t => `<li>${t}</li>`).join("");
    const groups = [["direction", "方向"], ["instrument", "品种"], ["holding", "持有期"], ["market", "市场"], ["account", "账户"]];
    $("#attrGroups").innerHTML = groups.map(([k, t]) =>
      `<div class="attr-card"><h4>按${t}</h4>${attrTable(bt[k], t)}</div>`).join("");
    $("#attrCoverage").textContent = bt.coverage || "";
    const w = bt.worst_symbols || [];
    $("#attrWorst").innerHTML = `<thead><tr><th>代码</th><th class="num">笔数</th><th class="num">胜率</th>
      <th class="num">期望/笔</th><th class="num">合计 USD</th></tr></thead><tbody>${w.map(r =>
      `<tr><td>${r.key}</td><td class="num">${r.n}</td><td class="num">${(r.win_rate * 100).toFixed(0)}%</td>
       <td class="num ${signCls(r.expectancy)}">${signed2(r.expectancy)}</td>
       <td class="num ${signCls(r.pnl_usd)}">${signed2(r.pnl_usd)}</td></tr>`).join("")}</tbody>`;
  }

  const c = a.costs || {};
  if (!c.error) {
    const cats = Object.keys(c.by_category || {});
    $("#costHint").textContent = `合计成本 ${money2(c.total)} USD`;
    $("#costTable").innerHTML = `<thead><tr><th>年份</th>${cats.map(k => `<th class="num">${k}</th>`).join("")}
      <th class="num">成本合计</th><th class="num">可归因盈亏</th><th class="num">成本/|盈亏|</th></tr></thead><tbody>
      ${(c.years || []).map(y => `<tr><td>${y.year}</td>${cats.map(k => `<td class="num">${money2(y.costs[k] || 0)}</td>`).join("")}
        <td class="num down">${money2(y.total)}</td><td class="num ${signCls(y.pnl_attributable)}">${(!y.pnl_attributable && y.cost_vs_pnl == null) ? '<span class="muted" title="该年只有 6519/9461 段成交，无法逐笔归因">不可归因</span>' : signed2(y.pnl_attributable)}</td>
        <td class="num">${y.cost_vs_pnl == null ? "—" : (y.cost_vs_pnl * 100).toFixed(0) + "%"}</td></tr>`).join("")}</tbody>`;
    $("#costNote").textContent = c.note || "";
  } else { $("#costNote").textContent = "成本计算失败：" + c.error; }

  const b = a.benchmark || {};
  if (!b.error) {
    const items = [["净外部投入", money2(b.net_in_usd), `${b.flows} 笔存取，自 ${b.first || "—"}`, ""],
      ["富途实际权益", money2(b.futu_equity_usd), `盈亏 ${signed2(b.actual_pnl_usd)}`, signCls(b.actual_pnl_usd)]];
    (b.benchmarks || []).forEach(x => {
      if (x.value_usd == null) { items.push([`改买 ${x.symbol}`, "—", x.error || "无行情", ""]); return; }
      items.push([`改买 ${x.symbol}`, money2(x.value_usd), `盈亏 ${signed2(x.pnl_usd)} · 实际差 ${signed2(x.vs_actual_usd)}`, signCls(x.vs_actual_usd)]);
    });
    $("#benchKpis").innerHTML = items.map(([k, v, s, cls]) =>
      `<div class="kpi"><div class="k">${k}</div><div class="v">${v}</div><div class="s ${cls}">${s}</div></div>`).join("");
    $("#benchNote").textContent = b.note || "";
  } else { $("#benchNote").textContent = "基准对比失败：" + b.error; }

  const d = a.indonesia || {};
  if (!d.error) {
    const syms = d.stocks || [];
    const corr = (s) => { const i = syms.indexOf(s); return i < 0 ? [] : (d.corr_matrix || [])[i] || []; };
    $("#idTable").innerHTML = `<thead><tr><th>代码</th><th>类型</th><th class="num">数量</th><th class="num">价格 IDR</th>
      <th class="num">市值 USD</th><th class="num">权重</th><th class="num">与 IHSG 相关</th>${syms.map(s => `<th class="num">ρ ${s}</th>`).join("")}</tr></thead><tbody>
      ${(d.positions || []).map(r => `<tr><td>${r.symbol}</td><td>${r.kind}</td><td class="num">${nf0.format(r.qty)}</td>
        <td class="num">${r.price_idr == null ? "—" : nf.format(r.price_idr)}</td><td class="num">${money2(r.value_usd)}</td>
        <td class="num">${r.weight == null ? "—" : (r.weight * 100).toFixed(1) + "%"}</td>
        <td class="num">${r.corr_ihsg == null ? "—" : r.corr_ihsg.toFixed(2)}</td>
        ${syms.map((s, j) => { const v = corr(r.symbol)[j]; return `<td class="num">${v == null ? "" : v.toFixed(2)}</td>`; }).join("")}</tr>`).join("")}</tbody>`;
    const fx = d.fx_sensitivity || {};
    $("#idHint").textContent = `合计 ${money2(d.total_usd)} USD（含现金 ${nf0.format(d.cash_idr || 0)} IDR）`;
    $("#idNote").textContent = `IDR 贬值 5% → 折美元 ${signed2(fx.idr_minus_5pct_usd)}；贬值 10% → ${signed2(fx.idr_minus_10pct_usd)}。` +
      ` 股票部分年化波动 ${d.stock_vol_annual == null ? "—" : (d.stock_vol_annual * 100).toFixed(1) + "%"}` +
      `（IHSG ${d.ihsg_vol_annual == null ? "—" : (d.ihsg_vol_annual * 100).toFixed(1) + "%"}），beta ${d.beta_ihsg ?? "—"}。` + (d.note ? " " + d.note : "");
  } else { $("#idNote").textContent = "印尼仓位计算失败：" + d.error; }
}

const ACTION_CLS = { "开多": "ok", "加多": "ok", "开空": "danger", "加空": "danger", "反手空": "danger", "反手多": "ok" };
function renderReviews(rv) {
  if (!rv) { $("#planHint").textContent = "—"; $("#planTable").innerHTML = ""; $("#reviewKpis").innerHTML = ""; return; }
  const wk = rv.week || {}, mo = rv.month || {}, f = rv.fifo || {};
  const vtxt = { positive: "正期望", negative: "负期望", flat: "不显著" };
  const vcls = { positive: "ok", negative: "danger", flat: "warn" };
  const vs = o => Object.entries(o.verdicts || {}).map(([k, v]) => `${vtxt[k] || k} ${v}`).join(" · ") || "—";
  const fl = o => Object.entries(o.flags || {}).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${k} ${v}`).join(" · ") || "无";
  $("#planHint").textContent = `已复盘 ${rv.total} 笔` + (f.fills ? ` · 富途逐笔成交 ${f.fills} 笔（${(f.first_fill || "").slice(0, 10)} 起）` : " · 尚无逐笔成交数据（下次同步起采集）")
    + (f.position_diffs && Object.keys(f.position_diffs).length ? ` · ⚠️ FIFO 与券商持仓差 ${Object.keys(f.position_diffs).join("、")}` : "");
  const kp = [
    ["近 7 天成交", `${wk.trades || 0} 笔`, `开/加 ${wk.opens || 0} · 减/平 ${wk.closes || 0}`, ""],
    ["开仓时模型判定（7 天）", vs(wk), "负期望下单越少越好", ""],
    ["已实现（7 天）", signed2(wk.realized_pnl || 0), wk.close_win_rate == null ? "无平仓" : `平仓胜率 ${(wk.close_win_rate * 100).toFixed(0)}%`, signCls(wk.realized_pnl)],
    ["标记（7 天）", fl(wk), "", ""],
    ["近 30 天", `${mo.trades || 0} 笔 · 已实现 ${signed2(mo.realized_pnl || 0)}`, vs(mo), signCls(mo.realized_pnl)],
    ["计划内（30 天）", `${mo.planned || 0} / ${mo.opens || 0}`, "开/加仓前 3 天做过模拟或记计划", ""],
  ];
  $("#reviewKpis").innerHTML = kp.map(([k, v, s, cls]) => `<div class="kpi"><div class="k">${k}</div><div class="v ${cls}">${v}</div><div class="s">${s}</div></div>`).join("");
  const r = rv.recent || [];
  $("#planTable").innerHTML = r.length ? `<thead><tr><th>时间</th><th>代码</th><th>动作</th><th class="num">数量 @ 价格</th>
      <th>下单时判定</th><th class="num">止盈先到</th><th class="num">净期望</th><th class="num">已实现</th><th class="num">持有天数</th><th>标记</th></tr></thead><tbody>
    ${r.map(x => `<tr><td>${(x.filled_at || "").slice(0, 16)}</td><td class="sym">${x.symbol}</td>
      <td>${chip(x.action || "—", ACTION_CLS[x.action] || "info")}</td>
      <td class="num">${nf0.format(x.qty || 0)} @ ${num(x.price, 2)}</td>
      <td>${x.verdict ? chip(vtxt[x.verdict], vcls[x.verdict]) : '<span class="muted">—</span>'}</td>
      <td class="num">${x.p_win == null ? "—" : (x.p_win * 100).toFixed(1) + "%"}</td>
      <td class="num ${signCls(x.ev_net)}">${x.ev_net == null ? "—" : (x.ev_net >= 0 ? "+" : "") + (x.ev_net * 100).toFixed(2) + "%"}</td>
      <td class="num ${signCls(x.realized_pnl)}">${x.realized_pnl == null ? "—" : signed2(x.realized_pnl)}</td>
      <td class="num">${x.holding_days == null ? "—" : x.holding_days}</td>
      <td>${(x.flags || []).map(t => chip(t, t === "计划外" ? "info" : "warn")).join("")}${x.note ? `<span class="muted"> ${x.note}</span>` : ""}</td></tr>`).join("")}</tbody>`
    : `<tbody><tr><td class="muted">还没有复盘记录：下一次每日同步采集到富途逐笔成交后自动生成</td></tr></tbody>`;
}

function renderPlans(p) {
  if (!p) { $("#planHint").textContent = "—"; $("#planTable").innerHTML = ""; return; }
  $("#planHint").textContent = p.trades
    ? `自 ${(p.since || "").slice(0, 10)} 起 ${p.trades} 笔成交：计划内 ${p.planned} · 计划外 ${p.unplanned}（已记录计划 ${p.plans_logged} 次）`
    : `追踪自 ${(p.since || "尚未开始").slice(0, 10)}，还没有新成交（已记录计划 ${p.plans_logged} 次）`;
  const r = p.recent_unplanned || [];
  $("#planTable").innerHTML = r.length ? `<thead><tr><th>时间</th><th>类型</th><th>代码</th><th class="num">金额</th></tr></thead><tbody>
    ${r.map(x => `<tr><td>${(x.occurred_at || "").slice(0, 16)}</td><td>${x.trade_type}</td><td>${x.symbol}</td>
      <td class="num">${money2(x.amount)} ${x.ccy}</td></tr>`).join("")}</tbody>` : "";
}

function renderDiscipline(d) {
  const s = d.summary || {};
  $("#ruleHint").textContent =
    `通过 ${s.pass || 0} · 超限 ${s.warn || 0} · 失效 ${s.danger || 0}`;
  const txt = { pass: "通过", warn: "超限", danger: "失效", info: "提示" };
  $("#ruleList").innerHTML = (d.rules || []).map(r => `
    <div class="rule-row ${r.status}">
      <span class="chip ${r.status === "pass" ? "ok" : r.status}">${txt[r.status] || r.status}</span>
      <div class="r-body">
        <div class="r-title">${r.label}<span class="r-limit">上限 ${r.limit}</span></div>
        <div class="r-actual">${r.actual}</div>
        <div class="r-detail">${r.detail}</div>
      </div>
    </div>`).join("");
}

$("#ruleBtn").addEventListener("click", async () => {
  try {
    setStatus("纪律检查…");
    renderDiscipline(await api("/api/discipline"));
    setStatus("检查完成 · " + new Date().toTimeString().slice(0, 8));
  } catch (e) { banner("纪律检查失败：" + e.message); }
});

let hygRows = [];
let hygExpanded = false;

function renderHygiene(h) {
  const s = h.summary || {};
  const names = { closed_trades: "已平仓台账", trade_events: "成交事件", positions: "持仓" };
  $("#hygieneSummary").innerHTML = Object.entries(s).map(([t, v]) => {
    const total = (v.ok || 0) + (v.flag || 0) + (v.reject || 0);
    return `<div>${names[t] || t}：共 ${total} 行<b class="up">有效 ${v.ok || 0}</b>
      <b class="down">剔除 ${v.reject || 0}</b><b class="muted">可疑 ${v.flag || 0}</b></div>`;
  }).join("");
  $("#hygieneHint").textContent = `${h.flagged_count} 行被标记`;
  hygRows = (h.flagged || []).slice().sort((a, b) =>
    (a.quality === "reject" ? 0 : 1) - (b.quality === "reject" ? 0 : 1));
  hygExpanded = false;
  $("#hygToggle").textContent = `显示全部 ${hygRows.length} 行`;
  paintHygiene();
}

function paintHygiene() {
  const names = { closed_trades: "已平仓台账", trade_events: "成交事件", positions: "持仓" };
  const rows = hygExpanded ? hygRows : hygRows.slice(0, 10);
  $("#hygieneTable tbody").innerHTML = rows.length ? rows.map(r => `
    <tr>
      <td>${names[r.table] || r.table}</td>
      <td class="sym">${r.id}</td>
      <td>${r.quality === "reject" ? '<span class="chip off">剔除</span>' : '<span class="chip ref">可疑</span>'}</td>
      <td class="muted" style="white-space:normal">${r.note || ""}</td>
      <td>${r.account || ""}</td>
    </tr>`).join("") : `<tr><td colspan="5" class="muted">没有异常行</td></tr>`;
}

$("#hygToggle").addEventListener("click", () => {
  hygExpanded = !hygExpanded;
  $("#hygToggle").textContent = hygExpanded ? "只看前 10 行" : `显示全部 ${hygRows.length} 行`;
  paintHygiene();
});

function renderTimeline(tl) {
  const cards = (tl.phases || []).map(p => {
    const acc = (p.accounts || []).join(" + ");
    const top = (p.top_symbols || []).map(t => `${t.symbol} ${t.n} 笔`).join("、");
    return `<div class="phase">
      <div class="ph-top"><span class="ph-date">${p.start} → ${p.end} · ${p.months} 个月</span>
        <span class="chip">${acc}</span></div>
      <div class="ph-style">${p.style}</div>
      <div class="ph-rows">
        <div><span>交易笔数</span><b>${p.n}</b></div>
        <div><span>已实现盈亏</span><b class="${signCls(p.pnl_usd)}">${signed(p.pnl_usd)}</b></div>
        <div><span>胜率 / 赔率</span><b>${p.win_rate == null ? "—" : (p.win_rate * 100).toFixed(0) + "%"} / ${p.payoff == null ? "—" : p.payoff.toFixed(2)}</b></div>
        <div><span>平均持有</span><b>${p.avg_hold == null ? "无记录" : p.avg_hold + " 天"}</b></div>
        <div><span>杠杆 ETF 占比</span><b>${(p.levered_share * 100).toFixed(0)}%</b></div>
        <div><span>主要标的</span><b style="text-align:right">${top || "无代码台账"}</b></div>
      </div>
    </div>`;
  }).join("");
  $("#timelineCards").innerHTML = cards || `<div class="muted">没有可用的日期数据</div>`;

  if (!state.chartPnl) state.chartPnl = echarts.init($("#pnlChart"));
  const pts = tl.points || [];
  state.chartPnl.setOption({
    backgroundColor: "transparent",
    animation: false,
    tooltip: { trigger: "axis", formatter: p => {
      const d = pts[p[0].dataIndex];
      return `${d.month}<br/>已实现 ${signed(d.pnl_usd)}<br/>${d.n} 笔（赢 ${d.win} / 亏 ${d.loss}）`;
    } },
    grid: { left: 62, right: 20, top: 16, bottom: 40 },
    xAxis: { type: "category", data: pts.map(p => p.month), axisLabel: { color: "#5f6f88", fontSize: 10,
      interval: (i) => i % 6 === 0 || i === pts.length - 1 }, axisLine: { lineStyle: { color: "#1f2a3a" } } },
    yAxis: { type: "value", axisLabel: { color: "#5f6f88", fontSize: 10, formatter: v => (v / 1000).toFixed(0) + "k" },
      splitLine: { lineStyle: { color: "#17202e" } } },
    series: [{
      type: "bar", barWidth: "70%",
      data: pts.map(p => ({ value: toBase(p.pnl_usd), itemStyle: { color: p.pnl_usd < 0 ? "#ff6b6b" : "#2ee6a8" } })),
    }],
  }, true);
}

function renderProfile(p) {
  const items = [
    ["交易笔数", p.n_trades, `跨 ${p.active_months} 个有成交的月份`],
    ["月均笔数", p.per_month, "换手频率"],
    ["胜率", p.win_rate == null ? "—" : (p.win_rate * 100).toFixed(0) + "%", "按笔统计"],
    ["赔率", p.payoff == null ? "—" : p.payoff.toFixed(2), "平均盈利 / 平均亏损"],
    ["平均持有", p.avg_hold_days == null ? "无记录" : p.avg_hold_days + " 天", "仅 POEMS 台账有"],
    ["做多占比", p.long_share == null ? "—" : (p.long_share * 100).toFixed(0) + "%", "按平仓方向"],
    ["杠杆 ETF 笔数占比", (p.levered_share * 100).toFixed(0) + "%", `合计 ${signed(p.levered_pnl_usd)}`],
    ["最大单票集中", p.concentration == null ? "—" : (p.concentration * 100).toFixed(0) + "%", "笔数口径"],
  ];
  $("#profileCards").innerHTML = items.map(([k, v, s]) => `
    <div class="kpi"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${s}</div></div>`).join("");
  $("#profileNotes").innerHTML = (p.conclusion || []).map(t => `<li>${t}</li>`).join("") ||
    `<li class="muted">数据不足</li>`;
  $("#profileTable tbody").innerHTML = (p.top_symbols || []).concat(p.top_loss_symbols || [])
    .filter((v, i, a) => a.findIndex(x => x.symbol === v.symbol) === i)
    .map(s => `<tr><td class="sym">${s.symbol}</td><td class="num">${s.n}</td>
      <td class="num ${signCls(s.pnl_usd)}">${signed(s.pnl_usd)}</td>
      <td class="num">${(s.win_rate * 100).toFixed(0)}%</td>
      <td>${s.levered ? '<span class="chip ref">杠杆 ETF</span>' : "普通标的"}</td></tr>`).join("");
}

function renderActions(list) {
  $("#actionList").innerHTML = (list || []).map((a, i) => `
    <div class="action-item">
      <span class="step-no">${i + 1}</span>
      <div class="r-body">
        <div class="r-title">${a.step}</div>
        <div class="r-detail">${a.text}</div>
      </div>
    </div>`).join("") || `<div class="muted">当前没有待办动作</div>`;
}

function renderRisks(list) {
  $("#riskList").innerHTML = (list || []).map(r => `
    <div class="risk-item ${r.level}">
      <span class="chip ${r.level}">${LEVEL_TXT[r.level] || r.level}</span>
      <div class="r-body">
        <div class="r-title">${r.title}</div>
        <div class="r-detail">${r.detail}</div>
      </div>
    </div>`).join("") || `<div class="muted">没有识别到风险项</div>`;
}

$("#mxBtn").addEventListener("click", async () => {
  await loadMetrics(true);
  await loadStory(true);
  await loadPortfolio(true);
  setStatus("指标已重算，现金已按券商流水核对");
});
$("#mxFlowMore").addEventListener("click", () => loadFlows(false));

$("#pmBtn").addEventListener("click", async () => {
  try {
    setStatus("重导 POEMS 单据…");
    const r = await api("/api/poems/import", { method: "POST" });
    await Promise.all([loadPoems(true), loadMetrics(true), loadPortfolio()]);
    setStatus(`POEMS 已重导：${r.trades} 成交 / ${r.closed} 平仓批次 / ${r.positions} 持仓`);
  } catch (e) { banner("POEMS 重导失败：" + e.message); }
});
if (window.ST_STATIC) {
  const b = $("#pmBtn");
  b.disabled = true;
  b.textContent = "只读快照";
  b.title = "静态快照不支持写库，重导请在本机 8300 服务上执行";
}

$("#psBtn").addEventListener("click", async () => {
  try {
    setStatus("重导 POEMS SG 月结单…");
    const r = await api("/api/poems/sg/import", { method: "POST" });
    await Promise.all([loadPoemsSg(true), loadPoems(true), loadMetrics(true), loadPortfolio()]);
    setStatus(`POEMS SG 已重导：${r.positions} 持仓 / 现金 ${r.cash} / ${r.snapshots} 期`);
  } catch (e) { banner("POEMS SG 重导失败：" + e.message); }
});
if (window.ST_STATIC) {
  const b = $("#psBtn");
  if (b) { b.disabled = true; b.textContent = "只读快照"; b.title = "静态快照不支持写库，重导请在本机 8300 服务上执行"; }
}

$("#hygieneBtn").addEventListener("click", async () => {
  try {
    setStatus("重新体检…");
    await api("/api/hygiene/apply", { method: "POST" });
    await loadInsights();
    await loadPortfolio();
    setStatus("体检已应用");
  } catch (e) { banner("体检失败：" + e.message); }
});

document.addEventListener("DOMContentLoaded", () => {
  loadPortfolio();
  loadWatch();
  api("/api/meta").then(m => { $("#footMeta").textContent = `台账 ${m.generated_at} · rev ${m.revision}`; }).catch(() => {});
  const h = (location.hash || "").replace("#", "");
  if (["portfolio", "discover", "analysis", "risk"].includes(h)) goView(h);
});

/* 同一页面内改哈希（如 ?v=x#analysis）也要切视图 */
window.addEventListener("hashchange", () => {
  const h = (location.hash || "").replace("#", "");
  if (["portfolio", "discover", "analysis", "risk"].includes(h) && state.view !== h) goView(h);
});

/* ============ 风控页：盘面 / 逐仓 / 对冲 ============ */
let riskLoaded = false;
let riskBusy = false;

async function loadRisk(force) {
  if (riskBusy) return;
  if (riskLoaded && !force) return;
  riskBusy = true;
  setStatus("计算盘面与风控…（首次约 5–10 秒，之后缓存 30 分钟）");
  $("#riskAsOf").textContent = "计算中…";
  try {
    const r = await api("/api/risk");
    renderRisk(r);
    riskLoaded = true;
    setStatus("风控已更新 · " + (r.as_of || "").slice(11, 16));
  } catch (e) {
    banner("风控计算失败：" + e.message);
    $("#riskAsOf").textContent = "失败";
  } finally { riskBusy = false; }
}

function renderRisk(r) {
  const s = r.summary || {};
  $("#riskAsOf").textContent = `权益 ${money(s.equity)} · ${(r.as_of || "").slice(0, 16)}`;
  $("#riskKpis").innerHTML = [
    ["持仓数", s.positions ?? "—", ""],
    ["平均盈亏比", s.avg_rr ?? "—", "止损止盈结构"],
    ["平均首达概率", s.avg_prob != null ? pct(s.avg_prob, 1) : "—", "先碰止盈"],
    ["逐仓期望合计", signed(s.expectancy_usd), "按历史胜率"],
  ].map(([k, v, h]) => `<div class="kpi"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${h}</div></div>`).join("");

  /* 盘面 */
  $("#mktBoard").innerHTML = (r.board.markets || []).map(m => `
    <div class="mkt-card">
      <div class="mkt-head"><strong>${m.label}</strong>
        <span class="hint">${m.positions} 个持仓 · 敞口 ${moneyB(m.exposure_usd)} · 浮盈 ${signed(m.pnl_usd)}</span></div>
      ${m.indices.map(x => x.error ? `<div class="mkt-row muted">${x.name} · ${x.error}</div>` : `
        <div class="mkt-row">
          <span class="mk-name">${x.name}</span>
          <b class="${signCls(x.chg_pct)}">${num(x.price, 2)}</b>
          <span class="${signCls(x.chg_pct)}">${x.chg_pct > 0 ? "+" : ""}${num(x.chg_pct, 2)}%</span>
          <span class="muted small">vs200 ${x.vs200 > 0 ? "+" : ""}${num(x.vs200, 1)}%</span>
          <span class="muted small">距高 ${num(x.off_high, 1)}%</span>
          <span class="chip ${x.atr_pct >= 4 ? "warn" : "info"}">ATR ${num(x.atr_pct, 1)}%</span>
        </div>`).join("")}
    </div>`).join("");
  $("#mktNotes").innerHTML = (r.board.notes || []).map(n => `<li>${n}</li>`).join("");

  /* 逐仓 */
  const lv = r.levels || [];
  $("#lvlHint").textContent = `${lv.length} 个持仓 · 止盈止损按日线结构`;
  $("#lvlTable tbody").innerHTML = lv.map(x => {
    if (x.note && !x.stop) {
      return `<tr><td class="sym">${x.symbol}</td><td>${x.side === "SHORT" ? "空" : "多"}</td>
        <td colspan="11" class="muted">${x.note}</td></tr>`;
    }
    return `<tr>
      <td class="sym">${x.symbol}<div class="muted small">${x.name || ""}</div></td>
      <td>${x.side === "SHORT" ? '<span class="chip off">空</span>' : '<span class="chip on">多</span>'}</td>
      <td class="num">${num(x.qty, 0)}</td>
      <td class="num">${money(x.price, x.ccy)}</td>
      <td class="num ${x.atr_pct >= 0.04 ? "down" : ""}">${pct(x.atr_pct, 1)}</td>
      <td class="num down">${money(x.stop, x.ccy)}<div class="muted small">${pct(-x.stop_dist, 1)}</div></td>
      <td class="num up">${money(x.target, x.ccy)}<div class="muted small">+${pct(x.target_dist, 1)}</div></td>
      <td class="num"><b class="${x.rr >= 1.5 ? "up" : x.rr >= 1 ? "" : "down"}">${num(x.rr)}</b></td>
      <td class="num">${x.prob != null ? pct(x.prob, 1) : "—"}
        <div class="muted small">${x.hist_win != null ? "胜率 " + pct(x.hist_win, 0) + " · " + x.hist_n + " 笔"
          : "整体 " + pct(x.win_used, 0) + " · " + x.hist_n + " 笔"}</div></td>
      <td class="num ${signCls(x.exp_usd)}">${signed(x.exp_usd)}</td>
      <td>${x.note ? `<span class="chip ${x.exp_usd < 0 || x.rr < 1 ? "danger" : "warn"}">${x.note}</span>` : '<span class="muted">—</span>'}</td>
    </tr>`;
  }).join("") || `<tr><td colspan="13" class="muted">没有持仓</td></tr>`;

  /* 对冲 */
  const h = r.hedge || {};
  $("#hedgeCards").innerHTML = [
    ["净 beta 敞口", signed(h.net_beta_exposure), `≈ 权益 ${h.net_vs_equity}x`],
    ["权益", money(h.equity), "USD"],
    ["组合浮亏回本", pct(r.breakeven?.portfolio_need_pct || 0, 1), "按敞口同比例"],
    ["浮亏持仓", (r.breakeven?.losers || []).length + " 个", "见下表"],
  ].map(([k, v, e]) => `<div class="kpi"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${e}</div></div>`).join("");
  const w = $("#hedgeWarn");
  if (h.warning) { w.textContent = h.warning; w.classList.remove("hidden"); }
  else { w.classList.add("hidden"); }

  $("#hedgeTable tbody").innerHTML = (h.by_market || []).map(p => `
    <tr>
      <td>${p.market}</td>
      <td>${p.bench || "—"}</td>
      <td class="num ${signCls(p.net)}">${signed(p.net)}</td>
      <td>${p.hedge || "—"}</td>
      <td class="num">${p.hedge_shares ? `${p.side} ${Math.abs(p.hedge_shares)}` : "—"}</td>
      <td class="num">${p.hedge_notional ? money(p.hedge_notional) : "—"}</td>
      <td>${p.feasible === false ? '<span class="chip danger">不可执行</span>' : (p.hedge ? '<span class="chip on">可执行</span>' : '<span class="chip warn">只能减仓</span>')}
        ${p.note ? `<div class="muted small">${p.note}</div>` : ""}</td>
    </tr>`).join("") || `<tr><td colspan="7" class="muted">没有可计算 beta 的持仓</td></tr>`;

  $("#scenTable tbody").innerHTML = (h.scenarios || []).map(x => `
    <tr>
      <td>基准 ${x.shock > 0 ? "+" : ""}${pct(x.shock, 0)}</td>
      <td class="num ${signCls(x.unhedged)}">${signed(x.unhedged)}</td>
      <td class="num ${signCls(x.unhedged_pct)}">${x.unhedged_pct != null ? pct(x.unhedged_pct, 1) : "—"}</td>
      <td class="num">${signed(x.hedged)}</td>
      <td class="num muted">${signed(x.diff)}</td>
    </tr>`).join("");

  const be = r.breakeven || {};
  $("#beTable tbody").innerHTML = (be.losers || []).map(x => `
    <tr>
      <td class="sym">${x.symbol}<div class="muted small">${x.name || ""}</div></td>
      <td>${x.side === "SHORT" ? "空" : "多"}</td>
      <td class="num">${num(x.price, 3)}</td>
      <td class="num">${num(x.breakeven, 3)}</td>
      <td class="num ${x.pnl_usd < 0 ? "down" : "up"}">${x.need_pct > 0 ? `${x.need_dir} ${pct(x.need_pct, 1)}` : "已回本"}</td>
      <td class="num down">${signed(x.pnl_usd)}</td>
    </tr>`).join("") || `<tr><td colspan="6" class="muted">当前没有浮亏持仓</td></tr>`;
  $("#beNote").textContent = `组合浮亏 ${money(be.portfolio_unrealized)}，按敞口同比例回升需要 +${pct(be.portfolio_need_pct, 2)}。回本价按成本价（不含费用）算。`;
}

$("#riskRefresh")?.addEventListener("click", () => loadRisk(true));
