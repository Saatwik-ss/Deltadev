"""Single-process HTTP and WebSocket entry point for the terminal."""

import os

from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import OriginValidator
from channels.sessions import SessionMiddlewareStack
from django.conf import settings
from django.core.asgi import get_asgi_application
from django.urls import path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "desk.settings")
http_application = get_asgi_application()

from .stream import TerminalSocket

terminal = OriginValidator(
    SessionMiddlewareStack(URLRouter([path("ws/terminal", TerminalSocket.as_asgi())])),
    [settings.ORIGIN],
)


async def websocket(scope, receive, send):
    # WebSocket handshakes can retain original header casing. Channels expects
    # lowercase names when it extracts the Origin and session cookie.
    headers = [(key.lower(), value) for key, value in scope["headers"]]
    await terminal({**scope, "headers": headers}, receive, send)


application = ProtocolTypeRouter(
    {
        "http": http_application,
        "websocket": websocket,
    }
)
