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
