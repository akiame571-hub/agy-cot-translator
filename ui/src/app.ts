import {
  App, applyDocumentTheme, applyHostStyleVariables, type McpUiHostContext,
} from "@modelcontextprotocol/ext-apps";
import { makeCard } from "./cards.ts";
import {
  applyChanges, BrowseController, emptyTimeline, mergePage, ordered, pageCandidates, PanelBinding, refinementMessage,
  type ActiveConversation, type Block, type Mode, type Page, type Settings,
} from "./state.ts";
import { callLimit, PollLoop, saveRevision } from "./transport.ts";

interface Model { id: string; label: string }
interface ActiveModel {
  id: string | null;
  label: string | null;
  status: "ok" | "fallback" | "error";
  reason: string | null;
  fallbackId: string | null;
}
interface PublicState {
  settingsRevision: number;
  settings: Settings & { revision: number };
  models: Model[];
  activeModel: ActiveModel;
  modelGeneration: number;
}
interface WorkerInfo {
  state: "stopped" | "starting" | "ready" | "busy" | "stopping" | "failed";
  pid: number | null;
  computeType: string | null;
  idleRemainingMs: number | null;
  queued: number;
  error: string | null;
  rssMiB: number;
  peakMiB: number;
  privateMiB: number;
}
interface PollResult extends PublicState, Page {
  hostCid?: string | null;
  suggestedActive: ActiveConversation | null;
  worker: WorkerInfo;
  server: { rssMiB: number; cacheHits: number; cacheMisses: number; cacheRows: number; feedbackCount: number };
  catchingUp: boolean;
  hasMore: boolean;
  nextPollMs: number;
}
interface OpenResult {
  serverVersion: string;
  bound: boolean;
  cid: string | null;
  hostCid?: string | null;
  suggestedCid: string | null;
  settings: Omit<PublicState["settings"], "modelSelection">;
  activeModel: ActiveModel;
  worker: Pick<WorkerInfo, "state" | "rssMiB">;
}
interface Conversation extends ActiveConversation {
  updatedAt: number;
  thinkingCount: number;
  isSubagent: boolean;
}
interface Conversations {
  conversations: Conversation[];
  cursor: string | null;
  hasMore: boolean;
  suggestedCid: string | null;
}
interface Results {
  cot_poll: PollResult;
  cot_conversations: Conversations;
  cot_settings: PublicState;
  cot_translate: { accepted: number; cached: number; stale: number; busy: number; results: Block[] };
  cot_save_refined: { saved: boolean; feedbackCount: number; codeSpanWarning: boolean };
  cot_unload: { worker: WorkerInfo };
}

const app = new App({ name: "cot-translator", version: "0.1.0" }, {}, { autoResize: false });
const viewId = Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, "0")).join("");
const limited = callLimit(3);
const byId = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T;
const button = (id: string) => byId<HTMLButtonElement>(id);
const input = (id: string) => byId<HTMLInputElement>(id);
const stream = byId("stream");
const cards = byId("cards");
const filter = input("filter");
const models = byId<HTMLSelectElement>("models");
const idle = input("idle");
let connected = false;
let tornDown = false;
let timeline = emptyTimeline();
let settings: Settings = {
  displayMode: "bilingual", autoFollow: false, autoTranslate: true, beamMode: 2,
  modelSelection: "auto", idleTimeoutSec: 75, showCodeRaw: true,
};
let revision = 0;
let launchMode: Mode | undefined;
const binding = new PanelBinding();
let navigation = 0;
let historyRequested = false;
let noticeTimer: number;
let saving = Promise.resolve();

function notice(text: string) {
  if (tornDown) return;
  const node = byId("notice");
  node.textContent = text;
  node.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = window.setTimeout(() => node.hidden = true, 2800);
}

function onError(error: unknown) {
  const message = error instanceof Error ? error.message : String(error);
  notice(message);
  if (!timeline.cursor) byId("empty").textContent = connected
    ? "连接翻译服务失败，正在重试..." : "连接翻译服务失败，请重新打开面板";
}

function call<K extends keyof Results>(name: K, args: Record<string, unknown>): Promise<Results[K]> {
  const route = navigation;
  return limited(async () => {
    if (!connected || !app.getHostCapabilities()?.serverTools) throw new Error("宿主未启用服务工具");
    if ((name === "cot_poll" || name === "cot_translate") && (route !== navigation || document.hidden)) {
      throw new Error("面板已切换");
    }
    const result = await app.callServerTool({ name, arguments: args });
    if (result.isError || !result.structuredContent) {
      const text = result.content.find(item => item.type === "text");
      throw new Error(text?.text || "翻译服务响应异常");
    }
    return result.structuredContent as unknown as Results[K];
  });
}

function mode() {
  return launchMode ?? settings.displayMode;
}

function syncControls() {
  for (const node of document.querySelectorAll<HTMLButtonElement>(".segment button")) {
    const { mode: display, auto, beam } = node.dataset;
    const selected = display === mode() || auto === String(settings.autoTranslate) || beam === String(settings.beamMode);
    node.setAttribute("aria-pressed", String(selected));
  }
  input("follow").checked = binding.followActive;
  models.value = settings.modelSelection;
  if (document.activeElement !== idle) idle.value = String(settings.idleTimeoutSec);
  byId("seconds").textContent = `${idle.value} 秒`;
}

function showModel(model: ActiveModel, compute?: string | null) {
  const badge = byId("modelState");
  badge.textContent = { ok: "已启用", fallback: "已回退", error: "不可用" }[model.status];
  badge.dataset.tone = { ok: "good", fallback: "warn", error: "error" }[model.status];
  byId("model").textContent = model.label ? `${model.label} · ${compute || "int8"}` : "模型不可用";
  badge.title = byId("model").title = [model.reason, model.fallbackId].filter(Boolean).join(" · ");
}

let modelOptions = "";
function applySettings(state: PublicState) {
  if (state.settingsRevision < revision) return;
  revision = state.settingsRevision;
  settings = state.settings;
  if (!settings.autoTranslate) browse.clear(false);
  const options = JSON.stringify([state.models, state.activeModel.id, settings.modelSelection]);
  if (options !== modelOptions) {
    modelOptions = options;
    models.replaceChildren(new Option("自动优先满血版 (auto)", "auto"));
    for (const model of state.models) {
      const status = model.id === state.activeModel.id ? "使用中" : "可用";
      models.add(new Option(`${model.label} · ${status}`, model.id));
    }
    if (settings.modelSelection !== "auto" && !state.models.some(m => m.id === settings.modelSelection)) {
      models.add(new Option(`${settings.modelSelection} · 缺失`, settings.modelSelection));
    }
  }
  showModel(state.activeModel);
  syncControls();
}

function save(patch: Partial<Settings>) {
  saving = saving.then(async () => {
    const result = await saveRevision(
      expectedRevision => call("cot_settings", { expectedRevision, patch }),
      () => revision, () => loop.refresh(),
    );
    if (patch.displayMode) launchMode = undefined;
    applySettings(result);
    draw();
    void loop.refresh();
  }).catch(error => {
    syncControls();
    onError(error);
  });
  return saving;
}

function showWorker(worker: Pick<WorkerInfo, "state" | "rssMiB"> & Partial<WorkerInfo>) {
  const label = {
    stopped: "Worker 休眠", starting: "加载模型中...", ready: "就绪",
    busy: "翻译中", stopping: "卸载中...", failed: "异常",
  }[worker.state];
  let info = `${label} · ${Math.round(worker.rssMiB)} MiB`;
  if (worker.state === "busy") info = `翻译中 · 队列 ${worker.queued ?? 0}`;
  if (worker.state === "ready" && worker.peakMiB) info += ` (峰值 ${Math.round(worker.peakMiB)})`;
  if (worker.idleRemainingMs != null) info += ` · ${Math.ceil(worker.idleRemainingMs / 1000)}s`;
  byId("workerDot").dataset.state = worker.state;
  byId("worker").textContent = info;
  byId("worker").title = worker.error || (worker.pid
    ? `PID ${worker.pid} · RSS ${Math.round(worker.rssMiB)} MiB · 专用 ${Math.round(worker.privateMiB ?? 0)} MiB` : "");
  button("unload").disabled = worker.state === "stopped" || worker.state === "stopping";
}

function telemetry(result: PollResult) {
  showWorker(result.worker);
  showModel(result.activeModel, result.worker.computeType);
  const { rssMiB, cacheHits, cacheMisses, cacheRows, feedbackCount } = result.server;
  const hits = Math.round(100 * cacheHits / (cacheHits + cacheMisses || 1));
  byId("server").textContent = `服务 ${Math.round(rssMiB)} MiB · 缓存命中 ${hits}%`;
  const feedback = `已积累 ${feedbackCount ?? 0} 条精翻/校正语料，可用于增量微调`;
  byId("feedback").textContent = feedback;
  byId("server").title = `${cacheRows} 条缓存 · ${cacheHits} 次命中 · ${cacheMisses} 次未命中\n${feedback}`;
}

function refinementActions(cid: string, block: Block) {
  return {
    refine: app.getHostCapabilities()?.message ? async () => {
      const request = refinementMessage(cid, block);
      const result = await app.sendMessage(request as Parameters<App["sendMessage"]>[0]);
      if (result.isError) throw new Error("宿主拒绝了后台精翻请求");
    } : undefined,
    save: async (zh: string) => {
      const result = await call("cot_save_refined", {
        cid, block_id: block.id, rev: block.rev, zh, source_tag: "manual-edit", save_for_finetune: true,
      });
      if (!result.saved) throw new Error("保存校正失败");
      notice(result.codeSpanWarning ? "已保存校正，请检查代码块数量" : "已保存校正");
      void loop.refresh();
    },
    close: () => draw(),
  };
}

const rendered = new Map<string, { block: Block; node: HTMLElement; mode: Mode }>();
const pending = new Set<string>();
const browse = new BrowseController(() => void loop.refresh());
let suppressScroll = true;
let lastScrollTop = stream.scrollTop;

function resetNavigation() {
  navigation++;
  browse.clear(false);
  pending.clear();
  historyRequested = false;
  button("older").disabled = false;
  suppressScroll = true;
}

function nearBottom() {
  return stream.scrollHeight - stream.scrollTop - stream.clientHeight < 64;
}

function visibleBlocks() {
  const bounds = stream.getBoundingClientRect();
  const blocks: Block[] = [];
  for (const node of cards.children) {
    const rect = node.getBoundingClientRect();
    if (rect.top >= bounds.bottom) break;
    if (rect.bottom <= bounds.top) continue;
    const overlap = Math.min(rect.bottom, bounds.bottom) - Math.max(rect.top, bounds.top);
    if (rect.height !== 0 && overlap < Math.min(24, Math.max(1, rect.height * 0.25))) continue;
    const block = timeline.blocks.get((node as HTMLElement).dataset.id!);
    if (block) blocks.push(block);
  }
  return blocks;
}

function manualCandidates(visible: Block[]) {
  return pageCandidates(visible.filter(block => !pending.has(block.id)));
}

function syncScroll() {
  lastScrollTop = stream.scrollTop;
  const visible = visibleBlocks();
  if (nearBottom()) {
    byId("latest").hidden = true;
    browse.clear();
  } else if (settings.autoTranslate && !document.hidden) {
    browse.update(visible);
  }
  button("batch").disabled = !manualCandidates(visible).length;
}

function draw(reason: "reset" | "older" | "live" | "filter" | "update" = "update") {
  suppressScroll = true;
  const stick = nearBottom();
  const viewport = stream.getBoundingClientRect();
  const anchor = Array.from(cards.children).find(node => node.getBoundingClientRect().bottom > viewport.top);
  const top = anchor?.getBoundingClientRect().top;
  const lastId = (cards.lastElementChild as HTMLElement | null)?.dataset.id;
  const rows = ordered(timeline.blocks, filter.value);
  const ids = new Set(rows.map(block => block.id));
  for (const [id, item] of rendered) {
    if (ids.has(id)) continue;
    item.node.remove();
    rendered.delete(id);
  }
  for (const [index, block] of rows.entries()) {
    let entry = rendered.get(block.id);
    // Keep the live textarea and selection while a pending translation arrives.
    const editing = entry?.block.rev === block.rev && entry.node.querySelector(".editor:not([hidden])");
    if (!entry || (!editing && (entry.block !== block || entry.mode !== mode()))) {
      const old = entry?.node;
      const collapsed = old?.querySelector<HTMLElement>(".collapse")?.hidden === false
        ? old.classList.contains("collapsed") : undefined;
      const node = makeCard(block, mode(), () => void translate([block]), notice,
        refinementActions(timeline.cid!, block), collapsed);
      old?.replaceWith(node);
      entry = { node, block, mode: mode() };
      rendered.set(block.id, entry);
    }
    if (cards.children[index] !== entry.node) cards.insertBefore(entry.node, cards.children[index] ?? null);
  }
  byId("empty").hidden = rows.length > 0;
  byId("empty").textContent = filter.value.trim() ? "没有匹配的思维链"
    : timeline.cid ? "等待当前对话产生思维链" : "暂无可用对话";
  button("older").hidden = !timeline.before;

  if (reason === "filter" || (reason === "older" && stick)) {
    stream.scrollTop = 0;
    byId("latest").hidden = true;
  } else if (reason === "reset" || (stick && reason !== "older")) {
    stream.scrollTop = stream.scrollHeight;
  } else {
    const current = anchor && rendered.get((anchor as HTMLElement).dataset.id!)?.node;
    if (current && top !== undefined) stream.scrollTop += current.getBoundingClientRect().top - top;
    if (reason === "live" && lastId && ids.has(lastId) && lastId !== rows.at(-1)?.id) {
      byId("latest").hidden = false;
    }
  }
  syncScroll();
}

async function translate(blocks: Block[]) {
  const route = navigation;
  const cid = timeline.cid;
  if (!cid || cid !== binding.boundCid || !blocks.length || blocks.some(block => pending.has(block.id))) return;
  const first = blocks[0];
  const force = blocks.length === 1 && (first.zh !== null || first.state === "error" || first.truncated || first.pendingFull);
  blocks.forEach(block => pending.add(block.id));
  syncScroll();
  try {
    const response = await call("cot_translate", {
      viewId, cid, blocks: blocks.map(({ id, rev }) => ({ id, rev })), beam: settings.beamMode, force,
    });
    if (route !== navigation || cid !== timeline.cid) return;
    const fresh = response.results.filter(block => timeline.blocks.get(block.id)?.rev === block.rev);
    timeline.blocks = applyChanges(timeline.blocks, fresh);
    if (response.busy) notice("翻译队列已满或模型不可用");
    else if (response.stale) notice("原文已更新，正在刷新");
    if (fresh.length) draw();
    await loop.refresh();
  } catch (error) {
    if (route === navigation) onError(error);
  } finally {
    if (route === navigation) {
      blocks.forEach(block => pending.delete(block.id));
      syncScroll();
    }
  }
}

let nextTitleRefresh = 0;
function showConversation(row?: Conversation) {
  byId("conversationTitle").textContent = row?.title ?? timeline.cid ?? "选择对话";
  byId("running").hidden = row?.runState !== "RUN_STATE_RUNNING";
}

async function refreshTitle(cid: string) {
  // A query searches every transcript. Most active conversations are on the first page.
  const recent = await call("cot_conversations", { includeSubagents: true, limit: 12 });
  let current = recent.conversations.find(row => row.cid === cid);
  if (!current && recent.hasMore && timeline.cid === cid) {
    const result = await call("cot_conversations", { query: cid, includeSubagents: true, limit: 1 });
    current = result.conversations.find(row => row.cid === cid);
  }
  if (timeline.cid === cid && current) showConversation(current);
}

function showSuggestion() {
  const suggestion = binding.suggestion;
  byId("suggestion").hidden = !suggestion;
  if (suggestion) {
    const label = byId("suggestionTitle");
    label.textContent = label.title = suggestion.title;
  }
}

function navigate(cid: string | null | undefined, explicit = true) {
  if (!binding.bind(cid, explicit)) return;
  resetNavigation();
  input("follow").checked = false;
  showSuggestion();
  if (filter.value) {
    filter.value = "";
    draw("filter");
  }
  void loop.refresh();
}

let lastGeneration: number | undefined;
let lastBeam: number | undefined;
async function poll(): Promise<number> {
  const route = navigation;
  const older = historyRequested && !!timeline.before;
  const before = older ? timeline.before : null;
  const demand = browse.snapshot();
  historyRequested = false;
  const args = {
    viewId, active: true, ...binding.pollArgs(), ...(timeline.cursor ? { cursor: timeline.cursor } : {}),
    ...(demand.length ? { browse: demand } : {}),
    ...(before ? { before } : {}),
  };
  try {
    const result = await call("cot_poll", args);
    if (route !== navigation || document.hidden || !connected) return 0;
    if (binding.acceptPoll(result.cid, result.suggestedActive, result.hostCid)) {
      resetNavigation();
      timeline = emptyTimeline();
      showConversation();
      showSuggestion();
      draw("reset");
      return 0;
    }
    const changed = result.cid !== timeline.cid;
    const previousMode = mode();
    applySettings(result);
    telemetry(result);
    byId("sync").hidden = !result.catchingUp;
    if (!result.reset && (lastGeneration !== result.modelGeneration || lastBeam !== result.settings.beamMode)) {
      // Translations outside the live window belong to the previous decoder.
      timeline.cursor = null;
      resetNavigation();
      return 0;
    }
    lastGeneration = result.modelGeneration;
    lastBeam = result.settings.beamMode;
    timeline = mergePage(timeline, result, older);
    showSuggestion();
    if (changed) {
      resetNavigation();
      filter.value = "";
      showConversation();
      nextTitleRefresh = 0;
    }
    if (timeline.cid && Date.now() >= nextTitleRefresh && !document.hidden) {
      nextTitleRefresh = Date.now() + 8000;
      void refreshTitle(timeline.cid).catch(onError);
    }
    if (changed || result.reset || older || result.changes.length || previousMode !== mode()) {
      draw(result.reset ? "reset" : older ? "older" : "live");
    }
    return result.nextPollMs;
  } catch (error) {
    if (route !== navigation) return 0;
    throw error;
  } finally {
    if (older && route === navigation) button("older").disabled = false;
  }
}

const loop = new PollLoop(poll, () => document.hidden, onError);
let searchId = 0;
let searchTimer: number;
let listCursor: string | null = null;
async function listConversations(more = false) {
  const token = ++searchId;
  button("more").disabled = true;
  const list = byId("choices");
  try {
    const page = await call("cot_conversations", {
      query: input("query").value.trim(), includeSubagents: input("subagents").checked,
      ...(more && listCursor ? { cursor: listCursor } : {}),
    });
    if (token !== searchId) return;
    if (!more) list.replaceChildren();
    for (const row of page.conversations) {
      const choice = document.createElement("button");
      const title = document.createElement("span");
      title.className = "choiceTitle";
      title.textContent = row.title;
      const active = row.runState === "RUN_STATE_RUNNING";
      const date = new Date(row.updatedAt).toLocaleDateString("zh-CN");
      choice.append(title, [active && "运行中", row.isSubagent && "子 Agent", date,
        `${row.thinkingCount} 条思维链`].filter(Boolean).join(" · "));
      choice.title = row.cid;
      choice.setAttribute("aria-current", String(row.cid === timeline.cid));
      choice.onclick = () => {
        byId("conversations").hidePopover();
        navigate(row.cid);
      };
      list.append(choice);
      if (row.cid === timeline.cid) showConversation(row);
    }
    if (!list.childElementCount) list.textContent = "未找到对话";
    listCursor = page.cursor;
    button("more").hidden = !page.hasMore;
  } catch {
    if (token === searchId) list.textContent = "加载失败，请刷新";
  } finally {
    if (token === searchId) button("more").disabled = false;
  }
}

byId("conversations").addEventListener("toggle", () => {
  if (byId("conversations").matches(":popover-open")) void listConversations();
});
input("query").oninput = () => {
  searchId++;
  clearTimeout(searchTimer);
  searchTimer = window.setTimeout(listConversations, 200);
};
button("refresh").onclick = input("subagents").onchange = () => void listConversations();
button("more").onclick = () => void listConversations(true);
input("follow").onchange = () => {
  resetNavigation();
  binding.setFollow(input("follow").checked);
  showSuggestion();
  void loop.refresh();
};
button("switchSuggestion").onclick = () => navigate(binding.suggestion?.cid);
button("ignoreSuggestion").onclick = () => {
  binding.dismissSuggestion();
  showSuggestion();
};
for (const node of document.querySelectorAll<HTMLButtonElement>(".segment button")) {
  node.onclick = () => {
    const { mode, auto, beam } = node.dataset;
    if (mode) void save({ displayMode: mode as Mode });
    if (auto) void save({ autoTranslate: auto === "true" });
    if (beam) void save({ beamMode: Number(beam) as 2 | 4 });
  };
}
models.onchange = () => void save({ modelSelection: models.value });
idle.oninput = () => byId("seconds").textContent = `${idle.value} 秒`;
idle.onchange = () => void save({ idleTimeoutSec: idle.valueAsNumber });
filter.oninput = () => draw("filter");
// Scroll events also fire asynchronously after layout and scrollTop writes.
// Only a fresh scrolling gesture can lift the guard set by draw().
stream.addEventListener("wheel", event => {
  suppressScroll = event.deltaY >= 0 || event.ctrlKey;
}, { passive: true });
stream.addEventListener("keydown", event => {
  if (event.target instanceof HTMLTextAreaElement || event.target instanceof HTMLInputElement) return;
  suppressScroll = !(["ArrowUp", "PageUp", "Home"].includes(event.key) || (event.key === " " && event.shiftKey));
});
stream.addEventListener("pointerdown", event => {
  suppressScroll = event.pointerType !== "touch" && event.target !== stream;
});
cards.addEventListener("click", () => suppressScroll = true, { capture: true });
stream.onscroll = () => {
  if (!suppressScroll && stream.scrollTop < lastScrollTop && !nearBottom() &&
      settings.autoTranslate && !document.hidden && timeline.cid === binding.boundCid) browse.arm();
  syncScroll();
};
function layoutChanged() {
  suppressScroll = true;
  syncScroll();
}
window.addEventListener("resize", layoutChanged);
const cardLayout = new ResizeObserver(layoutChanged);
cardLayout.observe(cards);
button("latest").onclick = () => {
  suppressScroll = true;
  browse.clear();
  stream.scrollTop = stream.scrollHeight;
  syncScroll();
};
button("older").onclick = () => {
  if (settings.autoTranslate) browse.arm();
  button("older").disabled = true;
  historyRequested = true;
  void loop.refresh();
};
button("batch").onclick = () => void translate(manualCandidates(visibleBlocks()));
button("unload").onclick = async () => {
  button("unload").disabled = true;
  try {
    showWorker((await call("cot_unload", {})).worker);
  } catch (error) {
    onError(error);
  } finally {
    void loop.refresh();
  }
};

function theme(context?: Partial<McpUiHostContext>) {
  if (context?.theme) applyDocumentTheme(context.theme);
  if (context?.styles?.variables) applyHostStyleVariables(context.styles.variables);
}

app.ontoolinput = ({ arguments: args }) => {
  launchMode = args?.mode as Mode | undefined;
  navigate(args?.conversation_id as string | undefined);
  syncControls();
  if (timeline.cursor) draw();
};
app.ontoolresult = result => {
  if (result.isError || !result.structuredContent) {
    notice(result.content.find(item => item.type === "text")?.text || "打开面板失败");
    return;
  }
  const open = result.structuredContent as unknown as OpenResult;
  if (!timeline.cursor) {
    settings = { ...settings, ...open.settings };
    revision = open.settings.revision;
    showModel(open.activeModel);
    showWorker(open.worker);
    syncControls();
  }
  const cid = open.cid ?? open.suggestedCid;
  if (open.hostCid && cid === open.hostCid && (binding.explicitBound || binding.followActive)) return;
  navigate(cid, open.bound === true);
};
app.onhostcontextchanged = theme;
function deactivate() {
  resetNavigation();
  if (connected) {
    // Send immediately, even when the normal tool-call slots are occupied.
    void app.callServerTool({ name: "cot_poll", arguments: { viewId, active: false } }).catch(() => {});
  }
}
app.onteardown = async () => {
  deactivate();
  tornDown = true;
  connected = false;
  loop.stop();
  cardLayout.disconnect();
  clearTimeout(searchTimer);
  clearTimeout(noticeTimer);
  return {};
};
document.addEventListener("visibilitychange", () => {
  if (document.hidden) deactivate();
  loop.visibilityChanged();
});

async function start() {
  await app.connect();
  if (tornDown) return;
  theme(app.getHostContext());
  if (!app.getHostCapabilities()?.serverTools) {
    byId("empty").textContent = "宿主未启用服务工具，无法加载思维链";
    return;
  }
  connected = true;
  loop.start();
}
void start().catch(onError);
