import hashlib
import logging
import secrets
import time

from telegram import (BotCommand, InlineKeyboardMarkup, MenuButtonDefault, MenuButtonWebApp, Update,
                      WebAppInfo)
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

import config
from matching import split_terms
from monitor import group_name, source_group
from telegram_panel import (BTN, _fmt_seconds, _monitor, _store, is_ebay, next_text, unit_name, view_ebay,
                            view_events, view_excludes, view_frequency, view_group, view_keywords, view_main,
                            view_members, view_more, view_move, view_priority, view_priority_reset, view_recent, view_sources,
                            view_status, view_timer, view_users)

log = logging.getLogger(__name__)

COMMANDS = [
    BotCommand("menu", "Apri il pannello di controllo"),
    BotCommand("aggiungi", "Aggiungi parole da monitorare (separate da virgola)"),
    BotCommand("rimuovi", "Rimuovi una parola monitorata"),
    BotCommand("escludi", "Aggiungi parole da escludere"),
    BotCommand("includi", "Togli una parola dalle esclusioni"),
    BotCommand("timer", "Vedi e cambia le frequenze di controllo"),
    BotCommand("mercati", "Gestisci tutte le fonti"),
    BotCommand("priorita", "Scegli quali fonti vengono prima"),
    BotCommand("stato", "Stato di tutte le fonti e quota eBay"),
    BotCommand("dashboard", "Apri la dashboard"),
    BotCommand("revoca_dashboard", "Scollega tutti dalla dashboard"),
    BotCommand("invita", "Crea un link d'invito per un amico"),
    BotCommand("utenti", "Vedi e rimuovi le persone collegate"),
    BotCommand("pausa", "Metti in pausa il monitoraggio"),
    BotCommand("riprendi", "Riprendi il monitoraggio"),
    BotCommand("annulla", "Annulla l'inserimento in corso"),
]


def is_owner(chat_id) -> bool:
    return bool(config.TELEGRAM_CHAT_ID) and chat_id == config.TELEGRAM_CHAT_ID


def is_authorized(store, chat_id) -> bool:
    return is_owner(chat_id) or store.is_user(chat_id)


def recipients(store) -> list:
    return [config.TELEGRAM_CHAT_ID] + [u["chat_id"] for u in store.users()]


def _invite_hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def create_invite_link(store, bot_username: str, owner_id: int) -> str:
    code = secrets.token_urlsafe(24)
    store.create_invite(_invite_hash(code), time.time() + config.INVITE_HOURS * 3600, owner_id)
    return f"https://t.me/{bot_username}?start=inv_{code}"


async def set_app_button(bot, chat_id: int, url: str):
    """Pulsante "Dashboard" accanto al campo di testo, solo nelle chat autorizzate. url vuoto = lo toglie."""
    button = MenuButtonWebApp("Dashboard", WebAppInfo(url)) if url else MenuButtonDefault()
    try:
        await bot.set_chat_menu_button(chat_id=chat_id, menu_button=button)
    except TelegramError as exc:
        log.warning("Pulsante della mini app non aggiornato per la chat %s: %s", chat_id, exc)


async def remove_person(bot, store, chat_id: int):
    """Toglie l'accesso a un invitato e lo avvisa. Restituisce il nome, None se non c'era."""
    name = store.remove_user(chat_id)
    if name is not None:
        await set_app_button(bot, chat_id, "")
        try:
            await bot.send_message(chat_id, "Il tuo accesso al monitor annunci è stato revocato.")
        except TelegramError:
            pass
    return name


def app_url(ctx) -> str:
    """Indirizzo della mini app, vuoto se è spenta."""
    miniapp = ctx.application.bot_data.get("miniapp")
    return miniapp.url if miniapp else ""


class AuthorizedChat(filters.MessageFilter):
    def __init__(self, store):
        super().__init__(name="AuthorizedChat")
        self.store = store

    def filter(self, message) -> bool:
        return is_authorized(self.store, message.chat.id)


async def _show(update: Update, ctx, view, edit: bool):
    text, kb = await view(ctx) if view is view_status else view(ctx)
    if edit and update.callback_query:
        try:
            await update.callback_query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb,
                                                          disable_web_page_preview=True)
        except BadRequest as exc:
            if "not modified" not in str(exc).lower():
                raise
    else:
        await update.effective_chat.send_message(text, parse_mode=ParseMode.HTML, reply_markup=kb,
                                                 disable_web_page_preview=True)


def _add_keywords(ctx, text: str) -> str:
    store = _store(ctx)
    added, existing = [], []
    for term in split_terms(text):
        (added if store.add_keyword(term) else existing).append(term)
    if added:
        _monitor(ctx).trigger()
    msg = []
    if added:
        msg.append("Aggiunte: " + ", ".join(added))
    if existing:
        msg.append("Già presenti: " + ", ".join(existing))
    return "\n".join(msg) or "Nessuna parola valida."


def _add_excludes(ctx, text: str) -> str:
    store = _store(ctx)
    added = [t for t in split_terms(text) if store.add_exclude(t)]
    return ("Escluse: " + ", ".join(added)) if added else "Nessuna nuova esclusione."


def _set_frequency(ctx, raw: str, gid: str = "") -> str:
    """Frequenza di un gruppo, oppure di tutto eBay se gid è vuoto (/timer 120)."""
    try:
        seconds = int(float(raw.strip().lower().rstrip("s")))
    except (ValueError, OverflowError):
        return "Scrivi un numero di secondi, per esempio 120."
    monitor = _monitor(ctx)
    if gid:
        monitor.set_group_interval(gid, seconds)
        return f"{group_name(gid)}: ogni {_fmt_seconds(monitor.group_budget(gid).effective)}."
    _store(ctx).interval = max(config.MIN_INTERVAL_SECONDS, min(config.MAX_INTERVAL_SECONDS, seconds))
    groups = [g for g in monitor.groups() if is_ebay(monitor, g)]
    for g in groups:
        monitor.trigger(g)
    return "\n".join(f"{group_name(g)}: ogni {_fmt_seconds(monitor.group_budget(g).effective)}" for g in groups) \
        or "Nessun gruppo eBay configurato."


def _run_now(ctx, gid: str = "") -> str:
    """Fa partire subito un controllo e spiega cosa succede. Le pause dopo un blocco restano valide."""
    monitor = _monitor(ctx)
    if _store(ctx).paused:
        return "Il monitoraggio è in pausa: premi prima Riprendi."
    if not gid:
        monitor.trigger()
        return "Controllo avviato su tutte le fonti accese."
    state = next_text(monitor, gid)
    if state == "spento":
        return f"{group_name(gid)} è spento: accendilo prima."
    if state == "fermo":
        return f"{group_name(gid)} è fermo dopo un blocco o per la quota: aspetto l'ora indicata, senza insistere."
    monitor.trigger(gid)
    return f"{group_name(gid)}: controllo avviato."


async def cmd_menu(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.pop("awaiting", None)
    await _show(update, ctx, view_main, edit=False)


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    store = _store(ctx)
    if is_authorized(store, chat.id):
        await cmd_menu(update, ctx)
        return
    code = ctx.args[0] if ctx.args else ""
    if chat.type != "private" or not code.startswith("inv_"):
        return
    inviter = store.use_invite(_invite_hash(code[4:]))
    if inviter is None:
        await chat.send_message("Questo link d'invito è scaduto o è già stato usato. Chiedine uno nuovo.")
        return
    user = update.effective_user
    name = (user.full_name or user.username or str(chat.id)) if user else str(chat.id)
    store.add_user(chat.id, name, inviter)
    log.info("Nuovo utente collegato con invito: %s (%s)", name, chat.id)
    notice = f"{name} si è collegato con il tuo link d'invito."
    try:
        await chat.send_message(
            "Sei collegato al monitor annunci. Riceverai i nuovi annunci qui e puoi gestire parole, "
            "esclusioni, mercati e timer. Scrivi /menu quando vuoi."
        )
        await cmd_menu(update, ctx)
        if app_url(ctx):
            await set_app_button(ctx.bot, chat.id, app_url(ctx))
    except Forbidden:
        log.warning("%s si è collegato ma ha bloccato il bot", name)
        notice += (" Però Telegram dice che ha bloccato il bot, quindi per ora non riceve messaggi: "
                   "deve sbloccarlo e scrivere /menu.")
    try:
        await ctx.bot.send_message(config.TELEGRAM_CHAT_ID, notice)
    except TelegramError as exc:
        log.warning("Avviso al proprietario non inviato: %s", exc)


async def cmd_invita(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    link = create_invite_link(_store(ctx), ctx.bot.username, update.effective_chat.id)
    await update.effective_chat.send_message(
        f"Link d'invito, valido {config.INVITE_HOURS} ore e per una sola persona. "
        f"Mandalo al tuo amico: lo apre, preme Avvia ed è collegato.\n\n{link}",
        disable_web_page_preview=True,
    )


async def cmd_utenti(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await _show(update, ctx, view_users, edit=False)


async def cmd_id(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.effective_chat.send_message(f"Il CHAT_ID di questa chat è: {update.effective_chat.id}")


async def cmd_aggiungi(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ctx.args:
        ctx.user_data["awaiting"] = "kw"
        await update.effective_chat.send_message("Scrivi le parole da monitorare, separate da virgola.")
        return
    await update.effective_chat.send_message(_add_keywords(ctx, " ".join(ctx.args)))


async def cmd_rimuovi(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ctx.args:
        await _show(update, ctx, view_keywords, edit=False)
        return
    removed = _store(ctx).remove_keyword(" ".join(ctx.args))
    await update.effective_chat.send_message(f"Rimossa: {removed}" if removed else "Parola non trovata.")


async def cmd_escludi(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ctx.args:
        ctx.user_data["awaiting"] = "ex"
        await update.effective_chat.send_message("Scrivi le parole da escludere, separate da virgola.")
        return
    await update.effective_chat.send_message(_add_excludes(ctx, " ".join(ctx.args)))


async def cmd_includi(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ctx.args:
        await _show(update, ctx, view_excludes, edit=False)
        return
    removed = _store(ctx).remove_exclude(" ".join(ctx.args))
    await update.effective_chat.send_message(f"Non più esclusa: {removed}" if removed else "Esclusione non trovata.")


async def cmd_timer(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if ctx.args:
        await update.effective_chat.send_message(_set_frequency(ctx, ctx.args[0]))
    await _show(update, ctx, view_timer, edit=False)


async def cmd_mercati(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await _show(update, ctx, view_sources, edit=False)


async def cmd_priorita(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await _show(update, ctx, view_priority, edit=False)


async def cmd_stato(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await _show(update, ctx, view_status, edit=False)


async def send_dashboard_link(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    dashboard = ctx.application.bot_data.get("dashboard")
    chat = update.effective_chat
    if app_url(ctx) and chat.type == "private":
        await chat.send_message(
            "Dal telefono apri la dashboard con questo pulsante, o con il pulsante Dashboard accanto al campo di testo."
            + (f"\n\nDal computer dove gira il bot: {dashboard.url}" if dashboard else ""),
            reply_markup=InlineKeyboardMarkup([[BTN("Apri dashboard", web_app=WebAppInfo(app_url(ctx)))]]),
            disable_web_page_preview=True,
        )
        return
    if dashboard is None:
        await chat.send_message("La dashboard non è attiva.")
        return
    if not dashboard.is_public:
        await chat.send_message(
            f"La dashboard web si apre solo dal browser del computer dove gira il bot: {dashboard.url}\n\n"
            "Dal telefono usa /menu: ha gli stessi comandi.",
            disable_web_page_preview=True,
        )
        return
    link = dashboard.create_login_link()
    await chat.send_message(
        f"Link personale per la dashboard. Vale {config.DASHBOARD_LINK_MINUTES} minuti e funziona una volta sola: "
        f"il browser con cui lo apri resta collegato per {config.DASHBOARD_SESSION_DAYS} giorni. Non inoltrarlo.",
        reply_markup=InlineKeyboardMarkup([[BTN("Apri dashboard", url=link)]]),
    )


async def cmd_dashboard(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await send_dashboard_link(update, ctx)


async def cmd_revoca(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    dashboard = ctx.application.bot_data.get("dashboard")
    n = dashboard.revoke_sessions() if dashboard else 0
    miniapp = ctx.application.bot_data.get("miniapp")
    n += miniapp.sessions.clear() if miniapp else 0
    await update.effective_chat.send_message(f"Accessi alla dashboard revocati ({n} dispositivi scollegati).")


async def cmd_pausa(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    _store(ctx).paused = True
    await update.effective_chat.send_message("Monitoraggio in pausa. Usa /riprendi per ripartire.")


async def cmd_riprendi(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    _store(ctx).paused = False
    _monitor(ctx).trigger()
    await update.effective_chat.send_message("Monitoraggio ripreso.")


async def cmd_annulla(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.pop("awaiting", None)
    await update.effective_chat.send_message("Ok, annullato.")


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    awaiting = ctx.user_data.pop("awaiting", None)
    text = update.effective_message.text or ""
    if awaiting == "kw":
        await update.effective_chat.send_message(_add_keywords(ctx, text))
        await _show(update, ctx, view_keywords, edit=False)
    elif awaiting == "ex":
        await update.effective_chat.send_message(_add_excludes(ctx, text))
        await _show(update, ctx, view_excludes, edit=False)
    elif awaiting and awaiting.startswith("freq:") and awaiting[5:] in _monitor(ctx).groups():
        gid = awaiting[5:]
        await update.effective_chat.send_message(_set_frequency(ctx, text, gid))
        await _show(update, ctx, lambda c: view_group(c, gid), edit=False)
    else:
        await _show(update, ctx, view_main, edit=False)


SCREENS = {
    "m": view_main, "x": view_more, "so": view_sources, "ge": view_ebay, "pr": view_priority,
    "pz": view_priority_reset, "t": view_timer, "s": view_status, "k": view_keywords, "e": view_excludes,
    "r": view_recent, "ev": view_events,
    "gs": view_sources, "mk": view_sources,  # pulsanti dei messaggi vecchi
}
PAGED_SCREENS = {"so", "pr", "t", "k", "e"}  # accettano il numero di pagina: "so:1"
GROUP_SCREENS = {"g": view_group, "mk": view_members, "f": view_frequency}


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if update.effective_chat is None or not is_authorized(_store(ctx), update.effective_chat.id):
        await query.answer()
        return
    ctx.user_data.pop("awaiting", None)
    data = query.data or ""
    action, _, value = data.partition(":")
    owner = is_owner(update.effective_chat.id)
    notice, view = _press(ctx, action, value, owner)
    if action == "ud" and owner and value.lstrip("-").isdigit():
        name = await remove_person(ctx.bot, _store(ctx), int(value))
        notice = f"{name}: accesso tolto." if name else ""
    await query.answer(notice, show_alert=len(notice) > 60) if notice else await query.answer()

    if action in ("ka", "ea", "fc"):
        await update.effective_chat.send_message(_ask(ctx, action, value))
    elif action == "ui" and owner:
        await cmd_invita(update, ctx)
    elif view is not None:
        await _show(update, ctx, view, edit=True)


def _ask(ctx, action: str, value: str) -> str:
    """Mette il bot in attesa di una risposta scritta."""
    if action == "fc":
        if value not in _monitor(ctx).groups():
            return "Questa fonte non esiste più. Scrivi /menu."
        ctx.user_data["awaiting"] = f"freq:{value}"
        return (f"Ogni quanti secondi controllo {group_name(value)}? Scrivi un numero da "
                f"{_monitor(ctx).fastest_interval(value)} a {config.MAX_INTERVAL_SECONDS}. /annulla per uscire.")
    ctx.user_data["awaiting"] = "kw" if action == "ka" else "ex"
    what = "monitorare" if action == "ka" else "escludere"
    return f"Scrivi le parole da {what}, separate da virgola. /annulla per uscire."


def _press(ctx, action: str, value: str, owner: bool):
    """Esegue il pulsante. Restituisce (avviso breve, schermata da mostrare)."""
    store, monitor = _store(ctx), _monitor(ctx)
    if not value and action in SCREENS:
        return "", SCREENS[action]
    if action in PAGED_SCREENS and value.isdigit():
        return "", lambda c: SCREENS[action](c, int(value))
    if action == "pm" and value in monitor.units():
        return "", lambda c: view_move(c, value)
    if action == "pv":
        how, _, unit = value.partition(":")
        if unit in monitor.units():
            monitor.move_unit(unit, how)
            active = monitor.enabled_units()
            notice = f"{unit_name(unit)}: priorità {active.index(unit) + 1}." if unit in active else ""
            return notice, lambda c: view_move(c, unit)
    if action == "pz" and value == "1":
        monitor.reset_priority()
        return "Ordine iniziale ripristinato.", view_priority
    if action == "p":
        store.paused = not store.paused
        if not store.paused:
            monitor.trigger()
        return "Monitoraggio in pausa." if store.paused else "Monitoraggio ripreso.", view_main
    if action == "run" and not value:
        return _run_now(ctx), view_main
    if action == "u":
        return ("", view_users) if owner else ("Solo il proprietario del bot può gestire le persone.", None)
    if action == "ud":
        return "", view_users if owner else None  # la rimozione la fa on_button
    if action == "kd" and value.isdigit():
        store.remove_keyword(int(value))
        return "", view_keywords
    if action == "ed" and value.isdigit():
        store.remove_exclude(int(value))
        return "", view_excludes
    if action == "mt" and value in monitor.sources:
        gid = source_group(monitor.sources[value])
        enabled = store.toggle_market(value)
        if enabled:
            monitor.trigger(gid)
        notice = f"{monitor.sources[value].name}: {'acceso' if enabled else 'spento'}."
        return notice, lambda c: view_members(c, gid)
    if action == "fs":
        seconds, _, gid = value.partition(":")
        if gid in monitor.groups() and seconds.isdigit():
            return _set_frequency(ctx, seconds, gid), lambda c: view_group(c, gid)
    if value in monitor.groups():
        if action in GROUP_SCREENS:
            return "", lambda c: GROUP_SCREENS[action](c, value)
        if action in ("on", "off"):
            monitor.set_group_enabled(value, action == "on")
            return f"{group_name(value)}: {'acceso' if action == 'on' else 'spento'}.", lambda c: view_group(c, value)
        if action == "run":
            return _run_now(ctx, value), lambda c: view_group(c, value)
    if action in ("ka", "ea", "fc", "ui"):
        return "", None
    return "Pulsante di un vecchio messaggio: ecco il pannello aggiornato.", view_main


async def cmd_not_configured(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.effective_chat.send_message(
        f"Il bot non è ancora collegato a questa chat.\n"
        f"Metti CHAT_ID={update.effective_chat.id} nel file .env e riavvia il programma."
    )


async def on_error(update: object, ctx: ContextTypes.DEFAULT_TYPE):
    err = ctx.error
    chat = getattr(update, "effective_chat", None)
    where = f" (chat {chat.id})" if chat is not None else ""
    if isinstance(err, Forbidden):
        log.warning("Messaggio non consegnato%s: l'utente ha bloccato il bot", where)
    elif isinstance(err, TelegramError):
        log.warning("Errore Telegram%s: %s", where, err)
    else:
        log.error("Errore nel bot%s", where, exc_info=err)


def register(app: Application):
    app.add_error_handler(on_error)
    app.add_handler(CommandHandler("id", cmd_id))
    if not config.TELEGRAM_CHAT_ID:
        app.add_handler(MessageHandler(filters.ALL, cmd_not_configured))
        return
    allowed = AuthorizedChat(app.bot_data["store"])
    owner = filters.Chat(chat_id=config.TELEGRAM_CHAT_ID)
    app.add_handler(CommandHandler("start", cmd_start))
    handlers = {
        "menu": cmd_menu, "aggiungi": cmd_aggiungi, "rimuovi": cmd_rimuovi,
        "escludi": cmd_escludi, "includi": cmd_includi, "timer": cmd_timer, "mercati": cmd_mercati,
        "stato": cmd_stato, "priorita": cmd_priorita, "dashboard": cmd_dashboard, "pausa": cmd_pausa, "riprendi": cmd_riprendi,
        "annulla": cmd_annulla,
    }
    for name, fn in handlers.items():
        app.add_handler(CommandHandler(name, fn, filters=allowed))
    for name, fn in {"invita": cmd_invita, "utenti": cmd_utenti, "revoca_dashboard": cmd_revoca}.items():
        app.add_handler(CommandHandler(name, fn, filters=owner))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(allowed & filters.TEXT & ~filters.COMMAND, on_text))
