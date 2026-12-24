import base64
import hashlib
import json
import logging
import secrets
import time
from datetime import timedelta

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import Counter

audit = logging.getLogger("desk.audit")
audit.setLevel(logging.INFO)
audit.addHandler(logging.StreamHandler())


class Refused(Exception):
    def __init__(self, message, status=400):
        self.message = message
        self.status = status


def sealed(data, context):
    nonce = secrets.token_bytes(12)
    key = hashlib.sha256(settings.VAULT_KEY.encode()).digest()
    raw = AESGCM(key).encrypt(nonce, json.dumps(data).encode(), context.encode())
    return base64.urlsafe_b64encode(nonce + raw).decode()


def unseal(value, context):
    raw = base64.urlsafe_b64decode(value)
    key = hashlib.sha256(settings.VAULT_KEY.encode()).digest()
    return json.loads(AESGCM(key).decrypt(raw[:12], raw[12:], context.encode()))


def digest(scope, value):
    return salted_hmac(
        scope, value, secret=settings.VAULT_KEY, algorithm="sha256"
    ).hexdigest()


def limit(scope, identity, n, window=60):
    slot = int(time.time()) // window
    key = digest(scope, str(identity) + ":" + str(slot))
    with transaction.atomic():
        row, _ = Counter.objects.select_for_update().get_or_create(
            key=key,
            defaults={"expires": timezone.now() + timedelta(seconds=window * 2)},
        )
        if row.count >= n:
            raise Refused("Too many requests. Try again later.", 429)
        row.count += 1
        row.save(update_fields=["count"])


def denied(request, reason=""):
    return JsonResponse({"error": "Refresh the page and try again."}, status=403)


class Boundary:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            request.path not in ("/healthz", "/readyz")
            and not settings.DEV
            and request.get_host() != settings.DOMAIN
        ):
            return denied(request)
        if request.method == "POST" and (
            request.headers.get("Origin") != settings.ORIGIN
            or request.content_type != "application/json"
        ):
            return denied(request)
        if (
            request.path.startswith("/api/")
            and request.method == "GET"
            and request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
        ):
            return denied(request)
        response = self.get_response(request)
        if response.status_code >= 500:
            audit.error("request_failure")
        response["Cache-Control"] = "private, no-store"
        if request.path == "/charts/frame" and response.status_code == 200:
            # Plotly injects its own styles. This document only contains the plot renderer.
            response["Content-Security-Policy"] = (
                "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src data: blob:; base-uri 'none'; frame-ancestors 'self'; form-action 'none'"
            )
        else:
            response["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; connect-src 'self'"
            )
        response["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=(), payment=()"
        )
        return response
