/* OnCall Copilot architecture explorer. Vanilla JS, no dependencies.
   Views are selected by location.hash; window.PRINT renders every view in one document. */
(function () {
  "use strict";
  const D = window.DATA;
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const compById = Object.fromEntries(D.components.map((c) => [c.id, c]));
  const nodeById = Object.fromEntries(D.map.nodes.map((n) => [n.id, n]));
  const decById = Object.fromEntries(D.decisions.map((d) => [d.id, d]));
  const primerById = Object.fromEntries(D.primers.map((p) => [p.id, p]));
  const KIND = { ours: ["ours", "Our code"], external: ["", "External"], lab: ["", "Lab / test infra"] };

  // ── inline markdown: `code`, **bold**, *italic*
  function inline(s) {
    return String(s).split(/(`[^`]+`)/g).map((part) => {
      if (part.startsWith("`") && part.endsWith("`") && part.length > 1) return "<code>" + esc(part.slice(1, -1)) + "</code>";
      return esc(part).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/(^|[^*\w])\*([^*\s][^*]*?)\*(?!\w)/g, "$1<em>$2</em>");
    }).join("");
  }

  // ── tiny syntax highlighter (comments, strings, keywords)
  const KW = {
    python: "def async await return class if else elif for in not and or is None True False import from as with raise try except lambda while pass",
    sql: "SELECT FROM WHERE WITH AS ORDER BY LIMIT GROUP UNION ALL CREATE TABLE INDEX ON USING PRIMARY KEY REFERENCES NOT NULL DEFAULT UNIQUE IN AND OR SUM OVER GENERATED ALWAYS STORED DESC",
    ts: "export function const return new let if else import from",
    promql: "sum rate by histogram_quantile",
    yaml: "", json: "", text: "",
  };
  const COMMENT = { python: "#[^\\n]*", yaml: "#[^\\n]*", promql: "#[^\\n]*", sql: "--[^\\n]*", ts: "//[^\\n]*" };
  function highlight(code, lang) {
    if (lang === "text") return esc(code);
    const kw = new Set((KW[lang] || "").split(" ").filter(Boolean));
    const c = COMMENT[lang];
    const re = new RegExp((c ? "(" + c + ")|" : "()") + "(\"(?:[^\"\\\\\\n]|\\\\.)*\"|'(?:[^'\\\\\\n]|\\\\.)*')|([A-Za-z_][\\w]*)", "g");
    let out = "", last = 0, m;
    while ((m = re.exec(code))) {
      if (m[0] === "") { re.lastIndex++; continue; }
      out += esc(code.slice(last, m.index));
      if (m[1]) out += '<span class="c">' + esc(m[1]) + "</span>";
      else if (m[2]) out += '<span class="s">' + esc(m[2]) + "</span>";
      else if (m[3] && kw.has(m[3])) out += '<span class="k">' + esc(m[3]) + "</span>";
      else out += esc(m[0]);
      last = re.lastIndex;
    }
    return out + esc(code.slice(last));
  }

  // ── content blocks
  function table(t, opts = {}) {
    const head = "<tr>" + t.head.map((h) => "<th>" + inline(h) + "</th>").join("") + "</tr>";
    const rows = t.rows.map((r, i) => "<tr" + (opts.chosen === i ? ' class="chosen"' : "") + ">" + r.map((c) => "<td>" + inline(c) + "</td>").join("") + "</tr>").join("");
    return '<div class="table-wrap"><table><thead>' + head + "</thead><tbody>" + rows + "</tbody></table></div>";
  }
  let codeSeq = 0;
  function blocks(list) {
    return list.map((b) => {
      if (b.h) return "<h3>" + inline(b.h) + "</h3>";
      if (b.p) return "<p>" + inline(b.p) + "</p>";
      if (b.ul) return "<ul>" + b.ul.map((x) => "<li>" + inline(x) + "</li>").join("") + "</ul>";
      if (b.ol) return "<ol>" + b.ol.map((x) => "<li>" + inline(x) + "</li>").join("") + "</ol>";
      if (b.note) return '<div class="note">' + inline(b.note) + "</div>";
      if (b.table) return table(b.table);
      if (b.pipe) return '<div class="pipe" role="list">' + b.pipe.map((x, i) => (i ? '<span class="ar" aria-hidden="true">→</span>' : "") + '<span class="st" role="listitem">' + inline(x) + "</span>").join("") + "</div>";
      if (b.code) {
        const id = "code-" + ++codeSeq;
        return '<div class="code"><div class="ttl"><span>' + esc(b.code.title || b.code.lang) + '</span><button type="button" class="no-print" data-copy="' + id + '">Copy</button></div><pre id="' + id + '"><code>' + highlight(b.code.code, b.code.lang) + "</code></pre></div>";
      }
      return "";
    }).join("");
  }

  // ── SVG helpers
  const ptsToPath = (pts) => "M" + pts.map((p) => p.join(" ")).join(" L");
  function markers(pfx) {
    const m = (id, cls) => '<marker id="' + pfx + id + '" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" class="ah ' + cls + '"/></marker>';
    return "<defs>" + m("m", "") + m("a", "acc") + m("h", "hl") + m("f", "fg") + "</defs>";
  }
  function edgeLabel(e) {
    if (!e.label) return "";
    const anchor = e.anchor || "start";
    if (e.rot) return '<text class="lb" text-anchor="middle" transform="translate(' + e.lx + " " + e.ly + ') rotate(-90)">' + esc(e.label) + "</text>";
    return '<text class="lb" x="' + e.lx + '" y="' + e.ly + '" text-anchor="' + anchor + '">' + esc(e.label) + "</text>";
  }

  // ── the system map
  let mapSeq = 0;
  function mapSVG(opts = {}) {
    const pfx = "map" + ++mapSeq + "-";
    const mode = opts.mode || "live";
    const [W, H] = D.map.viewBox;
    let s = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="System map of OnCall Copilot: triggers at the top, the FastAPI app with the agent graph, guardrails, retriever, MCP client and LLM gateway in the middle, our three MCP servers below it, and the OpenTelemetry Demo target system at the bottom. Only the remediation server can change the target, and only with an approval." data-pfx="' + pfx + '">';
    s += markers(pfx);
    for (const z of D.map.zones) {
      s += '<rect class="zone" x="' + z.x + '" y="' + z.y + '" width="' + z.w + '" height="' + z.h + '" rx="10"/>';
      s += '<text class="zone-t" x="' + (z.x + 16) + '" y="' + (z.y + 17) + '" data-live="' + esc(z.label) + '" data-ci="' + esc(z.ciLabel || z.label) + '">' + esc(mode === "ci" && z.ciLabel ? z.ciLabel : z.label) + "</text>";
    }
    for (const n of D.map.nodes) {
      const hidden = n.mode && n.mode !== mode ? " hidden" : "";
      const cls = "nd" + (n.acc ? " acc" : "") + (n.band ? " band" : "") + (opts.interactive && compById[n.id] ? " click" : "") + hidden;
      const attrs = opts.interactive && compById[n.id] ? ' tabindex="0" role="button" aria-label="' + esc(n.title) + '"' : "";
      s += '<g class="' + cls + '" data-id="' + n.id + '"' + (n.mode ? ' data-mode="' + n.mode + '"' : "") + attrs + ">";
      s += '<rect x="' + n.x + '" y="' + n.y + '" width="' + n.w + '" height="' + n.h + '" rx="' + (n.band ? 5 : 7) + '"/>';
      if (n.band) {
        for (const [t, x] of n.bandText) s += '<text class="bt" x="' + x + '" y="' + (n.y + 17) + '" text-anchor="middle">' + esc(t) + "</text>";
      } else {
        const cx = n.x + n.w / 2;
        s += '<text class="t' + (n.mono ? " m" : "") + '" x="' + cx + '" y="' + (n.y + 22) + '" text-anchor="middle">' + esc(n.title) + "</text>";
        s += '<text class="s" x="' + cx + '" y="' + (n.y + 40) + '" text-anchor="middle">' + esc(n.sub) + "</text>";
      }
      s += "</g>";
    }
    for (const e of D.map.edges) {
      const hidden = e.mode && e.mode !== mode ? " hidden" : "";
      s += '<g class="ed' + (e.acc ? " acc" : "") + hidden + '" data-id="' + e.id + '" data-from="' + e.from + '" data-to="' + e.to + '"' + (e.mode ? ' data-mode="' + e.mode + '"' : "") + ">";
      s += '<path d="' + ptsToPath(e.pts) + '" marker-end="url(#' + pfx + (e.acc ? "a" : "m") + ')"/>' + edgeLabel(e) + "</g>";
    }
    return s + "</svg>";
  }

  // Apply mode, selection and walkthrough highlighting to a rendered map.
  function paintMap(svg, st) {
    const pfx = svg.dataset.pfx;
    const step = st.flow && st.step > 0 ? st.flow.steps[st.step - 1] : null;
    const onN = new Set(step ? step.nodes : []);
    const onE = new Set(step ? step.edges : []);
    svg.classList.toggle("dimming", !!step);
    $$(".zone-t", svg).forEach((t) => (t.textContent = st.mode === "ci" ? t.dataset.ci : t.dataset.live));
    $$(".nd", svg).forEach((g) => {
      const m = g.dataset.mode;
      g.classList.toggle("hidden", !!m && m !== st.mode);
      g.classList.toggle("on", onN.has(g.dataset.id));
      g.classList.toggle("sel", st.sel === g.dataset.id);
    });
    $$(".ed", svg).forEach((g) => {
      const m = g.dataset.mode;
      const on = onE.has(g.dataset.id);
      const hov = !step && st.sel && (g.dataset.from === st.sel || g.dataset.to === st.sel);
      g.classList.toggle("hidden", !!m && m !== st.mode);
      g.classList.toggle("on", on);
      g.classList.toggle("hov", !!hov);
      const acc = g.classList.contains("acc");
      $("path", g).setAttribute("marker-end", "url(#" + pfx + (on ? (acc ? "a" : "h") : hov ? "f" : acc ? "a" : "m") + ")");
    });
  }

  // ── agent graph figure
  function graphSVG() {
    const n = (x, y, name, sub, acc) =>
      '<g class="nd' + (acc ? " acc" : "") + '"><rect x="' + x + '" y="' + y + '" width="140" height="52" rx="7"/>' +
      '<text class="t m" x="' + (x + 70) + '" y="' + (y + 22) + '" text-anchor="middle">' + name + "</text>" +
      '<text class="s" x="' + (x + 70) + '" y="' + (y + 40) + '" text-anchor="middle">' + sub + "</text></g>";
    const e = (d, label, lx, ly, opt = {}) =>
      '<g class="ed' + (opt.acc ? " acc" : "") + '"><path d="' + d + '" marker-end="url(#g-' + (opt.acc ? "a" : "m") + ')"/>' +
      (label ? '<text class="lb" x="' + lx + '" y="' + ly + '" text-anchor="' + (opt.anchor || "middle") + '">' + label + "</text>" : "") + "</g>";
    let s = '<svg class="small" viewBox="0 0 960 350" role="img" aria-label="Agent graph. Top row: triage, retrieve_context, investigate (with a read_tools loop of at most 8 calls), hypothesize, propose_fix. If the proposal is an action, interrupt for human approval; approved leads to execute, verify and write_report. Rejected, escalate, no-action and known-noise paths all go to write_report. A failed verification returns to investigate once.">';
    s += markers("g-");
    s += n(20, 60, "triage", "fast model") + n(215, 60, "retrieve_context", "hybrid search") + n(410, 60, "investigate", "reasoning · read tools") +
      n(605, 60, "hypothesize", "reasoning model") + n(800, 60, "propose_fix", "reasoning model");
    s += n(800, 230, "await_approval", "interrupt() · waits", true) + n(605, 230, "execute", "approved call only", true) +
      n(410, 230, "verify", "read tools") + n(215, 230, "write_report", "fast model");
    s += '<circle class="end" cx="90" cy="256" r="17"/><text class="end-t" x="90" y="259" text-anchor="middle">END</text>';
    s += e("M160 86 L213 86") + e("M355 86 L408 86") + e("M550 86 L603 86") + e("M745 86 L798 86");
    s += e("M450 60 C450 18 510 18 510 58", "read_tools · max 8", 480, 16);
    s += e("M870 112 L870 228", "action", 878, 160, { acc: true, anchor: "start" });
    s += e("M800 256 L747 256", "approved", 772, 248, { acc: true });
    s += e("M605 256 L552 256") + e("M410 256 L357 256", "healthy", 382, 248) + e("M215 256 L109 256");
    s += e("M480 230 L480 114", "still failing (once)", 486, 214, { anchor: "start" });
    s += e("M90 112 L90 190 L285 190 L285 228", "known noise", 98, 150, { anchor: "start" });
    s += e("M830 112 L830 200 L486 200 A6 6 0 0 0 474 200 L330 200 L330 228", "escalate · no action", 650, 194);
    s += e("M870 282 L870 316 L285 316 L285 284", "rejected (reason saved)", 578, 334);
    return s + "</svg>";
  }

  // ── networks figure (deployment)
  function netSVG() {
    const box = (x, y, w, h, t1, t2, acc) =>
      '<g class="nd' + (acc ? " acc" : "") + '"><rect x="' + x + '" y="' + y + '" width="' + w + '" height="' + h + '" rx="7"/>' +
      '<text class="t m" x="' + (x + w / 2) + '" y="' + (y + h / 2 - 2) + '" text-anchor="middle">' + t1 + "</text>" +
      (t2 ? '<text class="s" x="' + (x + w / 2) + '" y="' + (y + h / 2 + 15) + '" text-anchor="middle">' + t2 + "</text>" : "") + "</g>";
    let s = '<svg class="small" viewBox="0 0 960 320" role="img" aria-label="Two Docker networks. The copilot network holds the API and Postgres. The demo network holds the OpenTelemetry Demo and the Docker socket proxy. Only the MCP servers, the scenario controller and Alertmanager join both networks, so the API cannot reach the demo directly.">';
    s += '<rect class="zone" x="10" y="12" width="940" height="112" rx="10"/><text class="zone-t" x="26" y="30">COPILOT NETWORK</text>';
    s += '<rect class="zone" x="10" y="196" width="940" height="112" rx="10"/><text class="zone-t" x="26" y="298">DEMO NETWORK</text>';
    s += box(30, 44, 190, 56, "copilot-api", "API · agent · console") + box(240, 44, 160, 56, "postgres", "pgvector · roles");
    s += box(30, 220, 190, 56, "OTel Demo", "~20 containers") + box(240, 220, 160, 56, "docker-proxy", "restart only");
    const bx = [[430, "mcp", "telemetry"], [534, "mcp", "changes"], [638, "mcp", "remediation", 1], [742, "scenario", "controller"], [846, "alert", "manager"]];
    for (const [x, a, b, acc] of bx) {
      s += '<g class="nd' + (acc ? " acc" : "") + '"><rect x="' + x + '" y="44" width="94" height="232" rx="7"/>' +
        '<text class="t m" x="' + (x + 47) + '" y="150" text-anchor="middle">' + a + '</text><text class="t m" x="' + (x + 47) + '" y="168" text-anchor="middle">' + b + "</text></g>";
    }
    s += '<text class="s" x="415" y="160" text-anchor="end">joins both →</text>';
    return s + "</svg>";
  }

  // ── neighbours diagram for a component
  function neighbors(id) {
    const ins = D.map.edges.filter((e) => e.to === id);
    const outs = D.map.edges.filter((e) => e.from === id);
    const rows = Math.max(ins.length, outs.length, 1);
    const H = rows * 60 + 20, cy = H / 2, W = 960;
    const lab = (e) => (e.nlabel || e.label || "calls") + (e.mode === "ci" ? " (CI)" : e.mode === "live" ? "" : "");
    const title = (nid) => (nodeById[nid] ? nodeById[nid].title : nid);
    const nbox = (x, y, nid) => {
      const n = nodeById[nid] || {};
      const link = compById[nid] ? ' data-go="comp-' + nid + '" tabindex="0" role="link" aria-label="Open ' + esc(title(nid)) + '"' : "";
      return '<g class="nd' + (n.acc ? " acc" : "") + (link ? " click" : "") + '"' + link + '><rect x="' + x + '" y="' + (y - 21) + '" width="190" height="42" rx="7"/><text class="t' + (n.mono ? " m" : "") + '" x="' + (x + 95) + '" y="' + (y + 5) + '" text-anchor="middle">' + esc(title(nid)) + "</text></g>";
    };
    let s = '<svg class="small" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Connections of ' + esc(title(id)) + ": " +
      esc(ins.map((e) => title(e.from) + " " + lab(e)).concat(outs.map((e) => lab(e) + " " + title(e.to))).join("; ")) + '">' + markers("nb-" + id + "-");
    const off = (n) => (rows - n) * 30;
    ins.forEach((e, i) => {
      const y = 10 + off(ins.length) + i * 60 + 30;
      s += nbox(10, y, e.from);
      s += '<g class="ed' + (e.acc ? " acc" : "") + '"><path d="M200 ' + y + " L360 " + y + " L360 " + cy + ' L378 ' + cy + '" marker-end="url(#nb-' + id + "-" + (e.acc ? "a" : "m") + ')"/><text class="lb" x="280" y="' + (y - 7) + '" text-anchor="middle">' + esc(lab(e)) + "</text></g>";
    });
    outs.forEach((e, i) => {
      const y = 10 + off(outs.length) + i * 60 + 30;
      s += nbox(760, y, e.to);
      s += '<g class="ed' + (e.acc ? " acc" : "") + '"><path d="M580 ' + cy + " L600 " + cy + " L600 " + y + ' L758 ' + y + '" marker-end="url(#nb-' + id + "-" + (e.acc ? "a" : "m") + ')"/><text class="lb" x="680" y="' + (y - 7) + '" text-anchor="middle">' + esc(lab(e)) + "</text></g>";
    });
    const me = nodeById[id] || {};
    s += '<g class="nd sel' + (me.acc ? " acc" : "") + '"><rect x="380" y="' + (cy - 28) + '" width="200" height="56" rx="8"/><text class="t' + (me.mono ? " m" : "") + '" x="480" y="' + (cy + 5) + '" text-anchor="middle">' + esc(title(id)) + "</text></g>";
    if (!ins.length) s += '<text class="s" x="105" y="' + (cy + 4) + '" text-anchor="middle">nothing calls it</text>';
    if (!outs.length) s += '<text class="s" x="855" y="' + (cy + 4) + '" text-anchor="middle">calls nothing else</text>';
    return s + "</svg>";
  }

  // ── views
  const groupOf = (id) => D.groups.find((g) => g.ids.includes(id));
  const kindPill = (c) => '<span class="pill ' + (c.acc ? "acc" : KIND[c.kind][0]) + '">' + KIND[c.kind][1] + "</span>";
  const flowsWith = (id) => D.flows.filter((f) => f.steps.some((s) => s.nodes.includes(id)));

  function viewOverview() {
    return '<section class="wrap doc-section">' +
      '<div class="head"><div class="eyebrow">' + esc(D.meta.version) + "</div><h1>" + esc(D.meta.title) + '</h1><p class="lede">' + esc(D.meta.subtitle) + "</p></div>" +
      '<div class="start no-print">' +
      startCard("map", "System map", "Every component and every connection. Click to zoom in.") +
      startCard("walk-flow-alert", "Follow one alert", "Ten steps from a bad deploy to a verified rollback.") +
      startCard("comp-graph", "The agent graph", "How the agent thinks, step by step.") +
      startCard("decisions", "Key decisions", "18 choices, the alternatives, and the trade-offs.") +
      startCard("learn-langgraph", "Learn the concepts", "LangGraph, evals and observability from scratch.") +
      "</div>" +
      '<div class="blocks read">' + blocks(D.overview) + "</div>" +
      '<figure><div class="stage">' + mapSVG({ mode: "live" }) + "</div><figcaption>The whole system in live mode. Amber marks the only path that can change the target system. The interactive version on the System map page lets you click into each box and replay walkthroughs.</figcaption></figure>" +
      '<figure><div class="stage">' + graphSVG() + "</div><figcaption>The agent graph. The two amber steps are the only ones that wait for a person or change production. Rejection, escalation and known noise all still end in a written report.</figcaption></figure>" +
      "</section>";
  }
  const startCard = (href, t, s) => '<a class="ccard" href="#' + href + '"><b>' + esc(t) + "</b><span>" + esc(s) + "</span></a>";

  const st = { mode: "live", sel: null, flow: D.flows[0], step: 0 };
  function viewMap() {
    return '<section class="wrap">' +
      '<div class="head"><div class="eyebrow">Interactive</div><h1>System map</h1><p class="lede">Click any box to see what it does and what it talks to. Pick a walkthrough and step through it to watch a request move across the system.</p></div>' +
      '<div class="map-bar"><div class="seg" role="group" aria-label="Map mode"><button type="button" data-mode="live" aria-pressed="true">Live demo</button><button type="button" data-mode="ci" aria-pressed="false">CI replay</button></div>' +
      '<div class="legend"><span><i></i>calls / sends</span><span><i class="acc"></i>changes production</span><span><i class="hl"></i>active in this step</span><span><i class="box"></i>runtime boundary</span></div></div>' +
      '<div class="stage" id="mapstage">' + mapSVG({ mode: st.mode, interactive: true }) + "</div>" +
      '<div class="below"><div class="card" id="walk"></div><div class="card" id="selcard"></div></div>' +
      "</section>";
  }
  function renderWalk() {
    const f = st.flow, n = f.steps.length, s = st.step ? f.steps[st.step - 1] : null;
    $("#walk").innerHTML =
      '<div class="eyebrow">Walkthroughs</div>' +
      '<div class="flow-pick" role="group" aria-label="Choose a walkthrough">' + D.flows.map((x) => '<button type="button" data-flow="' + x.id + '" aria-pressed="' + (x === f) + '">' + esc(x.name) + "</button>").join("") + "</div>" +
      "<h3>" + esc(f.name) + '</h3><p class="muted">' + esc(f.summary) + "</p>" +
      '<div class="stepper"><button type="button" id="prev"' + (st.step <= 0 ? " disabled" : "") + '>← Back</button><button type="button" id="next"' + (st.step >= n ? " disabled" : "") + ">" + (st.step === 0 ? "Start →" : "Next →") + '</button><span class="count">' + (st.step ? "step " + st.step + " of " + n : n + " steps") + "</span></div>" +
      '<div class="dots" role="group" aria-label="Jump to step">' + f.steps.map((x, i) => '<button type="button" class="' + (x.acc ? "acc" : "") + '" data-step="' + (i + 1) + '"' + (st.step === i + 1 ? ' aria-current="step"' : "") + ' aria-label="Step ' + (i + 1) + ": " + esc(x.title) + '">' + (i + 1) + "</button>").join("") + "</div>" +
      '<div aria-live="polite">' + (s ? '<div class="step-title">' + esc(s.title) + '</div><p class="step-text">' + inline(s.text) + "</p>" : '<p class="step-text muted">Press Start, use the arrow keys, or click a number. The map dims everything except the components and connections each step uses.</p>') + "</div>";
  }
  function renderSel() {
    const c = st.sel && compById[st.sel];
    if (!c) {
      $("#selcard").innerHTML = '<div class="eyebrow">Selected component</div><p>Nothing selected. Click a box on the map, or open one directly:</p>' +
        D.groups.map((g) => '<div class="group-title">' + esc(g.name) + '</div><div class="pills">' + g.ids.map((id) => '<a class="pill" href="#comp-' + id + '">' + esc(compById[id].name) + "</a>").join("") + "</div>").join("");
      return;
    }
    const ins = D.map.edges.filter((e) => e.to === c.id && (!e.mode || e.mode === st.mode));
    const outs = D.map.edges.filter((e) => e.from === c.id && (!e.mode || e.mode === st.mode));
    const nm = (id) => (compById[id] ? '<a href="#comp-' + id + '">' + esc(nodeById[id].title) + "</a>" : esc(nodeById[id].title));
    $("#selcard").innerHTML = '<div class="eyebrow">Selected component</div><h3>' + esc(c.name) + '</h3><div class="pills">' + kindPill(c) + '<span class="pill tech">' + esc(c.tech) + "</span></div><p>" + inline(c.summary) + "</p>" +
      '<div class="conn">' + ins.map((e) => '<div><span class="dir">from</span><span>' + nm(e.from) + ' <span class="muted">· ' + esc(e.nlabel || e.label || "calls") + "</span></span></div>").join("") +
      outs.map((e) => '<div><span class="dir">to</span><span>' + nm(e.to) + ' <span class="muted">· ' + esc(e.nlabel || e.label || "calls") + "</span></span></div>").join("") + "</div>" +
      '<p><a href="#comp-' + c.id + '"><strong>Open the deep dive →</strong></a></p>';
  }
  function bindMap() {
    const svg = $("#mapstage svg");
    const repaint = () => { paintMap(svg, st); renderWalk(); renderSel(); };
    const select = (id) => { st.sel = st.sel === id ? null : id; repaint(); };
    svg.addEventListener("click", (ev) => { const g = ev.target.closest(".nd.click"); if (g) select(g.dataset.id); });
    svg.addEventListener("keydown", (ev) => { const g = ev.target.closest(".nd.click"); if (g && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); select(g.dataset.id); } });
    $$(".seg button").forEach((b) => b.addEventListener("click", () => {
      st.mode = b.dataset.mode; $$(".seg button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      const need = st.step ? st.flow.steps[st.step - 1].mode || st.flow.mode || "live" : null;
      if (need && need !== st.mode) st.step = 0;
      repaint();
    }));
    $("#walk").addEventListener("click", (ev) => {
      const b = ev.target.closest("button"); if (!b) return;
      if (b.dataset.flow) { st.flow = D.flows.find((f) => f.id === b.dataset.flow); st.step = 0; }
      else if (b.id === "prev") st.step = Math.max(0, st.step - 1);
      else if (b.id === "next") st.step = Math.min(st.flow.steps.length, st.step + 1);
      else if (b.dataset.step) st.step = +b.dataset.step;
      syncFlowMode(); repaint();
    });
    function syncFlowMode() {
      const want = (st.step && st.flow.steps[st.step - 1].mode) || st.flow.mode || (st.step ? "live" : st.mode);
      if (want !== st.mode) { st.mode = want; $$(".seg button").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.mode === st.mode))); }
    }
    document.onkeydown = (ev) => {
      if (!$("#mapstage") || /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) return;
      if (ev.key === "ArrowRight") { st.step = Math.min(st.flow.steps.length, st.step + 1); syncFlowMode(); repaint(); }
      if (ev.key === "ArrowLeft") { st.step = Math.max(0, st.step - 1); syncFlowMode(); repaint(); }
    };
    syncFlowMode(); repaint();
  }

  function viewComponents() {
    return '<section class="wrap"><div class="head"><div class="eyebrow">Zoom in</div><h1>Components</h1><p class="lede">Twenty parts in five groups. Each page covers what the part does, why it exists, what it connects to, its interfaces and data shapes, code shapes, and how it fails.</p></div>' +
      D.groups.map((g) => '<div class="group-title">' + esc(g.name) + '</div><div class="grid-cards">' + g.ids.map((id) => { const c = compById[id]; return '<a class="ccard" href="#comp-' + id + '"><div class="pills">' + kindPill(c) + "</div><b>" + esc(c.name) + "</b><span>" + inline(c.summary) + "</span></a>"; }).join("") + "</div>").join("") +
      "</section>";
  }

  const ORDER = D.groups.flatMap((g) => g.ids);
  function viewComp(id, doc) {
    const c = compById[id]; if (!c) return viewNotFound();
    const i = ORDER.indexOf(id), prev = ORDER[i - 1], next = ORDER[i + 1];
    const g = groupOf(id);
    const fl = flowsWith(id);
    let s = '<section class="wrap doc-section' + (doc ? ' comp' : '') + '" id="sec-comp-' + id + '"><div class="head"><div class="eyebrow">Component · ' + esc(g ? g.name : "") + "</div><h" + (doc ? 2 : 1) + ">" + esc(c.name) + "</h" + (doc ? 2 : 1) + '><div class="pills">' + kindPill(c) + '<span class="pill tech">' + esc(c.tech) + '</span></div><p class="lede">' + inline(c.summary) + "</p></div>";
    s += '<div class="why"><div class="eyebrow">Why it exists</div><p>' + inline(c.why) + "</p></div>";
    s += '<figure><div class="stage">' + neighbors(id) + "</div><figcaption>What " + esc(c.name) + " connects to. Arrows point from caller to callee; labels say what flows." + (doc ? "" : " Click a box to open that component.") + "</figcaption></figure>";
    if (id === "graph") s += '<figure><div class="stage">' + graphSVG() + "</div><figcaption>The graph's nodes and routes. Amber steps wait for a person or change production.</figcaption></figure>";
    s += '<div class="blocks">' + blocks(c.blocks) + "</div>";
    if (c.failures && c.failures.length) s += '<div class="blocks"><h3>How it fails, and what happens</h3>' + table({ head: ["Failure", "Handling"], rows: c.failures }) + "</div>";
    const rel = (c.decisions || []).map((d) => decById[d]).filter(Boolean);
    if (rel.length) s += '<div class="blocks"><h3>Related decisions</h3><div class="pills">' + rel.map((d) => '<a class="pill" href="#dec-' + d.id + '">' + esc(d.title) + "</a>").join("") + "</div></div>";
    const lr = (c.learn || []).map((p) => primerById[p]).filter(Boolean);
    if (lr.length || fl.length) s += '<div class="blocks no-print"><h3>Go further</h3><div class="pills">' + lr.map((p) => '<a class="pill ours" href="#' + p.id + '">Learn: ' + esc(p.title.split(",")[0]) + "</a>").join("") + fl.map((f) => '<a class="pill" href="#walk-' + f.id + '">Walkthrough: ' + esc(f.name) + "</a>").join("") + "</div></div>";
    if (!doc) s += '<nav class="pager" aria-label="Components">' + (prev ? '<a href="#comp-' + prev + '">← ' + esc(compById[prev].name) + "</a>" : "<span></span>") + (next ? '<a href="#comp-' + next + '">' + esc(compById[next].name) + " →</a>" : "<span></span>") + "</nav>";
    return s + "</section>";
  }

  let decFilter = "All";
  function decisionCard(d, open) {
    const chosen = d.chosen !== undefined ? d.chosen : d.options.length - 1;
    return '<details class="adr" id="dec-' + d.id + '" data-area="' + esc(d.area) + '"' + (open ? " open" : "") + "><summary>" +
      '<div class="row"><b>' + esc(d.title) + '</b><span class="pill">' + esc(d.area) + "</span></div>" +
      '<div class="row"><span class="ch">' + inline(d.choice) + '</span><span class="tog no-print"></span></div></summary>' +
      '<div class="body"><div class="kv"><div>Context</div><div>' + inline(d.context) + "</div></div>" +
      table({ head: ["Option", "For", "Against"], rows: d.options }, { chosen }) +
      '<div class="kv"><div>Why</div><div>' + inline(d.why) + "</div><div>Costs</div><div>" + inline(d.consequences) + "</div><div>Revisit when</div><div>" + inline(d.revisit) + "</div><div>Touches</div><div class=\"pills\">" +
      d.components.filter((x) => compById[x]).map((x) => '<a class="pill" href="#comp-' + x + '">' + esc(compById[x].name) + "</a>").join("") + "</div></div></div></details>";
  }
  function viewDecisions(openId, doc) {
    const areas = ["All"].concat([...new Set(D.decisions.map((d) => d.area))]);
    return '<section class="wrap doc-section"><div class="head"><div class="eyebrow">Architecture decision records</div><h' + (doc ? 2 : 1) + ">Key design decisions</h" + (doc ? 2 : 1) + '><p class="lede">Each decision lists the options we weighed, which one we picked, why, what it costs, and when we would revisit it. The chosen option is highlighted.</p></div>' +
      (doc ? "" : '<div class="filters" role="group" aria-label="Filter by area">' + areas.map((a) => '<button type="button" data-area="' + esc(a) + '" aria-pressed="' + (a === decFilter) + '">' + esc(a) + "</button>").join("") + "</div>") +
      '<div style="display:grid;gap:10px" id="adrs">' + D.decisions.map((d) => decisionCard(d, doc || d.id === openId)).join("") + "</div></section>";
  }
  function bindDecisions() {
    const apply = () => $$("#adrs details").forEach((d) => (d.hidden = decFilter !== "All" && d.dataset.area !== decFilter));
    $$(".filters button").forEach((b) => b.addEventListener("click", () => { decFilter = b.dataset.area; $$(".filters button").forEach((x) => x.setAttribute("aria-pressed", String(x === b))); apply(); }));
    apply();
  }

  function viewScenarios(doc) {
    return '<section class="wrap doc-section"><div class="head"><div class="eyebrow">Evals</div><h' + (doc ? 2 : 1) + ">Scenario catalog</h" + (doc ? 2 : 1) + '><p class="lede">' + inline(D.scenarios.intro) + "</p></div>" + table({ head: D.scenarios.head, rows: D.scenarios.rows }) +
      '<div class="note">Restart is never the full answer for a flag-driven fault, just as in real life a restart rarely fixes a bad deploy. Scenarios score it as an acceptable mitigation only where the real-world equivalent (a memory leak) would justify it.</div></section>';
  }
  function viewDeploy(doc) {
    return '<section class="wrap doc-section"><div class="head"><div class="eyebrow">Running it</div><h' + (doc ? 2 : 1) + ">Deployment and networks</h" + (doc ? 2 : 1) + "></div>" +
      '<figure><div class="stage">' + netSVG() + "</div><figcaption>The API sits only on the copilot network, so it has no route to Prometheus, flagd or Docker. The tall boxes are the only containers on both networks; amber is the only one that can change anything.</figcaption></figure>" +
      '<div class="blocks">' + blocks(D.deployment) + "</div></section>";
  }
  function viewPrimer(id, doc) {
    const p = primerById[id];
    return '<section class="wrap doc-section"><div class="head"><div class="eyebrow">Learn</div><h' + (doc ? 2 : 1) + ">" + esc(p.title) + "</h" + (doc ? 2 : 1) + '><p class="lede">' + inline(p.lede) + '</p></div><div class="blocks">' + blocks(p.blocks) + "</div></section>";
  }
  function viewRoadmap(doc) {
    return '<section class="wrap doc-section"><div class="head"><div class="eyebrow">Plan</div><h' + (doc ? 2 : 1) + ">Roadmap and repository layout</h" + (doc ? 2 : 1) + '><p class="lede">A three-week MVP. Each week ends with something that runs end to end.</p></div>' +
      '<div class="weeks">' + D.roadmap.map((w) => '<div class="card"><h3>' + esc(w.week) + "</h3><ul>" + w.items.map((x) => "<li>" + inline(x) + "</li>").join("") + "</ul></div>").join("") + "</div>" +
      '<h3>Repository layout</h3><pre class="tree">' + esc(D.repo) + "</pre></section>";
  }
  function viewGlossary(doc) {
    return '<section class="wrap doc-section"><div class="head"><div class="eyebrow">Reference</div><h' + (doc ? 2 : 1) + ">Glossary</h" + (doc ? 2 : 1) + '></div><dl class="gloss">' + D.glossary.map(([t, d]) => "<dt>" + esc(t) + "</dt><dd>" + inline(d) + "</dd>").join("") + "</dl></section>";
  }
  function viewFlowsDoc() {
    return '<section class="wrap doc-section"><div class="head"><div class="eyebrow">Walkthroughs</div><h2>How the components work together</h2><p class="lede">Five step-by-step walkthroughs. In the interactive explorer each step lights up the components and connections it uses on the map.</p></div>' +
      D.flows.map((f) => '<div class="blocks"><h3>' + esc(f.name) + '</h3><p class="muted">' + esc(f.summary) + "</p><ol>" + f.steps.map((s) => "<li><strong>" + esc(s.title) + ".</strong> " + inline(s.text) + "</li>").join("") + "</ol></div>").join("") + "</section>";
  }
  const viewNotFound = () => '<section class="wrap"><h1>Not found</h1><p><a href="#overview">Back to the overview</a></p></section>';

  // ── navigation
  function navHTML() {
    const a = (h, t, sub) => '<a href="#' + h + '" data-nav="' + h + '"' + (sub ? ' class="sub"' : "") + ">" + esc(t) + "</a>";
    return '<div class="nav-group"><div>Start</div>' + a("overview", "Overview") + a("map", "System map & walkthroughs") + "</div>" +
      '<div class="nav-group"><div>Components</div>' + a("components", "All components") + D.groups.map((g) => g.ids.map((id) => a("comp-" + id, compById[id].name, true)).join("")).join("") + "</div>" +
      '<div class="nav-group"><div>Design</div>' + a("decisions", "Key decisions") + a("scenarios", "Scenario catalog") + a("deployment", "Deployment & networks") + a("roadmap", "Roadmap & repo") + "</div>" +
      '<div class="nav-group"><div>Learn</div>' + D.primers.map((p) => a(p.id, p.title.split(",")[0])).join("") + a("glossary", "Glossary") + "</div>";
  }
  function navSelect() {
    const o = (h, t) => '<option value="' + h + '">' + esc(t) + "</option>";
    return '<select id="navsel" aria-label="Go to section">' + o("overview", "Overview") + o("map", "System map & walkthroughs") + o("components", "All components") +
      '<optgroup label="Components">' + ORDER.map((id) => o("comp-" + id, compById[id].name)).join("") + "</optgroup>" +
      o("decisions", "Key decisions") + o("scenarios", "Scenario catalog") + o("deployment", "Deployment & networks") + o("roadmap", "Roadmap & repo") +
      '<optgroup label="Learn">' + D.primers.map((p) => o(p.id, p.title.split(",")[0])).join("") + o("glossary", "Glossary") + "</optgroup></select>";
  }

  function route() {
    const h = (location.hash || "#overview").slice(1);
    const main = $("#view");
    let html, after = null, navKey = h, scrollTo = null;
    if (h === "overview") html = viewOverview();
    else if (h === "map" || h.startsWith("walk-")) {
      if (h.startsWith("walk-")) { const f = D.flows.find((x) => x.id === h.slice(5)); if (f) { st.flow = f; st.step = 1; } navKey = "map"; }
      html = viewMap(); after = bindMap;
    } else if (h === "components") html = viewComponents();
    else if (h.startsWith("comp-")) html = viewComp(h.slice(5));
    else if (h === "decisions" || h.startsWith("dec-")) { html = viewDecisions(h.startsWith("dec-") ? h.slice(4) : null); after = bindDecisions; navKey = "decisions"; if (h.startsWith("dec-")) { scrollTo = h; decFilter = "All"; } }
    else if (h === "scenarios") html = viewScenarios();
    else if (h === "deployment") html = viewDeploy();
    else if (h === "roadmap") html = viewRoadmap();
    else if (h === "glossary") html = viewGlossary();
    else if (primerById[h]) html = viewPrimer(h);
    else html = viewNotFound();
    if (h !== "map" && !h.startsWith("walk-")) document.onkeydown = null;
    main.innerHTML = html;
    if (after) after();
    $$(".nav a").forEach((a) => (a.dataset.nav === navKey ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
    const sel = $("#navsel"); if (sel) sel.value = navKey;
    const cur = $('.nav a[aria-current="page"]'); if (cur) cur.scrollIntoView({ block: "nearest" });
    if (scrollTo) { const el = document.getElementById(scrollTo); if (el) el.scrollIntoView({ block: "start" }); }
    else window.scrollTo(0, 0);
  }

  function renderAllForPrint() {
    document.body.classList.add("print");
    const parts = [viewOverview()];
    parts.push('<section class="wrap doc-section"><div class="head"><div class="eyebrow">System</div><h2>The system in two modes</h2><p class="lede">Live mode runs against the OpenTelemetry Demo. In CI replay mode the same app and MCP servers run, but the servers answer from recorded fixtures.</p></div>' +
      '<figure><div class="stage">' + mapSVG({ mode: "live" }) + '</div><figcaption>Live mode.</figcaption></figure><figure><div class="stage">' + mapSVG({ mode: "ci" }) + "</div><figcaption>CI replay mode: the target system, Alertmanager and the scenario controller are replaced by recorded fixtures; the eval harness posts the alert.</figcaption></figure></section>");
    parts.push(viewFlowsDoc());
    parts.push('<section class="wrap doc-section"><div class="head"><div class="eyebrow">Zoom in</div><h2>Components</h2><p class="lede">One section per component: purpose, connections, internals, interfaces, data and code shapes, and failure modes.</p></div>' +
      D.groups.map((g) => '<p><strong>' + esc(g.name) + ':</strong> ' + g.ids.map((x) => esc(compById[x].name)).join(', ') + '</p>').join('') + '</section>');
    ORDER.forEach((id, i) => parts.push(viewComp(id, true).replace('doc-section comp', 'doc-section comp' + (i === 0 ? ' first' : ''))));
    parts.push(viewDecisions(null, true), viewScenarios(true), viewDeploy(true));
    for (const p of D.primers) parts.push(viewPrimer(p.id, true));
    parts.push(viewRoadmap(true), viewGlossary(true));
    $("#view").innerHTML = parts.join("");
  }

  function boot() {
    $("#nav").innerHTML = navHTML();
    $("#topnav").innerHTML = navSelect();
    $("#navsel").addEventListener("change", (e) => (location.hash = e.target.value));
    document.addEventListener("click", (ev) => {
      const c = ev.target.closest("[data-copy]");
      if (c) {
        const pre = document.getElementById(c.dataset.copy);
        const done = () => { c.textContent = "Copied"; setTimeout(() => (c.textContent = "Copy"), 1200); };
        try { navigator.clipboard.writeText(pre.innerText).then(done, () => selectText(pre)); } catch (e) { selectText(pre); }
        return;
      }
      const g = ev.target.closest("[data-go]");
      if (g) location.hash = g.dataset.go;
    });
    document.addEventListener("keydown", (ev) => {
      const g = ev.target.closest && ev.target.closest("[data-go]");
      if (g && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); location.hash = g.dataset.go; }
    });
    if (window.PRINT) { renderAllForPrint(); return; }
    window.addEventListener("hashchange", route);
    route();
  }
  function selectText(el) { const r = document.createRange(); r.selectNodeContents(el); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
