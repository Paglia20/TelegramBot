import hashlib
import logging
import re
import secrets
import sqlite3
import time

from telegram import (BotCommand, InlineKeyboardMarkup, MenuButtonDefault, MenuButtonWebApp, Update,
                      WebAppInfo)
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

import config
from matching import exclusion_choices, normalize, split_terms
from monitor import group_name, source_group
from notifier import listing_keyboard
from telegram_panel import (BTN, CLEAR_CONFIRM_SECONDS, _fmt_seconds, _monitor, _store, is_ebay, next_text, unit_name,
                            view_clear, view_ebay,
                            view_always, view_always_units, view_events, view_excludes, view_frequency, view_group, view_keyword, view_keyword_units,
                            view_keywords, view_main,
                            view_members, view_more, view_move, view_priority, view_priority_reset, view_recent, view_saved,
                            view_sources,
                            view_status, view_timer, view_users, view_window, view_window_confirm, window_line)

log = logging.getLogger(__name__)

COMMANDS = [
    BotCommand("menu", "Apri il pannello di controllo"),
    BotCommand("aggiungi", "Aggiungi parole da monitorare (separate da virgola)"),
    BotCommand("rimuovi", "Rimuovi una parola monitorata"),
    BotCommand("escludi", "Aggiungi parole da escludere"),
    BotCommand("includi", "Togli una parola dalle esclusioni"),
    BotCommand("perenni", "Vedi e aggiungi le parole perenni"),
    BotCommand("salvati", "Vedi gli annunci salvati"),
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


def _add_always(ctx, text: str) -> str:
    added = [t for t in split_terms(text) if _store(ctx).add_always(t)]
    return ("Parole perenni aggiunte: " + ", ".join(added)) if added else "Nessuna nuova parola perenne."


def parse_prices(text: str):
    """"50-200", "50-", "-200", "200" (= fino a 200) oppure "no". None se non si capisce, altrimenti (min, max)."""
    text = text.lower().replace("€", "").replace("euro", "").replace(" ", "")
    if text in ("no", "0", "nessuno"):
        return None, None
    match = re.fullmatch(r"(\d{1,9}(?:[.,]\d{1,2})?)?(-)?(\d{1,9}(?:[.,]\d{1,2})?)?", text)
    if not match or not (match[1] or match[3]):
        return None
    low, high = (float(v.replace(",", ".")) if v else None for v in (match[1], match[3]))
    if not match[2]:
        low, high = None, low
    return None if low is not None and high is not None and low > high else (low, high)


def _set_prices(ctx, keyword_id: int, text: str) -> str:
    store, prices = _store(ctx), parse_prices(text)
    if store.keyword(keyword_id) is None:
        return "Questa parola non c'è più."
    if prices is None:
        return "Non ho capito. Esempi: 50-200, -200 (fino a 200), 50- (da 50 in su), no (nessun limite)."
    store.set_keyword_prices(keyword_id, *prices)
    return "Fatto."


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
    if state == "nessuna parola":
        return f"{group_name(gid)}: nessuna parola la usa. Scegli dove cercare da Parole."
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


async def cmd_perenni(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if ctx.args:
        await update.effective_chat.send_message(_add_always(ctx, " ".join(ctx.args)))
    await _show(update, ctx, view_always, edit=False)


async def cmd_timer(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if ctx.args:
        await update.effective_chat.send_message(_set_frequency(ctx, ctx.args[0]))
    await _show(update, ctx, view_timer, edit=False)


async def cmd_mercati(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await _show(update, ctx, view_sources, edit=False)


async def cmd_salvati(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await _show(update, ctx, lambda c: view_saved(c, update.effective_chat.id), edit=False)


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
    elif awaiting == "al":
        await update.effective_chat.send_message(_add_always(ctx, text))
        await _show(update, ctx, view_always, edit=False)
    elif awaiting and awaiting.startswith("price:"):
        keyword_id = int(awaiting[6:])
        await update.effective_chat.send_message(_set_prices(ctx, keyword_id, text))
        await _show(update, ctx, lambda c: view_keyword(c, keyword_id), edit=False)
    elif awaiting and awaiting.startswith("freq:") and awaiting[5:] in _monitor(ctx).groups():
        gid = awaiting[5:]
        await update.effective_chat.send_message(_set_frequency(ctx, text, gid))
        await _show(update, ctx, lambda c: view_group(c, gid), edit=False)
    else:
        await _show(update, ctx, view_main, edit=False)


SCREENS = {
    "m": view_main, "x": view_more, "so": view_sources, "ge": view_ebay, "pr": view_priority,
    "pz": view_priority_reset, "t": view_timer, "s": view_status, "k": view_keywords, "e": view_excludes,
    "al": view_always, "aw": view_always_units,
    "r": view_recent, "ev": view_events,
    "gs": view_sources, "mk": view_sources,  # pulsanti dei messaggi vecchi
}
PAGED_SCREENS = {"so", "pr", "t", "k", "e", "al", "aw"}  # accettano il numero di pagina: "so:1"
GROUP_SCREENS = {"g": view_group, "mk": view_members, "f": view_frequency}


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if update.effective_chat is None or not is_authorized(_store(ctx), update.effective_chat.id):
        await query.answer()
        return
    ctx.user_data.pop("awaiting", None)
    data = query.data or ""
    action, _, value = data.partition(":")
    if action in ("sv", "xw", "xa", "xu"):
        await _press_listing(update, ctx, action, value)
        return
    if action in ("sa", "sd"):
        await _press_saved(update, ctx, action, value)
        return
    owner = is_owner(update.effective_chat.id)
    notice, view = _press(ctx, action, value, owner)
    if action == "ud" and owner and value.lstrip("-").isdigit():
        name = await remove_person(ctx.bot, _store(ctx), int(value))
        notice = f"{name}: accesso tolto." if name else ""
    await query.answer(notice, show_alert=len(notice) > 60) if notice else await query.answer()

    if action in ("ka", "ea", "aa", "fc", "kp"):
        await update.effective_chat.send_message(_ask(ctx, action, value))
    elif action == "ui" and owner:
        await cmd_invita(update, ctx)
    elif view is not None:
        await _show(update, ctx, view, edit=True)


def exclusion_words(ctx, row) -> list:
    """Parole del titolo da proporre. Nei forum il nome della sezione, aggiunto da noi, non conta."""
    title = re.sub(r"\s*\[[^\]]*\]$", "", row["title"]) if row["source"] in config.RSS_SITES else row["title"]
    return exclusion_choices(title, _store(ctx).keywords())[:12]


async def _press_listing(update: Update, ctx, action: str, value: str):
    """Pulsanti sotto una notifica: sv salva, xw scegli la parola da escludere, xa escludila, xu annulla."""
    query, store, user_id = update.callback_query, _store(ctx), update.effective_chat.id
    code, _, index = value.partition(":")
    row = store.find_item(code)
    if row is None:
        await query.answer("Questo annuncio non è più nello storico.", show_alert=True)
        return
    key, notice, alert = row["item_key"], "", False
    words = exclusion_words(ctx, row)
    keyboard = None
    if action == "sv":
        saved = not store.is_saved(user_id, key)
        store.set_saved(user_id, key, saved)
        notice = "Salvato. Lo ritrovi con /salvati." if saved else "Tolto dai salvati."
    elif action == "xw" and index != "x":
        keyboard = [[BTN(w, callback_data=f"xa:{code}:{normalize(w)}"[:64])] for w in words]
        keyboard = [sum(keyboard[i:i + 2], []) for i in range(0, len(keyboard), 2)]
        keyboard.append([BTN("Scrivi tu", callback_data="ea"), BTN("Indietro", callback_data=f"xw:{code}:x")])
        notice = "Quale parola escludo? Vale per tutte le ricerche."
    elif action == "xa":
        word = next((w for w in words if f"xa:{code}:{normalize(w)}"[:64] == f"xa:{value}"), None)
        if word is None:
            notice = "Questa parola non si può più escludere."
        elif store.add_exclude(word):
            excluded = next(i for i, t in store.excludes() if t == word)
            notice, alert = f"Esclusa: {word}. Gli annunci con questa parola nel titolo non arrivano più.", True
            keyboard = [[BTN(f"Annulla esclusione: {word}"[:60], callback_data=f"xu:{code}:{excluded}")],
                        [BTN("Altri pulsanti", callback_data=f"xw:{code}:x")]]
        else:
            notice = f"{word} era già esclusa."
    elif action == "xu" and index.isdigit():
        word = store.remove_exclude(int(index))
        notice = f"Non più esclusa: {word}." if word else "Era già stata tolta."
    await query.answer(notice, show_alert=alert) if notice else await query.answer()
    markup = InlineKeyboardMarkup(keyboard) if keyboard else listing_keyboard(code, row["url"], store.is_saved(user_id, key))
    try:
        await query.edit_message_reply_markup(reply_markup=markup)
    except BadRequest as exc:
        if "not modified" not in str(exc).lower():
            raise


async def _press_saved(update: Update, ctx, action: str, value: str):
    """Elenco dei salvati: sa apre una pagina, sd toglie un annuncio."""
    store, user_id = _store(ctx), update.effective_chat.id
    page, _, code = value.partition(":")
    notice = ""
    if action == "sd":
        row = store.find_item(code)
        if row is not None:
            store.set_saved(user_id, row["item_key"], False)
            notice = "Tolto dai salvati."
    await update.callback_query.answer(notice) if notice else await update.callback_query.answer()
    await _show(update, ctx, lambda c: view_saved(c, user_id, int(page) if page.isdigit() else 0), edit=True)


def _ask(ctx, action: str, value: str) -> str:
    """Mette il bot in attesa di una risposta scritta."""
    if action == "fc":
        if value not in _monitor(ctx).groups():
            return "Questa fonte non esiste più. Scrivi /menu."
        ctx.user_data["awaiting"] = f"freq:{value}"
        return (f"Ogni quanti secondi controllo {group_name(value)}? Scrivi un numero da "
                f"{_monitor(ctx).fastest_interval(value)} a {config.MAX_INTERVAL_SECONDS}. /annulla per uscire.")
    if action == "kp":
        k = _store(ctx).keyword(int(value)) if value.isdigit() else None
        if k is None:
            return "Questa parola non c'è più. Scrivi /menu."
        ctx.user_data["awaiting"] = f"price:{k.id}"
        return (f"Limite di prezzo per {k.term}, in euro. Esempi:\n50-200\n-200 (fino a 200)\n50- (da 50 in su)\n"
                "no (nessun limite)\n\nGli annunci senza prezzo arrivano comunque. /annulla per uscire.")
    ctx.user_data["awaiting"] = {"ka": "kw", "aa": "al"}.get(action, "ex")
    what = {"ka": "monitorare", "aa": "aggiungere a ogni ricerca"}.get(action, "escludere")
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
    if action == "cx":
        if not owner:
            return "Solo il proprietario del bot può svuotare il database.", None
        return _press_clear(monitor, value)
    if action == "ud":
        return "", view_users if owner else None  # la rimozione la fa on_button
    if action == "kd" and value.isdigit():
        store.remove_keyword(int(value))
        return "", view_keywords
    if action in ("kw", "kt", "kp") and value.isdigit():
        if action == "kp":
            return "", None
        if action == "kt":
            store.set_keyword_units(int(value), None)
        return "Cerco in tutte le fonti." if action == "kt" else "", lambda c: view_keyword(c, int(value))
    if action == "kc":
        keyword_id, _, page = value.partition(":")
        if keyword_id.isdigit():
            return "", lambda c: view_keyword_units(c, int(keyword_id), int(page) if page.isdigit() else 0)
    if action == "ks":
        keyword_id, page, unit = (value.split(":", 2) + ["", ""])[:3]
        k = store.keyword(int(keyword_id)) if keyword_id.isdigit() else None
        if k and page.isdigit() and unit in monitor.units():
            chosen = set(k.units or ()) ^ {unit}
            store.set_keyword_units(k.id, [u for u in monitor.units() if u in chosen])
            notice = "" if chosen else "Nessuna fonte scelta: cerco di nuovo in tutte."
            return notice, lambda c: view_keyword_units(c, k.id, int(page))
    if action == "ad" and value.isdigit():
        store.remove_always(int(value))
        return "", view_always
    if action == "as":
        page, _, unit = value.partition(":")
        if page.isdigit() and unit in monitor.units():
            now = monitor.units() if store.always_units is None else store.always_units
            chosen = set(now) ^ {unit}
            store.always_units = None if chosen >= set(monitor.units()) else [u for u in monitor.units() if u in chosen]
            return "" if chosen else "Ricerche in più spente: nessuna fonte scelta.", lambda c: view_always_units(c, int(page))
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
    if action == "wi" and value in monitor.units():
        return "", lambda c: view_window(c, value)
    if action in ("ws", "wc"):
        seconds, _, unit = value.partition(":")
        if unit in monitor.units() and (seconds == "d" or (seconds.isdigit() and int(seconds) in config.WINDOWS)):
            if action == "wc":
                return "", lambda c: view_window_confirm(c, int(seconds), unit)
            monitor.set_window(unit, None if seconds == "d" else int(seconds))
            return f"{unit_name(unit)}: recupero {window_line(monitor, unit)}.", lambda c: view_window(c, unit)
    if value in monitor.groups():
        if action in GROUP_SCREENS:
            return "", lambda c: GROUP_SCREENS[action](c, value)
        if action in ("on", "off"):
            monitor.set_group_enabled(value, action == "on")
            return f"{group_name(value)}: {'acceso' if action == 'on' else 'spento'}.", lambda c: view_group(c, value)
        if action == "run":
            return _run_now(ctx, value), lambda c: view_group(c, value)
    if action in ("ka", "ea", "aa", "fc", "ui"):
        return "", None
    return "Pulsante di un vecchio messaggio: ecco il pannello aggiornato.", view_main


def _press_clear(monitor, value: str):
    """cx spiega, cx:ok chiede l'ultima conferma, cx:<ora> cancella se la conferma è recente."""
    if not value.isdigit():
        return "", lambda c: view_clear(c, last_step=value == "ok")
    if not 0 <= time.time() - int(value) <= CLEAR_CONFIRM_SECONDS:
        return "Conferma scaduta, ricomincia.", view_clear
    try:
        removed = monitor.clear_history()
    except (OSError, sqlite3.Error) as exc:
        log.error("Clear Database non riuscito: %s", exc)
        return "Non riuscito: controlla lo spazio sul disco.", view_more
    return f"Fatto: tolti {removed} annunci. I recenti arrivano di nuovo ai prossimi controlli.", view_more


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
        "escludi": cmd_escludi, "includi": cmd_includi, "perenni": cmd_perenni, "timer": cmd_timer, "mercati": cmd_mercati,
        "stato": cmd_stato, "salvati": cmd_salvati, "priorita": cmd_priorita, "dashboard": cmd_dashboard, "pausa": cmd_pausa, "riprendi": cmd_riprendi,
        "annulla": cmd_annulla,
    }
    for name, fn in handlers.items():
        app.add_handler(CommandHandler(name, fn, filters=allowed))
    for name, fn in {"invita": cmd_invita, "utenti": cmd_utenti, "revoca_dashboard": cmd_revoca}.items():
        app.add_handler(CommandHandler(name, fn, filters=owner))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(allowed & filters.TEXT & ~filters.COMMAND, on_text))
