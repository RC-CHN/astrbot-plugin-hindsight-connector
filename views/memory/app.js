"use strict";
const paths = {
  home: "M3 3h7v9H3zM14 3h7v5h-7zM3 16h7v5H3zM14 12h7v9h-7z",
  book: "M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14",
  graph:
    "M9 5a3 3 0 1 0 6 0 3 3 0 1 0-6 0M2 18a3 3 0 1 0 6 0 3 3 0 1 0-6 0m14 0a3 3 0 1 0 6 0 3 3 0 1 0-6 0M10 8l-4 7m8-7 4 7M8 18h8",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6",
  broom:
    "m20 3-9 9M9 10l5 5m-9-1c-1 3-2 4-3 5 4 2 9 3 13 1l-1-5-5-5-4 4ZM7 20l2-3M17 8h5M19.5 5.5v5",
  person:
    "M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21v-1a7 7 0 0 1 7-7h2a7 7 0 0 1 7 7v1",
  users:
    "M13 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M2 20c0-7 14-7 14 0M16 5a3 3 0 0 1 0 6M18 15q4 1 4 5",
  plus: "M12 5v14M5 12h14",
  minus: "M5 12h14",
  reset: "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5",
  refresh: "M20 10a8 8 0 1 0-1 7M20 4v6h-6",
  down: "m6 9 6 6 6-6",
  next: "m9 5 7 7-7 7",
  back: "m15 5-7 7 7 7",
  x: "m6 6 12 12M6 18 18 6",
  world: "M4 21V5q0-2 2-2h11q2 0 2 2v16l-7-4zM9 9h5",
  experience: "M3 7h4l2-3h6l2 3h4v13H3zM16 13a4 4 0 1 1-8 0 4 4 0 1 1 8 0",
  observation:
    "M8 16q-7-9 0-13 7-4 11 4 1 4-3 9H8Zm1 4h6m-4 2h2M12 16v-6m-3-2 3 3 3-3",
  stack: "M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 6v6l4 2",
  send: "m3 3 18 9L3 21l3-9zM6 12h15",
  check: "m5 12 5 5L20 7",
  calendar: "M4 5h16v16H4zM8 3v5m8-5v5M4 11h16M8 15h2m4 0h2",
  source: "M8 8H5a4 4 0 0 0 0 8h3m8-8h3a4 4 0 0 1 0 8h-3M7 12h10",
};
const $ = (s) => document.querySelector(s);
const bridge = window.AstrBotPluginView || window.AstrBotPluginPage;
const ico = (name) =>
  `<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"><path d="${
    paths[name] || paths.book
  }"/></svg>`;
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (s) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        s
      ],
  );
const count = (n) => Number(n || 0).toLocaleString("zh-CN");
function date(v, timeZone) {
  if (v === null || v === undefined || v === "" || typeof v === "boolean")
    return "暂无";
  const d = new Date(typeof v === "number" ? v * 1000 : v);
  if (!Number.isFinite(+d)) return "暂无";
  const opts = {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  };
  try {
    return d.toLocaleString("zh-CN", timeZone ? { ...opts, timeZone } : opts);
  } catch {
    return d.toLocaleString("zh-CN", opts);
  }
}
const kindNames = { world: "事实", experience: "经历", observation: "观察" };
const types = Object.keys(kindNames);
const tabs = {
  home: "记忆概览",
  book: "记忆浏览",
  graph: "关联图谱",
  search: "召回测试",
  broom: "定时清理",
};
const title = (t, color = "aqua") =>
  `<h2><i class="mark" style="background:var(--${color})"></i>${esc(t)}</h2>`;
const paper = (body, cl = "") =>
  `<section class="paper ${cl}" ${cl ? `id="${cl}"` : ""}>${body}</section>`;
const empty = (title, info = "", pic = "notes") =>
  `<div class="empty"><img src="./seio/${pic}.png" alt=""><b>${esc(
    title,
  )}</b>${esc(info)}</div>`;
const skeleton = (count = 3) =>
  `<div class="skeleton" aria-label="读取中" role="status">${"<i></i>".repeat(
    count,
  )}</div>`;
const loading = '<div class="empty"><span class="spinner"></span>读取中…</div>';
const action = (label, doit, cl = "link", attrs = "") =>
  `<button type="button" data-do="${doit}" class="${cl}" ${attrs}>${label}</button>`;
const tooltip = (msg) =>
  `<div class="empty"><b>${esc(msg)}</b>${action(
    "重试",
    "retry",
    "primary",
  )}</div>`;
const app = $("#app"),
  nav = $("#nav"),
  scope = $("#scope"),
  drawer = $("#drawer"),
  inside = $("#inside");
let current = "home",
  version = 0,
  backstack = [],
  period = "7d",
  serial = 0,
  timer,
  toastTimer;
let browse = { page: 1, query: "", kind: "", entity: "", label: "" };
const resetBrowser = () =>
  (browse = { page: 1, query: "", kind: "", entity: "", label: "" });
const theme = (ctx) =>
  document.documentElement.classList.toggle("dark", Boolean(ctx.isDark));
const toast = (text) => {
  clearTimeout(toastTimer);
  $("#toast").textContent = text;
  $("#toast").hidden = false;
  toastTimer = setTimeout(() => ($("#toast").hidden = true), 3500);
};
const info = (err) =>
  String(err?.message || "读取失败").replace(
    /^Request failed with status code (\d+)$/,
    (_, code) =>
      ({
        400: "请核对输入，或刷新后重新检查记忆状态",
        403: "请检查管理员账号和会话白名单",
        404: "未找到该记忆",
        502: "无法读取 Hindsight",
        504: "读取超时",
      })[code] || "请求失败，请重试",
  );
async function api(op, args = {}) {
  const at = version;
  const data = await bridge.apiPost("memory/" + op, {
    ...args,
    umo: scope.value,
  });
  if (at !== version) throw Error("会话已切换");
  return data;
}
async function fill(target, fn) {
  const el = typeof target === "string" ? $(target) : target;
  const id = String(++serial),
    at = version;
  el.dataset.call = id;
  el.setAttribute("aria-busy", "true");
  el.classList.remove("resolved");
  try {
    const content = await fn();
    if (el.isConnected && el.dataset.call === id && at === version)
      el.innerHTML = content;
  } catch (err) {
    if (el.isConnected && el.dataset.call === id && at === version)
      el.innerHTML = tooltip(info(err));
  } finally {
    if (el.isConnected && el.dataset.call === id) {
      el.removeAttribute("aria-busy");
      el.classList.add("resolved");
    }
  }
}
function ask(t, detail) {
  const modal = $("#confirm");
  $("#ask").textContent = t;
  $("#explain").textContent = detail;
  modal.returnValue = "";
  modal.showModal();
  return new Promise(
    (resolve) => (modal.onclose = () => resolve(modal.returnValue === "yes")),
  );
}
function openPanel(name, render, push = false) {
  if (!push) backstack = [];
  backstack.push([name, render]);
  $("#back").hidden = backstack.length < 2;
  $("#drawerTitle").textContent = name;
  if (!drawer.open) drawer.showModal();
  drawer.scrollTop = 0;
  inside.innerHTML = loading;
  return fill(inside, render);
}
function pagebar(page, total, size, op = "page") {
  const max = Math.max(1, Math.ceil(total / size));
  return `<div class="pager"><small>共 ${count(
    total,
  )} 条</small><div class="row">${action(
    ico("back"),
    op,
    "iconbtn",
    `aria-label="上一页" data-page="${page - 1}" ${
      page <= 1 ? "disabled" : ""
    }`,
  )}<small>${page} / ${max}</small>${action(
    ico("next"),
    op,
    "iconbtn",
    `aria-label="下一页" data-page="${page + 1}" ${
      page >= max ? "disabled" : ""
    }`,
  )}</div></div>`;
}
function record(m) {
  const k = types.includes(m.type) ? m.type : "world";
  return `<button class="record ${k}" data-do="detail" data-id="${esc(m.id)}">
    <span class="symbol">${ico(k)}</span><span class="main">
    <span><b>${kindNames[k]}</b><time>${date(m.date)}</time>
    ${m.failed ? '<span class="tag warn">整合失败</span>' : ""}
    ${
      k === "observation" && m.proofs
        ? `<span>${count(m.proofs)} 条依据</span>`
        : ""
    }</span>
    <span class="copy">${esc(m.text)}</span></span>${ico("next")}</button>`;
}
function detail(id) {
  openPanel(
    "记忆详情",
    async () => {
      const m = await api("detail", { id });
      return `<div class="between"><span class="tag">${esc(
        kindNames[m.type],
      )}</span><small>${date(m.date)}</small></div>
    <p class="prose emph">${esc(m.text)}</p>${
      m.mentioned ? `<small>提及时间 ${date(m.mentioned)}</small>` : ""
    }
    <div class="row wrap">${m.entities
      .map((e) => `<span class="chip">${esc(e)}</span>`)
      .join("")}</div>
    <hr>${
      m.type === "observation"
        ? title("支撑事实 · " + count(m.proofs), "gold") +
          (m.sources.map(record).join("") || empty("暂无可查看的来源"))
        : title("入库原文", "gold") +
          (m.source
            ? `<div class="pre">${esc(m.source)}</div>`
            : empty("没有关联的原文片段"))
    }`;
    },
    drawer.open,
  );
}
function summaryPanel() {
  openPanel("会话摘要", async () => {
    const s = await api("summary");
    return !s.content
      ? empty(s.enabled ? "尚未生成摘要" : "定期总结未开启")
      : `<div class="row wrap"><span class="tag">${
          s.failed ? "上次刷新失败" : s.stale ? "待更新" : "已更新"
        }</span><time>${date(s.refreshed)}</time></div><div class="prose">${esc(
          s.content,
        )}</div>${
          s.schedule
            ? `<hr><small>刷新计划（UTC） ${esc(s.schedule)}</small>`
            : ""
        }`;
  });
}
function queuePanel(page = 1) {
  openPanel("待处理材料", async () => {
    const q = await api("pending", { page });
    const states = {
      buffered: "待合批",
      queued: "排队中",
      retry: "重试中",
      submitted: "提取中",
      failed: "失败",
      blocked: "已暂停",
    };
    if (!q.total) return empty("暂无待处理材料");
    return (
      q.items
        .map(
          (m) =>
            `<article><div class="between"><span class="tag">${esc(
              states[m.state] || m.state,
            )}</span><time>${date(m.created)} · ${count(
              m.chars,
            )} 字符</time></div><p class="prose">${esc(
              m.preview,
            )}</p></article>`,
        )
        .join("") + pagebar(page, q.total, 5, "queue")
    );
  });
}
function stats(data) {
  const all = types.reduce((a, k) => a + data.counts[k], 0);
  return [
    ["stack", "全部记忆", all, "#79e2ef"],
    ["world", "事实", data.counts.world, "#77e4d8"],
    ["experience", "经历", data.counts.experience, "#ffd57e"],
    ["observation", "观察", data.counts.observation, "#ffa49c"],
  ]
    .map(([kind, label, n, color]) =>
      action(
        `<span class="square" style="color:${color}">${ico(
          kind,
        )}</span><span><small>${label}</small><b>${count(n)}</b></span>`,
        "filter",
        "metric",
        `data-kind="${kind === "stack" ? "" : kind}"`,
      ),
    )
    .join("");
}
function ring(data) {
  const total = types.reduce((s, k) => s + data.counts[k], 0);
  let start = 0;
  const arcs = types
    .map((k) => {
      const pct = total ? (data.counts[k] / total) * 100 : 0;
      const svg = `<circle cx="80" cy="80" r="66" fill="none" stroke="var(--${
        k === "world" ? "aqua" : k === "experience" ? "gold" : "coral"
      })" stroke-width="18" pathLength="100" stroke-dasharray="${Math.max(
        0,
        pct - Math.min(pct * 0.15, 0.7),
      )} 100" stroke-dashoffset="${-start}"/>`;
      start += pct;
      return svg;
    })
    .join("");
  return `${title(
    "记忆构成",
    "gold",
  )}<div class="breakdown"><div class="ring"><svg viewBox="0 0 160 160" aria-label="记忆类型占比"><circle cx="80" cy="80" r="66" fill="none" stroke="var(--soft)" stroke-width="18"/>${arcs}</svg><div><strong>${count(
    total,
  )}</strong><small>全部记忆</small></div></div>
  <div class="distlist">${types
    .map((k) =>
      action(
        `<span><i class="dot ${k}"></i>${kindNames[k]}</span><b>${
          total ? ((100 * data.counts[k]) / total).toFixed(1) : 0
        }%</b>`,
        "filter",
        "",
        `data-kind="${k}"`,
      ),
    )
    .join("")}</div></div>
  <div class="between"><small>来源文档</small><strong>${count(
    data.documents,
  )} 份</strong></div>`;
}
function trend() {
  const slot = $("#trend");
  if (!slot) return;
  const mode = period;
  fill(slot, async () => {
    const { buckets } = await api("trend", { period: mode });
    const width = Math.max(244, slot.clientWidth - 50),
      w = width - 41,
      base = 160,
      step = w / (buckets.length || 7);
    const top = Math.max(
      4,
      ...buckets.map((b) => types.reduce((s, k) => s + b[k], 0)),
    );
    const quantum = 10 ** Math.floor(Math.log10(top / 4)),
      max = Math.ceil(top / 4 / quantum) * 4 * quantum;
    let grid = "",
      bars = "",
      hover = "";
    for (let n = 0; n <= 4; n++) {
      const y = base - 37 * n;
      grid += `<path d="M36 ${y}h${w}" stroke="var(--line)" stroke-dasharray="4 4"/><text x="29" y="${
        y + 4
      }" text-anchor="end">${count((n * max) / 4)}</text>`;
    }
    buckets.forEach((b, i) => {
      const x = 36 + step * (i + 0.5),
        bw = Math.max(3, Math.min(step * 0.54, 38));
      let y = base;
      types.forEach((k) => {
        const h = (b[k] * 148) / max;
        y -= h;
        if (h)
          bars += `<rect x="${
            x - bw / 2
          }" y="${y}" width="${bw}" height="${Math.max(
            0.7,
            h - 1,
          )}" rx="${Math.min(
            5,
            bw / 3,
            h / 4,
          )}" class="${k}" fill="var(--tone)"/>`;
      });
      const day = b.time.slice(5, 10).replace("-", "/");
      if (i % Math.ceil(44 / step) === 0 && x < width - 12)
        bars += `<text x="${x}" y="183" text-anchor="middle">${esc(
          day,
        )}</text>`;
      const label = types
        .map((k) => kindNames[k] + " " + count(b[k]))
        .join(" · ");
      hover += `<button data-when="${esc(day)}" data-n="${types
        .map((k) => Number(b[k]))
        .join(",")}" aria-label="${esc(day + " " + label)}"></button>`;
    });
    return `<div class="between">${title("写入趋势")}<div class="tabstrip">${[
      "7d",
      "30d",
    ]
      .map((v) =>
        action(
          v.slice(0, -1) + " 天",
          "period",
          v === mode ? "active" : "",
          `data-period="${v}"`,
        ),
      )
      .join("")}</div></div>
    <div class="chartbox"><svg role="img" aria-label="按日写入量" class="chart" viewBox="0 0 ${width} 191" preserveAspectRatio="none" fill="var(--muted)" font-size="11">${
      grid + bars
    }</svg><div class="hovers">${hover}</div><div hidden class="tip"></div></div>
    <div class="between"><div class="legend">${types
      .map((k) => `<span><i class="dot ${k}"></i>${kindNames[k]}</span>`)
      .join("")}</div><small>UTC</small></div>`;
  });
}
function showTip(event) {
  const el = event.target.closest("[data-when]");
  if (!el) return;
  const tip = el.parentElement.nextElementSibling;
  tip.innerHTML =
    `<b>${esc(el.dataset.when)}</b>` +
    el.dataset.n
      .split(",")
      .map(
        (n, i) =>
          `<br><i class="dot ${types[i]}"></i>${kindNames[types[i]]}　${count(
            n,
          )}`,
      )
      .join("");
  tip.style.left = `clamp(60px,${
    el.offsetLeft + el.offsetWidth / 2 + 37
  }px,100% - 60px)`;
  tip.hidden = false;
}
for (const e of ["pointerover", "focusin"]) app.addEventListener(e, showTip);
for (const e of ["pointerout", "focusout"])
  app.addEventListener(e, (ev) => {
    const tip = $(".tip");
    if (tip && ev.target.matches("[data-when]")) tip.hidden = true;
  });
function progress(label, actual, max) {
  return `<div class="between"><span>${label}</span><b>${count(
    actual,
  )} <small>/ ${count(
    max,
  )}</small></b></div><div class="track"><i style="width:${Math.min(
    100,
    (actual * 100) / max,
  )}%"></i></div>`;
}
function dashboard() {
  app.innerHTML = `<div class="stack"><div id="stats" class="metrics">${skeleton(
    4,
  )}</div>
  <div class="grid">${paper(skeleton(), "trend")}${paper(
    skeleton(),
    "distribution",
  )}</div>
  <div class="grid">${paper(
    `<div class="between">${title("最近记忆")}${action(
      "浏览全部" + ico("next"),
      "filter",
    )}</div><div id="latest">${skeleton(5)}</div>`,
  )}
  <div class="stack"><aside id="summary" class="note">${skeleton(
    2,
  )}</aside>${paper(skeleton(), "queue")}</div></div></div>`;
  const data = api("overview");
  fill("#stats", async () => stats(await data));
  fill("#distribution", async () => ring(await data));
  fill("#queue", async () => {
    const { queue: q, thresholds: t, failed, pending, last_write } = await data;
    return `<div class="between">${title("写入进度", "coral")}${action(
      "待处理材料" + ico("next"),
      "queue",
    )}</div>
    ${progress("待合批轮数", q.rounds, t.batch_rounds)}${progress(
      "增量字符",
      q.chars,
      t.batch_chars,
    )}
    <hr><div class="between"><small>上次写入</small><time>${date(
      last_write,
    )}</time></div>
    <div class="row wrap"><span class="chip">排队 ${count(
      q.jobs.queued,
    )}</span><span class="chip">待整合 ${count(pending)}</span>${
      failed
        ? action(
            "整合失败 " + count(failed),
            "filter",
            "tag warn",
            'data-kind="failed"',
          )
        : ""
    }${
      q.jobs.failed
        ? action("提取失败 " + count(q.jobs.failed), "queue", "tag warn")
        : ""
    }</div>`;
  });
  fill("#latest", async () => {
    const r = await api("browse");
    return r.items.slice(0, 5).map(record).join("") || empty("还没有记忆");
  });
  fill("#summary", async () => {
    const s = await api("summary");
    return `<div class="between">${title("会话摘要", "gold")}${
      s.content ? action("展开" + ico("next"), "summary") : ""
    }</div>
    <div class="snip">${esc(
      s.content || (s.enabled ? "等待生成摘要" : "请在插件配置中开启定期总结"),
    )}</div>
    ${s.refreshed ? `<small>${date(s.refreshed)} 更新</small>` : ""}`;
  });
  trend();
}

function browser() {
  const { query, kind, entity, label } = browse;
  const kinds = { "": "全部", ...kindNames, failed: "整合失败" };
  if (!$("#rows") || !!$("[data-do=unpin]") !== !!entity)
    app.innerHTML = paper(`<div class="between">${title("记忆浏览")}${action(
      "重置",
      "filter",
    )}</div>
 <div class="filter"><form class="search" id="find">${ico(
   "search",
 )}<input type="search" name="query" placeholder="搜索记忆内容" value="${esc(
   query,
 )}" aria-label="搜索记忆内容" maxlength="200"><button class="primary" style="white-space:nowrap">搜索</button></form>
 <div class="tabs">${Object.entries(kinds)
   .map(([k, name]) =>
     action(name, "kind", k === kind ? "active" : "", `data-kind="${k}"`),
   )
   .join("")}</div></div>
 ${
   entity ? action(esc(label) + ico("x"), "unpin", "tag") : ""
 }<div id="rows">${skeleton(6)}</div>`);
  else {
    $("#find input").value = query;
    for (const btn of app.querySelectorAll("[data-do=kind]"))
      btn.classList.toggle("active", kind === btn.dataset.kind);
  }

  fill("#rows", async () => {
    const res = await api("browse", browse);
    return (
      (res.items.map(record).join("") ||
        empty("未找到记忆", "试试别的关键词或类型")) +
      pagebar(browse.page, res.total, res.limit)
    );
  });
}
let network, chosen;
async function graph() {
  app.innerHTML = paper(
    `<div class="between wrap">${title(
      "实体共现图",
    )}<small>连线粗细表示共同出现次数</small></div><div id="network"><div class="map-wait">${loading}</div></div>`,
  );
  const rev = version;
  try {
    const data = await api("graph");
    if (rev !== version) return;
    if (!data.nodes.length) {
      $("#network").innerHTML = empty("还没有共同出现的实体");
      return;
    }
    const rank = new Map();
    for (const e of data.edges)
      for (const id of [e.source, e.target])
        rank.set(id, (rank.get(id) || 0) + Number(e.weight));
    const nodes = data.nodes
      .sort((a, b) => (rank.get(b.id) || 0) - (rank.get(a.id) || 0))
      .slice(0, 20);
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const edges = data.edges.filter(
      (e) => byId.has(e.source) && byId.has(e.target),
    );
    network = {
      nodes,
      edges,
      byId,
      pins: new Map(),
      view: { zoom: 1, x: 0, y: 0 },
    };
    chosen = nodes[0].id;
    $("#network").innerHTML = `<div class="graph-body">
    <div class="graph-tools">
    <small>拖动节点调整位置，拖动画布平移</small>
    <div class="row">
    <button id="zoomOut" aria-label="缩小" title="缩小">${ico("minus")}</button>
    <span id="zoomLevel"></span>
    <button id="zoomIn" aria-label="放大" title="放大">${ico("plus")}</button>
    <button id="resetGraph" title="重置视图和节点位置">${ico(
      "reset",
    )}复位</button>
    </div></div><div id="map"></div></div><aside id="neighbors"></aside>`;
    drawGraph();
    $("#network").classList.add("resolved");
  } catch (e) {
    if (rev === version) $("#network").innerHTML = tooltip(info(e));
  }
}
function drawGraph() {
  const w = Math.max(274, $("#map").clientWidth),
    h = Math.max(430, Math.min(590, w * 0.8));
  const { byId } = network;
  const nodes = network.nodes.slice(0, w < 300 ? 10 : w < 435 ? 13 : 20);
  const visible = new Set(nodes.map((n) => n.id));
  const edges = network.edges.filter(
    (e) => visible.has(e.source) && visible.has(e.target),
  );
  if (!visible.has(chosen)) chosen = nodes[0].id;
  const maxWeight = Math.max(1, ...edges.map((e) => e.weight));
  const maxMentions = Math.max(1, ...nodes.map((n) => n.mentionCount));
  const points = nodes.map((n, i) => ({
    ...n,
    x: w / 2 + Math.cos(i * 2.4) * Math.sqrt(i) * w * 0.079,
    y: h / 2 + Math.sin(i * 2.4) * Math.sqrt(i) * h * 0.085,
    r:
      (w < 435 ? 10 : 13) +
      Math.sqrt(n.mentionCount / maxMentions) * (w < 435 ? 9 : 17),
  }));
  const map = new Map(points.map((p) => [p.id, p]));
  // Deterministic layout with extra label clearance below each node.
  for (let t = 0; t < 180; t++) {
    for (const n of points) {
      n.dx = (w / 2 - n.x) * 0.014;
      n.dy = (h / 2 - n.y) * 0.014;
    }
    for (const [i, n] of points.entries())
      for (const m of points.slice(0, i)) {
        const x = n.x - m.x,
          y = n.y - m.y,
          d = Math.max(1, Math.hypot(x, y));
        const force =
          (Math.max(0, n.r + m.r + (w < 435 ? 38 : 57) - d) * 0.22 +
            2300 / (d * d)) /
          d;
        n.dx += x * force;
        n.dy += y * force;
        m.dx -= x * force;
        m.dy -= y * force;
      }
    for (const e of edges) {
      const a = map.get(e.source),
        b = map.get(e.target),
        x = b.x - a.x,
        y = b.y - a.y;
      const force =
        Math.max(0, Math.hypot(x, y) - 110) *
        0.00009 *
        (1 + Number(e.weight) / maxWeight);
      a.dx += x * force;
      b.dx -= x * force;
      a.dy += y * force;
      b.dy -= y * force;
    }
    for (const n of points) {
      const pad = w < 435 ? 32 : 49;
      n.x = Math.max(pad, Math.min(w - pad, n.x + n.dx));
      n.y = Math.max(n.r + 14, Math.min(h - n.r - 36, n.y + n.dy));
    }
  }
  // Fit the settled nodes to the canvas, including the label below each point.
  for (const [axis, extent, gap] of [
    ["x", w, w < 435 ? 38 : 58],
    ["y", h, 48],
  ]) {
    const low = Math.min(...points.map((p) => p[axis]));
    const high = Math.max(...points.map((p) => p[axis]));
    if (high - low > 40)
      for (const p of points)
        p[axis] = gap + ((p[axis] - low) * (extent - gap * 2)) / (high - low);
  }
  const svgHost = $("#map");
  svgHost.innerHTML = `<svg viewBox="0 0 ${w} ${h}" aria-label="实体共现图">${edges
    .map(
      (e) =>
        `<line stroke-width="${1 + 5 * Math.sqrt(e.weight / maxWeight)}"/>`,
    )
    .join("")}
    ${points
      .map((n, i) => {
        const chars = [...n.label],
          length = w < 435 ? 4 : 6;
        return `<g class="point" role="button" tabindex="0" aria-label="${esc(
          n.label,
        )}" data-do="choose" data-id="${esc(n.id)}" style="--node:var(--${
          ["aqua", "gold", "coral", "violet"][i % 4]
        })">
         <title>${esc(n.label)}</title>
         <circle class="halo" r="${
           n.r + 6
         }" fill="none" stroke="var(--brand)" stroke-width="2"/>
         <circle r="${
           n.r
         }" fill="var(--node)" stroke="var(--surface)" stroke-width="3"/>
         <text text-anchor="middle" y="5" font-weight="700">${esc(
           chars[0],
         )}</text>
         <text class="nodelabel" y="${n.r + 20}" text-anchor="middle">${esc(
           chars.slice(0, length).join("") + (chars.length > length ? "…" : ""),
         )}</text>
       </g>`;
      })
      .join("")}</svg>`;
  const svg = svgHost.firstElementChild;
  const lines = svg.querySelectorAll("line");
  const links = edges.map((e, i) => {
    const a = map.get(e.source),
      b = map.get(e.target);
    return { a, b, line: lines[i], length: Math.hypot(a.x - b.x, a.y - b.y) };
  });
  svg.querySelectorAll(".point").forEach((el, i) => {
    const n = points[i];
    Object.assign(n, { el, homeX: n.x, homeY: n.y });
  });
  network.select = (id) => {
    chosen = id;
    for (const n of points)
      n.el.setAttribute("aria-pressed", String(n.id === id));
    for (const { a, b, line } of links)
      line.classList.toggle("related", a.id === id || b.id === id);
    const neighbors = edges
      .filter((e) => e.source === id || e.target === id)
      .sort((a, b) => b.weight - a.weight);
    const selected = byId.get(id);
    const side = $("#neighbors");
    side.scrollTop = 0;
    side.innerHTML = `<div class="tag">已选实体</div><h2>${esc(
      selected.label,
    )}</h2>
      <small>提及 ${count(selected.mentionCount)} 次</small>
      ${action(
        ico("book") + "查看相关记忆",
        "entity",
        "primary",
      )}<hr><h3>共同出现</h3>
      ${neighbors
        .map((e) => {
          const n = byId.get(e.source === id ? e.target : e.source);
          return action(
            `<span>${esc(n.label)}</span><b>${count(e.weight)} 次</b>`,
            "choose",
            "neighbor",
            `data-id="${esc(n.id)}"`,
          );
        })
        .join("")}`;
  };
  network.select(chosen);
  bindGraph(svg, points, map, links, w, h);
}

function bindGraph(svg, points, map, links, w, h) {
  const { pins, view } = network;
  const clamp = (v, min, max) => Math.max(min, Math.min(v, max));
  const pad = w < 435 ? 38 : 52;
  function place(n, x, y) {
    n.x = clamp(x, pad, w - pad);
    n.y = clamp(y, n.r + 10, h - n.r - 27);
  }
  function paint() {
    for (const n of points)
      n.el.setAttribute("transform", `translate(${n.x},${n.y})`);
    for (const { a, b, line } of links) {
      line.setAttribute("x1", a.x);
      line.setAttribute("y1", a.y);
      line.setAttribute("x2", b.x);
      line.setAttribute("y2", b.y);
    }
  }
  // Use the original layout as the rest position. Only unpinned neighbors
  // respond to the springs, so a second drag never undoes the first one.
  const reducedMotion = window.matchMedia(
    "(prefers-reduced-motion: reduce)",
  ).matches;
  let frame,
    steps = 0;
  function relax() {
    frame = 0;
    if (!svg.isConnected) return;
    for (const p of points) {
      p.dx = (p.homeX - p.x) * 0.085;
      p.dy = (p.homeY - p.y) * 0.085;
    }
    for (const { a, b, length } of links) {
      const x = b.x - a.x,
        y = b.y - a.y;
      const force = 0.028 * (1 - length / Math.max(1, Math.hypot(x, y)));
      a.dx += x * force;
      a.dy += y * force;
      b.dx -= x * force;
      b.dy -= y * force;
    }
    for (let i = 0; i < points.length; i++) {
      const a = points[i];
      for (let j = 0; j < i; j++) {
        const b = points[j];
        const x = a.x - b.x || 0.01,
          y = a.y - b.y;
        const d = Math.hypot(x, y);
        const gap = a.r + b.r + (w < 435 ? 27 : 36);
        if (d >= gap) continue;
        const force = (0.36 * (gap - d)) / d;
        a.dx += x * force;
        a.dy += y * force;
        b.dx -= x * force;
        b.dy -= y * force;
      }
    }
    for (const p of points)
      if (!pins.has(p.id)) place(p, p.x + p.dx, p.y + p.dy);
    paint();
    if (--steps > 0) frame = requestAnimationFrame(relax);
  }
  function pin(p, x, y) {
    place(p, x, y);
    pins.set(p.id, [p.x / w, p.y / h]);
    steps = reducedMotion ? 1 : 42;
    if (!frame) frame = requestAnimationFrame(relax);
  }
  for (const p of points) {
    const pos = pins.get(p.id);
    if (pos) pin(p, pos[0] * w, pos[1] * h);
  }
  paint();

  function camera() {
    const z = view.zoom;
    const limit = 0.5 - 0.35 / z;
    view.x = clamp(view.x, -limit, limit);
    view.y = clamp(view.y, -limit, limit);
    svg.setAttribute(
      "viewBox",
      `${w * (0.5 + view.x - 0.5 / z)} ${h * (0.5 + view.y - 0.5 / z)} ${
        w / z
      } ${h / z}`,
    );
    svg.classList.toggle("zoomed", z > 1);
    $("#zoomOut").disabled = z <= 0.75;
    $("#zoomIn").disabled = z >= 2.5;
    $("#zoomLevel").textContent = Math.round(z * 100) + "%";
  }
  $("#zoomIn").onclick = () => {
    view.zoom = Math.min(2.5, view.zoom + 0.25);
    camera();
  };
  $("#zoomOut").onclick = () => {
    view.zoom = Math.max(0.75, view.zoom - 0.25);
    camera();
  };
  $("#resetGraph").onclick = () => {
    pins.clear();
    Object.assign(view, { zoom: 1, x: 0, y: 0 });
    drawGraph();
  };
  camera();

  // Freeze the inverse transform at pointer-down. Panning changes the viewBox
  // during the gesture, and the iframe may scale the whole SVG.
  let drag,
    moved = false;
  svg.onpointerdown = (e) => {
    if (!e.isPrimary || e.button !== 0 || drag) return;
    const target = e.target.closest(".point") || svg;
    const point = map.get(target.dataset.id);
    moved = false;
    drag = {
      id: e.pointerId,
      point,
      clientX: e.clientX,
      clientY: e.clientY,
      x: point?.x ?? view.x,
      y: point?.y ?? view.y,
      inverse: svg.getScreenCTM().inverse(),
    };
    target.setPointerCapture(e.pointerId);
  };
  svg.onpointermove = (e) => {
    if (drag?.id !== e.pointerId) return;
    const { point, x, y, inverse } = drag;
    const dx = e.clientX - drag.clientX,
      dy = e.clientY - drag.clientY;
    if (!moved && Math.hypot(dx, dy) < 4) return;
    moved = true;
    svg.classList.add("dragging");
    const delta = new DOMPoint(dx, dy, 0, 0).matrixTransform(inverse);
    if (point) pin(point, x + delta.x, y + delta.y);
    else {
      view.x = x - delta.x / w;
      view.y = y - delta.y / h;
      camera();
    }
  };
  svg.onpointerup =
    svg.onpointercancel =
    svg.onlostpointercapture =
      (e) => {
        if (drag?.id !== e.pointerId) return;
        drag = null;
        svg.classList.remove("dragging");
      };
  svg.onclick = (e) => {
    if (moved && e.detail > 0) e.stopPropagation();
  };
  svg.onkeydown = (e) => {
    const dir = {
      ArrowLeft: [-1, 0],
      ArrowRight: [1, 0],
      ArrowUp: [0, -1],
      ArrowDown: [0, 1],
    }[e.key];
    const n = map.get(e.target.dataset.id);
    if (!dir || !n) return;
    e.preventDefault();
    const distance = (e.shiftKey ? 32 : 10) / view.zoom;
    pin(n, n.x + dir[0] * distance, n.y + dir[1] * distance);
  };
}

function recallOutput(r) {
  if (!r?.at && !r?.sources?.facts) return empty("还没有召回快照");
  const f = r.sources?.facts || {},
    summary = r.sources?.summary;
  const timings = [
    ["主题检索", f.topic],
    ["上下文检索", f.context],
    ["普通召回", !f.topic && f.status ? f : null],
    ["会话摘要", summary],
  ].filter(([, v]) => v);
  const max = Math.max(1, ...timings.map(([, v]) => v.elapsed_ms || 0));
  return `<div class="between">${title(
    r.at ? "上次召回" : "测试结果",
    "gold",
  )}<span class="tag">${count(r.elapsed_ms)} ms</span></div>
 <div class="row wrap badges">${
   r.at
     ? `<small>${date(r.at)}</small><span class="chip">${esc(r.status)}</span>`
     : `<span class="chip">候选 ${count(r.candidates)}</span>`
 }<span class="chip">装入 ${count(r.count)} 条</span><span class="chip">${count(
   [...(r.body || "")].length,
 )} 字符</span>${
   r.omitted ? `<span class="tag warn">省略 ${count(r.omitted)} 条</span>` : ""
 }</div>
 ${timings
   .map(
     ([k, v]) =>
       `<div class="timing"><span>${k}</span><div class="track"><i style="width:${
         (v.elapsed_ms * 100) / max
       }%"></i></div><small>${esc(v.status)} · ${count(
         v.elapsed_ms,
       )} ms</small></div>`,
   )
   .join("")}
 <details><summary>查看检索词</summary><div class="pre">${esc(
   [r.topic, r.query].filter(Boolean).join("\n\n"),
 )}</div></details>
 ${r.selected?.map(record).join("") || ""}
 <details ${
   r.at ? "open" : ""
 }><summary>注入正文</summary><div class="pre">${esc(
   r.body || "没有注入记忆",
 )}</div></details>`;
}
function recall() {
  app.innerHTML = `<div class="grid recall"><form id="test" class="paper stack">
 ${title(
   "召回测试",
 )}<label>当前提问<textarea required maxlength="500" name="question" rows="4" placeholder="我们上次聊到的摄影地点是哪儿？"></textarea></label>
 <label><span>上一条消息 <small class="optional">可选</small></span><textarea name="previous" maxlength="1200" rows="2" placeholder="补充追问所需的上下文"></textarea></label>
 <div class="pair"><label>发言者 ID<input maxlength="120" name="sender" placeholder="可选"></label><label>昵称<input maxlength="120" name="nickname" placeholder="可选"></label></div>
 <button class="primary">${ico("send")} 开始测试</button>
 ${action("查看最近一次聊天召回", "snapshot")}</form>
 <div id="results" class="paper">${empty(
   "输入问题，试试会想起什么",
   "可查看检索耗时、候选记忆和注入正文",
   "reading",
 )}</div></div>`;
}

let maintenanceData;
const tickbox = (name, label, checked, hint = "") =>
  `<label class="toggle"><span>${label}${
    hint ? `<small>${hint}</small>` : ""
  }</span><input type="checkbox" name="${name}" ${
    checked ? "checked" : ""
  }></label>`;
const options = (entries, pick) =>
  entries
    .map(
      ([key, label]) =>
        `<option value="${esc(key)}" ${pick === key ? "selected" : ""}>${esc(
          label,
        )}</option>`,
    )
    .join("");
// Keep select values in the form. The shared list lives outside the animated
// page so it can open either above or below a field, even in the narrow iframe.
const menu = $("#choices");
let picker;
function closeChoices() {
  if (!picker) return;
  picker.button.setAttribute("aria-expanded", "false");
  picker.button.removeAttribute("aria-activedescendant");
  menu.hidden = true;
  menu.replaceChildren();
  picker = null;
}
function highlight(index) {
  const row = menu.children[index];
  if (!row) return;
  menu.children[picker.index]?.classList.remove("highlight");
  picker.index = index;
  row.classList.add("highlight");
  picker.button.setAttribute("aria-activedescendant", row.id);
  const y = row.offsetTop;
  if (y < menu.scrollTop) menu.scrollTop = y - 5;
  else if (y + row.offsetHeight > menu.scrollTop + menu.clientHeight)
    menu.scrollTop = y + row.offsetHeight - menu.clientHeight + 5;
}
function commitChoice(index) {
  const { select, button } = picker;
  closeChoices();
  button.focus({ preventScroll: true });
  if (select.selectedIndex === index) return;
  select.selectedIndex = index;
  select.dispatchEvent(new Event("change", { bubbles: true }));
}
function placeChoices() {
  if (!picker) return;
  const rect = picker.button.getBoundingClientRect();
  const width = document.documentElement.clientWidth;
  if (!picker.button.isConnected || rect.bottom < 0 || rect.top > innerHeight) {
    closeChoices();
    return;
  }
  const compact = picker.button.closest(".time-fields");
  const min = compact ? 90 : picker.select === scope ? 315 : 180;
  const size = Math.min(width - 20, Math.max(min, rect.width));
  menu.style.width = size + "px";
  menu.style.left = Math.max(10, Math.min(rect.left, width - 10 - size)) + "px";
  const below = innerHeight - rect.bottom - 16,
    above = rect.top - 16;
  const cap = picker.select.name === "weekday" ? 350 : 286;
  const up = below < Math.min(cap, menu.scrollHeight) && above > below;
  menu.classList.toggle("above", up);
  menu.style.maxHeight = Math.max(72, Math.min(up ? above : below, cap)) + "px";
  menu.style.top = up ? "auto" : rect.bottom + 6 + "px";
  menu.style.bottom = up ? innerHeight - rect.top + 6 + "px" : "auto";
}
function showChoices(select, button) {
  closeChoices();
  picker = { select, button, index: -1, typed: "", at: 0 };
  menu.setAttribute("aria-label", select.getAttribute("aria-label"));
  menu.innerHTML = Array.from(select.options, (option, i) => {
    const kind = option.dataset.kind;
    const mark = kind
      ? `<span class="session-icon">${ico(
          kind === "private" ? "person" : "users",
        )}</span>`
      : "";
    return `<div role="option" id="choice-${i}" aria-selected="${
      option.selected
    }">${mark}<span class="option-text">${esc(option.textContent)}</span>${ico(
      "check",
    )}</div>`;
  }).join("");
  button.setAttribute("aria-expanded", "true");
  menu.hidden = false;
  placeChoices();
  if (picker) highlight(select.selectedIndex);
}
function styleSelect(select) {
  const name = select.getAttribute("aria-label");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "choice";
  button.setAttribute("role", "combobox");
  button.setAttribute("aria-controls", "choices");
  button.setAttribute("aria-haspopup", "listbox");
  button.setAttribute("aria-expanded", "false");
  const icon = select.dataset.icon;
  button.innerHTML =
    (icon ? `<span class="choice-icon">${ico(icon)}</span>` : "") +
    '<span class="choice-label"></span>' +
    ico("down");
  select.before(button);
  select.hidden = true;
  function sync() {
    const label = select.selectedOptions[0]?.textContent || "选择会话";
    button.querySelector(".choice-label").textContent = label;
    if (select === scope) {
      button.querySelector(".choice-icon").innerHTML = ico(
        select.selectedOptions[0]?.dataset.kind === "private"
          ? "person"
          : "users",
      );
    }
    button.title = label;
    button.disabled = select.disabled;
    button.setAttribute("aria-label", name + "，" + label);
  }
  sync();
  select.addEventListener("change", sync);
  button.onclick = () =>
    picker?.button === button ? closeChoices() : showChoices(select, button);
  button.onkeydown = (e) => {
    if (e.ctrlKey || e.metaKey) return;
    const open = picker?.button === button;
    if (e.key === "Tab") {
      closeChoices();
      return;
    }
    if (e.key === "Escape") {
      if (open) {
        e.preventDefault();
        closeChoices();
      }
      return;
    }
    if (e.key === " " || e.key === "Enter") {
      e.preventDefault();
      if (e.repeat) return;
      if (open) commitChoice(picker.index);
      else showChoices(select, button);
      return;
    }
    const arrow = ["ArrowUp", "ArrowDown", "Home", "End"].includes(e.key);
    if (!arrow && (e.key.length !== 1 || e.altKey)) return;
    e.preventDefault();
    if (!open) showChoices(select, button);
    if (!picker) return;
    const last = select.length - 1;
    if (arrow) {
      const next = {
        Home: 0,
        End: last,
        ArrowUp: picker.index - 1,
        ArrowDown: picker.index + 1,
      }[e.key];
      highlight(Math.min(last, Math.max(0, next)));
    } else {
      const now = performance.now();
      picker.typed =
        (now - picker.at < 700 ? picker.typed : "") + e.key.toLowerCase();
      picker.at = now;
      const match = Array.from(select.options).findIndex((o) =>
        o.textContent.toLowerCase().includes(picker.typed),
      );
      if (match >= 0) highlight(match);
    }
  };
  return sync;
}
menu.onpointerdown = (e) => {
  if (e.pointerType === "mouse" && e.target !== menu) e.preventDefault();
};
menu.onclick = (e) => {
  const row = e.target.closest('[role="option"]');
  if (row && picker)
    commitChoice(Array.prototype.indexOf.call(menu.children, row));
};
for (const event of ["pointerdown", "focusin"])
  document.addEventListener(event, (e) => {
    if (picker && !menu.contains(e.target) && !picker.button.contains(e.target))
      closeChoices();
  });
window.addEventListener("blur", closeChoices);
window.addEventListener("scroll", placeChoices, { passive: true });
window.addEventListener("resize", placeChoices);
const syncScope = styleSelect(scope);
function planForm(data) {
  const p = data.plan;
  const [hour, minute] = p.time.split(":");
  const times = Array.from({ length: 60 }, (_, i) => {
    const n = String(i).padStart(2, "0");
    return [n, n];
  });
  const providers = [["", "关闭"], ...data.providers.map((id) => [id, id])];
  if (p.provider && !data.providers.includes(p.provider))
    providers.push([p.provider, p.provider + "（不可用）"]);
  return `<form class="paper stack" id="plan">
 <div class="between">${title("清理计划")}<small>${esc(data.zone)}</small></div>
 ${tickbox("enabled", "启用定时清理", p.enabled)}
 <div class="pair"><label>执行周期<select name="weekday" aria-label="执行周期" data-icon="calendar">${options(
   [
     "每天",
     "每周一",
     "每周二",
     "每周三",
     "每周四",
     "每周五",
     "每周六",
     "每周日",
   ].map((x, i) => [i - 1, x]),
   p.weekday,
 )}</select></label>
 <div class="time-group">执行时间<div class="time-fields">${ico("clock")}
 <select name="hour" aria-label="小时">${options(
   times.slice(0, 24),
   hour,
 )}</select><span>:</span>
 <select name="minute" aria-label="分钟">${options(times, minute)}</select>
 </div></div></div>
 <label>扫描范围<select name="limit" aria-label="扫描范围" data-icon="stack">${options(
   [50, 200, 500].map((n) => [n, `最近 ${n} 条记忆`]),
   p.limit,
 )}</select></label>
 <label>AI 审核模型<select name="provider" aria-label="AI 审核模型" data-icon="observation">${options(
   providers,
   p.provider,
 )}</select><small>每次最多核对 8 条事实与入库原文，疑点放入待审核。</small></label>
 ${tickbox(
   "archive",
   "自动归档同源重复",
   p.archive,
   "同一片段中内容、时间、归属一致的事实保留一条。",
 )}
 ${tickbox(
   "recover",
   "重试整合失败的记忆",
   p.recover,
   "对整个会话重试失败项，由 Hindsight 重新整合。",
 )}
 <button class="primary">${ico("check")} 保存计划</button></form>`;
}
function report(data) {
  const items = data.items.slice().sort((a, b) => b.at - a.at);
  const pending = items.filter((i) => i.status === "pending"),
    archived = items.filter((i) => i.status === "archived");
  const latest = data.history[0];
  const runs = data.history.slice(0, 12).reverse();
  const peak = Math.max(1, ...runs.flatMap((h) => [h.found, h.archived]));
  const card = (item) => `<article><div class="between"><span class="tag">${
    item.peer ? "同源重复" : "AI 疑点"
  }</span><time>${date(item.at)}</time></div>
 <p class="prose">${esc(item.text)}</p><small>${esc(item.reason)}</small>
 <div class="row wrap">${
   item.status === "archived"
     ? action("恢复记忆", "restore", "", `data-id="${esc(item.id)}"`)
     : action("查看来源", "detail", "link", `data-id="${esc(item.id)}"`) +
       (item.peer
         ? action("对照事实", "detail", "link", `data-id="${esc(item.peer)}"`)
         : "") +
       action("保留", "keep", "", `data-id="${esc(item.id)}"`) +
       action("归档", "archive", "danger", `data-id="${esc(item.id)}"`)
 }</div></article>`;
  return `<div class="between wrap">${title("清理记录", "gold")}<small>${
    data.running
      ? "扫描中"
      : data.next
      ? "下次执行 " + date(data.next, data.zone)
      : "定时清理已关闭"
  }</small></div>
 ${
   latest
     ? `<div class="counters">${[
         ["扫描事实", latest.scanned],
         ["AI 核对", latest.reviewed],
         ["新发现", latest.found],
         ["自动归档", latest.archived],
       ]
         .map(
           ([name, n]) => `<div><b>${count(n)}</b><small>${name}</small></div>`,
         )
         .join("")}</div>`
     : ""
 }
 ${
   runs.length > 1
     ? `<div class="between"><small>最近 ${count(runs.length)} 次</small>
 <div class="legend"><span><i class="dot world"></i>新发现</span><span><i class="dot experience"></i>自动归档</span></div></div>
 <div class="runs">${runs
   .map((h) => {
     const label = `${date(h.at)} · 发现 ${count(h.found)} · 归档 ${count(
       h.archived,
     )}`;
     return `<span role="img" tabindex="0" aria-label="${label}"><i style="height:${
       (h.found * 100) / peak
     }%"></i><i style="height:${(h.archived * 100) / peak}%"></i></span>`;
   })
   .join("")}</div>`
     : ""
 }
 <div class="between"><small>${
   latest
     ? `上次${latest.manual ? "手动扫描" : "定时清理"} · ${date(latest.at)}`
     : "按已保存的设置扫描"
 }</small>
 ${action(
   data.running ? "扫描中…" : "立即扫描",
   "scan",
   "",
   data.running ? "disabled" : "",
 )}</div>
 ${
   latest?.review_errors
     ? `<p class="warn">AI 审核失败 ${count(
         latest.review_errors,
       )} 条，请检查模型。</p>`
     : ""
 }
 ${latest?.error ? `<p class="warn">${esc(latest.error)}</p>` : ""}
 <hr>
 <details open><summary>待审核 · ${pending.length}</summary>${
   pending.map(card).join("") ||
   empty("暂无待审核记忆", "", data.running ? "notes" : "ok")
 }</details>
 <details><summary>已归档 · ${archived.length}</summary>${
   archived.map(card).join("") || "<p>暂无归档记录</p>"
 }</details>
 <details><summary>运行历史 · ${data.history.length}</summary>${
   data.history
     .map(
       (h) => `<article><b>${date(h.at)} · ${
         h.manual ? "手动扫描" : "定时清理"
       }</b><p>扫描 ${count(h.scanned)} · 发现 ${count(h.found)} · 归档 ${count(
         h.archived,
       )} · 恢复整合 ${count(h.recovered)}</p>
 ${
   h.review_errors
     ? `<small>AI 审核失败 ${count(h.review_errors)} 条</small>`
     : ""
 }
 ${
   h.skipped
     ? `<small>跳过 ${count(h.skipped)} 条已变更或无法归档的事实</small>`
     : ""
 }
 ${h.error ? `<span class="warn">${esc(h.error)}</span>` : ""}</article>`,
     )
     .join("") || "<p>暂无运行记录</p>"
 }</details>`;
}
async function maintenance(poll = false) {
  const at = version;
  clearTimeout(timer);
  if (!poll)
    app.innerHTML = `<div class="grid maintenance">
  ${paper(title("清理计划") + skeleton(6), "plan-wait")}
  ${paper(title("清理记录", "gold") + skeleton(5), "report-wait")}</div>`;
  try {
    const data = await api("maintenance");
    if (at !== version) return;
    maintenanceData = data;
    if (poll && $("#report")) {
      const panel = $("#report");
      const open = Array.from(panel.querySelectorAll("details"), (d) => d.open);
      panel.innerHTML = report(data);
      panel.querySelectorAll("details").forEach((d, i) => {
        if (i < open.length) d.open = open[i];
      });
    } else {
      const grid = app.firstElementChild;
      grid.innerHTML =
        planForm(data) + `<div class="paper" id="report">${report(data)}</div>`;
      grid.querySelectorAll("select").forEach(styleSelect);
      grid.classList.add("resolved");
    }
    if (data.running) timer = setTimeout(() => maintenance(true), 2600);
  } catch (e) {
    if (at === version) {
      if (poll && $("#report")) toast(info(e));
      else app.innerHTML = paper(tooltip(info(e)));
    }
  }
}
async function change(op, params, msg) {
  const at = version;
  const result = await api(op, params);
  if (at !== version) return;
  if (result.busy) {
    toast("当前会话正在扫描，请稍后重试");
    return;
  }
  toast(msg);
  await maintenance(true);
}
function planValues(form) {
  const f = new FormData(form);
  return {
    enabled: f.has("enabled"),
    weekday: Number(f.get("weekday")),
    time: f.get("hour") + ":" + f.get("minute"),
    limit: Number(f.get("limit")),
    archive: f.has("archive"),
    recover: f.has("recover"),
    provider: f.get("provider"),
  };
}
const tabNames = Object.keys(tabs);
nav.style.setProperty("--tabs", tabNames.length);
nav.innerHTML = Object.entries(tabs)
  .map(([key, label]) =>
    action(ico(key) + `<span>${label}</span>`, "nav", "", `data-key="${key}"`),
  )
  .join("");
function navigate(tab) {
  clearTimeout(timer);
  closeChoices();
  version++;
  $("#toast").hidden = true;
  drawer.close();
  $("#confirm").close();
  inside.replaceChildren();
  network = undefined;
  maintenanceData = undefined;
  const nextIndex = tabNames.indexOf(tab);
  const direction = Math.sign(nextIndex - tabNames.indexOf(current));
  current = tab;
  for (const button of nav.children) {
    const active = button.dataset.key === tab;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  nav.style.setProperty("--index", nextIndex);
  nav.hidden = false;
  const portrait = $(".mascot img");
  const face = {
    home: "inspect",
    graph: "inspect",
    book: "notes",
    search: "notes",
    broom: "ok",
  }[tab];
  if (portrait.dataset.pose !== face) {
    portrait.dataset.pose = face;
    portrait.src = `./seio/${face}.png`;
    portrait.classList.toggle("wave");
  }
  const top = nav.offsetTop;
  document.querySelector("main").style.minHeight = `calc(100svh + ${Math.min(
    top,
    Math.max(0, window.scrollY),
  )}px)`;
  if (window.scrollY > top) window.scrollTo(0, top);
  app.replaceChildren();
  app.style.setProperty("--shift", direction * 9 + "px");
  ({
    home: dashboard,
    book: browser,
    graph,
    search: recall,
    broom: maintenance,
  })[tab]();
  app.firstElementChild.classList.add("enter-page");
}
async function start() {
  const id = ++version;
  clearTimeout(timer);
  closeChoices();
  drawer.close();
  $("#confirm").close();
  const last = scope.value;
  scope.disabled = true;
  syncScope();
  const refresh = $("#reload");
  refresh.disabled = true;
  refresh.classList.add("refreshing");
  app.inert = true;
  nav.inert = true;
  try {
    if (!bridge) throw Error("请从 AstrBot 的扩展功能打开记忆手账。");
    const data = await api("sessions");
    if (id !== version) return;
    scope.innerHTML = options(
      data.sessions.map((s) => {
        const [platform, , ...rest] = s.umo.split(":");
        return [
          s.umo,
          `${{ group: "群聊", private: "私聊" }[s.type] || "会话"} · ${
            rest.join(":") || s.umo
          } · ${platform}`,
        ];
      }),
      last,
    );
    data.sessions.forEach((session, i) => {
      scope.options[i].dataset.kind = session.type;
    });
    if (!data.sessions.length) {
      nav.hidden = true;
      scope.innerHTML = "<option>未启用会话</option>";
      app.innerHTML = paper(
        empty("还没有启用记忆的会话", "在目标群聊或私聊中发送 /hmem enable"),
      );
      return;
    }
    if (!data.configured) {
      nav.hidden = true;
      app.innerHTML = paper(
        empty(
          "尚未连接 Hindsight",
          "请填写插件配置中的 API 地址和密钥后重载插件",
          "error",
        ),
      );
      return;
    }
    if (scope.value !== last) {
      resetBrowser();
      current = "home";
    }
    scope.disabled = false;
    scope.title = scope.value;
    navigate(current);
  } catch (e) {
    if (id === version) {
      nav.hidden = true;
      app.innerHTML = paper(tooltip(info(e)));
    }
  } finally {
    syncScope();
    app.inert = nav.inert = refresh.disabled = false;
    refresh.classList.remove("refreshing");
  }
}
document.addEventListener("submit", async (e) => {
  const form = e.target;
  if (form.method === "dialog") return;
  e.preventDefault();
  const data = new FormData(form),
    at = version;
  if (form.id === "find") {
    browse.query = String(data.get("query")).trim();
    browse.page = 1;
    browser();
    return;
  }
  const button = e.submitter;
  if (button) button.disabled = true;
  try {
    if (form.id === "test") {
      const out = $("#results");
      out.innerHTML = loading;
      await fill(out, async () =>
        recallOutput(await api("recall", Object.fromEntries(data))),
      );
    } else if (form.id === "plan") {
      const plan = planValues(form);
      const prev = maintenanceData.plan;
      if (
        plan.enabled &&
        (plan.archive || plan.recover || plan.provider) &&
        Object.keys(plan).some((k) => plan[k] !== prev[k])
      ) {
        const effects = [
          plan.archive ? "自动归档同源重复项" : "",
          plan.recover ? "重试整合" : "",
          plan.provider ? `将事实和对应原文发给 ${plan.provider} 审核` : "",
        ].filter(Boolean);
        if (
          !(await ask(
            "保存定时清理计划？",
            `${scope.selectedOptions[0].textContent} 将按计划${effects.join(
              "、",
            )}。`,
          ))
        )
          return;
      }
      if (at === version) await change("schedule", { plan }, "计划已保存");
    }
  } catch (err) {
    if (at === version) toast(info(err));
  } finally {
    if (button) button.disabled = false;
  }
});
document.addEventListener("click", async (e) => {
  const el = e.target.closest("[data-do]");
  if (!el) return;
  const { do: op, id, key, kind } = el.dataset;
  const at = version;
  try {
    switch (op) {
      case "nav":
        if (current === key) break;
        if (key === "book") resetBrowser();
        navigate(key);
        break;
      case "retry":
        start();
        break;
      case "period":
        if (period === el.dataset.period) break;
        period = el.dataset.period;
        trend();
        break;
      case "filter":
        resetBrowser();
        browse.kind = kind || "";
        navigate("book");
        break;
      case "kind":
        if (
          kind === browse.kind &&
          browse.query === $("#find input").value.trim()
        )
          break;
        browse.query = $("#find input").value.trim();
        browse.kind = kind;
        browse.page = 1;
        browser();
        break;
      case "unpin":
        browse.entity = "";
        browse.label = "";
        browse.page = 1;
        browser();
        break;
      case "page":
        browse.page = Number(el.dataset.page);
        browser();
        nav.scrollIntoView({ block: "nearest" });
        break;
      case "detail":
        detail(id);
        break;
      case "queue":
        queuePanel(Number(el.dataset.page) || 1);
        break;
      case "summary":
        summaryPanel();
        break;
      case "choose":
        network.select(id);
        break;
      case "entity":
        resetBrowser();
        browse.entity = chosen;
        browse.label = network.byId.get(chosen).label;
        navigate("book");
        break;
      case "snapshot":
        openPanel("聊天召回", async () => recallOutput(await api("snapshot")));
        break;
      case "scan": {
        const saved = maintenanceData.plan;
        const plan = planValues($("#plan"));
        if (Object.keys(plan).some((k) => plan[k] !== saved[k])) {
          toast("请先保存更改后的计划");
          return;
        }
        if (
          saved.provider &&
          !(await ask(
            "立即扫描？",
            `本次使用 ${saved.provider} 审核最多 8 条事实和对应原文。`,
          ))
        )
          return;
        if (at === version) await change("scan", {}, "扫描已开始");
        break;
      }
      case "archive":
      case "restore":
      case "keep": {
        if (
          op !== "keep" &&
          !(await ask(
            op === "archive" ? "归档这条记忆？" : "恢复这条记忆？",
            op === "archive"
              ? "归档后将从召回中移除，可在已归档列表中恢复。"
              : "恢复后会重新参与召回和整合。",
          ))
        )
          return;
        if (at === version)
          await change("review", { id, decision: op }, "已更新审核结果");
        break;
      }
    }
  } catch (err) {
    if (at === version) toast(info(err));
  }
});
$("#close").onclick = () => drawer.close();
$("#back").onclick = () => {
  backstack.pop();
  openPanel(...backstack.pop(), true);
};
drawer.onclick = (e) => {
  if (e.target === drawer && e.clientX < drawer.getBoundingClientRect().left)
    drawer.close();
};
drawer.onclose = () => {
  if (!drawer.open) inside.replaceChildren();
};
$("#reload").onclick = start;
scope.onchange = () => {
  scope.title = scope.value;
  resetBrowser();
  navigate("home");
};
document.addEventListener("keydown", (e) => {
  if ((e.key === "Enter" || e.key === " ") && e.target.matches(".point")) {
    e.preventDefault();
    e.target.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  }
});
document
  .querySelectorAll("[data-icon]")
  .forEach((el) => (el.innerHTML = ico(el.dataset.icon)));
let resize;
window.addEventListener("resize", () => {
  clearTimeout(resize);
  resize = setTimeout(() => {
    if ($("#trend")) trend();
    if ($("#map") && network) drawGraph();
  }, 160);
});
if (bridge) {
  bridge.onContext(theme);
  bridge
    .ready()
    .then((ctx) => {
      theme(ctx);
      start();
    })
    .catch((err) => {
      app.innerHTML = paper(tooltip(info(err)));
    });
} else start();
