"""Fonti aggiunte il 2026-12-15. Le risposte sono finte ma copiano la forma di quelle vere."""

import json
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx

import config
from matching import Matcher
from models import Keyword, Listing
from monitor import Monitor
from notifier import format_listing
from sources import QuotaExceeded, SourceError, registry
from sources.aukro import AukroSource
from sources.bazos import BazosSource, split_title
from sources.catawiki import CatawikiSource
from sources.common import FirstSeenClock, SortedClock, json_after, next_stream
from sources.ebay import EbayAuth, EbaySource
from sources.ricardo import RicardoSource
from sources.ferrarichat_ads import FerrariChatAdsSource
from sources.forum import ForumSource, find_price, is_wanted, model_aliases, parse_invision, parse_xenforo
from sources.rss import parse_feed
from sources.sbazar import SbazarSource
from sources.vinted import VintedSource
from sources.willhaben import WillhabenSource
from tests.helpers import FakeEbay, FakeNotifier, add_old_keyword, ebay_item, patch_config, temp_storage


class KW:
    def __init__(self, term):
        self.term = term


TERM = [KW("ferrari f40")]
RECENT = datetime.now(timezone.utc) - timedelta(minutes=1)


def flight(payload: str) -> str:
    """Pagina Next.js "nuova": il testo è spezzato in due pezzi, come fanno i siti veri."""
    half = len(payload) // 2
    parts = "".join(f"<script>self.__next_f.push([1,{json.dumps(p)}])</script>" for p in (payload[:half], payload[half:]))
    return f"<html><body>{parts}</body></html>"


def willhaben_page(ads):
    data = {"props": {"pageProps": {"searchResult": {"advertSummaryList": {"advertSummary": ads}}}}}
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></html>'


def willhaben_ad(ad_id="1", title="Bburago Ferrari F40 1/24", **extra):
    values = {"HEADING": title, "PRICE/AMOUNT": "25.0", "PUBLISHED": "1797336870000",
              "PUBLISHED_String": "2026-12-15T13:14:30Z", "SEO_URL": f"kaufen-und-verkaufen/d/x-{ad_id}/",
              "LOCATION": "Baden", "ORGID": "99", **extra}
    return {"id": ad_id, "description": title,
            "attributes": {"attribute": [{"name": k, "values": [v]} for k, v in values.items()]},
            "advertImageList": {"advertImage": [{"referenceImageUrl": f"https://cache.willhaben.at/{ad_id}.jpg"}]}}


def ricardo_page(items):
    return flight('x:["$",{"results":{"articles":' + json.dumps(items) + ',"totalArticlesCount":2}}]')


def ricardo_item(item_id="10", **extra):
    return {"id": item_id, "title": "Ferrari F40  1:43", "image": "https://img.ricardostatic.ch/images/a/t_265x200/b",
            "hasBuyNow": True, "hasAuction": False, "buyNowPrice": 30.5, "bidPrice": None, "bidsCount": 0,
            "startDate": "2026-12-15T07:16:00Z", "creationDate": "2026-12-15T07:10:00Z", "sellerId": "4",
            "shipping": [{"key": "get_by_buyer", "city": "Muri AG"}], **extra}


def vinted_page(items):
    entries = [{"id": i["id"], "productItem": i} for i in items]
    return flight('x:["$",{"items":{"items":' + json.dumps(entries) + ',"pagination":{}}}]')


def vinted_item(item_id, title="Ferrari F40 Burago"):
    return {"id": item_id, "title": title, "url": f"/items/{item_id}-ferrari", "user": {"id": 5},
            "price": {"amount": "7.00", "currencyCode": "EUR"}, "photos": [{"url": f"https://images1.vinted.net/{item_id}.webp"}]}


def aukro_page(items, sort="startingTime"):
    state = {"aukCache": {"altro": {"b": {}}, "POST/api/offers/searchItemsCommon?x": {
        "b": {"content": items, "resultReport": {"sort": sort}}}}}
    return f'<html><script id="ng-state" type="application/json">{json.dumps(state)}</script></html>'


def aukro_item(item_id=7, **extra):
    return {"itemId": item_id, "itemName": "LEGO Ferrari F40", "seoUrl": "lego-ferrari-f40", "auction": True,
            "buyNowActive": False, "buyNowPrice": {"amount": 0, "currency": "CZK"}, "price": {"amount": 579, "currency": "CZK"},
            "titleImageUrl": "https://cdn.aukro.cz/images/sk1/thumbnail/a.jpeg", "buyersCountRelative": 7,
            "startingTime": "2026-12-14T22:21:00.132+01:00", "sellerLogin": "m", "location": "Praha", **extra}


def rss(*items, doctype=""):
    body = "".join(f"<item><title>{t}</title><link>{u}</link><description><![CDATA[{d}]]></description>"
                   f"<pubDate>{p}</pubDate></item>" for t, u, d, p in items)
    return f'<?xml version="1.0" encoding="utf-8"?>\n{doctype}<rss version="2.0"><channel><title>x</title>{body}</channel></rss>'


PUB = "Tue, 15 Dec 2026 15:51:34 +0100"


class SourceCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.patcher = patch_config(REQUEST_STAGGER_SECONDS=(0, 0))
        self.patcher.start()
        self.calls, self.body, self.status = [], "", 200

    async def asyncTearDown(self):
        self.patcher.stop()

    def client(self):
        def handler(request):
            self.calls.append(request)
            if isinstance(self.body, (dict, list)):
                return httpx.Response(self.status, json=self.body)
            return httpx.Response(self.status, text=self.body)
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def read(self, src):
        return (await src.fetch(TERM)).listings


class WillhabenTest(SourceCase):
    async def test_fields(self):
        self.body = willhaben_page([willhaben_ad()])
        item = (await self.read(WillhabenSource(self.client())))[0]
        self.assertEqual((item.item_key, item.price, item.currency), ("willhaben:1", 25.0, "EUR"))
        self.assertEqual(item.url, "https://www.willhaben.at/iad/kaufen-und-verkaufen/d/x-1/")
        self.assertEqual(item.images, ["https://cache.willhaben.at/1.jpg"])
        # Usa i millisecondi, non la stringa che finge di essere UTC.
        self.assertEqual(item.created_at, datetime(2026, 12, 15, 12, 14, 30, tzinfo=timezone.utc))
        self.assertEqual(dict(self.calls[0].url.params), {"keyword": "ferrari f40", "sort": "1"})

    async def test_no_price_and_no_results(self):
        self.body = willhaben_page([willhaben_ad(**{"PRICE/AMOUNT": ""})])
        src = WillhabenSource(self.client())
        self.assertIsNone((await self.read(src))[0].price)
        self.body = willhaben_page([])
        self.assertEqual(await self.read(src), [])


class RicardoTest(SourceCase):
    async def test_fields(self):
        self.body = ricardo_page([ricardo_item(), ricardo_item("11", hasBuyNow=False, hasAuction=True, bidPrice=9, bidsCount=2)])
        buy, auction = await self.read(RicardoSource(self.client()))
        self.assertEqual((buy.item_key, buy.title, buy.price, buy.currency), ("ricardo:10", "Ferrari F40 1:43", 30.5, "CHF"))
        self.assertEqual((buy.url, buy.location), ("https://www.ricardo.ch/de/a/10/", "Muri AG"))
        self.assertIn("/t_1000x750/", buy.images[0])
        self.assertEqual((auction.price, auction.is_auction, auction.bid_count), (9.0, True, 2))
        self.assertEqual(self.calls[0].url.raw_path, b"/de/s/ferrari%20f40?sort=newest")

    async def test_relisted_item_keeps_the_old_date(self):
        self.body = ricardo_page([ricardo_item(creationDate="2026-09-28T13:58:00Z")])
        self.assertEqual((await self.read(RicardoSource(self.client())))[0].created_at.month, 9)

    async def test_404_means_no_results(self):
        self.status = 404
        self.assertEqual(await self.read(RicardoSource(self.client())), [])


class CatawikiTest(SourceCase):
    async def test_fields(self):
        self.body = {"total": 1, "lots": [{"id": 5, "title": "Ferrari F40", "url": "https://www.catawiki.com/en/l/5-x",
                                           "originalImageUrl": "https://assets/x.jpg",
                                           "biddingStartTime": "2026-12-12T11:00:00+00:00"}]}
        item = (await self.read(CatawikiSource(self.client())))[0]
        self.assertEqual((item.item_key, item.url), ("catawiki:5", "https://www.catawiki.com/it/l/5-x"))
        self.assertTrue(item.is_auction)
        self.assertEqual(item.price_text, "n.d.")
        self.assertEqual(item.created_at, datetime(2026, 12, 12, 11, tzinfo=timezone.utc))


class VintedTest(SourceCase):
    async def test_fields(self):
        self.body = vinted_page([vinted_item(3)])
        item = (await self.read(VintedSource(self.client())))[0]
        self.assertEqual((item.item_key, item.price, item.url), ("vinted:3", 7.0, "https://www.vinted.it/items/3-ferrari"))
        self.assertFalse(item.date_known)
        self.assertEqual(dict(self.calls[0].url.params), {"search_text": "ferrari f40", "order": "newest_first"})

    async def test_new_on_top_is_new_but_tail_is_old(self):
        src = VintedSource(self.client())
        self.body = vinted_page([vinted_item(i) for i in (30, 29, 28)])
        self.assertTrue(all(x.created_at == FirstSeenClock.OLD for x in await self.read(src)))
        # Esce il 31, il 29 viene venduto e in fondo risale il vecchio 27.
        self.body = vinted_page([vinted_item(i) for i in (31, 30, 28, 27)])
        dates = {x.item_key: x.created_at for x in await self.read(src)}
        self.assertGreater(dates["vinted:31"], RECENT)
        self.assertEqual(dates["vinted:27"], FirstSeenClock.OLD)

    async def test_no_results(self):
        self.body = vinted_page([])
        self.assertEqual(await self.read(VintedSource(self.client())), [])


class AukroTest(SourceCase):
    async def test_fields(self):
        self.body = aukro_page([aukro_item(), aukro_item(8, buyNowActive=True, buyNowPrice={"amount": 600, "currency": "CZK"})])
        auction, buy = await self.read(AukroSource(self.client()))
        self.assertEqual((auction.price_text, auction.item_key), ("579,00 CZK (asta, 7 offerte)", "aukro:7"))
        self.assertEqual((buy.price, buy.is_auction, buy.url), (600.0, False, "https://aukro.cz/lego-ferrari-f40-8"))
        self.assertIn("/730x548/", buy.images[0])
        self.assertEqual(self.calls[0].url.params["sort"], "startingTime:DESC")


class SbazarTest(SourceCase):
    async def test_fields(self):
        self.body = {"results": [{"id": 9, "name": "Ferrari F40", "seo_name": "9-ferrari-f40", "price": 300,
                                  "create_date": "2026-12-11T21:48:38", "locality": {"municipality": "Most"}, "user": {"id": 1}},
                                 {"id": 10, "name": "Ferrari F40 b", "seo_name": "10-x", "price": 0, "create_date": None}]}
        first, second = await self.read(SbazarSource(self.client()))
        self.assertEqual((first.url, first.price_text), ("https://www.sbazar.cz/inzerat/9-ferrari-f40", "300,00 CZK"))
        self.assertEqual(first.created_at.utcoffset(), timedelta(hours=1))
        self.assertIsNone(second.price)


class BazosTest(SourceCase):
    def test_split_title(self):
        self.assertEqual(split_title("BMW M1 1:18 werk83: 1 400"), ("BMW M1 1:18 werk83", 1400.0))
        self.assertEqual(split_title("Ferrari F40: Dohodou"), ("Ferrari F40", None))
        self.assertEqual(split_title("Ferrari: modely a knihy"), ("Ferrari: modely a knihy", None))

    async def test_fields(self):
        self.body = rss(("LEGO Ferrari F40: 399", "https://deti.bazos.cz/inzerat/227794763/lego.php",
                         '<img src="https://www.bazos.cz/img/1/763/227794763.jpg" />testo', PUB))
        item = (await self.read(BazosSource(self.client())))[0]
        self.assertEqual((item.item_key, item.title, item.price), ("bazos:227794763", "LEGO Ferrari F40", 399.0))
        self.assertEqual(item.images, ["https://www.bazos.cz/img/1/763/227794763.jpg"])
        self.assertEqual(item.created_at.hour, 15)

    async def test_no_results(self):
        self.body = rss()
        self.assertEqual(await self.read(BazosSource(self.client())), [])


def fc_post(post_id, author, when, body, date=None):
    date = date or f'<abbr class="DateTime" data-time="{int(when.timestamp())}">x</abbr>'
    return (f'<li id="post-{post_id}" class="message" data-author="{author}"><div class="messageMeta">{date}</div>'
            f'<article><blockquote class="messageText">{body}<div class="messageTextEndMarker">&nbsp;</div></blockquote></article></li>')


def fc_page(*posts):
    return '<h1><span class="prefix">For Sale</span> titolo</h1><ol>' + "".join(posts) + "</ol>"


INVISION = """
<ul class="ipsPagination"><li class="ipsPagination_last"><a href="https://www.ferrarista.club/t/?page=3">x</a></li></ul>
<article id="elComment_10"><h3 class="cAuthorPane_author"><strong>Olivier</strong></h3>
<div class="ipsComment_meta"><time datetime="2026-12-12T08:49:13Z">x</time></div>
<div data-role="commentContent"><p>Vends <b>F40</b></p><p>Prix : 900&nbsp;000 €</p>
<a class="ipsAttachLink ipsAttachLink_image" href="https://www.ferrarista.club/u/a-full.jpg"><img class="ipsImage" src="https://www.ferrarista.club/u/a.jpg"></a></div></article>
<article id="elComment_11"><h3 class="cAuthorPane_author"><strong>Bob</strong></h3>
<div class="ipsComment_meta"><time datetime="2026-12-13T08:49:13Z">x</time></div>
<div data-role="commentContent"><blockquote class="ipsQuote">Vends F40 <img class="ipsImage" src="https://www.ferrarista.club/u/a.jpg"></blockquote><p>Belle</p></div></article>
"""


class ForumSite:
    """FerrariChat finto: lo stesso feed per tutte le sezioni, più le pagine delle discussioni."""

    def __init__(self, case, now):
        self.case, self.feed, self.pages, self.opened = case, [], {}, []

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    def handle(self, request):
        if "/threads/" in request.url.path:
            thread = int(request.url.path.rstrip("/").rsplit(".", 1)[1])
            self.opened.append(thread)
            page = self.pages[thread]
            return page if isinstance(page, httpx.Response) else httpx.Response(200, text=page)
        return httpx.Response(200, text=rss(*(
            (title, f"https://www.ferrarichat.com/forum/threads/x.{i}/", text, format_datetime(when))
            for title, i, text, when in self.feed)))


def fast_forum(**extra):
    sites = {**config.RSS_SITES, "ferrarichat": {**config.RSS_SITES["ferrarichat"],
                                                 "feeds": config.RSS_SITES["ferrarichat"]["feeds"][:1]}}
    return patch_config(FORUM_PAGE_PAUSE_SECONDS=(0, 0), RSS_SITES=sites, **extra)


class ForumTest(SourceCase):
    def fc(self, *ids):
        return rss(*((f"F40 wheels {i}", f"https://www.ferrarichat.com/forum/threads/f40-wheels.{i}/", "", PUB) for i in ids))

    async def test_ferrarichat_bumped_thread_is_not_new(self):
        src = ForumSource("ferrarichat", self.client())
        self.body = self.fc(100, 98)
        with patch_config(FORUM_MAX_PAGES_PER_CYCLE=0):  # qui si provano solo i feed
            first = await self.read(src)
        self.assertEqual(len(self.calls), len(config.RSS_SITES["ferrarichat"]["feeds"]))
        self.assertEqual(src.requests_per_cycle(TERM * 3), len(self.calls))
        self.assertTrue(all(x.created_at == FirstSeenClock.OLD for x in first))
        self.assertTrue(first[0].title.endswith("[Ferrari in vendita]"))
        self.body = self.fc(101, 100, 50)  # 50 è una vecchia discussione tornata in cima
        dates = {x.item_key: x.created_at for x in await self.read(src)}
        self.assertGreater(dates["ferrarichat:101"], RECENT)
        self.assertEqual(dates["ferrarichat:50"], FirstSeenClock.OLD)
        again = {x.item_key: x.created_at for x in await self.read(src)}
        self.assertEqual(again["ferrarichat:101"], dates["ferrarichat:101"])

    async def test_ferrarista_uses_feed_date(self):
        self.body = rss(("F355 GTS", "https://www.ferrarista.club/ferrari-forum/forums/topic/23858-f355/", "", PUB))
        item = (await self.read(ForumSource("ferrarista", self.client())))[0]
        self.assertEqual((item.item_key, item.created_at.hour), ("ferrarista:23858", 15))

    async def test_ferrarichat_opens_only_matching_threads_and_reports_replies(self):
        now = datetime.now(timezone.utc)
        site = ForumSite(self, now)
        src = ForumSource("ferrarichat", site.client())
        site.feed = [("F355 bushings", 200, "Full set for the 355", now), ("Dino parts", 201, "Nothing else", now)]
        site.pages[200] = fc_page(fc_post(1, "Ken", now, 'Full set for the F355.<br />Asking <b>$3k</b>.'))
        with fast_forum():
            first = {x.item_key: x for x in (await src.fetch([KW("f355")])).listings}
            self.assertEqual(site.opened, [200])  # la discussione Dino non viene mai aperta
            main = first["ferrarichat:200"]
            self.assertEqual((main.price, main.currency), (3000.0, "USD"))
            self.assertTrue(main.title.startswith("For Sale: F355 bushings"))
            self.assertTrue(main.date_known)
            self.assertIn("Asking $3k.", main.excerpt)
            await src.fetch([KW("f355")])
            self.assertEqual(site.opened, [200])  # niente di nuovo nel feed: non si riapre

            later = now + timedelta(minutes=10)
            site.feed[0] = ("F355 bushings", 200, "Full set for the 355", later)
            quote = '<div class="bbCodeBlock bbCodeQuote"><blockquote>Asking $3k</blockquote></div>'
            site.pages[200] = fc_page(fc_post(1, "Ken", now, "Full set. Asking $3k."), fc_post(2, "Bob", later, "Still there?"),
                                      fc_post(3, "Ken", later, quote + "Price dropped: $2,500"))
            updates = [x for x in (await src.fetch([KW("f355")])).listings if x.header]
        self.assertEqual([(x.item_key, x.header, x.price) for x in updates],
                         [("ferrarichat:200#r3", "2 risposte nuove", 2500.0)])
        self.assertEqual(updates[0].excerpt, "venditore: Price dropped: $2,500")
        self.assertEqual(updates[0].url, "https://www.ferrarichat.com/forum/posts/2/")

    async def test_after_a_stop_forums_recover_days_not_hours(self):
        now = datetime.now(timezone.utc)
        ago = lambda h: now - timedelta(hours=h)
        site = ForumSite(self, now)
        # 200 aperta a bot spento; 201 vecchia con una risposta a bot spento; 202 ferma da prima dello stop
        site.feed = [("F355 wheels", 200, "", ago(5)), ("F355 seats", 201, "", ago(6)), ("F355 book", 202, "", ago(30))]
        site.pages = {200: fc_page(fc_post(1, "Ken", ago(5), "Asking $3k")),
                      201: fc_page(fc_post(2, "Ken", ago(90), "x"), fc_post(3, "Bob", ago(30), "old"), fc_post(4, "Bob", ago(6), "new"))}
        for stopped_hours, expected in ((20, ["ferrarichat:200", "ferrarichat:201#r4"]), (1, [])):
            store, notifier = temp_storage(), FakeNotifier()
            add_old_keyword(store, "f355", hours_ago=500)
            store._set("last_active", ago(stopped_hours).timestamp())
            src = ForumSource("ferrarichat", site.client())
            with fast_forum():
                await Monitor(store, notifier, {src.id: src}).run_cycle("ferrarichat")
            self.assertEqual(sorted(x[0].item_key for x in notifier.sent), expected)
            if expected:
                self.assertEqual([x[0].header for x in notifier.sent if x[0].header], ["1 risposta nuova"])
        self.assertNotIn(202, site.opened)

    async def test_replies_can_be_switched_off(self):
        now = datetime.now(timezone.utc)
        site = ForumSite(self, now)
        site.feed = [("F355 bushings", 200, "", now)]
        site.pages[200] = fc_page(fc_post(1, "Ken", now - timedelta(days=9), "old"), fc_post(2, "Bob", now, "hi"))
        for enabled in (True, False):
            with fast_forum(FORUM_NOTIFY_REPLIES=enabled):
                found = (await ForumSource("ferrarichat", site.client()).fetch([KW("f355")])).listings
            self.assertEqual([x.header for x in found if x.header], ["1 risposta nuova"] if enabled else [])

    async def test_page_cap_per_cycle(self):
        now = datetime.now(timezone.utc)
        site = ForumSite(self, now)
        site.feed = [(f"F355 part {i}", i, "", now) for i in range(300, 305)]
        for i in range(300, 305):
            site.pages[i] = fc_page(fc_post(i, "Ken", now, "x"))
        src = ForumSource("ferrarichat", site.client())
        with fast_forum(FORUM_MAX_PAGES_PER_CYCLE=2):
            for expected in (2, 4, 5, 5):
                await src.fetch([KW("f355")])
                self.assertEqual(len(site.opened), expected)

    async def test_reserved_topic_is_skipped_but_challenge_pauses(self):
        now = datetime.now(timezone.utc)
        site = ForumSite(self, now)
        site.feed = [("F355 bushings", 200, "Asking $3k", now)]
        site.pages[200] = httpx.Response(403, text="vous n'avez pas la permission pour cela")
        src = ForumSource("ferrarichat", site.client())
        with fast_forum():
            item = [x for x in (await src.fetch([KW("f355")])).listings][0]
            self.assertEqual((item.price, item.excerpt), (None, "Asking $3k"))
            await src.fetch([KW("f355")])
            self.assertEqual(site.opened, [200])
            for reply in (httpx.Response(403, headers={"cf-mitigated": "challenge"}, text="x"),
                          httpx.Response(403, text="<title>Just a moment...</title>"), httpx.Response(429, text="x")):
                site.pages[200] = reply
                with self.assertRaises(QuotaExceeded):
                    await ForumSource("ferrarichat", site.client()).fetch([KW("f355")])

    async def test_unreadable_page_keeps_the_feed_and_gives_up_after_three(self):
        now = datetime.now(timezone.utc)
        site = ForumSite(self, now)
        site.feed = [("F355 bushings", 200, "", now)]
        site.pages[200] = httpx.Response(200, text="<html>tutto diverso</html>")
        src = ForumSource("ferrarichat", site.client())
        with fast_forum():
            for _ in range(5):
                self.assertEqual((await src.fetch([KW("f355")])).listings[0].item_key, "ferrarichat:200")
        self.assertEqual(len(site.opened), 3)

    def test_find_price(self):
        for text, expected in (
                ("Asking $3k.", (3000.0, "USD")), ("Prix : 150 000€", (150000.0, "EUR")), ("Tarif : 175 K€.", (175000.0, "EUR")),
                ("asking 415 euro", (415.0, "EUR")), ("Prix 179'000 CHF.", (179000.0, "CHF")), ("£1,100.50", (1100.5, "GBP")),
                ("These cost $24,000 new. Asking $15,000", (15000.0, "USD")),
                ("call 317-670-6397 $106,000.00", (106000.0, "USD")),  # numero di telefono prima del prezzo
                ("$557k MSRP", (None, "")), ("1 800 € de pièces\n109 000 € avec jantes", (None, "")),
                ("44,841 miles", (None, "")), ("", (None, ""))):
            with self.subTest(text):
                self.assertEqual(find_price(text), expected)

    def test_invision_page(self):
        page = parse_invision(INVISION, "https://www.ferrarista.club/")
        self.assertEqual([p.id for p in page.posts], [10, 11])
        self.assertEqual((page.posts[0].author, page.posts[0].text), ("Olivier", "Vends F40\nPrix : 900 000 €"))
        self.assertEqual(page.posts[0].images, ["https://www.ferrarista.club/u/a.jpg"])
        self.assertEqual((page.posts[1].text, page.posts[1].images), ("Belle", []))  # la citazione non conta
        self.assertEqual(page.last_page, "https://www.ferrarista.club/t/?page=3")

    def test_xenforo_last_page_and_old_date(self):
        nav = '<div class="PageNav" data-page="1" data-last="12" data-baseurl="threads/x.5/page-{{sentinel}}"></div>'
        old = '<span class="DateTime" title="Nov 29, 2026 at 5:00 PM">Nov 29</span>'
        page = parse_xenforo(nav + fc_page(fc_post(1, "Ken", None, "x", old)), "https://www.ferrarichat.com/forum/")
        self.assertEqual(page.last_page, "https://www.ferrarichat.com/forum/threads/x.5/page-12")
        self.assertEqual(page.posts[0].date.utcoffset(), timedelta(hours=-6))

    def test_matches_post_text_but_not_loose_letters(self):
        matcher = Matcher([Keyword(1, "ferrari f40", "ferrari f40", 0.0)], ["lego"])
        def item(title, text):
            return Listing("f", "F", "f:1", title, "u", text=text)
        self.assertIsNotNone(matcher.match_item(item("Magazine collection [Ferrari libri]", "including F40 issues")))
        self.assertIsNone(matcher.match_item(item("Collection [Ferrari libri]", "f stands for 40 issues")))
        self.assertIsNone(matcher.match_item(item("Lego [Ferrari]", "F40")))
        self.assertIsNone(matcher.match_item(item("Collection [Ferrari libri]", "")))

    def test_message_shows_header_and_shortened_text(self):
        text = format_listing(Listing("f", "F", "f:1", "T", "u", header="2 risposte nuove", excerpt="<b> " + "parola " * 200), "k")
        self.assertIn("<b>2 risposte nuove</b>", text)
        self.assertIn("Testo: &lt;b&gt; parola", text)
        self.assertLess(len(text), 1024)

    def test_web_page_instead_of_feed(self):
        with self.assertRaises(SourceError):
            parse_feed("x", "<!DOCTYPE html><html><title>Just a moment...</title></html>")


    def test_is_wanted(self):
        for title, text, expected in (
                ("Cherche jantes 360", "merci", True), ("Cherche jantes 360", "si quelqu'un vend...", True),
                ("Jantes F355", "Je suis à la recherche de jantes, pas à un prix fou", True),
                ("Vends jantes 360", "je cherche aussi un volant", False), ("Jantes 360", "Je vends, cherche échange", False),
                ("Pièces F355", "une paire de collecteurs", False)):
            with self.subTest(title):
                self.assertEqual(is_wanted(title, text), expected)

    async def test_ferrarista_keyword_in_title_plus_always_words(self):
        def topic(number, title, text):
            return (title, f"https://www.ferrarista.club/ferrari-forum/forums/topic/{number}-x/", text, PUB)
        self.body = rss(topic(1, "Jantes F355", "Je vends mes jantes"), topic(2, "Pièces 355, 348", "Bonjour"),
                        topic(3, "Cherche pièces F355", "merci"), topic(4, "Jantes 348", "Je vends, compatibles F355"),
                        topic(5, "Histoire de la F355", "Une belle auto"))
        feeds = config.RSS_SITES["ferrarista"]["feeds"]
        self.assertEqual([f["label"] for f in feeds if f.get("title_only")], ["Ferrari ricambi e accessori", "Ferrari libri e modellini"])
        keywords, words = [Keyword(1, "f355", "f 355", 0.0)], config.ALWAYS_WORDS
        for feed, always, units, expected in (
                (feeds[1], words, ["ferrarista"], [1, 2]), (feeds[0], words, ["ferrarista"], [1, 2, 3, 4]),
                (feeds[1], words, [], [1, 2, 5]), (feeds[1], [], ["ferrarista"], [1, 2, 5])):  # filtro spento
            matcher = Matcher(keywords, [], always=always, always_units=units)
            sites = {**config.RSS_SITES, "ferrarista": {**config.RSS_SITES["ferrarista"], "feeds": [feed]}}
            with patch_config(FORUM_MAX_PAGES_PER_CYCLE=0, RSS_SITES=sites):
                found = await self.read(ForumSource("ferrarista", self.client()))
            self.assertEqual([x.item_key for x in found if matcher.match_item(x)], [f"ferrarista:{n}" for n in expected])

    def test_model_aliases(self):
        self.assertEqual(model_aliases("1999 Ferrari 355 Spider, 355 GTS, F40 40"), "F355")
        self.assertEqual(model_aliases("Ferrari F40"), "")


def ads_card(vin, title, price):
    return f"""<div class="catalog__item"><a class="card" href="/buy-ferrari/x/{vin}"><div class="card__img">
<img src="https://cdn.x/{vin}.jpg" alt="{title}"></div><span class="card__label"><b>1999</b> x</span>
<span class="card__price"><b>{price}</b></span><span class="card__mileage">32,606 Miles</span>
<span class="flag-icon flag-icon-us"></span></a></div>"""


ADS_HEAD = '<p class="listings__resultsTitle">Results</p>'


class FerrariChatAdsTest(SourceCase):
    async def test_fields(self):
        self.body = ADS_HEAD + ads_card("zff1", "1999 Ferrari 355 F1 Spider", "$135,000") + ads_card("zff2", "1972 Ferrari 365 GTC4", "Call")
        src = FerrariChatAdsSource(self.client())
        first, second = (await src.fetch(TERM * 3)).listings
        self.assertEqual(len(self.calls), 1)  # una richiesta sola, qualunque siano le parole
        self.assertEqual((first.item_key, first.price, first.currency), ("ferrarichat_ads:zff1", 135000.0, "USD"))
        self.assertEqual(first.url, "https://ads.ferrarichat.com/buy-ferrari/x/zff1")
        self.assertEqual((first.images, first.location_country), (["https://cdn.x/zff1.jpg"], "US"))
        self.assertIsNone(second.price)

    async def test_empty_list_is_fine(self):
        self.body = ADS_HEAD
        self.assertEqual((await FerrariChatAdsSource(self.client()).fetch(TERM)).listings, [])

    async def test_cars_already_online_are_notified_once(self):
        store, notifier = temp_storage(), FakeNotifier()
        store.add_keyword("f355")  # parola appena aggiunta
        self.body = ADS_HEAD + ads_card("zff1", "1997 Ferrari 355 GTS", "$135,000") + ads_card("zff2", "1997 Ferrari 456 GTA", "$90,000")
        for _ in range(2):  # il secondo giro è dopo un riavvio
            src = FerrariChatAdsSource(self.client())
            await Monitor(store, notifier, {src.id: src}).run_cycle(src.group)
        self.assertEqual([x[0].item_key for x in notifier.sent], ["ferrarichat_ads:zff1"])


class CommonTest(SourceCase):
    SOURCES = (WillhabenSource, RicardoSource, CatawikiSource, VintedSource, AukroSource, SbazarSource, BazosSource,
               FerrariChatAdsSource, lambda c: ForumSource("ferrarichat", c), lambda c: ForumSource("ferrarista", c))

    async def test_block_stops_the_source(self):
        for status in (403, 429):
            self.status = status
            for make in self.SOURCES:
                src = make(self.client())
                with self.subTest(src.name), self.assertRaises(QuotaExceeded) as ctx:
                    await src.fetch(TERM)
                self.assertEqual(ctx.exception.status, status)

    async def test_challenge_page_with_200_is_an_error(self):
        self.body = "<!DOCTYPE html><html><title>Just a moment...</title></html>"
        for make in self.SOURCES:
            src = make(self.client())
            with self.subTest(src.name), self.assertRaises(SourceError):
                await src.fetch(TERM)

    async def test_honest_user_agent(self):
        for make in self.SOURCES:
            src = make(None)
            self.assertEqual(src.client.headers["User-Agent"], config.MONITOR_USER_AGENT)
            await src.client.aclose()

    def test_next_stream_and_json_after(self):
        text = next_stream(flight('a:{"articles":[{"t":"caffè \\"x\\""}]}'))
        self.assertEqual(json_after(text, '"articles":'), [{"t": 'caffè "x"'}])
        self.assertIsNone(json_after(text, '"manca":'))

    def test_sorted_clock_all_new(self):
        clock = SortedClock()
        clock.stamp("a", [1])
        self.assertGreater(clock.stamp("a", [3, 2])[2], RECENT)

    async def test_registry_every_new_source_can_be_switched_off(self):
        off = {f"{n}_ENABLED": False for n in ("WILLHABEN", "RICARDO", "CATAWIKI", "VINTED", "BAZOS", "AUKRO", "SBAZAR", "FERRARICHAT_ADS")}
        off["RSS_SITES"] = {k: {**v, "enabled": False} for k, v in config.RSS_SITES.items()}
        new = {"willhaben", "ricardo", "catawiki", "vinted", "bazos", "aukro", "sbazar", "ferrarichat", "ferrarista", "ferrarichat_ads"}
        async with httpx.AsyncClient() as client:
            built = registry.build_sources(client)
            self.assertLessEqual(new, set(built.sources))
            for src in built.sources.values():
                if src.id in new:
                    self.assertIn(src.group, config.GROUP_INTERVALS)
                    self.assertIn(src.group, config.GROUP_NAMES)
            with patch_config(**off):
                self.assertFalse(new & set(registry.build_sources(client).sources))

    async def test_monitor_notifies_only_the_new_one(self):
        store = temp_storage()
        add_old_keyword(store, "ferrari f40")
        src, notifier = ForumSource("ferrarichat", self.client()), FakeNotifier()
        mon = Monitor(store, notifier, {src.id: src})
        fc = ForumTest.fc
        self.body = fc(self, 100)
        await mon.run_cycle("ferrarichat")
        self.assertEqual(notifier.sent, [])
        self.body = fc(self, 101, 100)
        await mon.run_cycle("ferrarichat")
        # Il titolo dice solo "F40 wheels": "ferrari" arriva dall'etichetta della sezione.
        self.assertEqual([x[0].item_key for x in notifier.sent], ["ferrarichat:101"])


class EbayWorldTest(SourceCase):
    async def test_uses_us_market_without_country_filter_and_drops_covered_countries(self):
        fake = FakeEbay({"EBAY_US": [ebay_item(1, "F40", origin="EBAY_US", country="JP"),
                                     ebay_item(2, "F40", origin="EBAY_US", country="US"),
                                     ebay_item(3, "F40", origin="EBAY_DE", country="DE")]})
        client = fake.client()
        src = EbaySource("EBAY_WORLD", EbayAuth(client, "id", "secret"), client)
        listings = await self.read(src)
        self.assertEqual([x.item_key for x in listings], ["ebay:1"])
        self.assertEqual((listings[0].source, listings[0].origin), ("EBAY_WORLD", "EBAY_US"))
        market, params = fake.searches[0]
        self.assertEqual(market, "EBAY_US")
        self.assertNotIn("filter", params)


if __name__ == "__main__":
    unittest.main()
