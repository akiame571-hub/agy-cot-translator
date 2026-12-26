import assert from "node:assert/strict";
import test from "node:test";
import { createHost, detectSidecar, panelHidden } from "../src/host.ts";
import { saveRevision } from "../src/transport.ts";

test("the owning frame wins over preload, SDK and location, field by field", () => {
  const win = {
    __ANTIGRAVITY_SIDECAR_CONFIG__: { token: "primary", conversationId: " A " },
    __ANTIGRAVITY_SIDECAR_SEARCH__: "token=secondary&conversationId=B",
    sidecar: { conversationId: "C" },
    location: { protocol: "blob:", search: "?conversationId=D&token=last" },
  };
  assert.deepEqual(detectSidecar(win), { token: "primary", conversationId: "A" });
  delete win.__ANTIGRAVITY_SIDECAR_CONFIG__.conversationId;
  assert.deepEqual(detectSidecar(win), { token: "primary", conversationId: "B" });
  delete win.__ANTIGRAVITY_SIDECAR_CONFIG__;
  assert.deepEqual(detectSidecar(win), { token: "secondary", conversationId: "B" });
  delete win.__ANTIGRAVITY_SIDECAR_SEARCH__;
  assert.deepEqual(detectSidecar(win), { token: "last", conversationId: "C" });
  delete win.sidecar;
  assert.deepEqual(detectSidecar(win), { token: "last", conversationId: "D" });
  win.location.search = "?token=alone";
  assert.equal(detectSidecar(win).conversationId, undefined);
  win.location.search = "?conversationId=E";
  assert.equal(detectSidecar(win).conversationId, "E");
  win.location.search = "?ordinary=field";
  assert.equal(detectSidecar(win), null);
  assert.equal(detectSidecar({}), null);
  assert.ok(detectSidecar({ location: new URL("plugin://cot-translator/panel.html") }));
  for (const protocol of ["plugin:", "http:", "https:"]) {
    for (const hostname of ["127.0.0.1", "localhost", "[::1]"]) {
      assert.ok(detectSidecar({ location: { protocol, hostname } }));
    }
  }
  assert.equal(detectSidecar({ location: { protocol: "https:", hostname: "localhost.invalid" } }), null);
});

test("plain and SDK fetch resolve APIs beside the panel under gateway and plugin paths", async t => {
  const requests = [];
  async function capture(path, init) {
    requests.push([new URL(path, window.location.href).href, init.headers["X-Sidecar-Token"]]);
    return { json: async () => ({ ok: true, result: {} }) };
  }
  t.mock.method(globalThis, "fetch", capture);
  t.after(() => { delete globalThis.window; });
  for (const [panel, api] of [
    ["http://localhost:5387/panel.html", "http://localhost:5387/api/cot_poll"],
    ["https://127.0.0.1:9999/sidecar/cot-translator/panel.html", "https://127.0.0.1:9999/sidecar/cot-translator/api/cot_poll"],
    ["plugin://cot-translator/panel.html", "plugin://cot-translator/api/cot_poll"],
    ["plugin://gateway/cot-translator/panel.html", "plugin://gateway/cot-translator/api/cot_poll"],
  ]) {
    for (const sidecar of [undefined, { fetch: capture }]) {
      globalThis.window = { location: new URL(panel + "?token=auth&conversationId=A"), sidecar };
      const host = createHost("one", {});
      await host.call("cot_poll", { viewId: "one", cid: "A" });
      assert.deepEqual(requests.pop(), [api, "auth"]);
    }
  }
});

test("native SDK receives a revision-only refine request, theme variables and keepalive deactivation", async t => {
  const requests = [];
  const applied = {};
  globalThis.window = {
    location: { protocol: "blob:" },
    __ANTIGRAVITY_SIDECAR_CONFIG__: { token: "secret", conversationId: "A" },
    sidecar: {
      async fetch(url, init) {
        requests.push({ url, ...init, body: JSON.parse(init.body) });
        return { json: async () => ({ ok: true, result: { dispatched: true } }) };
      },
    },
    addEventListener(name, func) { this[name] = func; },
  };
  globalThis.document = {
    hidden: false, documentElement: { style: { setProperty(name, value) { applied[name] = value; } } },
  };
  t.after(() => { delete globalThis.window; delete globalThis.document; });
  const host = createHost("one", { teardown: () => host.deactivate() });
  assert.ok(await host.connect());
  assert.ok(host.canRefine());
  window.message({ data: { type: "theme-change", payload: {
    cssVariables: { "--background": "#111", "--foreground": "#fff", "--border": "#bbb", display: "none" },
  } } });
  assert.deepEqual(applied, { "--background": "#111", "--foreground": "#fff", "--border": "#bbb" });
  await host.refine("A", { id: "id", rev: "rev", en: "never sent" });
  assert.equal(requests[0].url, "/api/cot_refine");
  assert.equal(requests[0].method, "POST");
  assert.equal(requests[0].headers["X-Sidecar-Token"], "secret");
  assert.deepEqual(requests[0].body, { viewId: "one", cid: "A", block_id: "id", rev: "rev" });
  window.pagehide();
  assert.equal(requests[1].keepalive, true);
  assert.deepEqual(requests[1].body, { viewId: "one", active: false });
  assert.equal(panelHidden(), false);
  window.innerHeight = 0;
  assert.equal(panelHidden(), true);
});

test("plain fetch returns JSON and preserves the server's revision conflict", async t => {
  globalThis.window = {
    __ANTIGRAVITY_SIDECAR_SEARCH__: "?token=from-query&conversationId=A", addEventListener() {},
  };
  t.after(() => { delete globalThis.window; });
  const revisions = [];
  t.mock.method(globalThis, "fetch", async (path, init) => {
    assert.equal(path, "/api/cot_settings");
    assert.equal(init.headers["X-Sidecar-Token"], "from-query");
    assert.equal(init.headers["Content-Type"], "application/json");
    revisions.push(JSON.parse(init.body).expectedRevision);
    return { json: async () => revisions.length === 1
      ? { ok: false, code: -32001, error: "conflict", data: { settingsRevision: 8 } }
      : { ok: true, result: { settingsRevision: 9 } } };
  });
  const host = createHost("one", {});
  const result = await saveRevision(
    expectedRevision => host.call("cot_settings", { expectedRevision, patch: {} }), () => 1, async () => {},
  );
  assert.deepEqual(revisions, [1, 8]);
  assert.equal(result.settingsRevision, 9);
});
