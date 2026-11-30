// Q-MC-1: `api.ts` declares every state view field and helper of S-1 to S-11 (P1 03 section 4).
// This file reads each one through the types; `tsc --noEmit` fails if any is missing. It is type-checked by
// test_contracts.py from a temporary copy at decorum/evolver/contracts/tests/ beside the real kernel/src.
import type { StateView, HookEvents, HookName, RuleFactory } from "../../../kernel/src/api.ts";

export function probe(state: StateView): unknown[] {
	const out: unknown[] = [];
	// S-1
	out.push(state.clock.now, state.clock.started_at, state.clock.elapsed_sec);
	// S-2
	const manager: string = state.manager;
	out.push(manager);
	// S-3
	const l = state.limits;
	out.push(l.usd_per_trial, l.wall_clock_sec, l.spent_usd, l.remaining_usd, l.remaining_sec);
	// S-4
	out.push(state.plan.revision, state.plan.submitted);
	for (const t of Object.values(state.plan.tasks)) {
		out.push(t.id, t.title, t.goal, t.labels, t.owner, t.collaborators, t.depends_on, t.files, t.thread, t.state);
		out.push(t.created_by, t.started_at, t.closed_at, t.closed_by, t.summary, t.evidence, t.reopened);
	}
	// S-5
	for (const m of Object.values(state.members)) {
		out.push(m.name, m.persona, m.state, m.current_task, m.tasks_done, m.tasks_touched, m.files_touched);
		out.push(m.spawned_at, m.last_active_at, m.idle_turns);
		if (m.role_card !== null) out.push(m.role_card.name, m.role_card.tools, m.role_card.thread_types);
	}
	// S-6
	for (const th of Object.values(state.threads)) {
		out.push(th.id, th.type, th.title, th.goal, th.owner, th.participants, th.tasks, th.status, th.posts);
		out.push(th.posts_by, th.last_post_at, th.opened_at);
	}
	// S-7
	for (const u of [state.usage.trial, ...Object.values(state.usage.by_member), ...Object.values(state.usage.by_task)]) {
		out.push(u.usd, u.llm_calls, u.elapsed_sec);
	}
	// S-8
	for (const r of state.requests) out.push(r.id, r.hook, r.requester, r.approver, r.rule, r.opened_at);
	// S-9: `effect`, never `outcome`
	for (const d of state.decisions) {
		const effect: "refuse" | "defer" | "notify" | "route" = d.effect;
		out.push(d.seq, d.at, d.rule, d.hook, effect, d.actor, d.task, d.thread);
	}
	// S-10
	out.push(state.rulebook);
	// S-10a
	for (const p of state.posts("T1")) out.push(p.id, p.author, p.at, p.kind, p.mentions, p.chars);
	// S-10b
	for (const c of state.toolCalls("m1")) {
		out.push(c.seq, c.at, c.tool, c.paths, c.mutating, c.is_error, c.exit_code, c.task, c.command);
	}
	// S-10c
	for (const e of state.effects("task.verify")) out.push(e.seq, e.at, e.hook, e.effect, e.recipients, e.task, e.thread);
	// S-11
	out.push(
		state.task("K1"),
		state.thread("T1"),
		state.member("m1"),
		state.tasksOf("m1"),
		state.dependentsOf("K1"),
		state.openDependencies("K1"),
		state.ownersOfFile("src/a.py"),
		state.minutesSince(state.clock.started_at),
	);
	return out;
}

// Every hook has an event type (20 keys) and the event of a hook names that hook.
type EveryHookHasEvent = { [H in HookName]: HookEvents[H] };
export type Probe = EveryHookHasEvent;

// A rule may return notify from a before hook and allow() from an after hook (MC decisions, CHANGELOG.md).
export const notifyRule: RuleFactory = ({ allow, refuse, notify }) => ({
	key: "probe.notify",
	scope: ["forum"],
	enforcement: "prevented",
	value: { kind: "enum", values: ["off", "on"] },
	default: "off",
	describe: { off: "Probe: nothing.", on: "Probe: refuse and tell the manager." },
	on: {
		"task.close": (_event, state, value) =>
			value === "off" ? allow() : [refuse("Not yet."), notify([state.manager], "A close was refused.")],
		"clock.tick": () => allow(),
	},
});
