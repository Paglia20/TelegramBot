"""Parole perenni: si combinano con le parole chiave, solo nelle fonti scelte."""

import time
import unittest

import config
from matching import Matcher
from models import Keyword
from monitor import Monitor
from storage import Storage
from tests.helpers import FakeNotifier, FakeSource, add_old_keyword, make_listing, patch_config, temp_storage


class MatcherTest(unittest.TestCase):
    def match(self, title, always=("pièces", "for sale"), units=("EBAY_IT",), excludes=()):
        matcher = Matcher([Keyword(1, "f355", "f 355", 0.0)], excludes, always=always, always_units=units)
        return matcher.match_item(make_listing("1", title)) is not None

    def test_needs_both_words(self):
        self.assertTrue(self.match("Pieces F355"))  # accenti e maiuscole non contano
        self.assertTrue(self.match("F355 wheels FOR SALE"))
        self.assertFalse(self.match("F355 wheels"))
        self.assertFalse(self.match("Pièces 348"))
        self.assertFalse(self.match("F355 sale now, for real"))  # una frase vale solo scritta di seguito
        self.assertFalse(self.match("Pièces F355 copie", excludes=["copie"]))

    def test_off_without_words_or_for_other_sources(self):
        self.assertTrue(self.match("F355 wheels", always=()))
        self.assertTrue(self.match("F355 wheels", units=("subito",)))


class StorageTest(unittest.TestCase):
    def test_ready_list_is_added_once(self):
        store = temp_storage()
        self.assertEqual([t for _, t in store.always()], config.ALWAYS_WORDS)
        self.assertEqual(store.always_units, config.ALWAYS_UNITS)
        for word_id, _ in store.always():
            store.remove_always(word_id)
        store.always_units = []
        again = Storage(store.path)  # dopo un riavvio le scelte dell'utente restano
        self.assertEqual((again.always(), again.always_units), ([], []))


class MonitorTest(unittest.IsolatedAsyncioTestCase):
    async def test_filter_and_no_old_listings_after_removing_it(self):
        with patch_config():
            store, notifier = temp_storage(), FakeNotifier()
            add_old_keyword(store, "f355", hours_ago=100)
            store._set("last_active", time.time() - 5400)
            store.always_units = ["ebay"]
            old = make_listing("1", "F355 wheels", seller="a", minutes_ago=60)
            src = FakeSource("EBAY_IT", [old, make_listing("2", "F355 parts", seller="b", minutes_ago=1)])
            src.quota_group = "ebay"
            monitor = Monitor(store, notifier, {"EBAY_IT": src})
            monitor.catchup_floor = 0
            store._set("always_since", {})
            await monitor.run_cycle()
            self.assertEqual([x[0].item_key for x in notifier.sent], ["ebay:2"])
            store.always_units = []
            src.listings = [old, make_listing("3", "F355 seats", seller="c", minutes_ago=0)]
            await monitor.run_cycle()
            self.assertEqual([x[0].item_key for x in notifier.sent], ["ebay:2", "ebay:3"])


if __name__ == "__main__":
    unittest.main()
