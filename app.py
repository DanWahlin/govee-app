#!/usr/bin/env python3
"""Govee Light Shows: group Govee lights, run a scene playlist on a lead light,
and match colors on the follower lights. Control it all from a web page.

Usage:
  python3 app.py                  open http://127.0.0.1:8787
  python3 app.py --port 9000
  python3 app.py --host 0.0.0.0   allow phones on your network (no login; home network only)
"""
import argparse
import logging
import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import backup
from account import Account
from config import CONFIG_PATH
from govee import Govee, load_key
from groups import Hub
from server import make_handler

log = logging.getLogger("shows")


class Server(ThreadingHTTPServer):
    # On Windows, address reuse lets a second copy of the app use the same port.
    allow_reuse_address = os.name != "nt"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    api = Govee(load_key())
    hub = Hub(args.config, api, Account())
    stopped = threading.Event()
    if args.config.resolve() == CONFIG_PATH.resolve():
        # Another playlist file can share the captures folder, so its videos must not be cleaned up.
        threading.Thread(target=backup.run, args=(hub, stopped), daemon=True, name="backup").start()
    try:
        with Server((args.host, args.port), make_handler(hub)) as server:
            log.info("Govee Light Shows running at http://127.0.0.1:%s", server.server_port)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stopped.set()
        hub.close()


if __name__ == "__main__":
    main()
