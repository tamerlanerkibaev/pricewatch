# pricewatch demo run

> **Synthetic data**: a local mock server returns predefined prices and failures in order to reproducibly demonstrate the rules, filters and error handling. These are not real market prices.

Scenario: 12 polling cycles over 3 items; on cycle 11 BTC drops by 12%, the laptop gets 23% cheaper, and the `flaky` source returns HTTP 500 on cycles 4-7.


### Run log (`once` x 12)
```
--- cycle 1 ---
12:48:24 INFO    btc: 64000 USDT (offers: 1, after filters: 1)
12:48:24 INFO    laptop: 900 USD (offers: 5, after filters: 1)
12:48:24 INFO    flaky: 100 USD (offers: 1, after filters: 1)
--- cycle 2 ---
12:48:24 INFO    btc: 64200 USDT (offers: 1, after filters: 1)
12:48:24 INFO    laptop: 905 USD (offers: 5, after filters: 1)
12:48:24 INFO    flaky: 101 USD (offers: 1, after filters: 1)
--- cycle 3 ---
12:48:24 INFO    btc: 63900 USDT (offers: 1, after filters: 1)
12:48:24 INFO    laptop: 898 USD (offers: 5, after filters: 1)
12:48:24 INFO    flaky: 102 USD (offers: 1, after filters: 1)
--- cycle 4 ---
12:48:24 INFO    btc: 64100 USDT (offers: 1, after filters: 1)
12:48:24 INFO    laptop: 902 USD (offers: 5, after filters: 1)
12:48:24 WARNING flaky: error (1 in a row): HTTP 500
--- cycle 5 ---
12:48:24 INFO    btc: 64300 USDT (offers: 1, after filters: 1)
12:48:24 INFO    laptop: 900 USD (offers: 5, after filters: 1)
12:48:24 WARNING flaky: error (2 in a row): HTTP 500
--- cycle 6 ---
12:48:24 INFO    btc: 64000 USDT (offers: 1, after filters: 1)
12:48:24 INFO    laptop: 899 USD (offers: 5, after filters: 1)
12:48:24 WARNING flaky: error (3 in a row): HTTP 500
[12:48:24] 🛑 Flaky source: source unavailable (consecutive failed checks: 3) — HTTP 500
--- cycle 7 ---
12:48:24 INFO    btc: 64150 USDT (offers: 1, after filters: 1)
12:48:24 INFO    laptop: 903 USD (offers: 5, after filters: 1)
12:48:24 WARNING flaky: error (4 in a row): HTTP 500
--- cycle 8 ---
12:48:24 INFO    btc: 64050 USDT (offers: 1, after filters: 1)
12:48:24 INFO    laptop: 901 USD (offers: 5, after filters: 1)
12:48:24 INFO    flaky: 101 USD (offers: 1, after filters: 1)
--- cycle 9 ---
12:48:24 INFO    btc: 63950 USDT (offers: 1, after filters: 1)
12:48:24 INFO    laptop: 690 USD (offers: 5, after filters: 1)
[12:48:24] 🏷 Lenovo IdeaPad 5 16GB: 23.3% off the old price (900.00 USD), now 690.00 USD
[12:48:24] 📉 Lenovo IdeaPad 5 16GB: sharp drop -23.4% — was 901.00 USD, now 690.00 USD, z=-93.0
12:48:24 INFO    flaky: 102 USD (offers: 1, after filters: 1)
--- cycle 10 ---
12:48:24 INFO    btc: 64100 USDT (offers: 1, after filters: 1)
12:48:24 INFO    laptop: 690 USD (offers: 5, after filters: 1)
12:48:24 INFO    flaky: 100 USD (offers: 1, after filters: 1)
--- cycle 11 ---
12:48:24 INFO    btc: 56500 USDT (offers: 1, after filters: 1)
[12:48:24] 🎯 BTC (demo): 56 500.00 USDT — target reached (≤ 58 000.00 USDT)
    https://www.binance.com/trade/BTCUSDT
[12:48:24] 📉 BTC (demo): sharp drop -11.9% — was 64 100.00 USDT, now 56 500.00 USDT, z=-62.7
    https://www.binance.com/trade/BTCUSDT
12:48:24 INFO    laptop: 695 USD (offers: 5, after filters: 1)
12:48:24 INFO    flaky: 101 USD (offers: 1, after filters: 1)
--- cycle 12 ---
12:48:24 INFO    btc: 56400 USDT (offers: 1, after filters: 1)
12:48:24 INFO    laptop: 690 USD (offers: 5, after filters: 1)
12:48:24 INFO    flaky: 102 USD (offers: 1, after filters: 1)
```

### `stats`: history and statistics
```
item                points            last            mean           σ           min           max     Δ vs mean
btc                     12       56 400.00       62 804.17    2 970.11     56 400.00     64 300.00        -10.2%
laptop                  12          690.00          831.08      103.30        690.00        905.00        -17.0%
flaky                    8          102.00          101.12        0.83        100.00        102.00         +0.9%
```

### `status`: source health
```
item              status         success  last success         last error
btc               OK            12/12     2026-12-12 12:38:24  
laptop            OK            12/12     2026-12-12 12:38:24  
flaky             OK             8/12     2026-12-12 12:38:24  2026-12-12 11:48:24 HTTP 500
```

### `history laptop -n 4`: what was actually stored after filtering
```
2026-12-12 12:38:24            690.00 USD  Lenovo IdeaPad 5 16GB
2026-12-12 12:28:24            695.00 USD  Lenovo IdeaPad 5 16GB
2026-12-12 12:18:24            690.00 USD  Lenovo IdeaPad 5 16GB
2026-12-12 12:08:24            690.00 USD  Lenovo IdeaPad 5 16GB
```

### `alerts`: alerts sent
```
2026-12-12 12:28:24  [spike_down] 📉 BTC (demo): sharp drop -11.9% — was 64 100.00 USDT, now 56 500.00 USDT, z=-62.7
2026-12-12 12:28:24  [target] 🎯 BTC (demo): 56 500.00 USDT — target reached (≤ 58 000.00 USDT)
2026-12-12 12:08:24  [spike_down] 📉 Lenovo IdeaPad 5 16GB: sharp drop -23.4% — was 901.00 USD, now 690.00 USD, z=-93.0
2026-12-12 12:08:24  [discount] 🏷 Lenovo IdeaPad 5 16GB: 23.3% off the old price (900.00 USD), now 690.00 USD
```
