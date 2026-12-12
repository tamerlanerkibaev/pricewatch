# pricewatch: price and anomaly monitor

Tracks the price of goods and digital assets on the marketplaces you choose, stores the history in SQLite
and sends a notification (console / Telegram / webhook) when:

| kind            | fires when                                                                  |
|-----------------|-----------------------------------------------------------------------------|
| `target`        | the price reached the target (`≤` for `below`, `≥` for `above`)             |
| `discount`      | discount ≥ `target_discount_pct` off the base / old / average price         |
| `spike_up/down` | the price changed by ≥ `jump_pct`% relative to the previous value           |
| `anomaly_*`     | statistical anomaly: `|z| ≥ z_threshold` relative to the item's history     |
| `source_down`   | the source has been unavailable for N polls in a row (service alert)        |

Standard library only, Python ≥ 3.11: nothing to install.

## Quick start

```bash
cp config.example.toml config.toml     # edit the items
python -m pricewatch -c config.toml once --no-notify   # trial pass without notifications
python -m pricewatch -c config.toml run                # run continuously
python -m pricewatch -c config.toml stats              # mean, σ, min/max, deviation
python -m pricewatch -c config.toml status             # source health: successes/failures, age, last error
python -m pricewatch -c config.toml history btc -n 50
python -m pricewatch -c config.toml alerts
```

## Secrets (`.env`)

Do not keep tokens, API keys or proxy credentials in `config.toml`. Copy `.env.example` to `.env`: it sits next
to the config and is picked up automatically (environment variables that are already set are not overwritten).
In the config, values are substituted as `${NAME}` or `${NAME:-default}`, for example
`proxies = ["${PROXY_URL}"]` or `headers = { "X-API-Key" = "${SHOP_API_KEY}" }`.
If a variable is not set, the service refuses to start and names the missing variable. `.env`, `config.toml`
and `*.db` are listed in `.gitignore`. Telegram: set `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` and
`enabled = true` under `[notify.telegram]`.

To run as a service, use `systemd` or `docker` with the command `python -m pricewatch -c config.toml run`.

## Sources (`source`)

| source      | parameters                                                                                  |
|-------------|---------------------------------------------------------------------------------------------|
| `binance`   | `symbol` (`BTCUSDT`), public API                                                            |
| `coingecko` | `coin_id`, `vs_currency`                                                                    |
| `json`      | `url` + `price_path` (single price) **or** `list_path` + `price_key`, `title_key`, `old_price_key`, `seller_key`, `id_key`, `url_key`; `headers`, `decimal` |
| `jsonld`    | `url`: schema.org Product markup on the page; falls back to meta tags / `price_regex`       |
| `html`      | `url`, `price_regex` (group 1), optional `item_regex`, `title_regex`, `old_price_regex`, `url_regex` |

A custom source is a function decorated with `@source("name")` in `pricewatch/sources.py` (see the docstring).
Prices like `1 299,90 ₽`, `$1,299.99` and `1.299,99 €` are parsed automatically; `decimal = "."|","` sets the separator explicitly.

## How it works

1. **Poll** the item, producing a list of offers (`Offer`).
2. **Filters**: `include_keywords` (all required), `exclude_keywords` (any), `exclude_regex`,
   `min_price`/`max_price`, then **deduplication** (by `id_key`, or by "title + seller"; the cheapest one stays).
3. The best offer is picked (minimum for `below`, maximum for `above`).
4. Statistics are computed from the **previous** points (the latest `window`), the current one is not part of
   them; otherwise an anomaly would dilute itself. Then the price is written to the DB.
5. **Rules** produce alerts; **anti-spam**: a cooldown per (item, kind), and a spike and an anomaly in the same
   direction share one cooldown. `target`/`discount` repeat inside the cooldown only if the price became better
   by `rearm_pct`%.

## Protection against blocking and failures (`pricewatch/http.py`)

* rotation of consistent header sets (UA + Accept-Language), never the same one twice in a row; your own pool via `user_agents`;
* a random pause `min_delay…max_delay` between requests to one host; polling intervals are jittered too;
* adaptive slow-down of a host after 403/429/503, `Retry-After` is honoured;
* retries with exponential backoff on timeouts, dropped connections and 408/429/5xx; 404 and other 4xx are not retried;
* circuit breaker: after `breaker_threshold` failures in a row the host is paused for `breaker_cooldown`;
* an error in one item does not stop the others; a failing notifier does not break monitoring;
* optional `proxies` rotation.

> Use official APIs wherever they exist, and respect each marketplace's terms of use and `robots.txt`.
> Delays and header rotation reduce load and the risk of false blocks; they are not a way to bypass protection.

## Demo and project description

* `docs/DEMO.md`: a reproducible run against a local mock server (**synthetic data**): `python demo/run_demo.py`.
* `docs/PROJECT.md`: the problem, architecture, a failure-handling table, limitations and a template for real results.

## Tests

```bash
python -m unittest discover -s tests -t . -v
```
They cover price parsing, rules, filters, the DB, `.env`, the check journal, HTTP (header rotation,
429/Retry-After, 5xx backoff, timeout, circuit breaker, throttling) and an end-to-end scenario on a local mock server.
