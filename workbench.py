"""Launch local research tools from the current Python environment."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BIN = Path(sys.executable).parent
TOOLS = (
    "terminal",
    "api",
    "mcp",
    "cli",
    "lab",
    "desktop",
    "examples",
    "news",
    "beam",
    "replay",
)


def build_command(tool, extra, checkout):
    cwd = ROOT
    python = sys.executable
    if tool == "terminal":
        port = int(os.environ.get("DESK_DEV_PORT", "8896"))
        return [
            python,
            "-m",
            "uvicorn",
            "desk.asgi:application",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--ws",
            "websockets-sansio",
            "--ws-max-size",
            "4096",
            "--lifespan",
            "off",
            "--no-access-log",
            "--no-proxy-headers",
        ], cwd
    if tool in {"cli", "api", "mcp"}:
        name = {"api": "openbb-api", "mcp": "openbb-mcp", "cli": "openbb"}[tool]
        binary = shutil.which(name, path=str(BIN))
        if not binary:
            raise SystemExit(
                "Install requirements-research.txt in this Python environment first."
            )
        return [binary, *extra], cwd
    if tool == "lab":
        return [python, "-m", "jupyterlab", "--no-browser", *extra], cwd
    if tool == "desktop":
        cwd = checkout / "desktop"
        if (
            not (cwd / "src-tauri").is_dir()
            or not shutil.which("cargo")
            or not shutil.which("npm")
        ):
            raise SystemExit(
                "Desktop needs the OpenBB source, Rust, Node and OpenSSL. See the desktop README."
            )
        return [shutil.which("npm"), "run", "tauri", "dev"], cwd
    if tool == "replay":
        return [python, "examples/replay.py", *extra], cwd
    cwd = checkout / "examples"
    if not cwd.is_dir():
        raise SystemExit("Set OPENBB_SOURCE to the root of an OpenBB checkout.")
    if tool == "news":
        return [python, "-m", "streamlit", "run", "streamlit/news.py", *extra], cwd
    if tool == "beam":
        return [
            python,
            "-m",
            "unittest",
            "tests/test_obb_pipeline.py",
        ], cwd / "openbb-apachebeam"
    return [python, "-m", "jupyterlab", "--no-browser", *extra], cwd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tool", choices=TOOLS)
    parser.add_argument("args", nargs=argparse.REMAINDER)
    opts = parser.parse_args()
    source = Path(
        os.getenv("OPENBB_SOURCE", Path.home() / "Downloads" / "OpenBB-develop")
    )
    command, cwd = build_command(opts.tool, opts.args, source)
    env = os.environ.copy()
    if opts.tool == "terminal":
        env.update(DESK_DEV="1", DESK_DEV_PORT=env.get("DESK_DEV_PORT", "8896"))
    else:
        # A child analytics service never needs the terminal's broker or database credentials.
        for name in list(env):
            if name.startswith(("FYERS_", "UPSTOX_")) or name in {
                "DATABASE_URL",
                "BROKER_ENCRYPTION_KEY",
                "DJANGO_SECRET_KEY",
                "OWNER_TOTP_SECRET",
            }:
                env.pop(name)
    return subprocess.run(command, cwd=cwd, env=env, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
