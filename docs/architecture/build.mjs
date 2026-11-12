// Builds the architecture explorer and the Markdown doc from one source of truth.
//   node docs/architecture/build.mjs
// Outputs:
//   docs/architecture/explorer.html   standalone page (open in a browser)
//   docs/architecture/dist/artifact.html  fragment for hosting as an artifact
//   docs/architecture/dist/print.html     document mode, used to render the PDF
//   docs/ARCHITECTURE.md              generated Markdown with Mermaid diagrams
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const src = (f) => readFileSync(join(here, "src", f), "utf8");
const dataFiles = ["data-map.js", "data-components.js", "data-decisions.js", "data-learn.js"];
const dataJs = dataFiles.map(src).join("\n");
const appJs = src("app.js");
const css = src("style.css");
const tpl = src("template.html");
const FONTS = '<link rel="preconnect" href="https://fonts.googleapis.com">\n<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@75..100,600..800&family=IBM+Plex+Sans:wght@400;500;600&family=JetBrains+Mono:wght@400;500;600&display=swap">';

const fill = (fonts, printFlag) =>
  tpl.replace("<!--FONTS-->", () => fonts)
    .replace("/*STYLE*/", () => css)
    .replace("<!--PRINTFLAG-->", () => (printFlag ? "<script>window.PRINT = true;</script>" : ""))
    .replace("/*DATA*/", () => dataJs)
    .replace("/*APP*/", () => appJs);

const fragment = fill(FONTS, false);
const full = (body, extraHead = "") =>
  '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n' + extraHead + "</head>\n<body>\n" + body + "\n</body>\n</html>\n";

mkdirSync(join(here, "dist"), { recursive: true });
writeFileSync(join(here, "dist", "artifact.html"), fragment);
writeFileSync(join(here, "explorer.html"), full(fill(FONTS, false)));
writeFileSync(join(here, "dist", "print.html"), full(fill("", true)));

// ── Markdown ───────────────────────────────────────────
const ctx = {};
vm.createContext(ctx);
vm.runInContext("var window = globalThis;\n" + dataJs + "\nglobalThis.D = window.DATA;", ctx);
const D = ctx.D;
const comp = Object.fromEntries(D.components.map((c) => [c.id, c]));
const node = Object.fromEntries(D.map.nodes.map((n) => [n.id, n]));
const cell = (s) => String(s).replace(/\|/g, "\\|");
const mdTable = (head, rows, chosen) =>
  "| " + head.map(cell).join(" | ") + " |\n| " + head.map(() => "---").join(" | ") + " |\n" +
  rows.map((r, i) => "| " + r.map((c, j) => cell(c) + (j === 0 && i === chosen ? " ✓ **chosen**" : "")).join(" | ") + " |").join("\n") + "\n";
const mdBlocks = (list) => list.map((b) => {
  if (b.h) return "#### " + b.h;
  if (b.p) return b.p;
  if (b.ul) return b.ul.map((x) => "- " + x).join("\n");
  if (b.ol) return b.ol.map((x, i) => i + 1 + ". " + x).join("\n");
  if (b.note) return "> **Note:** " + b.note;
  if (b.table) return mdTable(b.table.head, b.table.rows);
  if (b.pipe) return b.pipe.join(" → ");
  if (b.code) return "**" + (b.code.title || b.code.lang) + "**\n\n```" + (b.code.lang === "promql" ? "" : b.code.lang) + "\n" + b.code.code + "\n```";
  return "";
}).join("\n\n");

function mermaidMap() {
  const id = (x) => "n_" + x;
  const lbl = (n) => '"' + (n.band ? n.title : n.title + "<br/><small>" + n.sub + "</small>") + '"';
  const zones = {
    "OnCall Copilot · one FastAPI process": ["api", "graph", "guard", "retriever", "mcpclient", "llm"],
    "Our MCP servers": ["changes", "remediation", "telemetry"],
    "Target system · OpenTelemetry Demo": ["flagd", "shop", "o11y", "alertmanager"],
  };
  const inZone = new Set(Object.values(zones).flat());
  let s = "flowchart TB\n";
  for (const n of D.map.nodes) if (!inZone.has(n.id) && n.mode !== "ci") s += "    " + id(n.id) + "[" + lbl(n) + "]\n";
  let zi = 0;
  for (const [name, ids] of Object.entries(zones)) {
    s += "    subgraph Z" + zi++ + '["' + name + '"]\n';
    for (const x of ids) s += "        " + id(x) + "[" + lbl(node[x]) + "]\n";
    s += "    end\n";
  }
  const edges = D.map.edges.filter((e) => e.mode !== "ci");
  edges.forEach((e) => { s += "    " + id(e.from) + (e.label ? ' -- "' + e.label + '" --> ' : " --> ") + id(e.to) + "\n"; });
  s += "    classDef danger stroke:#d97706,stroke-width:2px\n    class " + id("remediation") + " danger\n";
  const acc = edges.map((e, i) => (e.acc ? i : -1)).filter((i) => i >= 0);
  if (acc.length) s += "    linkStyle " + acc.join(",") + " stroke:#d97706,stroke-width:2px\n";
  return s;
}
const GRAPH_MMD = `flowchart LR
    T["triage<br/><small>fast model</small>"] --> R["retrieve_context<br/><small>hybrid search</small>"]
    R --> I["investigate<br/><small>reasoning</small>"]
    I -- "tool calls (max 8)" --> RT["read_tools"]
    RT --> I
    I -- done --> H["hypothesize<br/><small>reasoning</small>"]
    H --> P["propose_fix<br/><small>reasoning</small>"]
    P -- action --> A{{"await_approval<br/><small>interrupt()</small>"}}
    P -- "escalate / no action" --> W
    A -- approved --> X["execute<br/><small>approved call only</small>"]
    A -- rejected --> W
    X --> V["verify<br/><small>read tools</small>"]
    V -- "still failing (once)" --> I
    V -- "healthy / timeout" --> W["write_report<br/><small>fast model</small>"]
    T -- "known noise" --> W
    W --> E((END))
    classDef danger stroke:#d97706,stroke-width:2px
    class A,X danger`;
const SEQ_MMD = `sequenceDiagram
    autonumber
    participant SC as Scenario controller
    participant Demo as OTel Demo
    participant AM as Alertmanager
    participant API as API & run manager
    participant G as Agent graph
    participant T as MCP servers
    participant PG as Postgres
    participant H as Engineer (console)
    SC->>Demo: set paymentFailure 50%, plant change chg_0192 (+ decoy)
    Demo->>AM: rule CheckoutErrorRateHigh fires
    AM->>API: webhook (fingerprint)
    API->>PG: create incident, append events
    API->>G: start run (thread_id = incident_id)
    G->>G: triage (fast model)
    G->>PG: hybrid search runbooks and past incidents
    G->>T: get_service_health, top_errors, get_trace, search_logs, list_changes
    G->>G: hypothesize, propose rollback_change(chg_0192)
    G->>PG: checkpoint + pending approval (interrupt)
    API-->>H: SSE approval card
    H->>API: approve
    API->>G: Command(resume=decision)
    G->>T: rollback_change(chg_0192, approval_id)
    T->>PG: verify approval matches the call
    T->>Demo: turn the flag off
    G->>T: verify checkout health
    G->>PG: write report, index into KB`;

const conns = (cid) => {
  const ins = D.map.edges.filter((e) => e.to === cid), outs = D.map.edges.filter((e) => e.from === cid);
  const tag = (e) => (e.mode === "ci" ? " (CI replay)" : e.mode === "live" ? " (live)" : "");
  return [...ins.map((e) => "- from **" + node[e.from].title + "**: " + (e.nlabel || e.label || "calls") + tag(e)),
          ...outs.map((e) => "- to **" + node[e.to].title + "**: " + (e.nlabel || e.label || "calls") + tag(e))].join("\n");
};
const anchor = (a) => '<a id="' + a + '"></a>\n';
const KIND = { ours: "Our code", external: "External", lab: "Lab / test infrastructure" };
const ORDER = D.groups.flatMap((g) => g.ids);

let md = "";
md += "# " + D.meta.title + ": Architecture\n\n";
md += "> " + D.meta.subtitle + "\n>\n> " + D.meta.version + "\n\n";
md += "<!-- Generated by docs/architecture/build.mjs from docs/architecture/src/*. Edit the source files, then rebuild. -->\n\n";
md += "**Interactive version:** open [`docs/architecture/explorer.html`](architecture/explorer.html) in a browser (clickable map, walkthroughs, zoomable components). **PDF:** [`docs/OnCall-Copilot-Architecture.pdf`](OnCall-Copilot-Architecture.pdf).\n\n";
md += "## Contents\n\n1. [Overview](#overview)\n2. [System map](#system-map)\n3. [Agent graph](#agent-graph)\n4. [Walkthroughs](#walkthroughs)\n5. [Components](#components)\n6. [Key design decisions](#decisions)\n7. [Scenario catalog](#scenarios)\n8. [Deployment and networks](#deployment)\n9. [Learn: LangGraph, evals, observability](#learn)\n10. [Roadmap and repository layout](#roadmap)\n11. [Glossary](#glossary)\n\n";
md += anchor("overview") + "## Overview\n\n" + mdBlocks(D.overview).replace(/^#### /gm, "### ") + "\n\n";
md += anchor("system-map") + "## System map\n\n```mermaid\n" + mermaidMap() + "```\n\n";
md += "Amber marks the only path that can change the target system. In **CI replay mode**, the target system, Alertmanager and the scenario controller are replaced by recorded fixtures: the same MCP servers answer from files and the eval harness posts the alert.\n\n";
md += anchor("agent-graph") + "## Agent graph\n\n```mermaid\n" + GRAPH_MMD + "\n```\n\n";
md += anchor("walkthroughs") + "## Walkthroughs\n\n### One alert, end to end (sequence)\n\n```mermaid\n" + SEQ_MMD + "\n```\n\n";
for (const f of D.flows) md += "### " + f.name + "\n\n*" + f.summary + "*\n\n" + f.steps.map((s, i) => i + 1 + ". **" + s.title + ".** " + s.text).join("\n") + "\n\n";
md += anchor("components") + "## Components\n\n";
for (const g of D.groups) md += "- **" + g.name + ":** " + g.ids.map((x) => "[" + comp[x].name + "](#comp-" + x + ")").join(", ") + "\n";
md += "\n";
for (const cid of ORDER) {
  const c = comp[cid];
  md += anchor("comp-" + cid) + "### " + c.name + "\n\n*" + KIND[c.kind] + " · " + c.tech + "*\n\n" + c.summary + "\n\n**Why it exists:** " + c.why + "\n\n**Connections**\n\n" + conns(cid) + "\n\n";
  md += mdBlocks(c.blocks) + "\n\n";
  if (c.failures && c.failures.length) md += "#### How it fails, and what happens\n\n" + mdTable(["Failure", "Handling"], c.failures) + "\n";
  if (c.decisions && c.decisions.length) md += "**Related decisions:** " + c.decisions.map((d) => "[" + D.decisions.find((x) => x.id === d).title + "](#" + d + ")").join(" · ") + "\n\n";
}
md += anchor("decisions") + "## Key design decisions\n\n";
for (const d of D.decisions) {
  const chosen = d.chosen !== undefined ? d.chosen : d.options.length - 1;
  md += anchor(d.id) + "### " + d.title + "\n\n*Area: " + d.area + "*\n\n**Context:** " + d.context + "\n\n" + mdTable(["Option", "For", "Against"], d.options, chosen) +
    "\n**Decision:** " + d.choice + "\n\n**Why:** " + d.why + "\n\n**Costs:** " + d.consequences + "\n\n**Revisit when:** " + d.revisit + "\n\n**Touches:** " + d.components.filter((x) => comp[x]).map((x) => "[" + comp[x].name + "](#comp-" + x + ")").join(", ") + "\n\n";
}
md += anchor("scenarios") + "## Scenario catalog\n\n" + D.scenarios.intro + "\n\n" + mdTable(D.scenarios.head, D.scenarios.rows) + "\n";
md += anchor("deployment") + "## Deployment and networks\n\n" + mdBlocks(D.deployment) + "\n\n";
md += anchor("learn") + "## Learn\n\n";
for (const p of D.primers) md += anchor(p.id) + "### " + p.title + "\n\n*" + p.lede + "*\n\n" + mdBlocks(p.blocks) + "\n\n";
md += anchor("roadmap") + "## Roadmap and repository layout\n\n";
for (const w of D.roadmap) md += "### " + w.week + "\n\n" + w.items.map((x) => "- " + x).join("\n") + "\n\n";
md += "### Repository layout\n\n```text\n" + D.repo + "\n```\n\n";
md += anchor("glossary") + "## Glossary\n\n" + mdTable(["Term", "Meaning"], D.glossary) + "\n";
writeFileSync(join(here, "..", "ARCHITECTURE.md"), md);

console.log("built explorer.html, dist/artifact.html, dist/print.html, ../ARCHITECTURE.md");
console.log("components", D.components.length, "decisions", D.decisions.length, "flows", D.flows.length, "md bytes", md.length);
