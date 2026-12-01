// Kernel constants (P1 02 section 9, K-5). Every kernel constant lives in this file.
//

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
