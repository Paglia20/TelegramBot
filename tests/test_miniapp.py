"""La mini app è su internet: questi test controllano soprattutto chi NON deve entrare."""
import base64
import hashlib
import hmac
import json
import re
import time
import unittest
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlencode

from starlette.testclient import TestClient

import config
import main
import miniapp as module
from dashboard import Dashboard, EventLog
from miniapp import MiniApp, Sessions, public_host, verify_init_data
from monitor import Monitor
from tests.helpers import FakeNotifier, FakeSource, make_listing, patch_config, temp_storage

TOKEN = "123456:TOKEN-DI-PROVA"
OWNER, GUEST, STRANGER = 42, 99, 7
URL = "https://annunci.rete-prova.ts.net"
VECTOR = "d30f089e27130678ccf82136670406a5ca91556c3772689e989b268463b8a1c0"
JSON = {"Content-Type": "application/json"}


def signed(user_id=OWNER, token=TOKEN, age=0, **extra) -> str:
    """Come lo prepara Telegram, compreso il campo "signature" che entra nel calcolo."""
    fields = {"auth_date": str(int(time.time() - age)), "query_id": "AAE", "signature": "abc-_",
              "user": json.dumps({"id": user_id, "first_name": "Nome & C", "language_code": "it"}), **extra}
    check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    return urlencode({**fields, "hash": hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()})


class SignatureTest(unittest.TestCase):
    def check(self, data, max_age=900):
        return verify_init_data(data, TOKEN, max_age)

    def test_authentic(self):
        self.assertEqual(self.check(signed()), OWNER)

    def test_known_vector(self):
        """Valore calcolato a parte con openssl: il test non si fida della stessa funzione che firma."""
        data = "auth_date=1700000000&user=%7B%22id%22%3A42%7D&hash=" + VECTOR
        self.assertEqual(verify_init_data(data, TOKEN, 900, now=1700000010), 42)

    def test_rejected(self):
        good = signed()
        cases = {
            "vuoto": "", "testo a caso": "ciao", "senza hash": good.split("&hash=")[0],
            "hash vuoto": good.split("&hash=")[0] + "&hash=", "hash non ascii": good.split("&hash=")[0] + "&hash=%C3%A8",
            "utente cambiato": good.replace("42", "43"), "campo aggiunto": good + "&admin=1",
            "campo ripetuto": good + "&auth_date=1", "altro bot": signed(token="999:ALTRO"),
            "vecchio": signed(age=901), "dal futuro": signed(age=-120),
            "utente non numerico": signed(user=json.dumps({"id": "42"})), "id vero/falso": signed(user='{"id": true}'),
            "utente rotto": signed(user="[]"), "data rotta": signed(auth_date="domani"),
        }
        for name, data in cases.items():
            with self.subTest(name):
                self.assertIsNone(self.check(data))
        self.assertIsNone(verify_init_data(signed(token=""), "", 900))

    def test_public_host(self):
        self.assertEqual(public_host(URL), "annunci.rete-prova.ts.net")
        for bad in ("", "http://annunci.ts.net", "annunci.ts.net", "https://", URL + "/pagina", URL + "?a=1"):
            self.assertEqual(public_host(bad), "", bad)


class MiniAppCase(unittest.TestCase):
    def setUp(self):
        self.patcher = patch_config(MINIAPP_URL=URL, TELEGRAM_TOKEN=TOKEN, TELEGRAM_CHAT_ID=OWNER)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.store = temp_storage()
        sources = {}
        for gid in ("subito", "vinted", "kleinanzeigen"):
            src = FakeSource("EBAY_IT")
            src.id = src.group = gid
            src.quota_group = None
            sources[gid] = src
        self.monitor = Monitor(self.store, FakeNotifier(), sources)
        self.bot = SimpleNamespace(username="ProvaBot", send_message=mock.AsyncMock(),
                                   set_chat_menu_button=mock.AsyncMock())
        self.miniapp = MiniApp(Dashboard(self.store, self.monitor, EventLog()), self.bot)

    def client(self, base_url=URL, address="127.0.0.1"):
        """Tutto arriva da 127.0.0.1, come succede davvero dietro Funnel."""
        return TestClient(self.miniapp.app, base_url=base_url, client=(address, 50000), follow_redirects=False)

    def login(self, user_id=OWNER):
        c = self.client()
        res = c.post("/api/login", json={"init_data": signed(user_id)})
        self.assertEqual(res.status_code, 200)
        c.headers["Authorization"] = "Bearer " + res.json()["token"]
        return c


class DoorTest(MiniAppCase):
    def test_every_route_is_closed_without_login(self):
        c = self.client()
        checked = 0
        for route in self.miniapp.app.routes:
            path = re.sub(r"\{\w+(:int)?\}", "1", route.path)
            for method in route.methods:
                if module.PUBLIC_PATHS.get(path) == method:
                    continue
                with self.subTest(f"{method} {path}"):
                    self.assertEqual(c.request(method, path, headers=JSON).status_code, 401)
                    checked += 1
        self.assertGreater(checked, 12)
        self.assertEqual(set(module.PUBLIC_PATHS), {"/", "/api/login"})

    def test_dashboard_routes_do_not_leak_here(self):
        for path in ("/login", "/api/interval", "/docs", "/.env", "/app.js/../../config.py", "/%2e%2e/config.py"):
            self.assertEqual(self.client().get(path).status_code, 401, path)
            self.assertEqual(self.login().get(path).status_code, 404, path)

    def test_public_files_say_nothing_about_the_user(self):
        self.store.add_keyword("parola-segreta")
        res = self.client().get("/")
        self.assertEqual(res.status_code, 200)
        for secret in ("parola-segreta", TOKEN, "Nome & C", f": {OWNER}"):
            self.assertNotIn(secret, res.text)
        self.assertNotIn(signed(), res.text)

    def test_wrong_keys(self):
        good = self.login().headers["Authorization"].split()[1]
        for value in ("", "Bearer", "Bearer ", "Bearer x", f"Basic {good}", good, f"Bearer {good}x"):
            self.assertEqual(self.client().get("/api/status", headers={"Authorization": value}).status_code, 401, value)
        c = self.client()
        c.cookies.set("monitor_session", good)
        self.assertEqual(c.get(f"/api/status?token={good}").status_code, 401)

    def test_login_refusals_all_look_the_same(self):
        answers = set()
        for data in (signed(STRANGER), signed(token="999:ALTRO"), signed(age=3600), "", None, 5, ["x"]):
            res = self.client().post("/api/login", json={"init_data": data})
            answers.add((res.status_code, res.text))
        self.assertEqual(len(answers), 1)
        self.assertEqual(answers.pop()[0], 403)

    def test_no_owner_configured_means_nobody(self):
        with mock.patch.object(config, "TELEGRAM_CHAT_ID", 0):
            self.assertEqual(self.client().post("/api/login", json={"init_data": signed()}).status_code, 403)

    def test_removed_guest_is_out_at_once(self):
        self.store.add_user(GUEST, "Luca")
        c = self.login(GUEST)
        self.assertEqual(c.get("/api/status").status_code, 200)
        self.store.remove_user(GUEST)
        self.assertEqual(c.get("/api/status").status_code, 401)

    def test_session_expires_and_can_be_revoked(self):
        c = self.login()
        later = time.time() + config.MINIAPP_SESSION_HOURS * 3600 + 1
        with mock.patch.object(module.time, "time", lambda: later):
            self.assertEqual(c.get("/api/status").status_code, 401)
        self.assertEqual(c.get("/api/status").status_code, 200)
        self.assertEqual(self.miniapp.sessions.clear(), 1)
        self.assertEqual(c.get("/api/status").status_code, 401)

    def test_sessions_are_limited_per_person(self):
        s = Sessions()
        other = s.create(GUEST)
        tokens = [s.create(OWNER) for _ in range(module.MAX_SESSIONS_PER_USER + 3)]
        self.assertEqual(sum(s.user(t) == OWNER for t in tokens), module.MAX_SESSIONS_PER_USER)
        self.assertEqual(s.user(tokens[-1]), OWNER)
        self.assertEqual(s.user(other), GUEST)

    def test_other_hosts_are_refused(self):
        for base in ("http://127.0.0.1:8766", "http://localhost:8766", "https://evil.example"):
            self.assertEqual(self.client(base).get("/").status_code, 400, base)

    def test_mac_dashboard_refuses_the_public_address(self):
        """Anche se per sbaglio Funnel puntasse alla porta della dashboard del Mac."""
        c = TestClient(self.miniapp.dashboard.app, base_url=URL, client=("127.0.0.1", 1))
        for path in ("/", "/api/status"):
            self.assertEqual(c.get(path).status_code, 400)

    def test_only_small_json_requests(self):
        c = self.login()
        self.assertEqual(c.post("/api/pause", content="paused=1").status_code, 403)
        self.assertEqual(c.post("/api/keywords", json={"terms": "a" * 20000}).status_code, 413)
        self.assertEqual(self.client().post("/api/login", json={"init_data": "a" * 20000}).status_code, 413)

        def chunks():
            for _ in range(30):
                yield b"a" * 1000
        self.assertEqual(self.client().post("/api/login", content=chunks(), headers=JSON).status_code, 413)

    def test_security_headers_also_on_errors(self):
        for res in (self.client().get("/"), self.client().get("/api/status"), self.login().get("/niente")):
            csp = res.headers["content-security-policy"]
            self.assertIn("default-src 'none'", csp)
            self.assertIn("frame-ancestors https://web.telegram.org", csp)
            self.assertNotIn("unsafe", csp)
            self.assertEqual(res.headers["cache-control"], "no-store")
            self.assertNotIn("access-control-allow-origin", res.headers)

    def test_only_our_code_can_run_in_the_page(self):
        res = self.client().get("/")
        scripts = re.findall(r"<script>(.*?)</script>", res.text, re.S)
        styles = re.findall(r"<style>(.*?)</style>", res.text, re.S)
        self.assertEqual((len(scripts), len(styles), res.text.count("<script")), (1, 1, 2))
        for text in scripts + styles:
            mark = base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()
            self.assertIn(f"'sha256-{mark}'", res.headers["content-security-policy"])
        rest = res.text.replace(scripts[0], "").replace(styles[0], "")
        self.assertNotRegex(rest, r"\son\w+=|\sstyle=")
        self.assertNotRegex(scripts[0], r"innerHTML|insertAdjacentHTML|document\.write|eval\(")

    def test_opening_takes_two_small_requests(self):
        c = self.client()
        page = c.get("/")
        self.assertEqual(page.headers["content-encoding"], "gzip")
        self.assertLess(page.num_bytes_downloaded, 20_000)
        self.assertNotRegex(page.text, r'(src|href)="/')  # niente altro da scaricare dal bot
        login = c.post("/api/login", json={"init_data": signed()}).json()
        c.headers["Authorization"] = "Bearer " + login["token"]
        self.assertEqual(set(login["status"]), set(c.get("/api/status").json()))
        self.store.add_user(GUEST, "Luca")
        guest = c.post("/api/login", json={"init_data": signed(GUEST)}).json()["status"]
        self.assertEqual((guest["owner"], guest["people"]), (False, None))
        self.assertNotIn("status", c.post("/api/login", json={"init_data": signed() + "x"}).json())


class CommandsTest(MiniAppCase):
    def test_status_and_commands(self):
        c = self.login()
        self.assertEqual(c.post("/api/keywords", json={"terms": "ferrari f40"}).json()["added"], ["ferrari f40"])
        c.post("/api/pause", json={"paused": True})
        c.post("/api/groups/vinted", json={"enabled": False})
        status = c.get("/api/status").json()
        self.assertTrue(status["paused"] and status["owner"])
        self.assertEqual([(u["id"], u["position"]) for u in status["units"]],
                         [("subito", 1), ("kleinanzeigen", 2), ("vinted", 0)])
        self.assertEqual(status["units"][0]["groups"], ["subito"])

    def test_priority(self):
        c = self.login()
        self.assertEqual(c.post("/api/priority", json={"order": ["vinted", "subito", "kleinanzeigen"]}).status_code, 200)
        self.assertEqual(self.monitor.units(), ["vinted", "subito", "kleinanzeigen"])
        for bad in (None, "vinted", [], ["vinted"], ["vinted", "vinted", "subito"], [1, 2, 3], [["a"], None, {}]):
            self.assertEqual(c.post("/api/priority", json={"order": bad}).status_code, 409, bad)
        c.post("/api/priority", json={"reset": True})
        self.assertEqual(self.monitor.units(), ["subito", "kleinanzeigen", "vinted"])

    def add_ads(self):
        self.store.add_keyword("rolex")
        rows = [("1", "subito", "rolex", 100, "EUR", None), ("2", "vinted", "rolex", 100, "GBP", None),
                ("3", "vinted", "lego", 100, "USD", None), ("4", "subito", "lego", None, None, None),
                ("5", "subito", "lego", 3000, "CZK", None), ("6", "subito", "rolex", 50, "XYZ", None),
                ("7", "subito", "rolex", 100, "EUR", "ebay:1")]
        for key, source, word, price, currency, dup in rows:
            self.store.insert_seen(make_listing(key, key, source=source, price=price, currency=currency), key, word, dup)

    def titles(self, c, **query):
        res = c.get("/api/listings", params=query)
        self.assertEqual(res.status_code, 200, res.text)
        return sorted(r["title"] for r in res.json()["listings"])

    def test_window(self):
        c = self.login()
        unit = c.get("/api/status").json()["units"][0]
        self.assertEqual((unit["window"], unit["window_default"]), (None, 7200))
        for seconds, code in ((0, 200), (3600, 400), ("7200", 400), (True, 400), (None, 200), (2592000, 200)):
            self.assertEqual(c.post("/api/windows/subito", json={"seconds": seconds}, headers=JSON).status_code, code, seconds)
        self.assertEqual(c.post("/api/windows/subito", json={}, headers=JSON).status_code, 400)
        self.assertEqual(c.post("/api/windows/boh", json={"seconds": 0}, headers=JSON).status_code, 404)
        self.assertEqual(self.store.windows, {"subito": 2592000})
        self.assertEqual(c.get("/api/status").json()["windows"]["high"], ["Subito.it"])

    def test_listing_filters(self):
        self.add_ads()
        c = self.login()
        self.assertEqual(self.titles(c), ["1", "2", "3", "4", "5", "6"])  # il doppione 7 no
        self.assertEqual(self.titles(c, keyword="rolex"), ["1", "2", "6"])
        self.assertEqual(self.titles(c, source="vinted"), ["2", "3"])
        # 100 GBP = 119 EUR, 100 USD = 93 EUR, 3000 CZK = 122 EUR. Senza prezzo o valuta ignota: esclusi.
        self.assertEqual(self.titles(c, min=100), ["1", "2", "5"])
        self.assertEqual(self.titles(c, max=100), ["1", "3"])
        self.assertEqual(self.titles(c, min=95, max=120, keyword="rolex", source="vinted"), ["2"])
        self.assertEqual(self.titles(c, keyword="' OR 1=1 --"), [])
        self.assertEqual(self.titles(c, source="inesistente"), [])
        data = c.get("/api/listings", params={"limit": 2}).json()
        self.assertEqual((data["total"], len(data["listings"])), (6, 2))
        self.assertEqual(data["keywords"], ["rolex", "lego"])
        self.assertEqual([s["id"] for s in data["sources"]], ["subito", "vinted"])
        for bad in ({"min": "-1"}, {"max": "nan"}, {"max": "inf"}, {"min": "dieci"}, {"limit": "x"}):
            self.assertEqual(c.get("/api/listings", params=bad).status_code, 400, bad)
        self.assertEqual(len(c.get("/api/listings", params={"limit": 999999}).json()["listings"]), 6)
        self.assertNotIn("recent", c.get("/api/status").json())

    def test_ebay_can_be_filtered_whole_or_by_market(self):
        c = self.login()
        for market in ("EBAY_IT", "EBAY_DE"):
            self.monitor.sources[market] = FakeSource(market)
            self.monitor.sources[market].quota_group = "ebay"
            self.store.insert_seen(make_listing(market, market, source=market), market, "lego")
        self.assertEqual(self.titles(c, source="ebay"), ["EBAY_DE", "EBAY_IT"])
        self.assertEqual(self.titles(c, source="EBAY_DE"), ["EBAY_DE"])
        options = c.get("/api/listings").json()["sources"]
        self.assertEqual([(s["id"], s["part"]) for s in options],
                         [("ebay", False), ("EBAY_IT", True), ("EBAY_DE", True)])

    def test_saved_listings_are_personal(self):
        self.add_ads()
        self.store.add_user(GUEST, "Luca")
        owner, guest = self.login(), self.login(GUEST)
        code = next(r["code"] for r in owner.get("/api/listings").json()["listings"] if r["title"] == "3")
        self.assertEqual(owner.post("/api/saved", json={"code": code, "saved": True}).status_code, 200)
        self.assertEqual(self.titles(owner, saved=1), ["3"])
        self.assertEqual(self.titles(guest, saved=1), [])
        self.assertEqual([r["title"] for r in owner.get("/api/listings").json()["listings"] if r["saved"]], ["3"])
        self.store.db.execute("UPDATE seen SET last_seen=0")
        self.store.prune_seen(45)
        self.assertEqual(self.titles(owner), ["3"])  # i salvati restano anche quando lo storico si pulisce
        owner.post("/api/saved", json={"code": code, "saved": False})
        self.assertEqual(self.titles(owner, saved=1), [])
        for bad in ({}, {"code": "x"}, {"code": ["a"]}):
            self.assertEqual(owner.post("/api/saved", json=bad).status_code, 404)

    def test_edit_a_keyword(self):
        c = self.login()
        c.post("/api/keywords", json={"terms": "rolex", "sources": ["vinted"]})
        c.post("/api/keywords", json={"terms": "lego"})
        rolex, lego = c.get("/api/status").json()["keywords"]
        self.assertEqual((rolex["sources"], rolex["min"], lego["sources"], lego["max"]), (["vinted"], None, None, None))
        path = f"/api/keywords/{rolex['id']}"
        self.assertEqual(c.post(path, json={"sources": ["subito", "vinted"], "min": 50, "max": None}).status_code, 200)
        k = self.store.keyword(rolex["id"])
        self.assertEqual((set(k.units), k.price_min, k.price_max), ({"subito", "vinted"}, 50, None))
        for bad in ({"sources": []}, {"sources": ["boh"]}, {"sources": "vinted"}, {"sources": [1]}, {"min": -1},
                    {"min": "5"}, {"max": True}, {"min": 60, "max": 50}, {"max": 10}):
            self.assertEqual(c.post(path, json=bad).status_code, 400, bad)
        self.assertEqual(self.store.keyword(rolex["id"]), k)
        c.post(path, json={"sources": None, "min": None})
        k = self.store.keyword(rolex["id"])
        self.assertEqual((k.units, k.price_min), (None, None))
        self.assertEqual(c.post("/api/keywords/999", json={}).status_code, 404)

    def test_clear_database(self):
        self.add_ads()
        self.store.add_user(GUEST, "Luca")
        owner, guest = self.login(), self.login(GUEST)
        before = self.store.seen_count()
        self.assertEqual(guest.post("/api/clear", json={"confirm": True}).status_code, 403)
        self.assertEqual(owner.post("/api/clear", json={}).status_code, 400)
        with mock.patch.object(self.store, "backup", side_effect=OSError("disco pieno")):
            self.assertEqual(owner.post("/api/clear", json={"confirm": True}).status_code, 500)
        self.assertEqual(self.store.seen_count(), before)
        self.assertEqual(owner.post("/api/clear", json={"confirm": True}).json()["removed"], before)
        self.assertEqual(self.titles(owner), [])

    def test_people_are_for_the_owner_only(self):
        self.store.add_user(GUEST, "Luca")
        guest, owner = self.login(GUEST), self.login()
        self.assertIsNone(guest.get("/api/status").json()["people"])
        self.assertEqual(guest.post("/api/people/invite", json={}).status_code, 403)
        self.assertEqual(guest.request("DELETE", f"/api/people/{GUEST}", json={}).status_code, 403)
        self.assertTrue(self.store.is_user(GUEST))
        self.assertIn("https://t.me/ProvaBot?start=inv_", owner.post("/api/people/invite", json={}).json()["link"])
        self.assertEqual(owner.request("DELETE", f"/api/people/{GUEST}", json={}).json()["removed"], "Luca")
        self.assertEqual(guest.get("/api/status").status_code, 401)
        self.assertEqual(self.bot.send_message.await_args.args[0], GUEST)


class StartTest(unittest.IsolatedAsyncioTestCase):
    async def start(self, url, port=0):
        bot = SimpleNamespace(set_chat_menu_button=mock.AsyncMock())
        store = temp_storage()
        store.add_user(GUEST, "Luca")
        app = SimpleNamespace(bot=bot, bot_data={"store": store})
        with patch_config(MINIAPP_URL=url, MINIAPP_PORT=port, TELEGRAM_CHAT_ID=OWNER, TELEGRAM_TOKEN=TOKEN):
            dashboard = Dashboard(store, Monitor(store, FakeNotifier(), {}), EventLog())
            await main.start_miniapp(app, dashboard)
        return app, bot.set_chat_menu_button.await_args_list

    async def test_button_only_in_allowed_chats_and_local_port(self):
        app, calls = await self.start(URL)
        server, _ = app.bot_data["miniapp"]._running
        self.assertEqual(server.servers[0].sockets[0].getsockname()[0], "127.0.0.1")
        self.assertEqual([c.kwargs["chat_id"] for c in calls], [OWNER, GUEST])
        self.assertEqual(calls[0].kwargs["menu_button"].web_app.url, URL)
        await app.bot_data["miniapp"].stop()

    async def test_off_or_wrong_address(self):
        for url, port in (("", 0), ("http://annunci.ts.net", 0), (URL, config.DASHBOARD_PORT)):
            app, calls = await self.start(url, port)
            self.assertNotIn("miniapp", app.bot_data)
            self.assertEqual(calls[0].kwargs["menu_button"].type, "default")


class OutsideCheckTest(MiniAppCase):
    def test_check_script(self):
        from scripts import check_miniapp
        self.assertTrue(all(ok for ok, _ in check_miniapp.check(self.client())))
        mac = TestClient(self.miniapp.dashboard.app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 1))
        self.assertFalse(all(ok for ok, _ in check_miniapp.check(mac)))
