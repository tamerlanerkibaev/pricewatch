from __future__ import annotations

import html
import json
import logging
import os
import time
import urllib.request
from typing import Optional

from .models import Alert, Item, Offer

log = logging.getLogger("pricewatch.notify")


def _post_json(url: str, payload: dict, timeout: float = 10.0) -> None:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()


class Notifier:
    def send(self, item: Item, alert: Alert, offer: Optional[Offer]) -> None:
        raise NotImplementedError


class ConsoleNotifier(Notifier):
    def send(self, item, alert, offer):
        stamp = time.strftime("%H:%M:%S")
        link = f"\n    {offer.url}" if offer and offer.url else ""
        print(f"[{stamp}] {alert.message}{link}", flush=True)


class TelegramNotifier(Notifier):
    def __init__(self, token: str, chat_id: str, api_base: str = "https://api.telegram.org"):
        self.url = f"{api_base}/bot{token}/sendMessage"
        self.chat_id = chat_id

    def send(self, item, alert, offer):
        text = html.escape(alert.message)
        if offer and offer.url:
            text += f'\n<a href="{html.escape(offer.url, quote=True)}">open</a>'
        _post_json(self.url, {"chat_id": self.chat_id, "text": text, "parse_mode": "HTML",
                              "disable_web_page_preview": True})


class WebhookNotifier(Notifier):
    def __init__(self, url: str):
        self.url = url

    def send(self, item, alert, offer):
        _post_json(self.url, {
            "item_id": item.id, "name": item.label, "kind": alert.kind, "price": alert.price,
            "currency": (offer.currency if offer else item.currency), "message": alert.message,
            "url": offer.url if offer else "", "ts": time.time(),
        })


def build_notifiers(cfg: dict) -> list[Notifier]:
    from .config import ConfigError
    out: list[Notifier] = []
    if cfg.get("console", {}).get("enabled", True):
        out.append(ConsoleNotifier())

    tg = cfg.get("telegram", {})
    if tg.get("enabled"):
        token = tg.get("bot_token") or os.environ.get(tg.get("bot_token_env", "TELEGRAM_BOT_TOKEN"))
        chat = tg.get("chat_id") or os.environ.get(tg.get("chat_id_env", "TELEGRAM_CHAT_ID"))
        if not token or not chat:
            raise ConfigError("notify.telegram is enabled but the bot token and chat_id are not set "
                              "(use bot_token/chat_id or the TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID "
                              "environment variables)")
        out.append(TelegramNotifier(str(token), str(chat)))

    wh = cfg.get("webhook", {})
    if wh.get("enabled"):
        if not wh.get("url"):
            raise ConfigError("notify.webhook is enabled but no url is set")
        out.append(WebhookNotifier(wh["url"]))
    return out
