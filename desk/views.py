import json
import os
import re
import secrets
import time
import traceback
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
from django.views.decorators.http import require_GET, require_safe

from . import broker_reads, feed, fyers, orders, upstox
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
    if g and g.revision.startswith("u:"):
        expected = (
            upstox.analytics_config()[1]
            if g.revision.startswith("u:a:")
            else upstox.config()[1]
        )
        if g.revision == expected:
            return g
        feed.disconnect(session)
        return None
    if not g or not configured() or g.revision != broker_app()[1]:
        feed.disconnect(session)
        return None
    return g


def disconnect(request):
    feed.disconnect(request.session.get("connection", ""))
    Grant.objects.filter(pk=request.session.get("connection", "")).delete()
    request.session.flush()
    rotate_token(request)


def verify_owner(request, data):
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


def setup(request, data):
    verify_owner(request, data)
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
        Grant.objects.exclude(revision__startswith="u:").delete()
    disconnect(request)
    audit.info("owner_app_rotated")
    return {"saved": True}


def connect_upstox_analytics(request, data):
    app, revision = upstox.analytics_config()
    if not app:
        raise Refused("Upstox Analytics Token is not configured.", 503)
    verify_owner(request, data)
    owner = digest("upstox-owner", app["owner"])
    suffix = app["owner"][-3:] if app["has_owner"] else "API"
    disconnect(request)
    key = secrets.token_hex(32)
    expires = timezone.now() + timedelta(hours=8)
    for old in Grant.objects.filter(owner=owner):
        feed.disconnect(old.key)
        old.delete()
    Grant.objects.create(
        key=key,
        owner=owner,
        sealed=sealed(
            {
                "provider": "Upstox",
                "token": app["token"],
                "mode": "analytics",
                "suffix": suffix,
            },
            key + owner,
        ),
        expires=expires,
        revision=revision,
    )
    request.session["connection"] = key
    audit.info("upstox_analytics_connected")
    return {"connected": True}


def string(data, key, size):
    value = data.get(key)
    if not isinstance(value, str) or not 1 <= len(value) <= size:
        raise Refused("Invalid field.")
    return value


def login(request, use_upstox=False):
    if use_upstox:
        app, revision = upstox.config()
        if not app:
            raise Refused("Upstox is not configured.", 503)
    elif not configured():
        raise Refused("FYERS sign-in is not configured on this deployment.", 503)
    else:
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
    return {
        "url": (
            upstox.LOGIN if use_upstox else fyers.HOST + "/api/v3/generate-authcode"
        )
        + "?"
        + urlencode(params)
    }


@require_GET
def callback(request):
    pending = request.session.pop("login", None)
    state = request.GET.get("state", "")
    use_upstox = bool(pending and pending[2].startswith("u:"))
    code = request.GET.get("code" if use_upstox else "auth_code", "")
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
        app, revision = upstox.config() if use_upstox else broker_app()
        if not app or (not use_upstox and not configured()) or pending[2] != revision:
            raise Refused("Configuration changed.")
        auth, uid = (upstox if use_upstox else fyers).exchange(app, code)
        if (
            not use_upstox
            and os.getenv("FYERS_MODE") == "personal"
            and uid != os.environ["FYERS_OWNER_ID"]
        ):
            raise Refused("Not the configured account.")
        owner = digest("upstox-owner" if use_upstox else "owner", uid)
        disconnect(request)
        key = secrets.token_hex(32)
        expires = timezone.now() + timedelta(hours=8)
        if use_upstox:
            now = fyers.now()
            cutoff = now.replace(hour=3, minute=30, second=0, microsecond=0)
            expires = min(
                expires, cutoff if now < cutoff else cutoff + timedelta(days=1)
            )
            for old in Grant.objects.filter(owner=owner):
                feed.disconnect(old.key)
                old.delete()
        Grant.objects.create(
            key=key,
            owner=owner,
            sealed=sealed({**auth, "suffix": uid[-3:]}, key + owner),
            expires=expires,
            revision=revision,
        )
        request.session["connection"] = key
        audit.info("broker_connected")
    except Exception as exc:
        audit.warning(
            "oauth_failed broker=%s error=%s status=%s",
            "upstox" if use_upstox else "fyers",
            type(exc).__name__,
            getattr(exc, "status", "-"),
        )
        return redirect("/?connection=failed")
    return redirect("/")


@require_GET
def home(request):
    app, _ = upstox.config()
    client = app["id"] if app else ""
    return render(
        request,
        "index.html",
        {
            "setup": bool(os.getenv("OWNER_TOTP_SECRET")),
            "callback": settings.ORIGIN + "/oauth/callback",
            "upstox_key_end": client[-4:] if len(client) >= 8 else "",
            "upstox_analytics": bool(
                upstox.analytics_config()[0] and os.getenv("OWNER_TOTP_SECRET")
            ),
        },
    )


@require_safe
def ready(request):
    # Render probes every few seconds. Keep the database check at /healthz
    # separate so a sleeping Postgres instance cannot cause a restart loop.
    return JsonResponse({"ok": True})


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
        "upstox-analytics",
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
    if path == "upstox-analytics":
        return connect_upstox_analytics(request, data)
    if path == "login":
        limit(
            "login", request.session.session_key or request.META.get("REMOTE_ADDR"), 6
        )
        return login(request, data.get("broker") == "Upstox")
    g = grant_for(request)
    if path == "index-ticks":
        if not g:
            raise Refused("Connect your broker account.", 401)
        if data:
            raise Refused("Index quotes take no inputs.")
        from .signals import latest_ticks

        return latest_ticks(g)
    auth = unseal(g.sealed, g.key + g.owner) if g else None
    if auth:
        auth["owner"] = g.owner
        auth["fresh"] = path in ("preview", "send", "cancel")
    broker = upstox if auth and auth.get("provider") == "Upstox" else fyers
    if broker is upstox and path in ("arm", "preview", "send", "cancel"):
        raise Refused("Upstox is read-only.", 403)
    if path == "status":
        return {
            "configured": configured(),
            "upstox": bool(upstox.config()[0]),
            "upstoxAnalytics": bool(
                upstox.analytics_config()[0] and os.getenv("OWNER_TOTP_SECRET")
            ),
            "upstoxMode": auth.get("mode", "oauth") if g and broker is upstox else None,
            "broker": "Upstox" if broker is upstox else "FYERS",
            "connected": bool(g),
            "journalScope": digest("journal", g.key) if g else "demo",
            "suffix": auth["suffix"] if g else "",
            "policy": orders.policy() if g and broker is fyers else None,
            "armedUntil": g.armed_until.isoformat() if g and g.armed_until else None,
        }
    if not g:
        raise Refused("Connect your broker account.", 401)
    if path == "signals":
        if data:
            raise Refused("The index monitor accepts no trading or market inputs.")
        limit("signals", g.owner, 48)
        from .signals import monitor

        return monitor(g, auth)
    limit("api", g.owner, 160)
    if path == "instruments":
        scope = data.get("scope", "all")
        return {"items": broker.stocks(scope), "scope": scope}
    if path == "search":
        return {
            "results": broker.search(data.get("segment", "NSE_CM"), data.get("q", ""))
        }
    if path == "quote":
        return broker.quotes(auth, string(data, "symbols", 2800).split(","))
    if path == "history":
        return {
            "bars": broker.candles(
                auth, broker.lookup(data.get("symbol")), data.get("interval")
            )
        }
    if path == "depth":
        return broker.depth(auth, broker.lookup(data.get("symbol")))
    if path == "options":
        return broker.options(auth, data.get("symbol"), data.get("expiry", ""))
    if path in ("orders", "positions", "holdings"):
        if broker is upstox and auth.get("mode") == "analytics":
            return {
                "rows": [],
                "mine": [],
                "disabled": "Market data only — account APIs require a static IP in Upstox.",
            }
        own = (
            Order.objects.filter(
                owner=g.owner, sent__date=fyers.now().date(), state="submitted"
            ).values_list("broker_id", flat=True)
            if path == "orders"
            else []
        )
        return {"rows": broker.portfolio(auth, path), "mine": list(own)}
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
    except Exception as exc:
        safe_path = path if re.fullmatch(r"[a-z-]{1,32}", path) else "other"
        frames = traceback.extract_tb(exc.__traceback__)
        where = (
            f"{os.path.basename(frames[-1].filename)}:{frames[-1].lineno}"
            if frames
            else "-"
        )
        audit.error(
            "service_failure path=%s error=%s where=%s",
            safe_path,
            type(exc).__name__,
            where,
        )
        return JsonResponse(
            {
                "error": "Service unavailable. Check your broker directly before repeating any action."
            },
            status=503,
        )
