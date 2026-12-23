"""Manual, single-use order reviews. PostgreSQL serializes submissions by FYERS identity."""

import os
import secrets
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import fyers
from .models import Counter, Grant, Order
from .security import Refused, audit


def policy():
    if not settings.DEV and os.getenv("LIVE_TRADING") == "enabled":
        try:
            p = {
                k: int(os.environ["MAX_" + k.upper()])
                for k in ("units", "value", "loss", "orders")
            }
            if min(p.values()) > 0:
                return p
        except (KeyError, ValueError):
            return None
    return None


def arm(grant, body):
    if body.get("confirm") != "LIVE" or not policy():
        raise Refused("Live orders are disabled.", 403)
    grant.armed_until = timezone.now() + timedelta(minutes=10)
    grant.save(update_fields=["armed_until"])
    audit.info("trade_enabled")
    return {"until": grant.armed_until.isoformat()}


def check(grant, auth, body):
    p = policy()
    if not p or not grant.armed_until or grant.armed_until <= timezone.now():
        raise Refused("Live mode is locked. Enable it again.", 403)
    now = fyers.now()
    if now.weekday() >= 5 or not "09:15" <= now.strftime("%H:%M") < "15:15":
        raise Refused("Order window is 09:15–15:15 IST on trading weekdays.")
    side = body.get("side")
    qty = body.get("qty")
    if (
        side not in ("BUY", "SELL")
        or type(qty) is not int
        or not 1 <= qty <= p["units"]
    ):
        raise Refused("Invalid side or quantity limit exceeded.")
    instrument = fyers.lookup(body.get("symbol"))
    if (
        instrument["kind"] == "INDEX"
        or instrument["lot"] <= 0
        or qty % instrument["lot"]
    ):
        raise Refused("Select a tradable instrument and a valid lot multiple.")
    try:
        raw = body["price"]
        if type(raw) not in (str, int, float) or len(str(raw)) > 16:
            raise ValueError
        price = Decimal(str(raw))
        tick = Decimal(str(instrument["tick"]))
        if (
            not price.is_finite()
            or price.as_tuple().exponent < -4
            or not 0 < price <= 10000000
            or tick <= 0
            or price % tick
        ):
            raise ValueError
    except (ValueError, KeyError, InvalidOperation):
        raise Refused("Use a positive limit price on the instrument tick.") from None
    if qty * price > p["value"]:
        raise Refused("Order value limit exceeded.")
    pnl = sum(x[-1] for x in fyers.portfolio(auth, "positions"))
    if pnl <= -p["loss"]:
        raise Refused("Position loss guard reached. Manage risk directly at FYERS.")
    quote = fyers.depth(auth, instrument)
    if (
        not -2 <= timezone.now().timestamp() - quote["stamp"] <= 15
        or not quote["bid"]
        or not quote["ask"]
        or quote["bid"][0][0] > quote["ask"][0][0]
    ):
        raise Refused("A fresh, two-sided market is required.")
    if quote["price"] <= 0 or abs(float(price) / quote["price"] - 1) > 0.02:
        raise Refused("Limit price must be within 2% of the last trade.")
    return {
        "symbol": instrument["symbol"],
        "code": instrument["code"],
        "lot": instrument["lot"],
        "qty": qty,
        "price": str(price),
        "side": side,
    }, p


def preview(grant, auth, data):
    body, _ = check(grant, auth, data)
    item = Order.objects.create(
        key=secrets.token_urlsafe(32),
        owner=grant.owner,
        session=grant.key,
        body=body,
        tag="DD" + secrets.token_hex(7),
    )
    return {**body, "review": item.key, "tag": item.tag}


def send(grant, auth, data):
    key = data.get("review")
    if not isinstance(key, str) or len(key) > 64 or data.get("confirm") != "SEND":
        raise Refused("Explicit confirmation required.")
    review = Order.objects.filter(
        key=key, session=grant.key, owner=grant.owner, state="review"
    ).first()
    if not review:
        raise Refused("Review unavailable.", 409)
    body, p = check(grant, auth, review.body)
    if body != review.body:
        raise Refused("Instrument changed. Review again.")
    day = fyers.now().date()
    with transaction.atomic():
        Counter.objects.select_for_update().get_or_create(
            key="trades:" + grant.owner,
            defaults={"expires": timezone.now() + timedelta(days=2)},
        )
        current = (
            Grant.objects.select_for_update()
            .filter(
                key=grant.key,
                expires__gt=timezone.now(),
                armed_until__gt=timezone.now(),
            )
            .first()
        )
        row = Order.objects.select_for_update().get(pk=key)
        at = timezone.now()
        if (
            not current
            or policy() != p
            or row.state != "review"
            or (at - row.created).total_seconds() > 30
        ):
            raise Refused("Expired or already used. Review again.", 409)
        orders = Order.objects.filter(owner=grant.owner, sent__date=day)
        if orders.filter(state="unknown").exists():
            raise Refused(
                "Unverified earlier order. Check FYERS directly. Trading blocked for today.",
                409,
            )
        if (
            orders.count() >= p["orders"]
            or orders.filter(sent__gte=at - timedelta(seconds=5)).exists()
        ):
            raise Refused("Daily submission cap or five-second cooldown reached.")
        row.sent = at
        row.state = "unknown"
        row.save(update_fields=["sent", "state"])
    payload = {
        "symbol": body["symbol"],
        "qty": body["qty"],
        "type": 1,
        "side": 1 if body["side"] == "BUY" else -1,
        "productType": "INTRADAY",
        "limitPrice": float(body["price"]),
        "stopPrice": 0,
        "validity": "DAY",
        "disclosedQty": 0,
        "offlineOrder": False,
        "orderTag": row.tag,
    }
    try:
        result = fyers.call("/api/v3/orders/sync", auth, body=payload)
        if not result.get("id"):
            raise ValueError
        row.broker_id = str(result["id"])
        row.state = "submitted"
        row.save(update_fields=["broker_id", "state"])
    except Exception:
        audit.warning("submission_unknown")
        raise Refused(
            "Submission unverified. Do not retry. Check FYERS directly. Blocked for today.",
            409,
        ) from None
    audit.info("order_submitted")
    return {"id": row.broker_id}


def cancel(grant, auth, data):
    oid = data.get("id")
    if (
        not grant.armed_until
        or grant.armed_until <= timezone.now()
        or not policy()
        or not isinstance(oid, str)
        or not oid
        or data.get("confirm") != "CANCEL"
    ):
        raise Refused("Enable live mode and confirm cancellation.")
    if not Order.objects.filter(
        owner=grant.owner,
        sent__date=fyers.now().date(),
        broker_id=oid,
        state="submitted",
    ).exists():
        raise Refused("Unknown order.", 404)
    fyers.call("/api/v3/orders/sync", auth, body={"id": oid}, method="DELETE")
    return {"requested": True}
