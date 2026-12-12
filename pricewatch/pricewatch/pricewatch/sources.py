"""Marketplace adapters. Each one returns a list of Offer.

A custom source is added with a decorator:

    @source("myshop")
    def fetch_myshop(item, http):
        data = json.loads(http.get(item.params["url"]))
        return [Offer(title=data["name"], price=float(data["price"]))]
"""
from __future__ import annotations

import html as htmllib
import json
import re
from typing import Any, Callable, Optional
from urllib.parse import quote, urljoin

SOURCES: dict[str, Callable] = {}


class SourceError(Exception):
    pass


def source(name: str):
    def deco(fn):
        SOURCES[name] = fn
        return fn
    return deco


# ---------------------------------------------------------------- helpers
def parse_price(value: Any, decimal: Optional[str] = None) -> float:
    """'1 299,90 ₽' / '$1,299.99' / '1.299,99 €' / 0.00001234 → float.

    decimal: '.' or ',' is an explicit decimal separator (otherwise a heuristic is used;
    '1,299' and '1.299' with exactly three digits after the separator are treated as thousands).
    """
    if isinstance(value, bool):
        raise ValueError("a price cannot be a bool")
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"\d[\d\s\u00a0\u202f.,']*", str(value))
    if not m:
        raise ValueError(f"no number found in: {value!r}")
    num = re.sub(r"[\s\u00a0\u202f']", "", m.group(0)).rstrip(".,")
    return float(_normalize_number(num, decimal))


def _normalize_number(num: str, decimal: Optional[str]) -> str:
    if decimal == ".":
        return num.replace(",", "")
    if decimal == ",":
        return num.replace(".", "").replace(",", ".")
    has_c, has_d = "," in num, "." in num
    if has_c and has_d:
        if num.rfind(",") > num.rfind("."):
            return num.replace(".", "").replace(",", ".")
        return num.replace(",", "")
    sep = "," if has_c else "." if has_d else None
    if sep is None:
        return num
    parts = num.split(sep)
    if len(parts) > 2:
        return "".join(parts)
    head, tail = parts
    if len(tail) == 3 and head not in ("", "0") and len(head) <= 3:
        return head + tail
    return f"{head}.{tail}"


def dig(obj: Any, path: str) -> Any:
    """dig(data, 'a.b.0.c'): access nested JSON by a dotted path."""
    cur = obj
    for part in str(path).split("."):
        if isinstance(cur, list):
            cur = cur[int(part)]
        elif isinstance(cur, dict):
            cur = cur[part]
        else:
            raise KeyError(path)
    return cur


def _req(item, key: str):
    if key not in item.params:
        raise SourceError(f"{item.id}: source='{item.source}' requires the parameter '{key}'")
    return item.params[key]


def _strip_tags(s: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def _optional_price(value: Any, decimal) -> Optional[float]:
    if value in (None, "", 0):
        return None
    try:
        return parse_price(value, decimal)
    except ValueError:
        return None


def fetch_offers(item, http) -> list:
    fn = SOURCES.get(item.source)
    if fn is None:
        raise SourceError(f"unknown source '{item.source}'")
    try:
        offers = fn(item, http)
    except SourceError:
        raise
    except (KeyError, IndexError, TypeError, ValueError) as e:
        raise SourceError(f"{item.id}: failed to parse the response ({type(e).__name__}: {e})") from None
    if not offers:
        raise SourceError(f"{item.id}: no price found in the response")
    for o in offers:
        if not o.currency:
            o.currency = item.currency
    return offers


# ---------------------------------------------------------------- crypto exchanges / APIs
@source("binance")
def fetch_binance(item, http):
    from .models import Offer
    symbol = str(_req(item, "symbol")).upper()
    base = item.params.get("base_url", "https://api.binance.com")
    data = json.loads(http.get(f"{base}/api/v3/ticker/price?symbol={quote(symbol)}"))
    cur = item.currency or ("USDT" if symbol.endswith("USDT") else "")
    return [Offer(title=item.name or symbol, price=parse_price(data["price"], "."),
                  currency=cur, url=f"https://www.binance.com/trade/{symbol}", key=symbol)]


@source("coingecko")
def fetch_coingecko(item, http):
    from .models import Offer
    coin = str(_req(item, "coin_id")).lower()
    vs = str(item.params.get("vs_currency", "usd")).lower()
    base = item.params.get("base_url", "https://api.coingecko.com")
    data = json.loads(http.get(f"{base}/api/v3/simple/price?ids={quote(coin)}&vs_currencies={quote(vs)}"))
    return [Offer(title=item.name or coin, price=parse_price(data[coin][vs], "."),
                  currency=item.currency or vs.upper(),
                  url=f"https://www.coingecko.com/en/coins/{coin}", key=coin)]


@source("json")
def fetch_json(item, http):
    """Generic JSON API.

    Single price:  url + price_path ("data.price"), optional title_path, url_path
    List:          url + list_path ("data.items") + price_key, title_key, url_key, old_price_key, seller_key, id_key
    """
    from .models import Offer
    p = item.params
    dec = p.get("decimal")
    data = json.loads(http.get(_req(item, "url"), headers=p.get("headers")))
    if "list_path" in p:
        out = []
        for row in dig(data, p["list_path"]):
            try:
                price = parse_price(dig(row, p.get("price_key", "price")), dec)
            except (KeyError, ValueError, TypeError):
                continue
            g = lambda k, d="": str(dig(row, p[k])) if k in p and _has(row, p[k]) else d
            out.append(Offer(
                title=g("title_key", item.name), price=price, url=g("url_key"),
                old_price=_optional_price(dig(row, p["old_price_key"]) if _has(row, p.get("old_price_key")) else None, dec),
                seller=g("seller_key"), key=g("id_key"),
            ))
        return out
    price = parse_price(dig(data, _req(item, "price_path")), dec)
    title = str(dig(data, p["title_path"])) if "title_path" in p else (item.name or item.id)
    url = str(dig(data, p["url_path"])) if "url_path" in p else p["url"]
    return [Offer(title=title, price=price, url=url)]


def _has(row, path) -> bool:
    if not path:
        return False
    try:
        dig(row, path)
        return True
    except (KeyError, IndexError, ValueError, TypeError):
        return False


# ---------------------------------------------------------------- HTML shops
_DEFAULT_PRICE_PATTERNS = [
    r'itemprop=["\']price["\'][^>]*content=["\']([^"\']+)["\']',
    r'content=["\']([^"\']+)["\'][^>]*itemprop=["\']price["\']',
    r'property=["\'](?:product|og):price:amount["\'][^>]*content=["\']([^"\']+)["\']',
    r'content=["\']([^"\']+)["\'][^>]*property=["\'](?:product|og):price:amount["\']',
]
_LD_RX = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.S | re.I)


def _first(patterns: list[str], text: str) -> Optional[str]:
    for pat in patterns:
        m = re.search(pat, text, re.S | re.I)
        if m:
            return m.group(1) if m.groups() else m.group(0)
    return None


def _parse_html(item, page: str, page_url: str) -> list:
    from .models import Offer
    p = item.params
    dec = p.get("decimal")
    if p.get("item_regex"):
        blocks = [m.group(0) for m in re.finditer(p["item_regex"], page, re.S | re.I)]
    else:
        blocks = [page]
    price_rx = [p["price_regex"]] if p.get("price_regex") else _DEFAULT_PRICE_PATTERNS
    out = []
    for block in blocks:
        raw = _first(price_rx, block)
        if raw is None:
            continue
        try:
            price = parse_price(_strip_tags(raw), dec)
        except ValueError:
            continue
        title = _first([p["title_regex"]], block) if p.get("title_regex") else None
        if title is None and not p.get("item_regex"):
            title = _first([r"<title[^>]*>(.*?)</title>"], block)
        old_raw = _first([p["old_price_regex"]], block) if p.get("old_price_regex") else None
        link = _first([p["url_regex"]], block) if p.get("url_regex") else None
        out.append(Offer(
            title=_strip_tags(title) if title else (item.name or item.id),
            price=price,
            url=urljoin(page_url, link) if link else page_url,
            old_price=_optional_price(_strip_tags(old_raw), dec) if old_raw else None,
        ))
    return out


@source("html")
def fetch_html(item, http):
    """Shop page. Parameters: url; price_regex (group 1), otherwise meta/itemprop tags are used;
    optional item_regex (splits a listing into cards), title_regex, old_price_regex, url_regex, headers."""
    url = _req(item, "url")
    page = http.get(url, headers=item.params.get("headers"))
    return _parse_html(item, page, url)


def _ld_walk(node):
    if isinstance(node, list):
        for n in node:
            yield from _ld_walk(n)
    elif isinstance(node, dict):
        yield node
        for v in node.values():
            if isinstance(v, (dict, list)):
                yield from _ld_walk(v)


@source("jsonld")
def fetch_jsonld(item, http):
    """schema.org Product in <script type="application/ld+json">; works on many shops without any setup.
    If there is no markup, falls back to meta tags and price_regex (like source='html')."""
    from .models import Offer
    url = _req(item, "url")
    page = http.get(url, headers=item.params.get("headers"))
    dec = item.params.get("decimal")
    out = []
    for m in _LD_RX.finditer(page):
        try:
            doc = json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            continue
        for node in _ld_walk(doc):
            t = node.get("@type")
            types = t if isinstance(t, list) else [t]
            if "Product" not in types:
                continue
            offers = node.get("offers") or []
            for off in (offers if isinstance(offers, list) else [offers]):
                if not isinstance(off, dict):
                    continue
                raw = off.get("price", off.get("lowPrice"))
                if raw in (None, ""):
                    continue
                try:
                    price = parse_price(raw, dec)
                except ValueError:
                    continue
                seller = off.get("seller")
                out.append(Offer(
                    title=str(node.get("name") or item.name or item.id), price=price,
                    currency=str(off.get("priceCurrency") or ""),
                    url=urljoin(url, str(off.get("url") or node.get("url") or url)),
                    seller=str(seller.get("name", "")) if isinstance(seller, dict) else str(seller or ""),
                    key=str(node.get("sku") or ""),
                ))
    return out or _parse_html(item, page, url)
