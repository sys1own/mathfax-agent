"use strict";
/* Renderers of the review card and the five evidence tabs. Model text and ledger text only ever reach the page
   as text nodes; the one HTML sink is the Markdown renderer, which escapes raw HTML, images and links. */
(function () {
  const F = window.MathfaxFormat;
  const $ = (id) => document.getElementById(id);

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  const fill = (node, children) => node.replaceChildren(...children);
  const items = (node, rows, build, emptyText) =>
    fill(node, rows.length ? rows.map(build) : emptyText ? [el("li", "muted", emptyText)] : []);
  function tableRows(body, rows, emptyText, columns) {
    if (!rows.length) {
      const cell = el("td", "muted", emptyText);
      cell.colSpan = columns;
      const tr = el("tr");
      tr.append(cell);
      fill(body, [tr]);
      return;
    }
    fill(body, rows.map((cells) => {
      const tr = el("tr");
      tr.append(...cells.map((c) => el("td", null, c)));
      return tr;
    }));
  }
  const pair = (dl, label, value) => { dl.append(el("dt", null, label), el("dd", null, value)); };

  /* ---------------------------------------------------------------- markdown and math */
  const escapeHtml = (s) => String(s).replace(/[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  let renderer = null;
  function markdownRenderer() {
    if (renderer) return renderer;
    renderer = new window.marked.Renderer();
    const textOf = (token, fallback) => (typeof token === "object" && token !== null
      ? token.text || token.href || "" : fallback || token || "");
    renderer.html = (html) => escapeHtml(textOf(html));
    renderer.image = (token, _title, text) => escapeHtml(textOf(token, text));
    renderer.link = (token, _title, text) => escapeHtml(textOf(token, text));
    return renderer;
  }
  // \( \), \[ \] and $$ $$ outside code; a single $ stays a dollar sign because the reports quote USD.
  function renderMarkdown(target, source) {
    const math = [];
    // placeholders carry a fresh random tag, so that no text in a report can stand in for a formula
    const mark = `\u27E6${Math.random().toString(36).slice(2, 10)}:`;
    const parts = String(source || "").replace(/<!--[\s\S]*?-->/g, "").split(/(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`)/);
    const protectedText = parts.map((part, i) => (i % 2 ? part
      : part.replace(/\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)/g, (_m, a, b, c) => {
        math.push({ tex: a ?? b ?? c, display: c === undefined });
        return `${mark}${math.length - 1}\u27E7`;
      }))).join("");
    target.innerHTML = window.marked.parse(protectedText,
      { renderer: markdownRenderer(), mangle: false, headerIds: false });
    if (!math.length) return;
    const walker = document.createTreeWalker(target, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) if (walker.currentNode.nodeValue.includes(mark)) nodes.push(walker.currentNode);
    for (const node of nodes) {
      node.replaceWith(...node.nodeValue.split(new RegExp(`${mark}(\\d+)\u27E7`)).map((piece, i) => {
        if (i % 2 === 0) return document.createTextNode(piece);
        const item = math[Number(piece)];
        return tex(item.tex, item.display);
      }));
    }
  }
  function tex(source, display) {
    const span = el("span");
    window.katex.render(source, span, { displayMode: Boolean(display), throwOnError: false, strict: "ignore", trust: false });
    return span;
  }
  function renderConstraints(target, constraints) {
    fill(target, (constraints || []).map((c) => {
      const row = el("div", "math-item");
      row.title = c.expr;
      row.append(el("small", null, c.id), c.tex ? tex(c.tex, false) : el("code", null, c.expr));
      return row;
    }));
  }

  /* ---------------------------------------------------------------- the formal spec review card */
  const STAGES = [
    ["A_HAZARD_LINT", "Hazard linter and Lean elaboration"],
    ["B_VACUITY", "Vacuity probe"],
    ["C_TRIVIAL_CANARY", "Trivial canary"],
    ["D_SANITY_PROBE", "Ground sanity cases"],
    ["E_SIGNOFF", "Your sign-off"],
  ];
  function renderReview(card) {
    const passed = Boolean(card.passed);
    const status = $("review-status");
    status.textContent = passed ? (card.spec_digest ? "AWAITING APPROVAL" : "REVIEWED") : "REJECTED";
    status.className = "verdict-pill verdict-warn";
    $("review-note").textContent = card.formalised
      ? `${card.problem_class} \u00B7 ${card.task_mode} \u00B7 engines ${card.routed_engines.join(", ")} \u00B7 spent ${F.formatUsd(card.spent_usd)}. `
        + (passed ? "Nothing has been searched. Read the Lean statement: it is what will be proved or refuted."
          : "The gate rejected this statement, so it cannot be approved. Edit the request and plan again.")
      : card.message;
    $("review-claim").hidden = !card.claim;
    $("review-claim").textContent = card.claim
      ? `${card.claim}${card.claim_note ? ` \u2014 ${card.claim_note}` : ""}` : "";
    $("review-lean").textContent = card.lean_source || "";
    const goals = $("review-goals");
    fill(goals, []);
    for (const [label, value] of [["primal goal", card.primal_goal], ["dual goal", card.dual_goal],
      ["parametric goal", card.parametric_goal]]) {
      if (value) pair(goals, label, value);
    }
    renderConstraints($("review-math"), card.constraints);
    const findings = card.findings || [];
    items($("review-stages"), STAGES, ([stage, label]) => {
      const own = findings.filter((f) => f.stage === stage);
      const failed = own.some((f) => f.severity === "REJECT");
      const state = stage === "E_SIGNOFF" ? [own.length ? "REVISED" : "PENDING", "info"]
        : failed ? ["REJECT", "fail"] : own.length ? ["NOTED", "info"] : ["PASS", "ok"];
      const li = el("li");
      const detail = own.map((f) => `${f.code}: ${f.detail}`).join(" | ");
      li.append(el("span", `stage-mark ${state[1]}`, state[0]), el("span", null, detail ? `${label}. ${detail}` : label));
      return li;
    });
    items($("review-cases"), card.sanity_cases || [], (c) => {
      const seen = (card.sanity_transcript || []).filter((line) => line.startsWith(`${c.case_id}:`))
        .map((line) => line.slice(c.case_id.length + 2));
      return el("li", null, `${c.case_id} ${JSON.stringify(c.assignment)} \u2192 ${seen.join(", ") || "not evaluated"}`);
    }, "no cases");
    items($("review-ledger"), card.assumptions_ledger || [], (a) => el("li", null,
      `${a.hazard_class || "ASSUMPTION"}: "${a.source_phrase}" read as ${a.formal_interpretation}`),
    "no interpretive assumptions were recorded");
    fill($("review-chips"), (card.clarifications || []).map((q) => el("span", "chip",
      q.options && q.options.length ? `${q.question} (${q.options.join(" / ")})` : q.question)));
    $("approve-btn").disabled = !card.spec_digest;
    $("review-digest").textContent = card.spec_digest ? `spec_digest ${card.spec_digest.slice(0, 16)}\u2026` : "";
  }

  /* ---------------------------------------------------------------- tab 1: math dossier */
  function tierBadge(tier) {
    const short = tier === "TIER_1_LEAN_KERNEL" ? "tier1" : tier === "TIER_2_INDEPENDENT_PROOF_CHECKER" ? "tier2" : "";
    return el("span", `tcb-badge ${short}`, tier);
  }
  let proofs = [];
  function showProof() {
    const chosen = proofs[Number($("proof-select").value)] || null;
    $("proof-code").textContent = chosen ? chosen.text : "No certificate has been admitted.";
  }
  function renderDossier(d, running) {
    // while a run is going, the file on disk is the previous checkpoint: it is not shown as current
    const show = d.present && !running && !d.tampered;
    $("dossier-empty").classList.toggle("tamper-wall", Boolean(d.tampered));
    $("dossier-empty").hidden = show;
    $("dossier-content").hidden = !show;
    $("dossier-empty").textContent = d.tampered
      ? "TAMPERED \u00B7 INTEGRITY HALT. Nothing from this workspace is shown."
      : running ? "Running. The dossier is sealed when this segment stops."
        : "Select or start a project to see its sealed dossier.";
    if (!show) return;
    const banner = $("seal-banner");
    banner.classList.toggle("bad", !d.seal_ok);
    banner.classList.toggle("unlocked", d.seal_ok && !d.locked);
    banner.textContent = d.seal_ok
      ? `[SEALED \u00B7 BLAKE3 0x16] ${d.seal}${d.locked ? "" : " \u00B7 no INIT_LOCK: nothing has been searched"}`
      : "[SEAL BROKEN] MATH_DOSSIER.md does not match its BLAKE3 seal. Do not rely on it.";
    fill($("cert-grid"), d.certificates.map((c) => {
      const box = el("div", "cert-card");
      box.append(el("h3", null, `${c.kind} (${c.tag})`), tierBadge(c.tier));
      box.append(el("p", "mono", c.cert_id));
      box.append(el("p", null, `checker: ${c.checker}`));
      if (c.axioms !== null) {
        box.append(el("p", "mono", `#print axioms: ${c.axioms.length ? c.axioms.join(", ") : "none"}`));
        box.append(el("p", "mono", `kernels: ${c.kernels.join(", ") || "none"}`));
      } else {
        box.append(el("p", "mono", "no Lean kernel replay for this certificate"));
      }
      return box;
    }));
    renderConstraints($("dossier-math"), d.constraints);
    renderMarkdown($("dossier-md"), d.markdown);
    proofs = [];
    for (const c of d.certificates) {
      if (c.witness) proofs.push({ label: `${c.kind}: witness`, text: JSON.stringify(c.witness, null, 2) });
      if (c.lean_source) proofs.push({ label: `${c.kind}: Lean source`, text: c.lean_source });
      else if (c.statement) proofs.push({ label: `${c.kind}: statement`, text: c.statement });
    }
    fill($("proof-select"), proofs.map((p, i) => {
      const option = el("option", null, p.label);
      option.value = String(i);
      return option;
    }));
    const lean = proofs.findIndex((p) => p.label.endsWith("Lean source"));
    if (lean >= 0) $("proof-select").value = String(lean);
    showProof();
  }

  /* ---------------------------------------------------------------- tab 2: exploration spec */
  function renderSpec(s) {
    if (s.present) renderMarkdown($("spec-md"), s.markdown);
    else fill($("spec-md"), [el("p", "empty", "No exploration spec yet. Generating one costs nothing without commentary.")]);
    $("spec-cost").textContent = s.spent_usd !== undefined
      ? `${F.formatUsd(s.spent_usd)}${s.note ? ` \u00B7 ${s.note}` : ""}` : "";
  }

  /* ---------------------------------------------------------------- tab 3: primal-dual and lemmas */
  const WITNESS_WORDS = {
    integer_point: "Certified integer witness",
    rational_point: "Certified exact rational witness",
    root_enclosure: "Certified root enclosure",
    infinite_family: "Certified infinite family",
    finite_model: "Certified finite model",
    construction: "Certified construction",
  };
  function describePredicate(text) {
    let p;
    try { p = JSON.parse(text); } catch (_) { return text; }
    if (!p || p.kind !== "model_exists") return text;
    if (p.order !== null && p.order !== undefined) return `a model of order ${p.order} exists`;
    return WITNESS_WORDS[p.witness_kind] || "Certified witness";
  }
  function renderFrontier(f) {
    tableRows($("node-rows"), f.nodes.map((n) => [n.label || n.node_id, n.track, n.paradigm, n.status,
      F.formatCount(n.visits), F.formatMetric(n.q_value), n.certified_finite_n ? String(n.certified_finite_n) : "\u2014"]),
    "no search has run", 7);
    items($("lemma-list"), f.lemmas, (l) => {
      const li = el("li");
      li.append(tierBadge(l.tier), document.createTextNode(` ${l.signature}`));
      return li;
    }, "no verified lemma yet");
    items($("refuted-list"), [...f.refuted, ...f.cuts.flatMap((c) => c.pruned.map((id) => `retracted branch ${id} (${c.cut_id})`))],
      (r) => el("li", null, r), "nothing has been refuted or retracted");
    fill($("cut-list"), f.cuts.length ? f.cuts.map((c) => {
      const counter = /COUNTERMODEL|PRIMAL_TO_DUAL/.test(`${c.direction} ${c.cut_id}`);
      const card = el("div", `cut-card${counter ? " countermodel" : ""}`);
      card.append(el("strong", null, `${counter ? "CountermodelCut" : "ObstructionCut"} \u00B7 ${c.direction}`));
      card.append(el("p", null, `space compression ${F.formatFactor(c.compression)} \u00B7 retracted ${c.pruned.length} \u00B7 ${c.tier}`));
      card.append(el("p", null, c.lean_statement || describePredicate(c.predicate)));
      return card;
    }) : [el("p", "muted", "no cut has been issued")]);
    tableRows($("billing-rows"), f.billing.map((b) => [b.cycle, b.calls, F.formatCount(b.prompt_tokens),
      F.formatCount(b.cached_tokens), F.formatCount(b.completion_tokens), F.formatUsd(b.usd)]),
    "no model call has been billed", 6);
    $("billing-head").textContent = f.ledger
      ? `${f.ledger.rows} ledger rows \u00B7 head ${f.ledger.head.slice(0, 16)}\u2026 \u00B7 settled ${F.formatUsd(f.ledger.settled_usd)} \u00B7 cache ${F.formatPercent(f.ledger.cache_hit_ratio)}`
      : "";
    $("progress-log").textContent = f.progress_log || "No cycle has been logged.";
  }

  /* ---------------------------------------------------------------- tab 4: probe */
  function renderProbe(result) {
    $("probe-result").hidden = !result;
    if (!result) return;
    $("probe-summary").textContent = result.error || `${result.summary} \u00B7 ${F.formatUsd(result.spent_usd)}`;
    const rows = result.rows || [];
    $("probe-table").hidden = !rows.length;
    tableRows($("probe-rows"), rows.map((r) => [r.constraint, r.expr, F.formatExact(r.lhs), F.formatExact(r.rhs),
      F.formatExact(r.residual), r.holds ? "yes" : "NO"]), "", 6);
  }

  /* ---------------------------------------------------------------- tab 5: audit */
  const AUDIT_TEXT = {
    VERIFIED: "mathfax audit passed: seals, ledger chain and a replay of every certificate.",
    SEALS_OK: "Seals and ledger chain check out. Certificates were not replayed.",
    TAMPERED: "FATAL_INTEGRITY_HALT: the project does not match what was sealed.",
    NOT_SEALED: "Nothing to audit yet.",
  };
  function renderAudit(report) {
    const banner = $("audit-banner");
    if (!report) {
      banner.dataset.state = "pending";
      banner.textContent = "Not audited yet.";
      fill($("audit-checks"), []);
      return;
    }
    banner.dataset.state = report.status === "TAMPERED" ? "bad" : report.status === "NOT_SEALED" ? "pending" : "ok";
    const unlocked = report.locked === false ? " No INIT_LOCK: nothing has been searched." : "";
    banner.textContent = `${AUDIT_TEXT[report.status]}${unlocked}${report.detail ? ` ${report.detail}` : ""}`;
    items($("audit-checks"), report.checks || [], (c) => el("li", null, c));
  }

  $("proof-select").addEventListener("change", showProof);

  window.MathfaxInspector = {
    el, renderReview, renderDossier, renderSpec, renderFrontier, renderProbe, renderAudit, renderMarkdown,
  };
})();
