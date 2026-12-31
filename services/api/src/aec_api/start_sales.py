"""Selling the full building model from the public start page. Off until an operator sets a price.

The buyer pays on Stripe's own page, so no card number ever reaches this server, and gets a private link instead of an account:
nothing to sign up for, and no password to lose. The link is an order's id signed with the server's secret, so it is not stored
anywhere and a lost one can be mailed again. What an order's state is, only Stripe knows, so it is always asked: a message from
Stripe or a buyer coming back is only the reason to ask. Messages come late, twice and in the wrong order, and asking does not care.

The settings are read from the environment alone, so every worker changes its mind at the same moment, when it is restarted.
When a price is set and something else is missing, nothing is for sale and nobody gets the full model for free."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from . import auth, mailer, storage
from .models import StartOrder

_log = logging.getLogger("aec.start_sales")
STRIPE, VERSION = "https://api.stripe.com/v1", "2025-03-31.basil"       # pinned, so an old account answers in the same shape
TOLERANCE_S = 300                                          # how old a signed message may be
MAIL_AGAIN = timedelta(minutes=5)
FORGET = timedelta(days=30)                               # an order nobody paid for; a bank payment can take days
PRODUCT = "Full building model"


def _set(key: str) -> str:
    return os.environ.get(key, "").strip()


class NotForSale(Exception):
    """Nothing is for sale here, or Stripe cannot be reached. The text is fit to show a buyer."""


class Unknown(NotForSale):
    """Stripe answered, and has never heard of what was asked about."""


def price_cents() -> int:
    """The price in US cents, 0 when nothing is for sale. A price that cannot be read counts as a price: see `missing`."""
    said = _set("START_PRICE_USD").lstrip("$").replace(",", "")
    if said in ("", "0"):
        return 0
    if not re.fullmatch(r"\d{1,5}(\.\d{2})?", said):
        return -1
    return round(float(said) * 100)


def missing() -> list[str]:
    """What still has to be set before anything can be sold. Empty when selling is off, or ready."""
    price = price_cents()
    if not price:
        return []
    out = [] if price >= 50 else ["START_PRICE_USD, as dollars like 199 or 199.00, and at least 0.50"]
    out += [k for k in ("STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "START_SUPPORT_EMAIL") if not _set(k)]
    if not _set("START_PUBLIC_URL").startswith("https://"):
        out.append("START_PUBLIC_URL, starting with https://")
    if auth.secret_is_default():
        out.append("AEC_AUTH_SECRET")
    return out


def selling() -> bool:
    return price_cents() > 0 and not missing()


def support() -> str | None:
    return _set("START_SUPPORT_EMAIL") or None


def live() -> bool:
    """Whether real money is being taken, and not the pretend money of a Stripe test key."""
    return not _set("STRIPE_SECRET_KEY").startswith(("sk_test_", "rk_test_"))


def offer() -> dict[str, Any]:
    """What the start page needs to know. `priced` without `open` means the full model is held back and cannot be bought yet."""
    price, ready = price_cents(), selling()
    return {"priced": price != 0, "open": ready, "price_cents": price if ready else None, "currency": "usd",
            "support": support() if ready else None,
            # people who already bought can still ask for their link after selling stops
            "mail": bool(mailer.smtp_configured() and _set("STRIPE_SECRET_KEY") and _set("START_PUBLIC_URL"))}


def _do(db: Session, change: Any) -> Any:
    """Run an update or delete in the database alone. Comparing dates in memory as well fails on SQLite, which drops their zone."""
    return db.execute(change.execution_options(synchronize_session=False))


# --- the private link --------------------------------------------------------------
def _sign(oid: str) -> str:
    return hmac.new(auth.signing_key(), f"start-order:{oid}".encode(), hashlib.sha256).hexdigest()


def link(oid: str) -> str:
    """Behind a #, so the key stays out of server logs and out of the address sent to other sites."""
    return f"{(_set('START_PUBLIC_URL') or '').rstrip('/')}/start.html#order={oid}.{_sign(oid)}"


def find(db: Session, key: str) -> StartOrder | None:
    """The order behind a link. One paid for with a test card is worth nothing once real money is taken."""
    oid, _, sig = key.partition(".")
    if not hmac.compare_digest(_sign(oid).encode(), sig.encode()):
        return None
    order = db.get(StartOrder, oid)
    return order if order and (order.live or not live()) else None


# --- Stripe ------------------------------------------------------------------------
def _client() -> httpx.Client:
    return httpx.Client(base_url=STRIPE, timeout=20, headers={"Authorization": f"Bearer {_set('STRIPE_SECRET_KEY')}", "Stripe-Version": VERSION})


def _stripe(method: str, path: str, **k: Any) -> dict[str, Any]:
    try:
        with _client() as c:
            r = c.request(method, path, **k)
        if r.status_code == 200:
            return r.json()
        said = (r.json().get("error") or {}).get("type") if r.headers.get("content-type", "").startswith("application/json") else ""
        _log.error("stripe refused %s: %s %r", path.split("/")[1], r.status_code, said)
        if r.status_code == 404:
            raise Unknown("That payment could not be found.")
    except (httpx.HTTPError, ValueError) as e:
        _log.error("stripe could not be reached: %s", type(e).__name__)
    raise NotForSale("The payment page could not be opened. You have not been charged. Try again in a minute.")


def checkout(db: Session, name: str, request: dict[str, Any]) -> str:
    """Save what is being bought, at today's price, and return the address of Stripe's page to pay for it."""
    if not selling():
        raise NotForSale("Buying the full model isn't open yet.")
    oid, price = uuid.uuid4().hex, price_cents()
    back = link(oid)
    said = _stripe("POST", "/checkout/sessions", headers={"Idempotency-Key": oid}, data={
        "mode": "payment", "client_reference_id": oid, "payment_intent_data[metadata][order]": oid,
        "adaptive_pricing[enabled]": "false",              # everybody pays the price on the page, in dollars
        "line_items[0][quantity]": "1", "line_items[0][price_data][currency]": "usd", "line_items[0][price_data][unit_amount]": str(price),
        "line_items[0][price_data][product_data][name]": PRODUCT,
        "line_items[0][price_data][product_data][description]": f"{name}. A first study made by software, not a permit set."[:300],
        "success_url": back, "cancel_url": back.partition("#")[0]})
    if not str(said.get("url") or "").startswith("https://") or not said.get("id"):
        raise NotForSale("The payment page could not be opened. You have not been charged. Try again in a minute.")
    db.add(StartOrder(id=oid, name=name, request=request, amount_cents=price, currency="usd", status="pending", session_id=said["id"], live=said.get("livemode") is True))
    db.commit()
    return said["url"]


def signed(body: bytes, header: str, now: float | None = None) -> bool:
    """Whether Stripe sent these exact bytes in the last few minutes."""
    secret = _set("STRIPE_WEBHOOK_SECRET")
    parts = [p.strip().partition("=") for p in header.split(",")]
    when = next((v for k, _, v in parts if k == "t"), "")
    if not secret or not re.fullmatch(r"\d{1,12}", when) or abs((now or time.time()) - int(when)) > TOLERANCE_S:
        return False
    want = hmac.new(secret.encode(), when.encode() + b"." + body, hashlib.sha256).hexdigest()
    return any(k == "v1" and hmac.compare_digest(want.encode(), v.encode()) for k, _, v in parts)


def _state(session: dict[str, Any]) -> str:
    """What has become of a checkout, from Stripe's own record of it with its payment and charge."""
    if session.get("payment_status") != "paid":
        return "pending"
    paid = session.get("payment_intent") or {}
    charge = paid.get("latest_charge") or {}
    if charge.get("refunded"):                             # all of it: part of the money back leaves the order as it is
        return "refunded"
    if charge.get("disputed"):
        said = {d.get("status") for d in _stripe("GET", "/disputes", params={"payment_intent": paid["id"], "limit": 100}).get("data", [])}
        if "lost" in said:
            return "refunded"
        if said - {"won", "warning_closed"}:
            return "disputed"
    return "paid"


def refresh(db: Session, order: StartOrder) -> StartOrder:
    """Ask Stripe what has become of an order and write it down. The first time it can be downloaded, mail its link.
    Raises NotForSale when Stripe cannot be reached, with nothing changed."""
    session = _stripe("GET", f"/checkout/sessions/{order.session_id}", params={"expand[]": "payment_intent.latest_charge"})
    if session.get("id") != order.session_id or session.get("client_reference_id") != order.id:
        return order
    state = _state(session)
    if state == "pending" or state == order.status:
        return order
    email = str((session.get("customer_details") or {}).get("email") or "")[:254].lower() or None
    first = _do(db, update(StartOrder).where(StartOrder.id == order.id, StartOrder.status == "pending").values(
        status=state, paid_at=datetime.now(timezone.utc), email=email, payment_id=session["payment_intent"]["id"])).rowcount
    if not first:
        _do(db, update(StartOrder).where(StartOrder.id == order.id).values(status=state))
    db.commit()
    db.refresh(order)
    if state == "paid" and _claim_mail(db, order.id, StartOrder.mailed_at.is_(None)):
        _mail(db, order)
    return order


def heard(db: Session, event: dict[str, Any]) -> None:
    """A message whose signature has been checked. It only says which order to ask about."""
    kind, what = str(event.get("type")), (event.get("data") or {}).get("object") or {}
    oid = str(what.get("client_reference_id") or "") if kind.startswith("checkout.session.") else ""
    if kind.startswith("charge.") and (paid := str(what.get("payment_intent") or "")):
        known = db.scalars(select(StartOrder.id).where(StartOrder.payment_id == paid).limit(1)).first()
        # a refund can be heard of before the payment it gives back
        oid = known or next((str(x.get("client_reference_id") or "") for x in _stripe("GET", "/checkout/sessions", params={"payment_intent": paid}).get("data", [])), "")
    if order := db.get(StartOrder, oid):
        refresh(db, order)


def forget(db: Session) -> None:
    """Delete old orders whose checkout Stripe says ran out with nobody paying. One it says anything else about stays."""
    old = select(StartOrder).where(StartOrder.status == "pending", StartOrder.created_at < datetime.now(timezone.utc) - FORGET)
    # the ones not looked at for longest come first, so a few that never settle cannot keep the rest waiting
    for order in db.scalars(old.order_by(StartOrder.checked_at.nulls_first(), StartOrder.created_at).limit(20)).all():
        _do(db, update(StartOrder).where(StartOrder.id == order.id).values(checked_at=datetime.now(timezone.utc)))
        db.commit()
        try:
            if _stripe("GET", f"/checkout/sessions/{order.session_id}").get("status") == "expired":
                _do(db, delete(StartOrder).where(StartOrder.id == order.id, StartOrder.status == "pending"))
                db.commit()
            else:
                refresh(db, order)
        except Unknown:
            continue                                       # such as a test order, once the key is a live one
        except NotForSale:
            return                                         # Stripe is away: try them all another day


# --- the mail and the file ---------------------------------------------------------
def _claim_mail(db: Session, oid: str, when: Any) -> bool:
    """Whether this caller is the one to mail the link: a message, the buyer's page and a second request can all ask at once."""
    won = _do(db, update(StartOrder).where(StartOrder.id == oid, when).values(mailed_at=datetime.now(timezone.utc))).rowcount
    db.commit()
    return bool(won)


def _mail(db: Session, order: StartOrder) -> None:
    """Send the link. When it could not be sent, give the turn back, so the buyer can ask for it at once."""
    if not order.email:
        return
    said = mailer.send_email(order.email, f"Your building model: {order.name}", (
        f"Thank you. This is your private link to the full package for {order.name}:\n\n{link(order.id)}\n\n"
        "Anyone with the link can download it, so share it only with people who should have it.\n\n"
        "It is a first study made by software. It is not a permit set. An architect and an engineer have to review and stamp drawings before anything is filed.\n\n"
        f"Questions, or a refund: {_set('START_SUPPORT_EMAIL')}\n"))
    if said != "sent":
        _do(db, update(StartOrder).where(StartOrder.id == order.id).values(mailed_at=None))
        db.commit()


def mail_again(db: Session, email: str) -> None:
    """Send the links bought with this address back to it. Says nothing about whether there were any."""
    since = datetime.now(timezone.utc) - MAIL_AGAIN
    for order in db.scalars(select(StartOrder).where(StartOrder.email == email.strip().lower(), StartOrder.status == "paid", StartOrder.live.is_(live())).order_by(StartOrder.created_at.desc()).limit(10)):
        if _claim_mail(db, order.id, (StartOrder.mailed_at.is_(None)) | (StartOrder.mailed_at < since)):      # so nobody can fill somebody's inbox
            _mail(db, order)


def package(db: Session, order: StartOrder, build: Any) -> bytes:
    """The buyer's package. Built the first time and kept, so it is the same model every time and later changes here cannot
    alter or break what somebody paid for. The order only learns the name of a file that was written whole, and only of the
    first one, so storage that fails halfway or cannot be reached never replaces it."""
    if not order.package_key:
        key = f"start-orders/{order.id}/{uuid.uuid4().hex}.zip"
        blob = build()
        storage.put(key, blob)
        won = _do(db, update(StartOrder).where(StartOrder.id == order.id, StartOrder.package_key.is_(None)).values(package_key=key)).rowcount
        db.commit()
        db.refresh(order)
        if not won:
            storage.delete(key)
    blob = storage.get(str(order.package_key))
    _do(db, update(StartOrder).where(StartOrder.id == order.id).values(downloads=StartOrder.downloads + 1))
    db.commit()
    return blob


def event(body: bytes) -> dict[str, Any]:
    said = json.loads(body)
    return said if isinstance(said, dict) else {}
