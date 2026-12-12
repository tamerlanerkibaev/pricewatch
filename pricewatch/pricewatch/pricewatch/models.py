from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class Offer:
    """A single offer found on a marketplace."""
    title: str
    price: float
    currency: str = ""
    url: str = ""
    old_price: Optional[float] = None   # "crossed-out" price, if the marketplace exposes it
    seller: str = ""
    key: str = ""                       # stable id (SKU), used for deduplication


@dataclass
class Item:
    """A tracked item from the configuration."""
    id: str
    source: str
    name: str = ""
    currency: str = ""
    interval_seconds: Optional[float] = None

    # --- alert conditions ---
    target_price: Optional[float] = None
    target_direction: str = "below"          # below: price <= target; above: price >= target
    target_discount_pct: Optional[float] = None
    reference_price: Optional[float] = None  # base for discount (else old_price / historical mean)
    watch_spikes: bool = True                # sharp jumps and statistical anomalies

    # --- filters ---
    include_keywords: list[str] = field(default_factory=list)  # ALL must be present
    exclude_keywords: list[str] = field(default_factory=list)  # ANY is enough to drop
    exclude_regex: list[str] = field(default_factory=list)
    min_price: Optional[float] = None        # drop obviously bogus prices
    max_price: Optional[float] = None

    # everything else is source-specific parameters (url, symbol, price_regex ...)
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return self.name or self.id


@dataclass
class Alert:
    kind: str       # target | discount | spike_up | spike_down | anomaly_high | anomaly_low | source_down
    price: float
    message: str
