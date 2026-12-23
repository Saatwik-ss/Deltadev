"""Local, read-only OpenBB SDK adapter. The SDK reference is the command allowlist."""

import json
import re
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path
from threading import Lock

from . import sources
from .security import Refused

LOCK = Lock()
BLOCKED = {
    "url",
    "urls",
    "credentials",
    "headers",
    "path",
    "file",
    "api_key",
    "user_settings",
}


@lru_cache(maxsize=1)
def commands():
    spec = find_spec("openbb")
    if not spec:
        raise Refused(
            "Install requirements-research.txt and run openbb-build to enable the local explorer.",
            503,
        )
    path = Path(spec.origin).parent / "assets" / "reference.json"
    if not path.is_file():
        raise Refused(
            "Run openbb-build in the local research environment, then restart DeltaDesk.",
            503,
        )
    paths = json.loads(path.read_text(encoding="utf8")).get("paths", {})
    if not paths:
        raise Refused(
            "Build the installed extensions with openbb-build and restart DeltaDesk.",
            503,
        )
    allowed = {}
    for route, item in paths.items():
        if not re.fullmatch(r"(/[a-zA-Z][a-zA-Z_0-9]*)+", route):
            continue
        if route.endswith("_download") or route.split("/")[1] in {
            "system",
            "user",
            "coverage",
            "deltadesk",
        }:
            continue
        params = item.get("parameters", {})
        if any(
            p["name"] in BLOCKED and not p.get("optional")
            for p in params.get("standard", [])
        ):
            continue
        allowed[route] = item
    return {**allowed, **sources.routes()}


def describe(route):
    item = commands()[route]
    fields = {}
    for source, params in item["parameters"].items():
        fields[source] = [
            {
                k: p.get(k)
                for k in (
                    "name",
                    "type",
                    "default",
                    "optional",
                    "choices",
                    "description",
                )
            }
            for p in params
            if p["name"] not in BLOCKED
        ]
    return {"description": item.get("description", ""), "fields": fields}


def envelope(result):
    """Keep charts and results, never return the SDK's private or query metadata."""
    from pydantic_core import to_json

    if hasattr(result, "results"):
        response = json.loads(
            result.model_dump_json(include={"results", "warnings", "provider"})
        )
        if result.chart and result.chart.content:
            response["chart"] = result.chart.content
        return response
    if hasattr(result, "to_plotly_json"):
        return {"results": [], "chart": json.loads(result.to_json())}
    if hasattr(result, "body"):
        result = result.body.decode("utf-8")
        try:
            result = json.loads(result)
        except json.JSONDecodeError:
            pass
    if isinstance(result, dict) and "data" in result and "layout" in result:
        return {"results": [], "chart": result}
    return {"results": json.loads(to_json(result))}


def run(action, data):
    routes = commands()
    if action == "catalog":
        return {
            "routes": [
                {
                    "path": k,
                    "summary": v.get("description", "").split("\n")[0][:180],
                    "providers": [p for p in v["parameters"] if p != "standard"],
                }
                for k, v in sorted(routes.items())
            ]
        }
    route = data.get("route")
    if route not in routes:
        raise Refused("Unknown research command.")
    schema = describe(route)
    if action == "describe":
        return schema
    args = data.get("args", {})
    provider = data.get("provider") or "standard"
    fields = schema["fields"]
    if provider not in fields or not isinstance(args, dict):
        raise Refused("Unknown provider or invalid parameters.")
    allowed = {f["name"] for f in fields.get("standard", []) + fields[provider]}
    if set(args) - allowed or re.search(r"://|\\\\|\.\./", json.dumps(args)):
        raise Refused(
            "Only declared command arguments are allowed. URLs and paths are disabled."
        )
    if provider != "standard":
        args = {**args, "provider": provider}
    if route.startswith("/extra/"):
        return sources.query(route, args)
    # The SDK shares settings and a runner. Never mutate credentials or accept a dotted callable.
    try:
        with LOCK:
            from openbb import obb

            fn = obb
            for part in route[1:].split("/"):
                fn = getattr(fn, part)
            response = envelope(fn(**args))
    except Exception as exc:  # noqa: BLE001 - provider errors may include secrets
        # Provider exceptions can contain query URLs and credentials.
        if "credential" in str(exc).lower() or "api key" in str(exc).lower():
            raise Refused(
                "Provider credentials required. Configure the local OpenBB credentials store.",
                422,
            ) from None
        raise Refused(
            f"{route} failed ({type(exc).__name__}). Check fields, provider permissions and connectivity.",
            422,
        ) from None
    return response
