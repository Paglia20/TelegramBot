"""Schermate del pannello Telegram: messaggi con pulsanti, aperti da /menu.

Qui si costruiscono solo testo e tastiera di ogni schermata. Comandi e pressioni dei pulsanti
sono gestiti in telegram_ui.py. Il pannello non usa la dashboard web: tutti e due leggono
e comandano lo stesso Monitor, quindi mostrano sempre le stesse cose.

Ogni pulsante porta con sé un codice breve (Telegram accetta al massimo 64 byte), per esempio
"g:subito" = apri la scheda del gruppo subito, "run:subito" = controllalo adesso.
"""
import html
import time
from datetime import datetime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import config
from monitor import group_name, source_group
from sources.ebay import get_rate_limits

BTN = InlineKeyboardButton
BACK = [BTN("Indietro", callback_data="m")]
MAX_TEXT = 3900  # Telegram rifiuta i messaggi oltre 4096 caratteri
FREQUENCIES = [60, 120, 300, 600, 900, 1800, 3600]


def _store(ctx):
    return ctx.application.bot_data["store"]


def _monitor(ctx):
    return ctx.application.bot_data["monitor"]


def fit(text: str) -> str:
    """Taglia un testo troppo lungo a fine riga, così i tag HTML restano interi."""
    if len(text) <= MAX_TEXT:
        return text
    lines, size = [], 0
    for line in text.split("\n"):
        size += len(line) + 1
        if size > MAX_TEXT:
            break
        lines.append(line)
    return "\n".join(lines) + "\n..."


def _pairs(buttons: list) -> list:
    return [buttons[i:i + 2] for i in range(0, len(buttons), 2)]


def _fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d/%m %H:%M:%S") if ts else "mai"


def _clock(ts: float) -> str:
    moment = datetime.fromtimestamp(ts)
    return moment.strftime("%H:%M" if moment.date() == datetime.now().date() else "%d/%m %H:%M")


def _fmt_seconds(s: int) -> str:
    return f"{s} s" if s < 120 else f"{s // 60} min {s % 60} s" if s % 60 else f"{s // 60} min"


# Stato di fonti e gruppi, in parole.

def source_text(monitor, sid: str) -> str:
    src, h, state = monitor.sources[sid], monitor.health.get(sid), monitor.source_state(sid)
    if state == "disabled":
        return "disattivato"
    if state == "blocked":
        return f"<b>BLOCCATO dal sito ({h.blocked_status})</b>, riprova alle {_clock(monitor.pause_until(src))}"
    if state == "quota":
        return f"in pausa per quota fino alle {_clock(monitor.pause_until(src))}"
    if state == "error":
        return f"<b>errore</b> {h.failures} volte di fila: {html.escape(h.last_error[:100])}"
    return "in attesa del primo controllo" if state == "waiting" else f"ok, controllato alle {_clock(h.last_ok)}"


def members(monitor, gid: str) -> list:
    return [s.id for s in monitor.sources.values() if source_group(s) == gid]


def is_ebay(monitor, gid: str) -> bool:
    return any(getattr(monitor.sources[sid], "quota_group", None) == "ebay" for sid in members(monitor, gid))


def group_badge(monitor, gid: str) -> str:
    """Una o due parole per il pulsante del gruppo. I problemi in maiuscolo, perché saltino all'occhio."""
    states = [monitor.source_state(sid) for sid in members(monitor, gid)]
    on = [s for s in states if s != "disabled"]
    if not on:
        return "spento"
    for state, label in (("blocked", "BLOCCATO"), ("error", "ERRORE"), ("quota", "quota finita")):
        if state in on:
            return label
    return "in attesa" if all(s == "waiting" for s in on) else "ok"


def next_text(monitor, gid: str) -> str:
    states = [monitor.source_state(sid) for sid in members(monitor, gid)]
    if all(s == "disabled" for s in states):
        return "spento"
    if monitor.store.paused:
        return "in pausa"
    if all(s in ("disabled", "blocked", "quota") for s in states):
        return "fermo"
    left = round(monitor.next_cycle_by_group.get(gid, 0) - time.time())
    return f"tra {left // 60}:{left % 60:02d}" if left > 0 else "in corso"


def problems(monitor) -> list:
    return [f"{html.escape(src.name)}: {source_text(monitor, sid)}" for sid, src in monitor.sources.items()
            if monitor.source_state(sid) in ("blocked", "error", "quota")]


# Schermate.

def view_main(ctx):
    store, monitor = _store(ctx), _monitor(ctx)
    midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    stats = store.notification_stats(midnight)
    lines = [f"<b>Monitor annunci{' (eBay SANDBOX, dati finti)' if config.EBAY_SANDBOX else ''}</b>", ""]
    lines.append("Monitoraggio: <b>IN PAUSA</b>" if store.paused else "Monitoraggio: attivo")
    if monitor.missing_credentials:
        lines.append("Credenziali eBay mancanti nel file .env: eBay è spento.")
    if not store.keywords():
        lines.append("Nessuna parola da cercare: aggiungine una da Parole.")
    issues = problems(monitor)
    if issues:
        lines += ["", "<b>Da controllare</b>", *issues[:8]]
        if len(issues) > 8:
            lines.append(f"e altre {len(issues) - 8}: vedi Stato completo")
    else:
        lines.append("Nessun sito bloccato o in errore.")
    lines += ["", f"Annunci notificati oggi: {stats['notified_today']}",
              f"Chiamate eBay oggi: {store.api_calls_today()} su {config.EBAY_DAILY_CALL_LIMIT}",
              "", f"Aggiornato alle {datetime.now():%H:%M:%S}"]
    disabled = store.disabled_sources()

    def count(ebay: bool) -> str:
        ids = [sid for gid in monitor.groups() if is_ebay(monitor, gid) == ebay for sid in members(monitor, gid)]
        return f"{sum(sid not in disabled for sid in ids)}/{len(ids)}"

    kb = [
        [BTN(f"Siti ({count(False)})", callback_data="gs"), BTN(f"eBay ({count(True)})", callback_data="ge")],
        [BTN(f"Parole ({len(store.keywords())})", callback_data="k"),
         BTN(f"Escluse ({len(store.excludes())})", callback_data="e")],
        [BTN("Frequenze", callback_data="t"), BTN("Ultimi annunci", callback_data="r")],
        [BTN("Stato completo", callback_data="s"), BTN("Avvisi", callback_data="ev")],
        [BTN("Controlla tutto", callback_data="run"), BTN("Riprendi" if store.paused else "Pausa", callback_data="p")],
        [BTN("Persone", callback_data="u"), BTN("Aggiorna", callback_data="m")],
    ]
    return fit("\n".join(lines)), InlineKeyboardMarkup(kb)


def _view_groups(ctx, title: str, note: str, gids: list, refresh: str):
    monitor = _monitor(ctx)
    lines = [f"<b>{title}</b>", "", note, ""]
    for gid in gids:
        every = _fmt_seconds(monitor.group_budget(gid).effective)
        lines.append(f"<b>{html.escape(group_name(gid))}</b>: {group_badge(monitor, gid)}, "
                     f"ogni {every}, prossimo: {next_text(monitor, gid)}")
    if not gids:
        lines.append("Nessuna fonte configurata.")
    kb = _pairs([BTN(f"{group_name(g)}: {group_badge(monitor, g)}"[:60], callback_data=f"g:{g}") for g in gids])
    kb.append([BTN("Aggiorna", callback_data=refresh), *BACK])
    return fit("\n".join(lines)), InlineKeyboardMarkup(kb)


def view_sites(ctx):
    monitor = _monitor(ctx)
    return _view_groups(ctx, "Siti di annunci", "Tocca un sito per gestirlo.",
                        [g for g in monitor.groups() if not is_ebay(monitor, g)], "gs")


def view_ebay(ctx):
    monitor = _monitor(ctx)
    return _view_groups(ctx, "eBay", "I mercati sono divisi in gruppi, per restare nella quota giornaliera. "
                        "Tocca un gruppo per gestirlo.", [g for g in monitor.groups() if is_ebay(monitor, g)], "ge")


def view_sources(ctx):
    return _view_groups(ctx, "Tutte le fonti", "Tocca una fonte per gestirla.", _monitor(ctx).groups(), "mk")


def view_group(ctx, gid: str):
    monitor = _monitor(ctx)
    ids = members(monitor, gid)
    on = [sid for sid in ids if monitor.source_state(sid) != "disabled"]
    budget = monitor.group_budget(gid)
    lines = [f"<b>{html.escape(group_name(gid))}</b>", ""]
    if len(ids) == 1:
        lines.append(f"Stato: {source_text(monitor, ids[0])}")
    else:
        lines.append(f"Mercati accesi: {len(on)} di {len(ids)}")
        lines += [f"{html.escape(monitor.sources[sid].name)}: {source_text(monitor, sid)}" for sid in ids]
    lines += ["", f"Prossimo controllo: {next_text(monitor, gid)}"]
    if on:
        lines.append(f"Frequenza: ogni {_fmt_seconds(budget.effective)} circa")
    kb = [[BTN("Controlla ora", callback_data=f"run:{gid}"),
           BTN("Spegni" if on else "Accendi", callback_data=f"{'off' if on else 'on'}:{gid}")]]
    row = [BTN("Frequenza", callback_data=f"f:{gid}")] if on else []
    if len(ids) > 1:
        row.append(BTN("Singoli mercati", callback_data=f"mk:{gid}"))
    if row:
        kb.append(row)
    kb.append([BTN("Aggiorna", callback_data=f"g:{gid}"),
               BTN("Indietro", callback_data="ge" if is_ebay(monitor, gid) else "gs")])
    return fit("\n".join(lines)), InlineKeyboardMarkup(kb)


def view_members(ctx, gid: str):
    monitor = _monitor(ctx)
    ids = members(monitor, gid)
    on = {sid for sid in ids if monitor.source_state(sid) != "disabled"}
    text = (f"<b>{html.escape(group_name(gid))}</b>\n\nTocca un mercato per accenderlo o spegnerlo.\n"
            f"Accesi: {len(on)} di {len(ids)}")
    kb = _pairs([BTN(f"[{'x' if sid in on else ' '}] {monitor.sources[sid].name}", callback_data=f"mt:{sid}")
                 for sid in ids])
    kb.append([BTN("Indietro", callback_data=f"g:{gid}")])
    return text, InlineKeyboardMarkup(kb)


def view_frequency(ctx, gid: str):
    monitor = _monitor(ctx)
    budget, fastest = monitor.group_budget(gid), monitor.fastest_interval(gid)
    reason = ("Più veloce di così finirebbe la quota giornaliera di eBay."
              if is_ebay(monitor, gid) else "Più veloce di così rischieresti di farti bloccare.")
    text = (f"<b>Frequenza di {html.escape(group_name(gid))}</b>\n\nAdesso: ogni {_fmt_seconds(budget.effective)} circa\n"
            f"Massimo: ogni {_fmt_seconds(fastest)}. {reason}")
    current = max(budget.requested, fastest)

    def choice(seconds: int, label: str, value: int):
        return BTN(("[x] " if seconds == current else "") + label, callback_data=f"fs:{value}:{gid}")

    kb = [[choice(fastest, f"La più veloce ({_fmt_seconds(fastest)})", 0)]]
    kb += _pairs([choice(s, f"ogni {_fmt_seconds(s)}", s) for s in FREQUENCIES if s > fastest])
    kb.append([BTN("Altro valore", callback_data=f"fc:{gid}"), BTN("Indietro", callback_data=f"g:{gid}")])
    return text, InlineKeyboardMarkup(kb)


def view_timer(ctx):
    monitor = _monitor(ctx)
    lines = ["<b>Frequenze</b>", "", "Ogni quanto viene controllata ogni fonte. Tocca quella da cambiare.", ""]
    buttons = []
    for gid in monitor.groups():
        every = _fmt_seconds(monitor.group_budget(gid).effective)
        lines.append(f"{html.escape(group_name(gid))}: ogni {every}")
        buttons.append(BTN(f"{group_name(gid)}: {every}"[:60], callback_data=f"f:{gid}"))
    return fit("\n".join(lines)), InlineKeyboardMarkup([*_pairs(buttons), BACK])


def view_keywords(ctx):
    store = _store(ctx)
    items, counts = store.keywords(), store.keyword_counts()
    lines = [f"- {html.escape(k.term)} ({counts.get(k.term, 0)} annunci)" for k in items] or ["Nessuna parola. Aggiungine una."]
    text = "<b>Parole monitorate</b>\n\n" + "\n".join(lines) + "\n\nTocca una parola per rimuoverla."
    kb = [[BTN(f"Rimuovi: {k.term}"[:60], callback_data=f"kd:{k.id}")] for k in items]
    kb.append([BTN("Aggiungi parola", callback_data="ka")])
    kb.append(BACK)
    return fit(text), InlineKeyboardMarkup(kb)


def view_excludes(ctx):
    items = _store(ctx).excludes()
    lines = [f"- {html.escape(t)}" for _, t in items] or ["Nessuna esclusione."]
    text = (
        "<b>Parole escluse</b>\n\nUn annuncio che contiene una di queste parole nel titolo viene ignorato, "
        "per tutte le ricerche. Il confronto è per parola intera: 'cover' non blocca 'covers', aggiungi entrambe "
        "se servono. Tocca una parola per toglierla.\n\n" + "\n".join(lines)
    )
    kb = [[BTN(f"Rimuovi: {t}"[:60], callback_data=f"ed:{i}")] for i, t in items]
    kb.append([BTN("Aggiungi esclusione", callback_data="ea")])
    kb.append(BACK)
    return fit(text), InlineKeyboardMarkup(kb)


def view_recent(ctx):
    monitor = _monitor(ctx)
    lines = ["<b>Ultimi annunci</b>", ""]
    rows = _store(ctx).recent_notified(10)
    for r in rows:
        price = f"{r['price']:.2f} {r['currency'] or ''}".strip() if r["price"] is not None else "prezzo n.d."
        site = monitor.sources[r["source"]].name if r["source"] in monitor.sources else r["source"]
        title = html.escape(r["title"][:90])
        if str(r["url"]).startswith("https://"):
            title = f'<a href="{html.escape(r["url"], quote=True)}">{title}</a>'
        lines += [title, f"{price}, {html.escape(site)}, {_clock(r['first_seen'])}", ""]
    if not rows:
        lines.append("Ancora nessuno. Arrivano solo quelli pubblicati dopo che hai aggiunto la parola.")
    return fit("\n".join(lines)), InlineKeyboardMarkup([[BTN("Aggiorna", callback_data="r"), *BACK]])


def view_events(ctx):
    events = ctx.application.bot_data.get("events")
    records = [r for r in (events.records if events else []) if r["level"] != "INFO"][-12:][::-1]
    lines = ["<b>Avvisi ed errori recenti</b>", "", "Dal più nuovo. L'elenco si azzera quando riavvii il bot.", ""]
    lines += [f"{_clock(r['ts'])}  {html.escape(r['msg'][:220])}" for r in records] or ["Nessun avviso. Tutto regolare."]
    return fit("\n".join(lines)), InlineKeyboardMarkup([[BTN("Aggiorna", callback_data="ev"), *BACK]])


def view_users(ctx):
    users = _store(ctx).users()
    if users:
        lines = [f"- {html.escape(u['name'])} (dal {datetime.fromtimestamp(u['added_at']).strftime('%d/%m/%Y')})"
                 for u in users]
        text = "<b>Persone collegate</b>\n\nOltre a te:\n" + "\n".join(lines) + "\n\nTocca un nome per rimuoverlo."
    else:
        text = "<b>Persone collegate</b>\n\nSolo tu."
    kb = [[BTN(f"Rimuovi: {u['name']}"[:60], callback_data=f"ud:{u['chat_id']}")] for u in users]
    kb.append([BTN("Invita una persona", callback_data="ui")])
    kb.append(BACK)
    return fit(text), InlineKeyboardMarkup(kb)


async def view_status(ctx):
    store, monitor = _store(ctx), _monitor(ctx)
    lines = ["<b>Stato completo</b>", "", f"Monitor: {'in pausa' if store.paused else 'attivo'}"]
    if monitor.missing_credentials:
        lines.append("Credenziali eBay mancanti: aggiungi EBAY_CLIENT_ID e EBAY_CLIENT_SECRET nel file .env")
    auth = ctx.application.bot_data.get("ebay_auth")
    rate = await get_rate_limits(auth) if auth else None
    if rate:
        reset = f", si azzera alle {_clock(rate['reset'].timestamp())}" if rate["reset"] else ""
        lines.append(f"Quota eBay: {rate['remaining']} rimaste su {rate['limit']}{reset}")
    else:
        lines.append(f"Chiamate eBay oggi (conteggio locale): {store.api_calls_today()}")
    forecast = sum(monitor.group_budget(g).daily_calls for g in monitor.groups() if is_ebay(monitor, g))
    lines.append(f"Chiamate eBay previste: circa {forecast} al giorno")
    outbox = store.outbox_stats()
    if outbox["pending"]:
        lines.append(f"Notifiche in coda per un errore di Telegram: {outbox['pending']} "
                     f"(la più vecchia del {_fmt_time(outbox['oldest'])})")
    lines.append(f"Annunci nello storico: {store.seen_count()}")
    for gid in monitor.groups():
        ids = members(monitor, gid)
        head = f"<b>{html.escape(group_name(gid))}</b> (ogni {_fmt_seconds(monitor.group_budget(gid).effective)}, " \
               f"prossimo: {next_text(monitor, gid)})"
        if len(ids) == 1:
            lines += ["", head, source_text(monitor, ids[0])]
        else:
            lines += ["", head, *(f"{html.escape(monitor.sources[sid].name)}: {source_text(monitor, sid)}" for sid in ids)]
    return fit("\n".join(lines)), InlineKeyboardMarkup([[BTN("Aggiorna", callback_data="s"), *BACK]])
