// Trace schema 2 (from M4) in the trial page: a manager and its members, a plan of tasks, typed threads, rule
// decisions, requests and rule errors (W5.3). app.js calls these for a trial whose detail says `schema: 2`; a schema 1
// trial never reaches them. Needs `el`, `who` and `into` from app.js (the tests pass their own).
"use strict";

(function () {
  const TASK_WORD = { pending: "pending", in_progress: "in progress", close_pending: "closing", closed: "closed", cancelled: "cancelled", stalled: "stalled" };
  const VALIDITY_WORD = {
    rule_invalid: "a rule failed during the trial (it threw, timed out or returned an effect its hook does not accept)",
    infra_invalid: "the infrastructure failed",
  };
  const show = (v) => (typeof v === "string" ? v : JSON.stringify(v));
  const rule = (e) => `${e.rule} = ${show(e.value)}`;
  const actorOf = (e) => e.actor?.name || e.post?.author || e.agent || "kernel";

  // The thread an event belongs to: an id in most events, the thread object in thread_opened and thread_closed.
  function threadOf(e) {
    if (e.thread && typeof e.thread === "object") return e.thread.id || null;
    return e.thread || e.post?.thread || null;
  }
  function authorOf(e) {
    if (e.kind === "post") return e.post?.author || null;
    if (e.kind === "task_closed") return e.by || null;
    return null;
  }

  function typeBadge(type) {
    const b = el("span", `ttype ttype-${String(type || "").replace(/[^a-z0-9_-]/gi, "")}`, type || "thread");
    b.title = `Thread type ${type}`;
    return b;
  }

  function line(cls, ...parts) {
    const n = el("div", `row ${cls}`);
    const body = el("span", "body");
    body.append(...parts.filter((p) => p !== null && p !== undefined && p !== ""));
    n.append(body);
    return n;
  }
  const when = (e) => el("span", "when", into(e.at));

  // One element for one event; an event of a kind this page does not know is a generic row, never an error.
  function renderEvent(e) {
    try {
      const n = renderKnown(e);
      if (n) return n;
    } catch (err) {
      /* a known kind with an unexpected shape: the generic row below */
    }
    return generic(e);
  }

  function generic(e) {
    const { seq, at, kind, actor, ...rest } = e || {};
    const n = line("generic", who(actorOf(e || {})), ` ${kind || "event"}`, el("code", "", JSON.stringify(rest).slice(0, 240)));
    n.dataset.kind = String(kind);
    n.append(when(e || {}));
    return n;
  }

  function renderKnown(e) {
    const a = actorOf(e);
    let n;
    switch (e.kind) {
      case "trial_started":
        n = line("started", `The trial started: version ${e.version?.name}, rulebook ${e.rulebook?.name}, kernel ${e.kernel?.version}`);
        break;
      case "plan_submitted": {
        const tasks = e.plan?.tasks || [];
        n = line("plan-ev", who(a), ` submitted the plan: ${tasks.length} task${tasks.length === 1 ? "" : "s"} (${tasks.map((t) => `${t.id} → ${t.owner || "unowned"}`).join(", ")})`);
        break;
      }
      case "plan_amended": {
        const c = e.change || {};
        n = line("plan-ev", who(a), ` amended the plan (revision ${e.revision}): ${String(c.kind || "").replaceAll("_", " ")} ${c.task || c.member || ""}${c.title ? ` “${c.title}”` : ""}${c.reason ? `: ${c.reason}` : ""}`);
        break;
      }
      case "thread_opened":
      case "thread_closed": {
        const t = e.thread || {};
        n = line("thread-ev", who(a), e.kind === "thread_opened" ? ` opened ${t.id} ` : ` closed ${t.id} `, typeBadge(t.type), e.kind === "thread_opened" ? ` “${t.title}”` : `: ${t.closing_summary || ""}`);
        break;
      }
      case "thread_joined":
        n = line("joined", who(e.member), ` joined ${e.thread} (${e.cause})`);
        break;
      case "post": {
        n = el("article", "post");
        const meta = el("div", "meta");
        const head = el("span");
        head.append(who(e.post.author));
        if (e.post.kind && e.post.kind !== "note") head.append(el("span", "post-kind", e.post.kind));
        meta.append(head, el("span", "when", into(e.at)));
        n.append(meta, clampText(e.post.text || "", e.seq));
        return n;
      }
      case "task_assigned":
        n = line("task-ev", who(a), e.claim ? ` claimed ${e.task}` : ` assigned ${e.task} to `, e.claim ? "" : who(e.assignee), e.previous_owner ? ` (was ${e.previous_owner})` : "");
        break;
      case "member_spawned":
        n = line("task-ev", who(e.member), ` joined the team as ${e.role_card || "a member"}${e.task ? ` for ${e.task}` : ""}`);
        break;
      case "task_started":
        n = line("task-ev", who(e.member), ` started ${e.task}`);
        break;
      case "task_closed": {
        n = el("article", "finish");
        const meta = el("div", "meta");
        const w = el("span");
        w.append(who(e.by), ` closed ${e.task}`);
        meta.append(w, el("span", "when", into(e.at)));
        n.append(meta, clampText(e.summary || "", e.seq));
        if (e.evidence) n.append(el("div", "evidence", `Evidence: ${e.evidence}`));
        n.style.borderLeftColor = `var(--c, var(--soft))`;
        return n;
      }
      case "task_stalled":
        n = line("task-ev stalled", `${e.task} stalled: `, who(e.member), ` ${e.last_text ? `last said “${e.last_text}”` : ""}`);
        break;
      case "task_reopened":
        n = line("task-ev", who(a), ` sent ${e.task} back: ${e.reason || ""}`);
        break;
      case "task_cancelled":
        n = line("task-ev", who(a), ` cancelled ${e.task}: ${e.reason || ""}`);
        break;
      case "decision":
        return decisionRow(e);
      case "notification":
        n = line("notification", el("span", "rule-key", rule(e)), ` told ${(e.recipients || []).join(", ") || "nobody"}${e.dropped ? " (dropped by the caps)" : ""}: ${e.text || ""}`);
        break;
      case "routing":
        n = line("routing", el("span", "rule-key", rule(e)), ` routed event ${e.message_seq}: delivered to ${(e.deliver || []).join(", ") || "nobody"}${(e.queue || []).length ? `, queued for ${e.queue.join(", ")}` : ""}`);
        break;
      case "quiescent":
        n = line("quiet", `Everyone waits: ${(e.waiting || []).join(", ")}`);
        break;
      case "request_opened":
      case "request_closed":
        return requestRow(e);
      case "rule_error":
        n = line("rule-error", el("span", "rule-key", e.rule), ` failed on ${e.hook} (${e.code})${e.member ? ` judging ${e.member}` : ""}: `, el("code", "", e.message || ""));
        break;
      case "limit_stop":
        n = line("limit", `Stopped by ${e.limit}: ${e.reason || ""}`);
        break;
      case "note":
        n = line("note", who(e.agent || a), `: ${e.text || ""}`);
        break;
      default:
        return null;
    }
    n.dataset.kind = e.kind;
    n.append(when(e));
    return n;
  }

  // A refusal or a deferral: the rule key and its value, who tried what, and why.
  function decisionRow(e) {
    const n = el("div", `decision ${e.effect === "defer" ? "defer" : "refusal"}`);
    n.dataset.kind = "decision";
    const head = el("div", "decision-head");
    head.append(el("span", "rule-key", rule(e)));
    const also = [...(e.also_refused || []), ...(e.also_deferred || [])];
    if (also.length) head.append(el("span", "also", ` also ${also.join(", ")}`));
    head.append(when(e));
    const body = el("div", "decision-body");
    body.append(e.effect === "defer" ? "Deferred " : "Refused ", who(e.member || actorOf(e)), `’s ${e.tool || e.hook}${e.task ? ` on ${e.task}` : ""}${e.request ? ` (request ${e.request})` : ""}: ${e.reason || ""}`);
    n.append(head, body);
    return n;
  }

  function requestRow(e) {
    const n = el("div", `request ${e.state || ""}`);
    n.dataset.kind = e.kind;
    const body = el("span", "body");
    if (e.kind === "request_opened") body.append(`Request ${e.request}: `, who(e.requester || actorOf(e)), ` asks ${e.approver || "the manager"} (${e.rule}): ${e.question || ""}`);
    else body.append(`Request ${e.request} ${e.state}${e.note ? `: ${e.note}` : ""}`);
    n.append(body, when(e));
    return n;
  }

  // The "invalid trial" banner: a trial whose summary says valid: false, or that already logged a rule error.
  function banner(trial, d) {
    const v = d?.validity || trial || {};
    if (v.valid !== false) return null;
    const n = el("p", "invalid-banner");
    n.setAttribute("role", "status");
    const why = VALIDITY_WORD[v.validity] || v.validity || "invalid";
    const errs = (d?.rule_errors || []).map((r) => `${r.rule} on ${r.hook}: ${r.code}`).join("; ");
    n.append(el("b", "", "Invalid trial. "), `It does not count, whatever its reward: ${why}${v.infra_reason ? ` (${v.infra_reason})` : ""}${errs ? `. ${errs}` : ""}.`);
    return n;
  }

  // The plan: every task with its state, owner, collaborators, dependencies and thread.
  function planPanel(d) {
    const tasks = d?.plan?.tasks || [];
    const box = el("section", "plan-panel");
    box.setAttribute("aria-label", "The plan");
    const head = el("h3", "", `Plan${d?.plan?.revision ? `, revision ${d.plan.revision}` : ""}`);
    box.append(head);
    if (!tasks.length) { box.append(el("p", "board-empty", "No plan yet: the manager is reading the task.")); return box; }
    const types = new Map((d.threads || []).map((t) => [t.id, t.type]));
    const table = el("table", "plan-table");
    const hr = el("tr");
    for (const h of ["Task", "State", "Owner", "With", "After", "Thread"]) { const th = el("th", "", h); th.scope = "col"; hr.append(th); }
    table.append(el("thead"));
    table.firstChild.append(hr);
    const body = el("tbody");
    for (const t of tasks) {
      const tr = el("tr");
      tr.dataset.task = t.id;
      const c1 = el("td");
      c1.append(el("b", "", t.id), ` ${t.title || ""}`);
      if (t.reopened) c1.append(el("span", "row-sub", ` reopened ${t.reopened}×`));
      // The goal and the closing summary (or the cancel reason) as the cell's tooltip: from summary.json's plan once the
      // trial ends. While it runs, a task added by plan_amended is known by its id and title only (M4): the title shows.
      const about = [t.goal, t.summary && (t.state === "closed" || t.state === "cancelled") ? `${TASK_WORD[t.state]}: ${t.summary}` : ""].filter(Boolean);
      if (about.length) c1.title = about.join("\n\n");
      const owner = el("td");
      if (t.owner) owner.append(who(t.owner)); else owner.append("–");
      const th = el("td");
      if (t.thread) th.append(`${t.thread} `, typeBadge(types.get(t.thread))); else th.append("–");
      tr.append(c1, (() => { const c = el("td"); c.append(el("span", `st task-${t.state}`, TASK_WORD[t.state] || t.state)); return c; })(), owner,
        el("td", "", (t.collaborators || []).join(", ") || "–"), el("td", "", (t.depends_on || []).join(", ") || "–"), th);
      body.append(tr);
    }
    table.append(body);
    box.append(table);
    return box;
  }

  // Decisions by rule, the requests and the rule errors: what the rulebook did in this trial.
  function decisionsPanel(d) {
    const box = el("div", "decisions-panel");
    const rules = Object.entries(d?.decisions_by_rule || {});
    const reqs = d?.requests || [];
    const errs = d?.rule_errors || [];
    if (!rules.length && !reqs.length && !errs.length) return null;
    if (rules.length) {
      box.append(el("b", "", "Decisions by rule"));
      const ul = el("ul", "by-rule");
      for (const [key, r] of rules) {
        const li = el("li");
        li.append(el("span", "rule-key", `${key} = ${show(r.value)}`), `: ${[r.refuse ? `${r.refuse} refused` : "", r.defer ? `${r.defer} deferred` : ""].filter(Boolean).join(", ")}`);
        ul.append(li);
      }
      box.append(ul);
    }
    if (reqs.length) {
      box.append(el("b", "", `Requests (${reqs.length})`));
      const ul = el("ul", "requests");
      for (const r of reqs) {
        const li = el("li", `request ${r.state}`);
        li.append(`${r.id} `, who(r.requester || "?"), ` asked ${r.approver || "the manager"} (${r.rule}): ${r.question || ""} — ${r.state}${r.note ? `: ${r.note}` : ""}`);
        ul.append(li);
      }
      box.append(ul);
    }
    if (errs.length) {
      box.append(el("b", "", `Rule errors (${errs.length})`));
      const ul = el("ul", "rule-errors");
      for (const r of errs) { const li = el("li"); li.append(el("span", "rule-key", r.rule), ` on ${r.hook} (${r.code}): `, el("code", "", r.message || "")); ul.append(li); }
      box.append(ul);
    }
    return box;
  }

  // The words of a schema 2 trial: a manager and members, not an authority and workers.
  const ABOUT = ["Manager", "Plans, assigns and verifies; does not edit files", "Leads the team: writes the plan of tasks, assigns them to members, answers their requests, verifies and closes the work. It does not edit files."];
  function memberLine(a) {
    if (a.role === "manager") return ABOUT[1];
    return [a.role_card || "member", (a.tasks || []).length ? `tasks ${a.tasks.join(", ")}` : "no task yet"].join(" · ");
  }

  window.Trace2 = { threadOf, authorOf, typeBadge, renderEvent, decisionRow, requestRow, banner, planPanel, decisionsPanel, memberLine, ABOUT, TASK_WORD };
})();
