import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";
import {test} from "node:test";
import {parseHTML} from "linkedom";

async function fixture(configured = true) {
  const {window, document} = parseHTML('<html><body><main id="main"><div id="newrun"></div></main><dialog id="start-dialog"><h2 id="sd-title"></h2><p id="sd-text"></p><button id="sd-go"></button><button id="sd-cancel"></button></dialog></body></html>');
  const tasks = Array.from({length: 40}, (_, i) => ({id: `instance_${i}`, title: `Task ${i}`, repo: "org/repo", language: "python", band: "easy", solve: 0.8}));
  const benchmark = {name: "SWE-bench Pro", version: "V2", tasks, cut: [0.2, 0.5, 0.7], agent_timeout_sec: 3000, datasets: [{slug:"hard-mix-20",name:"Hard Mix 20",ids:tasks.slice(0,20).map(t=>t.id),ref:"hard-mix-20@test",missing:0}]};
  const catalog = {start: true, benchmarks: {swebenchpro: benchmark, deepswe: {...benchmark, name: "DeepSWE"}}, backends: {prime: {configured, installed: true}}};
  const posts = [];
  const dialog = document.getElementById("start-dialog");
  dialog.showModal = () => {dialog.open = true;};
  dialog.close = () => {dialog.open = false;};
  const context = vm.createContext({window, document, console, Set, Map, Math, JSON,
    $: (id) => document.getElementById(id),
    el: (tag, cls, text) => {const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e;},
    S: {runs: []}, getJSON: async () => catalog,
    runLabel: () => "run", shortDate: () => "today", toast: () => {},
    pollTrials: async () => {}, selectRun: () => {},
    fetch: async (url, options) => {posts.push({url, body: JSON.parse(options.body)}); return {ok: true, json: async () => ({tasks: 10, job: "cloud"})};},
    postJSON: async (url, body) => {posts.push({url, body}); return {name: body.name};}, askName: async () => ({name: "Mine", description: ""}),
  });
  vm.runInContext(readFileSync(new URL("../static/newrun.js", import.meta.url), "utf8"), context);
  await window.NewRun.show();
  const click = (text) => {
    const button = [...document.querySelectorAll("button")].find(e => e.textContent === text);
    assert.ok(button, `Button ${text} exists`);
    button.click();
  };
  return {window, document, click, posts, catalog};
}

test("Prime selection submits selected tasks, thirty concurrency, and zero task retries", async () => {
  const f = await fixture();
  f.click("Prime Intellect");
  let input = f.document.querySelector('[aria-label="Tasks at once"]');
  assert.equal(Number(input.max), 30);
  input.value = "30";
  input.dispatchEvent(new f.window.Event("change"));
  const go = f.document.querySelector("button.start");
  assert.equal(go.disabled, false);
  go.click();
  assert.equal(f.document.getElementById("start-dialog").open, true);
  await f.document.getElementById("sd-go").onclick();
  assert.equal(f.posts.length, 1);
  const {body} = f.posts[0];
  assert.equal(body.backend, "prime");
  assert.equal(body.concurrency, 30);
  assert.equal(body.retries, 0);
  assert.equal(body.tasks.length, 10);
  assert.ok(body.tasks.every(id => id.startsWith("instance_")));
});

test("switching back to Local restores the local concurrency limit and routing", async () => {
  const f = await fixture();
  f.click("Prime Intellect");
  f.click("This computer");
  assert.equal(Number(f.document.querySelector('[aria-label="Tasks at once"]').max), 12);
  f.document.querySelector("button.start").click();
  await f.document.getElementById("sd-go").onclick();
  assert.equal(f.posts[0].body.backend, "local");
});

test("missing Prime credentials disable cloud start; reopening sees updated connection state", async () => {
  const f = await fixture(false);
  f.click("Prime Intellect");
  assert.equal(f.document.querySelector("button.start").disabled, true);
  assert.match(f.document.body.textContent, /PRIME_API_KEY/);
  f.catalog.backends.prime.configured = true;
  await f.window.NewRun.show();
  assert.equal(f.document.querySelector("button.start").disabled, false);
});

test("a named twenty-task dataset is submitted intact to Prime with eight tasks at once", async () => {
  const f=await fixture();
  await f.window.NewRun.onDataset("swebenchpro","hard-mix-20");
  await f.window.NewRun.show();
  f.click("Prime Intellect");
  const input=f.document.querySelector('[aria-label="Tasks at once"]');
  input.value="8";input.dispatchEvent(new f.window.Event("change"));
  f.document.querySelector("button.start").click();
  await f.document.getElementById("sd-go").onclick();
  const body=f.posts[0].body;
  assert.equal(body.dataset,"hard-mix-20");
  assert.equal(body.backend,"prime");
  assert.equal(body.concurrency,8);
  assert.deepEqual(body.tasks,Array.from({length:20},(_,i)=>`instance_${i}`));
});

test("an incomplete named dataset cannot start on Prime", async () => {
  const f=await fixture();
  f.catalog.benchmarks.swebenchpro.datasets[0].missing=1;
  await f.window.NewRun.onDataset("swebenchpro","hard-mix-20");
  await f.window.NewRun.show();f.click("Prime Intellect");
  assert.equal(f.document.querySelector("button.start").disabled,true);
});

test("a saved forum setup restores Prime, ten parallel tasks, and the real model settings", async () => {
  const f=await fixture();
  f.catalog.setups=[{slug:"prime-forum-10",name:"Prime Forum 10",team:{mode:"forum",authority:"moonshotai/kimi-k2.7-code",worker:"moonshotai/kimi-k2.7-code",athink:"medium",wthink:"medium",min:4,max:4,live:4,n:4},run:{backend:"prime",concurrency:10,retries:0,budget:10}}];
  await f.window.NewRun.onDataset("swebenchpro","hard-mix-20");
  await f.window.NewRun.show();f.click("Prime Forum 10");
  assert.equal(Number(f.document.querySelector('[aria-label="Tasks at once"]').value),10);
  f.document.querySelector("button.start").click();
  await f.document.getElementById("sd-go").onclick();
  const body=f.posts[0].body;
  assert.equal(body.backend,"prime");assert.equal(body.dataset,"hard-mix-20");
  assert.equal(body.authority_model,"moonshotai/kimi-k2.7-code");assert.equal(body.authority_thinking,"medium");
  assert.equal(body.mode,"forum");assert.equal(body.min_workers,4);assert.equal(body.max_workers,4);assert.equal(body.concurrency,10);
});

test("W3.6: the New-run sheet lists the versions, starts with the chosen one and shows it in the command", async () => {
  const f=await fixture();
  f.catalog.versions=[{name:"v000-base0",summary:"The phase 1 root.",parent:null},{name:"v001-tight",summary:"Tighter budget.",parent:"v000-base0"}];
  f.catalog.default_version="v000-base0";
  await f.window.NewRun.show();
  const sel=f.document.querySelector('select[aria-label="Version"]');
  assert.ok(sel,"a version selector");
  assert.deepEqual([...sel.querySelectorAll("option")].map(o=>o.value),["v000-base0","v001-tight"]);
  assert.equal(sel.value,"v000-base0");
  assert.match(f.document.body.textContent,/The phase 1 root\./);
  for (const o of sel.querySelectorAll("option")) o.selected=o.value==="v001-tight";
  sel.dispatchEvent(new f.window.Event("change"));
  assert.match(f.document.querySelector(".sh-cmd pre")?.textContent ?? "",/VERSION=v001-tight/);
  f.document.querySelector("button.start").click();
  await f.document.getElementById("sd-go").onclick();
  assert.equal(f.posts.at(-1).url,"api/runs/start");
  assert.equal(f.posts.at(-1).body.version,"v001-tight");
});

test("W3.6: a saved setup carries its version; one naming a missing version falls back to the default", async () => {
  const f=await fixture();
  f.catalog.versions=[{name:"v000-base0",summary:"",parent:null},{name:"v001-tight",summary:"",parent:"v000-base0"}];
  f.catalog.default_version="v000-base0";
  const team={mode:"forum",authority:"moonshotai/kimi-k3",worker:"moonshotai/kimi-k2.7-code",athink:"max",wthink:"high",min:3,max:6,live:4,n:5};
  f.catalog.setups=[{slug:"tight",name:"Tight",team,run:{concurrency:2,retries:0,budget:10,version:"v001-tight"}},
                    {slug:"gone",name:"Gone",team,run:{concurrency:2,retries:0,budget:10,version:"v009-deleted"}}];
  await f.window.NewRun.show();
  f.click("Tight");
  assert.equal(f.document.querySelector('select[aria-label="Version"]').value,"v001-tight");
  f.click("Save this team as a setup…");
  await new Promise(r=>setTimeout(r,0));
  const saved=f.posts.find(p=>p.url==="api/setups");
  assert.equal(saved.body.run.version,"v001-tight");
  f.click("Gone");
  assert.equal(f.document.querySelector('select[aria-label="Version"]').value,"v000-base0");
  f.document.querySelector("button.start").click();
  await f.document.getElementById("sd-go").onclick();
  assert.equal(f.posts.at(-1).body.version,"v000-base0");
});

test("without versions in the catalog (an older server) no version is posted", async () => {
  const f=await fixture();
  await f.window.NewRun.show();
  assert.equal(f.document.querySelector('select[aria-label="Version"]'),null);
  f.document.querySelector("button.start").click();
  await f.document.getElementById("sd-go").onclick();
  assert.equal("version" in f.posts[0].body,false);
});
