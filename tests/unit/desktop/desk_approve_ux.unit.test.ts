import { describe, expect, it, vi } from "vitest";
import { watchToken } from "../../../src/desktop/src/app";
import { approveLabel } from "../../../src/desktop/src/agent/SessionView";

describe("desk approve button label", () => {
  it("shows the wait while locked, Approve when enabled, Approved after the send", () => {
    expect(approveLabel(false, false, 1500)).toBe("Approve (2 s)");
    expect(approveLabel(false, false, 100)).toBe("Approve (1 s)");
    expect(approveLabel(false, true, 0)).toBe("Approve");
    expect(approveLabel(true, false, 0)).toBe("Approved");
  });
});

describe("watchToken", () => {
  function fakeWindow(hash: string) {
    let listener: (() => void) | null = null;
    const win = {
      location: { hash },
      addEventListener: (_t: "hashchange", fn: () => void) => { listener = fn; },
      removeEventListener: (_t: "hashchange", fn: () => void) => { if (listener === fn) listener = null; },
    };
    return { win, fire: () => listener?.(), has: () => listener !== null };
  }
  const store = () => {
    const m = new Map<string, string>();
    return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => { m.set(k, v); } };
  };

  it("connects when #token= is pasted into an open page", () => {
    const f = fakeWindow("");
    const onToken = vi.fn();
    const s = store();
    watchToken(f.win, s, onToken);
    f.win.location.hash = "#token=abc123";
    f.fire();
    expect(onToken).toHaveBeenCalledWith("abc123");
    expect(s.getItem("capme_token")).toBe("abc123");
  });

  it("ignores a hash change without a token and stops after cleanup", () => {
    const f = fakeWindow("");
    const onToken = vi.fn();
    const stop = watchToken(f.win, store(), onToken);
    f.win.location.hash = "#other";
    f.fire();
    expect(onToken).not.toHaveBeenCalled();
    stop();
    expect(f.has()).toBe(false);
  });
});
