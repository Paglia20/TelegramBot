import asyncio
import signal
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import main
from tests.helpers import FakeNotifier


class FakeMonitor:
    def __init__(self, notifier):
        self.notifier, self.stop = notifier, asyncio.Event()

    def request_stop(self):
        self.stop.set()


class ShutdownTest(unittest.IsolatedAsyncioTestCase):
    async def stop_with(self, notifier):
        monitor = FakeMonitor(notifier)
        task = asyncio.create_task(monitor.stop.wait())
        await main.on_stop(SimpleNamespace(bot_data={"monitor": monitor, "monitor_task": task}))
        return task

    async def test_says_it_is_off_after_the_monitor_stopped(self):
        notifier = FakeNotifier()
        self.assertTrue((await self.stop_with(notifier)).done())
        self.assertEqual(len(notifier.alerts), 1)
        self.assertIn("il bot è spento", notifier.alerts[0])

    async def test_telegram_down_does_not_block_the_exit(self):
        class Stuck(FakeNotifier):
            async def alert(self, text):
                await asyncio.sleep(60)

        class Broken(FakeNotifier):
            async def alert(self, text):
                raise RuntimeError("rete assente")
        with patch.object(main, "GOODBYE_TIMEOUT_SECONDS", 0.05), patch.object(main.log, "warning") as warned:
            await asyncio.wait_for(self.stop_with(Stuck()), timeout=2)
            await self.stop_with(Broken())
        self.assertEqual(warned.call_count, 2)

    async def test_never_started_says_nothing(self):
        await main.on_stop(SimpleNamespace(bot_data={}))

    def test_closed_terminal_counts_unless_ignored(self):
        with patch("main.signal.getsignal", return_value=signal.SIG_DFL):
            self.assertIn(signal.SIGHUP, main.stop_signals())
        with patch("main.signal.getsignal", return_value=signal.SIG_IGN):
            self.assertNotIn(signal.SIGHUP, main.stop_signals())
