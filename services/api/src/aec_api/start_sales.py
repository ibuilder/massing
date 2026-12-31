"""Selling the full building model from the public start page. Off until an operator sets a price.

The buyer pays on Stripe's own page, so no card number ever reaches this server, and gets a private link instead of an account:
nothing to sign up for, and no password to lose. The link is an order's id signed with the server's secret, so it is not stored
anywhere and a lost one can be mailed again. An order is paid only when Stripe says so, either by a signed message or by
asking Stripe about that exact checkout; what the buyer's browser says is never enough.

When a price is set and something else is missing, nothing is for sale and nobody gets the full model for free."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from . import auth, mailer, settings_store, storage
from .models import StartOrder

_log = logging.getLogger("aec.start_sales")
STRIPE = "https://api.stripe.com/v1"
TOLERANCE_S = 300                                          # how old a signed message may be
MAIL_AGAIN = timedelta(minutes=5)
FORGET = timedelta(days=30)                               # an order nobody paid for; a bank payment can take days
PRODUCT = "Full building model"


class NotForSale(Exception):
    """Nothing is for sale here, or Stripe cannot be reached. The text is fit to show a buyer."""


def price_cents() -> int:
    """The price in US cents, 0 when nothing is for sale. A price that cannot be read counts as a price: see `missing`."""
    said = (settings_store.get("START_PRICE_USD") or "").strip().lstrip("$").replace(",", "")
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
    out += [k for k in ("STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "START_SUPPORT_EMAIL") if not settings_store.get(k)]
    if not (settings_store.get("START_PUBLIC_URL") or "").startswith("https://"):
        out.append("START_PUBLIC_URL, starting with https://")
    if auth.secret_is_default():
        out.append("AEC_AUTH_SECRET")
    return out


def selling() -> bool:
    return price_cents() > 0 and not missing()


def offer() -> dict[str, Any]:
    """What the start page needs to know. `priced` without `open` means the full model is held back and cannot be bought yet."""
    price, ready = price_cents(), selling()
    return {"priced": price != 0, "open": ready, "price_cents": price if ready else None, "currency": "usd",
            "support": settings_store.get("START_SUPPORT_EMAIL") if ready else None, "mail": ready and mailer.smtp_configured()}


def _do(db: Session, change: Any) -> Any:
    """Run an update or delete in the database alone. Comparing dates in memory as well fails on SQLite, which drops their zone."""
    return db.execute(change.execution_options(synchronize_session=False))


# --- the private link --------------------------------------------------------------
def _sign(oid: str) -> str:
    return hmac.new(auth.signing_key(), f"start-order:{oid}".encode(), hashlib.sha256).hexdigest()


def link(oid: str) -> str:
    """Behind a #, so the key stays out of server logs and out of the address sent to other sites."""
    return f"{(settings_store.get('START_PUBLIC_URL') or '').rstrip('/')}/start.html#order={oid}.{_sign(oid)}"


def find(db: Session, key: str) -> StartOrder | None:
    oid, _, sig = key.partition(".")
    if not hmac.compare_digest(_sign(oid).encode(), sig.encode()):
        return None
    return db.get(StartOrder, oid)


# --- Stripe ------------------------------------------------------------------------
def _client() -> httpx.Client:
    return httpx.Client(base_url=STRIPE, timeout=20, headers={"Authorization": f"Bearer {settings_store.get('STRIPE_SECRET_KEY')}"})


def _stripe(method: str, path: str, **k: Any) -> dict[str, Any]:
    try:
        with _client() as c:
            r = c.request(method, path, **k)
        if r.status_code == 200:
            return r.json()
        said = (r.json().get("error") or {}).get("type") if r.headers.get("content-type", "").startswith("application/json") else ""
        _log.error("stripe refused %s: %s %r", path.split("/")[1], r.status_code, said)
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
        "mode": "payment", "client_reference_id": oid, "metadata[order]": oid, "payment_intent_data[metadata][order]": oid,
        "line_items[0][quantity]": "1", "line_items[0][price_data][currency]": "usd", "line_items[0][price_data][unit_amount]": str(price),
        "line_items[0][price_data][product_data][name]": PRODUCT,
        "line_items[0][price_data][product_data][description]": f"{name}. A first study made by software, not a permit set."[:300],
        "success_url": back, "cancel_url": back.partition("#")[0]})
    if not str(said.get("url") or "").startswith("https://") or not said.get("id"):
        raise NotForSale("The payment page could not be opened. You have not been charged. Try again in a minute.")
    db.add(StartOrder(id=oid, name=name, request=request, amount_cents=price, currency="usd", status="pending", session_id=said["id"]))
    _do(db, delete(StartOrder).where(StartOrder.status == "pending", StartOrder.created_at < datetime.now(timezone.utc) - FORGET))
    db.commit()
    return said["url"]


def signed(body: bytes, header: str, now: float | None = None) -> bool:
    """Whether Stripe sent these exact bytes in the last few minutes."""
    secret = settings_store.get("STRIPE_WEBHOOK_SECRET") or ""
    parts = [p.strip().partition("=") for p in header.split(",")]
    when = next((v for k, _, v in parts if k == "t"), "")
    if not secret or not re.fullmatch(r"\d{1,12}", when) or abs((now or time.time()) - int(when)) > TOLERANCE_S:
        return False
    want = hmac.new(secret.encode(), when.encode() + b"." + body, hashlib.sha256).hexdigest()
    return any(k == "v1" and hmac.compare_digest(want.encode(), v.encode()) for k, _, v in parts)


def settle(db: Session, session: dict[str, Any]) -> bool:
    """Mark the order this checkout belongs to as paid, once, and mail its link. False when it is not a payment for it."""
    order = db.get(StartOrder, str(session.get("client_reference_id") or ""))
    if not order or order.session_id != session.get("id") or session.get("payment_status") != "paid" \
            or session.get("currency") != order.currency or session.get("amount_subtotal") != order.amount_cents:
        return False
    email = str((session.get("customer_details") or {}).get("email") or "")[:254] or None
    # the message and the buyer's own page can both get here first: only one of them changes the row
    done = _do(db, update(StartOrder).where(StartOrder.id == order.id, StartOrder.status == "pending").values(
        status="paid", paid_at=datetime.now(timezone.utc), email=email.lower() if email else None, payment_id=str(session.get("payment_intent") or "") or None))
    db.commit()
    db.refresh(order)
    if done.rowcount:
        _mail(db, order)
    return True


#: what Stripe says -> (the state it moves an order to, the states it can move from)
_TURNS = {"charge.refunded": ("refunded", ("paid", "disputed")), "charge.dispute.created": ("disputed", ("paid",))}


def heard(db: Session, event: dict[str, Any]) -> None:
    """Act on a message whose signature has been checked. Anything else Stripe sends is ignored."""
    kind, what = str(event.get("type")), (event.get("data") or {}).get("object") or {}
    if kind in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
        settle(db, what)
        return
    to, was = _TURNS.get(kind, ("", ()))
    if kind == "charge.dispute.closed":                    # the bank has decided
        to, was = ("paid", ("disputed",)) if what.get("status") in ("won", "warning_closed") else ("refunded", ("disputed",))
    if not to or kind == "charge.refunded" and not what.get("refunded"):      # part of the money back leaves the order as it is
        return
    if paid := str(what.get("payment_intent") or ""):
        _do(db, update(StartOrder).where(StartOrder.payment_id == paid, StartOrder.status.in_(was)).values(status=to))
        db.commit()


def refresh(db: Session, order: StartOrder) -> StartOrder:
    """Ask Stripe about an order that is still waiting, for when its message is late or lost."""
    if order.status == "pending" and order.session_id:
        settle(db, _stripe("GET", f"/checkout/sessions/{order.session_id}"))
        db.refresh(order)
    return order


# --- the mail and the file ---------------------------------------------------------
def _mail(db: Session, order: StartOrder) -> None:
    if not order.email:
        return
    said = mailer.send_email(order.email, f"Your building model: {order.name}", (
        f"Thank you. This is your private link to the full package for {order.name}:\n\n{link(order.id)}\n\n"
        "Anyone with the link can download it, so share it only with people who should have it.\n\n"
        "It is a first study made by software. It is not a permit set. An architect and an engineer have to review and stamp drawings before anything is filed.\n\n"
        f"Questions, or a refund: {settings_store.get('START_SUPPORT_EMAIL')}\n"))
    if said == "sent":
        _do(db, update(StartOrder).where(StartOrder.id == order.id).values(mailed_at=datetime.now(timezone.utc)))
        db.commit()


def mail_again(db: Session, email: str) -> None:
    """Send the links bought with this address back to it. Says nothing about whether there were any."""
    since = datetime.now(timezone.utc) - MAIL_AGAIN
    for order in db.scalars(select(StartOrder).where(StartOrder.email == email.strip().lower(), StartOrder.status == "paid").order_by(StartOrder.created_at.desc()).limit(10)):
        # one worker takes each, so asking over and over cannot fill somebody's inbox
        won = _do(db, update(StartOrder).where(StartOrder.id == order.id, (StartOrder.mailed_at.is_(None)) | (StartOrder.mailed_at < since)).values(mailed_at=datetime.now(timezone.utc)))
        db.commit()
        if won.rowcount:
            _mail(db, order)


def package(db: Session, order: StartOrder, build: Any) -> bytes:
    """The buyer's package. Built the first time and kept, so it is the same model every time and later changes here cannot
    alter or break what somebody paid for."""
    key = f"start-orders/{order.id}.zip"
    if not storage.exists(key):
        storage.put(key, build())
    blob = storage.get(key)
    _do(db, update(StartOrder).where(StartOrder.id == order.id).values(downloads=StartOrder.downloads + 1))
    db.commit()
    return blob


def event(body: bytes) -> dict[str, Any]:
    said = json.loads(body)
    return said if isinstance(said, dict) else {}
