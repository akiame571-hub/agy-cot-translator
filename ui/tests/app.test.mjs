import assert from "node:assert/strict";
import test from "node:test";
import { setImmediate as flush } from "node:timers/promises";
import { App } from "@modelcontextprotocol/ext-apps";

// Exercise the panel entry point with a simulated host and a one-card viewport.
function panelDom(t) {
  function element() {
    const selectors = new Map();
    return {
      value: "", dataset: {}, children: [], classList: { toggle() {}, contains: () => false },
      addEventListener(name, handler) { this[name] = handler; },
      querySelector(selector) {
        if (selector.includes(":not")) return null;
        if (!selectors.has(selector)) selectors.set(selector, element());
        return selectors.get(selector);
      },
      setAttribute() {}, hidePopover() {}, add() {},
      replaceChildren(...nodes) { this.children = nodes; },
      append(...nodes) { this.children.push(...nodes); },
      get childElementCount() { return this.children.length; },
      insertBefore(node, next) { this.children.splice(next ? this.children.indexOf(next) : this.children.length, 0, node); },
      replaceWith(node) { cards.children[cards.children.indexOf(this)] = node; },
      remove() { cards.children.splice(cards.children.indexOf(this), 1); },
      getBoundingClientRect() {
        const top = this === stream ? 0 : cards.children.indexOf(this) * 100 - stream.scrollTop;
        return { top, bottom: top + 100, height: 100 };
      },
    };
  }
  const root = element();
  const get = id => root.querySelector(id);
  const cards = get("cards");
  const stream = get("stream");
  Object.assign(stream, { scrollHeight: 400, clientHeight: 100, scrollTop: 0 });
  globalThis.document = {
    ...element(), hidden: false, getElementById: get, querySelectorAll: () => [],
    querySelector: () => ({ content: { firstElementChild: { cloneNode: element } } }),
    createElement: element, createDocumentFragment: element, createTextNode: text => text,
  };
  globalThis.window = { ...element(), setTimeout };
  globalThis.Option = class {};
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };
  t.after(() => {
    for (const key of ["window", "document", "Option", "ResizeObserver"]) delete globalThis[key];
  });
  return { get, stream, cards };
}

const reply = structuredContent => ({ structuredContent, content: [] });
const block = step => ({
  op: "upsert", id: String(step), step, rev: "r", en: "Source", zh: null, status: "DONE", state: "idle",
});
const pollReply = (args, fields = {}) => reply({
  cid: args.cid ?? "a", reset: !args.cursor, cursor: "cursor", hasOlder: true, before: "1",
  changes: args.cursor ? [] : [1, 2, 3, 4].map(block), settingsRevision: 1, modelGeneration: 1,
  models: [], activeModel: { status: "ok" }, worker: { state: "stopped" }, server: {}, nextPollMs: 900,
  settings: { revision: 1, autoTranslate: true, beamMode: 2, displayMode: "bilingual", modelSelection: "auto" },
  ...fields,
});

async function mountPanel(t, callServerTool) {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const dom = panelDom(t);
  let host;
  t.mock.method(App.prototype, "connect", async function () { host = this; });
  t.mock.method(App.prototype, "getHostCapabilities", () => ({ serverTools: {} }));
  t.mock.method(App.prototype, "callServerTool", callServerTool);
  async function advance(ms) {
    t.mock.timers.tick(ms);
    await flush();
  }
  // Each test needs a fresh instance of the panel entry point.
  await import(`../src/app.ts?test=${encodeURIComponent(t.name)}`);
  return { ...dom, host, advance };
}

async function mountSidecar(t, config, viewport = {}) {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const dom = panelDom(t);
  const polls = [];
  const responses = [];
  Object.assign(window, viewport, {
    __ANTIGRAVITY_SIDECAR_CONFIG__: config,
    sidecar: {
      async fetch(path, init) {
        const args = JSON.parse(init.body);
        if (path === "/api/cot_conversations") {
          return { json: async () => ({ ok: true, result: { conversations: [{ cid: "picked", title: "Picked" }] } }) };
        }
        assert.equal(path, "/api/cot_poll");
        polls.push({ ...args, keepalive: init.keepalive });
        const result = args.active ? pollReply(args, responses.shift()).structuredContent : { active: false };
        return { json: async () => ({ ok: true, result }) };
      },
    },
  });
  t.mock.method(App.prototype, "connect", () => assert.fail("unexpected MCP session"));
  await import(`../src/app.ts?test=${encodeURIComponent(t.name)}`);
  async function advance(ms) {
    t.mock.timers.tick(ms);
    await flush();
  }
  return { ...dom, polls, responses, advance };
}

test("prewarmed sidecar waits for a visible viewport and only polls its owning conversation", async t => {
  const { cards, polls, responses, advance } = await mountSidecar(t, { conversationId: "A" },
    { innerWidth: 0, innerHeight: 0 });
  await advance(60000);
  assert.equal(polls.length, 0);
  window.innerHeight = 600;
  window.resize();
  await advance(900);
  assert.equal(polls.length, 0);
  window.innerWidth = 350;
  window.resize();
  await advance(0);
  assert.equal(polls.length, 1);
  assert.equal(cards.children.length, 4);
  responses.push({ cid: "E", reset: true, changes: [block(88)] });
  await advance(900);
  assert.equal(cards.children.length, 4);
  assert.equal(cards.children[0].dataset.id, "1");
  window.innerHeight = 0;
  window.resize();
  window.resize();
  await advance(60000);
  assert.equal(polls.length, 3);
  assert.deepEqual(polls.at(-1), { viewId: polls[0].viewId, active: false, keepalive: true });
  window.innerHeight = 600;
  window.resize();
  await advance(0);
  assert.equal(polls.length, 4);
  assert.ok(polls.filter(p => p.active).every(p => p.cid === "A" && !p.follow && p.viewId === polls[0].viewId));
  window.beforeunload();
  window.pagehide();
  await advance(60000);
  assert.equal(polls.length, 5);
  assert.equal(polls.at(-1).active, false);
});

test("a sidecar without a CID never guesses a conversation and activates after a pick", async t => {
  const { get, polls, advance } = await mountSidecar(t, { token: "auth" });
  await advance(60000);
  assert.equal(get("empty").textContent, "请从上方选择一个对话");
  assert.equal(polls.length, 0);
  get("refresh").onclick();
  await flush();
  assert.equal(polls.length, 0);
  get("choices").children[0].onclick();
  await advance(0);
  assert.equal(polls[0].cid, "picked");
  assert.equal(polls[0].follow, false);
  assert.equal(get("conversationTitle").textContent, "Picked");
  window.pagehide();
});

test("late host metadata drops the stale page, re-polls immediately and respects a dropdown pick", async t => {
  const polls = [];
  let hostCid = null;
  const { get, host, cards, advance } = await mountPanel(t, async ({ name, arguments: args }) => {
    if (name === "cot_conversations") return reply({ conversations: [{ cid: "picked", title: "Picked" }] });
    assert.equal(name, "cot_poll");
    polls.push(args);
    return pollReply(args, { hostCid });
  });
  const stale = pollReply({ cid: "stale" }, { bound: false });
  host.ontoolresult(stale);
  await advance(0);
  assert.equal(polls[0].cid, "stale");
  assert.equal(cards.children.length, 4);
  hostCid = "owner";
  await advance(900);
  assert.equal(cards.children.length, 0);
  await advance(0);
  assert.deepEqual(polls.at(-1), { viewId: polls[0].viewId, cid: "owner", follow: false, active: true });
  assert.equal(get("conversationTitle").textContent, "owner");
  assert.equal(cards.children.length, 4);

  get("refresh").onclick();
  await flush();
  get("choices").children[0].onclick();
  await advance(0);
  assert.equal(polls.at(-1).cid, "picked");
  host.ontoolresult(stale);
  host.ontoolresult(pollReply({ cid: "owner" }, { bound: true, hostCid }));
  await advance(900);
  assert.equal(polls.at(-1).cid, "picked");
  assert.equal(get("conversationTitle").textContent, "Picked");
  await host.onteardown();
});

test("batch skips peeking cards and accepts 24px or a quarter of a short card", async t => {
  const batches = [];
  const { get, cards, host, advance } = await mountPanel(t, async ({ name, arguments: args }) => {
    if (name === "cot_conversations") return reply({ conversations: [] });
    if (name === "cot_translate") {
      batches.push(args.blocks.map(block => block.id));
      return reply({ results: [] });
    }
    return pollReply(args);
  });
  await advance(0);
  const setRect = (index, top, bottom, height = bottom - top) => {
    cards.children[index].getBoundingClientRect = () => ({ top, bottom, height });
  };
  setRect(0, -77, 23);
  setRect(1, 23, 47);
  setRect(2, 47, 99);
  setRect(3, 99, 199);
  get("batch").onclick();
  await advance(0);
  assert.deepEqual(batches[0], ["2", "3"]);
  await advance(0);
  setRect(0, -76, 24);
  setRect(1, 24, 50, 0);
  setRect(2, 50, 90);
  setRect(3, 90, 130);
  get("batch").onclick();
  await advance(0);
  assert.deepEqual(batches[1], ["1", "2", "3", "4"]);
  await host.onteardown();
});

test("panel guards layout, navigation and teardown while publishing active viewport snapshots", async t => {
  const polls = [];
  const manual = Promise.withResolvers();
  const delayed = Promise.withResolvers();
  let hold = false;
  const { get, stream, cards, host, advance } = await mountPanel(t, async ({ name, arguments: args }) => {
    if (name === "cot_conversations") return reply({ conversations: [] });
    if (name === "cot_translate") return manual.promise;
    assert.equal(name, "cot_poll");
    polls.push(args);
    if (!args.active) return reply({ active: false });
    if (hold) return delayed.promise;
    return pollReply(args);
  });
  await advance(0);
  assert.equal(polls[0].active, true);
  assert.equal(cards.children.length, 4);
  get("filter").oninput();
  stream.onscroll();
  window.resize();
  await advance(900);
  assert.equal(polls.length, 2);
  assert.ok(polls.every(p => !p.browse));
  get("latest").onclick();
  stream.wheel({ deltaY: -1 });
  stream.scrollTop = 99; // Only one pixel of the preceding card is visible.
  stream.onscroll();
  await advance(299);
  assert.equal(polls.length, 2);
  await advance(1);
  assert.deepEqual(polls.at(-1).browse, [{ id: "2", rev: "r" }]);
  stream.scrollTop = 0;
  stream.onscroll();
  await advance(0);
  assert.ok(!polls.at(-1).browse);
  get("latest").onclick();
  await advance(300);
  assert.equal(polls.length, 4);
  get("older").onclick();
  await advance(0);
  assert.equal(polls.at(-1).before, "1");
  await advance(300);
  assert.deepEqual(polls.at(-1).browse, [{ id: "1", rev: "r" }]);

  cards.children[0].querySelector(".translate").onclick();
  for (const cid of ["b", "a"]) host.ontoolinput({ arguments: { conversation_id: cid } });
  await advance(0);
  assert.equal(polls.at(-1).cid, "a");
  assert.ok(!polls.at(-1).browse);
  const count = polls.length;
  manual.resolve(reply({ results: [{ ...block(1), zh: "过时", state: "done" }] }));
  await flush();
  await advance(0);
  assert.equal(cards.children[0].querySelector(".zh").hidden, true);
  assert.equal(polls.length, count);

  document.hidden = true;
  document.visibilitychange();
  await advance(60000);
  assert.equal(polls.length, count + 1);
  assert.deepEqual(polls.at(-1), { viewId: polls[0].viewId, active: false });
  hold = true;
  document.hidden = false;
  document.visibilitychange();
  await advance(0);
  assert.ok(polls.at(-1).active && !polls.at(-1).browse);
  await host.onteardown();
  delayed.resolve(reply({ cid: "late" }));
  await flush();
  await advance(60000);
  assert.equal(polls.length, count + 3);
  assert.deepEqual(polls.at(-1), { viewId: polls[0].viewId, active: false });
});
