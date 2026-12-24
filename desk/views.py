import json
import os
import re
import secrets
import time
from datetime import timedelta
from urllib.parse import urlencode

import pyotp
from django.conf import settings
from django.contrib.auth import authenticate
from django.db import connection, transaction
from django.http import JsonResponse
from django.middleware.csrf import rotate_token
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET

from . import broker_reads, feed, fyers, orders
from .models import BrokerApp, Grant, Order
from .security import Refused, audit, digest, limit, sealed, unseal


def broker_app():
    row = BrokerApp.objects.filter(pk=1).first()
    if row:
        return unseal(row.sealed, "app:" + row.revision), row.revision
    cid = os.getenv("FYERS_CLIENT_ID", "")
    sec = os.getenv("FYERS_APP_SECRET", "")
    if cid and sec:
        return {"id": cid, "secret": sec}, digest("revision", cid + ":" + sec)
    return None, ""


def configured():
    mode = os.getenv("FYERS_MODE", "off")
    return (
        mode == "partner" or (mode == "personal" and bool(os.getenv("FYERS_OWNER_ID")))
    ) and bool(broker_app()[0])


def grant_for(request):
    session = request.session.get("connection")
    if not session:
        return None
    g = Grant.objects.filter(pk=session, expires__gt=timezone.now()).first()
    if not g or not configured() or g.revision != broker_app()[1]:
        feed.disconnect(session)
        return None
    return g


def disconnect(request):
    feed.disconnect(request.session.get("connection", ""))
    Grant.objects.filter(pk=request.session.get("connection", "")).delete()
    request.session.flush()
    rotate_token(request)


def setup(request, data):
    seed = os.getenv("OWNER_TOTP_SECRET")
    if not seed:
        raise Refused("Owner setup is disabled.", 403)
    limit("owner", "attempts", 5, 900)
    user = authenticate(
        request,
        username=string(data, "username", 150),
        password=string(data, "password", 256),
    )
    otp = string(data, "otp", 6)
    if not user or not user.is_superuser or not pyotp.TOTP(seed).verify(otp):
        audit.warning("owner_denied")
        raise Refused("Owner verification failed.", 403)
    limit("otp", otp, 1, 60)
    cid = string(data, "id", 64)
    sec = string(data, "secret", 256)
    if not re.fullmatch(r"[A-Za-z0-9_-]{5,64}", cid) or not re.fullmatch(
        r"[!-~]{6,256}", sec
    ):
        raise Refused("Invalid FYERS application details.")
    revision = secrets.token_hex(20)
    with transaction.atomic():
        BrokerApp.objects.update_or_create(
            pk=1,
            defaults={
                "revision": revision,
                "sealed": sealed({"id": cid, "secret": sec}, "app:" + revision),
            },
        )
        Grant.objects.all().delete()
    disconnect(request)
    audit.info("owner_app_rotated")
    return {"saved": True}


def string(data, key, size):
    value = data.get(key)
    if not isinstance(value, str) or not 1 <= len(value) <= size:
        raise Refused("Invalid field.")
    return value


def login(request):
    if not configured():
        raise Refused("FYERS sign-in is not configured on this deployment.", 503)
    app, revision = broker_app()
    state = secrets.token_urlsafe(32)
    disconnect(request)
    request.session["login"] = [digest("state", state), time.time(), revision]
    params = {
        "client_id": app["id"],
        "redirect_uri": settings.ORIGIN + "/oauth/callback",
        "response_type": "code",
        "state": state,
    }
    return {"url": fyers.HOST + "/api/v3/generate-authcode?" + urlencode(params)}


@require_GET
def callback(request):
    pending = request.session.pop("login", None)
    state = request.GET.get("state", "")
    code = request.GET.get("auth_code", "")
    if (
        not pending
        or not secrets.compare_digest(pending[0], digest("state", state))
        or time.time() - pending[1] > 300
        or not 1 <= len(code) <= 8192
    ):
        audit.warning("oauth_state_denied")
        return redirect("/?connection=failed")
    try:
        limit("callback", pending[0], 1, 600)
        app, revision = broker_app()
        if not configured() or pending[2] != revision:
            raise Refused("Configuration changed.")
        auth, uid = fyers.exchange(app, code)
        if (
            os.getenv("FYERS_MODE") == "personal"
            and uid != os.environ["FYERS_OWNER_ID"]
        ):
            raise Refused("Not the configured account.")
        owner = digest("owner", uid)
        disconnect(request)
        key = secrets.token_hex(32)
        Grant.objects.create(
            key=key,
            owner=owner,
            sealed=sealed({**auth, "suffix": uid[-3:]}, key + owner),
            expires=timezone.now() + timedelta(hours=8),
            revision=revision,
        )
        request.session["connection"] = key
        audit.info("broker_connected")
    except Exception:
        audit.warning("oauth_failed")
        return redirect("/?connection=failed")
    return redirect("/")


@require_GET
def home(request):
    return render(
        request,
        "index.html",
        {
            "setup": bool(os.getenv("OWNER_TOTP_SECRET")),
            "callback": settings.ORIGIN + "/oauth/callback",
        },
    )


def health(request):
    with connection.cursor() as cur:
        cur.execute("SELECT 1")
    return JsonResponse({"ok": True})


def handle(request, path):
    write = path in {
        "login",
        "logout",
        "setup",
        "arm",
        "disarm",
        "preview",
        "send",
        "cancel",
        "signals",
        "index-ticks",
    }
    if request.method != ("POST" if write else "GET"):
        raise Refused("Invalid method.", 405)
    data = json.loads(request.body or b"{}") if write else request.GET
    if not isinstance(data, dict):
        raise Refused("Invalid data.")
    if path == "logout":
        disconnect(request)
        audit.info("broker_disconnected")
        return {"ok": True}
    if path == "setup":
        return setup(request, data)
    if path == "login":
        limit(
            "login", request.session.session_key or request.META.get("REMOTE_ADDR"), 6
        )
        return login(request)
    g = grant_for(request)
    if path == "index-ticks":
        if not g:
            raise Refused("Connect your FYERS account.", 401)
        if data:
            raise Refused("Index quotes take no inputs.")
        from .signals import latest_ticks

        return latest_ticks(g)
    auth = unseal(g.sealed, g.key + g.owner) if g else None
    if auth:
        auth["owner"] = g.owner
        auth["fresh"] = path in ("preview", "send", "cancel")
    if path == "status":
        return {
            "configured": configured(),
            "connected": bool(g),
            "journalScope": digest("journal", g.key) if g else "demo",
            "suffix": auth["suffix"] if g else "",
            "policy": orders.policy() if g else None,
            "armedUntil": g.armed_until.isoformat() if g and g.armed_until else None,
        }
    if not g:
        raise Refused("Connect your FYERS account.", 401)
    if path == "signals":
        if data:
            raise Refused("The index monitor accepts no trading or market inputs.")
        limit("signals", g.owner, 48)
        from .signals import monitor

        return monitor(g, auth)
    limit("api", g.owner, 160)
    if path == "instruments":
        scope = data.get("scope", "all")
        return {"items": fyers.stocks(scope), "scope": scope}
    if path == "search":
        return {
            "results": fyers.search(data.get("segment", "NSE_CM"), data.get("q", ""))
        }
    if path == "quote":
        return fyers.quotes(auth, string(data, "symbols", 2800).split(","))
    if path == "history":
        return {
            "bars": fyers.candles(
                auth, fyers.lookup(data.get("symbol")), data.get("interval")
            )
        }
    if path == "depth":
        return fyers.depth(auth, fyers.lookup(data.get("symbol")))
    if path == "options":
        return fyers.options(auth, data.get("symbol"), data.get("expiry", ""))
    if path in ("orders", "positions", "holdings"):
        own = (
            Order.objects.filter(
                owner=g.owner, sent__date=fyers.now().date(), state="submitted"
            ).values_list("broker_id", flat=True)
            if path == "orders"
            else []
        )
        return {"rows": fyers.portfolio(auth, path), "mine": list(own)}
    if path == "disarm":
        Grant.objects.filter(pk=g.key).update(armed_until=None)
        Order.objects.filter(session=g.key, state="review").delete()
        return {"ok": True}
    if path in ("arm", "preview", "send", "cancel"):
        limit("manual", g.owner, 16)
        if path == "arm":
            return orders.arm(g, data)
        return {
            "preview": orders.preview,
            "send": orders.send,
            "cancel": orders.cancel,
        }[path](g, auth, data)
    raise Refused("Unknown action.", 404)


def api(request, path):
    try:
        return JsonResponse(handle(request, path))
    except broker_reads.Throttled as e:
        return JsonResponse(
            {"error": e.message, "retryAfter": e.seconds, "pool": e.pool},
            status=429,
            headers={"Retry-After": str(e.seconds)},
        )
    except Refused as e:
        return JsonResponse({"error": e.message}, status=e.status)
    except (json.JSONDecodeError, UnicodeError):
        return JsonResponse({"error": "Invalid request."}, status=400)
    except Exception:
        audit.error("service_failure")
        return JsonResponse(
            {
                "error": "Service unavailable. Check FYERS directly before repeating any action."
            },
            status=503,
        )
