import unittest
from datetime import datetime, timedelta, timezone

import httpx

import config
from monitor import Monitor
from sources import QuotaExceeded, SourceError
from sources.common import FirstSeenClock
from sources.gumtree import GumtreeSource, parse_age
from sources.gumtree import parse_page as gt_parse_page
from sources.kleinanzeigen import KleinanzeigenSource, parse_date, parse_page, parse_price, search_url
from sources.marktplaats import MarktplaatsSource
from sources.olx import OlxSource
from tests.helpers import FakeNotifier, add_old_keyword, patch_config, temp_storage


class KW:
    def __init__(self, term):
        self.term = term


def mock_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def mp_item(item_id, title, cents=4500, kind="FIXED", top="NONE"):
    return {
        "itemId": item_id, "title": title, "vipUrl": f"/v/hobby/modelauto/{item_id}-x",
        "priceInfo": {"priceCents": cents, "priceType": kind}, "date": "Vandaag",
        "location": {"cityName": "Utrecht"}, "sellerInformation": {"sellerId": 7},
        "pictures": [{"extraExtraLargeUrl": f"https://images.marktplaats.com/{item_id}?rule=ecg_mp_eps$_85.jpg"}],
        "priorityProduct": top,
    }


class MarktplaatsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.patcher = patch_config()
        self.patcher.start()
        self.items = [mp_item("m1", "Ferrari F40 1:18"), mp_item("m2", "Ferrari F40 Bburago", kind="MIN_BID")]
        self.calls = []

        def handler(request):
            self.calls.append(request)
            return httpx.Response(200, json={"listings": list(self.items), "totalResultCount": len(self.items)})

        self.src = MarktplaatsSource("2dehands", mock_client(handler))

    async def asyncTearDown(self):
        self.patcher.stop()

    async def test_fields_and_request(self):
        res = await self.src.fetch([KW("ferrari f40")])
        item = res.listings[0]
        self.assertEqual(item.item_key, "2dehands:m1")
        self.assertEqual(item.url, "https://www.2dehands.be/v/hobby/modelauto/m1-x")
        self.assertEqual((item.price, item.currency, item.location), (45.0, "EUR", "Utrecht"))
        self.assertTrue(res.listings[1].is_auction)
        params = dict(self.calls[0].url.params)
        self.assertEqual((params["sortBy"], params["sortOrder"], params["query"]),
                         ("SORT_INDEX", "DECREASING", "ferrari f40"))
        self.assertEqual(self.calls[0].url.host, "www.2dehands.be")

    async def test_first_read_is_old_then_new_ids_are_now(self):
        first = await self.src.fetch([KW("ferrari f40")])
        self.assertTrue(all(x.created_at == FirstSeenClock.OLD for x in first.listings))
        self.items.insert(0, mp_item("m3", "Ferrari F40 nuova", top="DAGTOPPER"))
        second = await self.src.fetch([KW("ferrari f40")])
        dates = {x.item_key: x.created_at for x in second.listings}
        self.assertGreater(dates["2dehands:m3"], datetime.now(timezone.utc) - timedelta(minutes=1))
        self.assertEqual(dates["2dehands:m1"], FirstSeenClock.OLD)

    async def test_bid_without_price(self):
        self.items = [mp_item("m9", "Ferrari F40", cents=0, kind="FAST_BID")]
        item = (await self.src.fetch([KW("x")])).listings[0]
        self.assertIsNone(item.price)

    async def test_changed_format(self):
        self.items = [{"id": "x", "naam": "nuovo formato"}]
        with self.assertRaises(SourceError):
            await self.src.fetch([KW("x")])


def olx_item(item_id, title, minutes_ago=5, top=False, price=99):
    created = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
    return {
        "id": item_id, "title": title, "url": f"https://www.olx.pl/d/oferta/x-ID{item_id}.html?reason=x",
        "created_time": created, "last_refresh_time": created, "promotion": {"top_ad": top},
        "params": [{"key": "price", "value": {"value": price, "currency": "PLN", "arranged": False}}],
        "photos": [{"link": "https://ireland.apollo.olxcdn.com:443/v1/files/abc/image;s={width}x{height}",
                    "width": 750, "height": 1000}],
        "location": {"city": {"name": "Kraków"}}, "user": {"id": 5},
    }


class OlxTest(unittest.IsolatedAsyncioTestCase):
    async def test_fields(self):
        with patch_config():
            calls = []

            def handler(request):
                calls.append(dict(request.url.params))
                return httpx.Response(200, json={"data": [olx_item(1, "Ferrari F40 Burago")]})

            res = await OlxSource(mock_client(handler)).fetch([KW("ferrari f40")])
        item = res.listings[0]
        self.assertEqual((item.item_key, item.price, item.currency, item.location), ("olx:1", 99.0, "PLN", "Kraków"))
        self.assertEqual(item.url, "https://www.olx.pl/d/oferta/x-ID1.html")
        self.assertTrue(item.images[0].endswith("image;s=750x1000"))
        self.assertEqual(calls[0]["sort_by"], "created_at:desc")

    async def test_block(self):
        with patch_config():
            src = OlxSource(mock_client(lambda r: httpx.Response(403, text="no")))
            with self.assertRaises(QuotaExceeded):
                await src.fetch([KW("x")])


KA_ARTICLE = """
<li><article class="flex justify-between p-medium" data-adid="{id}" data-href="/s-anzeige/x/{id}-23-5870">
<div><script type="application/ld+json">{{"title":"{title}","description":"Preis 50 € fest, PLZ 12345 Berlin",
"contentUrl":"https://img.kleinanzeigen.de/api/v1/prod-ads/images/ef/{id}?rule=$_59.AUTO","@type":"ImageObject"}}</script>
<a href="/s-anzeige/x/{id}-23-5870"><img src="https://img.kleinanzeigen.de/x?rule=$_2.AUTO"></a></div>
<div><div><span>91757 Treuchtlingen</span></div><div>{when}</div>
<h2><a href="/s-anzeige/x/{id}-23-5870">{title}</a></h2><p>Beschreibung</p>
<p>{price}</p><span>Versand möglich</span></div></article></li>
"""


def ka_page(*articles):
    return "<!DOCTYPE html><html><body><ul>" + "".join(KA_ARTICLE.format(**a) for a in articles) + "</ul></body></html>"


class KleinanzeigenTest(unittest.IsolatedAsyncioTestCase):
    def test_url(self):
        self.assertEqual(search_url("Ferrari F40"), "https://www.kleinanzeigen.de/s-sortierung:neueste/ferrari-f40/k0")
        self.assertEqual(search_url("Märklin  H0"), "https://www.kleinanzeigen.de/s-sortierung:neueste/m%C3%A4rklin-h0/k0")

    def test_price_and_date(self):
        self.assertEqual(parse_price("12 € VB"), 12.0)
        self.assertEqual(parse_price("9.990 €"), 9990.0)
        self.assertEqual(parse_price("1.250,50 €"), 1250.5)
        self.assertIsNone(parse_price("VB\nVersand möglich"))
        now = datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc)
        self.assertEqual(parse_date("x\nHeute, 15:49\n", now).astimezone(timezone.utc).hour, 14)
        self.assertEqual(parse_date("Gestern, 10:00", now).day, 5)
        self.assertEqual(parse_date("03.12.2026", now).day, 3)

    def test_parse_page_ignores_text_inside_the_json(self):
        html = ka_page({"id": "111", "title": "Ferrari F40 Modell", "when": "Heute, 15:49", "price": "VB"})
        count, listings = parse_page(html)
        item = listings[0]
        self.assertEqual(count, 1)
        self.assertEqual((item.item_key, item.title), ("kleinanzeigen:111", "Ferrari F40 Modell"))
        self.assertIsNone(item.price)
        self.assertEqual(item.location, "91757 Treuchtlingen")
        self.assertEqual(item.url, "https://www.kleinanzeigen.de/s-anzeige/x/111-23-5870")
        self.assertIn("$_59.AUTO", item.images[0])

    async def test_fetch_and_empty_results(self):
        pages = {"ferrari": ka_page({"id": "1", "title": "Ferrari F40", "when": "Heute, 12:00", "price": "8 €"}),
                 "nix": "<html><body>Es wurden keine Ergebnisse gefunden</body></html>"}

        def handler(request):
            key = "nix" if "nix" in request.url.path else "ferrari"
            return httpx.Response(200, text=pages[key], headers={"content-type": "text/html"})

        with patch_config():
            src = KleinanzeigenSource(mock_client(handler))
            res = await src.fetch([KW("ferrari"), KW("nix")])
        self.assertEqual([x.price for x in res.listings], [8.0])

    async def test_block_page_is_an_error(self):
        def handler(request):
            return httpx.Response(200, text="<html><body>Bitte warten...</body></html>")

        with patch_config():
            with self.assertRaises(SourceError):
                await KleinanzeigenSource(mock_client(handler)).fetch([KW("ferrari")])


GT_TILE = """<div data-q="search-result"><a data-q="search-result-anchor" href="/p/cars/ferrari-f40/{id}">
<article><figure><img alt="x" src="https://img.gumtree.com/abc/{id}/86"></figure>
<h2 data-q="tile-title">{name}</h2><div data-q="tile-location">{loc}</div><div data-q="tile-price">£1</div></article></a></div>"""


def gt_page(items, with_data=True):
    tiles = "".join(GT_TILE.format(**i) for i in items)
    data = ""
    if with_data:
        details = [{"position": n, "age": i["age"], "id": int(i["id"]), "location": i["loc"], "name": i["name"],
                    "price": i["pennies"] // 100, "pricePennies": i["pennies"], "promotions": []}
                   for n, i in enumerate(items)]
        import json
        data = '<script>window.dataLayer=[{"requestId":"x","listListingDetails":' + json.dumps(details) + ',"other":1}];</script>'
    return "<!DOCTYPE html><html><head>" + data + "</head><body>" + tiles + "</body></html>"


GT_ITEMS = [
    {"id": "1805506528", "name": "Ferrari F40 book", "loc": "Richmond, London", "age": "15 mins", "pennies": 119900},
    {"id": "1495494636", "name": "Owners manual F40", "loc": "Southfields, London", "age": "6 days", "pennies": 0},
]


class GumtreeTest(unittest.IsolatedAsyncioTestCase):
    def test_age(self):
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(parse_age("15 mins", now), (now - timedelta(minutes=15), True))
        self.assertEqual(parse_age("2 hours", now), (now - timedelta(hours=2), True))
        self.assertEqual(parse_age("6 days", now), (now - timedelta(days=6), False))
        self.assertEqual(parse_age("Just now", now), (now, True))
        self.assertEqual(parse_age("boh", now), (None, False))

    def test_parse_page(self):
        count, items, ok = gt_parse_page(gt_page(GT_ITEMS))
        self.assertTrue(ok)
        self.assertEqual((count, len(items)), (2, 2))
        first, second = items
        self.assertEqual(first.item_key, "gumtree_uk:1805506528")
        self.assertEqual(first.url, "https://www.gumtree.com/p/cars/ferrari-f40/1805506528")
        self.assertEqual((first.price, first.currency, first.location), (1199.0, "GBP", "Richmond, London"))
        self.assertEqual(first.images, ["https://img.gumtree.com/abc/1805506528/86"])
        self.assertTrue(first.date_known)
        self.assertIsNone(second.price)
        self.assertFalse(second.date_known)

    async def test_suggestions_are_not_results(self):
        def box(items):
            return '<div data-q="nearby-results">' + "".join(GT_TILE.format(**i) for i in items) + "</div></body>"
        nothing = gt_page([]).replace("</body>", box(GT_ITEMS))
        some = gt_page(GT_ITEMS[:1]).replace("</body>", box(GT_ITEMS[1:]))
        broken = nothing.replace("<body>", "<body>" + GT_TILE.format(**GT_ITEMS[0]))  # scheda vera ma senza dati
        with patch_config():
            def read(page):
                return GumtreeSource(mock_client(lambda r: httpx.Response(200, text=page))).fetch([KW("f355")])
            self.assertEqual((await read(nothing)).listings, [])
            self.assertEqual([x.title for x in (await read(some)).listings], ["Ferrari F40 book"])
            with self.assertRaises(SourceError):
                await read(broken)

    async def test_fetch_request_and_errors(self):
        seen = []

        def handler(request):
            seen.append(request.url)
            return httpx.Response(200, text=gt_page(GT_ITEMS))
        with patch_config():
            res = await GumtreeSource(mock_client(handler)).fetch([KW("ferrari f40")])
        self.assertEqual(len(res.listings), 2)
        self.assertEqual(seen[0].params["q"], "ferrari f40")
        self.assertEqual(seen[0].params["sort"], "date")
        with patch_config():
            empty = await GumtreeSource(mock_client(lambda r: httpx.Response(200, text=gt_page([])))).fetch([KW("x")])
        self.assertEqual(empty.listings, [])
        with patch_config():
            with self.assertRaises(SourceError):
                await GumtreeSource(mock_client(
                    lambda r: httpx.Response(200, text=gt_page(GT_ITEMS, with_data=False)))).fetch([KW("x")])
            with self.assertRaises(QuotaExceeded):
                await GumtreeSource(mock_client(lambda r: httpx.Response(403, text="no"))).fetch([KW("x")])


class StaggerTest(unittest.IsolatedAsyncioTestCase):
    async def test_searches_for_several_words_do_not_start_together(self):
        import time as _time
        starts = []

        def handler(request):
            starts.append(_time.monotonic())
            return httpx.Response(200, text=gt_page([]))
        with patch_config(REQUEST_STAGGER_SECONDS=(0.05, 0.05)):
            await GumtreeSource(mock_client(handler)).fetch([KW("a"), KW("b"), KW("c")])
        starts.sort()
        self.assertGreaterEqual(starts[1] - starts[0], 0.04)
        self.assertGreaterEqual(starts[2] - starts[0], 0.09)


class GroupIntervalsTest(unittest.TestCase):
    def test_every_new_source_has_its_rhythm(self):
        from monitor import group_settings
        for group, seconds in (("marktplaats", 120), ("olx", 120), ("kleinanzeigen", 300), ("gumtree_uk", 300), ("subito", 60)):
            self.assertEqual(group_settings(group), (seconds, 1.0))


class EndToEndTest(unittest.IsolatedAsyncioTestCase):
    async def test_marktplaats_notifies_only_new_ids_after_first_read(self):
        with patch_config():
            store = temp_storage()
            add_old_keyword(store, "Ferrari F40")
            items = [mp_item("m1", "Ferrari F40 vecchia")]
            src = MarktplaatsSource("marktplaats", mock_client(lambda r: httpx.Response(200, json={"listings": items})))
            notifier = FakeNotifier()
            mon = Monitor(store, notifier, {"marktplaats": src})
            await mon.run_cycle("marktplaats")
            self.assertEqual(notifier.sent, [])
            items.insert(0, mp_item("m2", "Ferrari F40 nuova"))
            await mon.run_cycle("marktplaats")
            self.assertEqual([i.item_key for i, _, _ in notifier.sent], ["marktplaats:m2"])
            self.assertEqual(notifier.sent[0][0].location, "Utrecht")
