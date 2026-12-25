import assert from "node:assert/strict";
import test from "node:test";
import { makeCard } from "../src/cards.ts";

function card(t, fields = {}, actions = {}) {
  const nodes = new Map();
  const element = () => ({
    dataset: {}, classList: { toggle() {} }, append() {}, after() {}, focus() {},
    setAttribute(key, value) { this[key] = value; },
  });
  const find = selector => {
    if (!nodes.has(selector)) nodes.set(selector, element());
    return nodes.get(selector);
  };
  const cloneNode = () => ({ ...element(), querySelector: find });
  globalThis.document = {
    querySelector: () => ({ content: { firstElementChild: { cloneNode } } }),
    createElement: element, createDocumentFragment: element, createTextNode: text => text,
  };
  t.after(() => { delete globalThis.document; });
  find(".editor").hidden = true;
  const notices = [];
  makeCard({
    id: "b", rev: "r", status: "DONE", state: "done", en: "Review.", zh: "检查。", fallbacks: 0, ...fields,
  }, "bilingual", () => {}, message => notices.push(message), { close() {}, ...actions });
  return { find, notices };
}

test("AI controls follow host capability and the source text", async t => {
  assert.equal(card(t).find(".refine").hidden, true);
  let dispatched = 0;
  const actions = { refine: async () => { dispatched++; } };
  assert.equal(card(t, { en: "  " }, actions).find(".refine").hidden, true);
  const { find, notices } = card(t, { state: "refined", refinedBy: "ai-refine" }, actions);
  assert.equal(find(".outcome").textContent, "✨ AI 精翻");
  assert.equal(find(".refine").hidden, false);
  const dispatch = find(".refine").onclick();
  assert.equal(find(".refine").disabled, true);
  await dispatch;
  assert.equal(dispatched, 1);
  assert.equal(notices.at(-1), "已派发后台 AI 精翻，完成后自动更新");
});

test("inline edits preserve whitespace and stay open after a failed save", async t => {
  const saved = [];
  const { find, notices } = card(t, { state: "refined", refinedBy: "manual-edit" }, {
    async save(text) {
      saved.push(text);
      if (saved.length === 1) throw new Error("保存失败");
    },
  });
  const submit = () => find(".editor").onsubmit({ preventDefault() {} });
  assert.equal(find(".outcome").textContent, "已手动校正");
  find(".edit").onclick();
  assert.equal(find("textarea").value, "检查。");
  find("textarea").value = "   ";
  await submit();
  assert.equal(saved.length, 0);
  const correction = "  校正。\n  `code`";
  find("textarea").value = correction;
  await submit();
  assert.equal(notices.at(-1), "保存失败");
  assert.equal(find(".editor").hidden, false);
  assert.equal(find("textarea").value, correction);
  await submit();
  assert.deepEqual(saved, [correction, correction]);
  assert.equal(find(".editor").hidden, true);
});
