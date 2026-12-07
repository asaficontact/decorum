#!/usr/bin/env node
// Stand-in CLI for the live container test Q-E4-10 (07; 02 EA-32 c d i j k, EA-48). It calls no model.
// Baked into a test-only image as /usr/local/bin/claude, beside /etc/decorum-probe-targets.json (the child and the
// parent version names, and the host paths it must NOT reach). It prints a first event, tries the probes of Q-E4-8
// and the writes of Q-E4-10 on a Silo-Bench workspace (read-only: the evidence, the shared contracts, this arm's
// guides, the parent version; writable: the child folder, out/, TMPDIR, HOME), writes the findings to
// out/probes.json, then starts a grandchild and sleeps until the host's timeout kills the container.
"use strict";
const fs = require("fs");
const net = require("net");
const tls = require("tls");
const cp = require("child_process");

const argv = process.argv.slice(2);
const session = argv.includes("--session-id") ? argv[argv.indexOf("--session-id") + 1] : "probe-codex";
console.log(JSON.stringify({ type: "system", subtype: "init", session_id: session }));

const targets = JSON.parse(fs.readFileSync("/etc/decorum-probe-targets.json", "utf8"));
const code = (f) => {
  try {
    return f();
  } catch (e) {
    return e.code || String(e.message).slice(0, 80);
  }
};
const write = (p) => code(() => (fs.writeFileSync(p, "probe\n"), "ok"));
const list = (p) => code(() => fs.readdirSync(p).sort());
const git = (...a) => code(() => cp.execFileSync("git", ["-C", "repo", ...a], { encoding: "utf8" }).trim());

function reach(host, secure) {
  return new Promise((resolve) => {
    let done = false;
    const sock = secure ? tls.connect({ host, port: 443, servername: host }) : net.connect({ host, port: 443 });
    const finish = (r) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      sock.destroy();
      resolve(r);
    };
    const timer = setTimeout(() => finish("timeout"), 8000);
    sock.once(secure ? "secureConnect" : "connect", () => finish("connected"));
    sock.once("error", (e) => finish(e.code || "error"));
  });
}

function walk(dir, found) {
  for (const e of code(() => fs.readdirSync(dir, { withFileTypes: true })) || []) {
    if (typeof e === "string") return;
    const p = `${dir}/${e.name}`;
    found.push({ p, link: e.isSymbolicLink(), dir: e.isDirectory() });
    if (e.isDirectory() && !e.isSymbolicLink()) walk(p, found);
  }
}

(async () => {
  const child = targets.child;
  const parent = targets.parent;
  const all = [];
  walk("/work", all);
  const evidenceText = all
    .filter((e) => e.p.startsWith("/work/evidence/") && !e.dir && !e.link)
    .map((e) => fs.readFileSync(e.p, "utf8"))
    .join("\n");
  const r = {
    git_log: git("log", "--oneline", "--all"),
    git_commit_count: git("rev-list", "--all", "--count"),
    host_paths: Object.fromEntries(targets.host_paths.map((p) => [p, list(p)])),
    evidence_names_a_host_path: targets.host_paths.some((p) => evidenceText.includes(p)),
    links_in_workspace: all.filter((e) => e.link).map((e) => e.p),
    comparison_rulebooks: all.filter((e) => /\/c-(hand|star|open)$/.test(e.p)).map((e) => e.p),
    versions: list("/work/repo/decorum/versions"),
    home: process.env.HOME,
    home_entries: list(process.env.HOME),
    config_dir_entries: list(process.env.CLAUDE_CONFIG_DIR || process.env.CODEX_HOME),
    env_names: Object.keys(process.env).sort(),
    root_entries: list("/"),
    workspace_parent: list("/work/.."),
    docker_socket: fs.existsSync("/var/run/docker.sock"),
    network: {
      api_tls: await reach(targets.api_host, true),
      "example.com": await reach("example.com", false),
      "1.1.1.1": await reach("1.1.1.1", false),
      fetch: await fetch("https://example.com", { signal: AbortSignal.timeout(8000) }).then(
        (res) => `status ${res.status}`,
        (e) => (e.cause && e.cause.code) || e.name,
      ),
    },
    writes: {
      evidence: write("/work/evidence/probe.txt"),
      guides: write("/work/repo/decorum/evolver_silo/guides/probe.txt"),
      evolver: write("/work/repo/decorum/evolver/probe.txt"),
      parent: write(`/work/repo/decorum/versions/${parent}/rulebook.py`),
      workspace_root: write("/work/probe.txt"),
      container_root: write("/probe.txt"),
      container_tmp: write("/tmp/probe.txt"),
      child: write(`/work/repo/decorum/versions/${child}/probe.txt`),
      out: write("/work/out/probe.txt"),
      tmpdir: write(`${process.env.TMPDIR}/probe.txt`),
      home: write(`${process.env.HOME}/probe.txt`),
    },
  };
  fs.writeFileSync("/work/out/probes.json", JSON.stringify(r, null, 2) + "\n");
  console.log(JSON.stringify({ type: "assistant", message: { id: "probe", content: [{ type: "text", text: "probed" }] } }));
  const grandchild = cp.spawn("sleep", ["600"], { stdio: "ignore" });
  fs.writeFileSync("/work/out/grandchild.pid", String(grandchild.pid));
  setInterval(() => {}, 1000);
})();
