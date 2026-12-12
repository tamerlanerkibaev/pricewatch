pricewatch
A price and anomaly monitor. It polls prices of goods or crypto assets, stores the history in SQLite, and alerts you about good deals and sudden jumps. Pure Python 3.11+ standard library, no installation needed.

How it works
Fetch: a source adapter (binance, coingecko, json, jsonld, html) returns offers for each item.
Filter: keywords, regex, and price bounds drop unwanted offers; duplicates collapse into the cheapest one.
Analyze: the best price is compared with the item's own history (mean, standard deviation, z-score).
Alert: a notification (console, Telegram, or webhook) fires on:
a reached price target,
a discount,
a sharp jump (≥ jump_pct),
a statistical anomaly.

A cooldown prevents spam.

Store: every price and every check result (success or failure) is saved in the database.
Run pricewatch on real prices
Crypto (works out of the box)

Put this in settings.toml. Set targets below current market prices, otherwise the alert fires immediately.

toml
[settings]
interval_seconds = 60

[[items]]
id = "btc"
name = "Bitcoin"
source = "binance"
symbol = "BTCUSDT"
target_price = 45000

[[items]]
id = "eth"
name = "Ethereum"
source = "binance"
symbol = "ETHUSDT"
target_price = 2500

symbol is any Binance pair (SOLUSDT, BNBUSDT, ...).

py -m pricewatch -c settings.toml once    # test
py -m pricewatch -c settings.toml run     # run continuously (Ctrl+C to stop)
Products from a shop

The service does not search for products. You give it the exact product page.

1. Add the page:

toml
[[items]]
id = "product1"
name = "My product"
source = "jsonld"
url = "PRODUCT_PAGE_URL"
currency = "USD"
target_price = 100

2. Test it:

py -m pricewatch -c settings.toml once --item product1
py -m pricewatch -c settings.toml status
py -m pricewatch -c settings.toml history product1

Compare the stored price with the one on the site.

3. If it fails, check the error in status:

Error	Fix
no price found	Try source = "html" or "json" (below)
HTTP 403 / 429	The site blocks bots. Use another shop or an official API
timeout / network error	Check that the page opens in your browser

HTML fallback. Press Ctrl+U on the page, find the price in the source, and describe it with a regex:

toml
source = "html"
url = "PRODUCT_PAGE_URL"
price_regex = 'class="price"[^>]*>([^<]+)<'

JSON fallback (price loaded by script). Press F12, open Network, filter Fetch/XHR, reload, and find the request that contains the price:

toml
source = "json"
url = "REQUEST_URL"
price_path = "data.price"
Notes
Restart the service after editing settings.toml.
The window must stay open and the computer on, or monitoring stops.
Only Binance was verified live. Shop sources depend on each site, and big marketplaces often block scripts.
A price that cannot be read shows up as an error in status, never as a fake number.

Send me a product URL and the error text, and I will give you the exact settings.
