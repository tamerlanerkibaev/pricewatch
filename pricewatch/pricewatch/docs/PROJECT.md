# pricewatch: project description

## Problem
Prices of goods and digital assets change unpredictably, and a good window is often short: a discount lasts
hours, an asset dip lasts minutes. Watching manually is inconvenient, and simple trackers only react to
"price ≤ X": they cannot tell a real bargain from noise, duplicate listings, accessories and used items.

## What the service does
* periodically polls the chosen marketplaces (exchange APIs, JSON APIs, shop pages);
* drops unsuitable offers (stop words, duplicates, bogus prices);
* stores history and compares each new price with the item's **own statistics** (mean, σ, z-score);
* sends an alert when a target, a discount, a sharp jump or an anomaly is detected, without spamming repeats;
* **shows its own failures explicitly** (`status`) instead of silently returning empty data.

## Architecture
```
config.toml (+ .env) → Monitor ──► sources.py (binance / coingecko / json / jsonld / html)
                         │              └─ http.py: headers, delays, retries, per-host circuit breaker
                         ├─► filters.py   (keywords, regex, price bounds, deduplication)
                         ├─► rules.py     (target, discount, jump, z-score, cooldown)
                         ├─► storage.py   (SQLite: prices, alerts, checks)
                         └─► notifiers.py (console, Telegram, webhook)
```

## How failures are handled
| What can break | What the system does | What the user sees |
|---|---|---|
| Timeout, dropped connection, 5xx, 408 | retries with exponential backoff and jitter | a row in `checks`, a line in `status` |
| 429 / Retry-After, 403, 503 | waits as told, adaptively slows the host down | the same + growing delays in the log |
| A series of failures on one host | circuit breaker: the host rests for `breaker_cooldown` | `status = FAIL`, a `source_down` service alert |
| Layout / JSON changed | no price found → `SourceError` (**not** a "zero price") | `status = FAIL` with the reason "no price found" |
| All offers filtered out | no point is written to history, an `INFO` log line | no new points in `history` |
| Unreadable price / junk | dropped by `min_price`/`max_price`, `parse_price` | a line in the `DEBUG` log |
| A notifier is down | the error is logged, monitoring continues | an `ERROR` log line |
| Source is "alive" but data is stale | `STALE` flag (no success for > 3 intervals) | `status` |

## Honest limitations
* **HTML parsing is brittle.** Regular expressions written for one layout break when it changes. The system
  detects this and reports it, but it does not repair it. The most robust sources are exchange APIs and
  schema.org markup (`jsonld`).
* **Anti-bot protection** (captcha, JS rendering, fingerprinting) is not bypassed by the service and should not
  be: delays and header rotation reduce load and false blocks but do not guarantee access. Such marketplaces
  need an official API.
* **Statistics on a short history are noisy.** Until there are `min_points` points, the z-score and the
  "average price" are not used. After a price level shift the mean catches up slowly; repeated alerts are
  suppressed by the shared cooldown for spikes and anomalies in the same direction.
* **One point = the best offer** (minimum/maximum for the item), not the dynamics of individual sellers.
* **Not a production-grade scheduler:** `run` is a single process; run it as a service for reliability.
* Automated tests use a local mock server; results on real marketplaces depend on their current state.

## What to show in a defence / portfolio
1. `docs/DEMO.md`: a reproducible run (`python demo/run_demo.py`) with the log, `stats`, `status` and the alerts
   that fired. The data there is synthetic, and the document says so.
2. **Screenshots / logs of your own real run** (`once --no-notify`, `stats`, `status`, an example alert in Telegram).
3. The failure table above and the output of `python -m unittest discover -s tests -t . -v` (30 tests).
4. The "Observation results" section below, filled in with **your real** data.

## Observation results (fill in after a real run)
> There are intentionally no numbers here: you need to obtain them yourself by running the service on real
> sources for at least a few days.

* Period and polling interval: …
* Tracked items and marketplaces (and why exactly those): …
* Number of checks / success rate (`status`): …
* Alerts received and whether they were useful (e.g. "X% discount on …, was it really a bargain"): …
* False positives and how thresholds were tuned (`jump_pct`, `z_threshold`, `cooldown_minutes`): …
* Source failures that happened and how the system surfaced them: …
* Practical effect (e.g. money saved / a purchase moment caught): …
