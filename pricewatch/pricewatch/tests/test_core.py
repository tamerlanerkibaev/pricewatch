import json
import random
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pricewatch.config import (AlertSettings, AnomalySettings, Config, ConfigError, HttpSettings,
                               Settings, parse_config)
from pricewatch.filters import apply_filters
from pricewatch.http import FetchError, HttpClient, PROFILES
from pricewatch.models import Alert, Item, Offer
from pricewatch.monitor import Monitor
from pricewatch.rules import cooldown_kinds, evaluate, should_send
from pricewatch.sources import parse_price
from pricewatch.storage import Store


# ------------------------------------------------------------------ helpers
class MockServer:
    def __init__(self, script):
        self.hits = []
        self.script = script
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.hits.append((self.path, dict(self.headers)))
                status, headers, body = outer.script(self.path, len(outer.hits))
                data = body.encode()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.httpd.handle_error = lambda *a: None
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class FakeTime:
    def __init__(self):
        self.t = 1000.0
        self.sleeps = []

    def clock(self):
        return self.t

    def sleep(self, d):
        self.sleeps.append(d)
        self.t += d


def make_client(**kw):
    base = dict(min_delay=0, max_delay=0, timeout=2)
    base.update(kw)
    ft = FakeTime()
    return HttpClient(HttpSettings(**base), sleep=ft.sleep, clock=ft.clock, rng=random.Random(1)), ft


class Collect:
    def __init__(self):
        self.sent = []

    def send(self, item, alert, offer):
        self.sent.append((item.id, alert.kind))


# ------------------------------------------------------------------ price parsing
class ParsePriceTests(unittest.TestCase):
    def test_formats(self):
        cases = {
            "1 299,90 ₽": 1299.9, "$1,299.99": 1299.99, "1.299,99 €": 1299.99,
            "12,5": 12.5, "1,299": 1299.0, "0.00001234": 1.234e-5, "43250.12000000": 43250.12,
            "Price: 999 USD": 999.0, "1\u00a0299 ₽": 1299.0, 42: 42.0, 3.5: 3.5,
        }
        for raw, want in cases.items():
            self.assertAlmostEqual(parse_price(raw), want, places=9, msg=repr(raw))

    def test_decimal_hint(self):
        self.assertEqual(parse_price("1.250", "."), 1.25)
        self.assertEqual(parse_price("1.250", ","), 1250.0)

    def test_no_number(self):
        with self.assertRaises(ValueError):
            parse_price("out of stock")


# ------------------------------------------------------------------ rules
class RulesTests(unittest.TestCase):
    an = AnomalySettings(min_points=5)

    def kinds(self, item, price, history, **offer_kw):
        return {a.kind for a in evaluate(item, Offer("x", price, **offer_kw), history, self.an)}

    def test_target_below_and_above(self):
        self.assertIn("target", self.kinds(Item("a", "json", target_price=100), 99, []))
        self.assertNotIn("target", self.kinds(Item("a", "json", target_price=100), 101, []))
        up = Item("a", "json", target_price=100, target_direction="above")
        self.assertIn("target", self.kinds(up, 101, []))

    def test_discount_from_old_price_and_mean(self):
        it = Item("a", "json", target_discount_pct=20)
        self.assertIn("discount", self.kinds(it, 150, [], old_price=200))
        self.assertNotIn("discount", self.kinds(it, 190, [], old_price=200))
        self.assertIn("discount", self.kinds(it, 70, [100] * 6))

    def test_spike(self):
        it = Item("a", "json")
        self.assertEqual(self.kinds(it, 120, [100] * 10), {"spike_up"})
        self.assertEqual(self.kinds(it, 80, [100] * 10), {"spike_down"})

    def test_anomaly_without_spike(self):
        hist = [100, 101, 99, 100, 102, 98, 100, 101, 99, 100]
        self.assertEqual(self.kinds(Item("a", "json"), 105, hist), {"anomaly_high"})
        self.assertEqual(self.kinds(Item("a", "json"), 100.5, hist), set())

    def test_watch_spikes_off(self):
        self.assertEqual(self.kinds(Item("a", "json", watch_spikes=False), 150, [100] * 10), set())

    def test_should_send(self):
        cfg = AlertSettings(cooldown_minutes=60, rearm_pct=2)
        a = Alert("target", 95.0, "m")
        self.assertTrue(should_send(a, None, 1000, cfg))
        last = {"ts": 1000.0, "price": 95.0}
        self.assertFalse(should_send(Alert("target", 94.0, ""), last, 1100, cfg))   # better by 1% < 2%
        self.assertTrue(should_send(Alert("target", 90.0, ""), last, 1100, cfg))    # better by 5%
        self.assertFalse(should_send(Alert("spike_down", 80.0, ""), last, 1100, cfg))
        self.assertTrue(should_send(a, last, 1000 + 3601, cfg))


# ------------------------------------------------------------------ filters
class FilterTests(unittest.TestCase):
    def test_keywords_regex_bounds_dedupe(self):
        it = Item("a", "json", include_keywords=["iphone 15"], exclude_keywords=["case", "USED"],
                  exclude_regex=[r"\brefurb"], min_price=100)
        offers = [
            Offer("iPhone 15 128GB", 700, seller="s1"),
            Offer("IPHONE  15 128gb", 690, seller="s1"),          # duplicate: same product/seller, cheaper
            Offer("iPhone 15 case", 700),                          # excluded keyword
            Offer("iPhone 15 used", 400),                          # excluded keyword (case-insensitive)
            Offer("iPhone 15 Refurbished", 500),                   # regex
            Offer("Samsung S24", 600),                             # missing required keyword
            Offer("iPhone 15 Pro", 50),                            # below min_price
        ]
        kept, dropped = apply_filters(it, offers)
        self.assertEqual([(o.title, o.price) for o in kept], [("IPHONE  15 128gb", 690)])
        self.assertEqual(len(dropped), 5)


# ------------------------------------------------------------------ storage
class StoreTests(unittest.TestCase):
    def test_roundtrip(self):
        s = Store(":memory:")
        for i, p in enumerate([10, 11, 12, 13]):
            s.add_price("x", 100 + i, p)
        self.assertEqual(s.recent_prices("x", 3), [11, 12, 13])
        self.assertEqual(s.aggregate("x")["n"], 4)
        self.assertEqual(s.history("x", 1)[0]["price"], 13)
        s.add_alert("x", 105, "target", 10, "m")
        self.assertEqual(s.last_alert("x", "target")["price"], 10)
        self.assertIsNone(s.last_alert("x", "other"))
        self.assertEqual(s.purge(days=1, now=100 + 86400 + 1.5), 2)       # cutoff=101.5: ts 100 and 101 are removed
        self.assertEqual(s.recent_prices("x", 10), [12, 13])
        self.assertIsNotNone(s.last_alert("x", "target"))                  # alert ts=105 stays


# ------------------------------------------------------------------ HTTP
class HttpTests(unittest.TestCase):
    def test_header_rotation(self):
        srv = MockServer(lambda path, n: (200, {}, "ok"))
        self.addCleanup(srv.close)
        c, _ = make_client()
        for _ in range(20):
            c.get(srv.url)
        uas = [h.get("User-Agent") for _, h in srv.hits]
        pool = {p["User-Agent"] for p in PROFILES}
        self.assertTrue(set(uas) <= pool)
        self.assertGreaterEqual(len(set(uas)), 3)
        self.assertTrue(all(a != b for a, b in zip(uas, uas[1:])))

    def test_retry_after_429(self):
        srv = MockServer(lambda p, n: (429, {"Retry-After": "3"}, "") if n <= 2 else (200, {}, "ok"))
        self.addCleanup(srv.close)
        c, ft = make_client()
        self.assertEqual(c.get(srv.url), "ok")
        self.assertEqual(len(srv.hits), 3)
        self.assertEqual(ft.sleeps.count(3.0), 2)

    def test_5xx_exhausts_with_growing_backoff(self):
        srv = MockServer(lambda p, n: (500, {}, "boom"))
        self.addCleanup(srv.close)
        c, ft = make_client(max_retries=3)
        with self.assertRaises(FetchError) as cm:
            c.get(srv.url)
        self.assertEqual(cm.exception.status, 500)
        self.assertEqual(len(srv.hits), 4)
        self.assertEqual(len(ft.sleeps), 3)
        self.assertLess(ft.sleeps[0], ft.sleeps[2])

    def test_404_not_retried(self):
        srv = MockServer(lambda p, n: (404, {}, ""))
        self.addCleanup(srv.close)
        c, _ = make_client()
        with self.assertRaises(FetchError):
            c.get(srv.url)
        self.assertEqual(len(srv.hits), 1)

    def test_timeout(self):
        def slow(path, n):
            time.sleep(0.8)
            return 200, {}, "late"
        srv = MockServer(slow)
        self.addCleanup(srv.close)
        c, _ = make_client(timeout=0.2, max_retries=1)
        with self.assertRaises(FetchError) as cm:
            c.get(srv.url)
        self.assertIn("timeout", str(cm.exception))
        self.assertTrue(cm.exception.retriable)

    def test_connection_refused(self):
        c, _ = make_client(max_retries=1)
        with self.assertRaises(FetchError) as cm:
            c.get("http://127.0.0.1:1/")
        self.assertTrue(cm.exception.retriable)

    def test_circuit_breaker(self):
        srv = MockServer(lambda p, n: (500, {}, ""))
        self.addCleanup(srv.close)
        c, _ = make_client(max_retries=0, breaker_threshold=2)
        for _ in range(2):
            with self.assertRaises(FetchError):
                c.get(srv.url)
        with self.assertRaises(FetchError) as cm:
            c.get(srv.url)
        self.assertIn("paused", str(cm.exception))
        self.assertEqual(len(srv.hits), 2)       # the third request never reached the server

    def test_per_host_throttle(self):
        srv = MockServer(lambda p, n: (200, {}, "ok"))
        self.addCleanup(srv.close)
        c, ft = make_client(min_delay=2, max_delay=2)
        for _ in range(3):
            c.get(srv.url)
        self.assertEqual([round(s, 3) for s in ft.sleeps], [2.0, 2.0])   # the first one has no delay


# ------------------------------------------------------------------ configuration
class ConfigTests(unittest.TestCase):
    def test_errors(self):
        with self.assertRaises(ConfigError):
            parse_config({"items": []})
        with self.assertRaises(ConfigError):
            parse_config({"items": [{"id": "a", "source": "nope"}]})
        with self.assertRaises(ConfigError):
            parse_config({"items": [{"id": "a", "source": "json"}, {"id": "a", "source": "json"}]})
        with self.assertRaises(ConfigError):
            parse_config({"http": {"bogus": 1}, "items": [{"id": "a", "source": "json"}]})
        with self.assertRaises(ConfigError):
            parse_config({"items": [{"id": "a", "source": "json", "exclude_regex": ["("]}]})

    def test_params_split(self):
        cfg = parse_config({"items": [{"id": "a", "source": "binance", "symbol": "BTCUSDT", "target_price": 1}]})
        self.assertEqual(cfg.items[0].params, {"symbol": "BTCUSDT"})
        self.assertEqual(cfg.items[0].target_price, 1)


# ------------------------------------------------------------------ integration
def make_cfg(items, **settings):
    return Config(settings=Settings(**settings), http=HttpSettings(min_delay=0, max_delay=0, max_retries=0),
                  anomaly=AnomalySettings(min_points=5),
                  alerts=AlertSettings(cooldown_minutes=60, rearm_pct=2.0), notify={}, items=items)


class MonitorTests(unittest.TestCase):
    def make_monitor(self, srv, item, **settings):
        cfg = make_cfg([item], **settings)
        c, _ = make_client(max_retries=0)
        n = Collect()
        tick = iter(range(1000, 10 ** 6))
        m = Monitor(cfg, Store(":memory:"), c, [n], clock=lambda: float(next(tick)), sleep=lambda s: None,
                    rng=random.Random(1))
        return m, n

    def test_end_to_end_alerts_and_cooldown(self):
        prices = [120, 121, 119, 120, 122, 120, 95, 94, 80]
        srv = MockServer(lambda p, n: (200, {}, json.dumps({"price": prices[min(n, len(prices)) - 1]})))
        self.addCleanup(srv.close)
        item = Item("t", "json", target_price=100, params={"url": srv.url + "/p", "price_path": "price"})
        m, n = self.make_monitor(srv, item)

        for _ in range(6):
            m.run_once()
        self.assertEqual(n.sent, [])                                    # history accumulates, no alerts

        m.run_once()                                                    # 95: target + sharp drop
        self.assertEqual({k for _, k in n.sent}, {"target", "spike_down"})
        n.sent.clear()

        m.run_once()                                                    # 94: inside the cooldown, better by only ~1%
        self.assertEqual(n.sent, [])

        m.run_once()                                                    # 80: noticeably better, so the target re-arms
        self.assertEqual({k for _, k in n.sent}, {"target"})
        self.assertEqual(len(m.store.recent_prices("t", 100)), 9)

    def test_filters_applied_to_json_list(self):
        body = json.dumps({"data": {"items": [
            {"name": "Phone X 128GB", "price": "700,00", "old": 900, "shop": "A", "sku": "1"},
            {"name": "Phone X case", "price": 5, "shop": "B", "sku": "2"},
            {"name": "Phone X 128GB", "price": 710, "shop": "A", "sku": "1"},     # duplicate by sku
        ]}})
        srv = MockServer(lambda p, n: (200, {}, body))
        self.addCleanup(srv.close)
        item = Item("p", "json", exclude_keywords=["case"], target_discount_pct=20, currency="USD",
                    params={"url": srv.url, "list_path": "data.items", "title_key": "name", "price_key": "price",
                            "old_price_key": "old", "seller_key": "shop", "id_key": "sku", "decimal": ","})
        m, n = self.make_monitor(srv, item)
        m.run_once()
        self.assertEqual(m.store.recent_prices("p", 10), [700.0])
        self.assertEqual({k for _, k in n.sent}, {"discount"})              # 700 vs old price 900 = -22%

    def test_jsonld_and_html_fallback(self):
        page = ('<html><head><title>Shop</title><script type="application/ld+json">'
                '{"@context":"https://schema.org","@type":"Product","name":"Widget","sku":"W1",'
                '"offers":{"@type":"Offer","price":"1 299,90","priceCurrency":"RUB"}}</script></head></html>')
        srv = MockServer(lambda p, n: (200, {}, page))
        self.addCleanup(srv.close)
        item = Item("w", "jsonld", params={"url": srv.url})
        m, _ = self.make_monitor(srv, item)
        m.run_once()
        row = m.store.history("w", 1)[0]
        self.assertEqual((row["price"], row["currency"], row["title"]), (1299.9, "RUB", "Widget"))

        html = '<meta itemprop="price" content="49.90"><title>Plain</title>'
        srv2 = MockServer(lambda p, n: (200, {}, html))
        self.addCleanup(srv2.close)
        item2 = Item("h", "html", params={"url": srv2.url})
        m2, _ = self.make_monitor(srv2, item2)
        m2.run_once()
        self.assertEqual(m2.store.recent_prices("h", 1), [49.9])

    def test_source_down_notified_once(self):
        srv = MockServer(lambda p, n: (500, {}, ""))
        self.addCleanup(srv.close)
        item = Item("d", "json", params={"url": srv.url, "price_path": "price"})
        m, n = self.make_monitor(srv, item, fail_alert_after=2)
        for _ in range(4):
            m.run_once()
        self.assertEqual(n.sent, [("d", "source_down")])


class CooldownGroupTests(unittest.TestCase):
    def test_spike_and_anomaly_share_cooldown(self):
        self.assertEqual(set(cooldown_kinds("anomaly_low")), {"spike_down", "anomaly_low"})
        self.assertEqual(cooldown_kinds("target"), ("target",))
        s = Store(":memory:")
        s.add_alert("x", 100.0, "spike_down", 50.0, "m")
        last = s.last_alert("x", cooldown_kinds("anomaly_low"))
        self.assertIsNotNone(last)
        self.assertFalse(should_send(Alert("anomaly_low", 49.0, ""), last, 200.0, AlertSettings()))
        self.assertIsNone(s.last_alert("x", cooldown_kinds("anomaly_high")))   # the other direction is separate


class EnvAndHealthTests(unittest.TestCase):
    def test_env_expansion_and_default(self):
        import os
        from pricewatch.config import expand_env
        os.environ["PW_TEST_TOKEN"] = "secret"
        self.assertEqual(expand_env({"a": ["x-${PW_TEST_TOKEN}"], "b": "${PW_NOPE:-dflt}", "c": 5}),
                         {"a": ["x-secret"], "b": "dflt", "c": 5})
        with self.assertRaises(ConfigError):
            expand_env("${PW_DEFINITELY_UNSET_VAR}")

    def test_dotenv_does_not_override(self):
        import os, tempfile
        from pricewatch.config import load_dotenv
        os.environ["PW_KEEP"] = "from-env"
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False, encoding="utf-8") as f:
            f.write("# comment\nPW_NEW='quoted value'\nexport PW_KEEP=from-file\n\nbad line\n")
        self.assertEqual(load_dotenv(f.name), 2)
        self.assertEqual(os.environ["PW_NEW"], "quoted value")
        self.assertEqual(os.environ["PW_KEEP"], "from-env")
        os.unlink(f.name)

    def test_checks_journal_records_failures_and_recovery(self):
        state = {"ok": False}
        srv = MockServer(lambda p, n: (200, {}, '{"price": 10}') if state["ok"] else (500, {}, ""))
        self.addCleanup(srv.close)
        item = Item("c", "json", params={"url": srv.url, "price_path": "price"})
        m, _ = MonitorTests().make_monitor(srv, item, fail_alert_after=99)
        m.run_once(); m.run_once()
        st = m.store.check_stats("c", 20)
        self.assertEqual((st["n"], st["ok"], st["latest_ok"]), (2, 0, False))
        self.assertIn("HTTP 500", st["last_err"])
        state["ok"] = True
        m.run_once()
        st = m.store.check_stats("c", 20)
        self.assertEqual((st["n"], st["ok"], st["latest_ok"]), (3, 1, True))

    def test_empty_page_is_error_not_silence(self):
        srv = MockServer(lambda p, n: (200, {}, "<html>layout changed</html>"))
        self.addCleanup(srv.close)
        item = Item("e", "html", params={"url": srv.url, "price_regex": r'class="price">([^<]+)<'})
        m, _ = MonitorTests().make_monitor(srv, item, fail_alert_after=99)
        m.run_once()
        st = m.store.check_stats("e", 5)
        self.assertEqual(st["ok"], 0)
        self.assertIn("no price found", st["last_err"])
        self.assertEqual(m.store.recent_prices("e", 5), [])


if __name__ == "__main__":
    unittest.main()
