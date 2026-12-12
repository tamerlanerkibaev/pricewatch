"""Offer filters: keywords, regex, price bounds, deduplication."""
from __future__ import annotations

import re
from typing import Optional

from .models import Item, Offer


def _norm(s: str) -> str:
    # casefold + collapse whitespace; also treats Cyrillic "ё" as "е" so Russian titles match reliably
    return re.sub(r"\s+", " ", (s or "").casefold().replace("ё", "е")).strip()


def check_offer(item: Item, offer: Offer) -> Optional[str]:
    """None if the offer is acceptable, otherwise the reason it was dropped."""
    if offer.price is None or offer.price <= 0:
        return "invalid price"
    if item.min_price is not None and offer.price < item.min_price:
        return f"price {offer.price:g} is below min_price"
    if item.max_price is not None and offer.price > item.max_price:
        return f"price {offer.price:g} is above max_price"
    title = _norm(offer.title)
    for kw in item.include_keywords:
        if _norm(kw) not in title:
            return f"missing required keyword '{kw}'"
    for kw in item.exclude_keywords:
        if _norm(kw) in title:
            return f"excluded keyword '{kw}'"
    for rx in item.exclude_regex:
        if re.search(rx, offer.title or "", re.IGNORECASE):
            return f"matched exclude_regex {rx!r}"
    return None


def dedupe(offers: list[Offer]) -> list[Offer]:
    """Duplicates (same key, or same title + seller) collapse into the cheapest one."""
    best: dict[str, Offer] = {}
    for o in offers:
        k = o.key or f"{_norm(o.title)}|{_norm(o.seller)}"
        if k not in best or o.price < best[k].price:
            best[k] = o
    return list(best.values())


def apply_filters(item: Item, offers: list[Offer]) -> tuple[list[Offer], list[tuple[Offer, str]]]:
    kept: list[Offer] = []
    dropped: list[tuple[Offer, str]] = []
    for o in offers:
        why = check_offer(item, o)
        if why:
            dropped.append((o, why))
        else:
            kept.append(o)
    return dedupe(kept), dropped
