"""Reproducible demo run against a LOCAL mock server (synthetic data, no internet).

    python demo/run_demo.py            # prints a Markdown report
    python demo/run_demo.py > docs/DEMO.md
"""
import argparse
import json
import logging
import os
import random
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pricewatch import cli
from pricewatch.config import parse_config
from pricewatch.http import HttpClient
from pricewatch.monitor import Monitor
from pricewatch.notifiers import ConsoleNotifier
from pricewatch.storage import Store

CYCLES = 12
BTC = [64000, 64200, 63900, 64100, 64300, 64000, 64150, 64050, 63950, 64100, 56500, 56400]
LAPTOP_L1 = [900, 905, 898, 902, 900, 899, 903, 901, 690, 690, 695, 690]
FLAKY_FAIL = {3, 4, 5, 6}        # 0-based indexes -> cycles 4-7, where the source is "down" (HTTP 500)


def make_server():
    hits = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            i = hits[self.path] = hits.get(self.path, -1) + 1
            status, body = 200, ""
            if self.path == "/btc":
                body = json.dumps({"symbol": "BTCUSDT", "price": f"{BTC[i]:.2f}"})
            elif self.path == "/laptop":
                l1 = LAPTOP_L1[i]
                body = json.dumps({"data": {"items": [
                    {"title": "Lenovo IdeaPad 5 16GB", "price": l1, "old": 900, "shop": "ShopA", "sku": "L1"},
                    {"title": "Lenovo IdeaPad 5 16GB", "price": l1 + 40, "old": 900, "shop": "ShopA", "sku": "L1"},
                    {"title": "Case for Lenovo IdeaPad 5", "price": 15, "shop": "ShopB", "sku": "C1"},
                    {"title": "Lenovo IdeaPad 5 16GB (used)", "price": 400, "shop": "ShopC", "sku": "U1"},
                    {"title": "Lenovo IdeaPad 5 16GB Refurbished", "price": 520, "shop": "ShopD", "sku": "R1"},
                ]}})
            elif self.path == "/flaky":
                status, body = (500, "oops") if i in FLAKY_FAIL else (200, json.dumps({"p": 100.0 + i % 3}))
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def main():
    srv, base = make_server()
    tmp = tempfile.mkdtemp()
    cfg = parse_config({
        "settings": {"db_path": os.path.join(tmp, "demo.db"), "fail_alert_after": 3, "interval_seconds": 600},
        "http": {"min_delay": 0, "max_delay": 0, "max_retries": 0, "timeout": 3},
        "anomaly": {"min_points": 6, "z_threshold": 3.0, "jump_pct": 10},
        "items": [
            {"id": "btc", "name": "BTC (demo)", "source": "binance", "symbol": "BTCUSDT",
             "target_price": 58000},
            {"id": "laptop", "name": "Lenovo IdeaPad 5 16GB", "source": "json", "url": base + "/laptop",
             "list_path": "data.items", "title_key": "title", "price_key": "price", "old_price_key": "old",
             "seller_key": "shop", "id_key": "sku", "currency": "USD", "target_discount_pct": 20,
             "include_keywords": ["ideapad 5"], "exclude_keywords": ["case", "used"],
             "exclude_regex": ["refurb"], "min_price": 300},
            {"id": "flaky", "name": "Flaky source", "source": "json", "url": base + "/flaky",
             "price_path": "p", "currency": "USD"},
        ],
    })
    # the binance adapter calls {base_url}/api/v3/ticker/price; point it at the mock
    cfg.items[0].params["base_url"] = base
    srv_paths_fix(srv)

    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)-7s %(message)s",
                        datefmt="%H:%M:%S")
    store = Store(cfg.settings.db_path)
    t0 = time.time() - CYCLES * 600
    state = {"cycle": 0}
    ticks = iter(range(10 ** 6))
    clock = lambda: t0 + state["cycle"] * 600 + next(ticks) * 0.001    # one cycle = 10 minutes of "time"

    class Ordered(random.Random):                  # keep config order so the log is easier to read
        def shuffle(self, x, *a):
            pass
    mon = Monitor(cfg, store, HttpClient(cfg.http), [ConsoleNotifier()], clock=clock, sleep=lambda s: None,
                  rng=Ordered(7))

    cfg_path = os.path.join(tmp, "cfg.toml")
    ns = argparse.Namespace

    def section(title):
        print(f"\n### {title}\n```")

    print("# pricewatch demo run\n")
    print("> **Synthetic data**: a local mock server returns predefined prices and failures in order to "
          "reproducibly demonstrate the rules, filters and error handling. These are not real market prices.\n")
    print(f"Scenario: {CYCLES} polling cycles over 3 items; on cycle 11 BTC drops by 12%, "
          "the laptop gets 23% cheaper, and the `flaky` source returns HTTP 500 on cycles 4-7.\n")
    section("Run log (`once` x 12)")
    for c in range(CYCLES):
        state["cycle"] = c
        print(f"--- cycle {c + 1} ---")
        mon.run_once()
    print("```")
    section("`stats`: history and statistics")
    cli.cmd_stats(cfg, ns(item=None))
    print("```")
    section("`status`: source health")
    cli.cmd_status(cfg, ns(window=20))
    print("```")
    section("`history laptop -n 4`: what was actually stored after filtering")
    cli.cmd_history(cfg, ns(item="laptop", limit=4))
    print("```")
    section("`alerts`: alerts sent")
    cli.cmd_alerts(cfg, ns(limit=20))
    print("```")


def srv_paths_fix(srv):
    """the binance adapter requests /api/v3/ticker/price?...; in the mock that is also the /btc path."""
    orig = srv.RequestHandlerClass.do_GET

    def patched(self):
        if self.path.startswith("/api/v3/ticker/price"):
            self.path = "/btc"
        orig(self)
    srv.RequestHandlerClass.do_GET = patched


if __name__ == "__main__":
    main()
