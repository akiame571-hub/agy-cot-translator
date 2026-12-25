import { renderMarkdown } from "./render.ts";
import { canTranslate, type Block, type Mode } from "./state.ts";

function setOutcome(node: HTMLElement, block: Block) {
  let label = "未译";
  let tone = "";
  if (block.state === "refined") {
    label = block.refinedBy === "manual-edit" ? "已手动校正" : "✨ AI 精翻";
    tone = "good";
  } else if (block.state === "queued") {
    label = "翻译中...";
    tone = "busy";
  } else if (block.state === "error") {
    label = "ERROR";
    tone = "error";
  } else if (block.fallbacks || block.state === "fallback") {
    label = "已回退";
    tone = "warn";
  } else if (block.zh !== null) {
    const beam = block.beamUsed ? ` · B${block.beamUsed}` : "";
    label = block.ms ? `已译${beam} · ${Math.round(block.ms)}ms` : block.beamUsed ? "缓存" : "已译";
    tone = "good";
  } else if (block.status !== "DONE") {
    label = block.status === "IN_PROGRESS" ? "生成中..." : block.status;
    tone = block.status === "ERROR" ? "error" : "warn";
  }
  if (block.state !== "refined" && (block.pendingFull || block.truncated)) {
    label = "截断待补全";
    tone = "warn";
  }
  node.textContent = label;
  if (tone) node.dataset.tone = tone;
}

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    // Embedded webviews can deny the asynchronous clipboard permission.
    const box = document.createElement("textarea");
    box.value = text;
    box.style.position = "fixed";
    box.style.opacity = "0";
    const focus = document.activeElement;
    document.body.append(box);
    try {
      box.select();
      if (!document.execCommand("copy")) throw new Error("请选中文字后复制");
    } finally {
      box.remove();
      if (focus instanceof HTMLElement) focus.focus({ preventScroll: true });
    }
  }
}

export function makeCard(
  block: Block,
  mode: Mode,
  translate: () => void,
  notice: (message: string) => void,
  actions: {
    refine?: () => Promise<void>;
    save: (zh: string) => Promise<void>;
    close: () => void;
  },
  collapsed?: boolean,
): HTMLElement {
  const template = document.querySelector<HTMLTemplateElement>("#card")!;
  const card = template.content.firstElementChild!.cloneNode(true) as HTMLElement;
  const find = <T extends HTMLElement = HTMLElement>(selector: string) => card.querySelector<T>(selector)!;
  card.dataset.id = block.id;
  find(".step").textContent = `#${block.step ?? "–"}`;
  const time = find("time");
  const when = new Date(block.createdAt);
  time.textContent = isNaN(when.getTime()) ? "—" : when.toLocaleTimeString("zh-CN", { hour12: false });
  time.title = block.createdAt;
  const source = find(".source");
  source.textContent = source.title = block.model;
  setOutcome(find(".outcome"), block);

  const zh = find(".zh");
  const en = find(".en");
  zh.hidden = mode === "en" || block.zh === null;
  en.hidden = mode === "zh" && block.zh !== null;
  if (!zh.hidden) zh.append(renderMarkdown(block.zh!));
  if (!en.hidden) en.append(renderMarkdown(block.en));
  find(".pair").classList.toggle("paired", !zh.hidden && !en.hidden);
  find(".fallback").hidden = block.fallbacks <= 0;
  if (block.previewTruncated) {
    const preview = document.createElement("div");
    preview.className = "fallback";
    preview.textContent = "内容过长，仅显示和复制预览";
    find(".pair").after(preview);
  }

  const action = find<HTMLButtonElement>(".translate");
  find(".translate span").textContent = block.zh !== null || block.state === "error"
    ? "重翻" : mode === "zh" ? "点击翻译" : "翻译";
  action.disabled = !canTranslate(block);
  action.onclick = translate;
  const refine = find<HTMLButtonElement>(".refine");
  refine.hidden = !actions.refine || !block.en.trim();
  refine.disabled = !!block.previewTruncated;
  refine.onclick = async () => {
    if (!actions.refine || refine.disabled) return;
    refine.disabled = true;
    try {
      await actions.refine();
      notice("已派发后台 AI 精翻，完成后自动更新");
    } catch (error) {
      notice(error instanceof Error ? error.message : "派发精翻失败");
    } finally {
      refine.disabled = false;
    }
  };
  const edit = find<HTMLButtonElement>(".edit");
  const editor = find<HTMLFormElement>(".editor");
  const field = find<HTMLTextAreaElement>("textarea");
  const cancel = find<HTMLButtonElement>(".cancel");
  const submit = find<HTMLButtonElement>("button[type=submit]");
  edit.disabled = !!block.previewTruncated;
  function toggleEditor(open: boolean) {
    editor.hidden = !open;
    edit.setAttribute("aria-expanded", String(open));
    if (open) {
      field.value = block.zh ?? "";
      field.focus();
    } else {
      edit.focus();
      actions.close();
    }
  }
  edit.onclick = () => toggleEditor(editor.hidden);
  cancel.onclick = () => toggleEditor(false);
  editor.onsubmit = async event => {
    event.preventDefault();
    if (!field.value.trim()) {
      notice("译文不能为空");
      field.focus();
      return;
    }
    if (submit.disabled) return;
    edit.disabled = cancel.disabled = submit.disabled = field.readOnly = true;
    try {
      await actions.save(field.value);
      toggleEditor(false);
    } catch (error) {
      notice(error instanceof Error ? error.message : "保存校正失败");
    } finally {
      edit.disabled = cancel.disabled = submit.disabled = field.readOnly = false;
    }
  };
  for (const [selector, text] of [[".copyZh", block.zh], [".copyEn", block.en]] as const) {
    const copy = find<HTMLButtonElement>(selector);
    copy.disabled = text === null;
    copy.onclick = () => void copyText(text!).then(() => notice("已复制"), () => notice("请选中文字后复制"));
  }
  const toggle = find(".collapse");
  const long = Math.max(en.hidden ? 0 : block.en.length, zh.hidden ? 0 : block.zh!.length) > 600;
  function fold(value: boolean) {
    card.classList.toggle("collapsed", value);
    toggle.setAttribute("aria-expanded", String(!value));
    find(".collapse span").textContent = value ? "展开" : "收起";
  }
  toggle.hidden = !long;
  fold(long && (collapsed ?? true));
  toggle.onclick = () => fold(!card.classList.contains("collapsed"));
  return card;
}
