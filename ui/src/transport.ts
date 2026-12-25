export function callLimit(max: number) {
  let active = 0;
  const waiting: (() => void)[] = [];
  return async function run<T>(task: () => Promise<T>): Promise<T> {
    if (active < max) active++;
    else await new Promise<void>(resolve => waiting.push(resolve));
    try {
      return await task();
    } finally {
      const next = waiting.shift();
      if (next) next();
      else active--;
    }
  };
}

// Manual refreshes, history requests and visibility events all share the same
// timer. A request during a poll waits for the *following* result.
export class PollLoop {
  private active = false;
  private busy = false;
  private timer?: ReturnType<typeof setTimeout>;
  private waiters: (() => void)[] = [];
  private poll: () => Promise<number>;
  private hidden: () => boolean;
  private onError: (error: unknown) => void;

  constructor(
    poll: () => Promise<number>,
    hidden: () => boolean,
    onError: (error: unknown) => void,
  ) {
    this.poll = poll;
    this.hidden = hidden;
    this.onError = onError;
  }

  start() {
    this.active = true;
    this.schedule(0);
  }

  stop() {
    this.active = false;
    clearTimeout(this.timer);
    this.waiters.splice(0).forEach(resolve => resolve());
  }

  refresh(): Promise<void> {
    if (!this.active || this.hidden()) return Promise.resolve();
    const done = new Promise<void>(resolve => this.waiters.push(resolve));
    if (!this.busy) this.schedule(0);
    return done;
  }

  visibilityChanged() {
    if (this.hidden()) {
      clearTimeout(this.timer);
      this.waiters.splice(0).forEach(resolve => resolve());
    } else {
      void this.refresh();
    }
  }

  private schedule(delay: number) {
    clearTimeout(this.timer);
    if (this.active && !this.hidden()) this.timer = setTimeout(() => this.tick(), delay);
  }

  private async tick() {
    if (!this.active || this.hidden()) return;
    const waiting = this.waiters.splice(0);
    this.busy = true;
    let delay = 2000;
    try {
      delay = await this.poll();
    } catch (error) {
      if (this.active && !this.hidden()) this.onError(error);
    } finally {
      this.busy = false;
      waiting.forEach(resolve => resolve());
      this.schedule(this.waiters.length ? 0 : delay);
    }
  }
}

export async function saveRevision<T>(
  write: (revision: number) => Promise<T>,
  revision: () => number,
  refresh: () => Promise<void>,
): Promise<T> {
  try {
    return await write(revision());
  } catch (error) {
    const conflict = error as { code?: number; data?: { settingsRevision?: number } };
    if (conflict.code !== -32001) throw error;
    await refresh();
    // A second server can have updated the store ahead of this server's poll.
    return write(Math.max(revision(), conflict.data?.settingsRevision ?? 0));
  }
}
