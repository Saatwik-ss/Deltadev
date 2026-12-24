"""One FYERS market socket in its own interpreter. No Django or order SDK."""

import json
import logging
import math
import os
import sys
import threading


def main():
    # Only sanitized ticks go to the parent, never SDK logging or connect errors.
    wire = sys.stdout
    sys.stdout = sys.stderr
    logging.disable(logging.CRITICAL)

    from fyers_apiv3.FyersWebsocket.data_ws import FyersDataSocket

    config = json.loads(sys.stdin.readline())
    symbols = set(config["symbols"])
    stopped = threading.Event()
    ready = threading.Event()
    changed = threading.Event()
    desired = symbols

    def emit(message):
        if not isinstance(message, dict) or message.get("symbol") not in symbols:
            return
        try:
            stamp = int(message["exch_feed_time"])
            price = float(message["ltp"])
        except (TypeError, KeyError, ValueError, OverflowError):
            return
        if stamp > 0 and math.isfinite(price) and price > 0:
            print(json.dumps([message["symbol"], stamp, price]), file=wire, flush=True)

    def connected():
        socket.subscribe(symbols=sorted(symbols), data_type="SymbolUpdate")
        ready.set()

    def stop(*_):
        stopped.set()

    socket = FyersDataSocket(
        access_token=config["access"],
        litemode=False,
        write_to_file=False,
        log_path=os.getcwd(),
        reconnect=False,
        on_connect=connected,
        on_message=emit,
        on_error=stop,
        on_close=stop,
    )

    # Read changes separately so SDK symbol resolution cannot hide a parent exit.
    def watch_parent():
        nonlocal desired
        try:
            for line in sys.stdin:
                desired = set(json.loads(line))
                changed.set()
        finally:
            os._exit(0)

    def update():
        nonlocal symbols
        ready.wait()
        while not stopped.is_set():
            changed.wait()
            changed.clear()
            requested = desired
            remove, add = symbols - requested, requested - symbols
            symbols = requested
            if remove:
                socket.unsubscribe(symbols=sorted(remove), data_type="SymbolUpdate")
            if add:
                socket.subscribe(symbols=sorted(add), data_type="SymbolUpdate")

    threading.Thread(target=watch_parent, daemon=True).start()
    threading.Thread(target=update, daemon=True).start()
    socket.connect()
    stopped.wait()
    os._exit(0)


if __name__ == "__main__":
    main()
