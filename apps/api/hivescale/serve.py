"""Everything in one process tree, for a host that offers only one web service (Render's free plan).

Applies migrations, keeps the MQTT worker running as a child process, and serves the API in the foreground.
With a separate worker service, run `hivescale migrate`, `hivescale-worker` and uvicorn on their own instead."""
import logging
import os
import subprocess
import sys
import threading
import time

import uvicorn

from .cli import migrate
from .config import get_settings

log = logging.getLogger("hivescale.serve")


def keep_worker(stop: threading.Event):
    """Restarts the worker when it stops. /readyz shows whether it is connected."""
    delay = 5
    while not stop.is_set():
        started = time.monotonic()
        child = subprocess.Popen([sys.executable, "-m", "hivescale_worker.main"])
        while child.poll() is None and not stop.wait(1):
            pass
        if stop.is_set():
            child.terminate()
            child.wait(15)
            return
        delay = 5 if time.monotonic() - started > 300 else min(delay * 2, 300)
        log.error("worker stopped with code %s, starting it again in %d s", child.returncode, delay)
        stop.wait(delay)


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    get_settings().require("api")
    migrate()
    stop = threading.Event()
    threading.Thread(target=keep_worker, args=(stop,), daemon=True).start()
    try:
        uvicorn.run("hivescale.main:create_app", factory=True, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)),
                    proxy_headers=False, access_log=False)  # forwarded addresses can be forged, so sign-in limits count per address only
    finally:
        stop.set()
        time.sleep(2)


if __name__ == "__main__":
    main()
