from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime

from .config import ConfigError, load_config
from .http import HttpClient
from .monitor import Monitor
from .notifiers import build_notifiers
from .rules import fmt_price
from .stats import pct_change, summary
from .storage import Store


def _ts(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def _build(cfg, notify: bool = True) -> Monitor:
    store = Store(cfg.settings.db_path)
    notifiers = build_notifiers(cfg.notify) if notify else []
    return Monitor(cfg, store, HttpClient(cfg.http), notifiers)


def cmd_stats(cfg, args) -> int:
    store = Store(cfg.settings.db_path)
    print(f"{'item':<20}{'points':>6}{'last':>16}{'mean':>16}{'σ':>12}{'min':>14}{'max':>14}{'Δ vs mean':>14}")
    for it in cfg.items:
        if args.item and it.id != args.item:
            continue
        prices = store.recent_prices(it.id, 5000)
        s = summary(prices)
        if not s["n"]:
            print(f"{it.id:<20}{0:>6}   no data")
            continue
        d = pct_change(prices[-1], s["mean"])
        print(f"{it.id:<20}{s['n']:>6}{fmt_price(prices[-1]):>16}{fmt_price(s['mean']):>16}"
              f"{format(s['stdev'], ',.2f').replace(',', ' '):>12}{fmt_price(s['min']):>14}{fmt_price(s['max']):>14}"
              f"{(f'{d:+.1f}%' if d is not None else '—'):>14}")
    return 0


def cmd_history(cfg, args) -> int:
    store = Store(cfg.settings.db_path)
    rows = store.history(args.item, args.limit)
    if not rows:
        print("no history")
        return 0
    for r in rows:
        print(f"{_ts(r['ts'])}  {fmt_price(r['price'], r['currency'] or ''):>20}  {r['title'] or ''}")
    return 0


def cmd_status(cfg, args) -> int:
    """Source health: share of successful polls, age of the last success, last error."""
    store = Store(cfg.settings.db_path)
    now = time.time()
    print(f"{'item':<18}{'status':<12}{'success':>10}  {'last success':<21}last error")
    for it in cfg.items:
        st = store.check_stats(it.id, args.window)
        if not st["n"]:
            print(f"{it.id:<18}{'no data':<12}")
            continue
        interval = it.interval_seconds or cfg.settings.interval_seconds
        if not st["latest_ok"]:
            flag = "FAIL"
        elif st["last_ok_ts"] and now - st["last_ok_ts"] > 3 * interval:
            flag = "STALE"
        else:
            flag = "OK"
        last_ok = _ts(st["last_ok_ts"]) if st["last_ok_ts"] else "—"
        err = f"{_ts(st['last_err_ts'])} {st['last_err']}" if st["last_err"] else ""
        print(f"{it.id:<18}{flag:<12}{st['ok']:>4}/{st['n']:<5}  {last_ok:<21}{err}")
    return 0


def cmd_alerts(cfg, args) -> int:
    store = Store(cfg.settings.db_path)
    for r in store.recent_alerts(args.limit):
        print(f"{_ts(r['ts'])}  [{r['kind']}] {r['message']}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="pricewatch", description="Price and anomaly monitor")
    p.add_argument("-c", "--config", default="config.toml", help="path to config.toml")
    p.add_argument("-v", "--verbose", action="store_true", help="verbose log (DEBUG)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="run continuously")
    o = sub.add_parser("once", help="one pass over all items")
    o.add_argument("--item", help="only this item (id)")
    o.add_argument("--no-notify", action="store_true", help="do not send notifications")
    s = sub.add_parser("stats", help="statistics over the stored history")
    s.add_argument("item", nargs="?")
    h = sub.add_parser("history", help="latest prices of an item")
    h.add_argument("item")
    h.add_argument("-n", "--limit", type=int, default=20)
    t = sub.add_parser("status", help="source health (successful/failed polls)")
    t.add_argument("-w", "--window", type=int, default=20, help="how many latest polls to consider")
    a = sub.add_parser("alerts", help="latest alerts sent")
    a.add_argument("-n", "--limit", type=int, default=20)
    args = p.parse_args(argv)

    try:
        cfg = load_config(args.config)
    except ConfigError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        return 2
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else getattr(logging, cfg.settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S")

    try:
        if args.cmd == "run":
            _build(cfg).run_forever()
        elif args.cmd == "once":
            _build(cfg, notify=not args.no_notify).run_once(args.item)
        elif args.cmd == "stats":
            return cmd_stats(cfg, args)
        elif args.cmd == "history":
            return cmd_history(cfg, args)
        elif args.cmd == "status":
            return cmd_status(cfg, args)
        elif args.cmd == "alerts":
            return cmd_alerts(cfg, args)
    except ConfigError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nstopped")
    return 0
