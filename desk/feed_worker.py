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
    symbols = config["symbols"]
    stopped = threading.Event()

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
        socket.subscribe(symbols=symbols, data_type="SymbolUpdate")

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

    # EOF or a stop byte ends the feed even if the web process goes away.
    def watch_parent():
        sys.stdin.read(1)
        os._exit(0)

    threading.Thread(target=watch_parent, daemon=True).start()
    socket.connect()
    stopped.wait()
    os._exit(0)


if __name__ == "__main__":
    main()
