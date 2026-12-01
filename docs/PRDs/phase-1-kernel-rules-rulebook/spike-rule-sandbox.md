# Spike: the rule sandbox (M1, R-16b to R-16e)

Half-day spike that opens milestone M1 (`05-implementation-plan.md`, M1 "Starts with a spike"). The question
was whether the loading path of R-16b and R-16c works on Node 24 in a task image, and what pi reports for a
failed `bash` command (S-10b). Run on 2026-11-30/12-01.

**Verdict.** `node:vm` meets R-16b, R-16c and R-16d on Node 24.21.0 (glibc and musl) and on Node 22.22.3.
M1 builds `sandbox.ts` on `vm`, with the design in "Recommendation" below. The worker-thread fallback (R-16e)
is not needed for the stated requirements. Three things the spec does not yet say turned out to be
necessary: `microtaskMode: "afterEvaluate"`, a process-level `unhandledRejection` guard, and passing nothing
but strings across the boundary. There is one gap `vm` cannot close, memory exhaustion, described under Q5
together with the decision it needs.

## Environment

| Where | Node | How |
|---|---|---|
| Task image, glibc | 24.21.0 linux-arm64 | `debian:bookworm-slim` + the adapter's install step reproduced exactly: `NODE_VERSION = "24.21.0"`, official tarball from `nodejs.org/dist` untarred into `/opt/decorum/node` (`decorum_pier/agent.py`). The runtime's `node_modules` was mounted at `/opt/decorum/deps/node_modules`, the adapter's path. Dockerfile in appendix A. |
| Task image, musl | 24.21.0 linux-arm64-musl | `alpine:3.20` + `libstdc++` + the unofficial musl tarball, as the adapter does on Alpine. |
| Dev and test | 22.22.3 darwin-arm64 | `~/.nvm/versions/node/v22.22.3`. |

These images reproduce the adapter's install step but are not built by Pier and are not a real SWE task
image. The Node binary, its path and the libc variants are the ones the adapter uses. All timings come from
Docker Desktop on Apple Silicon, so read them as orders of magnitude.

## Q1: load a TypeScript rule file from text into a vm context

**Method.** We loaded all 20 rule files of `decorum/evolver/contracts/fixtures/v900-fixture/rules/` as text
with the prototype `sandbox.mjs` (appendix B), and also some deliberately bad files.

**How the types are stripped.** We use `stripTypeScriptTypes(text, { mode: "strip" })` from `node:module`. It
exists on both 22.22.3 and 24.21.0 and is backed by the amaro that ships inside Node, so no dependency is
needed. Strip mode replaces types with spaces, so every position is kept. `import type …` lines become
blank. Syntax that cannot be stripped (R-11) throws `ERR_UNSUPPORTED_TYPESCRIPT_SYNTAX`, for example "TypeScript
enum is not supported in strip-only mode", and that error becomes the load error. Both versions print one
`ExperimentalWarning: stripTypeScriptTypes is an experimental feature`, and the kernel should filter that
single warning.

**Exports.** `vm.SourceTextModule` is `undefined` on both versions unless Node runs with
`--experimental-vm-modules`, and the adapter runs `node main.ts` without flags. So we did not use modules.
The loader works as R-16b says, with one detail made precise:

1. Strip the types.
2. Match the final statement `/export\s+default\s+([A-Za-z_$][\w$]*)\s*;?\s*$/` and replace it with
   `return <name>;`.
3. Wrap the result in `(function () { "use strict"; … \n})()`. The wrapper opens on line 1 with no
   newline, so line numbers in errors match the `.ts` file. `"use strict"` keeps module semantics, so writes
   to frozen objects throw.
4. Evaluate `__declare(<wrapped>)` as a `vm.Script` with the load timeout. The top-level code, and then the
   factory, both run inside that one timed script. `__declare` is a prelude function that calls the factory
   with in-context effect constructors and returns the declaration as a JSON string.

The function wrapper also gives each file its own scope, so two files that both declare `const rule` do not
collide. A bare `vm.Script` would put both at global lexical scope.

**Results (identical on all three platforms).**

| Case | Result |
|---|---|
| 20 fixture rules | 20/20 load; declarations read back correctly |
| Factory throws on line 3 | load error `throws.ts: boom at line 3` |
| `enum` | load error `ERR_UNSUPPORTED_TYPESCRIPT_SYNTAX …` |
| `export { rule as default }` | load error (the last statement must be `export default <name>;`) |
| An extra `export const` | load error `Unexpected token 'export'` |
| A value `import` | load error `Cannot use import statement outside a module` |
| Load cost | first file 30–80 ms (the strip engine initialises once), then about 2 ms per file (2.8 ms on musl) |

## Q2: handler calls with a timeout; infinite loops

**Method.** Each handler runs through a precompiled `vm.Script("__call()")` with `{ timeout: 1000 }`. The
host writes the call's input as one JSON string into the context slot `__in`. The prelude parses it inside
the context, deep-freezes it, calls the handler, and returns `"R" + JSON.stringify(effect)` or
`"E" + message`. The rows below come from `spike.mjs` (appendix C). Cases that would hang or kill the host ran
in child processes (`spike-child.mjs`).

| Case | Node 24 (glibc and musl) and Node 22 |
|---|---|
| Handler `for (;;) {}` | `timeout` after 1.00 s; the same context answers the next call normally |
| Top-level `for (;;) {}` in the file | load error `timeout` after 1.00 s |
| Loop in the factory body | load error `timeout` after 1.00 s |
| Catastrophic regex `/^(a+)+$/` | `timeout` after 1.00 s (V8 interrupts irregexp) |
| `Atomics.wait` forever (Atomics allowed only for this test) | `timeout` after 1.06 s |
| Unbounded recursion | `threw`: `Maximum call stack size exceeded` |
| Microtask loop `const f = () => Promise.resolve().then(f)` with `afterEvaluate` | `timeout` after 1.01 s |
| The same microtask loop with the default microtask mode | **the host hangs**: `runInContext` returns, then the loop runs forever on the host's queue |
| A context function called directly from the host (`f()`) | **the host hangs**: a timeout applies only to a script run with `timeout` |
| Return value with a looping getter, `toJSON`, or a looping `Proxy` | runs inside the context during `JSON.stringify`: `timeout`. `toJSON` output is what is copied |
| `throw { get message() { for (;;) {} } }` | caught inside the context; the getter runs under the timeout, so `timeout` |
| `async` handler | returns a Promise, which copies out as `{}`. The host's shape check turns it into `rule_error` |
| `Promise.reject(...)` left unhandled (`afterEvaluate`, no guard) | **the host process exits with code 1** on the next turn of the event loop |
| The same, with the rejection guard | guard catches it (3 of 3 kinds: `Promise.reject`, a throwing `async` IIFE, `import()`); host survives |

Conclusions for R-16c and R-16d:

- The handler is called by a script inside the context, as R-16c already says. The host must never call a
  context function, read a property of a value a rule built, or `instanceof` such a value. Each of these runs
  rule code with no timeout. The prototype classifies errors with `util.types.isNativeError`,
  `util.types.isProxy` and own data descriptors only.
- `microtaskMode: "afterEvaluate"` is required. Without it, promise jobs escape the timeout.
- V8 tracks promise rejections for the whole isolate, so a rule can crash the trial with an unhandled
  rejection even under `afterEvaluate`. The kernel installs one `process.on("unhandledRejection")` guard. The
  guard recognises a promise from a rule's realm by walking its prototype chain against each context's
  `Promise.prototype`, using identity checks only and skipping proxies. It logs `rule_error` for that rule
  (code `threw`) and rethrows any other rejection, which keeps Node's default behaviour. The base runtime
  installs no such handler today.

**Overhead per call** (µs; `spike.mjs` and `bench-breakdown.mjs`):

| | Node 24 glibc | Node 24 musl | Node 22 macOS |
|---|---|---|---|
| `runInContext` without timeout | 0.4–0.7 | 0.6 | 0.3–1.4 |
| `runInContext` with `timeout` (a watchdog thread per call) | 90–220 | 350–460 | 120–160 |
| Full sandbox call, `task.files`, 5.8 KB state | 180 | 1,020 | 370 |
| Full sandbox call, 24 KB state (200 posts) | 350 | 1,610 | 1,080 |
| Context creation + prelude + freeze | 1.8 ms, ~0.15–0.2 MB RSS each | 6.4 ms | 1.8 ms |

The cost of a call is the watchdog thread plus serialising the state. Parsing and deep-freezing a 22 KB state
inside the context takes about 225 µs. At the planned call volume, a few thousand handler calls per trial,
this is 1 to 5 s of CPU per trial, which is small next to model latency. If it ever matters, three changes
help: serialise the state once per `raise` rather than once per handler; give the state view lazily parsed
sections (most handlers read two fields); or use one shared context with one timed script per `raise`, which
gives up isolation between rules, so we do not recommend it now.

## Q3: what pi reports for a `bash` command that exits non-zero

**Source.** In `pi-coding-agent@0.85.1` `dist/core/tools/bash.js`, a non-zero exit **throws**
`new Error(output + "\n\nCommand exited with code N")`. In `pi-agent-core@0.85.1` `dist/agent-loop.js`, the
thrown error becomes `{ content: [{ type: "text", text: message }], details: {} }` with `isError: true`.
`exitCode === null`, meaning the shell itself was killed by a signal, counts as success.

**Run.** We ran a faux session with the real `createAgentSession`, the `bash` tool, and an extension
`tool_result` listener (`pi-bash-exit.mjs`, appendix E). The output was identical on Node 22.22.3 and on
Node 24.21.0 in the task image:

| Command | `isError` | Text | `details` |
|---|---|---|---|
| `echo out; echo err >&2; exit 3` | `true` | `out\nerr\n\n\nCommand exited with code 3` | `{}` |
| `false` | `true` | `(no output)\n\nCommand exited with code 1` | `{}` |
| `exit 0` | `false` | `(no output)` | `undefined` |
| `kill -9 $$` (the shell killed by a signal) | `false` | `(no output)` | `undefined` |
| `sh -c 'kill -9 $$'; echo after` | `false` | `…Killed…\nafter\n` (bash's exit status is 0) | `undefined` |

From the source, not run: a timeout gives `isError: true` with the text `…Command timed out after N seconds`;
an abort gives `…Command aborted`.

Answers for S-10b and H-18:

- A non-zero exit does set `is_error`. The extension `tool_result` event and the `toolResult` message both
  carry `isError: true`.
- pi gives the exit code only as text. `details` is `{}` on error, so even the truncation details are lost. The
  kernel derives `exit_code` like this: when `isError`, match `/\n?Command exited with code (\d+)$/` against
  the end of the text, which gives N, or `null` for a timeout or abort. When the call is not an error, use `0`.
  pi appends the trailer after the output and after any truncation note, so a command cannot fake it on an
  error result. The kernel parses it only when `isError` is true.
- Caveat for the S-10b wording: a shell killed by a signal looks like success (`is_error: false`, no code).

## Q4: Node 22.22.3 (dev and test)

Every Q1 and Q2 result is the same on 22.22.3. `stripTypeScriptTypes` (from 22.13), `vm.constants.DONT_CONTEXTIFY`
(from 22.8), `microtaskMode` and `codeGeneration` are all present. There are two differences:

- **Globals.** A fresh context on 24 also has `Float16Array`, `DisposableStack`, `AsyncDisposableStack` and
  `SuppressedError`. An allow-list handles this without change; tests that list the globals must accept both
  sets.
- **Timings.** Different, as the table shows.

Node flags can add globals to every context: `--expose-gc` adds a `gc` that cannot be deleted. The prototype
fails closed and refuses to load when a global that is not on the allow-list cannot be removed. Tests must not
run the kernel with such flags.

## Q5: the worker-thread fallback (R-16e), and the memory gap

`vm` failed no stated requirement. It does have one gap: **it has no memory limit**. A handler that loops while
allocating is stopped at 1 s, but by then RSS has grown by 0.1 GB (macOS), 0.45 GB (glibc) or 2 GB (musl).
With `--max-old-space-size=512`, the whole kernel process aborts (`FATAL ERROR: Reached heap limit`, SIGABRT)
before the timeout fires.

We prototyped the fallback anyway, for comparison (`worker-fallback.mjs`, appendix D). One worker holds all the
rule contexts, using the same `sandbox.mjs`, with `resourceLimits: { maxOldGenerationSizeMb: 256 }`. The kernel
thread calls it synchronously with `postMessage`, `Atomics.wait(flag, 0, 0, 1000)` and `receiveMessageOnPort`.
When no reply arrives, the kernel calls `terminate()` and starts a new worker, which reloads the rules while
the kernel thread blocks waiting for it to be ready.

| | In-process `vm` | Worker, kernel-side timeout only | Worker + vm timeout inside |
|---|---|---|---|
| Infinite loop | `timeout` at 1.00 s | `timeout` at 1.09–1.20 s + restart | `timeout` at 1.00 s, no restart |
| Allocation bomb | process RSS +0.1–2 GB; aborts under a heap cap | worker OOM; kernel unaffected; restart | same |
| Restart, 23 rules | n/a | 65–330 ms | 70–260 ms |
| Per call, 5.8 KB state | 180–1,020 µs | 300–450 µs | 410–820 µs |
| Per call, 24 KB state | 350–1,610 µs | 930–1,210 µs | 1,040–1,870 µs |
| Complexity | low | synchronous protocol, restart and reload, attribution if the worker dies between calls | same, plus two timeouts |

Per-call cost is about the same, because serialising the state dominates both. The worker adds memory
isolation in exchange for a restart path and a harder-to-debug protocol. The rule file contract is the same
either way, as R-16e says.

**Decision for the plan.** Keep `vm` in M1. Make "memory exhaustion by a rule is not contained in phase 1; it
ends the trial as a crash" an explicit, tested statement next to R-16d, unless the team wants that
containment, in which case `sandbox.ts` switches to the worker variant behind the same interface. The Evolver
writes rules and the check gate runs a smoke trial, so a rule that allocates without bound is a bug the gate
can catch, not a likely attack.

## What a hostile rule can reach (input for R-16's hostile-input tests)

Each probe ran inside a sandboxed handler on all three platforms:

| Probe | Result |
|---|---|
| `process`, `require`, `fetch`, `setTimeout`, `structuredClone`, `Date`, `eval`, `Function`, `Math.random`, `console`, `WebAssembly`, `Intl`, `SharedArrayBuffer` | all `undefined` |
| Non-standard globals left | only the prelude's `__in`, `__declare`, `__call`, which are non-configurable; overwriting `__call` throws |
| `this` at top level | `undefined` (strict wrapper) |
| `(() => {}).constructor("return 1")()`, `globalThis.constructor.constructor(...)`, the async and generator function constructors | `EvalError: Code generation from strings disallowed for this context` |
| `import("node:fs")` | rejects: "A dynamic import callback was not specified." (and the guard catches the rejection) |
| `Object.prototype.x = 1`, `Array.prototype.includes = …`, `Error.prepareStackTrace = …` | `TypeError`: the intrinsics are frozen |
| Mutating `event` or `state` | `TypeError`: deep-frozen inside the context |

**Why the design matters.** Naive setups each failed one of these probes on both Node versions:

| Setup | Probe | Result |
|---|---|---|
| `vm.createContext({})` | `this.constructor.constructor("return typeof process")()` | `"object"`: **escape**. The context object is a host object, so its constructor is the host's `Function` |
| Host function placed in the context, even with `codeGeneration.strings: false` | `allow.constructor("return process.version")()` | `v24.21.0`: **escape**. The host realm's `Function` ignores the context's code-generation setting |
| Host object (`state`) placed in the context | `state.constructor.constructor("return process.pid")()` | a pid: **escape** |
| `vm.constants.DONT_CONTEXTIFY` + `codeGeneration.strings: false` | `this.constructor.constructor("return 1")()` | `EvalError`: safe |
| `Object.create(null)` as the context object | same | `EvalError`: safe, but 1.2–2x slower per call than `DONT_CONTEXTIFY` |

So: **no host object or function may ever enter a context.** That rules out effect constructors, the state
view, state helpers, and an `EffectConstructors` object built in the kernel. All of these are prelude source
evaluated inside the context, and data crosses only as JSON strings. "Structured-cloned" in the task wording
is not enough on its own: an object created by the host's `structuredClone` is still a host object. The data
has to be created inside the context, which here means `JSON.parse` running in the context. R-16c already
says this ("plain data created inside the context").

**Determinism notes for R-10.** `Intl` is removed because `new Intl.DateTimeFormat().format()` reads the
clock and locale data differs between ICU builds. `String.prototype.localeCompare` and `toLocaleString`
remain and depend on ICU, so the R-10 static check could reject them. `WeakRef` and `FinalizationRegistry`
(which expose garbage collection timing) and `Atomics` and `SharedArrayBuffer` (blocking) are removed. With
`Date` gone, the prelude keeps its own `Date.parse` so that `state.minutesSince` works.

Suggested hostile-input tests, one fixture rule each, asserting `rule_error`/`timeout` or a load error and
that the trial continues: handler loop; top-level loop; factory loop; microtask loop; unhandled rejection;
looping getter, `toJSON` and `Proxy` in the return value; a thrown object with a looping getter; the
`constructor.constructor` probes; `import()`; prototype pollution; mutating event or state; an `async`
handler; a return value with a function field (which is dropped); an allocation bomb (whose expected outcome
depends on the Q5 decision).

## Recommendation for `sandbox.ts` (W1.4)

1. **Load.** `stripTypeScriptTypes(text, { mode: "strip" })`; rewrite the trailing `export default <name>;` to
   `return <name>;` inside a strict function wrapper that opens on line 1; run `__declare(<wrapper>)` as a
   `vm.Script` under `LOAD_TIMEOUT` (1,000 ms). Put any syntax error, strip error, timeout or factory throw in
   one `RuleLoadError` that names the file. Filter the one `ExperimentalWarning`.
2. **Context.** Create one per rule file with
   `vm.createContext(vm.constants.DONT_CONTEXTIFY, { codeGeneration: { strings: false, wasm: false }, microtaskMode: "afterEvaluate" })`.
   Then run the prelude (effect constructors, state view and S-11 helpers over plain data, deep-freeze,
   `__declare`, `__call`, and a captured `Date.parse`). Then delete every global not on the allow-list, fail
   closed if one cannot be deleted, delete `Math.random`, and freeze every intrinsic, including
   `Function.prototype`. One context per rule means any tampering with the prelude only harms that rule, and
   errors are attributed to it.
3. **Call.** Write the host-side JSON of `{ hook, event, state, value }` into `__in`. Run the precompiled
   `__call()` script with `timeout: HANDLER_TIMEOUT_MS`. Accept only a string back, then `JSON.parse` it and
   validate the shape on the host (F-11, F-13). Classify errors without touching objects the rule built. Call
   `describe(value)` functions (R-13) the same way.
4. **Guard.** Install one `unhandledRejection` handler that attributes promises from rule realms to their rule
   and rethrows all others.
5. **Testing harness.** `loadRuleFile` (testing.ts) returns a `Rule` whose handlers are host wrappers around
   `call`. `loadRule(factory)` runs the factory natively, outside the sandbox, so rule tests must use
   `loadRuleFile` at least once per rule, as testing.ts says.
6. **S-10b.** Parse `exit_code` from the error trailer as described in Q3.

---

## Appendix: reproduction

Scratch location used: `/private/tmp/claude-501/m1-spike/`. To run the spike:

```sh
docker build -t m1spike-task -f Dockerfile.task .        # and Dockerfile.alpine -> m1spike-alpine
F=<repo>/decorum/evolver/contracts/fixtures/v900-fixture/rules
docker run --rm -v $PWD:/spike:ro -v $F:/rules:ro m1spike-task /opt/decorum/node/bin/node /spike/spike.mjs /rules
docker run --rm -v $PWD:/spike:ro -v $F:/rules:ro m1spike-task /opt/decorum/node/bin/node /spike/worker-fallback.mjs /rules
docker run --rm -v <repo>/base_forum/runtime/node_modules:/opt/decorum/deps/node_modules:ro -v $PWD:/spike:ro \
  m1spike-task /opt/decorum/node/bin/node /spike/pi-bash-exit.mjs /opt/decorum/deps/node_modules
~/.nvm/versions/node/v22.22.3/bin/node spike.mjs $F     # and the other scripts, the same way, on Node 22
```

### A. Task-image emulation

<details><summary>Dockerfile.task, Dockerfile.alpine</summary>

```dockerfile
# ===== Dockerfile.task =====
# Emulates the Decorum Pier adapter's build-time install (base_forum/pier_adapter/decorum_pier/agent.py):
# Node 24.21.0 official linux tarball into /opt/decorum/node on a Debian task image.
FROM debian:bookworm-slim
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
RUN apt-get -o Acquire::Retries=3 update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends ca-certificates curl xz-utils git >/dev/null
RUN arch=$(uname -m); case $arch in x86_64) a=x64;; aarch64|arm64) a=arm64;; esac; \
    mkdir -p /opt/decorum/node && curl -fsSL https://nodejs.org/dist/v24.21.0/node-v24.21.0-linux-$a.tar.xz | tar -xJ -C /opt/decorum/node --strip-components=1 && /opt/decorum/node/bin/node --version
# ===== Dockerfile.alpine =====
FROM alpine:3.20
RUN apk add --no-cache curl xz libstdc++ ca-certificates >/dev/null
RUN arch=$(uname -m); case $arch in x86_64) a=x64;; aarch64|arm64) a=arm64;; esac; \
    mkdir -p /opt/decorum/node && curl -fsSL https://unofficial-builds.nodejs.org/download/release/v24.21.0/node-v24.21.0-linux-$a-musl.tar.xz | tar -xJ -C /opt/decorum/node --strip-components=1 && /opt/decorum/node/bin/node --version
```

</details>

### B. sandbox.mjs (the prototype of sandbox.ts)

<details><summary>sandbox.mjs</summary>

```js
// Spike prototype of kernel/src/sandbox.ts (R-16b, R-16c). Plain JS so it runs unchanged on Node 22 and 24.
//
// One vm context per rule file. The host never passes an object into a context: inputs go in as JSON
// strings, outputs come back as JSON strings, and everything a rule touches (effect constructors, the state
// view and its helpers, the deep-freeze) is built by PRELUDE source evaluated inside the context.
import vm from "node:vm";
import { stripTypeScriptTypes } from "node:module";
import { types } from "node:util";

export const HANDLER_TIMEOUT_MS = 1000;
export const LOAD_TIMEOUT_MS = 1000;

// The allow-list of globals a rule sees (R-16b): deterministic ECMAScript built-ins. Everything else a fresh
// context carries is deleted: the R-10 identifiers (eval, Function, Date; Math.random separately), V8 extras
// (console, WebAssembly, Intl, WeakRef, FinalizationRegistry, SharedArrayBuffer, Atomics,
// AsyncDisposableStack) and anything a V8 flag injects (e.g. `gc` under --expose-gc).
export const ALLOW = ["Object", "Array", "Number", "Boolean", "String", "Symbol", "BigInt", "Promise", "RegExp", "JSON", "Math", "Reflect", "Proxy",
  "Map", "Set", "WeakMap", "WeakSet", "Iterator", "ArrayBuffer", "DataView", "Int8Array", "Uint8Array", "Uint8ClampedArray", "Int16Array", "Uint16Array",
  "Int32Array", "Uint32Array", "Float16Array", "Float32Array", "Float64Array", "BigInt64Array", "BigUint64Array", "Error", "AggregateError", "EvalError",
  "RangeError", "ReferenceError", "SyntaxError", "TypeError", "URIError", "SuppressedError", "DisposableStack", "globalThis", "undefined", "NaN", "Infinity",
  "isFinite", "isNaN", "parseFloat", "parseInt", "decodeURI", "decodeURIComponent", "encodeURI", "encodeURIComponent", "escape", "unescape"];

// V8 tracks promise rejections per isolate, so a promise a rule rejects and drops reaches the host's
// 'unhandledRejection' (default: crash the process), even with microtaskMode "afterEvaluate". The guard
// recognises a rule-realm promise by its prototype chain (identity checks only; it never calls rule code).
const ruleProtos = new WeakMap(); // a context's Promise.prototype -> rule file
export const asyncRuleErrors = [];
let guardInstalled = false;
function ruleOf(promise) {
  let p = promise;
  for (let i = 0; i < 64 && p !== null && typeof p === "object" && !types.isProxy(p); i++) {
    p = Object.getPrototypeOf(p);
    if (ruleProtos.has(p)) return ruleProtos.get(p);
  }
  return null;
}
export function installRejectionGuard() {
  if (guardInstalled) return;
  guardInstalled = true;
  process.on("unhandledRejection", (reason, promise) => {
    const file = ruleOf(promise);
    if (file === null) throw reason; // not a rule's: keep Node's default (crash)
    asyncRuleErrors.push(file); // the kernel would log rule_error (code threw) for this rule
  });
}

// Evaluated inside the context before any rule code. Captures what it needs in closures, then locks the
// globals the host calls and freezes every intrinsic, so rule code cannot tamper with them.
const PRELUDE = `
"use strict";
(() => {
  const g = globalThis;
  const { parse, stringify } = JSON;
  const { freeze, isFrozen, getOwnPropertyNames, defineProperty, getPrototypeOf } = Object;
  const deepFreeze = (o) => {
    if (o === null || (typeof o !== "object" && typeof o !== "function") || isFrozen(o)) return o;
    freeze(o);
    for (const k of Reflect.ownKeys(o)) { const d = Reflect.getOwnPropertyDescriptor(o, k); if ("value" in d) deepFreeze(d.value); }
    return o;
  };
  const effects = freeze({
    allow: () => ({ effect: "allow" }),
    refuse: (reason) => ({ effect: "refuse", reason: String(reason) }),
    defer: (approver, question) => ({ effect: "defer", approver: String(approver), question: question === undefined ? null : String(question) }),
    notify: (agents, text) => ({ effect: "notify", agents: typeof agents === "string" ? [agents] : [...agents].map(String), text: String(text) }),
    route: (r) => ({ effect: "route", deliver: [...r.deliver].map(String), queue: [...r.queue].map(String) }),
  });
  // A subset of the S-11 helpers, over plain data: enough to run the fixture rules. Date is removed from
  // the rule's scope (R-10), so the prelude keeps its own Date.parse for minutesSince.
  const parseIso = Date.parse;
  const stateView = (d) => {
    const tasks = () => Object.values(d.plan.tasks);
    d.task = (id) => d.plan.tasks[id] ?? null;
    d.thread = (id) => d.threads[id] ?? null;
    d.member = (name) => d.members[name] ?? null;
    d.posts = (id) => d.posts_by_thread?.[id] ?? [];
    d.toolCalls = (m) => d.tool_calls_by_member?.[m] ?? [];
    d.effects = (k) => d.effects_by_rule?.[k] ?? [];
    d.tasksOf = (n) => tasks().filter((t) => t.owner === n);
    d.dependentsOf = (id) => tasks().filter((t) => t.depends_on.includes(id));
    d.openDependencies = (id) => (d.task(id)?.depends_on ?? []).map(d.task).filter((t) => t && t.state !== "closed" && t.state !== "cancelled");
    d.ownersOfFile = () => [];
    d.minutesSince = (time) => (parseIso(d.clock.now) - parseIso(time)) / 60000;
    return deepFreeze(d);
  };
  const errText = (e) => { try { return (typeof e === "object" && e !== null ? String(e.message) : String(e)).slice(0, 500); } catch { return "unprintable error"; } };
  let rule = null;
  const lock = (name, fn) => defineProperty(g, name, { value: fn, writable: false, enumerable: false, configurable: false });
  // __in is the one slot the host writes (a JSON string) before running a call script.
  defineProperty(g, "__in", { value: "", writable: true, enumerable: false, configurable: false });
  lock("__declare", (factory) => {
    try {
      if (typeof factory !== "function") return "Edefault export is not a function";
      rule = factory(effects);
      const on = rule.on ?? {};
      return "R" + stringify({ key: rule.key, scope: rule.scope, enforcement: rule.enforcement, value: rule.value, default: rule.default,
        describe: typeof rule.describe === "function" ? "<function>" : rule.describe, on: Object.keys(on).filter((h) => typeof on[h] === "function") });
    } catch (e) { return "E" + errText(e); }
  });
  lock("__call", () => {
    try {
      const { hook, event, state, value } = parse(g.__in);
      const out = rule.on[hook](deepFreeze(event), stateView(state), deepFreeze(value));
      const json = stringify(out === undefined ? null : out);
      return "R" + (json === undefined ? "null" : json);
    } catch (e) { return "E" + errText(e); }
  });
})();
`;

const FREEZE = (allow) => `
"use strict";
(() => {
  const allow = new Set(${JSON.stringify(allow)});
  for (const n of Object.getOwnPropertyNames(globalThis)) if (!allow.has(n) && !n.startsWith("__")) try { delete globalThis[n]; } catch {}
  // Fail closed: a V8 flag can add a global that cannot be deleted (--expose-gc adds a non-configurable gc).
  const left = Object.getOwnPropertyNames(globalThis).filter((n) => !allow.has(n) && !n.startsWith("__"));
  if (left.length) throw new Error("non-allow-listed globals cannot be removed: " + left.join(", "));
  delete Math.random;
  const seen = new Set();
  const walk = (o) => {
    if (o === null || (typeof o !== "object" && typeof o !== "function") || seen.has(o)) return;
    seen.add(o); Object.freeze(o);
    for (const k of Reflect.ownKeys(o)) { const d = Reflect.getOwnPropertyDescriptor(o, k); if ("value" in d) walk(d.value); else { walk(d.get); walk(d.set); } }
    walk(Object.getPrototypeOf(o));
  };
  for (const k of Object.getOwnPropertyNames(globalThis)) if (!k.startsWith("__") && k !== "globalThis") walk(globalThis[k]);
  // Function.prototype is reachable from any function even with Function removed.
  walk(Object.getPrototypeOf(() => {}));
})();
`;

/** Turn a rule file's text into a script that evaluates to its default export (R-16b). */
export function toScript(text) {
  const js = stripTypeScriptTypes(text, { mode: "strip" }); // keeps positions: types become spaces
  const m = /export\s+default\s+([A-Za-z_$][\w$]*)\s*;?\s*$/.exec(js);
  if (!m) throw new Error("the last statement must be `export default <name>;` (R-10)");
  // The wrapper opens on line 1 with no newline, so error line numbers match the .ts file.
  return `(function () { "use strict"; ${js.slice(0, m.index)}return ${m[1]};\n})()`;
}

/** The only safe way to classify what runInContext threw: never call into a value the rule may have built. */
function classify(e) {
  if (!types.isNativeError(e) || types.isProxy(e)) return { code: "threw", message: "non-error thrown" };
  const d = Object.getOwnPropertyDescriptor(e, "code");
  if (d && "value" in d && d.value === "ERR_SCRIPT_EXECUTION_TIMEOUT") return { code: "timeout", message: "timed out" };
  const m = Object.getOwnPropertyDescriptor(e, "message");
  return { code: "threw", message: m && "value" in m && typeof m.value === "string" ? m.value.slice(0, 500) : "error" };
}

export function contextOptions(extra = {}) {
  return { codeGeneration: { strings: false, wasm: false }, microtaskMode: "afterEvaluate", ...extra };
}

/**
 * Load one rule file from text. Returns { decl, call(hook, event, state, value) } or throws a load error.
 * opts.contextify: "dont" (vm.constants.DONT_CONTEXTIFY, default) | "null" (Object.create(null)).
 */
export function loadRule(text, filename, opts = {}) {
  const ctxOpts = contextOptions(opts.contextOptions);
  const ctx = opts.contextify === "null" ? vm.createContext(Object.create(null), ctxOpts) : vm.createContext(vm.constants.DONT_CONTEXTIFY, ctxOpts);
  vm.runInContext(PRELUDE, ctx, { filename: "prelude.js" });
  vm.runInContext(FREEZE(opts.allow ?? ALLOW), ctx, { filename: "freeze.js" });
  ruleProtos.set(vm.runInContext("Promise.prototype", ctx), filename);
  if (opts.guard !== false) installRejectionGuard();
  let src;
  try { src = toScript(text); } catch (e) { throw new Error(`${filename}: ${e.code ?? ""} ${e.message.split("\n")[0]}`); }
  const run = (code, file, timeout) => {
    try { return vm.runInContext(code, ctx, { filename: file, timeout }); }
    catch (e) { const c = classify(e); throw Object.assign(new Error(`${filename}: ${c.code}: ${c.message}`), { kind: c.code }); }
  };
  // Top-level code runs here, under the load time limit; then the factory runs, also under it.
  const result = run(`__declare(${src})`, filename, opts.loadTimeout ?? LOAD_TIMEOUT_MS);
  if (typeof result !== "string" || result[0] !== "R") throw new Error(`${filename}: ${typeof result === "string" ? result.slice(1) : "bad declaration"}`);
  const decl = JSON.parse(result.slice(1));
  const callScript = new vm.Script("__call()", { filename: `${filename}#call` });
  const timeout = opts.handlerTimeout === null ? undefined : (opts.handlerTimeout ?? HANDLER_TIMEOUT_MS); // null: no vm timeout (worker variant)
  return {
    decl, ctx,
    call(hook, event, state, value) {
      ctx.__in = JSON.stringify({ hook, event, state, value });
      let r;
      try { r = callScript.runInContext(ctx, { timeout }); } catch (e) { return { error: classify(e) }; }
      if (typeof r !== "string") return { error: { code: "threw", message: "bad result" } };
      if (r[0] === "E") return { error: { code: "threw", message: r.slice(1) } };
      return { effect: JSON.parse(r.slice(1)) }; // the host then validates the shape (F-11, F-13)
    },
  };
}
```

</details>

### C. spike.mjs and spike-child.mjs (Q1, Q2, hostile probes, overhead)

<details><summary>spike.mjs, spike-child.mjs</summary>

```js
// ===== spike.mjs =====
// Spike Q1, Q2, hostile reach and overhead. Usage: node spike.mjs <fixture rules dir>
// Cases that would hang or crash the host run in a child process (spike-child.mjs) with a kill timer.
import { readdirSync, readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";
import { performance } from "node:perf_hooks";
import vm from "node:vm";
import { loadRule } from "./sandbox.mjs";

process.removeAllListeners("warning"); // the one ExperimentalWarning from stripTypeScriptTypes
const here = dirname(fileURLToPath(import.meta.url));
const rulesDir = process.argv[2];
const out = (k, v) => console.log(`${k.padEnd(44)} ${typeof v === "string" ? v : JSON.stringify(v)}`);
console.log(`# node ${process.version} ${process.platform}-${process.arch}`);

// ---------- fixtures ----------
const now = "2026-11-30T12:00:00.000Z";
const task = (id, owner, files = []) => ({ id, title: id, goal: "", labels: [], owner, collaborators: [], depends_on: [], files, thread: "T1", state: "in_progress", created_by: "manager", started_at: now, closed_at: null, closed_by: null, summary: null, evidence: null, reopened: 0 });
function makeState(posts = 0) {
  const members = {}, tasks = {};
  for (let i = 1; i <= 6; i++) {
    members[`m${i}`] = { name: `m${i}`, role_card: null, persona: "", state: "working", current_task: `K${i}`, tasks_done: [], tasks_touched: [`K${i}`], files_touched: [], spawned_at: now, last_active_at: now, idle_turns: 0 };
    tasks[`K${i}`] = task(`K${i}`, `m${i}`, i === 1 ? ["src/**"] : []);
  }
  const postsMeta = Array.from({ length: posts }, (_, i) => ({ id: `P${i}`, author: `m${(i % 6) + 1}`, kind: "note", at: now, mentions: [], reply_to: null }));
  return {
    clock: { now, started_at: "2026-11-30T11:00:00.000Z", elapsed_sec: 3600 }, manager: "manager",
    limits: { usd_per_trial: 10, wall_clock_sec: 7200, spent_usd: 1, remaining_usd: 9, remaining_sec: 3600 },
    plan: { revision: 1, submitted: true, tasks }, members,
    threads: { T1: { id: "T1", type: "work", title: "t", goal: "", owner: "manager", participants: ["manager", "m1"], tasks: ["K1"], status: "open", posts, posts_by: {}, last_post_at: now, opened_at: now } },
    usage: { trial: { usd: 1, llm_calls: 10, elapsed_sec: 3600 }, by_member: {}, by_task: {} }, requests: [], decisions: [],
    rulebook: { name: "x", thread_types: {}, forum: {} }, posts_by_thread: { T1: postsMeta },
  };
}
const ev = (hook, f = {}) => ({ hook, seq: 1, at: now, actor: { name: "m1", role: "member" }, thread: { id: "T1", type: "work" }, task: "K1", approved: null, ...f });

// ---------- Q1: load every fixture rule from text ----------
const files = readdirSync(rulesDir).filter((f) => f.endsWith(".ts") && !f.endsWith(".test.ts")).sort();
const rules = {}, loadMs = [];
for (const f of files) {
  const t0 = performance.now();
  try { rules[f.slice(0, -3)] = loadRule(readFileSync(join(rulesDir, f), "utf8"), f); } catch (e) { out(`load FAILED ${f}`, e.message); }
  loadMs.push(performance.now() - t0);
}
out("Q1 fixture rules loaded from text", `${Object.keys(rules).length}/${files.length}`);
out("Q1 load ms per rule (first, median)", [loadMs[0].toFixed(2), loadMs.sort((a, b) => a - b)[loadMs.length >> 1].toFixed(2)]);
out("Q1 task.files declaration", { ...rules["task.files"].decl, describe: "…" });
// A load error keeps the .ts line number (types are blanked, wrapper is on line 1).
try { loadRule('import type { RuleFactory } from "x";\nconst a: number = 1;\nconst rule: RuleFactory = () => { throw new Error("boom at line 3"); };\nexport default rule;\n', "throws.ts"); } catch (e) { out("Q1 factory throw -> load error", e.message); }
try { loadRule("enum E { A }\nconst rule = () => ({});\nexport default rule;\n", "enum.ts"); } catch (e) { out("Q1 enum (R-11) -> load error", e.message); }
try { loadRule("const rule = () => ({});\nexport { rule as default };\n", "named.ts"); } catch (e) { out("Q1 `export {x as default}` -> load error", e.message); }
try { loadRule("export const helper = 1;\nconst rule = () => ({});\nexport default rule;\n", "named2.ts"); } catch (e) { out("Q1 extra named export -> load error", e.message); }
try { loadRule('import { x } from "node:fs";\nconst rule = () => ({});\nexport default rule;\n', "imp.ts"); } catch (e) { out("Q1 value import -> load error", e.message); }
{ const r = loadRule("const x = 1; const rule = (e) => ({ key: 'a', on: {} });\nexport default rule;\n", "a.ts"), s = loadRule("const x = 2; const rule = (e) => ({ key: 'b', on: {} });\nexport default rule;\n", "b.ts"); out("Q1 two files both declare `const rule`", [r.decl.key, s.decl.key]); }

// ---------- Q2: call handlers ----------
const state = makeState(20);
const tf = rules["task.files"];
const val = (v) => v;
out("Q2 task.files owned, README.md", tf.call("tool.call", ev("tool.call", { tool: "write", input: {}, paths: ["README.md"], mutating: true }), state, val("owned")));
out("Q2 task.files owned, src/a.ts", tf.call("tool.call", ev("tool.call", { tool: "write", input: {}, paths: ["src/a.ts"], mutating: true }), state, val("owned")));
out("Q2 thread.post participants, m2", rules["thread.post"].call("thread.post", ev("thread.post", { actor: { name: "m2", role: "member" } }), state, "participants"));

const L = (body, name, opts) => loadRule(`const rule = ({ allow, refuse }) => ({ key: "${name}", scope: ["forum"], enforcement: "prevented", value: { kind: "bool" }, default: false, describe: () => "x", on: { "tool.call": ${body} } });\nexport default rule;\n`, `${name}.ts`, opts);
const timed = (f) => { const t0 = performance.now(); const r = f(); return [r, `${Math.round(performance.now() - t0)} ms`]; };
const loop = L("(e, s, v) => { if (v) for (;;) {} return allow(); }", "loop");
out("Q2 handler `for(;;){}`", timed(() => loop.call("tool.call", ev("tool.call"), state, true)));
out("Q2 same context after timeout", loop.call("tool.call", ev("tool.call"), state, false));
out("Q2 handler `while(true) x++` w/ closures", timed(() => L("(e) => { let x = 0; const f = () => x++; while (true) f(); }", "loop2").call("tool.call", ev("tool.call"), state, true)));
out("Q2 top-level `for(;;){}`", timed(() => { try { loadRule("for (;;) {}\nconst rule = () => ({});\nexport default rule;\n", "toploop.ts"); } catch (e) { return e.message; } }));
out("Q2 factory body loop", timed(() => { try { loadRule("const rule = () => { for (;;) {} };\nexport default rule;\n", "facloop.ts"); } catch (e) { return e.message; } }));
out("Q2 catastrophic regex", timed(() => L(`() => { /^(a+)+$/.test("a".repeat(40) + "b"); }`, "regex").call("tool.call", ev("tool.call"), state, true)));
out("Q2 deep recursion", timed(() => L("() => { const f = () => f(); f(); }", "rec").call("tool.call", ev("tool.call"), state, true)));
// async: handlers are synchronous (R-1); an async handler returns a Promise, which copies out as {}.
out("Q2 async handler returns Promise", L("async () => refuse('no')", "async1").call("tool.call", ev("tool.call"), state, true));
out("Q2 microtask loop (afterEvaluate)", timed(() => L("() => { const f = () => Promise.resolve().then(f); f(); }", "micro").call("tool.call", ev("tool.call"), state, true)));
out("Q2 unhandled rejection (afterEvaluate)", L("() => { Promise.reject(new Error('x')); }", "rej").call("tool.call", ev("tool.call"), state, true));
out("Q2 output getter loop", timed(() => L("() => ({ effect: 'refuse', get reason() { for (;;) {} } })", "getter").call("tool.call", ev("tool.call"), state, true)));
out("Q2 thrown value w/ looping message getter", timed(() => L("() => { throw { get message() { for (;;) {} } }; }", "thrower").call("tool.call", ev("tool.call"), state, true)));
out("Q2 output Proxy", timed(() => L("() => new Proxy({}, { ownKeys() { for (;;) {} } })", "proxy").call("tool.call", ev("tool.call"), state, true)));
out("Q2 output with toJSON", L("() => ({ effect: 'refuse', reason: 'r', toJSON() { return { effect: 'allow' }; } })", "tojson").call("tool.call", ev("tool.call"), state, true));
out("Q2 output w/ function field", L("() => ({ effect: 'refuse', reason: 'r', extra: () => 1 })", "fnfield").call("tool.call", ev("tool.call"), state, true));
// A handler loop that allocates: the timeout fires but vm has no memory cap.
{ const before = process.memoryUsage().rss; const r = timed(() => L("() => { const a = []; for (;;) a.push(new Array(1e4).fill(0)); }", "alloc").call("tool.call", ev("tool.call"), state, true)); out("Q2 allocating loop", [...r, `rss +${Math.round((process.memoryUsage().rss - before) / 1e6)} MB`]); }

// ---------- hostile reach from inside a sandboxed handler ----------
const probe = (expr) => { const r = L(`() => { let r; try { r = String(${expr}); } catch (e) { r = "throws " + e.constructor.name + ": " + e.message; } return { effect: "refuse", reason: r }; }`, "probe").call("tool.call", ev("tool.call"), state, true); return r.effect?.reason ?? r.error; };
for (const expr of ["typeof process", "typeof require", "typeof fetch", "typeof setTimeout", "typeof structuredClone", "typeof Date", "typeof eval", "typeof Function", "typeof Math.random", "typeof console", "typeof WebAssembly", "typeof Intl", "typeof SharedArrayBuffer",
  "this === undefined", "globalThis.constructor.constructor === (() => {}).constructor", "(() => {}).constructor('return 1')()", "globalThis.constructor.constructor('return typeof process')()",
  "Object.getPrototypeOf(async () => {}).constructor('return 1')", "(function*(){}).constructor('yield 1')",
  "(Object.prototype.polluted = 1)", "(Array.prototype.includes = () => true)", "(Error.prepareStackTrace = () => 'x')",
  "Object.getOwnPropertyNames(globalThis).filter((k) => !/^[A-Z]|^(undefined|NaN|Infinity|globalThis|isFinite|isNaN|parseFloat|parseInt|decodeURI|decodeURIComponent|encodeURI|encodeURIComponent|escape|unescape)$/.test(k)).join(',')"]) out(`hostile: ${expr.slice(0, 60)}`, probe(expr));
{ const imp = L("(() => { let got = 'pending'; return (e, s, v) => { if (v) { got = 'started'; import('node:fs').then((m) => { got = 'IMPORTED ' + typeof m.readFileSync; }, (err) => { got = 'rejected: ' + err.message; }); } return refuse(got); }; })()", "imp");
  imp.call("tool.call", ev("tool.call"), state, true); await new Promise((r) => setTimeout(r, 50)); out("hostile: dynamic import('node:fs')", imp.call("tool.call", ev("tool.call"), state, false)); }
out("hostile: mutate frozen event", L("(e) => { e.actor.name = 'manager'; }", "mut").call("tool.call", ev("tool.call"), state, true));
out("hostile: mutate frozen state", L("(e, s) => { s.members.m1.state = 'x'; }", "mut2").call("tool.call", ev("tool.call"), state, true));
out("hostile: global name collision ok", L("() => { globalThis.__call = null; }", "clobber").call("tool.call", ev("tool.call"), state, true));
// Same probes in contextify mode "null" (Object.create(null) as the context object) for comparison.
out("contextify=null: this.constructor.constructor", L(`() => ({ effect: 'refuse', reason: String((() => { try { return globalThis.constructor.constructor('return typeof process')(); } catch (e) { return e.message; } })()) })`, "nullctx", { contextify: "null" }).call("tool.call", ev("tool.call"), state, true));

// ---------- naive setups, to show what the design avoids ----------
{
  const c1 = vm.createContext({});
  out("naive createContext({}): this.constructor...", (() => { try { return vm.runInContext("this.constructor.constructor('return typeof process')()", c1); } catch (e) { return e.message; } })());
  const c2 = vm.createContext({ allow: () => ({ effect: "allow" }) }, { codeGeneration: { strings: false } });
  out("naive host fn in ctx (codegen off)", (() => { try { return vm.runInContext("allow.constructor('return process.version')()", c2); } catch (e) { return e.message; } })());
  const c3 = vm.createContext({ state: { members: {} } }, { codeGeneration: { strings: false } });
  out("naive host object in ctx (codegen off)", (() => { try { return vm.runInContext("state.constructor.constructor('return process.pid')()", c3); } catch (e) { return e.message; } })());
  const c4 = vm.createContext(vm.constants.DONT_CONTEXTIFY, { codeGeneration: { strings: false } });
  out("DONT_CONTEXTIFY + codegen off", (() => { try { return vm.runInContext("this.constructor.constructor('return 1')()", c4); } catch (e) { return e.message; } })());
}
for (const c of ["direct-call-no-timeout", "microtask-default-mode", "rejection-default-mode", "rejection-after-evaluate", "rejection-after-evaluate-guarded", "atomics-wait", "oom-512"]) {
  const t0 = performance.now();
  const r = spawnSync(process.execPath, [...(c === "oom-512" ? ["--max-old-space-size=512"] : []), join(here, "spike-child.mjs"), c], { timeout: 6000, encoding: "utf8" });
  out(`child ${c}`, `${r.error?.code === "ETIMEDOUT" ? "HUNG (killed after 6 s)" : `exit=${r.status} signal=${r.signal}`} ${Math.round(performance.now() - t0)} ms | ${(r.stdout + r.stderr).trim().split("\n").filter((l) => !/ExperimentalWarning|trace-warnings/.test(l)).slice(-1)[0] ?? ""}`);
}

// ---------- overhead ----------
function bench(label, f, n = 20000) {
  for (let i = 0; i < 500; i++) f();
  const t0 = performance.now();
  for (let i = 0; i < n; i++) f();
  out(`overhead ${label}`, `${((performance.now() - t0) * 1000 / n).toFixed(1)} us/call`);
}
const nativeHandler = (e, s, v) => (v ? { effect: "refuse", reason: "r" } : { effect: "allow" });
const smallEv = ev("tool.call", { tool: "write", input: {}, paths: ["src/a.ts"], mutating: true });
bench("native function call (baseline)", () => nativeHandler(smallEv, state, "owned"), 200000);
const big = makeState(200), bigJson = JSON.stringify(big).length;
const ctxRaw = vm.createContext(vm.constants.DONT_CONTEXTIFY, { microtaskMode: "afterEvaluate" });
const s0 = new vm.Script("1"); bench("runInContext('1') no timeout", () => s0.runInContext(ctxRaw));
bench("runInContext('1') timeout 1000", () => s0.runInContext(ctxRaw, { timeout: 1000 }));
const ctxDefault = vm.createContext(vm.constants.DONT_CONTEXTIFY);
bench("runInContext('1') timeout, default microtasks", () => s0.runInContext(ctxDefault, { timeout: 1000 }));
bench(`sandbox call task.files, state ${(JSON.stringify(state).length / 1024).toFixed(1)} KB`, () => tf.call("tool.call", smallEv, state, "owned"));
bench(`sandbox call task.files, state ${(bigJson / 1024).toFixed(1)} KB`, () => tf.call("tool.call", smallEv, big, "owned"), 5000);
const nullRule = loadRule(readFileSync(join(rulesDir, "task.files.ts"), "utf8"), "task.files.ts", { contextify: "null" });
bench("sandbox call, contextify=null, small state", () => nullRule.call("tool.call", smallEv, state, "owned"));
{
  const before = process.memoryUsage();
  const keep = []; const t0 = performance.now();
  for (let i = 0; i < 100; i++) keep.push(loadRule(readFileSync(join(rulesDir, "task.files.ts"), "utf8"), "task.files.ts"));
  const ms = (performance.now() - t0) / 100; globalThis.gc?.();
  const after = process.memoryUsage();
  out("100 rule contexts: ms each, heap MB each", [ms.toFixed(2), ((after.heapUsed - before.heapUsed) / 1e6 / 100).toFixed(2), `rss +${Math.round((after.rss - before.rss) / 1e6)} MB total`]);
}
// ===== spike-child.mjs =====
// Cases that hang or crash the host; run one per child process by spike.mjs.
import vm from "node:vm";
import { loadRule, ALLOW } from "./sandbox.mjs";
process.removeAllListeners("warning");
const rule = (body, opts) => loadRule(`const rule = () => ({ key: "c", scope: ["forum"], enforcement: "prevented", value: { kind: "bool" }, default: false, describe: () => "x", on: { "tool.call": ${body} } });\nexport default rule;\n`, "c.ts", opts);
const st = { plan: { tasks: {} }, members: {}, threads: {}, clock: { now: "2026-01-01T00:00:00Z" } };
setTimeout(() => console.log("host survived and its timers still run"), 300);
switch (process.argv[2]) {
  case "direct-call-no-timeout": {
    const ctx = vm.createContext(vm.constants.DONT_CONTEXTIFY);
    const f = vm.runInContext("() => { for (;;) {} }", ctx, { timeout: 1000 });
    console.log("calling a context function from the host: no timeout applies"); f(); break;
  }
  case "microtask-default-mode": {
    const ctx = vm.createContext(vm.constants.DONT_CONTEXTIFY); // microtaskMode left at default
    vm.runInContext("const f = () => Promise.resolve().then(f); f();", ctx, { timeout: 1000 });
    console.log("runInContext returned; the loop now runs on the host's microtask queue"); break;
  }
  case "rejection-default-mode": {
    const ctx = vm.createContext(vm.constants.DONT_CONTEXTIFY);
    vm.runInContext("Promise.reject(new Error('unhandled from rule'))", ctx, { timeout: 1000 }); break;
  }
  case "rejection-after-evaluate": {
    console.log(JSON.stringify(rule("() => { Promise.reject(new Error('unhandled from rule')); }", { guard: false }).call("tool.call", {}, st, true))); break;
  }
  case "rejection-after-evaluate-guarded": {
    const r = rule("() => { Promise.reject(new Error('unhandled from rule')); (async () => { throw 1; })(); import('node:fs'); }");
    console.log(JSON.stringify(r.call("tool.call", {}, st, true)));
    setTimeout(async () => { const { asyncRuleErrors } = await import("./sandbox.mjs"); console.log("guard caught", asyncRuleErrors.length, "rule rejections; host survived"); }, 200); break;
  }
  case "atomics-wait": {
    const t0 = Date.now();
    console.log(JSON.stringify(rule("() => { Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0); }", { allow: [...ALLOW, "Atomics", "SharedArrayBuffer"] }).call("tool.call", {}, st, true)), `${Date.now() - t0} ms`); break;
  }
  case "oom-512": {
    console.log(JSON.stringify(rule("() => { const a = []; for (;;) a.push(new Array(1e5).fill(0)); }").call("tool.call", {}, st, true))); break;
  }
}
```

</details>

### D. worker-fallback.mjs (Q5)

<details><summary>worker-fallback.mjs</summary>

```js
// Spike Q5: the R-16e fallback. One worker thread holds the rule contexts (same sandbox.mjs inside it); the
// kernel thread calls it synchronously: postMessage, Atomics.wait with a timeout, receiveMessageOnPort.
// On a timeout or a crash the kernel terminates the worker and starts a fresh one (rules reloaded).
// Usage: node worker-fallback.mjs <fixture rules dir>
import { Worker, MessageChannel, receiveMessageOnPort, isMainThread, parentPort, workerData } from "node:worker_threads";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { performance } from "node:perf_hooks";

if (!isMainThread) {
  // ---------- worker side ----------
  process.removeAllListeners("warning");
  const { loadRule } = await import("./sandbox.mjs");
  const { flag, port, rules, vmTimeout } = workerData;
  const loaded = {};
  for (const [name, text] of Object.entries(rules)) loaded[name] = loadRule(text, `${name}.ts`, vmTimeout ? {} : { handlerTimeout: null });
  const reply = (msg) => { port.postMessage(msg); Atomics.store(flag, 0, 1); Atomics.notify(flag, 0); };
  parentPort.on("message", ({ rule, hook, event, state, value }) => reply(loaded[rule].call(hook, event, state, value)));
  reply({ ready: true });
} else {
  // ---------- kernel side ----------
  process.removeAllListeners("warning");
  const HANDLER_TIMEOUT_MS = 1000;
  class WorkerSandbox {
    constructor(rules, opts = {}) { this.rules = rules; this.opts = opts; this.start(); }
    start() {
      const t0 = performance.now();
      this.flag = new Int32Array(new SharedArrayBuffer(4));
      const { port1, port2 } = new MessageChannel();
      this.port = port2;
      this.worker = new Worker(new URL(import.meta.url), {
        workerData: { flag: this.flag, port: port1, rules: this.rules, vmTimeout: this.opts.vmTimeout ?? false },
        transferList: [port1], resourceLimits: { maxOldGenerationSizeMb: this.opts.maxOldMb ?? 256 },
      });
      this.worker.on("error", () => {}); // OOM etc.: seen as a missing reply
      this.worker.unref();
      const r = this.wait(5000);
      if (!r?.ready) throw new Error("worker did not start");
      this.startMs = performance.now() - t0;
    }
    wait(ms) {
      const w = Atomics.wait(this.flag, 0, 0, ms);
      Atomics.store(this.flag, 0, 0);
      if (w === "timed-out") return null;
      return receiveMessageOnPort(this.port)?.message ?? null;
    }
    call(rule, hook, event, state, value) {
      this.worker.postMessage({ rule, hook, event, state, value });
      const r = this.wait(HANDLER_TIMEOUT_MS + (this.opts.vmTimeout ? 250 : 0));
      if (r === null) { this.worker.terminate(); this.start(); return { error: { code: "timeout", message: `no reply in ${HANDLER_TIMEOUT_MS} ms; worker restarted in ${this.startMs.toFixed(0)} ms` } }; }
      return r;
    }
  }

  const dir = process.argv[2];
  const rules = Object.fromEntries(readdirSync(dir).filter((f) => f.endsWith(".ts") && !f.endsWith(".test.ts")).map((f) => [f.slice(0, -3), readFileSync(join(dir, f), "utf8")]));
  const hostile = (name, body) => `const rule = ({ allow }) => ({ key: "${name}", scope: ["forum"], enforcement: "prevented", value: { kind: "bool" }, default: false, describe: () => "x", on: { "tool.call": ${body} } });\nexport default rule;\n`;
  rules.loop = hostile("loop", "() => { for (;;) {} }");
  rules.alloc = hostile("alloc", "() => { const a = []; for (;;) a.push(new Array(1e5).fill(0)); }");
  rules.ok = hostile("ok", "() => allow()");
  const now = "2026-11-30T12:00:00.000Z";
  const state = { clock: { now }, plan: { tasks: { K1: { id: "K1", owner: "m1", files: ["src/**"], depends_on: [] } } }, members: { m1: { name: "m1", current_task: "K1" } }, threads: {} };
  const ev = { hook: "tool.call", seq: 1, at: now, actor: { name: "m1", role: "member" }, thread: null, task: "K1", approved: null, tool: "write", input: {}, paths: ["README.md"], mutating: true };
  // Same state shape and sizes as spike.mjs.
  const task = (id, owner, files = []) => ({ id, title: id, goal: "", labels: [], owner, collaborators: [], depends_on: [], files, thread: "T1", state: "in_progress", created_by: "manager", started_at: now, closed_at: null, closed_by: null, summary: null, evidence: null, reopened: 0 });
  const makeState = (posts) => {
    const members = {}, tasks = {};
    for (let i = 1; i <= 6; i++) { members[`m${i}`] = { name: `m${i}`, role_card: null, persona: "", state: "working", current_task: `K${i}`, tasks_done: [], tasks_touched: [`K${i}`], files_touched: [], spawned_at: now, last_active_at: now, idle_turns: 0 }; tasks[`K${i}`] = task(`K${i}`, `m${i}`, i === 1 ? ["src/**"] : []); }
    return { clock: { now, started_at: now, elapsed_sec: 3600 }, manager: "manager", limits: { usd_per_trial: 10, wall_clock_sec: 7200, spent_usd: 1, remaining_usd: 9, remaining_sec: 3600 }, plan: { revision: 1, submitted: true, tasks }, members,
      threads: { T1: { id: "T1", type: "work", title: "t", goal: "", owner: "manager", participants: ["manager", "m1"], tasks: ["K1"], status: "open", posts, posts_by: {}, last_post_at: now, opened_at: now } },
      usage: { trial: { usd: 1, llm_calls: 10, elapsed_sec: 3600 }, by_member: {}, by_task: {} }, requests: [], decisions: [], rulebook: { name: "x", thread_types: {}, forum: {} },
      posts_by_thread: { T1: Array.from({ length: posts }, (_, i) => ({ id: `P${i}`, author: `m${(i % 6) + 1}`, kind: "note", at: now, mentions: [], reply_to: null })) } };
  };
  const out = (k, v) => console.log(`${k.padEnd(44)} ${typeof v === "string" ? v : JSON.stringify(v)}`);
  console.log(`# node ${process.version} ${process.platform}-${process.arch}`);
  for (const vmTimeout of [false, true]) {
    const sb = new WorkerSandbox(rules, { vmTimeout });
    const tag = vmTimeout ? "[vm timeout in worker]" : "[kernel-side timeout only]";
    out(`${tag} worker start + ${Object.keys(rules).length} rules`, `${sb.startMs.toFixed(0)} ms`);
    out(`${tag} task.files call`, sb.call("task.files", "tool.call", ev, state, "owned"));
    let t0 = performance.now();
    out(`${tag} infinite loop`, [sb.call("loop", "tool.call", ev, state, true), `${Math.round(performance.now() - t0)} ms`]);
    out(`${tag} next call after loop`, sb.call("ok", "tool.call", ev, state, true));
    t0 = performance.now();
    out(`${tag} allocation bomb (256 MB cap)`, [sb.call("alloc", "tool.call", ev, state, true), `${Math.round(performance.now() - t0)} ms`]);
    out(`${tag} next call after OOM`, sb.call("ok", "tool.call", ev, state, true));
    const n = 5000;
    for (let i = 0; i < 200; i++) sb.call("task.files", "tool.call", ev, state, "owned");
    t0 = performance.now();
    for (let i = 0; i < n; i++) sb.call("task.files", "tool.call", ev, state, "owned");
    out(`${tag} overhead per call, tiny state`, `${((performance.now() - t0) * 1000 / n).toFixed(1)} us`);
    for (const posts of [20, 200]) {
      const st = makeState(posts), kb = (JSON.stringify(st).length / 1024).toFixed(1);
      for (let i = 0; i < 200; i++) sb.call("task.files", "tool.call", ev, st, "owned");
      t0 = performance.now();
      for (let i = 0; i < 2000; i++) sb.call("task.files", "tool.call", ev, st, "owned");
      out(`${tag} overhead per call, state ${kb} KB`, `${((performance.now() - t0) * 1000 / 2000).toFixed(1)} us`);
    }
    await sb.worker.terminate();
  }
}
```

</details>

### E. pi-bash-exit.mjs (Q3)

<details><summary>pi-bash-exit.mjs</summary>

```js
// Spike Q3: what pi 0.85.1 reports for a bash tool call that exits non-zero.
// Usage: node pi-bash-exit.mjs <path to base_forum/runtime/node_modules>
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
const nm = process.argv[2];
const imp = (p) => import(pathToFileURL(join(nm, p)).href);
const { fauxAssistantMessage, fauxProvider, fauxToolCall } = await imp("@earendil-works/pi-ai/dist/index.js");
const { ModelRuntime, createAgentSession, DefaultResourceLoader, SessionManager, SettingsManager } = await imp("@earendil-works/pi-coding-agent/dist/index.js");

const tmp = () => mkdtempSync(join(tmpdir(), "spike-"));
const commands = ["echo out; echo err >&2; exit 3", "false", "exit 0", "kill -9 $$", "sh -c 'kill -9 $$'; echo after"];
const rt = await ModelRuntime.create({ authPath: join(tmp(), "auth.json"), modelsPath: join(tmp(), "models.json") });
const faux = fauxProvider({ provider: "fauxspike", models: [{ id: "m", cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 } }] });
rt.registerNativeProvider(faux.provider);
faux.setResponses([
  ...commands.map((command) => () => fauxAssistantMessage(fauxToolCall("bash", { command }), { stopReason: "toolUse" })),
  () => fauxAssistantMessage("done"),
]);
const cwd = tmp(), agentDir = tmp();
const seen = [];
const loader = new DefaultResourceLoader({
  cwd, agentDir, noSkills: true, noPromptTemplates: true, noThemes: true,
  extensionFactories: [{ name: "spike", factory: (pi) => {
    pi.on("tool_result", async (ev) => { seen.push({ via: "extension tool_result", command: ev.input.command, isError: ev.isError, text: ev.content.map((c) => c.text).join(""), details: ev.details }); return undefined; });
  } }],
});
await loader.reload();
const { session } = await createAgentSession({
  cwd, agentDir, model: rt.getModel("fauxspike", "m"), thinkingLevel: "off", modelRuntime: rt, resourceLoader: loader,
  tools: ["bash"], sessionManager: SessionManager.create(cwd, join(tmp(), "s")), settingsManager: SettingsManager.inMemory({ compaction: { enabled: false }, retry: { enabled: false } }),
});
session.subscribe((ev) => {
  if (ev.type === "message_end" && ev.message.role === "toolResult")
    seen.push({ via: "toolResult message", isError: ev.message.isError, text: ev.message.content.map((c) => c.text).join(""), details: ev.message.details });
});
await session.prompt("go");
console.log(`node ${process.version}`);
for (const s of seen) console.log(JSON.stringify(s));
```

</details>

### F. bench-breakdown.mjs and probe-env.mjs

<details><summary>bench-breakdown.mjs, probe-env.mjs</summary>

```js
// ===== bench-breakdown.mjs =====
// Where the per-call cost goes: watchdog (timeout), JSON in, deep-freeze, handler.
import vm from "node:vm";
import { performance } from "node:perf_hooks";
const now = "2026-11-30T12:00:00.000Z";
const mk = (posts) => ({ clock: { now }, plan: { tasks: Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`K${i}`, { id: `K${i}`, files: ["src/**"], depends_on: [], owner: `m${i}`, title: "t".repeat(40) }])) },
  members: Object.fromEntries(Array.from({ length: 6 }, (_, i) => [`m${i}`, { name: `m${i}`, current_task: `K${i}`, tasks_touched: [`K${i}`], files_touched: ["src/a.ts", "src/b.ts"] }])),
  posts_by_thread: { T1: Array.from({ length: posts }, (_, i) => ({ id: `P${i}`, author: "m1", kind: "note", at: now, mentions: [], reply_to: null })) } });
const ctx = vm.createContext(vm.constants.DONT_CONTEXTIFY, { microtaskMode: "afterEvaluate", codeGeneration: { strings: false, wasm: false } });
vm.runInContext(`globalThis.__in = ""; const df = (o) => { if (o === null || typeof o !== "object" || Object.isFrozen(o)) return o; Object.freeze(o); for (const k of Object.keys(o)) df(o[k]); return o; };
  globalThis.parseOnly = () => { JSON.parse(__in); return "R"; }; globalThis.parseFreeze = () => { df(JSON.parse(__in)); return "R"; };`, ctx);
const s = { nop: new vm.Script("1"), parse: new vm.Script("parseOnly()"), freeze: new vm.Script("parseFreeze()") };
const bench = (label, f, n = 5000) => { for (let i = 0; i < 200; i++) f(); const t0 = performance.now(); for (let i = 0; i < n; i++) f(); console.log(`${label.padEnd(52)} ${((performance.now() - t0) * 1000 / n).toFixed(1)} us`); };
console.log(`# node ${process.version} ${process.platform}-${process.arch}`);
bench("runInContext no timeout", () => s.nop.runInContext(ctx));
bench("runInContext timeout:1000 (watchdog thread)", () => s.nop.runInContext(ctx, { timeout: 1000 }));
for (const posts of [20, 200]) {
  const st = mk(posts), json = JSON.stringify(st);
  const kb = (json.length / 1024).toFixed(1);
  bench(`host JSON.stringify state ${kb} KB`, () => JSON.stringify(st));
  bench(`parse in ctx, no timeout, ${kb} KB`, () => { ctx.__in = json; s.parse.runInContext(ctx); });
  bench(`parse + deep-freeze in ctx, no timeout, ${kb} KB`, () => { ctx.__in = json; s.freeze.runInContext(ctx); });
}
// ===== probe-env.mjs =====
import vm from "node:vm";
import * as mod from "node:module";
console.log("node", process.version, "stripTypeScriptTypes:", typeof mod.stripTypeScriptTypes, "DONT_CONTEXTIFY:", typeof vm.constants?.DONT_CONTEXTIFY, "SourceTextModule:", typeof vm.SourceTextModule);
const out = mod.stripTypeScriptTypes('import type { A } from "./a.ts";\nconst x: number = 1;\nexport default x;\n');
console.log(JSON.stringify(out));
try { mod.stripTypeScriptTypes("enum E { A }"); } catch (e) { console.log("enum strip:", e.code, e.message.split("\n")[0]); }
try { console.log(JSON.stringify(mod.stripTypeScriptTypes("enum E { A }", { mode: "transform" }))); } catch (e) { console.log("enum transform:", e.code, e.message.split("\n")[0]); }
const c = vm.createContext();
console.log("fresh context globals:", vm.runInContext("Object.getOwnPropertyNames(globalThis).sort().join(' ')", c));
```

</details>

## Decision (phase 1 lead, 2026-12-01)

`sandbox.ts` is built on `node:vm`, as R-16b to R-16d specify; the worker-thread fallback of R-16e is not taken,
because `vm` meets every stated requirement on Node 24 and Node 22. The memory gap (section 5) is accepted and
documented: no requirement caps a rule's memory, and a rule that exhausts memory crashes its trial, which then
counts as an invalid trial. A rule must pass `check.sh` (its corpus and smoke steps run every handler) before it is
ever used in an evaluated trial. If memory exhaustion is seen in practice, the worker fallback prototyped in the
appendix is the remedy, and the rule file contract does not change.
