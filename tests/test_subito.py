import time
import unittest
from datetime import timezone

import httpx

import config
from monitor import Monitor
from sources import QuotaExceeded, SourceError
from sources import subito
from sources.subito import SubitoSource, to_listing
from tests.helpers import FakeNotifier, FakeSource, add_old_keyword, patch_config, temp_storage


def subito_ad(ad_id, title, price=45, minutes_ago=1, town="Pisa", city="PI", seller="123"):
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000+0000", time.gmtime(time.time() - minutes_ago * 60))
    return {
        "urn": f"id:ad:0000-{ad_id}:list:{ad_id}",
        "subject": title,
        "body": "descrizione",
        "dates": {"display": "2026-12-06 12:02:02", "display_iso8601": stamp},
        "images": [{"cdn_base_url": f"https://images.sbito.it/api/v1/sbt-ads-images-pro/images/aa/{ad_id}"}],
        "features": [
            {"uri": "/item_condition", "values": [{"key": "40", "value": "Buono"}]},
            {"uri": "/price", "values": [{"key": str(price), "value": f"{price} €"}]},
        ],
        "advertiser": {"user_id": seller, "name": "", "company": False},
        "geo": {"town": {"value": town}, "city": {"short_name": city, "value": "Pisa"}},
        "urls": {"default": f"https://www.subito.it/hobby-collezionismo/oggetto-{ad_id}.htm"},
    }


class FakeSubito:
    """Imita hades.subito.it: elenco annunci (dal più nuovo) e /check."""

    def __init__(self, ads=None):
        self.ads = list(ads or [])
        self.calls = []
        self.status = None
        self.body = None

    def publish(self, ad):
        self.ads.insert(0, ad)

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        kind = "check" if request.url.path.endswith("/check") else "list"
        self.calls.append((kind, params))
        if self.status:
            return httpx.Response(self.status, text="blocked")
        if self.body is not None:
            return httpx.Response(200, text=self.body, headers={"content-type": "text/html"})
        if kind == "check":
            urns = [a["urn"] for a in self.ads]
            if params.get("last") not in urns:
                return httpx.Response(200, json={"newads": False, "count": 0})
            count = urns.index(params["last"])
            return httpx.Response(200, json={"newads": count > 0, "count": count})
        lim = int(params.get("lim", 10))
        start = int(params.get("start", 0))
        return httpx.Response(200, json={"count_all": len(self.ads), "ads": self.ads[start:start + lim]})

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


class KW:
    def __init__(self, term):
        self.term = term


class ParsingTest(unittest.TestCase):
    def test_listing_fields(self):
        item = to_listing(subito_ad(670939280, "Ferrari  F40 Burago 1:18", price=45))
        self.assertEqual(item.item_key, "subito:670939280")
        self.assertEqual(item.title, "Ferrari F40 Burago 1:18")
        self.assertEqual(item.price, 45.0)
        self.assertEqual(item.currency, "EUR")
        self.assertEqual(item.location, "Pisa (PI)")
        self.assertEqual(item.seller, "123")
        self.assertTrue(item.images[0].endswith("?rule=" + config.SUBITO_IMAGE_RULE))
        self.assertEqual(item.url, "https://www.subito.it/hobby-collezionismo/oggetto-670939280.htm")
        self.assertIsNotNone(item.created_at.tzinfo)

    def test_italian_offset_and_plain_date(self):
        ad = subito_ad(1, "x")
        ad["dates"] = {"display_iso8601": "2026-12-06T12:02:02.127+0100"}
        self.assertEqual(to_listing(ad).created_at.astimezone(timezone.utc).hour, 11)
        ad["dates"] = {"display": "2026-12-06 12:02:02"}
        self.assertEqual(to_listing(ad).created_at.astimezone(timezone.utc).hour, 11)

    def test_missing_price_and_bad_ads(self):
        ad = subito_ad(2, "Senza prezzo")
        ad["features"] = []
        item = to_listing(ad)
        self.assertIsNone(item.price)
        self.assertEqual(item.price_text, "n.d.")
        self.assertIsNone(to_listing({"urn": "id:ad:x:list:abc", "subject": "t", "urls": {"default": "u"}}))
        self.assertIsNone(to_listing({"urn": "id:ad:x:list:5", "urls": {"default": "u"}}))


class IncrementalFetchTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.patcher = patch_config()
        self.patcher.start()
        self.site = FakeSubito([subito_ad(100 - i, f"Ferrari F40 n{i}") for i in range(12)])
        self.src = SubitoSource(self.site.client())

    async def asyncTearDown(self):
        self.patcher.stop()

    def kinds(self):
        return [k for k, _ in self.site.calls]

    async def test_first_fetch_reads_the_list_with_title_only_search(self):
        res = await self.src.fetch([KW("ferrari f40")])
        self.assertEqual(len(res.listings), config.SUBITO_PAGE_SIZE)
        self.assertEqual(res.requests, 1)
        params = self.site.calls[0][1]
        self.assertEqual(params["q"], "ferrari f40")
        self.assertEqual(params["sort"], "datedesc")
        self.assertEqual(params["qso"], "true")

    async def test_nothing_new_costs_one_tiny_check(self):
        await self.src.fetch([KW("ferrari f40")])
        res = await self.src.fetch([KW("ferrari f40")])
        self.assertEqual(res.listings, [])
        self.assertEqual(res.requests, 1)
        self.assertEqual(self.kinds(), ["list", "check"])
        self.assertEqual(self.site.calls[1][1]["last"], self.site.ads[2]["urn"])

    async def test_new_ads_trigger_a_list_large_enough(self):
        await self.src.fetch([KW("ferrari f40")])
        for i in range(12):
            self.site.publish(subito_ad(200 + i, f"Ferrari F40 nuova {i}"))
        res = await self.src.fetch([KW("ferrari f40")])
        self.assertEqual(self.kinds(), ["list", "check", "list"])
        self.assertGreaterEqual(int(self.site.calls[2][1]["lim"]), 15)
        keys = {x.item_key for x in res.listings}
        self.assertTrue({f"subito:{200 + i}" for i in range(12)} <= keys)

    async def test_deleted_anchor_forces_a_new_list(self):
        await self.src.fetch([KW("ferrari f40")])
        del self.site.ads[1]
        await self.src.fetch([KW("ferrari f40")])
        self.assertEqual(self.kinds(), ["list", "check", "list"])

    async def test_periodic_full_refresh(self):
        await self.src.fetch([KW("ferrari f40")])
        self.src._state["ferrari f40"].last_full -= config.SUBITO_FULL_REFRESH_SECONDS + 1
        await self.src.fetch([KW("ferrari f40")])
        self.assertEqual(self.kinds(), ["list", "list"])

    async def test_one_check_per_keyword_and_removed_keywords_are_forgotten(self):
        await self.src.fetch([KW("ferrari f40"), KW("lego technic")])
        self.assertEqual(self.src.requests_per_cycle([KW("a"), KW("b")]), 2)
        await self.src.fetch([KW("lego technic")])
        self.assertNotIn("ferrari f40", self.src._state)

    async def test_block_raises_quota_pause(self):
        self.site.status = 403
        with self.assertRaises(QuotaExceeded) as ctx:
            await self.src.fetch([KW("ferrari f40")])
        self.assertEqual(ctx.exception.retry_after, config.SUBITO_BLOCK_PAUSE_SECONDS)

    async def test_html_instead_of_json_is_an_error(self):
        self.site.body = "<html>captcha</html>"
        with self.assertRaises(SourceError):
            await self.src.fetch([KW("ferrari f40")])

    async def test_changed_format_is_an_error(self):
        self.site.body = '{"items": []}'
        with self.assertRaises(SourceError):
            await self.src.fetch([KW("ferrari f40")])


class MonitorWithSubitoTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.patcher = patch_config()
        self.patcher.start()
        self.store = temp_storage()
        self.notifier = FakeNotifier()
        self.site = FakeSubito([subito_ad(10, "Ferrari F40 Burago 1:18", minutes_ago=5)])
        self.ebay = FakeSource("EBAY_IT")
        self.ebay.group = "ebay_fast"
        self.mon = Monitor(self.store, self.notifier,
                           {"subito": SubitoSource(self.site.client()), "EBAY_IT": self.ebay})

    async def asyncTearDown(self):
        self.patcher.stop()

    async def test_subito_group_runs_alone_and_notifies(self):
        add_old_keyword(self.store, "Ferrari F40")
        await self.mon.run_cycle("subito")
        self.assertEqual(self.ebay.calls, 0)
        self.assertEqual([i.item_key for i, _, _ in self.notifier.sent], ["subito:10"])
        self.site.publish(subito_ad(11, "Ferrari F40 Maisto"))
        await self.mon.run_cycle("subito")
        await self.mon.run_cycle("subito")
        self.assertEqual([i.item_key for i, _, _ in self.notifier.sent], ["subito:10", "subito:11"])
        self.assertEqual(self.store.api_calls_today(), 0)

    async def test_group_intervals(self):
        add_old_keyword(self.store, "Ferrari F40")
        self.assertEqual(self.mon.group_budget("subito").effective, config.SUBITO_INTERVAL_SECONDS)
        self.store.interval = 30
        fast = self.mon.group_budget("ebay_fast")
        self.assertGreaterEqual(fast.effective, config.MIN_INTERVAL_SECONDS)

    async def test_block_pauses_only_subito_and_alerts(self):
        add_old_keyword(self.store, "Ferrari F40")
        self.site.status = 429
        await self.mon.run_cycle()
        self.assertTrue(self.mon.is_paused_by_quota(self.mon.sources["subito"]))
        self.assertFalse(self.mon.is_paused_by_quota(self.ebay))
        self.assertEqual(self.ebay.calls, 1)
        self.assertEqual(len(self.notifier.alerts), 1)
        self.assertIn("Subito", self.notifier.alerts[0])

    async def test_subito_can_be_switched_off(self):
        add_old_keyword(self.store, "Ferrari F40")
        self.store.toggle_market("subito")
        await self.mon.run_cycle()
        self.assertEqual(self.site.calls, [])
        self.assertEqual(self.ebay.calls, 1)


NOT_EBAY = ["subito", "marktplaats", "2dehands", "kleinanzeigen", "gumtree_uk", "willhaben", "ricardo", "catawiki",
            "vinted", "bazos", "aukro", "sbazar", "ferrarichat", "ferrarista", "ferrarichat_ads"]


class GroupsTest(unittest.TestCase):
    def test_every_ebay_market_has_a_group(self):
        from sources.registry import ebay_group_of
        grouped = {m for info in config.EBAY_GROUPS.values() for m in info["markets"]}
        self.assertEqual(grouped, set(config.EBAY_MARKETS))
        self.assertEqual(ebay_group_of("EBAY_GB"), "ebay_fast")
        self.assertEqual(ebay_group_of("EBAY_US"), "ebay_slow")
        self.assertAlmostEqual(sum(g["quota_share"] for g in config.EBAY_GROUPS.values()), 1.0)

    def test_registry_builds_subito_without_ebay_keys(self):
        from sources.registry import build_sources
        with patch_config(EBAY_CLIENT_ID="", EBAY_CLIENT_SECRET=""):
            built = build_sources(httpx.AsyncClient())
        self.assertEqual(list(built.sources), NOT_EBAY)
        self.assertEqual(len(built.clients), len(NOT_EBAY))
        self.assertTrue(built.ebay_missing_credentials)

    def test_registry_builds_all(self):
        from sources.registry import build_sources
        with patch_config(EBAY_CLIENT_ID="id", EBAY_CLIENT_SECRET="secret"):
            built = build_sources(httpx.AsyncClient())
        self.assertEqual(len(built.sources), len(config.EBAY_MARKETS) + len(NOT_EBAY))
        self.assertEqual(built.sources["EBAY_IT"].group, "ebay_fast")
        self.assertEqual(built.sources["subito"].group, "subito")


class RunForeverGroupsTest(unittest.IsolatedAsyncioTestCase):
    async def test_each_group_has_its_own_loop(self):
        import asyncio
        with patch_config():
            store = temp_storage()
            add_old_keyword(store, "Ferrari F40")
            site = FakeSubito([subito_ad(10, "Ferrari F40")])
            ebay = FakeSource("EBAY_IT")
            ebay.group = "ebay_fast"
            mon = Monitor(store, FakeNotifier(), {"subito": SubitoSource(site.client()), "EBAY_IT": ebay})
            task = asyncio.create_task(mon.run_forever())
            await asyncio.sleep(0.3)
            self.assertEqual(ebay.calls, 1)
            self.assertEqual(len(site.calls), 1)
            self.assertEqual(set(mon.next_cycle_by_group), {"subito", "ebay_fast"})
            self.assertGreater(mon.next_cycle_by_group["subito"], time.time() + 50)
            mon.request_stop()
            await asyncio.wait_for(task, timeout=2)


class SilentFailureTest(unittest.IsolatedAsyncioTestCase):
    async def test_unreadable_ads_are_an_error_not_silence(self):
        site = FakeSubito([{"urn": "x", "titolo": "nuovo formato"}])
        with self.assertRaises(SourceError):
            await SubitoSource(site.client()).fetch([KW("ferrari")])

    async def test_empty_list_with_results_is_an_error(self):
        site = FakeSubito()
        site.body = '{"count_all": 40, "ads": []}'
        with self.assertRaises(SourceError):
            await SubitoSource(site.client()).fetch([KW("ferrari")])

    async def test_no_results_at_all_is_fine(self):
        site = FakeSubito()
        res = await SubitoSource(site.client()).fetch([KW("parola che non esiste")])
        self.assertEqual(res.listings, [])
