import argparse
import asyncio
import json
import logging

from .server import Board


def main():
    ap = argparse.ArgumentParser(prog="odb_companion", description="OpenDartboard bar companion")
    ap.add_argument("-c", "--config", default="/etc/opendartboard-companion/config.json")
    ap.add_argument("--port", type=int, help="override http_port")
    ap.add_argument("--scorer", help="override scorer_url (ws://host:13520/scores)")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    try:
        with open(a.config, encoding="utf-8") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        logging.warning("config %s not found, using defaults (WLED disabled)", a.config)
        cfg = {}
    if a.port:
        cfg["http_port"] = a.port
    if a.scorer:
        cfg["scorer_url"] = a.scorer
    try:
        asyncio.run(Board(cfg).run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
