/** BCF topics: create, viewpoints, board, timeline, comments, and RFI readiness / NL-QA.
 *
 *  SCALE-SEAM ⑳. Route-group `/projects/{pid}/topics`, taken out of `client.ts` by the route
 *  each method calls. Seven methods in **three** regions — create/viewpoints next to pins,
 *  the board next to share links, timeline/comments next to model-version review.
 *  `pins()` is `/pins` and **stayed with ⑳** (route grouping). Clash `create_topics`
 *  query flags stay with `/clash`.
 *
 *  SCALE-SEAM ⓹ takes `pins` — *where are the field marks?* ⑳ grouped by
 *  route; this slice groups by ANSWER. Quantity roll-up stayed.
 *
 *  SCALE-SEAM ㉟ adds the three RFI methods that answer *what does this model still need, and
 *  can we ask it a cited question?* — readiness gaps, promoting those gaps to BCF topics, and
 *  NL-QA. They were not contiguous in `client.ts` (logistics and the model graph sat between
 *  readiness and QA). Logistics and the graph did **not** come.
 *
 *  SCALE-SEAM ❻ adds the RFI register — *what is still open, and who holds the ball?*
 *  Feasibility sat immediately below and did **not** come.
 *
 *  SCALE-SEAM ❾ adds the quality dashboard — *is the installed work passing inspection?*
 *  Inspections, NCR loop, deficiency ball-in-court. Bidding sat below and did **not** come.
 *
 *  A mixin, so every call site resolves unchanged. `api/surface.test.ts` is what proves it.
 */
import { HttpCore, HttpError } from "./httpCore";
import type {
  RfiRegister, SignedUrl, Topic, TopicAttachment, TopicAttachments, Viewpoint,
} from "./types";

type Ctor<T> = new (...args: any[]) => T;

export function withTopics<TBase extends Ctor<HttpCore>>(Base: TBase) {
  return class Topics extends Base {
  createTopic(pid: string, body: Partial<Topic>) {
    return this.json<Topic>(`/projects/${pid}/topics`, { method: "POST", body: JSON.stringify(body) });
  }
  viewpoints(pid: string, tid: string) {
    return this.json<Viewpoint[]>(`/projects/${pid}/topics/${tid}/viewpoints`);
  }
  addViewpoint(pid: string, tid: string, body: Partial<Viewpoint>) {
    return this.json<Viewpoint>(`/projects/${pid}/topics/${tid}/viewpoints`, {
      method: "POST", body: JSON.stringify(body),
    });
  }
  topicsBoard(pid: string, groupBy: "status" | "priority" | "assignee" | "type" = "status", filter?: string) {
    type T = { id: string; guid: string; type: string; title: string; status: string;
      priority: string | null; assignee: string | null; author: string | null; labels: string[] | null;
      element_guids: string[] | null; due_date: string | null; created_at: string | null; modified_at: string | null };
    const q = new URLSearchParams({ group_by: groupBy });
    if (filter) q.set("filter", filter);
    return this.json<{
      group_by: string; filter: string | null; total: number; column_count: number;
      columns: { key: string; count: number; topics: T[] }[]; note: string;
    }>(`/projects/${pid}/topics/board?${q.toString()}`);
  }
  topicTimeline(pid: string, tid: string) {
    return this.json<{
      topic_id: string; title: string; type: string; status: string;
      events: { ts: string | null; kind: string; actor: string | null; summary: string;
        detail?: Record<string, unknown> }[];
      event_count: number; statuses: string[]; allowed_next: string[];
      /** `event_total` is the topic's history; `event_count` is what this window holds. The
       *  events dropped are the OLDEST, so a caller computing "N earlier" from `event_count`
       *  understates by exactly what the server cut. */
      event_total: number; truncated: boolean;
    }>(`/projects/${pid}/topics/${tid}/timeline`);
  }
  /** ATTACH-SEALED — the files on one topic (newest first, capped, with the topic's real total).
   *
   *  These four routes existed and no client had ever called any of them, and the bytes could not
   *  have been fetched if one had: both download guards asked the attachment row for a `project_id`
   *  it has no column for, so under RBAC they refused every caller including the project's own
   *  admin. `services/api/test_attach_sealed.py` holds the measurement. */
  topicAttachments(pid: string, tid: string) {
    return this.json<TopicAttachments>(`/projects/${pid}/topics/${tid}/attachments`);
  }

  /** Put a file on a topic. `kind` is the uploader's declaration (photo for a site picture), not
   *  sniffed from the bytes — the server stores it as given. */
  async addTopicAttachment(pid: string, tid: string, file: File, kind = "file") {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("kind", kind);
    const res = await fetch(this.url(`/projects/${pid}/topics/${tid}/attachments`), {
      method: "POST", body: fd, headers: this.authHeaders(),
    });
    // `HttpError`, not a bare `Error`: the offline upload queue tells a permanent refusal from a
    // transient one by READING the status, and a message a caller has to regex is a coupling to a
    // spelling (`apps/web/src/api/httpStatus.test.ts` derives that rule over every !ok guard here).
    if (!res.ok) throw new HttpError((await res.text()) || `attach -> ${res.status}`, res.status);
    return res.json() as Promise<TopicAttachment>;
  }

  /** A short-lived signed URL for a topic attachment's bytes.
   *
   *  Minted rather than linked directly because the download route takes no `{pid}`, so it cannot
   *  use the path-based role gate: it accepts a valid signature OR project membership. An `<a>` or
   *  an `<img>` carries no auth header, so the signed form is the one a browser can follow. */
  async topicAttachmentUrl(aid: string): Promise<SignedUrl> {
    const r = await this.json<SignedUrl>(`/attachments/${aid}/signed-url`);
    return { ...r, url: this.url(r.url) };
  }

  topicComments(pid: string, tid: string) {
    return this.json<{ id: string; topic_id: string; author: string | null; text: string;
      viewpoint_id: string | null; reply_to: string | null; created_at: string }[]>(
      `/projects/${pid}/topics/${tid}/comments`);
  }
  addTopicComment(pid: string, tid: string, body: { author?: string; text: string; reply_to?: string }) {
    return this.json<{ id: string; reply_to: string | null }>(
      `/projects/${pid}/topics/${tid}/comments`, { method: "POST", body: JSON.stringify(body) });
  }

  /** rfiReadiness — decision-readiness gaps on this model (cited, severity-ranked). */
  rfiReadiness(pid: string) {
    return this.json<{ ready: boolean; total_gaps: number; high_severity: number; summary: string; disclaimer: string;
      by_category: Record<string, number>;
      gaps: { category: string; severity: string; title: string; detail: string; fix: string; citation?: string;
        count?: number | null; guids?: string[] }[] }>(`/projects/${pid}/rfi/readiness`);
  }
  /** rfiReadinessBcf — promote those readiness gaps to BCF topics (one per gap, GUID-anchored). */
  rfiReadinessBcf(pid: string) {
    return this.json<{ created: number; topics: string[]; ready: boolean; high_severity: number }>(
      `/projects/${pid}/rfi/readiness/bcf`, { method: "POST", body: "{}" });
  }
  /** rfiQa — a plain-language question to a cited answer from the model's own data. */
  rfiQa(pid: string, question: string) {
    return this.json<{
      question: string; intent: string; answer: string;
      citations: { kind: string; ref: string; source?: string; guids?: string[] }[];
      disclaimer: string; found?: boolean; ready?: boolean;
    }>(`/projects/${pid}/rfi/qa`, { method: "POST", body: JSON.stringify({ question }) });
  }

  /** rfiRegister — ball-in-court, overdue, response turnaround, cost/schedule-impact exposure. */
  rfiRegister(pid: string) {
    return this.json<RfiRegister>(`/projects/${pid}/rfi/register`);
  }

  /** qualitySummary — inspection pass-rate KPIs, NCR loop, deficiency ball-in-court. */
  qualitySummary(pid: string) {
    return this.json<{
      inspections: { total: number; passed: number; failed: number; conditional: number;
        pass_rate: number | null; first_pass_yield: number | null;
        by_result: Record<string, number>; by_type: Record<string, number> };
      ncrs: { ncr_count: number; open_count: number; overdue_count: number;
        avg_days_to_close: number | null; by_disposition: Record<string, number>;
        by_severity: Record<string, number>; rows: Record<string, unknown>[] };
      deficiencies: { deficiency_count: number; open_count: number; overdue_count: number;
        ball_in_court: Record<string, number>; by_trade: Record<string, number>;
        rows: Record<string, unknown>[] };
    }>(`/projects/${pid}/quality/summary`);
  }
  /** Field pins — BCF topics placed on the model. */
  pins(pid: string) {
    return this.json<Topic[]>(`/projects/${pid}/pins`);
  }
  };
}
