"""Mini app Telegram: la dashboard per il telefono, raggiungibile da internet tramite Tailscale Funnel.

È un server separato da quello della dashboard del Mac, su un'altra porta, perché le regole sono opposte:
la dashboard del Mac si fida di chi la apre da quel computer, la mini app non si fida di nessuno.
Funnel inoltra le richieste da 127.0.0.1, quindi qui "arriva da questo computer" non vuol dire niente.

Come si entra:
1. Telegram consegna alla pagina "initData", cioè chi sei e quando hai aperto, firmato con il token del bot.
2. La pagina lo manda a /api/login. Il server ricalcola la firma, controlla che sia recente e che la persona
   sia il proprietario o un invitato.
3. Il server risponde con una chiave casuale che vale qualche ora e vive solo nella memoria della pagina.
   Ogni richiesta deve portarla, e ogni volta si ricontrolla che la persona sia ancora autorizzata.
"""
import base64
import hashlib
import hmac
import json
import logging
import secrets
import sqlite3
import time
from typing import Optional
from urllib.parse import parse_qsl, urlsplit

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

import config
import telegram_ui
from dashboard import MAX_BODY_BYTES, ApiError, Dashboard, serve_app, stop_app
from monitor import WINDOW_HELP, WINDOW_WARNING, source_group, window_text
from telegram_panel import unit_name

log = logging.getLogger(__name__)

WEB = config.BASE_DIR / "web"
HOST = "127.0.0.1"  # mai 0.0.0.0: da fuori si passa solo da Funnel
MAX_SESSIONS_PER_USER = 5
CLOCK_TOLERANCE_SECONDS = 60
MAX_LISTINGS = 300  # annunci mostrati al massimo in una volta
MAX_CONNECTIONS = 40
PUBLIC_PATHS = {"/": "GET", "/api/login": "POST"}

SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=31536000",
    "X-Robots-Tag": "noindex, nofollow",
}


def build_page() -> tuple:
    """(pagina, regole CSP). Stile e script stanno dentro la pagina, così dal telefono basta una sola richiesta.

    La CSP ammette solo questi due blocchi esatti, riconosciuti dalla loro impronta: uno script infilato
    nella pagina da altri non parte. La pagina si può incorniciare solo in Telegram Web.
    """
    page, marks = (WEB / "app.html").read_text(encoding="utf-8"), []
    for name, link, tag in (("app.css", '<link rel="stylesheet" href="/app.css">', "style"),
                            ("app.js", '<script src="/app.js"></script>', "script")):
        text = (WEB / name).read_text(encoding="utf-8")
        if page.count(link) != 1 or f"</{tag}" in text or "<!--" in text:
            raise ValueError(f"web/{name} non si può inserire in app.html")
        page = page.replace(link, f"<{tag}>{text}</{tag}>")
        marks.append("'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'")
    return page, (f"default-src 'none'; script-src {marks[1]} https://telegram.org; style-src {marks[0]}; "
                  "img-src https: data:; connect-src 'self'; base-uri 'none'; form-action 'none'; "
                  "frame-ancestors https://web.telegram.org")


def verify_init_data(init_data: str, bot_token: str, max_age: float, now: Optional[float] = None) -> Optional[int]:
    """Id dell'utente Telegram se initData è autentico e recente, altrimenti None.

    https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
    """
    if not bot_token or not init_data:
        return None
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True, max_num_fields=30)
        fields = dict(pairs)
        if len(fields) != len(pairs):  # campi ripetuti: non è un messaggio di Telegram
            return None
        received = fields.pop("hash", "")
        check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
        secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected.encode(), received.encode()):
            return None
        age = (time.time() if now is None else now) - int(fields["auth_date"])
        if not -CLOCK_TOLERANCE_SECONDS <= age <= max_age:
            return None
        user_id = json.loads(fields["user"])["id"]
    except (ValueError, KeyError, TypeError):
        return None
    return user_id if type(user_id) is int and user_id > 0 else None


def public_host(url: str) -> str:
    """Nome del sito in MINIAPP_URL, vuoto se l'indirizzo non va bene."""
    parts = urlsplit(url)
    ok = parts.scheme == "https" and parts.hostname and parts.path in ("", "/") and not parts.query
    return parts.hostname.lower() if ok else ""


class Sessions:
    """Chiavi d'accesso, solo in memoria e solo come impronta: se il bot si riavvia si riapre la mini app."""

    def __init__(self):
        self._items: dict = {}

    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def create(self, user_id: int) -> str:
        now = time.time()
        self._items = {h: s for h, s in self._items.items() if s[1] > now}
        mine = sorted((s[1], h) for h, s in self._items.items() if s[0] == user_id)
        for _, h in mine[:max(0, len(mine) - MAX_SESSIONS_PER_USER + 1)]:
            del self._items[h]
        token = secrets.token_urlsafe(32)
        self._items[self._hash(token)] = (user_id, now + config.MINIAPP_SESSION_HOURS * 3600)
        return token

    def user(self, token: str) -> Optional[int]:
        user_id, expires = self._items.get(self._hash(token), (None, 0))
        return user_id if expires > time.time() else None

    def clear(self) -> int:
        n = len(self._items)
        self._items.clear()
        return n


class _Gate(BaseHTTPMiddleware):
    """Tutto è chiuso, tranne PUBLIC_PATHS. Una rotta nuova nasce quindi protetta."""

    def __init__(self, app, miniapp: "MiniApp"):
        super().__init__(app)
        self.miniapp = miniapp

    async def dispatch(self, request: Request, call_next):
        response = self._check(request) or await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers[key] = value
        response.headers["Content-Security-Policy"] = self.miniapp.csp
        return response

    def _check(self, request: Request) -> Optional[Response]:
        if request.method not in ("GET", "HEAD"):
            if not request.headers.get("content-type", "").startswith("application/json"):
                return JSONResponse({"error": "richiesta non autorizzata"}, status_code=403)
            length = request.headers.get("content-length", "")
            if length.isdigit() and int(length) > MAX_BODY_BYTES:
                return JSONResponse({"error": "richiesta troppo grande"}, status_code=413)
        if PUBLIC_PATHS.get(request.url.path) == request.method:
            return None
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        user_id = self.miniapp.sessions.user(token) if scheme == "Bearer" and token else None
        if user_id is None or not telegram_ui.is_authorized(self.miniapp.store, user_id):
            return JSONResponse({"error": "accesso richiesto"}, status_code=401)
        request.state.user_id = user_id
        return None


class MiniApp:
    def __init__(self, dashboard: Dashboard, bot):
        self.dashboard = dashboard
        self.store = dashboard.store
        self.monitor = dashboard.monitor
        self.bot = bot
        self.url = config.MINIAPP_URL
        self.sessions = Sessions()
        self._refused = 0
        self._refused_logged_at = 0.0
        self._running = None
        self.page, self.csp = build_page()
        self.app = self._build_app()

    def _build_app(self) -> Starlette:
        d = self.dashboard
        routes = [
            Route("/", self._page, methods=["GET"]),
            Route("/api/login", self._login, methods=["POST"]),
            Route("/api/status", self._status, methods=["GET"]),
            Route("/api/listings", self._listings, methods=["GET"]),
            Route("/api/clear", self._clear, methods=["POST"]),
            Route("/api/saved", self._save, methods=["POST"]),
            Route("/api/priority", self._priority, methods=["POST"]),
            Route("/api/people/invite", self._invite, methods=["POST"]),
            Route("/api/people/{chat_id:int}", self._remove_person, methods=["DELETE"]),
            # Stessi comandi della dashboard del Mac.
            Route("/api/pause", d._pause, methods=["POST"]),
            Route("/api/run", d._run, methods=["POST"]),
            Route("/api/keywords", d._add_keywords, methods=["POST"]),
            Route("/api/keywords/{item_id:int}", d._edit_keyword, methods=["POST"]),
            Route("/api/keywords/{item_id:int}", d._remove_keyword, methods=["DELETE"]),
            Route("/api/always", d._add_always, methods=["POST"]),
            Route("/api/always/where", d._always_where, methods=["POST"]),
            Route("/api/always/{item_id:int}", d._remove_always, methods=["DELETE"]),
            Route("/api/excludes", d._add_excludes, methods=["POST"]),
            Route("/api/excludes/{item_id:int}", d._remove_exclude, methods=["DELETE"]),
            Route("/api/markets/{market_id}", d._market, methods=["POST"]),
            Route("/api/groups/{group_id}", d._group, methods=["POST"]),
            Route("/api/windows/{unit}", d._window, methods=["POST"]),
            Route("/api/groups/{group_id}/run", d._run_group, methods=["POST"]),
        ]
        middleware = [
            Middleware(GZipMiddleware, minimum_size=1000, compresslevel=6),
            Middleware(TrustedHostMiddleware, allowed_hosts=[public_host(self.url) or "mini-app-spenta.invalid"],
                       www_redirect=False),
            Middleware(_Gate, miniapp=self),
        ]
        return Starlette(routes=routes, middleware=middleware, exception_handlers={ApiError: d._api_error})

    async def start(self):
        self._running = await serve_app(self.app, HOST, config.MINIAPP_PORT, limit_concurrency=MAX_CONNECTIONS)
        log.info("Mini app pronta su %s (porta interna %s)", self.url, config.MINIAPP_PORT)

    async def stop(self):
        if self._running:
            await stop_app(*self._running)

    async def _page(self, request: Request) -> Response:
        return HTMLResponse(self.page)

    def _note_refusal(self):
        """Un avviso ogni 10 minuti al massimo, per non riempire i log se qualcuno insiste."""
        self._refused += 1
        if time.time() - self._refused_logged_at > 600:
            log.warning("Mini app: %d accessi rifiutati (firma non valida, scaduta o persona non autorizzata)",
                        self._refused)
            self._refused, self._refused_logged_at = 0, time.time()

    async def _login(self, request: Request) -> Response:
        data = await Dashboard._json(request)
        init_data = data.get("init_data")
        user_id = verify_init_data(init_data if isinstance(init_data, str) else "", config.TELEGRAM_TOKEN,
                                   config.MINIAPP_LOGIN_MINUTES * 60)
        if user_id is None or not telegram_ui.is_authorized(self.store, user_id):
            self._note_refusal()
            # Stessa risposta per tutti i casi: chi prova non capisce quale controllo lo ha fermato.
            return JSONResponse({"error": "accesso rifiutato"}, status_code=403)
        log.info("Mini app: accesso di %s", "proprietario" if telegram_ui.is_owner(user_id) else f"invitato {user_id}")
        # Lo stato parte insieme alla chiave: dal telefono è un viaggio in meno sulla rete.
        return JSONResponse({"token": self.sessions.create(user_id), "status": await self._status_for(user_id)})

    def _units(self) -> list:
        monitor = self.monitor
        active = monitor.enabled_units()
        out = []
        for unit in monitor.units():
            ids = monitor.unit_members(unit)
            groups = dict.fromkeys(source_group(monitor.sources[sid]) for sid in ids)
            out.append({"id": unit, "name": unit_name(unit), "markets": ids, "groups": list(groups),
                        "position": active.index(unit) + 1 if unit in active else 0,
                        "window": monitor.store.windows.get(unit), "window_default": monitor.default_window(unit),
                        "window_limits": monitor.window_limits(unit), "window_progress": monitor.window_progress(unit)})
        return out

    async def _status(self, request: Request) -> Response:
        return JSONResponse(await self._status_for(request.state.user_id))

    async def _status_for(self, user_id: int) -> dict:
        status = await self.dashboard.status()
        owner = telegram_ui.is_owner(user_id)
        status.pop("recent", None)  # la pagina Annunci usa /api/listings
        status.update(
            units=self._units(),
            windows={"steps": [{"seconds": s, "text": window_text(s)} for s in config.WINDOWS],
                     "safe": config.WINDOW_SAFE_SECONDS, "help": WINDOW_HELP, "warning": WINDOW_WARNING,
                     "high": [unit_name(u) for u in self.monitor.high_windows()]},
            custom_priority=bool(self.store.source_order),
            unavailable=config.UNAVAILABLE_SOURCES,
            owner=owner,
            events=[e for e in status["events"] if e["level"] != "INFO"][:30],
            people=self.store.users() if owner else None,
        )
        return status

    @staticmethod
    def _price(request: Request, name: str):
        text = request.query_params.get(name, "").strip()
        if not text:
            return None
        try:
            value = float(text)
        except ValueError:
            value = -1
        if not 0 <= value <= 1e12:  # esclude anche "nan" e "inf"
            raise ApiError(400, "prezzo non valido")
        return value

    async def _listings(self, request: Request) -> Response:
        """Annunci già inviati, filtrati per parola, fonte (anche un solo mercato eBay) e prezzo in euro."""
        query, sources = request.query_params, self.monitor.sources
        self.monitor.link_words()
        unit = query.get("source")
        members = (self.monitor.unit_members(unit) or [unit]) if unit else None
        try:
            limit = min(max(int(query.get("limit", 50)), 1), MAX_LISTINGS)
        except ValueError:
            raise ApiError(400, "limite non valido") from None
        total, rows = self.store.search_notified(query.get("keyword") or None, members, self._price(request, "min"),
                                                 self._price(request, "max"), limit, request.state.user_id,
                                                 query.get("saved") == "1")
        for r in rows:
            r["saved"] = bool(r["saved"])
            r["source_name"] = sources[r["source"]].name if r["source"] in sources else r["source"]

        used_words, used_sources = self.store.notified_filters()
        words = list(dict.fromkeys([k.term for k in self.store.keywords()] + sorted(used_words)))
        options = []
        for name in self.monitor.units():
            found = [sid for sid in self.monitor.unit_members(name) if sid in used_sources]
            if found:
                options.append({"id": name, "name": unit_name(name), "part": False})
                if len(self.monitor.unit_members(name)) > 1:
                    options += [{"id": sid, "name": sources[sid].name, "part": True} for sid in found]
        options += [{"id": sid, "name": sid, "part": False} for sid in sorted(used_sources) if sid not in sources]
        return JSONResponse({"total": total, "listings": rows, "keywords": words, "sources": options,
                             "max": MAX_LISTINGS, "days": config.SEEN_RETENTION_DAYS})

    async def _save(self, request: Request) -> Response:
        """Salva un annuncio o lo toglie dai salvati di chi è entrato. Ognuno ha i suoi."""
        data = await Dashboard._json(request)
        row = self.store.find_item(str(data.get("code", "")))
        if row is None:
            raise ApiError(404, "questo annuncio non è più nello storico")
        self.store.set_saved(request.state.user_id, row["item_key"], data.get("saved") is True)
        return JSONResponse({"ok": True})

    async def _priority(self, request: Request) -> Response:
        """{"order": [...]}: le fonti accese nel nuovo ordine. {"reset": true}: ordine iniziale."""
        data = await Dashboard._json(request)
        if data.get("reset") is True:
            self.monitor.reset_priority()
        elif not self.monitor.set_priority(data.get("order")):
            raise ApiError(409, "l'elenco delle fonti è cambiato, riprova")
        return JSONResponse({"ok": True})

    def _owner_only(self, request: Request):
        if not telegram_ui.is_owner(request.state.user_id):
            raise ApiError(403, "questo può farlo solo il proprietario")

    async def _clear(self, request: Request) -> Response:
        """Clear Database: svuota lo storico. La pagina chiede conferma due volte prima di arrivare qui."""
        self._owner_only(request)
        if (await Dashboard._json(request)).get("confirm") is not True:
            raise ApiError(400, "manca la conferma")
        try:
            removed = self.monitor.clear_history()
        except (OSError, sqlite3.Error) as exc:
            log.error("Clear Database non riuscito: %s", exc)
            raise ApiError(500, "non riuscito: controlla lo spazio sul disco")
        return JSONResponse({"ok": True, "removed": removed})

    async def _invite(self, request: Request) -> Response:
        self._owner_only(request)
        link = telegram_ui.create_invite_link(self.store, self.bot.username, request.state.user_id)
        return JSONResponse({"link": link, "hours": config.INVITE_HOURS})

    async def _remove_person(self, request: Request) -> Response:
        self._owner_only(request)
        name = await telegram_ui.remove_person(self.bot, self.store, request.path_params["chat_id"])
        if name is None:
            raise ApiError(404, "persona non trovata")
        return JSONResponse({"ok": True, "removed": name})
