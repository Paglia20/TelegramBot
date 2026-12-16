"""Clear Database: cosa si cancella, cosa resta, e nessuna valanga di notifiche dopo."""
import sqlite3
import time
import unittest

import config
from monitor import Monitor
from storage import BACKUPS_KEPT, item_code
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

    async def test_old_listings_do_not_come_back(self):
        ads = [make_listing(str(i), seller=f"v{i}") for i in range(3)] + [make_listing("nd", seller="x")]
        ads[-1].created_at = None  # alcuni siti non danno la data
        self.assertEqual(len(await self.cycle(*ads)), 4)
        self.assertEqual(self.store.clear_history(), 4)
        self.assertEqual(await self.cycle(*ads), [])
        ads[0].price = 10  # nemmeno un ribasso: del vecchio prezzo non resta traccia
        relisted = make_listing("copia", seller="v1")
        self.assertEqual(await self.cycle(*ads, relisted, make_listing("nuovo", seller="y")), ["ebay:nuovo"])
        self.assertEqual(self.store.seen_count(), 2)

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
        row = self.store.get_seen("ebay:2")
        self.assertEqual((row["title"], row["url"], row["price"], row["image"]), ("", "", None, None))
        self.assertIsNone(self.store.find_item(item_code("ebay:2")))
        self.store.now_notified("ebay:2", "rtx 4090")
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

    async def test_codes_disappear_too_after_the_retention(self):
        await self.cycle(make_listing("1"))
        self.store.clear_history()
        self.store.db.execute("UPDATE seen SET last_seen=?", (time.time() - (config.SEEN_RETENTION_DAYS + 1) * 86400,))
        self.store.prune_seen(config.SEEN_RETENTION_DAYS)
        self.assertIsNone(self.store.get_seen("ebay:1"))
