"""Finestra di recupero scelta per ogni fonte."""
import time
import unittest
from datetime import datetime, timedelta, timezone

import config
from monitor import Monitor, window_text
from sources import SourceError
from sources.common import FirstSeenClock
from sources.forum import ForumSource
from sources.marktplaats import end_of_day
from storage import Storage
from tests.helpers import FakeNotifier, FakeSource, make_listing, patch_config, temp_storage

DAY = 86400


class PagedSource(FakeSource):
    """Dieci annunci per pagina, uno al giorno dal più recente."""
    by_keyword = paged = dated = True
    day_dates = False

    def __init__(self, total=35, error=None):
        super().__init__("EBAY_IT")
        self.id = self.group = "subito"
        self.quota_group = None
        self.items = [make_listing(str(i), f"F355 numero {i}", seller=f"v{i}", minutes_ago=i * 1440 + 5) for i in range(total)]
        for item in self.items:
            item.source = item.origin = "subito"
        self.listings = self.items[:10]
        self.pages, self.page_error = [], error

    async def page(self, term, number):
        self.pages.append((term, number))
        if self.page_error:
            raise self.page_error
        found = self.items[(number - 1) * 10: number * 10]
        return found, len(found) == 10


class WindowTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.patcher = patch_config(WINDOW_SEND_PER_CYCLE=1000)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.store, self.notifier, self.src = temp_storage(), FakeNotifier(), PagedSource()
        self.store.add_keyword("f355")
        self.monitor = Monitor(self.store, self.notifier, {"subito": self.src})

    async def cycles(self, n=8):
        for _ in range(n):
            await self.monitor.run_cycle()
        return len(self.notifier.sent)

    async def test_default_does_not_change(self):
        self.assertEqual(await self.cycles(), 1)  # solo quello di 5 minuti fa
        self.assertEqual(self.src.pages, [])

    async def test_new_keyword_gets_the_whole_window_once(self):
        self.monitor.set_window("subito", 7 * DAY)
        self.assertEqual(await self.cycles(), 7)
        self.assertEqual(self.src.pages, [("f355", 1), ("f355", 2)])  # la seconda è tutta troppo vecchia
        self.assertEqual(await self.cycles(), 7)

    async def test_all_time_and_page_limit(self):
        self.monitor.set_window("subito", 0)
        self.assertEqual(await self.cycles(), 35)
        self.assertEqual(len(self.src.pages), 4)
        self.store.remove_keyword("f355")
        self.store.add_keyword("numero")
        self.src.pages.clear()
        with patch_config(WINDOW_MAX_PAGES=2):
            await self.cycles()
        self.assertEqual(len(self.src.pages), 2)

    async def test_again_after_clear_database(self):
        self.monitor.set_window("subito", 30 * DAY)
        self.assertEqual(await self.cycles(), 30)
        self.monitor.clear_history()
        self.assertEqual(await self.cycles(), 60)

    async def test_old_ones_wait_and_stop_when_the_window_gets_short(self):
        with patch_config(WINDOW_SEND_PER_CYCLE=3):
            self.monitor.set_window("subito", 0)
            self.assertEqual(await self.cycles(1), 4)  # il nuovo più tre vecchi
            self.assertEqual((len(self.monitor.backlog), len(self.src.pages)), (6, 1))
            self.assertEqual([x[0].item_key for x in self.notifier.sent], [f"ebay:{i}" for i in range(4)])  # dal più recente
            self.assertEqual(self.monitor.window_progress("subito"),
                             "Recupero in corso: 6 annunci da inviare; da leggere ancora f355.")
            with patch_config(WINDOW_SEND_PER_CYCLE=0, WINDOW_MAX_WAITING=5):
                await self.cycles(1)
            self.assertEqual(len(self.src.pages), 1)  # niente altre pagine finché la coda è lunga
            self.monitor.set_window("subito", None)
            self.assertEqual(self.monitor.backlog, [])
            self.assertEqual(await self.cycles(3), 4)

    async def test_every_word_gets_its_turn(self):
        self.store.add_keyword("numero 3")
        with patch_config(WINDOW_SEND_PER_CYCLE=1):
            self.monitor.set_window("subito", 0)
            await self.cycles(4)
            self.assertEqual(self.src.pages, [("f355", 1), ("numero 3", 1), ("f355", 2), ("numero 3", 2)])
            self.assertEqual(self.store.window_done, [])  # c'è ancora coda
        await self.cycles(6)
        self.assertEqual(len(self.store.window_done), 2)
        self.assertEqual((len(self.notifier.sent), self.monitor.window_progress("subito")), (35, ""))

    async def test_waiting_ones_leave_between_cycles(self):
        with patch_config(WINDOW_SEND_PER_CYCLE=3):
            self.monitor.set_window("subito", 0)
            await self.cycles(1)
            await self.monitor._send_waiting()  # appena inviato: aspetta
            self.assertEqual(len(self.notifier.sent), 4)
            self.monitor._last_send = 0
            await self.monitor._send_waiting()
            self.assertEqual(len(self.notifier.sent), 7)

    async def test_restart(self):
        self.monitor.set_window("subito", 7 * DAY)
        await self.cycles()
        for hours, pages in ((0, 0), (5, 2)):
            self.store._set("last_active", time.time() - hours * 3600)
            self.src.pages.clear()
            self.monitor = Monitor(Storage(self.store.path), self.notifier, {"subito": self.src})
            self.assertEqual(await self.cycles(), 7)
            self.assertEqual(len(self.src.pages), pages)

    async def test_failures_do_not_stop_the_source(self):
        self.src.page_error = SourceError("boh")
        self.monitor.set_window("subito", 0)
        self.assertEqual(await self.cycles(), 10)
        self.assertEqual((len(self.src.pages), self.monitor.health["subito"].failures), (3, 0))

    def test_sites_without_dates(self):
        keywords = self.store.keywords()
        self.src.day_dates = True
        for dated, day, seconds, expected in ((False, False, DAY, None), (False, False, 0, "f355"),
                                              (True, True, 7200, None), (True, True, DAY, "f355")):
            self.src.dated, self.src.day_dates = dated, day
            self.monitor.set_window("subito", seconds)
            self.assertEqual(self.monitor._deep_next(self.src, keywords), expected)

    def test_texts(self):
        self.assertEqual([window_text(s) for s in config.WINDOWS],
                         ["2 ore", "6 ore", "24 ore", "3 giorni", "1 settimana", "1 mese", "1 anno", "sempre"])
        self.monitor.set_window("subito", 3 * DAY)
        self.assertEqual(self.monitor.high_windows(), [])
        self.monitor.set_window("subito", 0)
        self.assertEqual(self.monitor.high_windows(), ["subito"])


class SourceWindowTest(unittest.TestCase):
    def test_marktplaats_days(self):
        now = datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc)
        self.assertEqual(end_of_day("Vandaag", now), now)
        self.assertEqual(end_of_day("Gisteren", now), datetime(2026, 12, 15, 23, tzinfo=timezone.utc))
        self.assertEqual(end_of_day("9 dec 26", now), datetime(2026, 12, 9, 23, tzinfo=timezone.utc))
        for text in ("", None, "boh", "40 dec 26"):
            self.assertEqual(end_of_day(text, now), FirstSeenClock.OLD)

    def test_old_page_is_not_news_on_the_first_page(self):
        clock = FirstSeenClock()
        clock.stamp("f355", ["a"])
        clock.stamp_old("f355", ["b"])
        self.assertEqual(clock.stamp("f355", ["b", "a"])["b"], clock.OLD)

    def test_forum_floor(self):
        src, now = ForumSource("ferrarichat"), datetime.now(timezone.utc)
        self.assertEqual(src._topic_floor(now), now - timedelta(hours=72))
        src.window = 7 * DAY
        self.assertEqual((src._topic_floor(now), src._floor(now)), (now - timedelta(days=7), now - timedelta(hours=72)))


if __name__ == "__main__":
    unittest.main()
