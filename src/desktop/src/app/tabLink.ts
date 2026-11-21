// Links that open in a new browser tab (design A28). The app has no per-page addresses, so a new tab is told
// what to show through the address hash: `#view=csp&id=<message id>&claim=<index>`. The login token travels in
// the same hash only when the current tab already has it there; otherwise the new tab reads it from the copy of
// session storage that `window.open` gives it.

export type TabView = { view: "csp"; messageId: string; claim?: number };

const MESSAGE_ID = /^[A-Za-z0-9_.:-]{1,64}$/;

/** The hash of the current tab without any `view`, `id` or `claim` part, so links never stack up. */
function keepToken(currentHash: string): string[] {
  const parts = currentHash.replace(/^#/, "").split("&").filter((p) => p !== "");
  return parts.filter((p) => p.startsWith("token="));
}

export function tabHash(currentHash: string, target: TabView): string {
  const parts = [...keepToken(currentHash), "view=csp", `id=${encodeURIComponent(target.messageId)}`];
  if (target.claim !== undefined) parts.push(`claim=${String(target.claim)}`);
  return `#${parts.join("&")}`;
}

/** What a tab was opened to show, or null for a normal start. A malformed hash is ignored. */
export function viewFromHash(hash: string): TabView | null {
  const params = new Map<string, string>();
  for (const part of hash.replace(/^#/, "").split("&")) {
    const at = part.indexOf("=");
    if (at > 0) params.set(part.slice(0, at), part.slice(at + 1));
  }
  if (params.get("view") !== "csp") return null;
  let id: string;
  try {
    id = decodeURIComponent(params.get("id") ?? "");
  } catch {
    return null;
  }
  if (!MESSAGE_ID.test(id)) return null;
  const raw = params.get("claim");
  if (raw === undefined) return { view: "csp", messageId: id };
  return /^(0|[1-9][0-9]{0,5})$/.test(raw) ? { view: "csp", messageId: id, claim: Number(raw) } : { view: "csp", messageId: id };
}

/**
 * Opens `target` in a new tab. Returns false when the browser blocked it, so the caller can open it in this tab.
 * `win` is a parameter so the function can be tested without a browser.
 */
export function openInNewTab(
  win: { location: { href: string; hash: string }; open: (url: string, target: string) => unknown },
  target: TabView,
): boolean {
  const url = new URL(win.location.href);
  url.hash = tabHash(win.location.hash, target);
  return win.open(url.toString(), "_blank") !== null;
}
