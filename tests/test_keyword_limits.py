"""Parole legate a fonti precise e limiti di prezzo."""
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

import config
from matching import Matcher, exclusion_choices, normalize
from models import Keyword
from monitor import Monitor
from storage import Storage
from tests.helpers import FakeNotifier, FakeSource, add_old_keyword, make_listing, patch_config, temp_storage


class RecordingSource(FakeSource):
    def __init__(self, unit, listings=None):
        super().__init__("EBAY_IT", listings)
        self.id = self.group = self.name = unit
        self.quota_group = None
        self.asked, self.forgotten = [], 0

    async def fetch(self, keywords):
        self.asked.append([k.term for k in keywords])
        return await super().fetch(keywords)

    def _forget(self, terms):
        self.forgotten += 1


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = patch_config()
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store, self.notifier = temp_storage(), FakeNotifier()
        self.a, self.b = RecordingSource("subito"), RecordingSource("vinted")
        self.monitor = Monitor(self.store, self.notifier, {"subito": self.a, "vinted": self.b})

    def sent(self):
        return [item.item_key for item, _, _ in self.notifier.sent]


class SourceScopeTest(Case):
    async def test_each_source_gets_only_its_words(self):
        for term in ("rolex", "lego"):
            add_old_keyword(self.store, term)
        self.store.set_keyword_units(2, ["vinted"])
        self.a.listings = [make_listing("1", "Lego auto", source="subito"), make_listing("2", "Rolex", source="subito")]
        self.b.listings = [make_listing("3", "Lego nave", source="vinted", seller="b")]
        await self.monitor.run_cycle()
        self.assertEqual((self.a.asked, self.b.asked), ([["rolex"]], [["rolex", "lego"]]))
        # Un lego trovato per caso su subito non conta: quella parola vale solo per vinted.
        self.assertEqual(sorted(self.sent()), ["ebay:2", "ebay:3"])

    async def test_source_without_words_is_not_contacted(self):
        add_old_keyword(self.store, "rolex")
        self.store.set_keyword_units(1, ["vinted"])
        stats = await self.monitor.run_cycle("subito")
        self.assertEqual((self.a.calls, self.a.forgotten), (0, 1))
        self.assertIn("nessuna parola", stats.skipped_reason)
        self.assertEqual(self.monitor.source_state("subito"), "idle")
        self.assertEqual(self.monitor.source_state("vinted"), "waiting")
        self.assertEqual(self.monitor.group_budget("subito").calls_per_cycle, 0)

    async def test_wider_search_does_not_flood_with_old_listings(self):
        add_old_keyword(self.store, "rolex", hours_ago=100)
        self.monitor.catchup_floor = 0
        self.store.set_keyword_units(1, ["vinted"])
        self.assertEqual(self.store.keyword(1).since, 0)
        self.store.set_keyword_units(1, None)
        self.a.listings = [make_listing("1", "Rolex vecchio", source="subito", minutes_ago=600),
                           make_listing("2", "Rolex nuovo", source="subito", minutes_ago=1, seller="b")]
        await self.monitor.run_cycle()
        self.assertEqual(self.sent(), ["ebay:2"])


class PriceLimitTest(Case):
    async def cycle(self, *listings):
        self.a.listings = list(listings)
        before = len(self.notifier.sent)
        await self.monitor.run_cycle("subito")
        return self.notifier.sent[before:]

    def ad(self, key, price, **extra):
        return make_listing(key, f"Rolex {key}", source="subito", price=price, seller=key, **extra)

    async def test_limits_and_doubtful_prices(self):
        add_old_keyword(self.store, "rolex")
        self.store.set_keyword_prices(1, 50, 100)
        sent = await self.cycle(self.ad("ok", 70), self.ad("caro", 101), self.ad("poco", 49), self.ad("nd", None),
                                self.ad("gbp", 90, currency="GBP"), self.ad("ignota", 5000, currency="XYZ"),
                                self.ad("asta", 1, is_auction=True), self.ad("astacara", 500, is_auction=True))
        self.assertEqual(sorted(i.title for i, _, _ in sent), ["Rolex asta", "Rolex ignota", "Rolex nd", "Rolex ok"])
        self.assertEqual(self.store.notification_stats(0)["duplicates_today"], 0)
        self.assertEqual(self.store.search_notified()[0], 4)

    async def test_no_limit_by_default(self):
        add_old_keyword(self.store, "rolex")
        self.assertEqual(len(await self.cycle(self.ad("a", 1), self.ad("b", 1e6))), 2)

    async def test_drop_into_the_limit_is_notified_once(self):
        add_old_keyword(self.store, "rolex")
        self.store.set_keyword_prices(1, None, 100)
        self.assertEqual(await self.cycle(self.ad("x", 150)), [])
        self.assertEqual(await self.cycle(self.ad("x", 120)), [])
        sent = await self.cycle(self.ad("x", 95))
        self.assertEqual([(i.price, old) for i, _, old in sent], [(95, 150)])
        self.assertEqual(await self.cycle(self.ad("x", 95)), [])
        self.assertEqual(self.store.search_notified()[0], 1)

    async def test_raising_the_limit_does_not_send_old_listings(self):
        add_old_keyword(self.store, "rolex")
        self.store.set_keyword_prices(1, None, 100)
        await self.cycle(self.ad("x", 150))
        self.store.set_keyword_prices(1, None, 200)
        self.assertEqual(await self.cycle(self.ad("x", 150)), [])

    def test_another_word_without_limit_still_matches(self):
        words = [Keyword(1, "rolex submariner", "rolex submariner", 0, price_max=10), Keyword(2, "rolex", "rolex", 0)]
        found = Matcher(words, []).match_item(make_listing("1", "Rolex Submariner", price=500))
        self.assertEqual(found.term, "rolex")


class MiscTest(unittest.TestCase):
    def test_exclusion_choices(self):
        words = [Keyword(1, "game boy", normalize("game boy"), 0)]
        self.assertEqual(exclusion_choices("GameBoy Color, (ROTTO) per pezzi 1:18 - rotto! n5", words),
                         ["Color", "ROTTO", "pezzi"])

    def test_old_database_is_upgraded(self):
        path = Path(tempfile.mkdtemp()) / "old.db"
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE keywords (id INTEGER PRIMARY KEY AUTOINCREMENT, term TEXT NOT NULL, "
                   "norm TEXT NOT NULL UNIQUE, created_at REAL NOT NULL)")
        db.execute("INSERT INTO keywords(term, norm, created_at) VALUES('Pokemon', 'pokemon', ?)", (time.time(),))
        db.commit()
        db.close()
        for _ in range(2):
            store = Storage(path)
            k = store.keywords()[0]
            self.assertEqual((k.term, k.units, k.price_min, k.price_max, k.since), ("Pokemon", None, None, None, 0))
            store.close()
