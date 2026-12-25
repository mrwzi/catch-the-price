"use strict";

// ------------------------------------------------------------ state
const state = { products: [], catalog_products: [], running: false, settings: {}, rates: { rates: { USD: 1 } }, editing: null };
let currentView = "overview";
let openGroupId = null;
const tabId = crypto.randomUUID();
let tabKey = null;
let tabRegistered = false;
const $ = (sel) => document.querySelector(sel);
let eventSource;
let refreshTimer;

const STATUS = {
  down: "▼ Price drop", up: "▲ Price up", same: "No change", new: "Tracking", pending: "Checking",
  noprice: "No price found", error: "Can't check", setup: "Reader needed", target: "🎯 Target hit", stock: "Back in stock",
};
const DEAL = { best: "★ Lowest yet", good: "Good deal", high: "Above usual" };
const MESSAGE_FIRST = new Set(["error", "setup", "noprice", "down", "up", "target", "stock", "pending"]);  // news beats insight

// ------------------------------------------------------------ helpers
async function api(path, options = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json.error || "Something went wrong");
  return json;
}
const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body || {}) });

function toast(text) {
  const el = $("#toast");
  el.textContent = text;
  el.classList.add("show");
  clearTimeout(el.timer);
  el.timer = setTimeout(() => el.classList.remove("show"), 2600);
}
const escape = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const hostOf = (url) => { try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; } };
const nameOf = (p) => p.title || hostOf(p.url);

// ------------------------------------------------------------ live currency
/** Convert an amount from one currency to the one chosen in "Show in". */
function convert(amount, from) {
  const to = state.settings.display_currency || "original";
  const rates = state.rates.rates;
  from = (from || "USD").toUpperCase();
  if (amount == null || to === "original" || from === to || !rates[from] || !rates[to]) return { amount, currency: from, converted: false };
  return { amount: (amount / rates[from]) * rates[to], currency: to, converted: true };
}
function money(amount, currency = "") {
  if (amount == null) return "—";
  const text = amount.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return currency ? `${text} ${currency}` : text;
}
const show = (amount, from) => { const c = convert(amount, from); return money(c.amount, c.currency); };

function renderRate() {
  const { rates, updated, source } = state.rates;
  const to = state.settings.display_currency;
  const pair = to && to !== "original" && to !== "USD" ? to : "CAD";
  if (!updated || !rates[pair]) {
    $("#rate").innerHTML = `Live exchange rates not loaded yet <button id="rateRefresh">Try now</button>`;
  } else {
    const when = new Date(updated * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    $("#rate").innerHTML = `<span><b>1 USD = ${rates[pair].toFixed(4)} ${pair}</b></span>
      <span>· 1 ${pair} = ${(1 / rates[pair]).toFixed(4)} USD</span><span>· updated ${when} from ${escape(source)}</span>
      <button id="rateRefresh">Refresh</button>`;
  }
  $("#rateRefresh").onclick = async () => {
    try { state.rates = await post("/api/rates/refresh"); renderRate(); render(); toast("Exchange rates updated"); }
    catch { toast("Couldn't reach the exchange rate service"); }
  };
}

// ------------------------------------------------------------ charts
function sparkline(history, currency) {
  const points = history.filter((h) => h.price != null);
  if (points.length < 2) {
    return `<svg class="spark" viewBox="0 0 300 46" data-act="history"><text x="4" y="28" fill="var(--muted)" font-size="12">History appears after the next check</text></svg>`;
  }
  return chart(points.map((h) => h.price), 300, 46, "spark", currency);
}

function chart(values, width, height, cls, currency, labels) {
  const big = cls !== "spark";
  const min = Math.min(...values), max = Math.max(...values), span = max - min || 1;
  const left = big ? 8 : 4, right = big ? 8 : 4;
  const top = big ? 26 : 6, bottom = big ? 26 : 6;          // room for labels on the big chart
  const xy = values.map((v, i) => [
    left + (i / Math.max(values.length - 1, 1)) * (width - left - right),
    max === min ? (top + height - bottom) / 2 : top + (1 - (v - min) / span) * (height - top - bottom),
  ]);
  const line = xy.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" ");
  const color = values.at(-1) < values[0] ? "var(--good)" : values.at(-1) > values[0] ? "var(--bad)" : "var(--accent)";
  const last = xy.at(-1), base = height - bottom;
  const text = (x, y, anchor, t) => `<text x="${x}" y="${y}" font-size="11" fill="var(--muted)" text-anchor="${anchor}">${escape(t)}</text>`;
  const axis = !big ? "" : [
    `<line x1="${left}" x2="${width - right}" y1="${top}" y2="${top}" stroke="var(--line)" stroke-dasharray="3 4"/>`,
    `<line x1="${left}" x2="${width - right}" y1="${base}" y2="${base}" stroke="var(--line)" stroke-dasharray="3 4"/>`,
    text(left, top - 8, "start", `High ${show(max, currency)}`),
    text(width - right, top - 8, "end", `Low ${show(min, currency)}`),
    labels ? text(left, height - 6, "start", labels[0]) + text(width - right, height - 6, "end", labels.at(-1)) : "",
  ].join("");
  const ratio = big ? "" : ' preserveAspectRatio="none"';
  return `<svg class="${cls}" viewBox="0 0 ${width} ${height}"${ratio} data-act="history">
    <path d="${line} L${last[0]} ${base} L${xy[0][0]} ${base}Z" fill="${color}" opacity=".08"/>
    <path d="${line}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/>
    <circle cx="${last[0]}" cy="${last[1]}" r="3.5" fill="${color}"/>${axis}</svg>`;
}

// ------------------------------------------------------------ cards
function cardHTML(p) {
  const status = p.status || "pending";
  const now = convert(p.price, p.currency);
  const change = (status === "down" || status === "up") && p.change != null
    ? ` ${p.change > 0 ? "+" : ""}${p.change_pct}%` : "";
  const badges = [
    `<span class="badge ${status}">${STATUS[status] || status}${change}</span>`,
    p.deal && DEAL[p.deal] && !["down", "up", "error", "setup"].includes(status)
      ? `<span class="badge ${p.deal}" title="${escape(p.insight)}">${DEAL[p.deal]}</span>` : "",
    p.in_stock === false ? `<span class="badge error">Out of stock</span>` : "",
    p.target ? `<span class="badge">Target ${escape(show(p.target, p.currency))}</span>` : "",
  ].join("");
  const how = p.method && p.price
    ? `<span class="source-method">${["error", "setup", "pending"].includes(status) ? "Last successful quote from" : "Read from"} ${escape(p.method)}</span>` : "";
  const latest = p.last_check ? escape(p.last_check.replace(" ", " · ")) : "Not checked yet";

  return `
    <div class="top">
      <div>
        <a class="title" href="${escape(p.url)}" target="_blank" rel="noopener">${escape(nameOf(p))}</a>
        <div class="host">${escape(hostOf(p.url))}</div>
      </div>
    </div>
    <div class="quote">
      <div class="price-label">Last observed price</div>
      <div class="price">${escape(money(now.amount, now.currency))}</div>
      ${now.converted ? `<div class="orig">Shop price ${escape(money(p.price, p.currency))}</div>` : ""}
      ${p.list_price > p.price && p.discount_pct > 0 ? `<div class="sale-context">Was <s>${escape(show(p.list_price, p.currency))}</s> · ${escape(p.discount_pct)}% off</div>` : ""}
    </div>
    <div class="row">${badges}</div>
    <button class="btn card-quick-check" type="button" data-act="check">↻ Check</button>
    <details class="card-details">
      <summary>Price details</summary>
    <div class="detail-grid">
      <div class="trend-panel"><div class="detail-heading"><strong>Price history</strong><span>${(p.history || []).length} observation${(p.history || []).length === 1 ? "" : "s"}</span></div>
        <button class="spark-button" type="button" data-act="history" aria-label="View price history for ${escape(nameOf(p))}">
          ${sparkline(p.history || [], p.currency)}<span>View full history →</span>
        </button>
      </div>
      <div class="check-panel"><strong>Latest check</strong>
        <p class="msg">${escape(MESSAGE_FIRST.has(status) ? p.message : p.insight || p.message || "No price observation yet.")}</p>
        ${how}
      </div>
    </div>
    <div class="meta"><span><b>Low</b> ${escape(show(p.low, p.currency))}</span><span><b>High</b> ${escape(show(p.high, p.currency))}</span><span><b>Checked</b> ${latest}</span></div>
    <div class="card-actions">
      ${p.choices > 0 ? '<button class="btn" type="button" data-act="pick">Select page price</button>' : ""}
      <button class="btn" type="button" data-act="target">${p.target ? "Edit target" : "Set target"}</button>
      <details class="card-menu">
        <summary>More options</summary>
        <div class="menu-panel"><button class="btn" type="button" data-act="move">Move source</button><button class="btn" type="button" data-act="remove">Remove source</button></div>
      </details>
    </div>
    </details>
    <div class="loading"><span><span class="spin"></span>Checking…</span></div>`;
}

const SORTS = {
  added: () => 0,
  drop: (a, b) => (a.change_pct ?? 0) - (b.change_pct ?? 0),
  deal: (a, b) => ["best", "good", "normal", "", "high"].indexOf(a.deal || "") - ["best", "good", "normal", "", "high"].indexOf(b.deal || ""),
  price: (a, b) => (convert(a.price, a.currency).amount ?? 1e12) - (convert(b.price, b.currency).amount ?? 1e12),
  name: (a, b) => nameOf(a).localeCompare(nameOf(b)),
};

function render() {
  const grid = $("#grid");
  const query = $("#search").value.trim().toLowerCase();
  const sortBy = $("#sort").value;
  let groups = [...state.catalog_products].reverse();
  if (query) groups = groups.filter((g) => (g.name + " " + g.link_ids.map((id) => {
    const p = state.products.find((item) => item.id === id);
    return p ? nameOf(p) + " " + p.url : "";
  }).join(" ")).toLowerCase().includes(query));
  if (sortBy === "name") groups.sort((a, b) => a.name.localeCompare(b.name));
  else if (sortBy !== "added") groups.sort((a, b) => {
    const best = (g) => g.link_ids.map((id) => state.products.find((p) => p.id === id)).filter(Boolean).sort(SORTS[sortBy])[0];
    const x = best(a), y = best(b);
    return x && y ? SORTS[sortBy](x, y) : x ? -1 : y ? 1 : 0;
  });

  const busy = new Set([...grid.querySelectorAll(".card.busy")].map((c) => c.dataset.id));
  const expanded = new Set([...grid.querySelectorAll(".card:has(.card-details[open])")].map((c) => c.dataset.id));
  grid.innerHTML = "";
  for (const g of groups) {
    const group = document.createElement("details");
    group.className = "panel product-group";
    group.dataset.group = g.id;
    group.open = g.id === openGroupId;
    group.innerHTML = `<summary><strong title="${escape(g.name)}">${escape(g.name)}</strong><span>${g.link_ids.length} price source${g.link_ids.length === 1 ? "" : "s"}</span></summary>
      <div class="group-body"><div class="supplier-editor"><div class="supplier-editor-head"><div><b>Add a price source</b><p>Add a supplier or competitor listing for this item.</p></div><span>${g.link_ids.length} added</span></div>
      <form class="link-form" data-group="${escape(g.id)}"><input name="url" type="url" required placeholder="https://shop.example.com/product" aria-label="Supplier link for ${escape(g.name)}" autocomplete="url"><button class="btn primary">＋ Add link</button></form></div>
      <div class="group-links">${g.link_ids.length ? "" : '<p class="group-empty">No supplier links yet. Add the first one above.</p>'}</div><div class="group-actions"><button class="group-action" data-group-act="rename" type="button" aria-label="Rename ${escape(g.name)}" title="Rename product"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 20h9M16.5 3.5a2.12 2.12 0 0 1 3 3L9 17l-4 1 1-4Z"/></svg><span>Rename</span></button><button class="group-action" data-group-act="delete" type="button" aria-label="Delete ${escape(g.name)}" title="Delete product"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M10 11v6m4-6v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg><span>Delete</span></button></div></div>`;
    const links = group.querySelector(".group-links");
    for (const id of g.link_ids) {
      const p = state.products.find((item) => item.id === id);
      if (!p) continue;
      const card = document.createElement("div");
      card.className = "panel card" + (busy.has(p.id) ? " busy" : "");
      card.dataset.id = p.id;
      card.innerHTML = cardHTML(p);
      if (expanded.has(p.id)) card.querySelector(".card-details").open = true;
      links.appendChild(card);
    }
    grid.appendChild(group);
  }

  const all = state.products;
  $("#empty").hidden = state.catalog_products.length > 0;
  $("#sCount").textContent = state.catalog_products.length;
  $("#sDown").textContent = all.filter((p) => p.status === "down" || p.status === "target").length;
  $("#sUp").textContent = all.filter((p) => p.status === "up").length;
  $("#sDeals").textContent = all.filter((p) => p.deal === "best" || p.deal === "good").length;
  $("#showingCount").textContent = `Showing ${groups.length} of ${state.catalog_products.length} products`;
  $("#overviewList").innerHTML = groups.length ? `<div class="table-heading"><span>PRODUCT</span><span>SOURCES</span></div>` + groups.map((g) => {
    const first = g.link_ids.map((id) => all.find((p) => p.id === id)).find(Boolean);
    const title = g.name.trim();
    const initial = title.split(/\s+/).slice(0, 2).map((word) => word[0] || "").join("").slice(0, 2).toUpperCase();
    const subtitle = first?.title && first.title !== title ? first.title : first ? hostOf(first.url) : "No supplier links yet";
    return `<button class="product-row" type="button" data-open-group="${escape(g.id)}"><span class="product-identity"><span class="product-avatar">${escape(initial)}</span><span class="product-copy"><strong>${escape(title)}</strong><small>${escape(subtitle)}</small></span></span><span class="supplier-count">${g.link_ids.length} source${g.link_ids.length === 1 ? "" : "s"}</span><span aria-hidden="true">›</span></button>`;
  }).join("") : `<div class="table-empty">No products found. Add your first product to begin.</div>`;

  const btn = $("#checkAll");
  btn.disabled = state.running || !all.length;
  btn.innerHTML = state.running ? `<span class="spin"></span>Checking…` : "↻ Check all now";
}

function flash(id) {
  const card = document.querySelector(`.card[data-id="${id}"]`);
  if (!card) return;
  card.classList.remove("busy", "flash");
  void card.offsetWidth;
  card.classList.add("flash");
}

function log(text, level = "info", time) {
  const box = $("#log");
  if (!box.dataset.started) { box.innerHTML = ""; box.dataset.started = "1"; }
  const row = document.createElement("div");
  row.innerHTML = `<time>${time || new Date().toTimeString().slice(0, 8)}</time><span class="dot ${level}"></span><span>${escape(text)}</span>`;
  box.prepend(row);
  while (box.children.length > 80) box.lastChild.remove();
}

// ------------------------------------------------------------ loading and live updates
async function refresh() {
  const s = await api("/api/state");
  tabKey = s.tab_key;
  Object.assign(state, { products: s.products, catalog_products: s.catalog_products, running: s.running, settings: s.settings, rates: s.rates });
  const select = $("#displayCurrency");
  if (select.options.length === 1) s.currencies.forEach((c) => select.add(new Option(c, c)));
  select.value = s.settings.display_currency || "original";
  $("#checkTime").value = s.settings.check_time;
  $("#minDrop").value = s.settings.min_drop_pct || 0;
  $("#notify").classList.toggle("on", !!s.settings.notify);
  $("#notify").setAttribute("aria-pressed", String(!!s.settings.notify));
  $("#nextCheck").textContent = "Next automatic check: " + s.next_check;
  renderRate();
  renderExtras(s.capabilities, s.installing);
  const readerReady = !!(s.capabilities?.chrome_like && s.capabilities?.browser);
  $("#setupPrompt").hidden = readerReady;
  render();
}

async function registerTab() {
  if (!tabKey) return;
  await post("/api/tab/open", { id: tabId, key: tabKey });
  tabRegistered = true;
}

window.addEventListener("pagehide", () => {
  if (!tabRegistered) return;
  tabRegistered = false;
  const payload = new Blob([JSON.stringify({ id: tabId, key: tabKey })], { type: "application/json" });
  navigator.sendBeacon("/api/tab/close", payload);
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) registerTab().catch(() => {});
});
setInterval(async () => {
  if (!tabRegistered || !tabKey) return;
  try { await post("/api/tab/ping", { id: tabId, key: tabKey }); }
  catch { registerTab().catch(() => {}); }
}, 25_000);

function renderExtras(caps, installing, failed = false) {
  const notice = $("#extrasNotice");
  const title = notice.querySelector("b");
  const detail = $("#extrasText");
  const button = $("#extrasInstall");
  const ready = !!(caps?.chrome_like && caps?.browser);
  notice.hidden = false;
  notice.classList.toggle("ok", ready && !installing);
  button.classList.toggle("primary", !ready);
  if (installing) {
    title.textContent = "Installing the page reader…";
    detail.textContent = "You can keep using the app while setup finishes.";
    button.disabled = true;
    button.innerHTML = `<span class="spin"></span>Installing…`;
  } else if (ready) {
    title.textContent = "Page reader installed";
    detail.textContent = "Browser reading is ready for permitted pages. Some retailers may still restrict automatic checks.";
    button.disabled = false;
    button.textContent = "Repair setup";
  } else {
    title.textContent = failed ? "Page reader setup incomplete" : "Page reader not installed";
    detail.textContent = failed
      ? "Some parts could not be installed. See Live activity, then try setup again."
      : "Install the optional reader for permitted JavaScript product pages.";
    button.disabled = false;
    button.textContent = failed ? "Retry setup" : "Install reader";
  }
}

function upsert(product) {
  const i = state.products.findIndex((p) => p.id === product.id);
  if (i >= 0) state.products[i] = product; else state.products.push(product);
}

function connect() {
  const source = new EventSource("/api/events");
  eventSource = source;
  const live = $("#live");
  source.onopen = () => { live.classList.remove("off"); live.lastChild.textContent = "Live"; };
  source.onerror = () => { live.classList.add("off"); live.lastChild.textContent = "Reconnecting"; };
  source.onmessage = (event) => {
    const m = JSON.parse(event.data);
    switch (m.type) {
      case "start":
        state.running = true; render(); log(`Checking ${m.count} product(s)…`, "info", m.time); break;
      case "checking":
        document.querySelector(`.card[data-id="${m.id}"]`)?.classList.add("busy"); break;
      case "result":
        upsert(m.product); render(); flash(m.id);
        log(`${nameOf(m.product).slice(0, 46)}: ${m.text}`, m.level, m.time); break;
      case "done":
        state.running = false; refresh();
        log(m.changed ? `Done · ${m.changed} change(s)` : "Done · no price changes", m.changed ? "down" : "info", m.time);
        if (m.count > 1) toast(m.changed ? `${m.changed} price change(s) found` : "All checked, no changes");
        break;
      case "rates":
        state.rates = m; renderRate(); render(); break;
      case "extras": {
        log(m.text, m.failed?.length ? "error" : "info", m.time);
        if (m.done) {
          const ok = !m.failed?.length;
          renderExtras(m.capabilities, false, !ok);
          toast(ok ? "Installed, re-checking your products" : "Some parts failed, see Live activity");
        } else {
          renderExtras(null, true);
          $("#extrasText").textContent = m.text;
        }
        break;
      }
      case "log":
        log(m.text, "info", m.time); break;
    }
  };
}

// ------------------------------------------------------------ modals
const openModal = (id) => $(id).classList.add("show");
const closeModals = () => document.querySelectorAll(".modal").forEach((m) => m.classList.remove("show"));
document.querySelectorAll(".modal").forEach((modal) => {
  modal.addEventListener("click", (e) => { if (e.target === modal || e.target.matches("[data-close]")) closeModals(); });
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModals(); });

async function openPicker(id) {
  const { choices, current } = await api(`/api/products/${id}/choices`);
  if (!choices.length) return toast("No prices found yet. Click ↻ to check the page first");
  $("#pickList").innerHTML = choices.map((c, i) => `
    <button class="choice${c.value === current ? " current" : ""}" data-index="${i}">
      <b>${escape(c.raw)}</b>
      <span>…${escape(c.before.slice(-40))} <mark>${escape(c.raw)}</mark> ${escape(c.after.slice(0, 28))}…</span>
    </button>`).join("");
  $("#pickList").onclick = async (e) => {
    const choice = e.target.closest(".choice");
    if (!choice) return;
    try {
      const { product } = await post(`/api/products/${id}/pick`, { index: Number(choice.dataset.index) });
      upsert(product); render(); closeModals(); toast("Got it, tracking that price");
    } catch (err) { toast(err.message); }
  };
  openModal("#pickModal");
}

function openHistory(p) {
  const points = (p.history || []).filter((h) => h.price != null);
  $("#historyTitle").textContent = nameOf(p);
  $("#historyChart").innerHTML = points.length > 1
    ? chart(points.map((h) => h.price), 600, 220, "big", p.currency, points.map((h) => h.time.slice(5, 10)))
    : `<p>History appears after a few daily checks.</p>`;
  $("#historyTable").innerHTML = [...points].reverse()
    .map((h) => `<div><span>${escape(h.time)}</span><b>${escape(show(h.price, p.currency))}</b></div>`).join("");
  openModal("#historyModal");
}

// ------------------------------------------------------------ actions
function showView(view, groupId) {
  currentView = view;
  document.querySelectorAll(".view").forEach((el) => el.classList.toggle("active", el.id === `view-${view}`));
  document.querySelectorAll(".nav-item[data-view]").forEach((el) => el.classList.toggle("active", el.dataset.view === view));
  if (view === "products" && groupId) {
    openGroupId = groupId;
    document.querySelectorAll(".product-group").forEach((el) => { el.open = el.dataset.group === groupId; });
    const group = [...document.querySelectorAll(".product-group")].find((el) => el.dataset.group === groupId);
    if (group) group.scrollIntoView({ block: "start", behavior: "smooth" });
  }
}
document.querySelectorAll(".nav-item[data-view]").forEach((button) => button.addEventListener("click", () => showView(button.dataset.view)));
$("#overviewAdd").addEventListener("click", () => { showView("products"); $("#productName").focus(); });
$("#overviewList").addEventListener("click", (e) => {
  const row = e.target.closest("[data-open-group]");
  if (row) showView("products", row.dataset.openGroup);
});
$("#setupPrompt").addEventListener("click", () => showView("settings"));
$("#addForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const { catalog_product } = await post("/api/catalog-products", { name: $("#productName").value });
    state.catalog_products.push(catalog_product);
    openGroupId = catalog_product.id;
    $("#search").value = "";
    render();
    showView("products", catalog_product.id);
    $("#productName").value = "";
    toast("Product added. Add its supplier links below.");
  } catch (err) { toast(err.message); }
});

$("#checkAll").addEventListener("click", async () => {
  try { const r = await post("/api/check"); if (r.queued) toast("Queued, it runs right after the current check"); }
  catch (err) { toast(err.message); }
});

$("#exitApp").addEventListener("click", async () => {
  if (!confirm("Exit Catch The Price? Automatic checks will stop.")) return;
  try {
    await api("/api/exit", { method: "POST", headers: { "Content-Type": "application/json", "X-Catch-The-Price": "exit" }, body: "{}" });
    tabRegistered = false;
    eventSource?.close();
    clearInterval(refreshTimer);
    document.querySelector(".wrap").hidden = true;
    $("#closedScreen").hidden = false;
  } catch (err) { toast(err.message); }
});

$("#grid").addEventListener("click", async (e) => {
  const summary = e.target.closest(".product-group > summary");
  if (summary) {
    e.preventDefault();
    const id = summary.parentElement.dataset.group;
    openGroupId = openGroupId === id ? null : id;
    render();
    return;
  }
  const groupButton = e.target.closest("[data-group-act]");
  if (groupButton) {
    const gid = groupButton.closest(".product-group").dataset.group;
    const group = state.catalog_products.find((g) => g.id === gid);
    if (!group) return;
    try {
      if (groupButton.dataset.groupAct === "rename") {
        const name = prompt("Product name", group.name);
        if (name === null) return;
        const result = await api(`/api/catalog-products/${gid}`, { method: "PATCH", body: JSON.stringify({ name }) });
        Object.assign(group, result.catalog_product); render();
      } else if (groupButton.dataset.groupAct === "delete") {
        if (!confirm(`Delete ${group.name} and all its supplier links and history?`)) return;
        await api(`/api/catalog-products/${gid}`, { method: "DELETE" });
        state.products = state.products.filter((p) => !group.link_ids.includes(p.id));
        state.catalog_products = state.catalog_products.filter((g) => g.id !== gid);
        if (openGroupId === gid) openGroupId = null;
        render(); toast("Product removed");
      }
    } catch (err) { toast(err.message); }
    return;
  }
  const button = e.target.closest("[data-act]");
  if (!button) return;
  const id = button.closest(".card").dataset.id;
  const product = state.products.find((p) => p.id === id);
  try {
    switch (button.dataset.act) {
      case "check": {
        const r = await post("/api/check", { id });
        if (r.queued) toast("Queued, it's next in line");
        break;
      }
      case "pick": await openPicker(id); break;
      case "history": openHistory(product); break;
      case "target":
        state.editing = id;
        $("#targetInput").value = product.target ?? "";
        openModal("#targetModal");
        $("#targetInput").focus();
        break;
      case "move": {
        const options = state.catalog_products.filter((g) => !g.link_ids.includes(id));
        if (!options.length) { toast("Add another product first"); break; }
        const name = prompt("Move this link to which product?\n" + options.map((g) => g.name).join("\n"));
        if (name === null) break;
        const destination = options.find((g) => g.name.toLowerCase() === name.trim().toLowerCase());
        if (!destination) { toast("Enter an existing product name exactly"); break; }
        await post(`/api/catalog-products/${destination.id}/move-link`, { link_id: id });
        state.catalog_products.forEach((g) => { g.link_ids = g.link_ids.filter((item) => item !== id); });
        destination.link_ids.push(id);
        openGroupId = destination.id;
        render(); toast("Link moved");
        break;
      }
      case "remove":
        if (!confirm("Remove this supplier link and its history?")) break;
        await api(`/api/products/${id}`, { method: "DELETE" });
        state.products = state.products.filter((p) => p.id !== id);
        state.catalog_products.forEach((g) => { g.link_ids = g.link_ids.filter((item) => item !== id); });
        render(); toast("Removed");
        break;
    }
  } catch (err) { toast(err.message); }
});

$("#grid").addEventListener("submit", async (e) => {
  const form = e.target.closest(".link-form");
  if (!form) return;
  e.preventDefault();
  try {
    const { product } = await post(`/api/catalog-products/${form.dataset.group}/links`, { url: form.elements.url.value });
    upsert(product);
    state.catalog_products.find((g) => g.id === form.dataset.group).link_ids.push(product.id);
    render(); toast("Link added. Checking its price now.");
  } catch (err) { toast(err.message); }
});

$("#targetSave").addEventListener("click", async () => {
  try {
    const { product } = await api(`/api/products/${state.editing}`, { method: "PATCH", body: JSON.stringify({ target: $("#targetInput").value }) });
    upsert(product); render(); closeModals(); toast("Target saved");
  } catch (err) { toast(err.message); }
});

async function saveSetting(change, message) {
  try {
    const r = await post("/api/settings", change);
    state.settings = r.settings;
    $("#nextCheck").textContent = "Next automatic check: " + r.next_check;
    if (message) toast(message);
  } catch (err) { toast(err.message); }
}

$("#displayCurrency").addEventListener("change", async (e) => {
  state.settings.display_currency = e.target.value;
  renderRate(); render();
  saveSetting({ display_currency: e.target.value });
});
$("#checkTime").addEventListener("change", (e) => saveSetting({ check_time: e.target.value }, "Daily check time saved"));
$("#minDrop").addEventListener("change", (e) => saveSetting({ min_drop_pct: e.target.value }, "Alert rule saved"));
$("#notify").addEventListener("click", (e) => {
  const on = !e.currentTarget.classList.contains("on");
  e.currentTarget.classList.toggle("on", on);
  e.currentTarget.setAttribute("aria-pressed", String(on));
  saveSetting({ notify: on }, on ? "Desktop alerts on" : "Desktop alerts off");
});
$("#extrasInstall").onclick = async () => {
  $("#extrasInstall").disabled = true;
  $("#extrasInstall").innerHTML = `<span class="spin"></span>Installing…`;
  try { await post("/api/extras/install"); await refresh(); }
  catch (err) { toast(err.message); await refresh().catch(() => {}); }
};
$("#search").addEventListener("input", render);
$("#sort").addEventListener("change", render);

// ------------------------------------------------------------ start
refresh().then(registerTab).then(connect).catch(() => toast("Can't reach the app. Open the Windows or Linux runner first."));
refreshTimer = setInterval(refresh, 60_000);
