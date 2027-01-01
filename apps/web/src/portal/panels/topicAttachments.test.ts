import { describe, expect, it, vi } from "vitest";

import type { SignedUrl, TopicAttachments } from "../../api/types";
import type { PanelContext } from "../panelContext";
import { renderAttachments } from "./topicBoard";

/**
 * ATTACH-SEALED — the topic-attachment section inside the issue drawer.
 *
 * The four routes behind this shipped with no caller in this app at all, and had one existed the
 * bytes still could not have been fetched: both download guards asked the attachment row for a
 * `project_id` it has no column for, so under RBAC they refused everybody including the project's
 * own admin. `services/api/test_attach_sealed.py` is the server half and holds that measurement;
 * this is the consumer half — the part a source-level reachability audit cannot see, because a
 * render wrapped in `if (false)` leaves every URL literal in place (the limit
 * `services/api/test_verdict_coverage.py` wrote down rather than discovered later).
 *
 * The load-bearing assertion is the DENOMINATOR. `total` is the topic's count and `attachments` is
 * one capped page of it, so a section that prints `attachments.length` as the total is the
 * TRUNC-COUNTED defect this repository has now fixed on three other screens.
 */
const FILE = (over: Partial<TopicAttachments["attachments"][number]> = {}) => ({
  id: "a1", topic_id: "t1", filename: "slab.jpg", content_type: "image/jpeg",
  size: 51200, kind: "photo", storage_key: "p/t/slab.jpg",
  created_at: "2026-12-30T09:15:00Z", ...over,
});

const SIGNED: SignedUrl = {
  url: "/attachments/a1/download?sig=abc&exp=99", sig: "abc", exp: 99, expires_in: 600,
};

function ctxFor(payload: TopicAttachments | Error, extra: Partial<Record<string, unknown>> = {}) {
  const api = {
    topicAttachments: vi.fn(async () => {
      if (payload instanceof Error) throw payload;
      return payload;
    }),
    topicAttachmentUrl: vi.fn(async () => SIGNED),
    addTopicAttachment: vi.fn(async () => FILE()),
    ...extra,
  };
  return { ctx: { host: { api } } as unknown as PanelContext, api };
}

describe("ATTACH-SEALED: files on a BCF topic", () => {
  it("prints the TOPIC's total, not the length of the page it was handed", async () => {
    const host = document.createElement("div");
    const { ctx } = ctxFor({
      attachments: [FILE({ id: "a3", filename: "week3.jpg" }), FILE({ id: "a2" })],
      total: 47, truncated: true,
    });
    await renderAttachments(ctx, "p1", "t1", host);
    // 2 rows on screen out of 47 on the topic — both numbers, and which is which.
    expect(host.textContent).toContain("2 of 47 file(s)");
    expect(host.textContent).toContain("newest first");
  });

  it("says just the count when the page IS the whole of it", async () => {
    const host = document.createElement("div");
    const { ctx } = ctxFor({ attachments: [FILE()], total: 1, truncated: false });
    await renderAttachments(ctx, "p1", "t1", host);
    expect(host.textContent).toContain("1 file(s)");
    // no "of" phrasing when nothing is hidden — a disclosure that fires always is noise
    expect(host.textContent).not.toContain(" of 1 file(s)");
  });

  it("an empty topic reads as zero rather than as a failure", async () => {
    const host = document.createElement("div");
    const { ctx } = ctxFor({ attachments: [], total: 0, truncated: false });
    await renderAttachments(ctx, "p1", "t1", host);
    expect(host.textContent).toContain("0 file(s)");
    expect(host.textContent).not.toContain("unavailable");
  });

  it("opens a file through a MINTED signed URL, never the bare download path", async () => {
    const host = document.createElement("div");
    const { ctx, api } = ctxFor({ attachments: [FILE()], total: 1, truncated: false });
    const open = vi.spyOn(window, "open").mockImplementation(() => null);
    await renderAttachments(ctx, "p1", "t1", host);
    const link = host.querySelector("a") as HTMLAnchorElement;
    expect(link.textContent).toBe("slab.jpg");
    await link.onclick?.(new MouseEvent("click") as never);
    expect(api.topicAttachmentUrl).toHaveBeenCalledWith("a1");
    expect(open).toHaveBeenCalledWith(SIGNED.url, "_blank", "noopener");
    // an <a> carries no auth header, so an unsigned path would 403 under RBAC — the whole reason
    // the signed URL is minted rather than linked
    expect(open.mock.calls[0]![0]).toContain("sig=");
    open.mockRestore();
  });

  it("tells the reader the link is short-lived, in minutes", async () => {
    const host = document.createElement("div");
    const { ctx } = ctxFor({ attachments: [FILE()], total: 1, truncated: false });
    const open = vi.spyOn(window, "open").mockImplementation(() => null);
    await renderAttachments(ctx, "p1", "t1", host);
    const link = host.querySelector("a") as HTMLAnchorElement;
    await link.onclick?.(new MouseEvent("click") as never);
    expect(link.title).toContain("link valid 10 min");
    open.mockRestore();
  });

  it("escapes a filename, because whoever uploaded it chose the text", async () => {
    const host = document.createElement("div");
    const { ctx } = ctxFor({
      attachments: [FILE({ filename: "<img src=x onerror=alert(1)>.jpg" })],
      total: 1, truncated: false,
    });
    await renderAttachments(ctx, "p1", "t1", host);
    expect(host.querySelector("img")).toBeNull();
    expect((host.querySelector("a") as HTMLAnchorElement).textContent)
      .toBe("<img src=x onerror=alert(1)>.jpg");
  });

  it("uploads the chosen file with the chosen kind, then RE-READS rather than appending locally",
     async () => {
    const host = document.createElement("div");
    const { ctx, api } = ctxFor({ attachments: [], total: 0, truncated: false });
    await renderAttachments(ctx, "p1", "t1", host);
    const input = host.querySelector("input[type=file]") as HTMLInputElement;
    const file = new File([new Uint8Array([1, 2, 3])], "beam.pdf", { type: "application/pdf" });
    Object.defineProperty(input, "files", { value: [file] });
    (host.querySelector("select") as HTMLSelectElement).value = "drawing";
    await (host.querySelector("button") as HTMLButtonElement).onclick?.(
      new MouseEvent("click") as never);
    expect(api.addTopicAttachment).toHaveBeenCalledWith("p1", "t1", file, "drawing");
    // twice: the first render and the re-read. The total has to come back from the server — a
    // locally incremented count is a second source of truth for the number this section exists to
    // report honestly.
    expect(api.topicAttachments).toHaveBeenCalledTimes(2);
  });

  it("refuses to upload nothing, and says so instead of failing silently", async () => {
    const host = document.createElement("div");
    const { ctx, api } = ctxFor({ attachments: [], total: 0, truncated: false });
    await renderAttachments(ctx, "p1", "t1", host);
    await (host.querySelector("button") as HTMLButtonElement).onclick?.(
      new MouseEvent("click") as never);
    expect(api.addTopicAttachment).not.toHaveBeenCalled();
    expect(host.textContent).toContain("choose a file first");
  });

  it("reports a failed read instead of rendering an empty, confident section", async () => {
    const host = document.createElement("div");
    const { ctx } = ctxFor(new Error("attachments -> 403"));
    await renderAttachments(ctx, "p1", "t1", host);
    // the precise shape of the shipped defect: a 403 must not look like "no files on this topic"
    expect(host.textContent).toContain("files unavailable");
    expect(host.textContent).toContain("403");
    expect(host.textContent).not.toContain("0 file(s)");
  });
});
