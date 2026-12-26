import {
  App, applyDocumentTheme, applyHostStyleVariables, type McpUiHostContext,
} from "@modelcontextprotocol/ext-apps";
import { refinementMessage, type Block } from "./state.ts";

interface Bootstrap {
  token?: string;
  conversationId?: string;
}

declare global {
  interface Window {
    __ANTIGRAVITY_SIDECAR_CONFIG__?: Bootstrap;
    __ANTIGRAVITY_SIDECAR_SEARCH__?: string;
    sidecar?: { conversationId?: string; fetch?: typeof fetch };
  }
}

interface Events {
  input(args?: Record<string, unknown>): void;
  opened(result: unknown): void;
  notice(message: string): void;
  teardown(): void;
}

interface Host {
  sidecar: boolean;
  conversationId?: string;
  connect(): Promise<boolean>;
  call<T>(name: string, args: Record<string, unknown>): Promise<T>;
  canRefine(): boolean;
  refine(cid: string, block: Block): Promise<void>;
  deactivate(): void;
}

export function detectSidecar(win: Window): Bootstrap | null {
  const config = win.__ANTIGRAVITY_SIDECAR_CONFIG__;
  const search = win.__ANTIGRAVITY_SIDECAR_SEARCH__;
  const injected = new URLSearchParams(typeof search === "string" ? search : "");
  const url = new URLSearchParams(win.location?.search);
  const local = win.location?.protocol === "plugin:" ||
    (["http:", "https:"].includes(win.location?.protocol)
      && ["localhost", "127.0.0.1", "[::1]"].includes(win.location?.hostname));
  if (!config && !search && !win.sidecar && !url.has("token") && !url.has("conversationId") && !local) {
    return null;
  }
  const string = (value: unknown) => typeof value === "string" ? value : undefined;
  // Resolve fields independently. A blob frame can receive a token in config
  // and the owning pane's ID in the injected query string.
  const token = string(config?.token) ?? injected.get("token") ?? url.get("token");
  const cid = string(config?.conversationId) ?? injected.get("conversationId")
    ?? string(win.sidecar?.conversationId) ?? url.get("conversationId");
  return { token: token || undefined, conversationId: cid?.trim() || undefined };
}

export function panelHidden() {
  return document.hidden || window.innerWidth === 0 || window.innerHeight === 0;
}

function sidecarHost(viewId: string, events: Events, config: Bootstrap): Host {
  // Keep the gateway's mount path. Blob frames use the host's root-relative bridge.
  const apiBase = ["http:", "https:", "plugin:"].includes(window.location?.protocol) ? "api/" : "/api/";
  async function call<T>(name: string, args: Record<string, unknown>, keepalive = false): Promise<T> {
    const url = apiBase + name;
    const init: RequestInit = {
      method: "POST", keepalive,
      headers: { "Content-Type": "application/json", ...(config.token ? { "X-Sidecar-Token": config.token } : {}) },
      body: JSON.stringify(args),
    };
    const response = await (window.sidecar?.fetch ? window.sidecar.fetch(url, init) : fetch(url, init));
    const body = await response.json();
    if (!body.ok) {
      throw Object.assign(new Error(body.error || "翻译服务响应异常"), { code: body.code, data: body.data });
    }
    return body.result as T;
  }
  return {
    sidecar: true,
    conversationId: config.conversationId,
    async connect() {
      window.addEventListener("message", event => {
        if (event.data?.type !== "theme-change") return;
        for (const [key, value] of Object.entries(event.data.payload?.cssVariables ?? {})) {
          if (key.startsWith("--") && typeof value === "string") {
            document.documentElement.style.setProperty(key, value);
          }
        }
      });
      window.addEventListener("pagehide", events.teardown);
      window.addEventListener("beforeunload", events.teardown);
      return true;
    },
    call,
    canRefine: () => true,
    async refine(cid, block) {
      await call("cot_refine", { viewId, cid, block_id: block.id, rev: block.rev });
    },
    deactivate() {
      void call("cot_poll", { viewId, active: false }, true).catch(() => {});
    },
  };
}

function mcpHost(viewId: string, events: Events): Host {
  const app = new App({ name: "cot-translator", version: "0.1.0" }, {}, { autoResize: false });
  function theme(context?: Partial<McpUiHostContext>) {
    if (context?.theme) applyDocumentTheme(context.theme);
    if (context?.styles?.variables) applyHostStyleVariables(context.styles.variables);
  }
  app.ontoolinput = ({ arguments: args }) => events.input(args);
  app.ontoolresult = result => {
    if (result.isError || !result.structuredContent) {
      events.notice(result.content.find(item => item.type === "text")?.text || "打开面板失败");
    } else {
      events.opened(result.structuredContent);
    }
  };
  app.onhostcontextchanged = theme;
  app.onteardown = async () => {
    events.teardown();
    return {};
  };
  return {
    sidecar: false,
    async connect() {
      await app.connect();
      theme(app.getHostContext());
      return !!app.getHostCapabilities()?.serverTools;
    },
    async call<T>(name: string, args: Record<string, unknown>) {
      if (!app.getHostCapabilities()?.serverTools) throw new Error("宿主未启用服务工具");
      const result = await app.callServerTool({ name, arguments: args });
      if (result.isError || !result.structuredContent) {
        throw new Error(result.content.find(item => item.type === "text")?.text || "翻译服务响应异常");
      }
      return result.structuredContent as T;
    },
    canRefine: () => !!app.getHostCapabilities()?.message,
    async refine(cid, block) {
      const request = refinementMessage(cid, block);
      const result = await app.sendMessage(request as Parameters<App["sendMessage"]>[0]);
      if (result.isError) throw new Error("宿主拒绝了后台精翻请求");
    },
    deactivate() {
      void app.callServerTool({ name: "cot_poll", arguments: { viewId, active: false } }).catch(() => {});
    },
  };
}

export function createHost(viewId: string, events: Events): Host {
  const config = detectSidecar(window);
  return config ? sidecarHost(viewId, events, config) : mcpHost(viewId, events);
}
