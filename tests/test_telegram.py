import asyncio
import importlib.util
import time
import unittest
from types import SimpleNamespace

import config
from monitor import Monitor, SourceHealth
from storage import item_code
from tests.helpers import FakeNotifier, FakeSource, make_listing, patch_config, temp_storage

HAS_PTB = importlib.util.find_spec("telegram") is not None
CHAT_ID = 42

if HAS_PTB:
    from telegram.error import BadRequest, Forbidden, NetworkError

    import telegram_panel as panel
    import telegram_ui as ui
    from notifier import Notifier, format_listing


class FakeChat:
    def __init__(self, chat_id=CHAT_ID, chat_type="private", blocked=False):
        self.id = chat_id
        self.type = chat_type
        self.blocked = blocked
        self.sent = []

    async def send_message(self, text, **kwargs):
        if self.blocked:
            raise Forbidden("Forbidden: bot was blocked by the user")
        self.sent.append((text, kwargs))


class FakeQuery:
    def __init__(self, data):
        self.data = data
        self.edits = []

    async def answer(self, text=None, show_alert=False):
        self.notice = text

    async def edit_message_text(self, text, **kwargs):
        self.edits.append((text, kwargs))

    async def edit_message_reply_markup(self, reply_markup=None):
        self.edits.append(("", {"reply_markup": reply_markup}))


class FakeMessage:
    def __init__(self, text):
        self.text = text


class FakeUser:
    def __init__(self, name="Luca Rossi"):
        self.full_name = name
        self.username = "luca"


class FakeUpdate:
    def __init__(self, chat, data=None, text=None, user=None):
        self.effective_chat = chat
        self.effective_user = user or FakeUser()
        self.callback_query = FakeQuery(data) if data else None
        self.effective_message = FakeMessage(text)


class FakeApp:
    def __init__(self, bot_data):
        self.bot_data = bot_data
        self.handlers = []
        self.error_handlers = []

    def add_handler(self, handler):
        self.handlers.append(handler)

    def add_error_handler(self, handler):
        self.error_handlers.append(handler)


class FakeTelegramBot:
    username = "MonitorAnnunciBot"

    def __init__(self):
        self.messages = []

    async def send_message(self, chat_id, text, **kwargs):
        self.messages.append((chat_id, text))

    async def set_chat_menu_button(self, chat_id=None, menu_button=None):
        self.menu_buttons = {**getattr(self, "menu_buttons", {}), chat_id: menu_button}


class FakeContext:
    def __init__(self, app, user_data, args=None, bot=None):
        self.application = app
        self.user_data = user_data
        self.args = args or []
        self.bot = bot or FakeTelegramBot()


class FakeBot:
    def __init__(self, fail_photo=None, blocked=()):
        self.calls = []
        self.fail_photo = fail_photo
        self.blocked = set(blocked)

    def _check(self, chat_id):
        if chat_id in self.blocked:
            raise Forbidden("bot was blocked by the user")

    async def send_media_group(self, chat_id, media):
        self._check(chat_id)
        if self.fail_photo:
            raise self.fail_photo
        self.calls.append(("album", len(media)))

    async def send_photo(self, chat_id, photo, **kwargs):
        self._check(chat_id)
        if self.fail_photo:
            raise self.fail_photo
        self.calls.append(("photo", chat_id))

    async def send_message(self, chat_id, text, **kwargs):
        self._check(chat_id)
        self.calls.append(("text", chat_id))


@unittest.skipUnless(HAS_PTB, "python-telegram-bot non installato")
class NotifierTest(unittest.IsolatedAsyncioTestCase):
    def test_message_format(self):
        item = make_listing("1", "RTX <4090> & co", source="EBAY_DE", origin="EBAY_IT", price=1234.5)
        text = format_listing(item, "RTX 4090")
        self.assertIn("Nuovo annuncio trovato", text)
        self.assertIn("RTX &lt;4090&gt; &amp; co", text)
        self.assertIn("1.234,50 EUR", text)
        self.assertIn("eBay Germania (pubblicato su eBay Italia)", text)

    def test_published_date_shown_in_rome_time(self):
        from datetime import datetime, timezone
        item = make_listing("1")
        item.created_at = datetime(2026, 12, 7, 0, 39, tzinfo=timezone.utc)
        self.assertIn("Pubblicato: 07/12/2026 01:39", format_listing(item, "x"))

    def test_published_date_hidden_when_unknown(self):
        from datetime import datetime, timezone
        item = make_listing("1", date_known=False)
        item.created_at = datetime(2000, 1, 1, tzinfo=timezone.utc)
        self.assertNotIn("Pubblicato", format_listing(item, "x"))

    def test_price_drop_format(self):
        text = format_listing(make_listing("1", price=1350), "RTX 4090", old_price=1500)
        self.assertIn("Prezzo ribassato", text)
        self.assertIn("prima 1.500,00 EUR", text)

    async def test_album_photo_or_text(self):
        bot = FakeBot()
        notifier = Notifier(bot, lambda: [CHAT_ID])
        item = make_listing("1", images=["a", "b", "c", "d", "e", "f"])
        self.assertTrue(await notifier.send_listing(item, "x"))
        item.images = ["a"]
        await notifier.send_listing(item, "x")
        item.images = []
        await notifier.send_listing(item, "x")
        self.assertEqual(bot.calls, [("album", config.MAX_PHOTOS), ("text", CHAT_ID), ("photo", CHAT_ID), ("text", CHAT_ID)])

    async def test_rejected_album_falls_back_to_first_photo(self):
        class AlbumFails(FakeBot):
            async def send_media_group(self, chat_id, media):
                raise BadRequest("Failed to send message #2 with the error message \"webpage_curl_failed\"")

        bot = AlbumFails()
        ok = await Notifier(bot, lambda: [CHAT_ID]).send_listing(make_listing("1", images=["a", "b", "c"]), "x")
        self.assertTrue(ok)
        self.assertEqual(bot.calls, [("photo", CHAT_ID)])

    async def test_rejected_photo_falls_back_to_text(self):
        bot = FakeBot(fail_photo=BadRequest("wrong file"))
        self.assertTrue(await Notifier(bot, lambda: [CHAT_ID]).send_listing(make_listing("1", images=["a"]), "x"))
        self.assertEqual(bot.calls, [("text", CHAT_ID)])

    async def test_network_error_reports_failure(self):
        bot = FakeBot(fail_photo=NetworkError("down"))
        self.assertFalse(await Notifier(bot, lambda: [CHAT_ID]).send_listing(make_listing("1", images=["a"]), "x"))

    async def test_every_recipient_gets_the_listing(self):
        bot = FakeBot()
        notifier = Notifier(bot, lambda: [CHAT_ID, 99])
        self.assertTrue(await notifier.send_listing(make_listing("1", images=["a"]), "x"))
        self.assertEqual(bot.calls, [("photo", CHAT_ID), ("photo", 99)])
        await notifier.alert("prova")
        self.assertEqual(bot.calls[-2:], [("text", CHAT_ID), ("text", 99)])

    async def test_blocked_recipient_does_not_stop_the_others(self):
        bot = FakeBot(blocked={99})
        self.assertTrue(await Notifier(bot, lambda: [99, CHAT_ID]).send_listing(make_listing("1"), "x"))
        self.assertEqual(bot.calls, [("text", CHAT_ID)])
        self.assertFalse(await Notifier(bot, lambda: [99]).send_listing(make_listing("1"), "x"))


@unittest.skipUnless(HAS_PTB, "python-telegram-bot non installato")
class TelegramUiTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.patcher = patch_config(TELEGRAM_CHAT_ID=CHAT_ID)
        self.patcher.start()
        self.store = temp_storage()
        self.monitor = Monitor(self.store, FakeNotifier(), {m: FakeSource(m) for m in config.EBAY_MARKETS})
        self.app = FakeApp({"store": self.store, "monitor": self.monitor})
        self.user_data = {}
        self.chat = FakeChat()

    async def asyncTearDown(self):
        self.patcher.stop()

    def ctx(self, args=None):
        return FakeContext(self.app, self.user_data, args)

    async def press(self, data):
        update = FakeUpdate(self.chat, data=data)
        await ui.on_button(update, self.ctx())
        return update.callback_query

    async def test_menu(self):
        await ui.cmd_menu(FakeUpdate(self.chat), self.ctx())
        self.assertIn("Monitor annunci", self.chat.sent[-1][0])

    async def test_add_keywords_with_button_and_text(self):
        await self.press("ka")
        self.assertEqual(self.user_data["awaiting"], "kw")
        await ui.on_text(FakeUpdate(self.chat, text="RTX 4090, Game Boy\nThinkPad X1"), self.ctx())
        self.assertEqual([k.term for k in self.store.keywords()], ["RTX 4090", "Game Boy", "ThinkPad X1"])
        self.assertTrue(self.monitor._wake.is_set())

    async def test_add_command_recognises_duplicates(self):
        await ui.cmd_aggiungi(FakeUpdate(self.chat), self.ctx(["RTX", "4090"]))
        await ui.cmd_aggiungi(FakeUpdate(self.chat), self.ctx(["rtx4090"]))
        self.assertIn("Già presenti", self.chat.sent[-1][0])

    async def test_remove_with_button(self):
        self.store.add_keyword("RTX 4090")
        query = await self.press("k")
        button = query.edits[-1][1]["reply_markup"].inline_keyboard[0][0]
        card = await self.press(button.callback_data)
        self.assertEqual(len(self.store.keywords()), 1)
        await self.press(next(d for d, text in self.buttons(card).items() if text == "Rimuovi"))
        self.assertEqual(self.store.keywords(), [])

    async def notified(self, title="Ferrari F40 modellino rotto 1:18", **extra):
        self.store.add_keyword("ferrari f40")
        self.store.insert_seen(make_listing("9", title, **extra), "fp9", "ferrari f40")
        return item_code("ebay:9")

    async def test_save_button_under_a_notification(self):
        code = await self.notified()
        query = await self.press(f"sv:{code}")
        self.assertIn("Salvato", query.notice)
        self.assertIn("Salvato", self.buttons(query)[f"sv:{code}"])
        self.assertTrue(self.store.is_saved(CHAT_ID, "ebay:9"))
        self.assertFalse(self.store.is_saved(99, "ebay:9"))
        await ui.cmd_salvati(FakeUpdate(self.chat), self.ctx())
        self.assertIn("modellino rotto", self.chat.sent[-1][0])
        query = await self.press(f"sd:0:{code}")
        self.assertIn("salvati (0)", query.edits[-1][0])
        query = await self.press("sv:0000000000000000")
        self.assertIn("non è più nello storico", query.notice)

    async def test_stranger_cannot_use_notification_buttons(self):
        code = await self.notified()
        for data in (f"sv:{code}", f"xa:{code}:rotto", "sa"):
            update = FakeUpdate(FakeChat(chat_id=7), data=data)
            await ui.on_button(update, self.ctx())
            self.assertEqual(update.callback_query.edits, [])
        self.assertEqual((self.store.excludes(), self.store.saved_count(7)), ([], 0))

    async def test_exclude_a_word_from_a_notification_and_undo(self):
        code = await self.notified()
        choices = self.buttons(await self.press(f"xw:{code}"))
        # Le parole cercate e i numeri non si propongono: escluderli spegnerebbe la ricerca.
        self.assertEqual([t for t in choices.values()], ["modellino", "rotto", "Scrivi tu", "Indietro"])
        query = await self.press(f"xa:{code}:rotto")
        self.assertEqual([t for _, t in self.store.excludes()], ["rotto"])
        undo = next(d for d in self.buttons(query) if d.startswith("xu:"))
        query = await self.press(undo)
        self.assertEqual(self.store.excludes(), [])
        self.assertIn(f"sv:{code}", self.buttons(query))
        self.assertIn(f"sv:{code}", self.buttons(await self.press(f"xw:{code}:x")))
        await self.press(f"xa:{code}:ferrari")
        self.assertEqual(self.store.excludes(), [])

    async def test_keyword_sources_from_the_menu(self):
        self.use_groups()
        kid = self.store.keywords()[0].id
        await self.press(f"ks:{kid}:0:subito")
        self.assertEqual(self.store.keyword(kid).units, ("subito",))
        query = await self.press(f"ks:{kid}:0:ebay")
        self.assertEqual(set(self.store.keyword(kid).units), {"subito", "ebay"})
        self.assertIn("solo", query.edits[-1][0])
        await self.press(f"ks:{kid}:0:ebay")
        query = await self.press(f"ks:{kid}:0:subito")
        self.assertIsNone(self.store.keyword(kid).units)
        self.assertIn("tutte", query.notice)
        await self.press(f"ks:{kid}:0:inventata")
        self.assertIsNone(self.store.keyword(kid).units)
        await self.press(f"ks:{kid}:0:subito")
        await self.press(f"kt:{kid}")
        self.assertIsNone(self.store.keyword(kid).units)

    async def test_clear_database_needs_two_recent_confirmations(self):
        self.store.insert_seen(make_listing("1"), "fp", "rtx")
        old = int(time.time()) - panel.CLEAR_CONFIRM_SECONDS - 5
        for data in ("cx", "cx:ok", f"cx:{old}", "cx:1", "cx:99999999999"):
            await self.press(data)
            self.assertEqual(self.store.seen_count(), 1, data)
        last = next(d for d in self.buttons(await self.press("cx:ok")) if d.startswith("cx:"))
        self.store.add_user(99, "Luca")
        await ui.on_button(FakeUpdate(FakeChat(chat_id=99), data=last), self.ctx())
        self.assertEqual(self.store.seen_count(), 1)
        query = await self.press(last)
        self.assertIn("tolti 1", query.notice)
        self.assertEqual(self.store.seen_count(), 0)
        self.assertIn("già vuoto", (await self.press("cx")).edits[-1][0])

    async def test_price_limit_from_the_menu(self):
        self.store.add_keyword("rolex")
        self.assertNotIn("€", (await self.press("k")).edits[-1][0])
        await self.press("kp:1")
        await ui.on_text(FakeUpdate(self.chat, text="50 - 200 €"), self.ctx())
        k = self.store.keyword(1)
        self.assertEqual((k.price_min, k.price_max), (50, 200))
        self.assertIn("da 50 € fino a 200 €", self.chat.sent[-1][0])
        await self.press("kp:1")
        await ui.on_text(FakeUpdate(self.chat, text="tanto"), self.ctx())
        self.assertIn("Non ho capito", self.chat.sent[-2][0])
        self.assertEqual(self.store.keyword(1).price_max, 200)
        for text, expected in {"-200": (None, 200), "200": (None, 200), "50-": (50, None), "no": (None, None),
                               "12,50-20": (12.5, 20), "200-50": None, "-": None, "": None, "1e9": None}.items():
            self.assertEqual(ui.parse_prices(text), expected, text)

    async def test_always_words(self):
        self.assertEqual([t for _, t in self.store.always()], config.ALWAYS_WORDS)
        first_id, first = self.store.always()[0]
        self.assertIn(first, (await self.press("al")).edits[-1][0])
        await self.press(f"ad:{first_id}")
        self.assertNotIn(first, [t for _, t in self.store.always()])
        await self.press("aa")
        await ui.on_text(FakeUpdate(self.chat, text="jantes, wheels"), self.ctx())
        self.assertEqual([t for _, t in self.store.always()][-2:], ["jantes", "wheels"])
        self.store.always_units = []
        await self.press("as:0:ebay")  # qui eBay è l'unica fonte: sceglierla vuol dire "tutte"
        self.assertIsNone(self.store.always_units)
        query = await self.press("as:0:ebay")
        self.assertEqual(self.store.always_units, [])
        self.assertIn("spente", query.notice)

    async def test_window(self):
        self.use_groups()
        query = await self.press("wi:subito")
        self.assertIn("Attenzione", query.edits[-1][0])
        self.assertIn("ws:7200:subito", self.buttons(query))
        self.assertIn("wc:0:subito", self.buttons(query))
        query = await self.press("wc:0:subito")  # un valore alto chiede conferma
        self.assertEqual((self.store.windows, list(self.buttons(query))), ({}, ["ws:0:subito", "wi:subito"]))
        await self.press("ws:0:subito")
        self.assertEqual(self.store.windows, {"subito": 0})
        await self.press("ws:d:subito")
        await self.press("ws:5:subito")
        self.assertEqual(self.store.windows, {})

    async def test_excludes_commands(self):
        await ui.cmd_escludi(FakeUpdate(self.chat), self.ctx(["cover,", "custodia"]))
        self.assertEqual(len(self.store.excludes()), 2)
        await ui.cmd_includi(FakeUpdate(self.chat), self.ctx(["cover"]))
        self.assertEqual([t for _, t in self.store.excludes()], ["custodia"])

    def use_groups(self):
        for sid, src in self.monitor.sources.items():
            src.group = "ebay_slow" if sid in ("EBAY_US", "EBAY_AU") else "ebay_fast"
        site = self.monitor.sources["EBAY_IT"]
        site.group, site.quota_group, site.name = "subito", None, "Subito.it"
        self.store.add_keyword("rtx 4090")

    @staticmethod
    def buttons(query):
        return {b.callback_data: b.text for row in query.edits[-1][1]["reply_markup"].inline_keyboard for b in row}

    async def test_timer_command_sets_both_ebay_groups_only(self):
        self.use_groups()
        await ui.cmd_timer(FakeUpdate(self.chat), self.ctx(["900"]))
        self.assertEqual(self.monitor.group_budget("ebay_fast").effective, 900)
        self.assertEqual(self.monitor.group_budget("ebay_slow").effective, 900)
        self.assertEqual(self.monitor.group_budget("subito").effective, 60)
        await ui.cmd_timer(FakeUpdate(self.chat), self.ctx(["abc"]))
        self.assertIn("numero", self.chat.sent[-2][0])

    async def test_frequency_of_one_group(self):
        self.use_groups()
        query = await self.press("f:subito")
        self.assertIn("fs:600:subito", self.buttons(query))
        query = await self.press("fs:600:subito")
        self.assertEqual(self.monitor.group_budget("subito").effective, 600)
        self.assertIn("10 min", query.notice)
        await self.press("fs:0:subito")
        self.assertEqual(self.monitor.group_budget("subito").effective, 60)
        await self.press("fc:subito")
        await ui.on_text(FakeUpdate(self.chat, text="450"), self.ctx())
        self.assertEqual(self.monitor.group_budget("subito").effective, 450)

    async def test_group_off_and_on_keeps_single_choices(self):
        self.use_groups()
        await self.press("mt:EBAY_FR")
        query = await self.press("off:ebay_fast")
        self.assertEqual({s.id for s in self.monitor.active_sources()}, {"EBAY_IT", "EBAY_US", "EBAY_AU"})
        self.assertIn("on:ebay_fast", self.buttons(query))
        await self.press("on:ebay_fast")
        self.assertFalse(self.store.is_enabled("EBAY_FR"))
        self.assertTrue(self.store.is_enabled("EBAY_DE"))

    async def test_run_now_respects_pause_and_blocks(self):
        self.use_groups()
        woken = []
        self.monitor.trigger = lambda group=None: woken.append(group)
        self.assertIn("avviato", (await self.press("run:subito")).notice)
        self.monitor.health["EBAY_IT"].blocked_status = 403
        self.monitor.quota_pause_until["EBAY_IT"] = time.time() + 600
        self.assertIn("senza insistere", (await self.press("run:subito")).notice)
        self.store.paused = True
        self.assertIn("in pausa", (await self.press("run")).notice)
        self.assertEqual(woken, ["subito"])

    async def test_block_is_visible_from_the_first_screen(self):
        self.use_groups()
        self.monitor.health["EBAY_IT"].blocked_status = 403
        self.monitor.quota_pause_until["EBAY_IT"] = time.time() + 600
        text = (await self.press("m")).edits[-1][0]
        down, active = text.split("<b>ATTIVE")
        self.assertIn("Subito.it: <b>BLOCCATA dal sito (403)</b>", down)
        self.assertIn("eBay", active)
        self.assertNotIn("Subito.it", active)
        self.assertEqual(self.buttons(await self.press("so"))["g:subito"], f"{panel.RED} Subito.it")

    async def test_source_colours(self):
        self.use_groups()
        for h in self.monitor.health.values():
            h.last_ok = time.time()
        self.assertEqual(self.buttons(await self.press("so"))["ge"], f"{panel.GREEN} eBay")
        self.monitor.health["EBAY_DE"].failures = 3
        self.assertEqual(self.buttons(await self.press("so"))["ge"], f"{panel.YELLOW} eBay")
        self.assertIn("eBay: rispondono ", (await self.press("m")).edits[-1][0])
        await self.press("off:subito")
        self.assertIn("SPENTE (1)", (await self.press("m")).edits[-1][0])

    async def test_priority_is_changed_with_buttons(self):
        self.use_groups()
        self.assertEqual(self.monitor.units(), ["ebay", "subito"])
        query = await self.press("pm:subito")
        self.assertIn("Priorità 2 di 2", query.edits[-1][0])
        self.assertNotIn("pv:down:subito", self.buttons(query))
        query = await self.press("pv:up:subito")
        self.assertEqual(self.monitor.units(), ["subito", "ebay"])
        self.assertEqual(query.notice, "Subito.it: priorità 1.")
        self.assertEqual(self.monitor.groups()[0], "subito")
        await self.press("pz")
        self.assertEqual(self.monitor.units(), ["subito", "ebay"])
        await self.press("pz:1")
        self.assertEqual(self.monitor.units(), ["ebay", "subito"])

    async def test_screens_stay_small(self):
        for i in range(20):
            self.store.add_keyword(f"parola {i}")
            src = FakeSource("EBAY_IT")
            src.id = src.group = f"sito{i}"
            src.quota_group = None
            self.monitor.sources[src.id] = src
            self.monitor.health[src.id] = SourceHealth()
        for data in ("m", "x", "so", "so:1", "so:99", "pr", "pr:2", "t", "k", "k:3", "al", "al:1", "aw"):
            query = await self.press(data)
            self.assertLessEqual(len(self.buttons(query)), 11, data)
            self.assertLess(len(query.edits[-1][0]), 4096)

    async def test_every_button_leads_somewhere(self):
        self.use_groups()
        self.store.add_exclude("cover")
        self.store.insert_seen(make_listing("1", "RTX <4090>"), "fp", "rtx 4090")
        actions = {"p", "run", "ka", "ea", "aa", "ad", "as", "ws", "ui", "kd", "ed", "mt", "fs", "fc", "on", "off", "ud", "pv", "kp", "ks", "kt", "sd"}
        self.store.set_saved(CHAT_ID, "ebay:1", True)
        self.store.insert_seen(make_listing("2"), "fp2", "rtx 4090")
        seen, todo = set(), ["m"]
        while todo:
            data = todo.pop()
            if data in seen:
                continue
            seen.add(data)
            query = await self.press(data)
            self.assertLessEqual(len(data.encode()), 64)
            self.assertLess(len(query.edits[-1][0]), 4096)
            self.assertIsNone(query.notice, data)
            todo += [d for d in self.buttons(query) if d.split(":")[0] not in actions and not d.startswith("cx:1")]
        for expected in ("so", "x", "pr", "pm:subito", "ge", "t", "s", "r", "ev", "u", "g:subito", "mk:ebay_fast", "f:ebay_slow", "cx", "cx:ok", "sa", "kw:1", "kc:1", "al", "aw", "wi:subito", "wc:0:ebay"):
            self.assertIn(expected, seen)

    async def test_old_buttons_open_the_new_panel(self):
        query = await self.press("ts:60")
        self.assertIn("vecchio messaggio", query.notice)
        self.assertIn("Monitor annunci", query.edits[-1][0])

    async def test_guests_cannot_manage_people(self):
        self.store.add_user(99, "Luca")
        for data in ("u", "ui", "ud:99"):
            update = FakeUpdate(FakeChat(chat_id=99), data=data)
            await ui.on_button(update, self.ctx())
            self.assertEqual(update.callback_query.edits, [])
            self.assertEqual(update.effective_chat.sent, [])
        self.assertTrue(self.store.is_user(99))

    async def test_markets_and_pause(self):
        await self.press("mt:EBAY_CH")
        self.assertNotIn("EBAY_CH", self.store.enabled_markets)
        await self.press("p")
        self.assertTrue(self.store.paused)
        await self.press("p")
        self.assertFalse(self.store.paused)

    async def test_status_view(self):
        self.store.toggle_market("EBAY_CH")
        query = await self.press("s")
        self.assertIn("eBay Svizzera: disattivato", query.edits[-1][0])

    async def test_other_chats_are_ignored(self):
        stranger = FakeChat(chat_id=7)
        update = FakeUpdate(stranger, data="p")
        await ui.on_button(update, self.ctx())
        self.assertFalse(self.store.paused)
        self.assertEqual(update.callback_query.edits, [])

    async def test_dashboard_link_local_and_public(self):
        class FakeDashboard:
            def __init__(self, public):
                self.is_public = public
                self.url = "https://m.example.com" if public else "http://127.0.0.1:8765"

            def create_login_link(self):
                return "https://m.example.com/login?t=abc"

        self.app.bot_data["dashboard"] = FakeDashboard(False)
        await ui.cmd_dashboard(FakeUpdate(self.chat), self.ctx())
        self.assertIn("127.0.0.1:8765", self.chat.sent[-1][0])
        self.app.bot_data["dashboard"] = FakeDashboard(True)
        await ui.cmd_dashboard(FakeUpdate(self.chat), self.ctx())
        text, kwargs = self.chat.sent[-1]
        self.assertEqual(kwargs["reply_markup"].inline_keyboard[0][0].url, "https://m.example.com/login?t=abc")
        self.assertNotIn("login?t", text)

    async def test_miniapp_button_when_it_is_on(self):
        await ui.cmd_menu(FakeUpdate(self.chat), self.ctx())
        self.assertIsNone(self.chat.sent[-1][1]["reply_markup"].inline_keyboard[0][0].web_app)
        self.app.bot_data["miniapp"] = SimpleNamespace(url="https://annunci.rete.ts.net")
        for command in (ui.cmd_menu, ui.cmd_dashboard):
            await command(FakeUpdate(self.chat), self.ctx())
            button = self.chat.sent[-1][1]["reply_markup"].inline_keyboard[0][0]
            self.assertEqual(button.web_app.url, "https://annunci.rete.ts.net")
        code = await self.invite_code()
        bot = FakeTelegramBot()
        await ui.cmd_start(FakeUpdate(FakeChat(chat_id=99)), self.ctx_with_bot(bot, [code]))
        self.assertEqual(bot.menu_buttons[99].web_app.url, "https://annunci.rete.ts.net")
        await ui.on_button(FakeUpdate(self.chat, data="ud:99"), self.ctx_with_bot(bot))
        self.assertEqual(bot.menu_buttons[99].type, "default")

    async def test_register_handlers(self):
        app = FakeApp({"store": self.store})
        ui.register(app)
        self.assertEqual(len(app.handlers), 22)
        self.assertEqual(app.error_handlers, [ui.on_error])

    async def test_friend_who_blocked_the_bot_is_added_and_owner_is_told(self):
        code = await self.invite_code()
        friend = FakeChat(chat_id=99, blocked=True)
        bot = FakeTelegramBot()
        await ui.cmd_start(FakeUpdate(friend, user=FakeUser("Luca")), self.ctx_with_bot(bot, [code]))
        self.assertTrue(ui.is_authorized(self.store, 99))
        self.assertEqual(bot.messages[0][0], CHAT_ID)
        self.assertIn("Luca si è collegato", bot.messages[0][1])
        self.assertIn("ha bloccato il bot", bot.messages[0][1])

    async def test_error_handler_never_raises(self):
        class Ctx:
            error = None

        ctx = Ctx()
        for err in (Forbidden("blocked"), BadRequest("bad"), RuntimeError("boom")):
            ctx.error = err
            await ui.on_error(FakeUpdate(FakeChat(chat_id=99)), ctx)
            await ui.on_error(None, ctx)

    async def invite_code(self):
        bot = FakeTelegramBot()
        await ui.cmd_invita(FakeUpdate(self.chat), self.ctx_with_bot(bot))
        text = self.chat.sent[-1][0]
        self.assertIn("https://t.me/MonitorAnnunciBot?start=inv_", text)
        return text.split("?start=")[1].split()[0]

    def ctx_with_bot(self, bot, args=None):
        return FakeContext(self.app, {}, args, bot)

    async def test_invite_link_connects_a_friend(self):
        code = await self.invite_code()
        friend = FakeChat(chat_id=99)
        bot = FakeTelegramBot()
        await ui.cmd_start(FakeUpdate(friend, user=FakeUser("Luca Rossi")), self.ctx_with_bot(bot, [code]))
        self.assertTrue(ui.is_authorized(self.store, 99))
        self.assertEqual(ui.recipients(self.store), [CHAT_ID, 99])
        self.assertIn("Sei collegato", friend.sent[0][0])
        self.assertIn("Monitor annunci", friend.sent[1][0])
        self.assertEqual(bot.messages, [(CHAT_ID, "Luca Rossi si è collegato con il tuo link d'invito.")])

    async def test_friend_can_manage_everything(self):
        code = await self.invite_code()
        friend = FakeChat(chat_id=99)
        await ui.cmd_start(FakeUpdate(friend), self.ctx_with_bot(FakeTelegramBot(), [code]))
        await ui.on_button(FakeUpdate(friend, data="p"), FakeContext(self.app, {}))
        self.assertTrue(self.store.paused)

    async def test_invite_link_works_only_once(self):
        code = await self.invite_code()
        await ui.cmd_start(FakeUpdate(FakeChat(chat_id=99)), self.ctx_with_bot(FakeTelegramBot(), [code]))
        stranger = FakeChat(chat_id=100)
        await ui.cmd_start(FakeUpdate(stranger), self.ctx_with_bot(FakeTelegramBot(), [code]))
        self.assertFalse(ui.is_authorized(self.store, 100))
        self.assertIn("scaduto", stranger.sent[0][0])

    async def test_expired_invite_is_rejected(self):
        code = await self.invite_code()
        self.store.db.execute("UPDATE invites SET expires_at=0")
        stranger = FakeChat(chat_id=100)
        await ui.cmd_start(FakeUpdate(stranger), self.ctx_with_bot(FakeTelegramBot(), [code]))
        self.assertFalse(ui.is_authorized(self.store, 100))

    async def test_start_without_invite_is_ignored(self):
        stranger = FakeChat(chat_id=100)
        await ui.cmd_start(FakeUpdate(stranger), self.ctx_with_bot(FakeTelegramBot(), []))
        await ui.cmd_start(FakeUpdate(stranger), self.ctx_with_bot(FakeTelegramBot(), ["inv_inventato"]))
        self.assertFalse(ui.is_authorized(self.store, 100))
        self.assertEqual(len(stranger.sent), 1)
        await ui.on_button(FakeUpdate(stranger, data="p"), FakeContext(self.app, {}))
        self.assertFalse(self.store.paused)

    async def test_invite_ignored_in_groups(self):
        code = await self.invite_code()
        group = FakeChat(chat_id=-100123, chat_type="supergroup")
        await ui.cmd_start(FakeUpdate(group), self.ctx_with_bot(FakeTelegramBot(), [code]))
        self.assertFalse(ui.is_authorized(self.store, -100123))

    async def test_owner_removes_a_user(self):
        self.store.add_user(99, "Luca", CHAT_ID)
        await ui.cmd_utenti(FakeUpdate(self.chat), self.ctx())
        self.assertIn("Luca", self.chat.sent[-1][0])
        bot = FakeTelegramBot()
        update = FakeUpdate(self.chat, data="ud:99")
        await ui.on_button(update, self.ctx_with_bot(bot))
        self.assertFalse(ui.is_authorized(self.store, 99))
        self.assertEqual(bot.messages[0][0], 99)
        self.assertIn("Solo tu", update.callback_query.edits[-1][0])

    async def test_friend_cannot_remove_users(self):
        self.store.add_user(99, "Luca", CHAT_ID)
        self.store.add_user(98, "Marco", CHAT_ID)
        await ui.on_button(FakeUpdate(FakeChat(chat_id=99), data="ud:98"), FakeContext(self.app, {}))
        self.assertTrue(ui.is_authorized(self.store, 98))

    async def test_authorized_filter(self):
        self.store.add_user(99, "Luca", CHAT_ID)
        f = ui.AuthorizedChat(self.store)

        class Msg:
            def __init__(self, chat_id):
                self.chat = FakeChat(chat_id)

        self.assertTrue(f.filter(Msg(CHAT_ID)))
        self.assertTrue(f.filter(Msg(99)))
        self.assertFalse(f.filter(Msg(100)))


@unittest.skipUnless(HAS_PTB, "python-telegram-bot non installato")
class ShutdownTest(unittest.IsolatedAsyncioTestCase):
    async def test_on_stop_stops_monitor_and_dashboard_before_the_bot(self):
        import main

        with patch_config():
            store = temp_storage()
            monitor = Monitor(store, FakeNotifier(), {"EBAY_IT": FakeSource("EBAY_IT")})
            task = asyncio.create_task(monitor.run_forever())
            await asyncio.sleep(0.1)

            class FakeDashboard:
                stopped = False

                async def stop(self):
                    FakeDashboard.stopped = True

            app = FakeApp({"monitor": monitor, "monitor_task": task, "dashboard": FakeDashboard()})
            await main.on_stop(app)
            self.assertTrue(task.done())
            self.assertFalse(task.cancelled())
            self.assertTrue(FakeDashboard.stopped)


if __name__ == "__main__":
    unittest.main()


class PhotoUploadTest(unittest.IsolatedAsyncioTestCase):
    async def test_subito_photos_are_downloaded_and_uploaded(self):
        import httpx
        from notifier import Notifier
        seen = []

        def handler(request):
            seen.append(str(request.url))
            return httpx.Response(200, content=b"\xff\xd8jpeg")

        bot = FakeBot()
        http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        item = make_listing("1", images=["https://img/1", "https://img/2"], source="EBAY_IT")
        item.source = "subito"
        self.assertTrue(await Notifier(bot, lambda: [CHAT_ID], http=http).send_listing(item, "x"))
        self.assertEqual(seen, ["https://img/1", "https://img/2"])
        ebay = make_listing("2", images=["https://img/3"])
        await Notifier(bot, lambda: [CHAT_ID], http=http).send_listing(ebay, "x")
        self.assertEqual(len(seen), 2)
