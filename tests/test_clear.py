"""Clear Database: cosa si cancella, cosa resta, e quali annunci tornano dopo."""
import sqlite3
import time
import unittest

import config
from monitor import Monitor
from storage import BACKUPS_KEPT, Storage, item_code
from tests.helpers import FakeNotifier, FakeSource, add_old_keyword, make_listing, patch_config, temp_storage


class ClearTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = patch_config()
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store, self.notifier = temp_storage(), FakeNotifier()
        self.source = FakeSource("EBAY_IT")
        self.monitor = Monitor(self.store, self.notifier, {"EBAY_IT": self.source})
        add_old_keyword(self.store, "rtx 4090")

    async def cycle(self, *listings):
        self.source.listings = list(listings)
        before = len(self.notifier.sent)
        await self.monitor.run_cycle()
        return [item.item_key for item, _, _ in self.notifier.sent[before:]]

    async def test_recent_listings_come_back_but_old_ones_do_not(self):
        self.monitor.catchup_floor = time.time() - 30 * 86400  # bot acceso da un mese
        self.store.db.execute("UPDATE keywords SET created_at=?", (time.time() - 40 * 86400,))
        recent = make_listing("recente", seller="a", minutes_ago=60)
        old = make_listing("vecchio", seller="b", minutes_ago=5 * 24 * 60)
        self.assertEqual(sorted(await self.cycle(recent, old)), ["ebay:recente", "ebay:vecchio"])
        self.assertEqual(await self.cycle(recent, old), [])
        self.assertEqual(self.monitor.clear_history(), 2)
        self.assertEqual(await self.cycle(recent, old), ["ebay:recente"])
        self.assertEqual(await self.cycle(recent, old), [])

    async def test_duplicates_can_come_back(self):
        first, copy = make_listing("1", seller="a"), make_listing("2", seller="a")
        self.assertEqual(await self.cycle(first), ["ebay:1"])
        self.assertEqual(await self.cycle(first, copy), [])
        self.store.set_saved(42, "ebay:1", True)
        self.assertEqual(self.monitor.clear_history(), 1)
        self.assertEqual(await self.cycle(first, copy), ["ebay:2"])  # il salvato resta visto, la copia torna

    async def test_forums_go_back_further(self):
        self.source.catchup_hours, self.source.catchup_floor = 72, time.time() - 600
        await self.cycle(make_listing("1"))
        self.monitor.clear_history()
        self.assertAlmostEqual(self.source.catchup_floor, time.time() - 72 * 3600, delta=5)
        self.assertAlmostEqual(self.monitor.catchup_floor, time.time() - config.MAX_CATCHUP_HOURS * 3600, delta=5)

    async def test_listing_waiting_for_telegram_is_not_sent_twice(self):
        waiting = make_listing("1")
        self.store.insert_seen(waiting, "fp", "rtx 4090")
        self.store.outbox_add("new", waiting, "rtx 4090", delay=0)
        self.assertEqual(self.monitor.clear_history(), 0)
        self.assertEqual(await self.cycle(waiting), ["ebay:1"])

    async def test_rows_left_by_the_first_version_are_removed(self):
        await self.cycle(make_listing("1"))
        self.store.db.execute("UPDATE seen SET dup_of='svuotato'")
        self.assertEqual(Storage(self.store.path).seen_count(), 0)

    async def test_what_is_kept(self):
        await self.cycle(make_listing("1", seller="a"), make_listing("2", seller="b"))
        self.store.set_saved(42, "ebay:1", True)
        self.store.add_exclude("cover")
        self.store.add_user(99, "Luca")
        self.store.set_group_interval("subito", 300)
        self.assertEqual(self.store.clear_history(), 1)
        self.assertEqual([r["title"] for r in self.store.search_notified(user_id=42, only_saved=True)[1]], ["Nvidia RTX 4090"])
        self.assertEqual(len(self.store.keywords()), 1)
        self.assertEqual(len(self.store.excludes()), 1)
        self.assertTrue(self.store.is_user(99))
        self.assertEqual(self.store.group_interval("subito"), 300)
        self.assertIsNone(self.store.get_seen("ebay:2"))
        self.assertIsNone(self.store.find_item(item_code("ebay:2")))
        self.assertEqual(self.store.search_notified()[0], 1)
        stats = self.store.notification_stats(0)
        self.assertEqual((stats["notified_total"], stats["duplicates_today"]), (1, 0))

    async def test_backup_is_complete_and_only_the_last_are_kept(self):
        folder = self.store.path.parent / "backup"
        self.assertEqual(self.store.clear_history(), 0)
        self.assertFalse(folder.exists())  # niente da cancellare, niente copia
        for i in range(BACKUPS_KEPT + 2):
            await self.cycle(make_listing(str(i), title=f"RTX 4090 numero {i}", seller=f"v{i}"))
            self.store.clear_history()
        copies = sorted(folder.glob("*.db"))
        self.assertEqual(len(copies), BACKUPS_KEPT)
        self.assertEqual(copies[-1].stat().st_mode & 0o077, 0)
        db = sqlite3.connect(copies[-1])
        titles = [t for (t,) in db.execute("SELECT title FROM seen WHERE dup_of IS NULL")]
        db.close()
        self.assertEqual(titles, [f"RTX 4090 numero {BACKUPS_KEPT + 1}"])
