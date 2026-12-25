import assert from "node:assert/strict";
import test from "node:test";
import { setImmediate as flush } from "node:timers/promises";
import { callLimit, PollLoop, saveRevision } from "../src/transport.ts";

test("the global call limit releases slots on success and failure, in FIFO order", async () => {
  const run = callLimit(3);
  const started = [];
  let active = 0;
  let peak = 0;
  const jobs = Array.from({ length: 13 }, (_, index) => run(async () => {
    started.push(index);
    peak = Math.max(peak, ++active);
    await flush();
    active--;
    if (!index) throw new Error("test failure");
    return index;
  }));
  const results = await Promise.allSettled(jobs);
  assert.equal(peak, 3);
  assert.equal(results[0].status, "rejected");
  assert.equal(results.at(-1).value, 12);
  assert.deepEqual(started, Array.from({ length: 13 }, (_, index) => index));
});

test("polls serialize and coalesce refreshes, follow nextPollMs, and pause while hidden", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const ticks = [];
  let hidden = false;
  const loop = new PollLoop(() => new Promise(resolve => ticks.push(resolve)), () => hidden, assert.fail);
  loop.start();
  t.mock.timers.tick(0);
  assert.equal(ticks.length, 1);
  const waiting = [loop.refresh(), loop.refresh()];
  t.mock.timers.tick(5000);
  assert.equal(ticks.length, 1);
  ticks[0](900);
  await flush();
  t.mock.timers.tick(0);
  assert.equal(ticks.length, 2);
  ticks[1](225);
  await Promise.all(waiting);
  t.mock.timers.tick(224);
  assert.equal(ticks.length, 2);
  t.mock.timers.tick(1);
  assert.equal(ticks.length, 3);
  hidden = true;
  const queued = loop.refresh();
  loop.visibilityChanged();
  await queued;
  await loop.refresh();
  ticks[2](300);
  await flush();
  t.mock.timers.tick(60000);
  assert.equal(ticks.length, 3);
  hidden = false;
  loop.visibilityChanged();
  t.mock.timers.tick(0);
  assert.equal(ticks.length, 4);
  loop.stop();
  ticks[3](900);
  await flush();
  t.mock.timers.tick(10000);
  assert.equal(ticks.length, 4);
});

test("a hidden start and a canceled visible timer stay silent until visibility returns", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let hidden = true;
  let calls = 0;
  const loop = new PollLoop(async () => { calls++; return 300; }, () => hidden, assert.fail);
  loop.start();
  t.mock.timers.tick(60000);
  assert.equal(calls, 0);
  hidden = false;
  loop.visibilityChanged();
  t.mock.timers.tick(0);
  await flush();
  assert.equal(calls, 1);
  hidden = true;
  loop.visibilityChanged();
  t.mock.timers.tick(60000);
  assert.equal(calls, 1);
  loop.stop();
  hidden = false;
  loop.visibilityChanged();
  t.mock.timers.tick(60000);
  assert.equal(calls, 1);
});

test("a revision conflict refreshes then retries once with the freshest revision", async () => {
  for (const [server, refreshed] of [[4, 6], [8, 4]]) {
    let current = 2;
    const log = [];
    const outcome = await saveRevision(async rev => {
      log.push(rev);
      if (rev === 2) throw { code: -32001, data: { settingsRevision: server } };
      return "saved";
    }, () => current, async () => { log.push("poll"); current = refreshed; });
    assert.equal(outcome, "saved");
    assert.deepEqual(log, [2, "poll", Math.max(server, refreshed)]);
  }
});

test("ordinary tool errors propagate without retrying the write", async () => {
  await assert.rejects(saveRevision(async () => { throw new Error("missing model"); },
    () => 0, assert.fail), /missing model/);
});
