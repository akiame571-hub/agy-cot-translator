export type Mode = "bilingual" | "zh" | "en";
export interface Settings {
  displayMode: Mode;
  autoFollow: boolean;
  autoTranslate: boolean;
  beamMode: 2 | 4;
  modelSelection: string;
  idleTimeoutSec: number;
  showCodeRaw: boolean;
}

export interface ActiveConversation {
  cid: string;
  title: string;
  runState: string;
}

export class PanelBinding {
  boundCid: string | null = null;
  followActive = false;
  dismissedSuggestionCid: string | null = null;
  suggestion: ActiveConversation | null = null;

  bind(cid: string | null | undefined, explicit = true): boolean {
    if (!cid || (!explicit && this.boundCid !== null)) return false;
    this.boundCid = cid;
    this.setFollow(false);
    return true;
  }

  setFollow(active: boolean) {
    this.followActive = active;
    this.suggestion = null;
  }

  pollArgs(): { follow: boolean; cid?: string } {
    if (this.followActive) return { follow: true };
    return this.boundCid ? { cid: this.boundCid, follow: false } : { follow: false };
  }

  acceptPoll(cid: string | null, suggestedActive: ActiveConversation | null) {
    // A panel opened before logs exist locks on its first result. While
    // following, keep the displayed ID ready for when the switch turns off.
    if (this.followActive || this.boundCid === null) this.boundCid = cid;
    this.suggestion = !this.followActive && suggestedActive && suggestedActive.cid !== cid
      && suggestedActive.cid !== this.dismissedSuggestionCid ? suggestedActive : null;
  }

  dismissSuggestion() {
    if (this.suggestion) this.dismissedSuggestionCid = this.suggestion.cid;
    this.suggestion = null;
  }
}

export interface Block {
  op: "upsert";
  id: string;
  rev: string;
  step: number | string | null;
  createdAt: string;
  status: string;
  model: string;
  truncated: boolean;
  pendingFull: boolean;
  en: string;
  zh: string | null;
  state: "idle" | "queued" | "done" | "fallback" | "error";
  beamUsed: number | null;
  fallbacks: number;
  ms: number;
  previewTruncated?: boolean;
}

export type Change = Block | { op: "remove"; id: string; rev: string };
export interface Page {
  cid: string | null;
  cursor: string;
  changes: Change[];
  reset: boolean;
  before: string | null;
  hasOlder: boolean;
}

export interface Timeline {
  cid: string | null;
  cursor: string | null;
  before: string | null;
  blocks: Map<string, Block>;
}

export function emptyTimeline(): Timeline {
  return { cid: null, cursor: null, before: null, blocks: new Map() };
}

export function applyChanges(blocks: Map<string, Block>, changes: Change[]): Map<string, Block> {
  if (!changes.length) return blocks;
  const next = new Map(blocks);
  for (const change of changes) {
    if (change.op === "remove") next.delete(change.id);
    else next.set(change.id, change);
  }
  return next;
}

export function ordered(blocks: Map<string, Block>, query = ""): Block[] {
  const term = query.trim().toLowerCase();
  const rows = [...blocks.values()].filter(block => !term ||
    block.en.toLowerCase().includes(term) || block.zh?.toLowerCase().includes(term));
  // Keep insertion order for separate records sharing a timestamp and step.
  return rows.sort((a, b) => Date.parse(a.createdAt) - Date.parse(b.createdAt)
    || Number(a.step) - Number(b.step));
}

export function mergePage(previous: Timeline, page: Page, older = false): Timeline {
  const reset = page.reset || page.cid !== previous.cid;
  const initial = reset ? new Map<string, Block>() : previous.blocks;
  let blocks = applyChanges(initial, page.changes);
  if (older && !reset) {
    const unseen = [...blocks].filter(([id]) => !initial.has(id));
    blocks = new Map([...unseen, ...blocks]);
  }
  // Live polls describe the newest window, even after older pages have loaded.
  let before = previous.before;
  if (reset || older || !initial.size) before = page.hasOlder ? page.before : null;
  else if (before && !blocks.has(before)) before = ordered(blocks)[0]?.id ?? null;
  return { cid: page.cid, cursor: page.cursor, before, blocks };
}

export function canTranslate(block: Block): boolean {
  return ["DONE", "CANCELED", "ERROR"].includes(block.status) && block.state !== "queued";
}

export function pageCandidates(visible: Block[]): Block[] {
  return visible.filter(block => canTranslate(block) && block.zh === null &&
    !block.pendingFull && !block.truncated).slice(0, 8);
}
