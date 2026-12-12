from __future__ import annotations

import logging
import random
import time
from typing import Callable, Optional

from .config import Config
from .filters import apply_filters
from .http import FetchError, HttpClient
from .models import Alert, Item, Offer
from .rules import cooldown_kinds, evaluate, should_send
from .sources import SourceError, fetch_offers
from .storage import Store

log = logging.getLogger("pricewatch")


def pick_best(item: Item, offers: list[Offer]) -> Offer:
    """When watching for a drop take the cheapest offer; when watching for a rise take the most expensive one."""
    if item.target_direction == "above":
        return max(offers, key=lambda o: o.price)
    return min(offers, key=lambda o: o.price)


class Monitor:
    def __init__(self, cfg: Config, store: Store, http: HttpClient, notifiers: list,
                 clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep,
                 rng: Optional[random.Random] = None):
        self.cfg = cfg
        self.store = store
        self.http = http
        self.notifiers = notifiers
        self.clock = clock
        self.sleep = sleep
        self.rng = rng or random.Random()
        self.next_due: dict[str, float] = {}
        self._fails: dict[str, int] = {}
        self._fail_alerted: set[str] = set()
        self._last_purge = 0.0

    # ---------------------------------------------------------- single item
    def check_item(self, item: Item) -> list[Alert]:
        """Poll the marketplace, filter, store the price, send alerts.
        Returns the alerts actually sent. Network errors are propagated."""
        offers = fetch_offers(item, self.http)
        kept, dropped = apply_filters(item, offers)
        for o, why in dropped:
            log.debug("%s: dropped '%s' %.2f (%s)", item.id, o.title, o.price, why)
        if not kept:
            log.info("%s: all %d offers were filtered out", item.id, len(offers))
            return []

        best = pick_best(item, kept)
        history = self.store.recent_prices(item.id, self.cfg.anomaly.window)
        candidates = evaluate(item, best, history, self.cfg.anomaly)

        now = self.clock()
        self.store.add_price(item.id, now, best.price, best.currency or item.currency, best.title, best.url)
        log.info("%s: %.8g %s (offers: %d, after filters: %d)",
                 item.id, best.price, best.currency, len(offers), len(kept))

        sent: list[Alert] = []
        for alert in candidates:
            last = self.store.last_alert(item.id, cooldown_kinds(alert.kind))
            if not should_send(alert, last, now, self.cfg.alerts, item.target_direction):
                log.debug("%s: %s suppressed (cooldown)", item.id, alert.kind)
                continue
            self.store.add_alert(item.id, now, alert.kind, alert.price, alert.message)
            self._notify(item, best, alert)
            sent.append(alert)
        return sent

    def _notify(self, item: Item, offer: Optional[Offer], alert: Alert) -> None:
        for n in self.notifiers:
            try:
                n.send(item, alert, offer)
            except Exception as e:  # a notifier must never bring monitoring down
                log.error("%s: failed to send via %s: %s", item.id, type(n).__name__, e)

    # ---------------------------------------------------------- loop
    def _run_item(self, item: Item) -> None:
        try:
            self.check_item(item)
        except (FetchError, SourceError) as e:
            self.store.add_check(item.id, self.clock(), False, str(e)[:300])
            n = self._fails[item.id] = self._fails.get(item.id, 0) + 1
            log.warning("%s: error (%d in a row): %s", item.id, n, e)
            if n >= self.cfg.settings.fail_alert_after and item.id not in self._fail_alerted:
                self._fail_alerted.add(item.id)
                self._notify(item, None, Alert(
                    "source_down", 0.0,
                    f"🛑 {item.label}: source unavailable (consecutive failed checks: {n}) — {e}"))
        except Exception as e:
            self.store.add_check(item.id, self.clock(), False, f"{type(e).__name__}: {e}"[:300])
            log.exception("%s: unexpected error", item.id)
        else:
            self.store.add_check(item.id, self.clock(), True)
            self._fails[item.id] = 0
            self._fail_alerted.discard(item.id)

    def run_once(self, only: Optional[str] = None) -> None:
        items = [i for i in self.cfg.items if only in (None, i.id)]
        self.rng.shuffle(items)
        for item in items:
            self._run_item(item)

    def _interval(self, item: Item) -> float:
        base = item.interval_seconds or self.cfg.settings.interval_seconds
        j = self.cfg.settings.cycle_jitter_pct / 100
        return base * self.rng.uniform(1 - j, 1 + j)

    def run_forever(self) -> None:
        log.info("monitoring started: %d items", len(self.cfg.items))
        while True:
            now = self.clock()
            if now - self._last_purge > 86400:
                removed = self.store.purge(self.cfg.settings.retention_days, now)
                self._last_purge = now
                if removed:
                    log.info("history cleanup: removed %d records", removed)
            due = [i for i in self.cfg.items if self.next_due.get(i.id, 0.0) <= now]
            self.rng.shuffle(due)
            for item in due:
                self._run_item(item)
                self.next_due[item.id] = self.clock() + self._interval(item)
            wait = min(self.next_due.values()) - self.clock()
            self.sleep(max(0.5, min(wait, 30.0)))
