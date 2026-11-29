"use strict";

// Two kinds of example: made-up demo projects with Jira tickets (safe to show anything), and real open-source repos.
const PRESETS = {
  "Demo projects (made-up data, Jira tickets)": [
    { repo: "Zohaib-farooq-dev/shopdesk", leaver: "Zohaib-farooq-dev", who: "Muhammad Zohaib Ali", about: "Online shop back office: orders, stock, returns, courier webhooks" },
    { repo: "Zohaib-farooq-dev/fleetwatch", leaver: "Zohaib-farooq-dev", who: "Muhammad Zohaib Ali", about: "Delivery fleet telemetry: GPS pings, geofences, speed alerts" },
    { repo: "Zohaib-farooq-dev/payroll-lite", leaver: "Zohaib-farooq-dev", who: "Muhammad Zohaib Ali", about: "Monthly payroll: tax slabs, EOBI, payslips" },
  ],
  "Real open-source projects": [
    { repo: "encode/httpx", leaver: "florimondmanca", who: "Florimond Manca", about: "HTTP client for Python" },
    { repo: "pallets/click", leaver: "davidism", who: "David Lord", about: "Command-line toolkit for Python" },
    { repo: "psf/requests", leaver: "nateprewitt", who: "Nate Prewitt", about: "The Python requests library" },
  ],
};
const AGENT_ORDER = ["ownership", ["archaeologist", "risk"], "handover", ["review", "coach"], "grader"];

const $ = (id) => document.getElementById(id);
const state = { repo: null, leaver: null, agents: {}, pack: {}, log: [], tab: "overview", running: false, started: 0, tokens: null, githubCalls: 0, toast: null,
  role: "lead", packId: null, packKey: null, activity: null, meKnown: false, shareRole: "leaver", mail: false, answers: { quiz: [], questions: {}, decisions: {}, hr: {} }, hrQuestions: [], hr: null };
// Which tabs each role gets. The server already filters the data; this only keeps the navigation honest.
const ROLE_TABS = { lead: ["overview", "ownership", "decisions", "risks", "handover", "week", "ask"], director: ["overview", "ownership", "decisions", "risks", "handover", "week", "ask"], leaver: ["ask", "decisions", "hr"], newcomer: ["handover", "decisions", "week"], hr: ["brief", "counter"] };
// The same tab reads differently to the person answering it.
const ROLE_LABELS = { leaver: { ask: "Technical questions", decisions: "Confirm decisions", hr: "HR questions" } };

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const clock = () => state.started ? ((Date.now() - state.started) / 1000).toFixed(1) + "s" : "";
const fmtMs = (ms) => (ms / 1000).toFixed(1) + "s";
const fmtTokens = (n) => n >= 10000 ? Math.round(n / 1000) + "k" : n >= 1000 ? (n / 1000).toFixed(1) + "k" : String(n);

// ------------------------------------------------------------ refs -> links
function refUrl(ref) {
  if (!state.repo) return null;
  const base = state.repo.url;
  ref = ref.trim();
  const refs = state.pack.refs || {};
  if (/^#\d+$/.test(ref)) return refs[ref] ? refs[ref].url || `${base}/issues/${ref.slice(1)}` : null; // GitHub redirects to /pull when it is a PR
  if (/^[0-9a-f]{7,40}$/.test(ref)) return Object.keys(refs).some((k) => k.startsWith(ref) || ref.startsWith(k)) ? `${base}/commit/${ref}` : null;
  if (/^[A-Z][A-Z0-9]+-\d+$/.test(ref)) { const t = (state.pack.refs || {})[ref]; return t ? t.url : null; }
  if (knownPath(ref)) return `${base}/blob/${state.repo.default_branch}/${ref}`;
  return null;
}
// Paths come from the Ownership Analyst's file table; anything else in brackets ([tool.uv], [dependency-groups]) is not a file.
function knownPath(ref) {
  const files = (state.pack.ownership || {}).files || {};
  if (files[ref]) return true;
  if (!ref.includes("/") && !ref.includes(".")) return false;
  return Object.keys(files).some((p) => p.endsWith("/" + ref));
}
// A ref is a PR number, commit hash, ticket key or path. The Ownership Analyst sends what each one is, so chips can say
// "#2591 Deprecate BaseCommand" or "a49e0c24 final lab commit" instead of a bare hash nobody can read.
function refInfo(ref) { return (state.pack.refs || {})[ref.trim()] || null; }
// Every chip names its kind first (PR, Issue, Jira, Commit, File), so a reader never has to guess what #3 or SHOP-2 is.
function refKind(ref, info) {
  if (info) return { pr: "PR", issue: "Issue", ticket: "Jira", commit: "Commit" }[info.kind] || "";
  if (/^[0-9a-f]{7,40}$/.test(ref)) return "Commit";
  if (/^#\d+$/.test(ref)) return "PR";
  if (/^[A-Z][A-Z0-9]+-\d+$/.test(ref)) return "Jira";
  return "File";
}
function refLabel(ref) {
  const info = refInfo(ref);
  const short = /^[0-9a-f]{7,40}$/.test(ref) ? ref.slice(0, 8) : ref;
  const kind = refKind(ref, info);
  const head = `${kind ? `<span class="k">${kind}</span>` : ""}<span class="r">${esc(short)}</span>`;
  if (!info || !info.title) return head;
  const title = info.title.length > 56 ? info.title.slice(0, 55) + "…" : info.title;
  return `${head}<span class="t">${esc(title)}</span>`;
}
function refTitle(ref, dropped) {
  if (dropped) return "Cited by the agent but not found in the fetched history, so it was dropped";
  const info = refInfo(ref);
  if (!info) return ref.includes("/") || ref.includes(".") ? "File in the repository" : "";
  const kind = { pr: "Pull request", commit: "Commit", issue: "GitHub issue", ticket: "Jira ticket" }[info.kind] || "";
  return `${kind}${info.date ? " merged " + info.date : ""}${info.status ? ", " + info.status : ""}: ${info.title}`;
}
function chip(ref, dropped) {
  const url = dropped ? null : refUrl(ref);
  const title = esc(refTitle(ref, dropped));
  return url ? `<a class="chip" href="${esc(url)}" target="_blank" rel="noopener" title="${title}">${refLabel(ref)}</a>` : `<span class="chip ${dropped ? "dropped" : ""}" title="${title}">${refLabel(ref)}</span>`;
}
// Inline markdown on already-escaped text: bold, code, and [ref] tokens as links (unknown tokens stay as written).
function inline(s) {
  return s
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\[([^\[\]\n]{2,120})\]/g, (m, ref) => {
      const u = refUrl(ref);
      if (u) return `<a class="ref" href="${esc(u)}" target="_blank" rel="noopener" title="${esc(refTitle(ref, false))}">${ref}</a>`;
      // Looks like a citation but is not in the fetched history: keep it readable, mark it quietly.
      return /^#\d+$|^[0-9a-f]{7,40}$|^[A-Z][A-Z0-9]+-\d+$|\//.test(ref) ? `<code class="unk" title="Cited by the writer but not found in the fetched history">${ref}</code>` : m;
    })
    .replace(/(^|[\s(,;])(#\d+|[A-Z][A-Z0-9]+-\d+)(?![^<]*>)(?![^<]*<\/a>)/g, (m, pre, ref) => { const u = refInfo(ref) ? refUrl(ref) : null; return u ? `${pre}<a class="ref" href="${esc(u)}" target="_blank" rel="noopener" title="${esc(refTitle(ref, false))}">${ref}</a>` : m; });
}
const linkRefs = (text) => inline(esc(text));
// A list item that is nothing but a ref ("#308", "src/x.py", "[#308]") is shown as a labelled chip, so the reader learns what it is.
function refOrText(item) {
  const bare = item.trim().replace(/^\[|\]$/g, "");
  if (refInfo(bare) || knownPath(bare)) return `<div class="chips">${chip(bare, false)}</div>`;
  return md(item).replace(/^<p>|<\/p>$/g, "");
}
function chips(evidence, unverified) {
  const good = (evidence || []).map((e) => chip(e.ref, false));
  const bad = (unverified || []).map((r) => chip(r, true));
  // Unverified refs stay visible for honesty, but quietly: a small grey line, not red boxes among the evidence.
  return (good.length ? `<div class="chips">${good.join("")}</div>` : "") + (bad.length ? `<div class="chips unverified"><span class="label">not in the fetched history:</span>${bad.join("")}</div>` : "");
}

// -------------------------------------------------------- tiny markdown
function md(text) {
  const lines = esc(text).split("\n");
  let html = "", inList = false;
  for (const raw of lines) {
    const line = raw.trimEnd();
    const bullet = /^\s*[-*]\s+(.*)/.exec(line);
    if (bullet) { if (!inList) { html += "<ul>"; inList = true; } html += `<li>${inline(bullet[1])}</li>`; continue; }
    if (inList) { html += "</ul>"; inList = false; }
    if (!line.trim()) continue;
    const h = /^(#{1,4})\s+(.*)/.exec(line);
    if (h) { html += `<h4>${inline(h[2])}</h4>`; continue; }
    if (line.startsWith("&gt;")) { html += `<blockquote>${inline(line.slice(4))}</blockquote>`; continue; }
    html += `<p>${inline(line)}</p>`;
  }
  if (inList) html += "</ul>";
  return html;
}

// ------------------------------------------------------------- rail
function resetAgents(agents) {
  state.agents = {};
  for (const a of agents) state.agents[a.id] = { ...a, status: a.on_demand ? "waiting" : "queued", events: [], ms: null, summary: "", revision: false };
}
const WORDS = { 1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten" };
const TYPICAL_S = { ownership: 15, archaeologist: 45, risk: 30, handover: 30, review: 30, coach: 40, grader: 20, hr: 45, counter: 25 };
const expectS = (id) => Math.round((TYPICAL_S[id] || 30) * (["archaeologist", "handover"].includes(id) ? Math.max(1, (Number($("max_items").value) || 15) / 15) : 1));
const expectTotalMin = () => Math.max(1, Math.round((expectS("ownership") + Math.max(expectS("archaeologist"), expectS("risk")) + expectS("handover") + Math.max(expectS("review"), expectS("coach")) + expectS("handover")) / 60));
function station(a) {
  const open = a.open ? "open" : "";
  const meta = a.status === "running" ? `running ${fmtMs(Date.now() - a.started)} of about ${expectS(a.id)} s` : a.ms != null ? `${a.status} in ${fmtMs(a.ms)}` : a.status === "waiting" ? "runs when the newcomer checks answers" : a.status === "queued" && state.running ? `queued, about ${expectS(a.id)} s` : a.status;
  const events = a.events.slice(-40).map((e) => `<li class="${esc(e.type)}">${esc(e.msg || e.error || e.type)}</li>`).join("");
  return `<li class="station ${a.status} ${open}" data-id="${a.id}">
    <div class="station-head"><span class="station-name">${esc(a.name)}${a.revision ? " (revision)" : ""}</span><span class="station-meta">${esc(meta)}</span></div>
    <div class="station-role">${esc(a.role)}</div>
    ${a.summary ? `<div class="station-summary">${esc(a.summary)}</div>` : ""}
    <ul class="station-events">${events}</ul>
  </li>`;
}
function renderRail() {
  const ids = Object.keys(state.agents);
  document.querySelector(".runlog").classList.toggle("quiet", !state.log.length);
  if (!ids.length) { $("stations").innerHTML = ""; return; }
  const known = (id) => Boolean(state.agents[id]);  // an older server may not announce every agent
  $("stations").innerHTML = AGENT_ORDER.map((step) =>
    Array.isArray(step) ? `<li class="branch">${step.filter(known).map((id) => station(state.agents[id])).join("")}</li>` : known(step) ? station(state.agents[step]) : ""
  ).join("");
  document.querySelector(".runlog").classList.toggle("quiet", !state.log.length);
  $("log").innerHTML = state.log.slice(-200).map((l) => `<li><time>${esc(l.t)}</time><span>${esc(l.msg)}</span></li>`).join("");
  const usage = (state.pack.usage || []).reduce((acc, u) => ({ p: acc.p + u.prompt, c: acc.c + u.completion, n: acc.n + u.calls }), { p: 0, c: 0, n: 0 });
  const tokens = usage.p + usage.c;
  $("meter").innerHTML = `<span>LLM calls: ${usage.n}</span><span title="${tokens.toLocaleString()} tokens: ${usage.p.toLocaleString()} sent to the model, ${usage.c.toLocaleString()} written by it">Tokens: ${fmtTokens(tokens)}${tokens ? ` (${fmtTokens(usage.p)} in, ${fmtTokens(usage.c)} out)` : ""}</span><span>GitHub calls: ${state.githubCalls || "–"}</span><span>Jira calls: ${state.jiraCalls || "–"}</span><span>Model: ${esc(state.model || "–")}</span>`;
}
$("stations").addEventListener("click", (e) => {
  const li = e.target.closest(".station");
  if (!li) return;
  const a = state.agents[li.dataset.id];
  a.open = !a.open;
  renderRail();
});
function logLine(msg) { state.log.push({ t: clock(), msg }); }

// ------------------------------------------------------------ reader
// One entry component for every list in the pack (decisions, risks, questions, quiz, days), so each tab reads the same way:
// tag + title + meta, one plain sentence, labelled bullets, an optional question for the leaver, evidence chips.
function entry({ tag, tagClass, title, meta, plain, rows = [], question, extra = "", evidence, unverified }) {
  const row = ([label, text]) => {
    if (!text || (Array.isArray(text) && !text.length)) return "";
    const body = Array.isArray(text) ? `<ul class="sub">${text.map((i) => `<li>${refOrText(i)}</li>`).join("")}</ul>` : ` ${linkRefs(text)}`;
    return `<li><b>${esc(label)}</b>${body}</li>`;
  };
  const bullets = rows.map(row).join("");
  return `<article class="entry">
    <header>${tag ? `<span class="tag ${esc(tagClass || tag)}">${esc(tag)}</span>` : ""}<h4>${linkRefs(title)}</h4>${meta ? `<span class="meta path">${esc(meta)}</span>` : ""}</header>
    ${plain ? `<p class="plain">${linkRefs(plain)}</p>` : ""}
    ${bullets ? `<ul class="rows">${bullets}</ul>` : ""}
    ${question ? `<p class="q">Ask the leaver: ${linkRefs(question)}</p>` : ""}
    ${extra}${chips(evidence, unverified)}
  </article>`;
}
const decisionEntry = (d) => entry({ tag: d.leaver_answer ? "confirmed by the leaver" : d.confidence, tagClass: d.confidence, title: d.title, plain: d.plain, rows: [["What changed", d.what_changed], ["Why", d.why], ["Leaver says", d.leaver_answer]], question: d.leaver_answer ? "" : d.question_for_leaver, evidence: d.evidence, unverified: d.unverified_refs });
const riskEntry = (r, quiet) => entry({ tag: r.severity, title: r.title, meta: r.area, rows: [["Why it matters", r.why], ["Do now", r.mitigation]], evidence: r.evidence, unverified: quiet ? [] : r.unverified_refs });
// One component for everything someone answers: exit questions (leaver), quiz items (newcomer), decisions to confirm (leaver).
// kind + index key the answer in state.answers; `given` shows an answer already on record; `verdict` is the grader's reply.
function qa({ n, text, why, evidence, unverified, kind, index, editable, given, placeholder, verdict, reference }) {
  const value = ((state.answers[kind] || {})[index]) || "";
  let extra = "";
  if (editable) extra += `<textarea class="answer-box" data-kind="${kind}" data-i="${index}" rows="2" placeholder="${esc(placeholder || "Your answer")}">${esc(value)}</textarea>`;
  else if (given) extra += `<p class="given"><b>${esc(given.label)}</b> ${linkRefs(given.text)}</p>`;
  if (verdict) {
    const own = new Set((evidence || []).map((e) => e.ref));
    extra += `<p class="verdict"><span class="tag ${verdict.verdict}">${verdict.verdict}</span>${linkRefs(verdict.feedback)}</p>${chips((verdict.evidence || []).filter((e) => !own.has(e.ref)))}`;
  }
  if (reference) extra += `<details class="answer"${reference.open ? " open" : ""}><summary>${esc(reference.label)}</summary><p>${linkRefs(reference.text)}</p></details>`;
  return entry({ title: `${n}. ${text}`, rows: why ? [["Why it matters", why]] : [], extra, evidence, unverified });
}
const questionEntry = (q, i) => qa({ n: i + 1, text: q.question, why: q.why_it_matters, evidence: q.evidence, kind: "questions", index: i,
  editable: state.role === "leaver", placeholder: "Your answer, as you would tell a colleague", given: q.leaver_answer ? { label: "Leaver's answer", text: q.leaver_answer } : null });
const empty = (who) => `<div class="empty"><p>${state.running ? `Waiting for the ${who}.` : "Run a handover to see this."}</p></div>`;
const fileList = (paths) => `<ul class="files">${paths.map((p) => `<li>${chip(p, false)}</li>`).join("")}</ul>`;

const TABS = {
  overview() {
    const p = state.pack, own = p.ownership, rv = p.review, rk = p.risks, dc = p.decisions;
    if (!own) return `<div class="empty"><p>${state.running ? "Reading history. The overview fills in as agents finish." : "Run a handover to see the overview."}</p></div>`;
    const errors = (p.errors || []).map((e) => `<div class="notice bad"><b>${esc((state.agents[e.agent] || {}).name || e.agent)}</b> did not finish: ${esc(e.error)}</div>`).join("");
    const counts = own.counts;
    const sev = { high: 0, medium: 1, low: 2 };
    const topRisks = rk ? rk.risks.slice().sort((a, b) => sev[a.severity] - sev[b.severity]).slice(0, 3) : [];
    const areas = rk ? rk.bus_factor.areas_at_risk : [];
    // This tab is for the person deciding what to do about the departure, not for the engineer taking over.
    return `${errors}
      <p class="lede">${esc(state.leaverName || state.leaver)} leaves ${esc(state.repo.name)}. ${linkRefs(own.narrative.summary)}</p>
      <div class="stats">
        <div class="stat"><b>${counts.read ?? counts.items}</b><span>${p.mode === "pr" ? "pull requests" : "commits"} read in depth${counts.items > (counts.read ?? counts.items) ? ` of ${counts.items} scanned` : ""}</span></div>
        <div class="stat"><b>${counts.sole_owned}</b><span>files mostly theirs (70%+ of recent history)</span></div>
        <div class="stat"><b>${rk ? rk.counts.high : "–"}</b><span>high risks</span></div>
        <div class="stat"><b>${dc ? dc.counts.unknown + dc.counts.inferred : "–"}</b><span>decisions only they can explain</span></div>
        <div class="stat"><b>${rv ? rv.exit_questions.length : "–"}</b><span>questions to ask before they go</span></div>
      </div>
      ${rk ? `<h3>Bus factor</h3><p>${areas.length
          ? `In ${areas.length} area${areas.length > 1 ? "s" : ""} the bus factor is 1: ${esc(state.leaverName || state.leaver)} wrote most of the recent history of ${rk.bus_factor.sole_owned_files} files read (${areas.map((a) => `<span class="path">${esc(a)}</span>`).join(", ")}). When they leave, nobody on the team knows that code well.`
          : `No area depends on ${esc(state.leaverName || state.leaver)} alone: every file they changed has at least one other recent author.`}</p>` : ""}
      ${own.replacement ? absorb(own.replacement) : ""}
      ${topRisks.length ? `<h3>What breaks first</h3>${topRisks.map((r) => riskEntry(r, true)).join("")}<p class="why">${rk.risks.length} risks in total; see the Risks tab.</p>` : ""}
      ${rv && rv.exit_questions.length ? `<h3>Ask before their last day</h3><ol class="plainlist">${rv.exit_questions.slice(0, 3).map((q) => `<li>${linkRefs(q.question)}</li>`).join("")}</ol><p class="why">${rv.exit_questions.length} questions in total; see Ask before they go.</p>` : ""}
      ${dc && dc.decisions.length ? `<h3>Decisions, in plain terms</h3><ul class="plainlist">${dc.decisions.slice(0, 5).map((d) => `<li><span class="tag ${d.confidence}">${d.confidence}</span>${esc(d.plain || d.title)}</li>`).join("")}</ul><p class="why"><span class="tag confirmed">confirmed</span> the reason is written down in a PR, ticket or comment. <span class="tag inferred">inferred</span> deduced from the code change. <span class="tag unknown">unknown</span> only the leaver can answer.</p>` : ""}
      ${rv ? `<h3>How much to trust this pack</h3><div class="scores"><div class="score"><b>${rv.completeness}</b><span>completeness</span></div><div class="score"><b>${rv.grounding}</b><span>grounding: claims backed by evidence</span></div></div><p>${esc(rv.verdict)}</p>${sentBack(rv)}${rv.gaps.length ? `<h4>Still unknown</h4><ul>${rv.gaps.map((g) => `<li>${linkRefs(g)}</li>`).join("")}</ul>` : ""}` : ""}`;
  },
  ownership() {
    const own = state.pack.ownership;
    if (!own) return empty("Ownership Analyst");
    const areas = own.narrative.areas;
    const rows = own.areas.slice(0, 25).map((a) => {
      const n = areas.find((x) => x.name === a.name);
      return `<tr><td><span class="path">${esc(a.name)}</span><br><span>${esc(n ? n.what_it_does : "")}</span></td><td class="num">${a.files}</td><td class="num">${a.touches}</td><td class="num">${a.sole_owned}</td></tr>`;
    }).join("");
    const sole = own.sole_owned.map((p) => { const f = own.files[p] || {}; return `<tr><td>${chip(p, false)}</td><td class="num">${f.touches ?? ""}</td><td class="num">${f.share != null ? Math.round(f.share * 100) + "%" : ""}</td><td>${esc((f.others || []).join(", ") || "nobody else")}</td></tr>`; }).join("");
    return `<h3>Areas they worked in</h3><table><tr><th>Area</th><th class="num">Files</th><th class="num">Touches</th><th class="num">Sole-owned</th></tr>${rows}</table>
      <h3>Files mostly theirs</h3><p>Share is the leaver's part of the last 50 commits to the file on ${esc(state.repo.default_branch)}. 70% or more counts as sole-owned.</p>
      ${sole ? `<table><tr><th>File</th><th class="num">Touches</th><th class="num">Share</th><th>Other authors</th></tr>${sole}</table>` : "<p>None found in the files read.</p>"}
      ${own.fix_prone.length ? `<h3>Fix-prone files</h3><ul class="files">${own.fix_prone.map((p) => `<li>${chip(p, false)} <span class="why">fixed ${own.files[p]?.fixes ?? "?"} times</span></li>`).join("")}</ul>` : ""}
      ${own.cochange.length ? `<h3>Files that change together</h3><ul class="files">${own.cochange.map((c) => `<li>${chip(c.a, false)} ${chip(c.b, false)} <span class="why">${c.count} times</span></li>`).join("")}</ul>` : ""}
      ${own.config_paths.length ? `<h3>Config and infrastructure they touched</h3>${fileList(own.config_paths)}` : ""}`;
  },
  decisions() {
    const dc = state.pack.decisions;
    if (!dc) return empty("Decision Archaeologist");
    const warn = dc.failed_batches ? `<div class="notice">${dc.failed_batches} batch${dc.failed_batches > 1 ? "es" : ""} of changes could not be read; decisions below are partial.</div>` : "";
    const legend = `<p class="legend"><span class="tag confirmed">confirmed</span> the reason is written in the PR, ticket or a code comment. <span class="tag inferred">inferred</span> the reason was worked out from the code change; check it. <span class="tag unknown">unknown</span> no reason anywhere; only the leaver can answer.</p>`;
    if (state.role === "leaver") {
      const items = dc.decisions.map((d) => qa({ n: d.index + 1, text: d.question_for_leaver || `Why was this done: ${d.title}?`, why: d.what_changed, evidence: d.evidence, kind: "decisions", index: d.index,
        editable: true, placeholder: "The reason, in your words", given: null }) + (d.leaver_answer ? `<p class="given why">Already answered: ${esc(d.leaver_answer)}</p>` : "")).join("");
      return `<p class="lede">These decisions were read from the code without a written reason. A line from you turns each one into a confirmed fact for whoever takes over.</p>${items || "<p>Nothing to confirm.</p>"}${submitBar()}`;
    }
    return warn + legend + (dc.decisions.length ? dc.decisions.map(decisionEntry).join("") : "<p>No non-trivial decisions found in the changes read.</p>");
  },
  risks() {
    const rk = state.pack.risks;
    if (!rk) return empty("Risk Auditor");
    return `<p class="lede">${linkRefs(rk.summary)}</p>` + rk.risks.map((r) => riskEntry(r, false)).join("");
  },
  handover() {
    const h = state.pack.handover;
    if (!h) return empty("Handover Writer");
    return `${h.revised ? `<p class="why"><span class="tag done">revised after review</span></p>` : ""}<div class="md">${h.sections.map((s) => `<h3>${esc(s.heading)}</h3>${md(s.markdown)}`).join("")}</div>`;
  },
  week() {
    const c = state.pack.coach;
    if (!c) return empty("Newcomer Coach");
    const days = c.days.map((d) => entry({ tag: `Day ${d.day}`, tagClass: "day", title: d.focus, rows: [["Read", d.read], ["Do", d.do], ["Ask", d.ask]] })).join("");
    const g = state.grade || {}, reading = Boolean(state.packId) && ["lead", "director"].includes(state.role), taken = reading && Boolean((state.activity || {}).quiz);
    const quiz = c.quiz.map((q, i) => qa({ n: i + 1, text: q.question, evidence: q.evidence, unverified: q.unverified_refs, kind: "quiz", index: i, editable: !reading,
      given: reading && taken ? { label: "Their answer", text: ((state.answers.quiz || [])[i] || "").trim() || "(skipped)" } : null,
      placeholder: "Your answer, from memory", verdict: (g.verdicts || [])[i],
      reference: q.answer ? { label: reading ? "Reference answer" : ((state.answers.quiz || [])[i] || "").trim() ? "Show the reference answer" : "Skipped; the handover says", text: q.answer, open: Boolean((g.verdicts || [])[i]) && (g.verdicts || [])[i].verdict !== "correct" } : null })).join("");
    const button = reading ? (g.summary ? `<p class="why">${esc(g.summary)}</p>` : "") : `<p class="quiz-actions"><button type="button" id="grade" ${state.grading ? "disabled" : ""}>${state.grading ? "Checking with the Quiz Grader…" : "Check my answers"}</button>${g.summary ? `<span class="why">${esc(g.summary)}</span>` : ""}</p>`;
    const lede = reading ? (taken ? `The incoming engineer's answers, with the Quiz Grader's verdicts, ${ago((state.activity.quiz || {}).at)}.` : "The incoming engineer has not taken the quiz yet; their answers and the verdicts will show here.")
      : "Answer from memory, then let the Quiz Grader compare your answers with the handover. The reference answers appear after the check, opened for what was missed. Your team lead sees the result.";
    return `<h3>First week</h3>${days}<h3>Self-check</h3><p class="why">${lede}</p>${quiz}${button}`;
  },
  ask() {
    const rv = state.pack.review;
    if (!rv) return empty("Reviewer");
    const lede = state.role === "leaver" ? "Before your last day: these are the things nobody else can recover from the code. Short answers are fine." : "Questions for the exit interview, ordered by what cannot be recovered from the code.";
    return `<p class="lede">${lede}</p>${rv.exit_questions.map(questionEntry).join("")}${state.role === "leaver" ? submitBar() : ""}`;
  },
  hr() {
    const qs = state.hrQuestions.map((q, i) => qa({ n: i + 1, text: q, kind: "hr", index: i, editable: true, placeholder: "Optional; in your own words" })).join("");
    return `<p class="lede">Three questions from HR. They go to HR only, not to your lead, and all three are optional.</p>${qs}${submitBar()}`;
  },
  brief() {
    const h = state.hr || {}, b = h.brief, r = h.replacement;
    const plain = (t) => esc(String(t || "").replace(/\s*\[[^\]]+\]/g, ""));  // HR reads prose, not evidence refs
    if (!b) return `<div class="empty"><p>The HR Brief Writer has not run for this pack yet. It runs once the handover is finished; open this link again in a minute.</p></div>`;
    const weeks = b.ramp_up_weeks || String(b.ramp_up || "").split(/[.,;]/)[0], why = b.ramp_up_why || "";
    const skill = (s) => `<li><b>${esc(s.name)}</b>${s.level === "nice" ? `<span class="tag nice">nice to have</span>` : ""}<span class="why">${plain(s.because)}</span></li>`;
    const answered = Object.keys(h.answers || {}).length;
    const answers = h.questions.map((q, i) => qa({ n: i + 1, text: q, kind: "hr", index: i, given: (h.answers || {})[i] ? { label: "Their answer", text: (h.answers || {})[i] } : { label: "", text: "Not answered yet." } })).join("");
    return `<p class="lede">${plain(b.summary)}</p>
      <div class="stats"><div class="stat"><b>${esc(b.role_title)}</b><span>${esc(b.seniority)} level, the role to hire</span></div><div class="stat"><b>${esc((r || {}).level || "unknown")}</b><span>replacement difficulty, from the repository history</span></div><div class="stat"><b>${plain(weeks)}</b><span>until the new hire works alone</span></div></div>
      ${why ? `<p class="why">${plain(why)}</p>` : ""}
      <h3>Skills</h3><ul class="skills">${b.skills.filter((s) => s.level === "must").map(skill).join("")}${b.skills.filter((s) => s.level !== "must").map(skill).join("")}</ul>
      <h3>Responsibilities</h3><ul class="plainlist">${b.responsibilities.map((x) => `<li>${plain(x)}</li>`).join("")}</ul>
      <h3>Interview questions</h3><ol class="plainlist">${b.interview_questions.map((x) => `<li>${plain(x)}</li>`).join("")}</ol>
      <h3>Exit questions</h3><p class="why">${answered ? `${esc(state.leaverName)} answered ${answered} of ${h.questions.length}${h.hr_answered_at ? `, ${ago(h.hr_answered_at)}` : ""}.` : `${esc(state.leaverName)} has not answered yet; you will get an email when they do.`}</p>${answers}`;
  },
  counter() {
    const h = state.hr || {}, c = h.counter, r = h.replacement || {};
    const plain = (xs) => xs.map((t) => String(t).replace(/\s*\[[^\]]+\]/g, ""));
    const tagOf = { counter: "confirmed", "band exception": "inferred", "no counter": "high", "find out first": "unknown" };
    const hint = r.level === "high" ? `${esc(state.leaverName)} is hard to replace by the repository's own history, so a counter-offer is worth analysing.` : `Replacement difficulty is ${esc(r.level || "unknown")}; the rule will not recommend a counter-offer, but the analysis still lists what leaves with them.`;
    const num = (id, label, hint) => `<label>${label}<input id="${id}" type="text" inputmode="numeric" autocomplete="off" placeholder="${hint}" value="${esc((state.counterInput || {})[id] || "")}"><small class="field-note" hidden>Whole numbers only, like 250000.</small></label>`;
    const form = `<form class="numbers" id="counter-form">${num("current", "Current pay, per month", "e.g. 250000")}${num("offer", "Their new offer, per month", "e.g. 350000, blank if unknown")}${num("band_max", "Band maximum for this role", "e.g. 300000")}
      <button type="submit" ${state.countering ? "disabled" : ""}>${state.countering ? "Checking with the Counter-offer Analyst…" : c ? "Run again" : "Run counter-offer analysis"}</button></form>
      <p class="why">Whole numbers, any currency, the same for all three (PKR per month works). The rule: at or above ${esc(String((c && c.rule.limit) || 1.5))}x current pay the offer is not matched; inside the band and hard to replace, counter; above the band, a band exception. The numbers are not stored, only the call.</p>`;
    const result = !c ? "" : `<h3>Recommendation</h3><p class="lede"><span class="tag ${tagOf[c.recommendation] || "unknown"}">${esc(c.recommendation)}</span> ${esc(c.rule.why)}</p>
      ${entry({ title: "Why", rows: [["Points", plain(c.reasoning)], ["If they go, HR should", plain(c.if_they_go || c.risks_if_they_leave || [])], ["If countering, beyond pay", plain(c.if_countering)]] })}<p class="why">Analysed ${ago(c.at)}.</p>`;
    return `<p class="lede">${hint}</p>${form}${result}`;
  },
};
const ago = (iso) => { const m = Math.round((Date.now() - Date.parse(iso)) / 60000); return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`; };
// Replacement difficulty: computed from history, no model involved, so every number here can be checked in the Ownership tab.
function absorb(r) {
  const who = r.helpers.length ? `People who have recently touched those files: ${r.helpers.map((h) => `<b>${esc(h.login)}</b> (${h.files} file${h.files > 1 ? "s" : ""})`).join(", ")}.` : "Nobody else has recently touched any of those files.";
  const lines = r.sole_owned
    ? [`${r.sole_owned} file${r.sole_owned > 1 ? "s" : ""} in the changes read are mostly theirs: they wrote 70% or more of the recent history.`,
       r.core.length ? `${r.core.length} of them ${r.core.length > 1 ? "are" : "is"} core code, not config, tests or docs: ${r.core.slice(0, 4).map((p) => chip(p, false)).join(" ")}${r.core.length > 4 ? " and more" : ""}.` : "None of them is core code; they are config, tests or docs.",
       r.fragile.length ? `${r.fragile.length} of them keep${r.fragile.length > 1 ? "" : "s"} needing fixes: ${r.fragile.slice(0, 3).map((p) => chip(p, false)).join(" ")}.` : "None of them is fix-prone.",
       r.uncovered.length ? `${r.uncovered.length} ha${r.uncovered.length > 1 ? "ve" : "s"} never been touched by anyone else in recent history.` : "Every one of them has at least one other recent author.",
       who]
    : ["Every file they changed has at least one other recent author. The team can absorb this with a normal handover."];
  const verdict = { high: "Hard to replace. Plan the handover before the last day and pair the people named below with the leaver now.", medium: "Replaceable with a planned handover. Someone else has touched most of this code.", low: "Easy to absorb." }[r.level];
  return `<h3>Can the team absorb this?</h3><p><span class="tag ${r.level}">${r.level}</span>${verdict}</p><ul>${lines.map((l) => `<li>${l}</li>`).join("")}</ul>`;
}
// The reviewer's red pen: sentences in the first draft that the evidence did not support. One line, expandable.
function sentBack(rv) {
  const n = rv.unsupported_claims.length;
  if (!n) return `<p class="why">The reviewer found no sentence in the handover that its evidence did not support.</p>`;
  const revised = state.pack.handover && state.pack.handover.revised;
  const summary = revised
    ? `The reviewer sent ${n} sentence${n > 1 ? "s" : ""} back for revision; the Handover tab shows the revised version.`
    : `${n} sentence${n > 1 ? "s" : ""} in the handover could not be verified against the evidence (no time for a revision round).`;
  return `<details class="sentback"><summary>${summary}</summary><ul class="claims">${rv.unsupported_claims.map((c) => `<li><span class="claim">${linkRefs(c.text)}</span><span class="why">${linkRefs(c.problem)}</span></li>`).join("")}</ul></details>`;
}
function renderPanel() { $("panel").innerHTML = (state.tab === "overview" ? cameBack() : "") + TABS[state.tab](); }
function cameBack() {
  const a = state.activity;
  if (!a || !state.packId || !["lead", "director"].includes(state.role)) return "";
  const ans = a.answers || {}, nq = Object.keys(ans.questions || {}).length, nd = Object.keys(ans.decisions || {}).length, who = state.leaverName || state.leaver;
  if (!ans.submitted_at && !a.quiz) return "";
  const counts = a.quiz ? a.quiz.grade.verdicts.reduce((c, v) => ({ ...c, [v.verdict]: (c[v.verdict] || 0) + 1 }), {}) : null;
  const l1 = ans.submitted_at ? `${esc(who)} answered ${nq} question${nq === 1 ? "" : "s"} and confirmed ${nd} decision${nd === 1 ? "" : "s"}, ${ago(ans.submitted_at)}.` : `${esc(who)} has not answered yet.`;
  const l2 = a.quiz ? `The incoming engineer scored ${counts.correct || 0} correct, ${counts.partial || 0} partial, ${counts.missed || 0} missed, ${ago(a.quiz.at)}; see First week.` : "The incoming engineer has not taken the quiz yet.";
  return `<p class="why came-back">${l1} ${l2}</p>`;
}
$("panel").addEventListener("input", (e) => {
  const t = e.target.closest("textarea.answer-box");
  if (t) state.answers[t.dataset.kind][t.dataset.i] = t.value;
  const n = e.target.closest("#counter-form input");
  if (n) {
    (state.counterInput = state.counterInput || {})[n.id] = n.value;
    const bad = n.value.replace(/[,\s]/g, "") && !/^\d+$/.test(n.value.replace(/[,\s]/g, ""));  // checked as they type: red border and a line under the field, no toast
    n.classList.toggle("bad", bad); n.nextElementSibling.hidden = !bad;
  }
});
$("panel").addEventListener("submit", async (e) => {
  if (e.target.id !== "counter-form") return;
  e.preventDefault();
  const raw = (id) => (($("counter-form").querySelector("#" + id) || {}).value || "").replace(/[,\s]/g, "");
  const bad = ["current", "offer", "band_max"].find((id) => raw(id) && !/^\d+$/.test(raw(id)));
  if (bad) { notice("warn", "Whole numbers only, like 250000.", "No decimals, letters or currency signs."); $("counter-form").querySelector("#" + bad).focus(); return; }
  const v = (id) => Number(raw(id)) || 0;
  if (!v("current")) { notice("warn", "Current pay is needed.", "The rule compares the offer with it."); return; }
  state.countering = true; renderPanel();
  try {
    const r = await fetch(`/api/pack/${state.packId}/counter?key=${encodeURIComponent(state.packKey)}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ current: v("current"), offer: v("offer"), band_max: v("band_max") }) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || `Server returned ${r.status}`);
    state.hr.counter = data;
  } catch (err) { notice("stop", "The Counter-offer Analyst could not finish.", esc(err.message)); }
  finally { state.countering = false; renderPanel(); }
});
function submitBar() {
  const n = Object.values(state.answers.questions).filter((a) => a.trim()).length + Object.values(state.answers.decisions).filter((a) => a.trim()).length + Object.values(state.answers.hr).filter((a) => a.trim()).length;
  return `<p class="quiz-actions"><button type="button" id="submit-answers" ${state.submitting ? "disabled" : ""}>${state.submitting ? "Saving and updating the handover…" : "Submit my answers"}</button><span class="why">${n ? `${n} answer${n > 1 ? "s" : ""} ready to send` : "Answer what you can; you can come back to this link."}</span></p>`;
}
// The leaver's answers go to the stored pack; the server folds them in and rewrites the handover once.
async function submitAnswers() {
  if (state.submitting) return;
  const questions = Object.fromEntries(Object.entries(state.answers.questions).filter(([, v]) => v.trim()));
  const decisions = Object.fromEntries(Object.entries(state.answers.decisions).filter(([, v]) => v.trim()));
  const hr = Object.fromEntries(Object.entries(state.answers.hr).filter(([, v]) => v.trim()));
  if (!Object.keys(questions).length && !Object.keys(decisions).length && !Object.keys(hr).length) { notice("warn", "Nothing to send yet.", "Write at least one answer first."); return; }
  state.submitting = true; renderPanel();
  try {
    const r = await fetch(`/api/pack/${state.packId}/answers?key=${encodeURIComponent(state.packKey)}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ questions, decisions, hr }) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || `Server returned ${r.status}`);
    await loadPack();
    notice("done", "Thank you, your answers are saved.", `${data.confirmed} decision${data.confirmed === 1 ? "" : "s"} now confirmed.${data.handover_updated ? " The handover has been updated for whoever takes over." : data.problem ? " The handover could not be rewritten this time; your answers are kept." : ""}`);
  } catch (err) {
    notice("stop", "The answers could not be saved.", esc(err.message));
  } finally {
    state.submitting = false; renderPanel();
  }
}
$("panel").addEventListener("click", (e) => {
  if (e.target.closest("#grade")) gradeQuiz();
  if (e.target.closest("#submit-answers")) submitAnswers();
  const copy = e.target.closest("button[data-copy]");
  if (copy) navigator.clipboard.writeText(location.origin + copy.dataset.copy).then(() => { copy.textContent = "Copied"; setTimeout(() => { copy.textContent = "Copy link"; }, 1500); });
});
const markTab = (x, on) => { x.classList.toggle("active", on); if (on) x.setAttribute("aria-current", "page"); else x.removeAttribute("aria-current"); };
const tabsMore = () => { const t = $("tabs"); t.classList.toggle("more", t.scrollLeft + t.clientWidth < t.scrollWidth - 1); };
$("tabs").addEventListener("scroll", tabsMore); window.addEventListener("resize", tabsMore); tabsMore();
$("tabs").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-tab]");
  if (!b) return;
  state.tab = b.dataset.tab;
  for (const x of $("tabs").querySelectorAll("button[data-tab]")) markTab(x, x === b);
  renderPanel();
});
function applyRole(role) {
  state.role = role;
  document.body.className = `role-${role}`;
  const allowed = ROLE_TABS[role].filter((t) => t !== "hr" || state.hrQuestions.length);
  for (const x of $("tabs").querySelectorAll("button[data-tab]")) {
    x.hidden = !allowed.includes(x.dataset.tab); x.style.order = Math.max(0, allowed.indexOf(x.dataset.tab));
    x.dataset.label = x.dataset.label || x.textContent; x.textContent = (ROLE_LABELS[role] || {})[x.dataset.tab] || x.dataset.label;
  }
  if (!allowed.includes(state.tab)) state.tab = allowed[0];
  for (const x of $("tabs").querySelectorAll("button[data-tab]")) markTab(x, x.dataset.tab === state.tab);
  tabsMore();
}
// A link with ?pack=ID&key=... opens a stored pack in the role the key grants. No run, no form.
async function loadPack() {
  const r = await fetch(`/api/pack/${state.packId}?key=${encodeURIComponent(state.packKey)}`);
  const v = await r.json().catch(() => ({}));
  if (!r.ok) { applyRole("lead"); if (r.status >= 500) notice("stop", "The pack could not be loaded right now.", "The storage did not answer in time. Reload the page to try again."); else notice("stop", "This link does not open a pack.", esc(v.detail || `Server returned ${r.status}`)); return; }
  state.repo = v.repo; state.leaver = v.leaver.login; state.leaverName = v.leaver.name || v.leaver.login;
  if (v.role === "lead" || v.role === "director") {
    state.pack = v.pack; state.activity = v.activity; state.meKnown = Boolean(v.me_known); if (v.model) state.model = v.model;
    if (v.activity.quiz) { state.answers.quiz = v.activity.quiz.answers; state.grade = v.activity.quiz.grade; }
    if (v.agents) {  // the pipeline that made this pack, with what each agent spent
      resetAgents(v.agents); state.githubCalls = (v.calls || {}).github || 0; state.jiraCalls = (v.calls || {}).jira || 0;
      const spent = {};
      for (const u of v.pack.usage || []) { const t = spent[u.agent] || (spent[u.agent] = { calls: 0, tokens: 0 }); t.calls += u.calls; t.tokens += u.prompt + u.completion; }
      for (const [id, t] of Object.entries(spent)) { const a = state.agents[id]; if (a && t.calls) { a.status = "done"; a.summary = `${t.calls} call${t.calls > 1 ? "s" : ""}, ${fmtTokens(t.tokens)} tokens`; } }
      for (const a of Object.values(state.agents)) if (a.status === "queued") a.status = "done";
      renderRail();
    }
  }
  else if (v.role === "leaver") {
    state.pack = { review: { exit_questions: v.questions }, decisions: { decisions: v.decisions, counts: {} }, refs: v.refs };
    state.answers = { quiz: [], questions: { ...v.answers.questions }, decisions: { ...v.answers.decisions }, hr: { ...(v.answers.hr || {}) } };
    state.hrQuestions = v.hr_questions || [];
  } else if (v.role === "hr") { state.hr = v; state.pack = {}; }
  else { state.pack = v.pack; if (v.quiz) { state.answers.quiz = v.quiz.answers; state.grade = v.quiz.grade; } }
  applyRole(v.role);
  const who = state.leaverName, repo = state.repo.name;
  document.querySelector(".tagline").textContent = v.role === "leaver" ? `You are leaving ${repo}. These are the questions only you can answer.`
    : v.role === "newcomer" ? `You are taking over ${repo} from ${who}. Read, then check yourself.`
    : v.role === "hr" ? `${who} is leaving ${repo}. The brief for their replacement, and whether to counter.`
    : v.role === "director" ? `${who} is leaving ${repo}. The pack the team lead shared with you.` : "What leaves with an engineer, written down before they go.";
  setDownloadReady(Boolean(state.pack.handover));
  setStatus(v.role === "lead" ? `Stored pack, version ${v.version}` : "");
  setShareReady(v.role === "lead");
  renderPanel();
}

// ------------------------------------------------------------ toasts: one component for every run outcome
// Done, timeout, agent failure, dropped connection: title, one line, one or two actions, stays until closed.
function toast(t) { state.toast = t; renderToast(); }
function renderToast() {
  const t = state.toast;
  $("toasts").innerHTML = !t ? "" : `<div class="toast ${esc(t.kind)}" role="status">
    <span class="stripe" aria-hidden="true"></span>
    <div class="toast-text"><b>${esc(t.title)}</b>${t.body ? `<p>${t.body}</p>` : ""}
      ${(t.actions || []).length ? `<div class="toast-actions">${t.actions.map((a) => `<button data-action="${esc(a.action)}" data-n="${a.n || ""}">${esc(a.label)}</button>`).join("")}<button class="secondary" data-action="dismiss">Close</button></div>` : ""}</div>
    <button class="close" data-action="dismiss" aria-label="Dismiss" title="Dismiss">×</button>
  </div>`;
}
$("toasts").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-action]");
  if (!b) return;
  if (b.dataset.action === "rerun") { $("max_items").value = b.dataset.n; toast(null); $("run-form").requestSubmit(); }
  if (b.dataset.action === "export") downloadMarkdown();
  if (b.dataset.action === "example") location.href = state.demo;
  if (b.dataset.action === "newtab") { window.open("/", "_blank"); toast(null); }

  if (b.dataset.action === "dismiss") toast(null);
});
const agentNames = (filter) => Object.values(state.agents).filter(filter).map((a) => a.name);
const names = (list) => list.map(esc).join(", ");
const fmtClock = () => { const s = Math.round((Date.now() - state.started) / 1000); return s >= 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s} s`; };
const notice = (kind, title, body) => toast({ kind, title, body, actions: [] });
function runToast(kind, title, body, rerun) {
  const items = Number($("max_items").value) || 10;
  const actions = rerun === "fewer" ? [{ label: `Run again with ${Math.max(5, Math.round(items * 2 / 3))} changes`, action: "rerun", n: Math.max(5, Math.round(items * 2 / 3)) }]
    : rerun === "example" ? (state.demo ? [{ label: "Open the example pack", action: "example" }] : [])
    : rerun ? [{ label: "Run again", action: "rerun", n: items }] : [{ label: "Download markdown", action: "export" }];
  toast({ kind, title, body, actions });
}
// The seventh agent runs on demand: one call, every answer graded against the handover the browser already holds.
async function gradeQuiz() {
  const c = state.pack.coach, h = state.pack.handover;
  if (!c || !h || state.grading) return;
  const answers = c.quiz.map((q, i) => (state.answers.quiz || [])[i] || "");
  if (!answers.some((a) => a.trim())) { notice("warn", "Nothing to check yet.", "Write at least one answer first."); return; }
  const g = state.agents.grader || (state.agents.grader = { id: "grader", name: "Quiz Grader", role: "", on_demand: true, status: "waiting", events: [] });
  state.grading = true; g.status = "running"; g.started = Date.now(); g.events = [{ kind: "llm", type: "llm", msg: `Grading ${answers.filter((a) => a.trim()).length} answers` }]; g.open = true;
  renderPanel(); renderRail();
  try {
    const r = state.packId
      ? await fetch(`/api/pack/${state.packId}/quiz?key=${encodeURIComponent(state.packKey)}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ answers }) })
      : await fetch("/api/quiz", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ repo: state.repo, leaver: { login: state.leaver, name: state.leaverName || state.leaver }, quiz: c.quiz.map((q) => ({ question: q.question, answer: q.answer, evidence: q.evidence })), answers, sections: h.sections }) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || `Server returned ${r.status}`);
    state.grade = data;
    const counts = { correct: 0, partial: 0, missed: 0 };
    for (const v of data.verdicts) counts[v.verdict] = (counts[v.verdict] || 0) + 1;
    g.status = "done"; g.ms = Date.now() - g.started; g.summary = `${counts.correct} correct, ${counts.partial} partial, ${counts.missed} missed`; g.open = false;
    if (data.usage) state.pack.usage = (state.pack.usage || []).concat([data.usage]);
    logLine(`Quiz Grader done: ${g.summary}`);
  } catch (err) {
    g.status = "failed"; g.ms = Date.now() - g.started; g.summary = err.message;
    notice("stop", "The Quiz Grader could not check the answers.", esc(err.message));
  } finally {
    state.grading = false;
    renderPanel(); renderRail();
  }
}
// The run takes minutes; people switch tabs. Tell them when it is over, and bring them back on click.
function announceDone(text) {
  document.title = "Done: Handover Pack";
  if (document.hidden && "Notification" in window && Notification.permission === "granted") {
    const n = new Notification("Handover Pack", { body: text });
    n.onclick = () => { window.focus(); n.close(); };
  }
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) document.title = "Handover Pack"; });
// A run lives on this tab's connection: leaving the page stops it. The logo offers a new tab; back, close and the address bar get the browser's own warning.
document.querySelector(".wordmark a").addEventListener("click", (e) => {
  if (!state.running) return;
  e.preventDefault();
  toast({ kind: "warn", title: "A handover is running here.", body: "Leaving this page would stop it. Open the start page in a new tab instead?", actions: [{ label: "Open in a new tab", action: "newtab" }] });
});
window.addEventListener("beforeunload", (e) => { if (state.running) { e.preventDefault(); e.returnValue = ""; } });

// ------------------------------------------------------------ export
// Three readers, three documents. "all" is everything in one file.
const AUDIENCE = { all: { title: "", parts: ["summary", "replacement", "handover", "decisions", "risks", "ask", "week", "quiz"] } };
function packMarkdown(audience = "all") {
  const p = state.pack, who = state.leaverName || state.leaver, spec = AUDIENCE[audience];
  const out = [`# Handover Pack${spec.title ? ", " + spec.title : ""}: ${who} leaving ${state.repo.full_name}`, ""];
  const r = p.ownership && p.ownership.replacement;
  for (const part of spec.parts) {
    if (part === "summary" && p.ownership) out.push(`## Summary`, "", p.ownership.narrative.summary, "");
    if (part === "replacement" && r) out.push(`## Replacement difficulty: ${r.level}`, "", `- ${r.sole_owned} files with no other recent author; ${r.core.length} core, ${r.fragile.length} fix-prone, ${r.uncovered.length} never touched by anyone else`, r.helpers.length ? `- People who have touched those files: ${r.helpers.map((h) => `${h.login} (${h.files})`).join(", ")}` : "- Nobody else has touched those files", "");
    if (part === "handover" && p.handover) for (const s of p.handover.sections) out.push(`## ${s.heading}`, "", s.markdown, "");
    if (part === "decisions" && p.decisions) { out.push("## Decisions", ""); for (const d of p.decisions.decisions) out.push(`- [${d.confidence}] **${d.title}**: ${d.plain ? d.plain + " " : ""}${d.what_changed} Why: ${d.why} (${d.evidence.map((e) => e.ref).join(", ")})${d.question_for_leaver ? ` Ask: ${d.question_for_leaver}` : ""}`); out.push(""); }
    if (part === "open" && p.decisions) { const open = p.decisions.decisions.filter((d) => d.confidence !== "confirmed"); if (open.length) { out.push("## Decisions only you can confirm", "", `Please write the reason next to each one.`, ""); for (const d of open) out.push(`- [${d.confidence}] **${d.title}**: ${d.what_changed}${d.question_for_leaver ? ` Question: ${d.question_for_leaver}` : ""}`, "  Your answer:", ""); } }
    if (part === "risks" && p.risks) { out.push("## Risks", ""); for (const k of p.risks.risks) out.push(`- [${k.severity}] **${k.title}** (${k.area}): ${k.why} Mitigation: ${k.mitigation} (${k.evidence.map((e) => e.ref).join(", ")})`); out.push(""); }
    if (part === "ask" && p.review) { out.push(audience === "leaver" ? "## Questions for you, before your last day" : "## Ask before they go", ""); p.review.exit_questions.forEach((q, i) => out.push(`${i + 1}. ${q.question}`, `   ${q.why_it_matters}`, audience === "leaver" ? "   Your answer:" : "", "")); }
    if (part === "week" && p.coach) { out.push("## First week", ""); for (const d of p.coach.days) out.push(`### Day ${d.day}: ${d.focus}`, ...d.read.map((x) => `- Read: ${x}`), ...d.do.map((x) => `- Do: ${x}`), ...d.ask.map((x) => `- Ask: ${x}`), ""); }
    if (part === "quiz" && p.coach) { out.push("## Self-check", "", audience === "newcomer" ? "Answer from memory, then check your answers in the app (First week tab)." : "", ""); p.coach.quiz.forEach((q, i) => out.push(`${i + 1}. ${q.question}`, ...(audience === "newcomer" ? [""] : [`   Answer: ${q.answer}`, ""]))); }
  }
  return out.join("\n");
}
function downloadMarkdown(audience = "all") {
  const blob = new Blob([packMarkdown(audience)], { type: "text/markdown" });
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: `handover-${state.repo.name}-${state.leaver}${audience === "all" ? "" : "-" + audience}.md` });
  a.click();
  URL.revokeObjectURL(a.href);
}
// PDF without a library: every tab rendered in order into a print-only container, then the browser's own print dialog.
const PRINT_TABS = { all: ["overview", "ownership", "decisions", "risks", "handover", "week", "ask"] };
function printPack(audience = "all") {
  const titles = { overview: "Overview", ownership: "Ownership", decisions: "Decisions", risks: "Risks", handover: "Handover", week: "First week", ask: "Ask before they go" };
  const spec = AUDIENCE[audience];
  const own = state.pack.ownership || {}, counts = own.counts || {}, when = new Date().toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" });
  $("print").innerHTML = `<h1>Handover Pack: ${esc(state.leaverName || state.leaver)} leaving ${esc(state.repo.full_name)}</h1>` +
    `<p class="cover">${when}. ${counts.read || counts.items || 0} ${state.pack.mode === "pr" ? "pull requests" : "commits"} read in depth${counts.items && counts.items > (counts.read || 0) ? ` of ${counts.items} scanned` : ""}; every claim cites a pull request, commit, ticket or file. Sections: ${PRINT_TABS[audience].map((id) => titles[id]).join(", ")}.</p>` +
    PRINT_TABS[audience].map((id) => `<section><h2>${titles[id]}</h2>${TABS[id]()}</section>`).join("");
  for (const d of $("print").querySelectorAll("details")) d.open = true;  // nothing folded on paper
  document.body.classList.add("printing");
  window.print();
  document.body.classList.remove("printing");
  $("print").innerHTML = "";
}
$("download-box").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-format]");
  if (!b) return;
  closeMenus();
  if (b.dataset.format === "pdf") printPack(); else downloadMarkdown();
});
function closeMenus() { for (const d of document.querySelectorAll("details.download")) d.removeAttribute("open"); }
// Menus close like everywhere else on the web: a click anywhere outside, or Escape.
document.addEventListener("click", (e) => { for (const d of document.querySelectorAll("details.download[open]")) if (!d.contains(e.target)) d.removeAttribute("open"); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") { closeMenus(); showExamples(false); } });
const setDownloadReady = (ready) => { $("download-box").classList.toggle("ready", ready); document.body.classList.toggle("has-pack", ready); };
// Share: the only way a link leaves the server is by email, to one person, in one role. Nothing is shown on screen.
const setShareReady = (ready) => { $("share-box").classList.toggle("ready", ready); };
$("roles").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-role]");
  if (!b) return;
  state.shareRole = b.dataset.role;
  for (const x of $("roles").querySelectorAll("button")) x.classList.toggle("on", x === b);
  shareLabel();
});
function shareLabel() {
  const email = $("share-email").value.trim(), name = ($("roles").querySelector("button.on b") || {}).textContent || "";
  $("me-field").hidden = state.meKnown || state.shareRole === "lead";
  $("share-send").textContent = email ? `Send to ${email}` : `Send: ${name}`;
}
const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const checkEmailField = (el) => { const v = el.value.trim(), bad = Boolean(v) && !EMAIL_RE.test(v); el.classList.toggle("bad", bad); el.nextElementSibling.hidden = !bad; return !bad; };
$("share-email").addEventListener("input", () => { checkEmailField($("share-email")); shareLabel(); });
$("me-email").addEventListener("input", () => checkEmailField($("me-email")));
$("share-box").addEventListener("toggle", () => { if ($("share-box").open) { shareLabel(); if (!state.mail) notice("warn", "Email is not configured on this service.", "Links can only be sent by email (SMTP_USER, SMTP_PASS)."); } });
$("share-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (state.sharing || !state.packId) return;
  const email = $("share-email").value.trim(), me = $("me-field").hidden ? "" : $("me-email").value.trim();
  if (!state.meKnown && state.shareRole !== "lead" && !me) { notice("warn", "Your own email first.", "Updates about this pack go there."); $("me-email").focus(); return; }
  if (!checkEmailField($("share-email")) || (me && !checkEmailField($("me-email")))) { notice("warn", "That does not look like an email address.", "Check the address and send again."); return; }
  state.sharing = true; $("share-send").disabled = true;
  try {
    const r = await fetch(`/api/pack/${state.packId}/share?key=${encodeURIComponent(state.packKey)}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role: state.shareRole, email, me }) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || `Server returned ${r.status}`);
    state.meKnown = true; $("share-email").value = ""; closeMenus();
    const hint = { leaver: "They get the questions and the decisions to confirm.", newcomer: "They get the handover, the first-week plan and the quiz.", director: "They get the whole pack and the same updates you get.",
      hr: data.queued ? "HR gets the replacement brief by email in about a minute." : "HR has the replacement brief by email.", lead: "Your link is in your inbox." }[state.shareRole];
    notice("done", `Sent to ${email}.`, hint);
  } catch (err) { notice("stop", "Not sent.", esc(err.message)); }
  finally { state.sharing = false; $("share-send").disabled = false; shareLabel(); }
});

// ------------------------------------------------------------ run
async function loadRepo() {
  const repo = $("repo").value.trim();
  if (!repo) return;
  setStatus("Loading repository", "live");
  $("load").disabled = true;
  try {
    const r = await fetch("/api/init", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ repo }) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail || `Server returned ${r.status}`);
    state.repo = data.repo;
    const sel = $("leaver");
    sel.innerHTML = data.contributors.map((c) => `<option value="${esc(c.login)}">${esc(c.login)} (${c.contributions} commits)</option>`).join("");
    sel.disabled = !data.contributors.length;
    $("run").disabled = !data.contributors.length;
    setStatus(data.contributors.length ? `${data.repo.full_name}, default branch ${data.repo.default_branch}` : "No contributors found on this repository", data.contributors.length ? "" : "bad");
  } catch (e) {
    const msg = e instanceof TypeError ? "Could not reach the server. Check the connection and try again." : e.message;
    setStatus("Could not load the repository", "bad");
    notice(/quota|calls an hour/i.test(msg) ? "warn" : "stop", "Could not load the repository.", esc(msg));
  } finally {
    $("load").disabled = false;
  }
}
function setStatus(text, cls) { const el = $("run-status"); el.textContent = text; el.className = "run-status " + (cls || ""); }

async function runHandover(e) {
  e.preventDefault();
  if (state.running) { state.abort.abort(); return; }
  state.running = true; state.abort = new AbortController(); state.started = Date.now(); state.pack = { errors: [], usage: [] }; toast(null); state.activity = null; state.packId = null; state.packKey = null; state.meKnown = false; setShareReady(false);
  document.title = "Handover Pack";
  if ("Notification" in window && Notification.permission === "default") Notification.requestPermission().catch(() => {}); state.log = []; state.githubCalls = 0; state.jiraCalls = 0; state.leaver = $("leaver").value;
  $("run").textContent = "Stop"; $("run").classList.add("secondary"); setDownloadReady(false);
  state.agents = {}; renderRail(); renderPanel();  // a fresh rail and a fresh reader: nothing from an earlier run or a stored pack stays on screen
  setStatus(`Running, about ${expectTotalMin()} min for ${Math.min(25, Number($("max_items").value) || 10)} changes`, "live");
  const body = { repo: $("repo").value.trim(), leaver: $("leaver").value, max_items: Math.min(25, Number($("max_items").value) || 10) };
  const timer = setInterval(renderRail, 1000);
  try {
    const r = await fetch("/api/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal: state.abort.signal });
    if (!r.ok || !r.body) throw new Error((await r.json().catch(() => ({}))).detail || `Server returned ${r.status}`);
    const reader = r.body.getReader(), decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buffer.indexOf("\n\n")) >= 0) {
        const frame = buffer.slice(0, idx); buffer = buffer.slice(idx + 2);
        if (frame.startsWith("data: ")) handle(JSON.parse(frame.slice(6)));
      }
    }
  } catch (err) {
    const running = agentNames((a) => a.status === "running"), finished = agentNames((a) => a.status === "done" || a.status === "partial");
    if (err.name === "AbortError") {  // Stop was pressed
      logLine("Stopped by you");
      setStatus("Stopped", "");
      runToast("stop", "The run was stopped.", `Whatever had arrived stays on the page.${finished.length ? ` ${names(finished)} finished.` : ""}`, true);
    } else {
    // The stream broke: server restarted, laptop slept, network blinked. Say so; keep whatever already arrived.
    logLine(`Connection to the server dropped: ${err.message}`);
    setStatus("Connection dropped", "bad");
    runToast("stop", "The connection to the server dropped" + (running.length ? ` while ${running.join(" and ")} ${running.length > 1 ? "were" : "was"} working.` : "."),
      `Nothing is saved on the server, so the rest of the pack is missing.${finished.length ? ` ${names(finished)} finished.` : ""}`, true);
    }
  } finally {
    clearInterval(timer);
    state.running = false;
    for (const a of Object.values(state.agents)) if (!a.on_demand && (a.status === "running" || a.status === "queued")) a.status = a.status === "running" ? "failed" : "queued";
    state.answers = { quiz: [], questions: {}, decisions: {}, hr: {} }; state.grade = null;
    $("run").textContent = "Run handover"; $("run").classList.remove("secondary");
    if (state.pack.handover) setDownloadReady(true);
    renderRail(); renderPanel();
  }
}

function handle(ev) {
  if (ev.type === "hello") {
    state.repo = ev.repo; state.model = ev.model; resetAgents(ev.agents);
    state.leaver = ev.leaver.login || ev.leaver; state.leaverName = ev.leaver.name || state.leaver;
    logLine(`Reading ${ev.repo.full_name} for ${state.leaverName}`);
  } else if (ev.type === "event") {
    const a = state.agents[ev.agent];
    if (a) applyAgentEvent(a, ev);
  } else if (ev.type === "update") {
    for (const [k, v] of Object.entries(ev.data)) {
      if (k === "errors" || k === "usage") state.pack[k] = (state.pack[k] || []).concat(v);
      else state.pack[k] = v;
    }
    if (ev.data.handover) setDownloadReady(true);
    renderPanel();
  } else if (ev.type === "end") {
    state.githubCalls = ev.github_calls; state.jiraCalls = ev.jira_calls || 0; state.tokens = ev.tokens;
    const failed = (ev.pack.errors || []).length;
    const finished = agentNames((a) => a.status === "done" || a.status === "partial");
    if (failed && !ev.pack.handover) {  // nothing or too little to read: say why, offer to run again
      const first = ev.pack.errors[0];
      runToast("stop", `${(state.agents[first.agent] || {}).name || first.agent} could not finish.`, `${esc(first.error)}${finished.length ? ` ${names(finished)} finished.` : ""}`, true);
    } else {
      const counts = (ev.pack.ownership || {}).counts || {}, read = counts.read ?? counts.items ?? 0, scanned = counts.items ?? 0;
      const failedNames = (ev.pack.errors || []).map((e) => (state.agents[e.agent] || {}).name || e.agent);
      const notes = ((ev.pack.review || {}).revision_notes || []).length, revised = (ev.pack.handover || {}).revised;
      const skipped = notes && !revised ? ` The reviewer's ${notes} note${notes > 1 ? "s" : ""} were not applied (the run was near the time limit); the flagged sentences are listed in Overview.` : "";
      runToast("done", `Handover for ${state.leaverName || state.leaver} is ready.`,
        `${fmtClock()}, ${read}${scanned > read ? ` of ${scanned}` : ""} ${ev.pack.mode === "pr" ? "pull requests" : "commits"} read in depth.${failedNames.length ? ` ${names(failedNames)} did not finish.` : ""}${skipped}${ev.saved ? " Saved for 60 days; share it from the Share button." : ""}`);
      announceDone(`Handover for ${state.leaverName || state.leaver} is ready (${fmtClock()}).`);
      if (ev.saved) { state.packId = ev.saved.id; state.packKey = ev.saved.key; state.meKnown = false; setShareReady(true); }
      if (window.innerWidth <= 980) $("tabs").scrollIntoView({ behavior: "smooth", block: "start" });
    }
    logLine(`Finished in ${clock()}: ${ev.tokens.calls} LLM calls, ${fmtTokens(ev.tokens.prompt + ev.tokens.completion)} tokens, ${ev.github_calls} GitHub calls${ev.jira_calls ? `, ${ev.jira_calls} Jira calls` : ""}`);
    setStatus(failed ? `Finished with ${failed} agent failure${failed > 1 ? "s" : ""}` : `Finished in ${clock()}`, failed ? "bad" : "");
  } else if (ev.type === "error") {
    logLine(`Stopped: ${ev.error}`);
    setStatus(ev.timeout ? `Stopped at ${Math.round(ev.seconds)} s` : "Stopped", "bad");  // the notice carries the detail
    const finished = agentNames((a) => a.status === "done" || a.status === "partial"), missing = agentNames((a) => a.status === "queued");
    if (ev.limit) {
      runToast("warn", "Not right now.", esc(ev.error), "example");
    } else if (!ev.timeout) {
      runToast("stop", "The run stopped.", `${esc(ev.error)}${finished.length ? ` ${names(finished)} finished.` : ""}`, true);
    } else {
      const running = Object.values(state.agents).filter((a) => a.status === "running").map((a) => `<b>${esc(a.name)}</b>${(a.events.at(-1) || {}).msg ? ` (${esc(a.events.at(-1).msg)})` : ""}`);
      runToast("warn", `Stopped at ${Math.round(ev.seconds)} seconds, the limit for one request.`,
        `${running.length ? `${running.join(" and ")} ${running.length > 1 ? "were" : "was"} still working;` : ""} ${finished.length ? `${names(finished)} finished.` : "no agent finished."} Fewer changes finish faster.`, "fewer");
    }
  }
  renderRail();
}

function applyAgentEvent(a, ev) {
  const kind = ev.kind;
  if (kind === "start") { a.revision = Boolean(a.started); a.started = Date.now(); a.status = "running"; if (!a.revision) a.events = []; a.summary = ""; a.ms = null; a.open = true; logLine(`${a.name} started${a.revision ? " (revision)" : ""}`); return; }
  if (kind === "done") { a.status = a.events.some((e) => e.kind === "warn") ? "partial" : "done"; a.ms = ev.ms; a.summary = ev.summary || ""; a.open = false; logLine(`${a.name} done: ${a.summary}`); return; }
  if (kind === "failed") { a.status = "failed"; a.ms = ev.ms; a.summary = ev.error; a.open = true; logLine(`${a.name} failed: ${ev.error}`); return; }
  a.events.push({ kind, type: kind, msg: ev.msg || ev.error || "" });
  if (kind === "fetch" || kind === "validate" || kind === "warn") logLine(`${a.name}: ${ev.msg}`);
}

// ------------------------------------------------------------ boot
$("load").addEventListener("click", loadRepo);
$("run-form").addEventListener("submit", runHandover);
$("repo").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); loadRepo(); } });
$("max_items").addEventListener("change", () => { const max = Number($("max_items").max) || 25; if (Number($("max_items").value) > max) $("max_items").value = max; });
// Examples are suggestions under the repository field: they appear when the empty field gets focus, like a search field's suggestions.
$("examples").innerHTML = Object.entries(PRESETS).map(([group, list]) => `<h4>${esc(group)}</h4>${list.map((p) =>
  `<button type="button" data-repo="${esc(p.repo)}" data-leaver="${esc(p.leaver)}"><span class="name"><b>${esc(p.repo)}</b><span>${esc(p.about)}</span></span><small>${esc(p.who)} is leaving</small></button>`).join("")}`).join("");
const showExamples = (on) => { $("examples").hidden = !on; };
$("repo").addEventListener("focus", () => { if (!$("repo").value.trim()) showExamples(true); });
$("repo").addEventListener("input", () => showExamples(!$("repo").value.trim()));
$("repo").addEventListener("keydown", (e) => { if (e.key === "Escape") showExamples(false); });
document.addEventListener("click", (e) => { if (!e.target.closest(".field")) showExamples(false); });
$("examples").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-repo]");
  if (!b) return;
  showExamples(false);
  $("repo").value = b.dataset.repo;
  await loadRepo();
  $("leaver").value = b.dataset.leaver;
});
const params = new URLSearchParams(location.search);
if (params.get("pack") && params.get("key")) { state.packId = params.get("pack"); state.packKey = params.get("key"); document.body.className = "role-loading"; loadPack(); }
function applyIntro(h) {
  state.demo = h.demo || "";
  if (h.max_items) { $("max_items").max = h.max_items; }
  if (h.store === false) $("kept").textContent = "Public repositories only. Nothing is stored on this service; the run lives in this tab.";
}
try { applyIntro(JSON.parse(document.body.dataset.intro || "{}")); } catch (e) { fetch("/api/intro").then((r) => r.json()).then(applyIntro).catch(() => {}); }

fetch("/api/health").then((r) => r.json()).then((h) => {
  if (!state.packId) state.model = h.model;  // a stored pack reports the model that made it
  state.mail = Boolean(h.mail);
  if (!h.llm) notice("stop", "This service has no model gateway configured.", "Runs cannot start. Tell the person running the service.");
  else if (h.github && !h.github.ok) notice("stop", "This service cannot reach GitHub.", `${esc(h.github.error || "")} Runs cannot start until that is fixed.`);
  else if (h.jira && h.jira.configured && !h.jira.ok) notice("warn", "Jira is configured but not answering.", "Runs still work; Jira tickets will be missing until the credentials are fixed.");
  renderRail();
}).catch(() => {});
renderRail();
