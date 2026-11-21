import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { openInNewTab, tabHash, viewFromHash } from "../../../src/desktop/src/app/tabLink";
import { AuditPage, ClaimPage } from "../../../src/desktop/src/audit";
import type { AuditApi } from "../../../src/desktop/src/audit";

const MID = "44444444-4444-4444-8444-444444444444";

describe("tab links", () => {
  it("round-trips a CSP and a claim", () => {
    expect(viewFromHash(tabHash("", { view: "csp", messageId: MID }))).toEqual({ view: "csp", messageId: MID });
    expect(viewFromHash(tabHash("", { view: "csp", messageId: MID, claim: 3 }))).toEqual({ view: "csp", messageId: MID, claim: 3 });
    expect(viewFromHash(tabHash("", { view: "csp", messageId: MID, claim: 0 }))?.claim).toBe(0);
  });

  it("keeps the token that is already in the hash, and never adds one", () => {
    expect(tabHash("#token=abc%20d", { view: "csp", messageId: MID })).toBe(`#token=abc%20d&view=csp&id=${MID}`);
    expect(tabHash("", { view: "csp", messageId: MID })).toBe(`#view=csp&id=${MID}`);
    expect(tabHash("#token=t&view=csp&id=old&claim=9", { view: "csp", messageId: MID })).toBe(`#token=t&view=csp&id=${MID}`);
  });

  it("starts a normal page for anything it does not understand", () => {
    for (const hash of ["", "#", "#token=x", "#view=other&id=a", "#view=csp", "#view=csp&id=", "#view=csp&id=a b", `#view=csp&id=${"x".repeat(65)}`, "#view=csp&id=%E0%A4%A"]) {
      expect(viewFromHash(hash), hash).toBeNull();
    }
    expect(viewFromHash(`#view=csp&id=${MID}&claim=-1`)).toEqual({ view: "csp", messageId: MID });
    expect(viewFromHash(`#view=csp&id=${MID}&claim=abc`)).toEqual({ view: "csp", messageId: MID });
    expect(viewFromHash(`#view=csp&id=${MID}&claim=9999999`)).toEqual({ view: "csp", messageId: MID });
  });

  it("finds its parameters after the token", () => {
    expect(viewFromHash(`#token=abc&view=csp&id=${MID}&claim=2`)).toEqual({ view: "csp", messageId: MID, claim: 2 });
  });

  it("opens a new tab on the same page with the hash set, and reports a blocked tab", () => {
    const open = vi.fn(() => ({}));
    const win = { location: { href: "https://host:8443/?x=1#token=t", hash: "#token=t" }, open };
    expect(openInNewTab(win, { view: "csp", messageId: MID, claim: 1 })).toBe(true);
    expect(open).toHaveBeenCalledWith(`https://host:8443/?x=1#token=t&view=csp&id=${MID}&claim=1`, "_blank");
    expect(openInNewTab({ ...win, open: () => null }, { view: "csp", messageId: MID })).toBe(false);
  });
});

const api: AuditApi = {
  index: () => Promise.resolve({ turns: [{ turn_index: 1, csp_message_id: MID, presenter_status: "RELEASED", record_sha256: "h" }], ledger: [] }),
  turn: () => Promise.reject(new Error("unused")),
  checkRun: () => Promise.reject(new Error("unused")),
  csp: () => Promise.reject(new Error("unused")),
  bytes: () => Promise.reject(new Error("unused")),
  exportSession: () => Promise.reject(new Error("unused")),
  deleteSession: () => Promise.reject(new Error("unused")),
  download: () => Promise.reject(new Error("unused")),
};

describe("pages opened in a tab", () => {
  it("shows a whole stored CSP when no claim is named, and a claim when one is", () => {
    const whole = renderToStaticMarkup(createElement(ClaimPage, { messageId: MID, api, onBack: () => undefined }));
    expect(whole).toContain("Stored CSP");
    const claim = renderToStaticMarkup(createElement(ClaimPage, { messageId: MID, index: 1, api, onBack: () => undefined }));
    expect(claim).toContain("Claim 2");
  });

  it("renders the audit page before its index arrives", () => {
    const html = renderToStaticMarkup(createElement(AuditPage, { sessionId: "s", api, onBack: () => undefined, onDeleted: () => undefined, onOpenCsp: () => undefined }));
    expect(html).toContain('data-testid="audit-page"');
  });
});
