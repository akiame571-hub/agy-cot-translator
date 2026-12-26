import assert from "node:assert/strict";
import test from "node:test";
import {
  applyChanges, BrowseController, canAutoBrowse, emptyTimeline, mergePage, ordered, pageCandidates,
  PanelBinding, refinementMessage,
} from "../src/state.ts";

const running = cid => ({ cid, title: "Conversation " + cid, runState: "RUN_STATE_RUNNING" });

test("an explicitly bound view rejects foreign and missing response IDs before updating suggestions", () => {
  const panel = new PanelBinding();
  panel.bind("A");
  panel.acceptPoll("A", running("B"));
  for (const cid of ["B", "C", "D", "E", null]) {
    assert.equal(panel.acceptPoll(cid, running("wrong"), cid), true);
    assert.deepEqual(panel.suggestion, running("B"));
    assert.deepEqual(panel.pollArgs(), { cid: "A", follow: false });
  }
});

test("an explicit panel binding survives repeated polls, retries and unbound opens", () => {
  const panel = new PanelBinding();
  panel.bind("a");
  const locked = { cid: "a", follow: false };
  assert.deepEqual(panel.pollArgs(), locked);
  panel.acceptPoll("a", running("b"));
  assert.deepEqual(panel.pollArgs(), locked);
  assert.equal(panel.bind(undefined), false);
  assert.equal(panel.bind("b", false), false);
  assert.deepEqual(panel.pollArgs(), locked);
  assert.deepEqual(panel.pollArgs(), locked);
});

test("a fresh panel locks the opener suggestion or first nonempty poll", () => {
  const panel = new PanelBinding();
  assert.equal(panel.bind("a", false), true);
  assert.deepEqual(panel.pollArgs(), { cid: "a", follow: false });
  const waiting = new PanelBinding();
  waiting.acceptPoll(null, null);
  assert.deepEqual(waiting.pollArgs(), { follow: false });
  waiting.acceptPoll("b", null);
  assert.deepEqual(waiting.pollArgs(), { cid: "b", follow: false });
  assert.equal(waiting.bind("a", false), false);
});

test("late host metadata replaces a provisional open or first poll and discards stale suggestions", () => {
  for (const source of ["open", "poll"]) {
    const panel = new PanelBinding();
    if (source === "open") panel.bind("stale", false);
    else panel.acceptPoll("stale", null);
    assert.equal(panel.explicitBound, false);
    assert.equal(panel.acceptPoll("stale", running("other"), "owner"), true);
    assert.equal(panel.explicitBound, true);
    assert.equal(panel.suggestion, null);
    assert.deepEqual(panel.pollArgs(), { cid: "owner", follow: false });
    assert.equal(panel.bind("stale", false), false);
    assert.equal(panel.acceptPoll("owner", null, "owner"), false);
  }
});

test("a host-matched first poll needs no retry and manual selections take precedence", () => {
  const panel = new PanelBinding();
  assert.equal(panel.acceptPoll("owner", null, "owner"), false);
  assert.equal(panel.explicitBound, true);
  panel.bind("picked", true);
  assert.equal(panel.acceptPoll("picked", null, "owner"), false);
  assert.deepEqual(panel.pollArgs(), { cid: "picked", follow: false });
  const following = new PanelBinding();
  following.setFollow(true);
  assert.equal(following.acceptPoll("active", null, "owner"), false);
  assert.equal(following.explicitBound, false);
  assert.deepEqual(following.pollArgs(), { follow: true });
});

test("following is local, locks the last displayed ID when disabled, and stops on manual selection", () => {
  const a = new PanelBinding();
  const b = new PanelBinding();
  a.bind("a");
  b.bind("a");
  b.setFollow(true);
  assert.deepEqual(b.pollArgs(), { follow: true });
  b.acceptPoll("b", running("a"));
  assert.equal(b.suggestion, null);
  assert.deepEqual(b.pollArgs(), { follow: true });
  b.setFollow(false);
  assert.deepEqual(b.pollArgs(), { cid: "b", follow: false });
  b.setFollow(true);
  b.bind("c");
  assert.deepEqual(b.pollArgs(), { cid: "c", follow: false });
  assert.deepEqual(a.pollArgs(), { cid: "a", follow: false });
});

test("ignore suppresses just the dismissed conversation and switch pins the displayed suggestion", () => {
  const panel = new PanelBinding();
  panel.bind("a");
  panel.acceptPoll("a", running("a"));
  assert.equal(panel.suggestion, null);
  panel.acceptPoll("a", running("b"));
  assert.deepEqual(panel.suggestion, running("b"));
  panel.dismissSuggestion();
  assert.equal(panel.suggestion, null);
  panel.acceptPoll("a", null);
  panel.acceptPoll("a", running("b"));
  assert.equal(panel.suggestion, null);
  assert.deepEqual(panel.pollArgs(), { cid: "a", follow: false });
  panel.acceptPoll("a", running("c"));
  assert.deepEqual(panel.suggestion, running("c"));
  panel.bind(panel.suggestion.cid);
  assert.equal(panel.suggestion, null);
  assert.deepEqual(panel.pollArgs(), { cid: "c", follow: false });
});

const block = (step, extra) => ({
  id: String(step), op: "upsert", step, createdAt: "2026-12-01T12:00:00Z", en: "Source " + step,
  rev: "r1", zh: null, status: "DONE", state: "idle", ...extra,
});
const page = (changes, extra) => ({
  cursor: "now", cid: "c", reset: false, changes, before: "4", hasOlder: true, ...extra,
});
const initial = () => mergePage(emptyTimeline(), page([block(4), block(5)], { reset: true }));

test("upserts replace revisions without duplicating steps, and removals are idempotent", () => {
  const old = initial();
  const updated = applyChanges(old.blocks, [
    block(4, { rev: "r2", zh: "更新" }), { op: "remove", id: "5" }, { op: "remove", id: "5" },
  ]);
  assert.equal(old.blocks.size, 2);
  assert.equal(old.blocks.get("4").rev, "r1");
  assert.deepEqual([...updated.keys()], ["4"]);
  assert.equal(updated.get("4").zh, "更新");
});

test("reset or conversation change discards old cards and pagination", () => {
  for (const flags of [{ reset: true }, { cid: "another" }]) {
    const next = mergePage(initial(), page([block(1)], { ...flags, hasOlder: false }));
    assert.deepEqual([...next.blocks.keys()], ["1"]);
    assert.equal(next.before, null);
  }
});

test("a history window sets before independently of queued completions and live polls", () => {
  const past = mergePage(initial(), page([block(5, { zh: "完成" }), block(3), block(2)], { before: "2" }), true);
  const live = mergePage(past, page([block(6)], { cursor: "new", before: "5" }));
  assert.equal(live.before, "2");
  assert.equal(live.cursor, "new");
  assert.deepEqual(ordered(live.blocks).map(b => b.step), [2, 3, 4, 5, 6]);
  assert.equal(live.blocks.get("5").zh, "完成");
  const oldest = mergePage(live, page([block(1)], { before: "1", hasOlder: false }), true);
  assert.equal(mergePage(oldest, page([])).before, null);
});

test("removing the oldest anchor moves pagination to the next surviving record", () => {
  const next = mergePage(initial(), page([{ op: "remove", id: "4", rev: "r1" }]));
  assert.equal(next.before, "5");
});

test("timestamps precede step order and separate records at a shared step survive", () => {
  const next = mergePage(initial(), page([
    block(9, { createdAt: "2026-11-30" }), block(4, { id: "4b" }), block(2),
  ]));
  assert.deepEqual(ordered(next.blocks).map(b => b.id), ["9", "2", "4", "4b", "5"]);
});

test("search matches Chinese or case-insensitive English, with trimmed whitespace", () => {
  const items = applyChanges(initial().blocks, [block(4, { zh: "继续执行" })]);
  assert.deepEqual(ordered(items, "继续").map(b => b.id), ["4"]);
  assert.deepEqual(ordered(items, "  SOURCE 5 ").map(b => b.id), ["5"]);
  assert.equal(ordered(items, "no results").length, 0);
});

test("one-click translation selects up to eight eligible visible items", () => {
  const ineligible = [{ state: "queued" }, { zh: "已译" }, { pendingFull: true }, { truncated: true },
    { status: "IN_PROGRESS" }].map((fields, i) => block(i, fields));
  const eligible = Array.from({ length: 10 }, (_, i) => block(i + 10));
  assert.deepEqual(pageCandidates([...ineligible, ...eligible]), eligible.slice(0, 8));
  assert.equal(pageCandidates([block(1, { status: "ERROR" }), block(2, { status: "CANCELED" })]).length, 2);
});

test("only stable untranslated and still-queued cards can create viewport demand", () => {
  assert.ok(canAutoBrowse(block(1)));
  assert.ok(canAutoBrowse(block(2, { state: "queued" })));
  assert.ok(canAutoBrowse(block(3, { state: "queued", zh: "原翻译" })));
  for (const fields of [
    { status: "ERROR" }, { status: "CANCELED" }, { status: "IN_PROGRESS" },
    { pendingFull: true }, { truncated: true }, { state: "error" },
    { state: "refined", zh: "校正" }, { state: "done", zh: "完成" }, { state: "fallback", zh: "回退" },
  ]) assert.equal(canAutoBrowse(block(1, fields)), false);
});

test("only an armed viewport debounces new revisions and immediately drops old demand", t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const snapshots = [];
  const browse = new BrowseController(() => snapshots.push(browse.snapshot()));
  browse.update([block(1)]);
  t.mock.timers.tick(500);
  assert.deepEqual(snapshots, []);
  browse.arm();
  browse.update([block(1), block(2)]);
  t.mock.timers.tick(200);
  browse.update([block(2), block(3)]);
  t.mock.timers.tick(99);
  assert.deepEqual(snapshots, []);
  t.mock.timers.tick(1);
  assert.deepEqual(browse.snapshot(), [{ id: "2", rev: "r1" }]);
  browse.update([block(2, { state: "queued" }), block(3)]);
  t.mock.timers.tick(200);
  assert.deepEqual(browse.snapshot(), [{ id: "2", rev: "r1" }, { id: "3", rev: "r1" }]);
  browse.update([block(2, { state: "done", zh: "好" }), block(3, { rev: "r2" })]);
  assert.deepEqual(snapshots.at(-1), []);
  t.mock.timers.tick(300);
  assert.deepEqual(snapshots.at(-1), [{ id: "3", rev: "r2" }]);
  browse.update([]);
  assert.deepEqual(snapshots.at(-1), []);
});

test("browse fills six slots newest first, retains visible requests and clears timers", t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const snapshots = [];
  const browse = new BrowseController(() => snapshots.push(browse.snapshot()));
  const rows = Array.from({ length: 9 }, (_, i) => block(i));
  browse.arm();
  browse.update(rows);
  t.mock.timers.tick(300);
  const ids = () => browse.snapshot().map(b => b.id);
  assert.deepEqual(ids(), ["8", "7", "6", "5", "4", "3"]);
  browse.update(rows.slice().reverse());
  t.mock.timers.tick(500);
  assert.deepEqual(ids(), ["8", "7", "6", "5", "4", "3"]);
  browse.update(rows.slice(0, -1));
  assert.deepEqual(ids(), ["7", "6", "5", "4", "3"]);
  t.mock.timers.tick(300);
  assert.deepEqual(ids(), ["7", "6", "5", "4", "3", "2"]);
  browse.update(rows.slice(5));
  browse.clear();
  const count = snapshots.length;
  browse.update(rows);
  t.mock.timers.tick(1000);
  assert.deepEqual(ids(), []);
  assert.equal(snapshots.length, count);
  assert.ok(snapshots.every(snapshot => snapshot.length <= 6));
});

test("AI refinement sends an isolated exact source with an unambiguous outer fence", () => {
  const en = " Review the output.\r\n```py\nprint('data')\n```\n\nKeep this line. ";
  const request = refinementMessage("current", block(2, { en }));
  assert.deepEqual(request._meta, { "com.google.antigravity/message": { target: "new" } });
  assert.equal(request.role, "user");
  const [{ type, text }] = request.content;
  assert.equal(type, "text");
  assert.ok(text.startsWith("[COT_REFINE_TASK]\n"));
  assert.ok(text.includes("cot_save_refined"));
  assert.ok(text.endsWith("````text\n" + en + "\n````"));
  const args = JSON.parse(text.split("\n").find(line => line.startsWith("{")));
  assert.deepEqual({ ...args, zh: "" }, {
    cid: "current", block_id: "2", rev: "r1", zh: "", source_tag: "ai-refine", save_for_finetune: true,
  });
});

test("empty and clipped prompts cannot be dispatched", () => {
  assert.throws(() => refinementMessage("a", block(1, { en: " \n " })));
  assert.throws(() => refinementMessage("a", block(1, { previewTruncated: true })));
});

test("a polled older correction replaces the card and skips automatic page translation", () => {
  const correction = block(4, { state: "refined", zh: "已校正", refinedBy: "manual-edit" });
  const next = mergePage(initial(), page([correction]));
  assert.equal(next.blocks.get("4").refinedBy, "manual-edit");
  assert.deepEqual(pageCandidates(ordered(next.blocks)).map(b => b.id), ["5"]);
});
