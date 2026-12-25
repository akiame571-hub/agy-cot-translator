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
      setAttribute() {}, replaceChildren() {}, append() {}, add() {},
      insertBefore(node, next) { this.children.splice(next ? this.children.indexOf(next) : this.children.length, 0, node); },
      replaceWith(node) { cards.children[cards.children.indexOf(this)] = node; },
      remove() { cards.children.splice(cards.children.indexOf(this), 1); },
      getBoundingClientRect() {
        const top = this === stream ? 0 : cards.children.indexOf(this) * 100 - stream.scrollTop;
        return { top, bottom: top + 100 };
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

test("panel guards layout, navigation and teardown while publishing active viewport snapshots", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { get, stream, cards } = panelDom(t);
  const polls = [];
  const manual = Promise.withResolvers();
  const delayed = Promise.withResolvers();
  let hold = false;
  let host;
  const reply = structuredContent => ({ structuredContent, content: [] });
  const block = step => ({
    op: "upsert", id: String(step), step, rev: "r", en: "Source", zh: null, status: "DONE", state: "idle",
  });
  t.mock.method(App.prototype, "connect", async function () { host = this; });
  t.mock.method(App.prototype, "getHostCapabilities", () => ({ serverTools: {} }));
  t.mock.method(App.prototype, "callServerTool", async ({ name, arguments: args }) => {
    if (name === "cot_conversations") return reply({ conversations: [] });
    if (name === "cot_translate") return manual.promise;
    assert.equal(name, "cot_poll");
    polls.push(args);
    if (!args.active) return reply({ active: false });
    if (hold) return delayed.promise;
    return reply({
      cid: args.cid ?? "a", reset: !args.cursor, cursor: "cursor", hasOlder: true, before: "1",
      changes: args.cursor ? [] : [1, 2, 3, 4].map(block), settingsRevision: 1, modelGeneration: 1,
      models: [], activeModel: { status: "ok" }, worker: { state: "stopped" }, server: {}, nextPollMs: 900,
      settings: { autoTranslate: true, beamMode: 2, displayMode: "bilingual", modelSelection: "auto" },
    });
  });
  async function advance(ms) {
    t.mock.timers.tick(ms);
    await flush();
  }
  await import("../src/app.ts");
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
  stream.scrollTop = 100;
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
