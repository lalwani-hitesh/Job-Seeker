"""Command line: `python -m jobbroker serve|replay ...`"""
import argparse
import json
import logging
import sys
import time

from .api import make_server
from .broker import Broker
from .config import config_from_env
from .store import Store


class JsonFormatter(logging.Formatter):
    def format(self, record):
        out = {"time": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)),
               "level": record.levelname, "logger": record.name, "msg": record.getMessage()}
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out)


def setup_logging(json_logs):
    handler = logging.StreamHandler(sys.stderr)
    if json_logs:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])


def serve(args):
    import os
    setup_logging(os.environ.get("LOG_FORMAT", "text") == "json")
    cfg = config_from_env()
    if args.db:
        cfg.db_path = args.db
    store = Store(cfg.db_path) if cfg.db_path else None
    broker = Broker(cfg, store)
    server = make_server(broker, args.host, args.port)
    logging.getLogger("jobbroker").info(
        "listening on %s:%d (db=%s, policy=%s)", args.host, args.port,
        cfg.db_path or "memory", cfg.policy)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if store:
            store.close()


def main():
    parser = argparse.ArgumentParser(prog="jobbroker")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("serve", help="run the HTTP API")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--db", help="SQLite file (default: $BROKER_DB, or in-memory)")
    sub.add_parser("replay", help="replay a trace (see: python -m jobbroker.replay -h)")
    args, rest = parser.parse_known_args()
    if args.command == "serve":
        serve(args)
    else:
        from .replay import main as replay_main
        replay_main(rest)


if __name__ == "__main__":
    main()
