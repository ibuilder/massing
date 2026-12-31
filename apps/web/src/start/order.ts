/** What a buyer sees when they come back: the private link behind the # opens their download.
 *
 *  The browser coming back from the payment page proves nothing, so the server is asked, and asked again for a
 *  minute, because the payment company's message can land after the buyer does. */
import type { ApiClient } from "../api/client";
import type { StartOffer } from "../api/entitlements";

type Api = Pick<ApiClient, "startOrder" | "startOrderPackage" | "startOrderMail">;
const TRIES = 20, WAIT_MS = 3000;

function make<K extends keyof HTMLElementTagNameMap>(tag: K, cls = "", text = ""): HTMLElementTagNameMap[K] {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text) n.textContent = text;
  return n;
}

export function saveZip(blob: Blob, name: string): void {
  const a = make("a"); a.href = URL.createObjectURL(blob); a.download = name;
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 30_000);
}

export const orderKey = (hash: string): string | null => /^#order=([0-9a-f]{32}\.[0-9a-f]{64})$/.exec(hash)?.[1] ?? null;

export function mountOrder(box: HTMLElement, api: Api, offer: Promise<StartOffer | null>, hash = location.hash,
  wait: (ms: number) => Promise<void> = (ms) => new Promise((r) => { setTimeout(r, ms); })): void {
  const say = make("div", "st-say"); say.setAttribute("role", "status");
  const tell = (text: string, bad = false) => say.replaceChildren(...(text ? [make("p", bad ? "is-bad" : "", text)] : []));
  const key = orderKey(hash);
  if (hash.startsWith("#order=")) {
    const card = make("section", "st-order"), title = make("h2", "", "Your order"), get = make("button", "st-go", "Download the full package");
    get.type = "button"; get.hidden = true;
    const keep = make("p", "", "Save this page's address. It is your way back to the download, and anyone who has it can download too."); keep.hidden = true;
    card.append(title, keep, get, say); box.append(card);
    card.scrollIntoView({ block: "center" });
    get.onclick = async () => {
      get.disabled = true; tell("Preparing your package. The first time takes up to a minute.");
      try { saveZip(await api.startOrderPackage(key!), "massing-full-package.zip"); tell("Downloaded. You can come back for it whenever you like."); }
      catch (e) { tell((e as Error).message, true); } finally { get.disabled = false; }
    };
    const ask = async () => {
      if (!key) { tell("This link is not complete. Copy all of it from your email and try again.", true); return; }
      for (let i = 0; i < TRIES; i++) {
        let o;
        try { o = await api.startOrder(key); } catch (e) { tell((e as Error).message, true); return; }
        const help = o.support ? ` Write to ${o.support} if you have a question.` : "";
        if (o.status === "paid") { title.textContent = `Paid: ${o.name}`; keep.hidden = get.hidden = false; tell(""); return; }
        if (o.status !== "pending") { tell((o.status === "refunded" ? "This order was refunded, so its download is closed." : "The bank is looking into this payment, so the download is on hold.") + help, true); return; }
        tell("Waiting for the payment to be confirmed. This usually takes a few seconds.");
        if (i === TRIES - 1) tell("The payment isn't confirmed yet. If you paid, save this page's address and open it again in a few minutes." + help, true);
        else await wait(WAIT_MS);
      }
    };
    void ask();
    return;
  }
  void offer.then((o) => {
    if (!o?.mail) return;
    const card = make("details", "st-order"), form = make("form"), label = make("label", "", "The email you paid with"), email = make("input"), send = make("button", "", "Send my link");
    email.type = "email"; email.required = true; email.autocomplete = "email"; email.maxLength = 254;
    label.append(email); form.append(label, send); card.append(make("summary", "", "Already bought one? Get your link again"), form, say); box.append(card);
    form.onsubmit = async (e) => {
      e.preventDefault(); send.disabled = true;
      try { await api.startOrderMail(email.value.trim()); tell("If that address bought a package, its link is on the way."); }
      catch (err) { tell((err as Error).message, true); } finally { send.disabled = false; }
    };
  });
}
