// Painel do Caçador de Ofertas. Sem framework: lê os JSONs de dados/ e desenha.
"use strict";

const $ = (s) => document.querySelector(s);
const BRL = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const brl = (v) => (v == null ? "-" : BRL.format(v));
const pct = (v) => `${Math.round(v * 100)}%`;
const norm = (s) => (s || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const PAGE = 60;

let NOMES = {};
let ALL = [];        // produtos
let view = [];       // depois dos filtros
let shown = 0;
const histCache = {};

const loja = (k) => NOMES[k] || k;

function since(iso) {
  const min = Math.round((Date.now() - new Date(iso)) / 60000);
  if (min < 1) return "agora";
  if (min < 60) return `há ${min} min`;
  const h = Math.round(min / 60);
  return h < 48 ? `há ${h}h` : `há ${Math.round(h / 24)} dias`;
}

function img(src, cls = "") {
  return src
    ? `<img class="${cls}" src="${esc(src)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.replaceWith(Object.assign(document.createElement('span'),{className:'noimg',textContent:'📦'}))">`
    : `<span class="noimg">📦</span>`;
}

// desconto vs mediana dos dias anteriores (o mesmo raciocínio do robô)
const abaixo = (p) => (p.mediana && p.preco < p.mediana ? 1 - p.preco / p.mediana : 0);

function card(p, extra = "") {
  const d = abaixo(p);
  const pill = extra || (d >= 0.05 ? `<span class="pill">-${pct(d)}</span>` : "");
  const sub = p.mediana ? `mediana ${brl(p.mediana)} · ${p.dias} dia${p.dias > 1 ? "s" : ""}` : "produto novo";
  return `<button class="card" data-key="${esc(p.key)}">
    <div class="ph">${img(p.img)}<span class="badge">${esc(loja(p.loja))}</span>${pill}</div>
    <div class="body"><div class="title">${esc(p.titulo)}</div>
      <div class="price">${brl(p.preco)}</div><div class="sub">${sub}</div></div></button>`;
}

// ---------------------------------------------------------------- seções do topo
function renderResumo(r) {
  $("#meta").innerHTML = `${r.total.toLocaleString("pt-BR")} produtos · atualizado ${since(r.gerado)}`;

  const q = r.quedas.filter((x) => x.queda >= 0.03);
  $("#quedas").innerHTML = q.length
    ? q.map((x) => card({ key: x.key, loja: x.loja, titulo: x.titulo, img: x.img, preco: x.agora, mediana: null },
        `<span class="pill">-${pct(x.queda)}</span>`).replace('<div class="sub">produto novo</div>',
        `<div class="sub">antes ${brl(x.antes)}</div>`)).join("")
    : `<div class="empty">Nada caiu 3%+ hoje (ainda). O dia começa à meia-noite, horário de Brasília.</div>`;

  const conf = { alta: "alta", "média": "média", baixa: "baixa", conferir: "conferir", promo: "promo" };
  $("#alertas").innerHTML = r.alertas.length
    ? r.alertas.map((a) => `<li data-key="${esc(a.key)}">
        ${a.img ? `<img class="mini" src="${esc(a.img)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : `<span class="mini"></span>`}
        <div style="min-width:0"><div class="t"><a href="${esc(a.url)}" target="_blank" rel="noopener">${esc(a.titulo)}</a></div>
          <div class="sub"><span class="tag">${esc(a.tipo === "erro" ? conf[a.confianca] || a.confianca : a.tipo)}</span>${esc(loja(a.loja))} · ${since(a.ts)}</div></div>
        <div class="r"><b>${brl(a.preco)}</b><div class="sub">-${pct(a.queda)}</div></div></li>`).join("")
    : `<div class="empty">Nenhum alerta guardado ainda. Os próximos aparecem aqui.</div>`;

  const st = Object.entries(r.status).sort(([a], [b]) => loja(a).localeCompare(loja(b)));
  $("#status").innerHTML = st.map(([k, s]) => {
    const fresh = Date.now() - new Date(s.ts) < 3 * 3600e3;
    const cls = s.ok ? (fresh ? "ok" : "warn") : "bad";
    const ic = { ok: "✓", warn: "!", bad: "✕" }[cls];
    const label = s.ok ? (fresh ? "funcionando" : "sem rodar há um tempo") : "fora do ar";
    const d = s.ok ? `${esc(s.msg)} · ${since(s.ts)}`
      : `${esc(s.msg.split(" (")[0].toLowerCase())}${s.ultimo_ok ? ` · último ok ${since(s.ultimo_ok)}` : ""}`;
    return `<li class="${cls}"><div class="nm"><span class="ic" aria-hidden="true">${ic}</span>${esc(loja(k))}</div>
      <div class="d">${label} · ${d}</div></li>`;
  }).join("") || `<div class="empty">Sem status ainda.</div>`;
}

// ---------------------------------------------------------------- lista com filtros
function applyFilters() {
  const terms = norm($("#q").value).split(/\s+/).filter(Boolean);
  const lj = $("#loja").value;
  const pmin = parseFloat($("#pmin").value) || 0;
  const pmax = parseFloat($("#pmax").value) || Infinity;
  const so = $("#soqueda").checked;
  view = ALL.filter((p) => (!lj || p.loja === lj) && p.preco >= pmin && p.preco <= pmax
    && (!so || abaixo(p) > 0) && terms.every((t) => p._n.includes(t)));
  const ord = $("#ordem").value;
  const by = {
    // empate (ex.: ninguém com histórico ainda): maior queda em 24h, depois o mais caro (tende a ser o eletrônico de verdade)
    desconto: (a, b) => abaixo(b) - abaixo(a) || (b.queda24 || 0) - (a.queda24 || 0) || b.preco - a.preco,
    queda24: (a, b) => (b.queda24 || 0) - (a.queda24 || 0),
    menor: (a, b) => a.preco - b.preco,
    maior: (a, b) => b.preco - a.preco,
    nome: (a, b) => a.titulo.localeCompare(b.titulo, "pt-BR"),
  }[ord];
  view.sort(by);
  shown = 0;
  $("#grid").innerHTML = "";
  $("#count").textContent = `${view.length.toLocaleString("pt-BR")} de ${ALL.length.toLocaleString("pt-BR")}`;
  more();
}

function more() {
  const next = view.slice(shown, shown + PAGE);
  $("#grid").insertAdjacentHTML("beforeend", next.map((p) => card(p)).join(""));
  shown += next.length;
  $("#mais").hidden = shown >= view.length;
  if (!view.length) $("#grid").innerHTML = `<div class="empty">Nada com esses filtros 🤷</div>`;
}

// ---------------------------------------------------------------- detalhe + gráfico
async function hist(p) {
  const f = String(p.shard).padStart(2, "0");
  if (!histCache[f]) histCache[f] = fetch(`dados/hist/${f}.json`).then((r) => r.json());
  return (await histCache[f])[p.key] || [];
}

function chart(points, width) {
  // uma série só: linha 2px na cor 1, grade discreta, rótulo só no menor preço e no atual
  const W = Math.max(300, Math.round(width)), H = 240, L = 72, R = 16, T = 16, B = 28;
  const ys = points.map((x) => x[1]);
  let lo = Math.min(...ys), hi = Math.max(...ys);
  const pad = (hi - lo) * 0.2 || hi * 0.05;
  lo -= pad; hi += pad;
  const t0 = new Date(points[0][0]).getTime(), t1 = new Date(points[points.length - 1][0]).getTime();
  const X = (d) => L + (t1 === t0 ? (W - L - R) / 2 : ((new Date(d).getTime() - t0) / (t1 - t0)) * (W - L - R));
  const Y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const grid = [0, 1, 2, 3].map((i) => lo + ((hi - lo) * i) / 3);
  const path = points.map(([d, v], i) => `${i ? "L" : "M"}${X(d).toFixed(1)},${Y(v).toFixed(1)}`).join("");
  const iMin = ys.indexOf(Math.min(...ys)), iLast = ys.length - 1;
  const dfmt = (d) => d.slice(8, 10) + "/" + d.slice(5, 7);
  const lbl = (i, txt, dy, anchor) => `<text x="${X(points[i][0])}" y="${Y(ys[i]) + dy}" text-anchor="${anchor}" style="fill:var(--text-primary)">${txt}</text>`;
  const xt = points.length <= 6 ? points.map((p) => p[0]) : [points[0][0], points[Math.floor(points.length / 2)][0], points[iLast][0]];
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Histórico de preço">
    ${grid.map((g) => `<line x1="${L}" x2="${W - R}" y1="${Y(g)}" y2="${Y(g)}" stroke="var(--line)"/>
      <text x="${L - 8}" y="${Y(g) + 4}" text-anchor="end">${brl(g).replace(/,\d\d$/, "")}</text>`).join("")}
    ${xt.map((d) => `<text x="${X(d)}" y="${H - 8}" text-anchor="middle">${dfmt(d)}</text>`).join("")}
    <path d="${path}" fill="none" stroke="var(--series-1)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>
    ${points.map(([d, v]) => `<circle cx="${X(d)}" cy="${Y(v)}" r="4" fill="var(--series-1)" stroke="var(--surface-1)" stroke-width="2"/>`).join("")}
    ${iMin !== iLast ? lbl(iMin, `menor ${brl(ys[iMin])}`, 18, "middle") : ""}
    ${lbl(iLast, `agora ${brl(ys[iLast])}`, -10, "end")}
    <line class="cross" y1="${T}" y2="${H - B}" stroke="var(--text-secondary)" stroke-dasharray="3 3" visibility="hidden"/>
    <rect x="${L}" y="0" width="${W - L - R}" height="${H}" fill="transparent" class="hit"/>
  </svg>`;
}

function wireTooltip(wrap, points) {
  const svg = wrap.querySelector("svg"), tip = wrap.querySelector(".tip"), cross = svg.querySelector(".cross");
  const vb = svg.viewBox.baseVal;
  const xs = [...svg.querySelectorAll("circle")].map((c) => +c.getAttribute("cx"));
  const move = (ev) => {
    const r = svg.getBoundingClientRect();
    const x = ((ev.clientX - r.left) / r.width) * vb.width;
    let i = 0;
    xs.forEach((cx, j) => { if (Math.abs(cx - x) < Math.abs(xs[i] - x)) i = j; });
    const c = svg.querySelectorAll("circle")[i];
    cross.setAttribute("x1", xs[i]); cross.setAttribute("x2", xs[i]); cross.setAttribute("visibility", "visible");
    const [d, v] = points[i];
    tip.innerHTML = `${d.slice(8, 10)}/${d.slice(5, 7)} · <b>${brl(v)}</b>`;
    tip.style.left = `${(xs[i] / vb.width) * r.width}px`;
    tip.style.top = `${(+c.getAttribute("cy") / vb.height) * r.height}px`;
    tip.hidden = false;
  };
  svg.addEventListener("pointermove", move);
  svg.addEventListener("pointerdown", move);
  svg.addEventListener("pointerleave", () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); });
}

async function openProduct(key) {
  const p = ALL.find((x) => x.key === key);
  if (!p) return;
  const d = abaixo(p);
  $("#detalhe").innerHTML = `<div class="det">
      <div class="ph">${img(p.img)}<span class="badge">${esc(loja(p.loja))}</span></div>
      <div><h3>${esc(p.titulo)}</h3>
        <div class="price" style="font-size:26px">${brl(p.preco)}</div>
        <div class="sub">${p.vendedor ? `vendido por ${esc(p.vendedor)}` : ""}${p.de && p.de > p.preco ? ` · "de" ${brl(p.de)}` : ""}</div>
        <div class="stats">
          <div class="stat"><div class="k">Mediana antes de hoje</div><div class="v">${brl(p.mediana)}</div></div>
          <div class="stat"><div class="k">Vs. mediana</div><div class="v">${d > 0 ? "-" + pct(d) : p.mediana ? "+" + pct(p.preco / p.mediana - 1) : "-"}</div></div>
          <div class="stat"><div class="k">Menor em 30 dias</div><div class="v">${brl(p.min)}</div></div>
          <div class="stat"><div class="k">Maior em 30 dias</div><div class="v">${brl(p.max)}</div></div>
        </div>
        <a class="go" href="${esc(p.url)}" target="_blank" rel="noopener">🛒 Abrir na ${esc(loja(p.loja))}</a>
      </div></div>
    <div class="chart-wrap" id="cw"><h4>Menor preço por dia, últimos 30 dias</h4><div class="sub">carregando…</div></div>`;
  $("#modal").showModal();
  const pts = await hist(p);
  const cw = $("#cw");
  if (pts.length < 2) {
    cw.innerHTML = `<h4>Menor preço por dia, últimos 30 dias</h4><div class="sub">Só ${pts.length} dia de histórico até agora, o gráfico aparece a partir do 2º.</div>`;
    return;
  }
  cw.innerHTML = `<h4>Menor preço por dia, últimos 30 dias</h4>${chart(pts, cw.clientWidth)}<div class="tip" hidden></div>
    <button class="tablebtn">ver como tabela</button><div class="tbl"></div>`;
  wireTooltip(cw, pts);
  cw.querySelector(".tablebtn").onclick = (ev) => {
    const t = cw.querySelector(".tbl");
    t.innerHTML = t.innerHTML ? "" : `<table class="hist"><tr><th>Dia</th><th>Menor preço</th></tr>${pts.slice().reverse()
      .map(([d, v]) => `<tr><td>${d.slice(8, 10)}/${d.slice(5, 7)}</td><td>${brl(v)}</td></tr>`).join("")}</table>`;
    ev.target.textContent = t.innerHTML ? "esconder tabela" : "ver como tabela";
  };
}

// ---------------------------------------------------------------- boot
async function boot() {
  const [resumo, prod] = await Promise.all([
    fetch("dados/resumo.json", { cache: "no-cache" }).then((r) => r.json()),
    fetch("dados/produtos.json", { cache: "no-cache" }).then((r) => r.json()),
  ]);
  NOMES = resumo.lojas_nomes || {};
  ALL = prod.linhas.map((row) => {
    const o = Object.fromEntries(prod.cols.map((c, i) => [c, row[i]]));
    o._n = norm(o.titulo);
    return o;
  });
  renderResumo(resumo);
  const lojas = [...new Set(ALL.map((p) => p.loja))].sort((a, b) => loja(a).localeCompare(loja(b)));
  $("#loja").insertAdjacentHTML("beforeend", lojas.map((l) => `<option value="${esc(l)}">${esc(loja(l))}</option>`).join(""));
  applyFilters();

  let timer;
  for (const id of ["#q", "#pmin", "#pmax"]) $(id).addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(applyFilters, 180); });
  for (const id of ["#loja", "#ordem", "#soqueda"]) $(id).addEventListener("change", applyFilters);
  $("#mais").addEventListener("click", more);
  new IntersectionObserver((es) => { if (es[0].isIntersecting && !$("#mais").hidden) more(); }, { rootMargin: "600px" }).observe($("#mais"));
  document.addEventListener("click", (ev) => {
    const c = ev.target.closest(".card, .alerts li");
    if (c && !ev.target.closest("a")) openProduct(c.dataset.key);
  });
  $("#fechar").onclick = () => $("#modal").close();
  $("#modal").addEventListener("click", (ev) => { if (ev.target.id === "modal") $("#modal").close(); });
}

boot().catch((err) => {
  $("#meta").textContent = "não consegui carregar os dados 😢";
  console.error(err);
});
