"""Parole perenni: ricerche in più, "parola chiave + perenne", a ritmo lento."""
import unittest

import config
from matching import Matcher
from models import Keyword
from monitor import Monitor
from sources import QuotaExceeded, SourceError
from sources.common import FirstSeenClock
from storage import Storage
from tests.helpers import FakeNotifier, FakeSource, add_old_keyword, make_listing, patch_config, temp_storage


class SaleFilterTest(unittest.TestCase):
    """Il filtro di vendita fisso di Ferrarista."""

    def match(self, title, words=("pièces", "for sale"), units=("EBAY_IT",), excludes=()):
        matcher = Matcher([Keyword(1, "f355", "f 355", 0.0)], excludes, sale_words=words, sale_units=units)
        return matcher.match_item(make_listing("1", title)) is not None

    def test_needs_both_words(self):
        self.assertTrue(self.match("Pieces F355"))
        self.assertTrue(self.match("F355 wheels FOR SALE"))
        self.assertFalse(self.match("F355 wheels"))
        self.assertFalse(self.match("Pièces 348"))
        self.assertFalse(self.match("F355 sale now, for real"))
        self.assertFalse(self.match("Pièces F355 copie", excludes=["copie"]))

    def test_off(self):
        self.assertTrue(self.match("F355 wheels", words=()))
        self.assertTrue(self.match("F355 wheels", units=("subito",)))


class StorageTest(unittest.TestCase):
    def test_ready_list_is_added_once(self):
        store = temp_storage()
        self.assertEqual([t for _, t in store.always()], config.ALWAYS_WORDS)
        self.assertIsNone(store.always_units)
        for word_id, _ in store.always():
            store.remove_always(word_id)
        store.always_units = []
        again = Storage(store.path)
        self.assertEqual((again.always(), again.always_units), ([], []))

    def test_old_filter_list_is_replaced_but_not_the_words_of_the_user(self):
        store = temp_storage()
        for term in [*config.SALE_WORDS, "jantes"]:
            store.add_always(term)
        store.always_units = ["ferrarista"]
        store._set("always_ready", False)
        again = Storage(store.path)
        self.assertEqual({t for _, t in again.always()}, {"jantes", *config.ALWAYS_WORDS})
        self.assertIsNone(again.always_units)


class ClockTest(unittest.TestCase):
    def test_item_known_from_another_search_is_not_new(self):
        clock = FirstSeenClock()
        clock.stamp("f40", ["a"])
        clock.stamp("f40 parts", ["b"])
        result = clock.stamp("f40 parts", ["b", "a", "c"])
        self.assertEqual(result["a"], clock.OLD)
        self.assertNotEqual(result["c"], clock.OLD)


class SearchSource(FakeSource):
    by_keyword = True

    def __init__(self, extra=(), error=None, quota=None):
        super().__init__("EBAY_IT")
        self.id = self.group = "ebay" if quota else "subito"
        self.quota_group = quota
        self.extra, self.extra_error, self.asked = list(extra), error, []

    async def search_extra(self, term):
        self.asked.append(term)
        if self.extra_error:
            raise self.extra_error
        return list(self.extra)


class MonitorTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.patcher = patch_config()
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.store, self.notifier = temp_storage(), FakeNotifier()

    def monitor(self, src, *words):
        for word in words:
            add_old_keyword(self.store, word, hours_ago=100)
        monitor = Monitor(self.store, self.notifier, {src.id: src})
        monitor._extra_next[src.id] = 0
        return monitor

    async def test_one_extra_search_at_a_time_in_turn(self):
        src = SearchSource()
        monitor = self.monitor(src, "f40", "f355 parts")
        self.assertEqual(sorted(monitor.extra_terms(src)), ["f355 parts car", "f40 car", "f40 parts"])
        for _ in range(4):
            await monitor.run_cycle()
            await monitor.run_cycle()  # troppo presto: nessuna ricerca in più
            monitor._extra_next[src.id] = 0
        self.assertEqual((src.calls, len(src.asked), len(set(src.asked)), src.asked[0]), (8, 4, 3, src.asked[3]))
        self.assertEqual(set(src.extra_terms), set(src.asked))

    async def test_results_once_and_only_if_they_match(self):
        same = make_listing("1", "F40 wheel", seller="a", minutes_ago=1)
        src = SearchSource([same, make_listing("2", "F40 parts", seller="b", minutes_ago=1),
                            make_listing("3", "Other parts", seller="c", minutes_ago=1),
                            make_listing("4", "F40 no date", seller="d")])
        src.extra[3].created_at = None
        src.listings = [same]
        monitor = self.monitor(src, "f40")
        await monitor.run_cycle()
        self.assertEqual(sorted(x[0].item_key for x in self.notifier.sent), ["ebay:1", "ebay:2"])

    async def test_failure_does_not_touch_the_normal_search(self):
        src = SearchSource(error=SourceError("boh"))
        src.listings = [make_listing("1", "F40", minutes_ago=1)]
        monitor = self.monitor(src, "f40")
        await monitor.run_cycle()
        self.assertEqual((len(self.notifier.sent), monitor.health["subito"].failures), (1, 0))
        src.extra_error, monitor._extra_next["subito"] = QuotaExceeded("stop", 600, 403), 0
        await monitor.run_cycle()
        self.assertTrue(monitor.is_paused_by_quota(src))

    async def test_off(self):
        src = SearchSource()
        monitor = self.monitor(src, "f40")
        self.assertIn("una ogni 10 minuti: giro completo in 20 minuti", monitor.extra_text())
        self.store.always_units = []
        await monitor.run_cycle()
        self.assertEqual((src.asked, monitor.extra_terms(src)), ([], []))
        self.assertIn("nessuna", monitor.extra_text())
        self.store.always_units = None
        src.by_keyword = False
        self.assertEqual(monitor.extra_terms(src), [])

    def test_ebay_quota_is_shared(self):
        src = SearchSource(quota="ebay")
        monitor = self.monitor(src, "f40")
        with_extra = monitor.budget()
        self.store.always_units = []
        without = monitor.budget()
        self.assertGreaterEqual(with_extra.min_interval, without.min_interval)
        self.assertEqual(monitor._extra_every(src), config.EBAY_ALWAYS_SEARCH_SECONDS)


if __name__ == "__main__":
    unittest.main()
