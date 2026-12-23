"""Read-only research requests, isolated from the broker API and order review limits."""

import json

from django.conf import settings
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_GET, require_POST

from .security import Refused, audit, limit

MAX_BODY = 2 * 1024 * 1024


@require_GET
@xframe_options_sameorigin
def chart_frame(request):
    return render(request, "chart_frame.html")


@require_GET
def plotly_js(request):
    try:
        from pathlib import Path

        import plotly

        path = Path(plotly.__file__).parent / "package_data" / "plotly.min.js"
        return FileResponse(path.open("rb"), content_type="application/javascript")
    except (ImportError, FileNotFoundError):
        raise Http404 from None


@require_POST
def dispatch(request, action):
    try:
        if action not in {
            "backtest",
            "portfolio",
            "options",
            "catalog",
            "describe",
            "query",
        }:
            raise Refused("Unknown research request.", 404)
        limit(
            "research",
            request.session.session_key or request.META.get("REMOTE_ADDR"),
            45,
        )
        # Only research accepts large price panels. Keep the default broker body cap.
        body = request.read(MAX_BODY + 1)
        if len(body) > MAX_BODY:
            raise Refused("Reduce the dataset to 2 MiB or less.", 413)
        payload = json.loads(body or b"{}")
        if not isinstance(payload, dict):
            raise Refused("Use a JSON object.")
        if action in {"catalog", "describe", "query"}:
            if not settings.DEV or request.META.get("REMOTE_ADDR") not in (
                "127.0.0.1",
                "::1",
            ):
                raise Refused(
                    "OpenBB is available in the local research environment only.", 403
                )
            from . import explorer

            data = explorer.run(action, payload)
        else:
            from . import research, volatility

            fn = {
                "backtest": research.backtest,
                "portfolio": research.portfolio,
                "options": volatility.analyze,
            }
            data = fn[action](payload)
        return JsonResponse(data, json_dumps_params={"allow_nan": False})
    except Refused as e:
        return JsonResponse({"error": e.message}, status=e.status)
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        ArithmeticError,
        RecursionError,
    ) as e:
        msg = (
            str(e)
            if isinstance(e, ValueError) and len(str(e)) < 150
            else "Check fields, dates and numeric ranges."
        )
        return JsonResponse({"error": msg}, status=400)
    except ImportError:
        return JsonResponse(
            {
                "error": "Missing research dependencies. Check the local environment setup in README."
            },
            status=503,
        )
    except Exception:  # noqa: BLE001 - hide internal details at the HTTP boundary
        audit.error("research_failure")
        return JsonResponse(
            {
                "error": "Research request failed. Check the data and provider configuration."
            },
            status=503,
        )
