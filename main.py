import asyncio
import logging
import logging.handlers
import signal
import sys
from pathlib import Path

import httpx
from telegram import Update
from telegram.ext import AIORateLimiter, Application, ApplicationBuilder

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))  # il codice del bot sta in src/

import config
import telegram_ui
from dashboard import Dashboard, EventLog
from miniapp import MiniApp, public_host
from monitor import Monitor
from notifier import Notifier
from sources.registry import build_sources
from storage import Storage

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
logging.basicConfig(format=LOG_FORMAT, level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)


def setup_file_log():
    try:
        config.LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            config.LOG_FILE, maxBytes=config.LOG_FILE_MAX_BYTES, backupCount=config.LOG_FILE_BACKUPS,
            encoding="utf-8",
        )
    except OSError as exc:
        logging.getLogger("main").warning("Log su file non disponibile: %s", exc)
        return
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logging.getLogger().addHandler(handler)


log = logging.getLogger("main")
STOP_TIMEOUT_SECONDS = 20
GOODBYE_TIMEOUT_SECONDS = 5
EVENTS = EventLog()
logging.getLogger().addHandler(EVENTS)


async def on_startup(app: Application):
    store: Storage = app.bot_data["store"]
    client = httpx.AsyncClient(
        timeout=httpx.Timeout(config.HTTP_TIMEOUT_SECONDS),
        limits=httpx.Limits(max_connections=config.MAX_PARALLEL_REQUESTS, max_keepalive_connections=config.MAX_PARALLEL_REQUESTS),
        headers={"User-Agent": "annunci-monitor/2.0"},
    )
    app.bot_data["http"] = client

    built = build_sources(client)
    sources = built.sources
    missing = built.ebay_missing_credentials
    app.bot_data["source_clients"] = built.clients
    if built.ebay_auth:
        app.bot_data["ebay_auth"] = built.ebay_auth
    log.info("Fonti attive: %s", ", ".join(sorted({getattr(s, 'group', '?') for s in sources.values()})) or "nessuna")

    notifier = Notifier(app.bot, lambda: telegram_ui.recipients(store), http=client)
    monitor = Monitor(store, notifier, sources, missing_credentials=missing)
    app.bot_data["monitor"] = monitor
    app.bot_data["events"] = EVENTS
    await app.bot.set_my_commands(telegram_ui.COMMANDS)
    dashboard_line = ""
    dashboard = Dashboard(store, monitor, EVENTS, app.bot_data.get("ebay_auth"))
    if config.DASHBOARD_ENABLED:
        try:
            await dashboard.start()
            app.bot_data["dashboard"] = dashboard
            dashboard_line = ("\nDashboard web: scrivi /dashboard per il link" if dashboard.is_public
                              else f"\nDashboard web, solo dal computer del bot: {dashboard.url}")
        except OSError as exc:
            log.error("Dashboard non avviata (porta %s occupata?): %s", config.DASHBOARD_PORT, exc)
    await start_miniapp(app, dashboard)
    if config.TELEGRAM_CHAT_ID:
        app.bot_data["monitor_task"] = asyncio.create_task(monitor.run_forever())
        mode = " in modalità SANDBOX (annunci finti di prova)" if config.EBAY_SANDBOX else ""
        await notifier.alert(f"monitor avviato{mode}. Scrivi /menu per il pannello di controllo.{dashboard_line}")


async def start_miniapp(app: Application, dashboard: Dashboard):
    """Mini app per il telefono. Se è spenta o non parte, il resto del bot funziona come sempre."""
    if config.MINIAPP_URL and not public_host(config.MINIAPP_URL):
        log.error("MINIAPP_URL non valido: deve essere come https://annunci.nome-rete.ts.net, senza altro dopo")
    elif config.MINIAPP_URL and config.MINIAPP_PORT == config.DASHBOARD_PORT:
        log.error("MINIAPP_PORT e DASHBOARD_PORT devono essere diverse: mini app non avviata")
    elif config.MINIAPP_URL:
        miniapp = MiniApp(dashboard, app.bot)
        try:
            await miniapp.start()
            app.bot_data["miniapp"] = miniapp
        except OSError as exc:
            log.error("Mini app non avviata (porta %s occupata?): %s", config.MINIAPP_PORT, exc)
    url = config.MINIAPP_URL if "miniapp" in app.bot_data else ""
    if config.TELEGRAM_CHAT_ID:
        for chat_id in telegram_ui.recipients(app.bot_data["store"]):
            await telegram_ui.set_app_button(app.bot, chat_id, url)


async def on_stop(app: Application):
    monitor = app.bot_data.get("monitor")
    task = app.bot_data.get("monitor_task")
    if monitor and task:
        monitor.request_stop()
        try:
            await asyncio.wait_for(task, timeout=STOP_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            log.warning("Il monitor non si è fermato in %d s, lo interrompo", STOP_TIMEOUT_SECONDS)
        except asyncio.CancelledError:
            pass
        await say_goodbye(monitor.notifier)
    for server in (app.bot_data.get("dashboard"), app.bot_data.get("miniapp")):
        if server:
            await server.stop()


async def say_goodbye(notifier: Notifier):
    """Avvisa su Telegram che il bot è spento. Se Telegram non risponde subito, il bot si chiude lo stesso."""
    try:
        await asyncio.wait_for(notifier.alert("il bot è spento. Non cerca annunci e non risponde finché non lo riavvii."),
                               timeout=GOODBYE_TIMEOUT_SECONDS)
    except Exception as exc:
        log.warning("Messaggio di spegnimento non inviato: %s", exc or type(exc).__name__)


def stop_signals() -> list:
    """Ctrl+C, systemd e, dove esiste, la chiusura della finestra del terminale (non con nohup, che la ignora)."""
    signals = [signal.SIGINT, signal.SIGTERM, signal.SIGABRT]
    if hasattr(signal, "SIGHUP") and signal.getsignal(signal.SIGHUP) == signal.SIG_DFL:
        signals.append(signal.SIGHUP)
    return signals


async def on_shutdown(app: Application):
    for client in [app.bot_data.get("http"), *app.bot_data.get("source_clients", [])]:
        if client:
            await client.aclose()
    app.bot_data["store"].close()


def main():
    if not config.TELEGRAM_TOKEN:
        sys.exit("Manca TELEGRAM_TOKEN nel file .env")
    app = (
        ApplicationBuilder()
        .token(config.TELEGRAM_TOKEN)
        .rate_limiter(AIORateLimiter(max_retries=3))
        .connect_timeout(10)
        .read_timeout(30)
        .write_timeout(30)
        .media_write_timeout(60)
        .post_init(on_startup)
        .post_stop(on_stop)
        .post_shutdown(on_shutdown)
        .build()
    )
    setup_file_log()
    app.bot_data["store"] = Storage(config.DB_PATH)
    telegram_ui.register(app)
    log.info("Bot avviato. eBay: %s. Database: %s", config.EBAY_ENV, config.DB_PATH)
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True, stop_signals=stop_signals())


if __name__ == "__main__":
    main()
