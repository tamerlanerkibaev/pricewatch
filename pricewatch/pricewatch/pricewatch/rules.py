"""Alert rules: price target, discount, sharp jump, statistical anomaly."""
from __future__ import annotations

import statistics
from typing import Optional, Sequence

from .config import AlertSettings, AnomalySettings
from .models import Alert, Item, Offer
from .stats import zscore


def fmt_price(x: Optional[float], cur: str = "") -> str:
    if x is None:
        return "—"
    s = f"{x:.8f}".rstrip("0").rstrip(".") if abs(x) < 1 else f"{x:,.2f}".replace(",", " ")
    return f"{s} {cur}".strip()


def evaluate(item: Item, offer: Offer, history: Sequence[float], an: AnomalySettings) -> list[Alert]:
    """history: previous prices (oldest → newest), WITHOUT the current one."""
    price = offer.price
    cur = offer.currency or item.currency
    P = lambda v: fmt_price(v, cur)
    out: list[Alert] = []

    prev = history[-1] if history else None
    enough = len(history) >= an.min_points
    mean = statistics.fmean(history) if history else None
    z = zscore(price, history) if enough else None

    # 1. price target
    if item.target_price is not None:
        below = item.target_direction == "below"
        tp = item.target_price
        if (price <= tp) if below else (price >= tp):
            out.append(Alert("target", price,
                             f"🎯 {item.label}: {P(price)} — target reached ({'≤' if below else '≥'} {P(tp)})"))

    # 2. discount
    if item.target_discount_pct and item.target_direction == "below":
        ref, ref_name = None, ""
        if item.reference_price:
            ref, ref_name = item.reference_price, "the base price"
        elif offer.old_price:
            ref, ref_name = offer.old_price, "the old price"
        elif enough:
            ref, ref_name = mean, "the average price"
        if ref and ref > 0:
            disc = (ref - price) / ref * 100
            if disc >= item.target_discount_pct:
                out.append(Alert("discount", price,
                                 f"🏷 {item.label}: {disc:.1f}% off {ref_name} ({P(ref)}), now {P(price)}"))

    # 3. sharp jump vs. the previous price (+ 4. anomaly, when there is no jump)
    if item.watch_spikes:
        spike: Optional[Alert] = None
        if prev:
            ch = (price - prev) / prev * 100
            if abs(ch) >= an.jump_pct:
                up = ch > 0
                extra = f", z={z:+.1f}" if z is not None else ""
                spike = Alert("spike_up" if up else "spike_down", price,
                              f"{'📈' if up else '📉'} {item.label}: sharp {'rise' if up else 'drop'} "
                              f"{ch:+.1f}% — was {P(prev)}, now {P(price)}{extra}")
        if spike:
            out.append(spike)
        elif z is not None and mean and abs(z) >= an.z_threshold:
            dev = (price - mean) / mean * 100
            if abs(dev) >= an.min_dev_pct:
                out.append(Alert("anomaly_high" if z > 0 else "anomaly_low", price,
                                 f"⚠️ {item.label}: anomaly — {P(price)}, mean {P(mean)} "
                                 f"({dev:+.1f}%), z={z:+.1f}"))
    return out


_IMPROVABLE = {"target", "discount"}

# A spike and an anomaly in the same direction are one event for the user: after a "sharp drop"
# there is no point in sending an "anomaly (low)" a cycle later just because the mean has not caught up.
_COOLDOWN_GROUPS = (("spike_down", "anomaly_low"), ("spike_up", "anomaly_high"))


def cooldown_kinds(kind: str) -> tuple:
    for g in _COOLDOWN_GROUPS:
        if kind in g:
            return g
    return (kind,)


def should_send(alert: Alert, last, now: float, cfg: AlertSettings, direction: str = "below") -> bool:
    """Anti-spam: cooldown per (item, kind). Inside the cooldown, target/discount alerts repeat
    only if the price became noticeably better than the last one sent."""
    if last is None or now - last["ts"] >= cfg.cooldown_minutes * 60:
        return True
    if alert.kind in _IMPROVABLE and last["price"]:
        k = cfg.rearm_pct / 100
        if direction == "below":
            return alert.price <= last["price"] * (1 - k)
        return alert.price >= last["price"] * (1 + k)
    return False
