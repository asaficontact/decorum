// Q-M5-2 (phase 1 W5.3): the trial page over trace schema 2. The events are those of the MC contract trial fixtures
// (decorum/evolver/contracts/fixtures/trial-*) and of the kernel's own trials in tests/schema2/fixtures/pier-jobs/. The New-run sheet posting the version is tested in newrun.test.mjs (W3.6).
import assert from "node:assert/strict";
import {readdirSync, readFileSync} from "node:fs";
import vm from "node:vm";
import {test} from "node:test";
import {parseHTML} from "linkedom";

const FIXTURES = new URL("../../../decorum/evolver/contracts/fixtures/", import.meta.url);
const STATIC = new URL("../static/", import.meta.url);
const TRIALS = ["trial-decisions", "trial-rule-error"];
const events = (trial) => readFileSync(new URL(`${trial}/agent/decorum/forum.jsonl`, FIXTURES), "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l));
const summary = (trial) => JSON.parse(readFileSync(new URL(`${trial}/agent/decorum/summary.json`, FIXTURES), "utf8"));
const UNKNOWN = {seq: 99, at: "2026-12-02T10:09:30.000Z", kind: "vote_cast", actor: {name: "m1", role: "member"}, ballot: "yes-please"};

// trace2.js alone, with the three helpers app.js gives it
function module() {
  const {window, document} = parseHTML("<html><body></body></html>");
  const el = (tag, cls, text) => {const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e;};
  const context = vm.createContext({window, document, console, JSON, Map, Set, Object, String,
    el, who: (name) => el("span", "who", name), into: () => "0:01 in", clampText: (text) => el("div", "text", text)});
  vm.runInContext(readFileSync(new URL("trace2.js", STATIC), "utf8"), context);
  return window.Trace2;
}

test("every schema 2 event of the contract trials renders, each kind with its own row", () => {
  const T = module();
  for (const trial of TRIALS) {
    for (const e of events(trial)) {
      const n = T.renderEvent(e);
      assert.ok(n && n.textContent.length, `${trial} seq ${e.seq} (${e.kind}) renders`);
      assert.ok(!n.classList.contains("generic"), `${e.kind} is a known kind, not a generic row`);
    }
  }
});

// The kernel's own trials (schema2/build_fixtures.py): the M4 faux trials, the Docker smoke trial and a real one.
const DROPPED = new URL("schema2/fixtures/pier-jobs/", import.meta.url);
const droppedEvents = () => readdirSync(DROPPED).flatMap((job) => readdirSync(new URL(`${job}/`, DROPPED), {withFileTypes: true})
  .filter((d) => d.isDirectory()).map((d) => [`${job}/${d.name}`, readFileSync(new URL(`${job}/${d.name}/agent/decorum/forum.jsonl`, DROPPED), "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l))]));

test("every event of the kernel's own trials renders as a known kind; the kernel's refusal names the rule, value and kernel", () => {
  const T = module();
  const trials = droppedEvents();
  assert.ok(trials.length >= 5, "the three scripted trials, the Docker smoke trial and the real trial");
  for (const [name, ev] of trials) {
    for (const e of ev) {
      const n = T.renderEvent(e);
      assert.ok(n && n.textContent.length && !n.classList.contains("generic"), `${name} seq ${e.seq} (${e.kind})`);
    }
  }
  const rules = trials.find(([name]) => name.startsWith("faux-rules-"))[1];
  const refusal = T.renderEvent(rules.find((e) => e.kind === "decision" && e.effect === "refuse"));
  assert.match(refusal.textContent, /task\.start = deps_done/);
  assert.match(refusal.textContent, /Refused kernel’s task\.start on K3: K3 starts only when every task it depends on is closed or cancelled; still open: K1\./);
  const deferral = T.renderEvent(rules.find((e) => e.kind === "decision" && e.effect === "defer"));
  assert.match(deferral.textContent, /task\.close = manager.*Deferred m1’s close_task on K1 \(request R1\): Close K1\?/);
  const closed = T.renderEvent(rules.find((e) => e.kind === "request_closed"));
  assert.match(closed.textContent, /Request R1 approved/);
});

test("a decision row names the rule key, its value, the agent and the tool; a deferral its request", () => {
  const T = module();
  const ev = events("trial-decisions");
  const refuse = T.renderEvent(ev.find((e) => e.kind === "decision" && e.effect === "refuse"));
  assert.ok(refuse.classList.contains("refusal"));
  assert.match(refuse.textContent, /task\.close = self/);
  assert.match(refuse.textContent, /also task\.verify/);
  assert.match(refuse.textContent, /Refused m2’s close_task on K1: Only the task's owner/);
  const defer = T.renderEvent(ev.find((e) => e.kind === "decision" && e.effect === "defer"));
  assert.ok(defer.classList.contains("defer"));
  assert.match(defer.textContent, /plan\.amend = propose/);
  // the regenerated fixture (M4, W4.1): the action names the proposed task
  assert.match(defer.textContent, /Deferred m2’s propose_task on K3 \(request R1\): Accept the change add_task\?/);
});

test("request rows show who asked whom under which rule, and the outcome", () => {
  const T = module();
  const ev = events("trial-decisions");
  const opened = T.renderEvent(ev.find((e) => e.kind === "request_opened"));
  assert.match(opened.textContent, /Request R1: m2 asks manager \(plan\.amend\): Accept the change add_task\?/);
  const closed = T.renderEvent(ev.find((e) => e.kind === "request_closed"));
  assert.ok(closed.classList.contains("approved"));
  assert.match(closed.textContent, /Request R1 approved: \[placeholder note\]/);
});

test("a rule error, a thread with its type, and a routing row with its rule", () => {
  const T = module();
  const err = T.renderEvent(events("trial-rule-error").find((e) => e.kind === "rule_error"));
  assert.match(err.textContent, /task\.verify failed on task\.close \(threw\) judging m1: TypeError/);
  const opened = T.renderEvent(events("trial-decisions").find((e) => e.kind === "thread_opened" && e.thread.id === "T2"));
  assert.equal(opened.querySelector(".ttype").textContent, "work");
  const routing = T.renderEvent(events("trial-decisions").find((e) => e.kind === "routing"));
  assert.match(routing.textContent, /thread\.notify = mentions routed event 15: delivered to m1/);
});

test("an unknown event kind, or a known kind with a broken shape, renders as a generic row without an error", () => {
  const T = module();
  const n = T.renderEvent(UNKNOWN);
  assert.ok(n.classList.contains("generic"));
  assert.equal(n.dataset.kind, "vote_cast");
  assert.match(n.textContent, /m1 vote_cast/);
  assert.match(n.textContent, /yes-please/);
  const broken = T.renderEvent({seq: 5, at: "2026-12-02T10:00:00.000Z", kind: "post"});
  assert.ok(broken.classList.contains("generic"));
  assert.ok(T.renderEvent({}).classList.contains("generic"));
});

test("the invalid banner shows for valid false and not for a valid or a still-running trial", () => {
  const T = module();
  const s = summary("trial-rule-error");
  const d = {validity: {valid: s.valid, validity: s.validity, infra_reason: null}, rule_errors: [{rule: "task.verify", hook: "task.close", code: "threw"}]};
  const b = T.banner({valid: false}, d);
  assert.ok(b);
  assert.match(b.textContent, /^Invalid trial\. It does not count, whatever its reward: a rule failed during the trial/);
  assert.match(b.textContent, /task\.verify on task\.close: threw/);
  assert.match(T.banner({valid: false, validity: "infra_invalid", infra_reason: "model_api"}, null).textContent, /the infrastructure failed \(model_api\)/);
  assert.equal(T.banner({valid: true}, {validity: {valid: true}}), null);
  assert.equal(T.banner({}, {validity: {valid: null}}), null, "a running trial without a rule error is not invalid yet");
});

test("the plan panel lists every task with state, owner, collaborators, dependencies and its thread's type", () => {
  const T = module();
  const s = summary("trial-decisions");
  const p = T.planPanel({plan: s.plan, threads: [{id: "T1", type: "general"}, {id: "T2", type: "work"}]});
  const rows = [...p.querySelectorAll("tbody tr")].map((tr) => [...tr.querySelectorAll("td")].map((td) => td.textContent));
  assert.deepEqual(rows, [
    ["K1 Implement the change in alpha", "closed", "m1", "–", "–", "T2 work"],
    ["K2 Add tests for the change", "closed", "m2", "–", "–", "T2 work"],
    ["K3 Cover the empty-input case", "cancelled", "–", "–", "–", "–"],
  ]);
  assert.match(p.querySelector("h3").textContent, /revision 3/);
  assert.match(T.planPanel({plan: {tasks: []}}).textContent, /No plan yet/);
});

test("a task's goal and closing summary or cancel reason are its tooltip; a task known only from plan_amended shows its title", () => {
  const T = module();
  const s = summary("trial-decisions");
  const p = T.planPanel({plan: s.plan, threads: []});
  const cell = (id) => p.querySelector(`tr[data-task="${id}"] td`);
  assert.equal(cell("K1").title, "[placeholder goal of K1]\n\nclosed: [placeholder summary]");
  assert.equal(cell("K3").title, "[placeholder goal of K3]\n\ncancelled: [placeholder reason]");
  // while the trial runs (no summary.json yet) a proposed task has only its id and title (plan_amended, since M4)
  const running = T.planPanel({plan: {revision: 2, tasks: [{id: "K3", title: "Cover the empty-input case", state: "pending", owner: null, collaborators: [], depends_on: [], thread: null, goal: null, summary: null}]}, threads: []});
  const k3 = running.querySelector('tr[data-task="K3"] td');
  assert.equal(k3.textContent, "K3 Cover the empty-input case");
  assert.equal(k3.title, "");
});

test("decisions by rule, requests and rule errors are listed; a trial with none has no panel", () => {
  const T = module();
  const d = {decisions_by_rule: {"task.close": {value: "self", refuse: 1, defer: 0}, "plan.amend": {value: "propose", refuse: 0, defer: 1}},
    requests: [{id: "R1", requester: "m2", approver: "manager", rule: "plan.amend", question: "Add K3?", state: "approved", note: null}], rule_errors: []};
  const p = T.decisionsPanel(d);
  assert.match(p.textContent, /task\.close = self: 1 refused/);
  assert.match(p.textContent, /plan\.amend = propose: 1 deferred/);
  assert.match(p.textContent, /R1 m2 asked manager \(plan\.amend\): Add K3\? — approved/);
  assert.equal(T.decisionsPanel({decisions_by_rule: {}, requests: [], rule_errors: []}), null);
});

// ---------- the whole page: index.html, trace2.js, app.js and analysis.js over one schema 2 trial ----------

async function page(trialName, extraEvents = []) {
  const html = readFileSync(new URL("index.html", STATIC), "utf8").replace(/<script[^>]*><\/script>/g, "");
  const {window, document} = parseHTML(html);
  const ev = [...events(trialName), ...extraEvents];
  const s = summary(trialName);
  const trial = {job: "fixture-2", trial: "t1", task: "instance_fixture__alpha-1", title: "Alpha", status: "finished", started_at: ev[0].at,
    duration_sec: s.duration_sec, cost_usd: s.cost_usd, reward: 0, tests: {}, schema: 2, valid: s.valid, validity: s.validity,
    rule_mode: s.rule_mode, rule_modes: s.rule_modes, models: s.models, version: s.version.name, rulebook: "base-1", workers: 2,
    plan_tasks: s.plan.tasks.length, tasks_closed: s.plan.tasks.filter((t) => t.state === "closed").length, mode: "forum", end_reason: s.end_reason};
  const agent = (name, role, extra) => ({name, role, model: null, state: "stopped", cost_usd: 0.01, calls: 1, actions: [], last_text: "", ...extra});
  const detail = {trial, instruction: null, events: ev, next: ev.length, epoch: 0, schema: 2, plan: s.plan,
    threads: ev.filter((e) => e.kind === "thread_opened").map((e) => e.thread),
    agents: [agent("manager", "manager", {state: "finished"}), agent("m1", "member", {role_card: "implementer", tasks: ["K1"], thread: "T2"}), agent("m2", "member", {role_card: "tester", tasks: ["K2"], thread: "T2"})],
    decisions: ev.filter((e) => e.kind === "decision"), decisions_by_rule: {}, requests: [],
    rule_errors: ev.filter((e) => e.kind === "rule_error"), validity: {valid: s.valid, validity: s.validity, infra_reason: s.infra_reason}};
  const runs = {runs: [{job: "fixture-2", name: null, benchmark: "SWE-bench Pro", mode: "forum", version: "v900-fixture", status: "finished",
    counts: {running: 0, passed: 0, not_passed: 1, ungraded: 0, failed: 0}, pending: 0, trials: [trial], earlier: [], cost_usd: s.cost_usd, started_at: ev[0].at}]};
  const store = new Map();
  const context = vm.createContext({window, document, console, JSON, Map, Set, Math, Date, Object, Array, String, Number, Promise, URLSearchParams, setTimeout, clearTimeout, isFinite,
    localStorage: {getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v))},
    location: {hash: "", search: ""}, history: {replaceState() {}, pushState() {}},
    fetch: async (url) => ({ok: true, json: async () => (String(url).startsWith("api/trial?") ? detail : String(url).startsWith("api/runs") ? runs : {})}),
    setInterval: () => 0});
  window.matchMedia = () => ({matches: false, addEventListener() {}});
  for (const f of ["trace2.js", "app.js", "analysis.js"]) vm.runInContext(readFileSync(new URL(f, STATIC), "utf8"), context, {filename: f});
  await vm.runInContext("pollTrials()", context);
  vm.runInContext("select(S.trials[0])", context);
  for (let i = 0; i < 20 && !document.querySelector("#threads .thread"); i++) await new Promise((r) => setTimeout(r, 5));
  return {document, context};
}

test("a schema 2 trial with valid: false shows the invalid banner, the plan, typed threads and manager and member wording", async () => {
  const {document} = await page("trial-rule-error");
  const banner = document.getElementById("t-invalid");
  assert.equal(banner.hidden, false);
  assert.match(banner.textContent, /Invalid trial\. It does not count, whatever its reward/);
  assert.match(banner.textContent, /task\.verify on task\.close: threw/);
  assert.equal(document.getElementById("plan").hidden, false);
  assert.equal(document.querySelectorAll("#plan tbody tr").length, 2);
  const heads = [...document.querySelectorAll("#threads .thread-head .tid")].map((n) => n.textContent);
  assert.deepEqual(heads, ["T1 general", "T2 work"]);
  assert.match(document.getElementById("t-facts").textContent, /Manager moonshotai\/kimi-k3/);
  assert.match(document.getElementById("t-facts").textContent, /Members moonshotai\/kimi-k2\.7-code/);
  assert.doesNotMatch(document.getElementById("t-facts").textContent, /Authority|Workers/);
  const cards = [...document.querySelectorAll("#team .agent .persona")].map((n) => n.textContent);
  assert.deepEqual(cards, ["Plans, assigns and verifies; does not edit files", "implementer · tasks K1", "tester · tasks K2"]);
  assert.ok(document.querySelector("#threads .row.rule-error"), "the rule error is in its thread");
  assert.match(document.getElementById("refusals").textContent, /Rule errors \(1\)/);
});

test("a valid schema 2 trial shows no banner; an unknown kind is a generic row in its thread and the page keeps working", async () => {
  const unknown = {...UNKNOWN, thread: "T2"};
  const {document} = await page("trial-decisions", [unknown]);
  assert.equal(document.getElementById("t-invalid").hidden, true);
  const generic = [...document.querySelectorAll("#threads .row.generic")];
  assert.equal(generic.length, 1);
  assert.match(generic[0].textContent, /vote_cast/);
  assert.equal(document.querySelectorAll("#threads .decision").length, 2, "the refusal and the deferral, in T2");
  assert.equal(document.querySelectorAll("#plan tbody tr").length, 3);
});

test("a schema 2 run's team analysis says manager and members; a legacy run's still says authority and workers", async () => {
  const {document, context} = await page("trial-decisions");
  const task = (schema) => ({job: "j", trial: "t1", task: "instance_fixture__alpha-1", title: "Alpha", status: "finished", reward: 1, schema, threads: 2,
    posts_authority: 1, posts_workers: 2, sent_back: 1, refusals: 1, cost_usd: 0.1, duration_sec: 60, thread_list: [],
    team: [{worker: "m1", role: "implementer", persona: "implementer", title: "alpha", sent_back: 1}, {worker: "m2", role: "tester", persona: "tester", title: "alpha", sent_back: 0}]});
  const run = {job: "j", benchmark: "SWE-bench Pro", planned: 1, authority_model: "moonshotai/kimi-k3", worker_model: "moonshotai/kimi-k2.7-code", faux: false};
  context.__d = {tasks: [task(2)], setup: {commit_policy: "commit"}, run: {...run, version: "v000-base"}};
  vm.runInContext("renderTeams(__d)", context);
  assert.equal(document.getElementById("ta-lede").textContent, "The manager staffed 1 task with 2 members. Every team had an implementer and a tester. The manager sent work back 1 time, in 1 task.");
  assert.match(document.getElementById("ta-setup").textContent, /Managermoonshotai\/kimi-k3.*Membersmoonshotai\/kimi-k2\.7-code.*the manager commits/);
  context.__d = {tasks: [task(undefined)], setup: {commit_policy: "commit"}, run: {...run, rulebook: "base-0"}};
  vm.runInContext("renderTeams(__d)", context);
  assert.match(document.getElementById("ta-lede").textContent, /^The authority staffed 1 task with 2 workers\./);
  assert.match(document.getElementById("ta-setup").textContent, /Authoritymoonshotai\/kimi-k3.*Workersmoonshotai/);
});
