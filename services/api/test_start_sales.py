"""Selling the full model from the public start page: nobody gets it without paying, a buyer always gets it, and nothing the
browser says counts as payment. Stripe is a stand-in here: it answers as Stripe's documents say, and nothing leaves this machine.
Run: PYTHONPATH="src;../data/src" ./.venv/Scripts/python.exe test_start_sales.py"""
import hashlib
import hmac
import io
import json
import os
import time
import urllib.parse
import zipfile
from datetime import datetime, timedelta, timezone

os.environ["DATABASE_URL"] = "sqlite:///./test_start_sales.db"
os.environ["STORAGE_DIR"] = "./test_storage_start_sales"
os.environ["AEC_AUTH_SECRET"] = "a-test-signing-secret-that-is-long-enough"
os.environ["AEC_RBAC"] = "1"
for bucket in ("START", "START_OPTIONS", "START_PACKAGE", "START_CHECKOUT", "START_ORDER", "START_MAIL", "START_STRIPE"):
    os.environ[f"AEC_THROTTLE_{bucket}_RPM"] = "0"
SET = {"START_PRICE_USD": "199", "STRIPE_SECRET_KEY": "the-stripe-key", "STRIPE_WEBHOOK_SECRET": "the-hook-secret",
       "START_PUBLIC_URL": "https://nyc.example.com/", "START_SUPPORT_EMAIL": "help@example.com"}
for k in SET:
    os.environ.pop(k, None)
if os.path.exists("./test_start_sales.db"):
    os.remove("./test_start_sales.db")

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select, update  # noqa: E402

from aec_api import auth, quickstart, start_sales  # noqa: E402
from aec_api.db import SessionLocal  # noqa: E402
from aec_api.main import app  # noqa: E402
from aec_api.models import StartOrder  # noqa: E402

LOT = {"lot_width": 10.06, "lot_depth": 30.48, "far": 3.0, "coverage_max": 0.7, "front_setback": 0, "rear_setback": 9.144, "side_setback": 0, "jurisdiction": "nyc",
       "land_cost": 1e6, "hard_cost_psf": 400, "rent_psf_month": 5, "exit_cap": 0.05, "height_limit": 13}
FULL = {"model.ifc", "footings.csv", "site-logistics.txt", "building-systems.txt", "fire-and-utilities.txt"}


class Stripe:
    """What the real one would remember and answer."""
    def __init__(self):
        self.sessions, self.disputes, self.asked, self.down = {}, {}, [], False

    def __call__(self, r: httpx.Request) -> httpx.Response:
        assert r.headers["authorization"] == "Bearer " + os.environ["STRIPE_SECRET_KEY"] and r.url.host == "api.stripe.com" and r.url.scheme == "https"
        assert r.headers["stripe-version"], "an old account would answer in another shape"
        self.asked.append((r.method, r.url.path))
        if self.down:
            raise httpx.ConnectError("down")
        path, q = r.url.path.removeprefix("/v1"), r.url.params
        if r.method == "POST" and path == "/checkout/sessions":
            f = dict(urllib.parse.parse_qsl(r.content.decode()))
            assert r.headers["idempotency-key"] == f["client_reference_id"] and f["mode"] == "payment" and f["adaptive_pricing[enabled]"] == "false"
            assert (f["line_items[0][price_data][unit_amount]"], f["line_items[0][price_data][currency]"]) == ("19900", "usd")
            sid = f"cs_{len(self.sessions) + 1}"
            self.sessions[sid] = {"id": sid, "url": f"https://checkout.stripe.com/c/{sid}", "client_reference_id": f["client_reference_id"], "status": "open",
                                  "livemode": os.environ["STRIPE_SECRET_KEY"] == "the-stripe-key", "payment_status": "unpaid", "payment_intent": None, "back": f["success_url"], "cancel": f["cancel_url"]}
            return httpx.Response(200, json=self.sessions[sid])
        if path == "/disputes":
            return httpx.Response(200, json={"data": [{"status": self.disputes[q["payment_intent"]]}]})
        if path == "/checkout/sessions":
            return httpx.Response(200, json={"data": [s for s in self.sessions.values() if (s["payment_intent"] or {}).get("id") == q["payment_intent"]]})
        got = self.sessions.get(path.rsplit("/", 1)[-1])
        if not got:
            return httpx.Response(404, json={"error": {"type": "invalid_request_error"}})
        whole = q.get("expand[]") == "payment_intent.latest_charge" or not got["payment_intent"]
        return httpx.Response(200, json=got if whole else {**got, "payment_intent": got["payment_intent"]["id"]})

    def pay(self, sid, email="Buyer@Example.com"):
        self.sessions[sid].update(status="complete", payment_status="paid", customer_details={"email": email},
                                  payment_intent={"id": f"pi_{sid}", "latest_charge": {"refunded": False, "disputed": False}})
        return self.sessions[sid]

    def charge(self, sid, dispute=None, **now):
        self.sessions[sid]["payment_intent"]["latest_charge"].update(now)
        if dispute:
            self.disputes[f"pi_{sid}"] = dispute


stripe = Stripe()
real_client = start_sales._client
start_sales._client = lambda: httpx.Client(base_url=start_sales.STRIPE, transport=httpx.MockTransport(stripe), headers=real_client().headers)
mail: list = []
start_sales.mailer.send_email = lambda to, subject, text, *a: mail.append((to, subject, text)) or "sent"


def hook(kind, what, secret="the-hook-secret", when=None, spoil=b""):
    body = json.dumps({"type": kind, "data": {"object": what}}).encode()
    when = int(time.time() if when is None else when)
    sig = hmac.new(secret.encode(), f"{when}.".encode() + body, hashlib.sha256).hexdigest()
    return c.post("/start/stripe", content=body + spoil, headers={"Stripe-Signature": f"t={when},v0=nonsense,v1={sig}"}).status_code


def names(r):
    return set(zipfile.ZipFile(io.BytesIO(r.content)).namelist())


with TestClient(app) as c:
    option = c.post("/start/options", json=LOT).json()["options"][0]
    ask = {"name": "=Elm St\r\nBcc: x", "request": option["request"]}

    # --- free, as it is everywhere no price is set
    assert c.get("/start/offer").json() == {"priced": False, "open": False, "price_cents": None, "currency": "usd", "support": None, "mail": False}
    assert FULL <= names(c.post("/start/package", json=ask)) and c.post("/start/checkout", json=ask).status_code == 503

    # --- a price with anything else missing or unreadable sells nothing AND gives nothing away
    for gone in [*SET, "nonsense price", "plain http"]:
        os.environ.update(SET)
        if gone == "nonsense price":
            os.environ["START_PRICE_USD"] = "a lot"
        elif gone == "plain http":
            os.environ["START_PUBLIC_URL"] = "http://nyc.example.com"
        else:
            os.environ.pop(gone)
        said = c.get("/start/offer").json()
        assert not said["open"] and said["price_cents"] is None and said["priced"] == (gone != "START_PRICE_USD"), (gone, said)
        assert c.post("/start/checkout", json=ask).status_code == 503, gone
    os.environ.update({**SET, "STRIPE_SECRET_KEY": ""})
    free = names(c.post("/start/package", json=ask))
    assert free == {"README.txt", "drawings.pdf", "pro-forma.xlsx", "decide-first.txt"}, free
    os.environ.update(SET)
    kept, auth._SECRET = auth._SECRET, auth._DEV_SECRET.encode()
    assert not start_sales.selling(), "links signed with the public secret can be made by anybody"
    auth._SECRET = kept
    for said, cents in (("199", 19900), ("$1,250.50", 125050), ("0", 0), ("", 0), ("-5", -1), ("1e3", -1)):
        os.environ["START_PRICE_USD"] = said
        assert start_sales.price_cents() == cents, said
    os.environ.update(SET)

    # --- for sale: the free study is what it says it is, and the page cannot order something it did not offer
    assert c.get("/start/offer").json() == {"priced": True, "open": True, "price_cents": 19900, "currency": "usd", "support": "help@example.com", "mail": False}
    r = c.post("/start/package", json=ask)
    assert not names(r) & FULL and "trade-scopes" not in str(names(r))
    assert "The full package adds" in zipfile.ZipFile(io.BytesIO(r.content)).read("README.txt").decode()
    assert c.post("/start/checkout", json={**ask, "request": {**ask["request"], "far": 40}}).status_code == 422 and not stripe.asked
    assert c.post("/start/checkout", json={**ask, "price_cents": 1}).status_code == 422, "the buyer does not name the price"

    # --- nobody is sent to pay when the payment page cannot be opened
    stripe.down = True
    assert c.post("/start/checkout", json=ask).status_code == 503
    stripe.down = False
    with SessionLocal() as db:
        assert not db.scalars(select(StartOrder)).all()

    url = c.post("/start/checkout", json=ask).json()["url"]
    assert url == "https://checkout.stripe.com/c/cs_1"
    back = stripe.sessions["cs_1"]["back"]
    assert back.startswith("https://nyc.example.com/start.html#order=") and "#" not in stripe.sessions["cs_1"]["cancel"]
    key = {"key": back.split("#order=")[1]}

    # --- coming back is not paying
    assert c.post("/start/order", json=key).json()["status"] == "pending"
    assert c.post("/start/order/package", json=key).status_code == 402
    # --- nor is somebody else's say-so, and nor is a signed message: Stripe is asked, and it says nobody has paid
    paid = {**stripe.sessions["cs_1"], "payment_status": "paid", "payment_intent": "pi_x"}
    for how in ({"secret": "guess"}, {"when": time.time() - 900}, {"when": time.time() + 900}, {"spoil": b" "}):
        asked = len(stripe.asked)
        assert hook("checkout.session.completed", paid, **how) == 400 and len(stripe.asked) == asked, how
    assert c.post("/start/stripe", content=b"{}").status_code == 400
    assert c.post("/start/stripe", content=b"x" * 1_100_000).status_code == 413
    assert hook("checkout.session.completed", paid) == 200 and hook("invoice.paid", {}) == 200 and hook("checkout.session.completed", {"client_reference_id": "nobody"}) == 200
    assert c.post("/start/order", json=key).json()["status"] == "pending" and not mail
    # --- nor a link somebody made up
    oid, sig = key["key"].split(".")
    for bad in ("", oid, f"{oid}.", f"{oid}.{'0' * 64}", f"{'0' * 32}.{sig}", f"{oid}.{sig}é"):
        assert c.post("/start/order", json={"key": bad}).status_code == 404 == c.post("/start/order/package", json={"key": bad}).status_code, bad

    # --- paid: once, however many times it is said, and the link is mailed once
    done = stripe.pay("cs_1")
    assert [hook("checkout.session.completed", done) for _ in range(3)] == [200] * 3
    assert c.post("/start/order", json=key).json() == {"name": "Elm St Bcc x", "status": "paid", "support": "help@example.com"}
    assert len(mail) == 1 and mail[0][0] == "buyer@example.com" and back in mail[0][2] and "\n" not in mail[0][1], mail
    got = c.post("/start/order/package", json=key)
    assert FULL <= names(got) and any(n.startswith("trade-scopes/") for n in names(got)), names(got)

    # --- what was bought stays what it was: not built again, whatever happens to the generator, and not replaced when storage fails
    def broken(*_a, **_k):
        raise OSError("storage is away")
    was, quickstart.package, get = quickstart.package, broken, start_sales.storage.get
    try:
        assert c.post("/start/order/package", json=key).content == got.content
        start_sales.storage.get = broken
        try:
            assert c.post("/start/order/package", json=key).status_code >= 500
        except OSError:
            pass
        start_sales.storage.get = get
        assert c.post("/start/order/package", json=key).content == got.content
    finally:
        quickstart.package, start_sales.storage.get = was, get

    # --- a file that was only half written, or written second, is never the one the buyer gets
    c.post("/start/checkout", json=ask)
    two = {"key": stripe.sessions["cs_2"]["back"].split("#order=")[1]}
    # --- and the buyer's page finds out by itself when no message ever comes
    stripe.down = True
    assert c.post("/start/order", json=two).json()["status"] == "pending"
    assert hook("checkout.session.completed", stripe.sessions["cs_2"]) == 503, "Stripe has to be told to try again"
    stripe.down = False
    stripe.pay("cs_2", "other@example.com")
    assert c.post("/start/order", json=two).json()["status"] == "paid" and len(mail) == 2
    kept, start_sales.storage.put = start_sales.storage.put, broken
    try:
        c.post("/start/order/package", json=two)
    except OSError:
        pass
    start_sales.storage.put = kept
    with SessionLocal() as db:
        mine = start_sales.find(db, two["key"])
        assert mine.package_key is None

        def meanwhile():                                   # somebody else's build finishes first
            with SessionLocal() as other:
                assert start_sales.package(other, start_sales.find(other, two["key"]), lambda: b"first") == b"first"
            return b"second"
        assert start_sales.package(db, mine, meanwhile) == b"first"
        assert len(os.listdir(f"./test_storage_start_sales/start-orders/{mine.id}")) == 1, "the second file was left behind"

    # --- money given back closes the download, and part of it does not
    def stands(k=two):
        return c.post("/start/order", json=k).json()["status"], c.post("/start/order/package", json=k).status_code
    stripe.charge("cs_2", refunded=False)
    hook("charge.refunded", {"payment_intent": "pi_cs_2"})
    assert stands() == ("paid", 200)
    # a dispute holds it, winning opens it, and an old message about the dispute, come late, does not close it again
    stripe.charge("cs_2", "needs_response", disputed=True)
    hook("charge.dispute.created", {"payment_intent": "pi_cs_2"})
    assert stands() == ("disputed", 402)
    stripe.charge("cs_2", "won")
    hook("charge.dispute.closed", {"payment_intent": "pi_cs_2"})
    hook("charge.dispute.created", {"payment_intent": "pi_cs_2"})
    assert stands() == ("paid", 200)
    stripe.charge("cs_2", "lost")
    assert stands() == ("refunded", 402), "a lost dispute is money given back, heard of or not"
    stripe.charge("cs_2", "won", refunded=True)
    hook("checkout.session.completed", stripe.sessions["cs_2"])
    stripe.down = True
    assert stands() == ("refunded", 402), "closed stays closed while Stripe is away"
    assert stands(key) == ("paid", 200), "and a buyer is not locked out by it"
    stripe.down = False
    assert stands(key) == ("paid", 200), "one refund closed somebody else's order"
    # refunded before anybody here heard it was paid
    c.post("/start/checkout", json=ask)
    three = {"key": stripe.sessions["cs_3"]["back"].split("#order=")[1]}
    stripe.pay("cs_3", "quick@example.com")
    stripe.charge("cs_3", refunded=True)
    hook("charge.refunded", {"payment_intent": "pi_cs_3"})
    hook("checkout.session.completed", stripe.sessions["cs_3"])
    assert stands(three) == ("refunded", 402) and len(mail) == 2

    # disputed before anybody here heard it was paid: the link goes out when the dispute is won, once
    c.post("/start/checkout", json=ask)
    four = {"key": stripe.sessions["cs_4"]["back"].split("#order=")[1]}
    stripe.pay("cs_4", "patient@example.com")
    stripe.charge("cs_4", "needs_response", disputed=True)
    hook("charge.dispute.created", {"payment_intent": "pi_cs_4"})
    assert stands(four) == ("disputed", 402) and len(mail) == 2
    stripe.charge("cs_4", "won")
    assert stands(four) == stands(four) == ("paid", 200) and [m[0] for m in mail[2:]] == ["patient@example.com"]
    mail.pop()

    # mail that fails gives its turn back, so the buyer can ask again at once
    works, start_sales.mailer.send_email = start_sales.mailer.send_email, lambda *a: "error"
    c.post("/start/checkout", json=ask)
    stripe.pay(max(stripe.sessions), "unlucky@example.com")
    hook("checkout.session.completed", stripe.sessions[max(stripe.sessions)])
    start_sales.mailer.send_email = works
    c.post("/start/order/mail", json={"email": "unlucky@example.com"})
    assert mail.pop()[0] == "unlucky@example.com"
    with SessionLocal() as db:
        db.delete(db.scalars(select(StartOrder).where(StartOrder.email == "unlucky@example.com")).one())
        db.commit()
    del stripe.sessions[max(stripe.sessions)]

    # --- a test card buys nothing that lasts: the link works while testing and not once real money is taken
    os.environ["STRIPE_SECRET_KEY"] = "sk_test_pretend"
    c.post("/start/checkout", json=ask)
    fake = {"key": stripe.sessions["cs_5"]["back"].split("#order=")[1]}
    stripe.pay("cs_5", "tester@example.com")
    assert stands(fake) == ("paid", 200) and mail.pop()[0] == "tester@example.com"
    os.environ["STRIPE_SECRET_KEY"] = SET["STRIPE_SECRET_KEY"]
    assert c.post("/start/order", json=fake).status_code == c.post("/start/order/package", json=fake).status_code == 404
    assert stands(key) == ("paid", 200)

    # --- people who bought are still helped after selling stops
    start_sales.mailer.smtp_configured = lambda: True
    os.environ["START_PRICE_USD"] = ""
    assert (c.get("/start/offer").json()["open"], c.get("/start/offer").json()["mail"]) == (False, True)
    assert c.post("/start/order", json=key).json()["support"] == "help@example.com" and stands(key) == ("paid", 200)
    os.environ["START_PRICE_USD"] = "199"

    # --- a lost link: the same answer for a stranger, no more than one mail in five minutes, none for a refunded order
    for who in ("stranger@example.com", "Buyer@example.com", "other@example.com"):
        r = c.post("/start/order/mail", json={"email": who})
        assert (r.status_code, r.json()) == (202, {"ok": True})
    assert len(mail) == 2, "mailed again seconds after the first"
    with SessionLocal() as db:
        db.execute(update(StartOrder).values(mailed_at=datetime.now(timezone.utc) - timedelta(minutes=6)))
        db.commit()
    for _ in range(3):
        c.post("/start/order/mail", json={"email": "buyer@example.com"})
        c.post("/start/order/mail", json={"email": "other@example.com"})
        c.post("/start/order/mail", json={"email": "tester@example.com"})
    assert [m[0] for m in mail[2:]] == ["buyer@example.com"] and back in mail[-1][2]
    assert c.post("/start/order/mail", json={"email": "a@b\nBcc: c@d"}).status_code == 422

    # --- an old order is forgotten once Stripe says its checkout ran out, never because nobody here heard of the payment
    for _ in range(4):
        c.post("/start/checkout", json=ask)
    del stripe.sessions["cs_6"]                            # one Stripe has never heard of does not stop the rest
    stripe.sessions["cs_7"]["status"] = "expired"
    stripe.pay("cs_8", "late@example.com")
    with SessionLocal() as db:
        db.execute(update(StartOrder).values(created_at=datetime.now(timezone.utc) - timedelta(days=40)))
        db.commit()
        start_sales.forget(db)
        left = {o.session_id: o.status for o in db.scalars(select(StartOrder))}
        assert left == {"cs_1": "paid", "cs_2": "refunded", "cs_3": "refunded", "cs_4": "paid", "cs_5": "paid", "cs_6": "pending", "cs_8": "paid", "cs_9": "pending"}, left
        assert mail[-1][0] == "late@example.com"
        stripe.down, asked = True, len(stripe.asked)
        start_sales.forget(db)
        assert len(stripe.asked) == asked + 1, "it kept asking while Stripe was away"
        stripe.down = False

    # --- the keys stay on the server
    seen = c.get("/start/offer").text + c.post("/start/order", json=key).text
    assert "the-stripe-key" not in seen and "the-hook-secret" not in seen

print("PASS start sales: no full model without payment, no payment on the browser's word, one mail, one file, refunds close it")
