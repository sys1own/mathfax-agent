"use strict";
/* Workspace state and actions. Every fact shown here comes from the API; the page computes no verdict. */
(function () {
  const F = window.MathfaxFormat;
  const UI = window.MathfaxInspector;
  const el = UI.el;
  const $ = (id) => document.getElementById(id);
  const AWAITING = "PAUSED_AWAITING_SPEC_APPROVAL";
  const GROUPS = {
    MODEL_CERTIFIED: ["MODEL CERTIFIED", "verdict-model"],
    INFEASIBILITY_PROOF: ["INFEASIBILITY PROOF", "verdict-proof"],
    OPEN_BOUNDARY: ["OPEN BOUNDARY", "verdict-warn"],
    CHECKPOINTED: ["CHECKPOINTED", "verdict-warn"],
    AWAITING_APPROVAL: ["AWAITING APPROVAL", "verdict-warn"],
    REFUSED: ["REFUSED", "verdict-warn"],
    STALLED: ["STALLED", "verdict-stall"],
    HALT: ["HALTED", "verdict-halt"],
    FAILED: ["FAILED", "verdict-stall"],
    TAMPERED: ["TAMPERED", "verdict-halt"],
    RUNNING: ["RUNNING", "verdict-run"],
    DRAFT: ["DRAFT", ""],
  };
  const COMPOSER_IDS = ["directive", "task-mode", "paradigm-hint", "carrier-hint", "recon-max", "budget"];

  const state = {
    projects: [], selected: null, view: null, parentId: null, tag: "Auto", plan: null, caps: null,
    source: null, streamRun: null, seen: new Set(), visited: new Set(), mode: null, runStarted: null,
    lastStepAt: null, trashed: [], confirmCap: null, busy: false, tab: "dossier", audited: new Map(),
    revision: 0, planned: null, planning: null, starting: false, specBusy: false, phase: "", since: null, local: 0,
  };

  /* ---------------------------------------------------------------- API */
  async function api(path, options = {}) {
    const init = { method: options.method || "GET", headers: {} };
    if (options.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(options.body);
    }
    const response = await fetch(path, init);
    const data = (response.headers.get("content-type") || "").includes("json") ? await response.json() : null;
    if (!response.ok) {
      const error = new Error((data && data.detail) || `request failed (${response.status})`);
      error.code = (data && data.error) || String(response.status);
      error.data = data;
      throw error;
    }
    return data;
  }
  const projectUrl = (suffix = "", id = state.selected) => `/api/v1/projects/${encodeURIComponent(id)}${suffix}`;

  /* ---------------------------------------------------------------- composer */
  function message(text, kind) {
    const node = $("composer-msg");
    node.hidden = !text;
    node.textContent = text || "";
    node.classList.toggle("info", kind === "info");
  }
  function composerPayload() {
    const depth = $("recon-max").value.trim();
    const budget = $("budget").value.trim();
    const payload = {
      directive: $("directive").value.trim(),
      fields: {
        task_mode: $("task-mode").value, paradigm_hint: $("paradigm-hint").value,
        carrier_hint: $("carrier-hint").value, recon_max_n: depth ? Number(depth) : 0,
        budget_usd: budget === "" ? null : Number(budget),
      },
    };
    if (state.parentId) payload.parent_id = state.parentId;
    return payload;
  }
  function validComposer() {
    const p = composerPayload();
    if (!p.directive) return message("Enter a problem statement or a formal specification."), null;
    const budget = p.fields.budget_usd;
    if (budget === null || !Number.isFinite(budget) || budget < 0) return message("Budget Cap must be zero or more."), null;
    const n = p.fields.recon_max_n;
    if (n !== 0 && !(Number.isInteger(n) && n >= 2 && n <= 11)) return message("Recon Max n is from 2 to 11."), null;
    message("");
    return p;
  }
  function countDirective() {
    $("directive-count").textContent = `${$("directive").value.length} / 8000`;
  }
  function setCollapsed(collapsed) {
    $("composer-body").hidden = collapsed;
    $("composer-toggle").textContent = collapsed ? "Expand" : "Collapse";
    $("composer-toggle").setAttribute("aria-expanded", String(!collapsed));
  }
  function setParent(id) {
    state.parentId = id;
    $("parent-pill").hidden = !id;
    $("parent-id").textContent = id ? `@project:${id}` : "";
  }
  function fillComposer(request) {
    const fields = (request && request.fields) || {};
    $("directive").value = (request && request.directive) || "";
    $("task-mode").value = fields.task_mode || "";
    $("top-mode").value = fields.task_mode || "";
    $("paradigm-hint").value = fields.paradigm_hint || "";
    $("carrier-hint").value = fields.carrier_hint || "";
    $("recon-max").value = fields.recon_max_n ? String(fields.recon_max_n) : "";
    if (fields.budget_usd !== undefined) $("budget").value = String(fields.budget_usd);
    countDirective();
  }
  function invalidatePlan(projectId) {
    api(`/api/v1/plan/${encodeURIComponent(projectId)}/invalidate`, { method: "POST" })
      .catch((e) => message(e.message));
  }
  // Any edit makes the reviewed digest unapprovable, here and on the server. The revision also catches an edit
  // made while a plan is still in flight.
  function composerEdited() {
    state.revision += 1;
    countDirective();
    message("");
    const plan = state.plan;
    if (!plan || !plan.spec_digest) return;
    plan.spec_digest = null;
    plan.assumptions_digest = null;
    $("approve-btn").disabled = true;
    $("review-status").textContent = "INVALIDATED";
    $("review-digest").textContent = "the composer changed: plan again";
    invalidatePlan(plan.project_id);
  }

  function showPlan(card) {
    const planned = state.planned;
    const stale = Boolean(card && card.spec_digest && planned && card.project_id === planned.id
      && state.revision !== planned.revision);
    state.plan = stale ? { ...card, spec_digest: null, assumptions_digest: null } : card;
    $("review-card").hidden = !card;
    if (!card) return;
    UI.renderReview(state.plan);
    if (stale) {
      $("review-status").textContent = "INVALIDATED";
      $("review-digest").textContent = "the composer changed while planning: plan again";
      invalidatePlan(card.project_id);
    }
  }

  const shortTitle = (text) => (text.length > 70 ? `${text.slice(0, 69)}\u2026` : text).replace(/\s+/g, " ");

  // While a plan is in flight the server lists its project as working: follow its log and spend.
  function followPlan(token) {
    const poll = async () => {
      if (state.planning !== token) return;
      await loadProjects();
      const project = state.projects.find((p) => p.running && !token.known.has(p.project_id));
      if (project) {
        const log = await api(projectUrl("/log", project.project_id));
        if (state.planning !== token) return;
        log.forEach(addLog);
        if (project.settled_usd !== null && project.settled_usd !== undefined) {
          $("hud-spend").textContent = F.formatUsd(project.settled_usd);
        }
      } else if (Date.now() - token.beat >= 7000) {
        token.beat = Date.now();
        announce("PLANNER", `still formalising (${F.formatClock((token.beat - token.since) / 1000)} elapsed)\u2026`);
      }
    };
    return setInterval(() => poll().catch(() => {}), 1500);
  }

  async function submit(kind) {
    const payload = validComposer();
    if (!payload || state.busy) return;
    state.busy = true;
    $("run-btn").disabled = $("plan-btn").disabled = true;
    showPlan(null);
    const revision = state.revision;
    const planning = kind === "plan";
    // shown at once, before the server answers; its own entries replace these
    if (!(state.view && state.view.running)) resetDeck();
    const title = shortTitle(payload.directive);
    announce(planning ? "PLANNER" : "INIT", planning
      ? `Planning with Flash: formalising "${title}" (nothing is searched)\u2026`
      : `Starting verification for "${title}" (Cap: ${F.formatUsd(payload.fields.budget_usd, { kind: "cap" })})\u2026`);
    state.starting = !planning;
    let timer = null;
    if (planning) {
      state.planning = { known: new Set(state.projects.map((p) => p.project_id)), since: Date.now(), beat: Date.now() };
      timer = followPlan(state.planning);
    }
    refreshProcessing();
    message(planning ? "Formalising and checking; nothing is searched\u2026" : "Starting\u2026", "info");
    try {
      const result = await api(planning ? "/api/v1/plan" : "/api/v1/runs", { method: "POST", body: payload });
      state.planning = null;
      if (result.refused) {
        const text = `PREFLIGHT_REFUSED (exit ${result.exit_code}, ${F.formatUsd(result.spent_usd)}): ${result.detail}`;
        announce("PREFLIGHT", text);
        message(text);
        return;
      }
      message("");
      if (planning) state.planned = { id: result.project_id, revision };
      await loadProjects();
      await openProject(result.project_id, { keepComposer: true });
    } catch (error) {
      state.planning = null;
      announce(planning ? "PLANNER" : "INIT", `${error.code}: ${error.message}`);
      message(`${error.code}: ${error.message}`);
      await loadProjects();
    } finally {
      if (timer !== null) clearInterval(timer);
      state.planning = null;
      state.starting = false;
      state.busy = false;
      $("run-btn").disabled = $("plan-btn").disabled = false;
      refreshProcessing();
    }
  }
  async function approve() {
    const plan = state.plan;
    const payload = validComposer();
    if (!plan || !plan.spec_digest || !payload) return;
    $("approve-btn").disabled = true;
    announce("INIT", "Approved; starting the search on the reviewed statement\u2026");
    state.starting = true;
    refreshProcessing();
    try {
      await api("/api/v1/runs", {
        method: "POST",
        body: {
          ...payload, project_id: plan.project_id,
          spec_digest: plan.spec_digest, assumptions_digest: plan.assumptions_digest,
        },
      });
      showPlan(null);
      await loadProjects();
      await openProject(plan.project_id, { keepComposer: true });
    } catch (error) {
      announce("INIT", `${error.code}: ${error.message}`);
      message(`${error.code}: ${error.message}`);
      $("approve-btn").disabled = false;
    } finally {
      state.starting = false;
      refreshProcessing();
    }
  }
  async function cancelPlan() {
    const plan = state.plan;
    if (!plan) return;
    showPlan(null);
    try {
      await trashProject(plan.project_id);
      message("Plan cancelled. The draft project is in the trash.", "info");
      setCollapsed(false);
    } catch (error) {
      message(`${error.code}: ${error.message}`);
    }
  }

  /* ---------------------------------------------------------------- projects rail */
  async function loadProjects() {
    state.projects = await api("/api/v1/projects");
    renderProjects();
  }
  function pill(group) {
    const [label, tone] = GROUPS[group] || [group, ""];
    return el("span", `verdict-pill ${tone}`, label);
  }
  function renderProjects() {
    const query = $("project-search").value.trim().toLowerCase();
    const filter = $("verdict-filter").value;
    const shown = state.projects.filter((p) => (!filter || p.group === filter)
      && (!query || `${p.name} ${p.project_id}`.toLowerCase().includes(query)));
    $("projects-list").replaceChildren(...(shown.length ? shown.map((p) => {
      const card = el("li", `project-card${p.project_id === state.selected ? " active" : ""}`);
      card.dataset.id = p.project_id;
      const open = el("button", "project-open");
      open.type = "button";
      const meta = el("div", "project-meta");
      meta.append(pill(p.integrity === "TAMPERED" ? "TAMPERED" : p.group), el("span", "mono", `@project:${p.project_id}`),
        el("span", "mono", `c${p.cycles ?? "\u2014"} \u00B7 ${F.formatUsd(p.settled_usd)}`));
      open.append(el("span", "project-name", p.name), meta);
      open.addEventListener("click", () => useProject(p.project_id));
      const trash = el("button", "project-trash", "\u00D7");
      trash.type = "button";
      trash.title = "Move to trash";
      trash.setAttribute("aria-label", `Move ${p.name} to trash`);
      trash.addEventListener("click", () => trashProject(p.project_id).catch((e) => message(e.message)));
      card.append(open, trash);
      return card;
    }) : [el("li", "muted", state.projects.length ? "Nothing matches." : "No projects yet.")]));
  }
  async function trashProject(id) {
    await api(projectUrl("", id), { method: "DELETE" });
    state.trashed.push(id);
    $("undo-trash").hidden = false;
    if (state.selected === id) newProject();
    await loadProjects();
  }
  async function undoTrash() {
    const id = state.trashed.pop();
    if (!id) return;
    await api(projectUrl("/restore", id), { method: "POST" });
    $("undo-trash").hidden = !state.trashed.length;
    await loadProjects();
    await openProject(id);
  }
  // The link mode decides what choosing a project means.
  async function useProject(id) {
    try {
      if (state.tag === "Ask") {
        const summary = await api(projectUrl("/summary", id));
        output(`@project:${id} (ledger summary, ${summary.tokens_used} tokens)\n${summary.lines.join("\n")}`);
        return;
      }
      if (state.tag === "Iterate") {
        const view = await api(projectUrl("", id));
        newProject();
        fillComposer(view.request);
        setParent(id);
        return;
      }
      await openProject(id);
      if (state.tag === "Resume") {
        if (state.view.resumable) await resume();
        else output(`@project:${id} has nothing to resume (${state.view.status}).`);
      }
    } catch (error) {
      output(`${error.code}: ${error.message}`);
    }
  }

  function newProject() {
    closeStream();
    state.selected = null;
    state.view = null;
    history.replaceState(null, "", location.pathname);
    showPlan(null);
    setParent(null);
    setCollapsed(false);
    for (const id of ["directive", "task-mode", "top-mode", "paradigm-hint", "carrier-hint", "recon-max"]) {
      $(id).value = "";
    }
    $("budget").value = String(Math.min(0.5, state.caps ? state.caps.max_run_usd : 0.5));
    state.revision += 1;
    state.planned = null;
    countDirective();
    message("");
    resetDeck();
    renderView();
    clearEvidence();
    renderProjects();
  }

  async function openProject(id, options = {}) {
    const switching = state.selected !== id;
    state.selected = id;
    history.replaceState(null, "", `#${id}`);
    if (switching) {
      closeStream();
      resetDeck();
      clearEvidence();
      showPlan(null);
    }
    const view = await api(projectUrl("", id));
    if (state.selected !== id) return;
    state.view = view;
    if (view.integrity === "TAMPERED") {  // drop everything an earlier, intact reading put on screen
      closeStream();
      resetDeck();
      clearEvidence();
      showPlan(null);
    }
    if (!options.keepComposer) {
      fillComposer(view.request);
      setParent(view.parent_id);
    }
    // anything still to be edited or approved keeps the composer open
    setCollapsed(![AWAITING, "DRAFT"].includes(view.status) && view.reason_code !== "AUTOFORMALIZATION_REJECTED"
      && view.group !== "DRAFT");
    const run = view.runs[view.runs.length - 1];
    state.runStarted = run ? run.started_at : null;
    if (view.integrity === "TAMPERED") {  // the recorded history may announce a verdict: it is not replayed
      announce("INTEGRITY", "this workspace failed its check; its processing history is not shown");
    } else {
      for (const entry of await api(projectUrl("/log", id))) addLog(entry);
    }
    hydrateTelemetry(view);
    renderView();
    renderProjects();
    if (view.running && view.run_id) {
      expandLog();
      setAuditPill(null);
      UI.renderAudit(null);
      openStream(view.run_id);
    }
    if (view.status === AWAITING || (view.reason_code === "AUTOFORMALIZATION_REJECTED" && view.formalised)) {
      showPlan(await api(`/api/v1/plan/${encodeURIComponent(id)}`));
    }
    await refreshEvidence();
  }

  /* ---------------------------------------------------------------- header, deck and verdict */
  function renderView() {
    const view = state.view;
    const running = Boolean(view && view.running);
    $("top-spend").textContent = view
      ? `${F.formatUsd(view.settled_usd)} / ${view.cap_usd === null ? "\u2014" : F.formatUsd(view.cap_usd, { kind: "cap" })}`
      : F.formatUsd(0);
    $("hud-spend").textContent = view ? $("top-spend").textContent : "\u2014";
    const planRun = Boolean(view && view.runs.length && view.runs[view.runs.length - 1].kind === "plan");
    $("pause-btn").disabled = $("stop-btn").disabled = !running || planRun;
    $("log-dot").classList.toggle("active", running);
    const tampered = Boolean(view && view.integrity === "TAMPERED");
    $("workspace").dataset.integrity = tampered ? "tampered" : "";
    for (const card of document.querySelectorAll(".download-card")) card.disabled = tampered;
    const banner = $("verdict-banner");
    const quiet = !view || running || view.group === "DRAFT" || view.status === AWAITING;
    banner.hidden = quiet;
    if (!quiet) {
      const tone = tampered ? "tamper-wall" : (GROUPS[view.group] || ["", ""])[1];
      banner.className = `verdict-banner ${tone}`;
      $("verdict-title").textContent = tampered ? "TAMPERED \u00B7 INTEGRITY HALT" : view.status;
      const exit = view.exit_code === null ? "" : `exit ${view.exit_code}`;
      $("verdict-exit").textContent = [view.reason_code === view.status ? "" : view.reason_code, exit]
        .filter(Boolean).join(" \u00B7 ");
      $("verdict-claim").hidden = !view.claim;
      $("verdict-claim").textContent = view.claim
        ? `${view.claim_outcome ? `${view.claim_outcome}. ` : ""}${view.claim}` : "";
      $("verdict-note").textContent = tampered
        ? `Nothing from this workspace is shown as evidence. ${view.note}` : view.note;
      $("resume-btn").hidden = !view.resumable;
    }
    paintModes();
    tick();
  }
  // The violet glow means work is in flight. A finished, paused or tampered workspace never has it.
  function processingLabel() {
    const view = state.view;
    if (view && view.integrity === "TAMPERED") return null;
    if (state.planning) {
      return state.phase && state.phase !== "PLANNING WITH FLASH"
        ? `PLANNING WITH FLASH \u00B7 ${state.phase}` : "PLANNING WITH FLASH";
    }
    if (view && view.running) return `PROCESSING \u00B7 ${state.phase || "WORKING"}`;
    if (state.starting) return "PROCESSING \u00B7 STARTING";
    if (state.specBusy) return "PROCESSING \u00B7 REFRESHING SPEC";
    return null;
  }
  function refreshProcessing() {
    const label = processingLabel();
    const deck = $("deck");
    if (label) deck.dataset.processing = "true";
    else delete deck.dataset.processing;
    $("deck-status").hidden = !label;
    if (!label) {
      state.since = null;
      return;
    }
    if (state.since === null) state.since = Date.now() / 1000;
    const from = state.view && state.view.running && state.runStarted ? state.runStarted : state.since;
    if ($("deck-phase").textContent !== label) $("deck-phase").textContent = label;
    $("deck-clock").textContent = F.formatClock(Math.max(0, Date.now() / 1000 - from));
  }
  function resetDeck() {
    state.visited = new Set();
    state.mode = null;
    state.seen = new Set();
    state.runStarted = state.lastStepAt = state.since = null;
    state.phase = "";
    $("live-log-body").replaceChildren();
    $("log-count").textContent = "0";
    $("hud-cycle").textContent = $("hud-delta").textContent = $("hud-cache").textContent = "\u2014";
    setBelief(null);
    paintModes();
  }
  function setBelief(p) {
    const known = p !== null && p !== undefined && Number.isFinite(p);
    const split = known ? (1 - p) * 100 : 0;
    $("belief-primal").setAttribute("width", String(split));
    $("belief-dual").setAttribute("x", String(known ? split : 100));
    $("belief-dual").setAttribute("width", String(known ? 100 - split : 0));
    const label = $("belief-value");
    label.replaceChildren("p", el("sup", null, "imp"), ` ${known ? F.formatProb(p) : "\u2014"}`);
  }
  function paintModes() {
    const running = Boolean(state.view && state.view.running);
    for (const node of $("mode-strip").querySelectorAll(".mode-node")) {
      const current = node.dataset.mode === state.mode;
      node.classList.toggle("visited", state.visited.has(node.dataset.mode) && !current);
      node.classList.toggle("current", current);
      node.classList.toggle("pulsing", current && running);
    }
  }
  function telemetry(data) {
    if (data.mode) {
      state.mode = data.mode;
      state.visited.add(data.mode);
      paintModes();
    }
    if (data.cycle !== undefined) $("hud-cycle").textContent = String(data.cycle);
    if (data.delta_p !== undefined) $("hud-delta").textContent = F.formatMetric(data.delta_p);
    if (data.p_impossible !== undefined) setBelief(data.p_impossible);
    if (data.cache_hit_ratio !== undefined) $("hud-cache").textContent = F.formatPercent(data.cache_hit_ratio);
    if (data.spent_usd !== undefined) {
      const cap = data.cap_usd ?? (state.view && state.view.cap_usd);
      const text = `${F.formatUsd(data.spent_usd)} / ${cap === null || cap === undefined ? "\u2014" : F.formatUsd(cap, { kind: "cap" })}`;
      $("hud-spend").textContent = $("top-spend").textContent = text;
    }
  }
  function hydrateTelemetry(view) {
    const t = view.telemetry;
    if (!t) return;
    telemetry(t);
  }
  function tick() {
    const view = state.view;
    const end = view && view.running ? Date.now() / 1000 : state.lastStepAt;
    $("hud-elapsed").textContent = state.runStarted && end ? F.formatClock(end - state.runStarted) : "\u2014";
    refreshProcessing();
  }

  /* ---------------------------------------------------------------- live log and stream */
  function appendRow(mark, at, stage, text, follow) {
    const body = $("live-log-body");
    const stick = follow || body.scrollHeight - body.scrollTop - body.clientHeight < 24;
    const row = el("li", mark);
    const time = new Date(at * 1000).toLocaleTimeString([], { hour12: false });
    row.append(el("span", "at", time), el("span", "stage", stage), el("span", "text", text));
    body.append(row);
    $("log-count").textContent = String(body.childElementCount);
    if (stick) body.scrollTop = body.scrollHeight;
    return row;
  }
  function expandLog() {
    $("live-log-body").hidden = false;
    $("log-toggle").setAttribute("aria-expanded", "true");
  }
  // An entry of the page's own, shown the moment a button is pressed and replaced by the server's.
  function announce(stage, text) {
    state.local += 1;
    expandLog();
    appendRow("info local", Date.now() / 1000, stage, text, true).dataset.key = `local:${state.local}`;
  }
  function addLog(entry) {
    const key = `${entry.run_id}:${entry.id}`;
    if (state.seen.has(key)) return;
    state.seen.add(key);
    if (entry.stage === "INIT") {
      for (const row of $("live-log-body").querySelectorAll("li.local")) row.remove();
      state.phase = "";
    }
    if (entry.phase) state.phase = entry.phase;
    appendRow(entry.mark, entry.at, entry.stage, entry.text, false).dataset.key = key;
    state.lastStepAt = Math.max(state.lastStepAt || 0, entry.at);
  }
  function closeStream() {
    if (state.source) state.source.close();
    state.source = null;
    state.streamRun = null;
  }
  // The browser reconnects by itself and sends Last-Event-ID; (run_id, id) pairs already shown are dropped.
  function openStream(runId) {
    if (state.streamRun === runId) return;
    closeStream();
    const source = new EventSource(`/api/v1/runs/${encodeURIComponent(runId)}/events`);
    state.source = source;
    state.streamRun = runId;
    const project = state.selected;
    const on = (name, handler) => source.addEventListener(name, (event) => {
      if (state.selected === project) handler(JSON.parse(event.data));
    });
    on("step_log", (entry) => {
      addLog(entry);
      refreshProcessing();
    });
    on("budget_update", () => loadProjects().catch((e) => message(e.message)));
    on("telemetry", telemetry);
    on("certificate", () => {
      refreshEvidence();
      loadProjects().catch((e) => message(e.message));
    });
    const finished = async (data) => {
      closeStream();
      try {
        await loadProjects();
        await openProject(project, { keepComposer: true });
        if (data.code) message(`${data.code}: ${data.detail}`);
      } catch (error) {
        message(error.message);
      }
    };
    on("run_completed", finished);
    on("run_failed", finished);
  }
  async function signal(kind) {
    if (!state.view || !state.view.run_id) return;
    try {
      await api(`/api/v1/runs/${encodeURIComponent(state.view.run_id)}/${kind}`, { method: "POST" });
    } catch (error) {
      message(`${error.code}: ${error.message}`);
    }
  }
  async function resume() {
    const view = state.view;
    if (!view || !view.run_id) return;
    const raw = $("budget").value.trim();
    const budget = Number(raw);
    if (raw === "" || !Number.isFinite(budget) || budget < 0) {
      const text = "Budget Cap must be zero or more.";
      $("verdict-note").textContent = text;
      message(text);
      return;
    }
    announce("INIT", `Resuming from the last checkpoint (Cap: ${F.formatUsd(budget, { kind: "cap" })})\u2026`);
    state.starting = true;
    refreshProcessing();
    try {
      await api(`/api/v1/runs/${encodeURIComponent(view.run_id)}/resume`, {
        method: "POST", body: { budget_usd: budget, confirm_cap_increase: state.confirmCap === budget },
      });
      state.confirmCap = null;
      await loadProjects();
      await openProject(view.project_id, { keepComposer: true });
    } catch (error) {
      if (error.code === "CAP_INCREASE_NOT_CONFIRMED") {
        state.confirmCap = budget;
        $("verdict-note").textContent = `${error.message}. Press Resume again to confirm.`;
      } else {
        output(`${error.code}: ${error.message}`);
      }
      announce("INIT", `${error.code}: ${error.message}`);
    } finally {
      state.starting = false;
      refreshProcessing();
    }
  }

  /* ---------------------------------------------------------------- evidence inspector */
  function clearEvidence() {
    UI.renderDossier({ present: false, certificates: [] });
    UI.renderSpec({ present: false });
    UI.renderFrontier({ nodes: [], cuts: [], lemmas: [], refuted: [], cycles: [], billing: [], progress_log: "", ledger: null });
    UI.renderProbe(null);
    UI.renderAudit(null);
    setAuditPill(null);
    output("");
    $("command-input").value = "";
  }
  function setAuditPill(report) {
    const node = $("audit-pill");
    const status = report ? report.status : "NOT_SEALED";
    // a checkpoint before approval has seals but nothing verified: it never gets the certified colour
    const unlocked = report && report.locked === false && status !== "TAMPERED";
    node.textContent = status === "NOT_SEALED" ? "AUDIT: \u2014"
      : unlocked ? "AUDIT: NOT LOCKED"
        : status === "VERIFIED" ? "AUDIT: VERIFIED \u00B7 0x16"
          : status === "SEALS_OK" ? "AUDIT: SEALS OK \u00B7 0x16" : "AUDIT: TAMPERED";
    node.className = `audit-badge ${status === "TAMPERED" ? "bad" : status === "NOT_SEALED" || unlocked ? "pending" : "ok"}`;
  }
  async function runAudit(replay) {
    const id = state.selected;
    if (!id) return null;
    if (replay) {
      const banner = $("audit-banner");
      banner.dataset.state = "pending";
      banner.textContent = "Replaying every certificate\u2026";
    }
    const report = await api(projectUrl("/audit", id), { method: "POST", body: { replay } });
    if (state.selected !== id) return null;
    if (replay) state.audited.set(id, report);
    UI.renderAudit(report);
    setAuditPill(report);
    if (report.status === "TAMPERED" && state.view && state.view.integrity !== "TAMPERED") {
      state.audited.delete(id);
      await loadProjects();
      await openProject(id, { keepComposer: true });
    }
    return report;
  }
  async function refreshEvidence() {
    const id = state.selected;
    if (!id || !state.view) return;
    try {
      const [dossier, spec, frontier] = await Promise.all([
        api(projectUrl("/dossier", id)), api(projectUrl("/spec", id)), api(projectUrl("/frontier", id))]);
      if (state.selected !== id) return;
      UI.renderDossier(dossier, state.view.running);
      UI.renderSpec(spec);
      UI.renderFrontier(frontier);
      if (!state.view.running) {
        const seals = await runAudit(false);
        const full = state.audited.get(id);
        // a replay stays on screen only while the seals it covered still check out
        if (full && seals && seals.status === "SEALS_OK" && full.status === "VERIFIED") {
          UI.renderAudit(full);
          setAuditPill(full);
        }
        if (state.tab === "audit" && !full) await runAudit(true);
      }
    } catch (error) {
      output(`${error.code}: ${error.message}`);
    }
  }
  function showTab(name) {
    state.tab = name;
    for (const tab of document.querySelectorAll(".tab")) {
      const active = tab.dataset.tab === name;
      tab.classList.toggle("active", active);
      tab.setAttribute("aria-selected", String(active));
      $(`panel-${tab.dataset.tab}`).hidden = !active;
    }
  }
  async function openAudit() {
    showTab("audit");
    return state.selected && state.view && !state.view.running ? runAudit(true) : null;
  }
  async function makeSpec() {
    if (!state.selected) return;
    $("spec-btn").disabled = true;
    state.specBusy = true;
    refreshProcessing();
    try {
      const spec = await api(projectUrl("/spec"), { method: "POST", body: { commentary: $("spec-commentary").checked } });
      UI.renderSpec(spec);
    } catch (error) {
      $("spec-cost").textContent = `${error.code}: ${error.message}`;
    } finally {
      $("spec-btn").disabled = false;
      state.specBusy = false;
      refreshProcessing();
    }
  }
  async function probe(body) {
    if (!state.selected) return UI.renderProbe({ error: "Select a project first." });
    try {
      UI.renderProbe(await api(projectUrl("/probe"), { method: "POST", body }));
    } catch (error) {
      UI.renderProbe({ error: `${error.code}: ${error.message}` });
    }
    return null;
  }
  async function download(kind) {
    if (!state.selected) return;
    try {
      const response = await fetch(projectUrl(`/export/${kind}`));
      if (!response.ok) {
        const data = await response.json();
        throw Object.assign(new Error(data.detail), { code: data.error });
      }
      const url = URL.createObjectURL(await response.blob());
      const link = el("a");
      link.href = url;
      link.download = (/filename="([^"]+)"/.exec(response.headers.get("content-disposition") || "") || [])[1] || kind;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      output(`${error.code}: ${error.message}`);
    }
  }

  /* ---------------------------------------------------------------- slash commands (no model call) */
  function output(text) {
    const node = $("command-output");
    node.hidden = !text;
    node.textContent = text || "";
  }
  const HELP = "commands: status, audit, dossier, spec, log, probe n=7, probe x=3 y=27, export, @project:<id>";
  async function command(line) {
    const text = line.trim().replace(/^\//, "");
    if (!text) return output("");
    const tagged = /^@project:(\S+)$/.exec(text);
    if (tagged) return useProject(tagged[1]);
    const [name, ...rest] = text.split(/\s+/);
    if (!["status", "audit", "dossier", "spec", "log", "probe", "export"].includes(name)) return output(HELP);
    if (!state.selected) return output("Select a project first.");
    if (name === "status") {
      const v = await api(projectUrl());
      return output(`${v.status}${v.reason_code ? ` (${v.reason_code})` : ""}\ncycle ${v.cycles ?? "\u2014"} \u00B7 spent ${F.formatUsd(v.settled_usd)}`
        + `\n${v.certificates.map((c) => `${c.cert_id} ${c.tier}`).join("\n") || "no certificate"}`);
    }
    if (name === "dossier" || name === "spec") {
      showTab(name);
      if (name === "spec" && !state.view.running) await makeSpec();
      $("inspector").scrollIntoView({ block: "start" });
      return output("");
    }
    if (name === "audit") {
      const report = await openAudit();
      return output(report ? `audit: ${report.status}` : "audit needs a finished run");
    }
    if (name === "log") {
      $("live-log-body").hidden = false;
      $("log-toggle").setAttribute("aria-expanded", "true");
      return output(Array.from($("live-log-body").children).slice(-12).map((li) => li.textContent).join("\n") || "the log is empty");
    }
    if (name === "export") return download("bundle");
    showTab("probe");
    const values = {};
    for (const part of rest) {
      const match = /^([A-Za-z_][A-Za-z0-9_]*)=(.+)$/.exec(part);
      if (!match) return output("probe takes n=7 or assignments such as x=3 y=27");
      values[match[1]] = /^-?\d{1,15}$/.test(match[2]) ? Number(match[2]) : match[2];
    }
    const keys = Object.keys(values);
    if (!keys.length) return output("probe takes n=7 or assignments such as x=3 y=27");
    await probe(keys.length === 1 && keys[0] === "n" ? { n: values.n } : { point: values });
    $("inspector").scrollIntoView({ block: "start" });
    return output("");
  }

  /* ---------------------------------------------------------------- wiring */
  function toggleRail() {
    const collapsed = $("layout").classList.toggle("rail-collapsed");
    $("rail-toggle").setAttribute("aria-expanded", String(!collapsed));
  }
  function toolchain(caps) {
    const pill = $("toolchain-pill");
    const problems = [...caps.missing, ...(caps.provider.ready ? [] : ["model API key"])];
    pill.dataset.state = problems.length ? "missing" : "ready";
    const lean = caps.lean_version.split(".").slice(0, 2).join(".");
    $("toolchain-text").textContent = problems.length
      ? `Missing: ${problems.join(", ")}` : `Lean ${lean} \u00B7 Clarabel \u00B7 CaDiCaL Ready`;
    pill.title = caps.provider.detail || `provider ${caps.provider.name}; per-run cap ${F.formatUsd(caps.max_run_usd, { kind: "cap" })}`;
  }
  function wire() {
    $("rail-toggle").addEventListener("click", toggleRail);
    document.addEventListener("keydown", (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "b") {
        event.preventDefault();
        toggleRail();
      }
    });
    $("new-project").addEventListener("click", newProject);
    $("project-search").addEventListener("input", renderProjects);
    $("verdict-filter").addEventListener("change", renderProjects);
    for (const button of document.querySelectorAll(".seg-btn")) {
      button.addEventListener("click", () => {
        state.tag = button.dataset.tag;
        for (const other of document.querySelectorAll(".seg-btn")) {
          other.classList.toggle("active", other === button);
          other.setAttribute("aria-checked", String(other === button));
        }
      });
    }
    $("undo-trash").addEventListener("click", () => undoTrash().catch((e) => message(e.message)));
    for (const id of COMPOSER_IDS) {
      $(id).addEventListener("input", composerEdited);
      $(id).addEventListener("change", composerEdited);
    }
    $("task-mode").addEventListener("change", () => { $("top-mode").value = $("task-mode").value; });
    $("top-mode").addEventListener("change", () => {
      $("task-mode").value = $("top-mode").value;
      setCollapsed(false);
      composerEdited();
    });
    $("composer-toggle").addEventListener("click", () => setCollapsed(!$("composer-body").hidden));
    $("parent-clear").addEventListener("click", () => {
      setParent(null);
      composerEdited();
    });
    $("run-btn").addEventListener("click", () => submit("run"));
    $("plan-btn").addEventListener("click", () => submit("plan"));
    $("approve-btn").addEventListener("click", approve);
    $("cancel-plan-btn").addEventListener("click", cancelPlan);
    $("pause-btn").addEventListener("click", () => signal("pause"));
    $("stop-btn").addEventListener("click", () => signal("stop"));
    $("resume-btn").addEventListener("click", resume);
    $("log-toggle").addEventListener("click", () => {
      const body = $("live-log-body");
      body.hidden = !body.hidden;
      $("log-toggle").setAttribute("aria-expanded", String(!body.hidden));
    });
    $("command-form").addEventListener("submit", (event) => {
      event.preventDefault();
      command($("command-input").value).catch((e) => output(`${e.code}: ${e.message}`));
    });
    for (const tab of document.querySelectorAll(".tab")) {
      tab.addEventListener("click", () => {
        if (tab.dataset.tab === "audit" && !state.audited.has(state.selected)) openAudit().catch((e) => output(e.message));
        else showTab(tab.dataset.tab);
      });
    }
    $("audit-pill").addEventListener("click", () => openAudit().catch((e) => output(e.message)));
    $("audit-btn").addEventListener("click", () => runAudit(true).catch((e) => output(e.message)));
    $("spec-btn").addEventListener("click", makeSpec);
    $("probe-n-form").addEventListener("submit", (event) => {
      event.preventDefault();
      const value = $("probe-n").value.trim();
      if (value) probe({ n: Number(value) });
    });
    $("probe-point-form").addEventListener("submit", (event) => {
      event.preventDefault();
      let point;
      try {
        point = JSON.parse($("probe-point").value);
      } catch {
        return UI.renderProbe({ error: "The point is not valid JSON." });
      }
      return probe({ point });
    });
    for (const button of document.querySelectorAll("[data-export]")) {
      button.addEventListener("click", () => download(button.dataset.export));
    }
    setInterval(tick, 1000);
  }

  async function start() {
    wire();
    countDirective();
    setBelief(null);
    try {
      state.caps = await api("/api/v1/capabilities");
      toolchain(state.caps);
      $("budget").value = String(Math.min(0.5, state.caps.max_run_usd));
      $("budget").max = String(state.caps.max_run_usd);
      await loadProjects();
      const wanted = location.hash.slice(1);
      const target = state.projects.find((p) => p.project_id === wanted) || state.projects.find((p) => p.running);
      if (target) await openProject(target.project_id);
      else clearEvidence();
    } catch (error) {
      message(`The workspace could not load: ${error.message}`);
    }
    document.body.dataset.ready = "true";
  }
  start();
})();
