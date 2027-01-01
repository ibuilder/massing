import { escapeHtml as esc } from "../../ui/feedback";
import type { PanelContext } from "../panelContext";

/**
 * TOPIC-BOARD panel — the BCF kanban: columns by status/priority/assignee/type in stable workflow order
 * (server-computed), with a QUERY-DSL smart-filter box (`status=open & priority=High`, `title~duct`).
 * Read-only board view over /topics/board; every topic value is escaped (issue titles are free text).
 */
const COL_COLOR: Record<string, string> = {
  "open": "#b42318", "in progress": "#9a6700", "in_progress": "#9a6700",
  "resolved": "#1a7f37", "closed": "#57606a", "reopened": "#b42318",
};

export async function renderTopicBoard(ctx: PanelContext) {
  const pid = ctx.host.projectId()!;
  ctx.root.innerHTML = "";
  ctx.root.appendChild(ctx.bar("🗂 Issue board", () => { ctx.activeKey = null; void ctx.renderHome(); ctx.buildNav(); }));

  const controls = document.createElement("div");
  controls.className = "dash-card";
  controls.style.cssText = "display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px";
  controls.innerHTML = `<label class="meta" style="margin:0">Group by
      <select id="tb-group" style="margin-left:6px">
        <option value="status">Status</option><option value="priority">Priority</option>
        <option value="assignee">Assignee</option><option value="type">Type</option>
      </select></label>
    <input id="tb-filter" type="text" placeholder="Filter — e.g. status=open & priority=High, title~duct"
      style="flex:1;min-width:220px;padding:6px 8px;font-size:12px">
    <button id="tb-apply" class="btn">Apply</button>
    <span id="tb-count" class="meta" style="margin:0"></span>`;
  ctx.root.appendChild(controls);

  const body = document.createElement("div");
  ctx.root.appendChild(body);

  async function load() {
    const groupBy = (controls.querySelector("#tb-group") as HTMLSelectElement).value as
      "status" | "priority" | "assignee" | "type";
    const filter = (controls.querySelector("#tb-filter") as HTMLInputElement).value.trim() || undefined;
    body.innerHTML = `<div class="meta">Loading the board…</div>`;
    try {
      const b = await ctx.host.api.topicsBoard(pid, groupBy, filter);
      (controls.querySelector("#tb-count") as HTMLElement).textContent =
        `${b.total} topic(s) · ${b.column_count} column(s)`;
      body.replaceChildren();
      if (!b.total) {
        body.innerHTML = `<div class="meta">No topics match${filter ? " this filter" : ""} — issues, RFIs and clashes land here.</div>`;
        return;
      }
      const lanes = document.createElement("div");
      lanes.style.cssText = "display:flex;gap:10px;align-items:flex-start;overflow-x:auto;padding-bottom:6px";
      for (const col of b.columns) {
        const lane = document.createElement("div");
        lane.className = "dash-card";
        lane.style.cssText = "min-width:230px;max-width:280px;flex:0 0 auto;padding:10px";
        const color = COL_COLOR[col.key.toLowerCase()] || "#57606a";
        lane.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:baseline;margin-bottom:6px">`
          + `<b style="color:${color};text-transform:capitalize">${esc(col.key)}</b>`
          + `<span class="meta" style="margin:0">${col.count}</span></div>`;
        const list = document.createElement("div");
        list.style.cssText = "display:flex;flex-direction:column;gap:6px";
        for (const t of col.topics.slice(0, 50)) {
          const card = document.createElement("div");
          card.style.cssText = "border:1px solid var(--border,#e5e7eb);border-radius:8px;padding:7px 9px;font-size:12px;cursor:pointer";
          card.title = "Click for the topic timeline";
          card.innerHTML = `<div style="font-weight:600">${esc(t.title)}</div>`
            + `<div class="meta" style="margin:2px 0 0;display:flex;gap:8px;flex-wrap:wrap">`
            + `<span>${esc(t.type)}</span>`
            + (t.priority ? `<span>${esc(t.priority)}</span>` : "")
            + (t.assignee ? `<span>@${esc(t.assignee)}</span>` : "")
            + (t.due_date ? `<span>due ${esc(t.due_date.slice(0, 10))}</span>` : "")
            + `</div>`;
          // TOPIC-LIFE: click toggles an inline timeline drawer (merged history, oldest→newest)
          let drawer: HTMLElement | null = null;
          card.onclick = async () => {
            if (drawer) { drawer.remove(); drawer = null; return; }
            drawer = document.createElement("div");
            drawer.style.cssText = "margin-top:6px;border-top:1px dashed var(--border,#e5e7eb);padding-top:5px";
            drawer.innerHTML = `<div class="meta">loading…</div>`;
            card.appendChild(drawer);
            try {
              const tl = await ctx.host.api.topicTimeline(pid, t.id);
              drawer.innerHTML = tl.events.slice(-12).map((e) =>
                `<div style="display:flex;gap:6px;margin:2px 0;font-size:11px">`
                + `<span class="meta" style="margin:0;white-space:nowrap">${e.ts ? esc(e.ts.slice(0, 16).replace("T", " ")) : ""}</span>`
                + `<span>${e.kind === "comment" ? "💬 " : ""}${e.detail?.reply_to ? "↳ " : ""}${esc(e.summary)}${e.actor ? ` <i class="meta" style="margin:0">— ${esc(e.actor)}</i>` : ""}</span>`
                + `</div>`).join("")
                + (earlierNote(tl) ? `<div class="meta" style="opacity:.7">${esc(earlierNote(tl))}</div>` : "")
                + (tl.allowed_next.length ? `<div class="meta" style="margin-top:3px;opacity:.8">next: ${tl.allowed_next.map(esc).join(" · ")}</div>` : "");
              await renderAttachments(ctx, pid, t.id, drawer);
            } catch (e) {
              drawer.innerHTML = `<div class="meta">timeline unavailable: ${esc((e as Error).message)}</div>`;
            }
          };
          list.appendChild(card);
        }
        if (col.topics.length > 50) {
          list.insertAdjacentHTML("beforeend", `<div class="meta" style="opacity:.7">+${col.topics.length - 50} more</div>`);
        }
        lane.appendChild(list);
        lanes.appendChild(lane);
      }
      body.appendChild(lanes);
      const note = document.createElement("div");
      note.className = "meta"; note.style.cssText = "margin-top:8px;opacity:.8";
      note.textContent = b.note;
      body.appendChild(note);
    } catch (e) {
      body.innerHTML = `<div class="meta">Board unavailable: ${esc((e as Error).message)}</div>`;
    }
  }

  (controls.querySelector("#tb-apply") as HTMLButtonElement).onclick = () => void load();
  (controls.querySelector("#tb-group") as HTMLSelectElement).onchange = () => void load();
  (controls.querySelector("#tb-filter") as HTMLInputElement).onkeydown = (e) => {
    if (e.key === "Enter") void load();
  };
  await load();
}

/** ATTACH-SEALED — the files on this topic, inside the drawer that already opens on a card click.
 *
 *  The four attachment routes shipped with no caller anywhere in this app, so a site photo could
 *  not be put on a punch item or an RFI from any screen — and had one existed, the bytes could not
 *  have come back: both download guards read a `project_id` the attachment row has no column for,
 *  so under RBAC they refused every caller including the project's own admin.
 *  `services/api/test_attach_sealed.py` holds that measurement.
 *
 *  Appended to the drawer rather than given a panel of its own: a photo is evidence ABOUT an issue,
 *  and the place somebody wants it is the place they are already reading the issue's history.
 *
 *  Every filename is free text chosen by whoever uploaded it, so it is escaped on the way in — and
 *  the link goes through a MINTED SIGNED URL, because an `<a>` carries no auth header and the
 *  download route takes no `{pid}` to gate on. */
export async function renderAttachments(
  ctx: PanelContext, pid: string, tid: string, host: HTMLElement,
): Promise<void> {
  const sec = document.createElement("div");
  sec.style.cssText = "margin-top:6px;border-top:1px dashed var(--border,#e5e7eb);padding-top:5px";
  sec.innerHTML = `<div class="meta" style="margin:0">loading files…</div>`;
  host.appendChild(sec);
  try {
    const a = await ctx.host.api.topicAttachments(pid, tid);
    // `total` is the TOPIC's count; `attachments` is one capped page of it. Printing the page's
    // length as the total is the TRUNC-COUNTED defect, so the page says so when it is not all.
    const shown = a.attachments.length;
    const head = a.truncated
      ? `📎 ${shown} of ${a.total} file(s) — newest first`
      : `📎 ${a.total} file(s)`;
    sec.innerHTML = `<div class="meta" style="margin:0 0 3px">${esc(head)}</div>`;
    const list = document.createElement("div");
    list.style.cssText = "display:flex;flex-direction:column;gap:2px";
    for (const f of a.attachments) {
      const row = document.createElement("div");
      row.style.cssText = "display:flex;gap:6px;align-items:baseline;font-size:11px";
      const link = document.createElement("a");
      link.textContent = f.filename;
      link.href = "#";
      link.style.cssText = "cursor:pointer;text-decoration:underline";
      link.title = `${f.kind} · ${Math.round(f.size / 1024)} KB`;
      link.onclick = async (ev) => {
        ev.preventDefault();
        ev.stopPropagation();          // the card's own onclick closes the drawer
        try {
          const signed = await ctx.host.api.topicAttachmentUrl(f.id);
          // the minted link is short-lived, and saying so is cheaper than a reader wondering why a
          // copied URL stopped working later
          link.title = `${f.kind} · ${Math.round(f.size / 1024)} KB · link valid `
            + `${Math.round(signed.expires_in / 60)} min`;
          window.open(signed.url, "_blank", "noopener");
        } catch (err) {
          link.insertAdjacentHTML("afterend",
            `<span class="meta" style="margin:0">— ${esc((err as Error).message)}</span>`);
        }
      };
      row.appendChild(link);
      row.insertAdjacentHTML("beforeend",
        `<span class="meta" style="margin:0">${esc(f.kind)} · ${Math.round(f.size / 1024)} KB`
        + `${f.created_at ? ` · ${esc(f.created_at.slice(0, 10))}` : ""}</span>`);
      list.appendChild(row);
    }
    sec.appendChild(list);

    const add = document.createElement("div");
    add.style.cssText = "margin-top:4px;display:flex;gap:6px;align-items:center";
    add.innerHTML = `<input type="file" style="font-size:11px;max-width:190px">`
      + `<select style="font-size:11px"><option value="photo">photo</option>`
      + `<option value="drawing">drawing</option><option value="pdf">pdf</option>`
      + `<option value="file">file</option></select>`
      + `<button class="btn" style="font-size:11px;padding:2px 7px">Attach</button>`
      + `<span class="meta" style="margin:0"></span>`;
    add.onclick = (ev) => ev.stopPropagation();
    const [input, kindSel, btn, note] = [
      add.querySelector("input") as HTMLInputElement,
      add.querySelector("select") as HTMLSelectElement,
      add.querySelector("button") as HTMLButtonElement,
      add.querySelector("span") as HTMLElement,
    ];
    btn.onclick = async (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const file = input.files?.[0];
      if (!file) { note.textContent = "choose a file first"; return; }
      btn.disabled = true;
      note.textContent = "uploading…";
      try {
        await ctx.host.api.addTopicAttachment(pid, tid, file, kindSel.value);
        sec.remove();
        await renderAttachments(ctx, pid, tid, host);     // re-read, so the total is the server's
      } catch (err) {
        note.textContent = (err as Error).message;
        btn.disabled = false;
      }
    };
    sec.appendChild(add);
  } catch (e) {
    sec.innerHTML = `<div class="meta" style="margin:0">files unavailable: `
      + `${esc((e as Error).message)}</div>`;
  }
}

/** The drawer's "…N earlier event(s)" line, or "" when the whole history is on screen.
 *
 *  **This was already a disclosure, and it was wrong — which is the sharper half of the finding.**
 *  It computed N from `event_count`, and `event_count` was the size of the server's capped window
 *  rather than the topic's history. A topic with 620 events reported 500, so the drawer said
 *  "…488 earlier" while 120 more had been dropped before the response was built. A caller that
 *  tries to be honest with a number that has already been truncated is *more* misleading than one
 *  that says nothing, because it looks like it counted.
 *
 *  `event_total` is the topic's real count, so the note is now against the history rather than
 *  against the window. Shown: the newest 12. */
export function earlierNote(tl: { event_count: number; event_total?: number }, shown = 12): string {
  const total = typeof tl.event_total === "number" ? Math.max(tl.event_total, tl.event_count)
                                                   : tl.event_count;
  return total > shown ? `…${total - shown} earlier event(s)` : "";
}
