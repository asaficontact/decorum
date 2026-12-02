// Every kernel constant, in one file (02-architecture.md K-5 and section 9). One section per part of the kernel;
// each value is the one the runtime used inline before phase 1 M1 split runtime.ts.

import { join } from "node:path";

// ---- trial and runtime ----

/** The kernel's version, recorded in summary.json as decorum_version. */
export const VERSION = "0.1.0";

/** How many times the authority may be woken after ending its turn (CLI --max-authority-wakes; 02 section 9 MANAGER_WAKES_MAX). */
export const MANAGER_WAKES_MAX = 60;
/** How many times a worker that stops without finish() is nudged before it is marked stopped (the rulebook option member.idle_turns from M4). */
export const WORKER_NUDGES_MAX = 2;

/** The `wait` tool's timeout: the bounds it is clamped to and the default, in seconds. */
export const WAIT_MIN_SEC = 10;
export const WAIT_MAX_SEC = 1800;
export const WAIT_DEFAULT_SEC = 600;

/** A worker's name: lowercase letters, digits and -, starting with a letter, at most 24 characters. */
export const WORKER_NAME_RE = /^[a-z][a-z0-9-]{0,23}$/;

/** How much of an agent's last text is kept for its stop report ("(stopped ...) <last text>"). */
export const LAST_TEXT_MAX_CHARS = 2000;
/** pi's retries of a failed model call. */
export const MODEL_RETRIES_MAX = 4;
/**
 * K-2: an agent's model call from which nothing has streamed (no response start, no text, thinking or tool-call delta)
 * for this many seconds is aborted, counted as a model call whose retries ran out, and the trial is stopped
 * (`infra_invalid`, `model_api`). Idle time, not total: a long call that keeps streaming is not cut by this.
 */
export const MODEL_CALL_IDLE_TIMEOUT_SEC = 600;
/**
 * K-2: the most one model call may take, streaming or not, before it is treated as above. Calls of real trials took at
 * most 336 s (15,656 calls of the base-1 trials of 2026-12-01); a runaway generation that streamed for 31 minutes
 * (element-web, 476,170 characters of one tool call's arguments) is what this ends.
 */
export const MODEL_CALL_MAX_SEC = 900;
/** pi's built-in tools an agent gets unless its spec names others. */
export const AGENT_TOOLS_DEFAULT: readonly string[] = ["read", "bash", "edit", "write", "grep", "find", "ls"];

/** Where isolated worktrees and pi's private agent dir go when no --work-dir is given. */
export const WORK_DIR_DEFAULT = join("/tmp", "decorum-work");
/** Under the work dir: the isolated worktrees, and pi's private agent dir. */
export const WORKTREES_DIR = "worktrees";
export const PI_AGENT_DIR = "pi-agent";

/** Under --out: the forum's event log, the trial's summary, one pi session folder per agent, the EvoMAS layers' files. */
export const FORUM_LOG_FILE = "forum.jsonl";
export const SUMMARY_FILE = "summary.json";
export const SESSIONS_DIR = "sessions";
export const EVOMAS_DIR = "evomas";

// ---- sandbox ----
// The rule-machinery constants (W1.4: sandbox, registry, rule-test harness).

/** F-12: a handler running longer than this is stopped and logged as `rule_error` code `timeout`. */
export const HANDLER_TIMEOUT_MS = 1_000;

/** R-16b: loading one rule file (top-level code plus the factory call) is stopped after this. */
export const RULE_LOAD_TIMEOUT_MS = 2_000;

/** F-13: `refuse` reasons and `notify` texts are truncated to this many characters. */
export const RULE_TEXT_MAX_CHARS = 500;

/** R-13: each `describe` sentence is at most this many characters, checked at load. */
export const DESCRIBE_MAX_CHARS = 200;

/** R-13: a thread type's `description` is at most this many characters. */
export const TYPE_DESCRIPTION_MAX_CHARS = 300;

/** S-9, S-10a to S-10c: history lists in the state view keep at most this many entries (the latest). */
export const STATE_HISTORY_MAX = 200;

// ---- hooks and the state view (W1.3, W1.5) ----

/**
 * The thread type of every thread until M4 (the legacy rulebook has no thread types; `event.thread.type` and
 * `state.threads[id].type`). The one place this name is spelled; the rule-test harness uses it too.
 */
export const LEGACY_THREAD_TYPE = "legacy";

// ---- forum v2 (M4 S0) ----
// Values from 02-architecture.md section 9, 02 section 3 (names), 03 F-23/F-24 (notifications) and
// decorum/prompts/README.md (the TP-10 marker). Later additions go through the integrator.

/** The forum's lead agent and its role in forum mode (D-5; 02 section 3). */
export const MANAGER = "manager";
/** The lead agent's name in the comparison modes (single), kept from before M4 (K-6: comparison modes unchanged). */
export const LEGACY_AUTHORITY = "authority";

/** H-20 `clock.tick`: the kernel raises one tick every this many seconds of trial time (02 section 9). */
export const TICK_SEC = 30;

/** F-23: per (rule, recipient), at most one notification per this many seconds of trial time ... */
export const NOTIFY_MIN_GAP_SEC = 60;
/** ... and at most this many per trial; a notification over either cap is logged with `dropped: true` and counted. */
export const NOTIFY_MAX_PER_TRIAL = 20;

/** R-13: a rulebook declares at most this many thread types. */
export const THREAD_TYPES_MAX = 8;

/** A member's name (02 section 3): lowercase letters, digits and -, starting with a letter, at most 24 characters. */
export const MEMBER_NAME_RE = /^[a-z][a-z0-9-]{0,23}$/;
/** Names a member may not take: the manager's, and `all` and `kernel` (brief section 4 resolution 8). */
export const RESERVED_MEMBER_NAMES: readonly string[] = [MANAGER, "all", "kernel"];
/** Default member names when the plan gives none: m1, m2, ... */
export const memberDefaultName = (n: number): string => `m${n}`;

/** TP-10: the last line of the manager's and each member's system prompt (comparison-mode prompts carry none). */
export const agentMarker = (name: string, role: "manager" | "member"): string => `<!-- decorum-agent: ${name} role: ${role} -->`;
/** Finds the marker anywhere in a system prompt (pi may append text after it): groups 1 name, 2 role. */
export const AGENT_MARKER_RE = /^<!-- decorum-agent: (\S+) role: (manager|member) -->$/m;

// ---- lead mode (Evolver_prompt PLAN section 2) ----
// One agent, `lead`, delegates to subagents with spawn_subagent and message_subagent (modes/lead.ts, tools/lead.ts).

/** The lead agent's name and role in lead mode. */
export const LEAD = "lead";
/** A subagent's name in spawn order: sub-1, sub-2, ... (MEMBER_NAME_RE holds). */
export const subagentName = (n: number): string => `sub-${n}`;
/** The subagents a lead may start in a trial when the rulebook's team.max is null. */
export const LEAD_TEAM_MAX_DEFAULT = 6;
/** A subagent's final text in a tool result is cut to this many characters. */
export const SUBAGENT_REPORT_MAX_CHARS = 20_000;
/** pi's built-in tools of a subagent whose role card says `tools: no_edit`: the default set without edit and write (role.tools' reading). */
export const AGENT_TOOLS_NO_EDIT: readonly string[] = AGENT_TOOLS_DEFAULT.filter((t) => t !== "edit" && t !== "write");
/** The marker line ending the lead's and each subagent's system prompt (the TP-10 format; faux.ts identifies them by it). */
export const leadMarker = (name: string, role: "lead" | "subagent"): string => `<!-- decorum-agent: ${name} role: ${role} -->`;
/** Finds the lead-mode marker anywhere in a system prompt: groups 1 name, 2 role. AGENT_MARKER_RE (forum) never matches it. */
export const LEAD_MARKER_RE = /^<!-- decorum-agent: (\S+) role: (lead|subagent) -->$/m;
