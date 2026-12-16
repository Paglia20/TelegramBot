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

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

import config
from monitor import group_name, source_group
from sources.ebay import get_rate_limits

BTN = InlineKeyboardButton
BACK = [BTN("Indietro", callback_data="m")]
MAX_TEXT = 3900  # Telegram rifiuta i messaggi oltre 4096 caratteri
PER_PAGE = 6  # fonti o parole per schermata, per non riempire il telefono di pulsanti
GREEN, YELLOW, RED, OFF = "\U0001F7E2", "\U0001F7E1", "\U0001F534", "\u26AA"
STATE_DOTS = {"ok": GREEN, "waiting": YELLOW, "error": RED, "blocked": RED, "quota": RED, "disabled": OFF}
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


def _paged(buttons: list, page: int, code: str) -> list:
    """Al massimo PER_PAGE pulsanti, più una riga per cambiare pagina quando serve."""
    pages = max(1, -(-len(buttons) // PER_PAGE))
    page = max(0, min(page, pages - 1))
    rows = _pairs(buttons[page * PER_PAGE:(page + 1) * PER_PAGE])
    nav = []
    if page > 0:
        nav.append(BTN(f"\u25C0 Pagina {page}", callback_data=f"{code}:{page - 1}"))
    if page < pages - 1:
        nav.append(BTN(f"Pagina {page + 2} di {pages} \u25B6", callback_data=f"{code}:{page + 1}"))
    return rows + ([nav] if nav else [])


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
    """Una o due parole sullo stato di un gruppo. I problemi in maiuscolo, perché saltino all'occhio."""
    states = [monitor.source_state(sid) for sid in members(monitor, gid)]
    on = [s for s in states if s != "disabled"]
    if not on:
        return "spento"
    for state, label in (("blocked", "BLOCCATO"), ("error", "ERRORE"), ("quota", "quota finita")):
        if state in on:
            return label
    return "in attesa" if all(s == "waiting" for s in on) else "ok"


def dot_of(monitor, ids: list) -> str:
    """Verde: risponde. Giallo: risponde solo in parte, o non ancora controllata. Rosso: non risponde. Bianco: spenta."""
    dots = {STATE_DOTS[monitor.source_state(sid)] for sid in ids} - {OFF}
    if not dots:
        return OFF
    return dots.pop() if len(dots) == 1 else YELLOW


def unit_name(unit: str) -> str:
    return "eBay" if unit == "ebay" else group_name(unit)


def unit_button(monitor, unit: str) -> str:
    """Codice del pulsante che apre la scheda della fonte."""
    return "ge" if unit == "ebay" else f"g:{unit}"


def ranked(monitor) -> list:
    """(posizione, fonte): prima le accese in ordine di priorità, poi le spente con posizione 0."""
    active = monitor.enabled_units()
    return [*enumerate(active, 1), *((0, u) for u in monitor.units() if u not in active)]


def _back_to_sources(monitor, unit: str):
    units = [u for _, u in ranked(monitor)]
    page = units.index(unit) // PER_PAGE if unit in units else 0
    return BTN("Indietro", callback_data=f"so:{page}")


def unit_text(monitor, unit: str) -> str:
    """Cosa sta succedendo a una fonte, in poche parole. Vuoto se va tutto bene."""
    ids = [sid for sid in monitor.unit_members(unit) if monitor.source_state(sid) != "disabled"]
    bad = [sid for sid in ids if monitor.source_state(sid) in ("blocked", "error", "quota")]
    if not ids:
        return "spenta"
    if bad and len(bad) < len(ids):
        return f"rispondono {len(ids) - len(bad)} mercati su {len(ids)}"
    if not bad:
        waiting = all(monitor.source_state(sid) == "waiting" for sid in ids)
        return "in attesa del primo controllo" if waiting else ""
    h, state = monitor.health[bad[0]], monitor.source_state(bad[0])
    if state == "error":
        return f"errore, {h.failures} tentativi falliti. Riprova alle {_clock(h.next_try)}" if h.next_try else "errore"
    until = _clock(monitor.pause_until(monitor.sources[bad[0]]))
    if state == "quota":
        return f"quota finita, riprende alle {until}"
    return f"<b>BLOCCATA dal sito ({h.blocked_status})</b>, riprova alle {until}"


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


# Schermate.

def view_main(ctx):
    """Prima schermata: quali fonti rispondono e quali no, in ordine di priorità."""
    store, monitor = _store(ctx), _monitor(ctx)
    midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    lines = [f"<b>Monitor annunci{' (eBay SANDBOX, dati finti)' if config.EBAY_SANDBOX else ''}</b>",
             "\u23F8 <b>IN PAUSA</b>: nessuna fonte viene controllata" if store.paused else "\u25B6 Monitoraggio attivo"]
    if monitor.missing_credentials:
        lines.append("Credenziali eBay mancanti nel file .env: eBay è spento.")
    if not store.keywords():
        lines.append("Nessuna parola da cercare: aggiungine una da Parole.")
    down, active, off = [], [], []
    for position, unit in ranked(monitor):
        dot = dot_of(monitor, monitor.unit_members(unit))
        name, note = html.escape(unit_name(unit)), unit_text(monitor, unit)
        if dot == OFF:
            off.append(name)
        elif dot == RED:
            down.append(f"{RED} {position}. {name}: {note}")
        else:
            active.append(f"{dot} {position}. {name}" + (f": {note}" if note else ""))
    lines += ["", f"<b>NON RISPONDONO ({len(down)})</b>", *(down or ["Nessuna, tutto a posto."])]
    lines += ["", f"<b>ATTIVE ({len(active)})</b>", *(active or ["Nessuna."])]
    if off:
        lines += ["", f"<b>SPENTE ({len(off)})</b>", f"{OFF} {', '.join(off)}"]
    today = store.notification_stats(midnight)["notified_today"]
    lines += ["", "Il numero è la priorità: la 1 viene prima.",
              f"Annunci di oggi: {today}. Aggiornato alle {datetime.now():%H:%M:%S}."]
    kb = [
        [BTN("Fonti", callback_data="so"), BTN("Priorità", callback_data="pr")],
        [BTN("Parole", callback_data="k"), BTN("Ultimi annunci", callback_data="r")],
        [BTN("Riprendi" if store.paused else "Pausa", callback_data="p"), BTN("Altro", callback_data="x")],
        [BTN("Aggiorna", callback_data="m")],
    ]
    miniapp = ctx.application.bot_data.get("miniapp")
    if miniapp:
        kb.insert(0, [BTN("Apri la dashboard", web_app=WebAppInfo(miniapp.url))])
    return fit("\n".join(lines)), InlineKeyboardMarkup(kb)


def view_more(ctx):
    store = _store(ctx)
    text = ("<b>Altro</b>\n\n"
            "<b>Controlla tutto</b>: fa partire subito un controllo su tutte le fonti accese.\n"
            "<b>Frequenze</b>: ogni quanto viene controllata ogni fonte.\n"
            "<b>Avvisi</b>: gli ultimi errori.\n"
            "<b>Stato completo</b>: ogni fonte e ogni mercato, in dettaglio.\n\n"
            f"Chiamate eBay oggi: {store.api_calls_today()} su {config.EBAY_DAILY_CALL_LIMIT}")
    kb = [
        [BTN("Controlla tutto", callback_data="run"), BTN("Frequenze", callback_data="t")],
        [BTN("Avvisi", callback_data="ev"), BTN("Stato completo", callback_data="s")],
        [BTN("Persone", callback_data="u"), *BACK],
    ]
    return text, InlineKeyboardMarkup(kb)


def view_sources(ctx, page: int = 0):
    """Le fonti, poche per pagina: si tocca una fonte per aprire la sua scheda."""
    monitor = _monitor(ctx)
    items = ranked(monitor)
    page = max(0, min(page, (len(items) - 1) // PER_PAGE))
    lines = ["<b>Fonti</b>", f"{GREEN} risponde  {YELLOW} in parte o in attesa  {RED} non risponde  {OFF} spenta", ""]
    buttons = []
    for i, (position, unit) in enumerate(items):
        dot = dot_of(monitor, monitor.unit_members(unit))
        buttons.append(BTN(f"{dot} {unit_name(unit)}"[:60], callback_data=unit_button(monitor, unit)))
        if i // PER_PAGE != page:
            continue
        detail = unit_text(monitor, unit)
        if not detail:
            gid = next(g for g in monitor.groups() if any(sid in monitor.unit_members(unit) for sid in members(monitor, g)))
            detail = f"prossimo controllo: {next_text(monitor, gid)}"
        lines.append(f"{dot} <b>{f'{position}. ' if position else ''}{html.escape(unit_name(unit))}</b>\n{detail}")
    if not items:
        lines.append("Nessuna fonte configurata.")
    if config.UNAVAILABLE_SOURCES:
        lines += ["", f"Non disponibili, perché il sito rifiuta il monitor: {', '.join(config.UNAVAILABLE_SOURCES)}."]
    kb = _paged(buttons, page, "so")
    kb.append([BTN("Aggiorna", callback_data=f"so:{page}"), *BACK])
    return fit("\n".join(lines)), InlineKeyboardMarkup(kb)


def _priority_lines(monitor, selected: str = "") -> list:
    lines = []
    for position, unit in ranked(monitor):
        if not position:
            continue
        row = f"{position}. {dot_of(monitor, monitor.unit_members(unit))} {html.escape(unit_name(unit))}"
        lines.append(f"\U0001F449 <b>{row}</b>" if unit == selected else row)
    return lines or ["Nessuna fonte accesa."]


def view_priority(ctx, page: int = 0):
    monitor = _monitor(ctx)
    text = ("<b>Priorità delle fonti</b>\n\nLa 1 è la più importante: è in cima agli elenchi e, se più annunci "
            "aspettano insieme, i suoi arrivano per primi.\n\n" + "\n".join(_priority_lines(monitor))
            + "\n\nTocca la fonte da spostare.")
    buttons = [BTN(f"{position}. {unit_name(unit)}"[:60], callback_data=f"pm:{unit}")
               for position, unit in ranked(monitor) if position]
    kb = _paged(buttons, page, "pr")
    last = [BTN("Ordine iniziale", callback_data="pz")] if _store(ctx).source_order else []
    kb.append([*last, *BACK])
    return fit(text), InlineKeyboardMarkup(kb)


def view_move(ctx, unit: str):
    """Sposta una fonte su o giù, vedendo subito il nuovo ordine."""
    monitor = _monitor(ctx)
    active = monitor.enabled_units()
    if unit not in active:
        return view_priority(ctx)
    position = active.index(unit)
    text = (f"<b>Sposta {html.escape(unit_name(unit))}</b>\nPriorità {position + 1} di {len(active)}\n\n"
            + "\n".join(_priority_lines(monitor, unit)))
    kb = []
    if position > 0:
        kb.append([BTN("\u2B06 Su", callback_data=f"pv:up:{unit}"), BTN("\u23EB Per prima", callback_data=f"pv:top:{unit}")])
    if position < len(active) - 1:
        kb.append([BTN("\u2B07 Giù", callback_data=f"pv:down:{unit}"),
                   BTN("\u23EC Per ultima", callback_data=f"pv:bottom:{unit}")])
    kb.append([BTN("Altra fonte", callback_data=f"pr:{position // PER_PAGE}"), BTN("Fatto", callback_data="m")])
    return fit(text), InlineKeyboardMarkup(kb)


def view_priority_reset(ctx):
    text = ("<b>Torno all'ordine iniziale?</b>\n\nL'ordine che hai scelto va perso e torna quello di partenza: "
            "eBay, Subito, Kleinanzeigen e così via.")
    return text, InlineKeyboardMarkup([[BTN("Sì, torna all'inizio", callback_data="pz:1"), BTN("No", callback_data="pr")]])


def view_ebay(ctx):
    monitor = _monitor(ctx)
    gids = [g for g in monitor.groups() if is_ebay(monitor, g)]
    lines = ["<b>eBay</b>", "", "I mercati sono divisi in gruppi, per restare nella quota giornaliera. "
             "Tocca un gruppo per gestirlo.", ""]
    for gid in gids:
        dot, every = dot_of(monitor, members(monitor, gid)), _fmt_seconds(monitor.group_budget(gid).effective)
        lines.append(f"{dot} <b>{html.escape(group_name(gid))}</b>: {group_badge(monitor, gid)}, "
                     f"ogni {every}, prossimo: {next_text(monitor, gid)}")
    if not gids:
        lines.append("eBay non è configurato.")
    active = monitor.enabled_units()
    kb = _pairs([BTN(f"{dot_of(monitor, members(monitor, g))} {group_name(g)}"[:60], callback_data=f"g:{g}")
                 for g in gids])
    if "ebay" in active:
        lines += ["", f"Priorità: {active.index('ebay') + 1} di {len(active)}"]
        kb.append([BTN("Priorità", callback_data="pm:ebay")])
    kb.append([BTN("Aggiorna", callback_data="ge"), _back_to_sources(monitor, "ebay")])
    return fit("\n".join(lines)), InlineKeyboardMarkup(kb)


def view_group(ctx, gid: str):
    monitor = _monitor(ctx)
    ids = members(monitor, gid)
    on = [sid for sid in ids if monitor.source_state(sid) != "disabled"]
    budget = monitor.group_budget(gid)
    lines = [f"{dot_of(monitor, ids)} <b>{html.escape(group_name(gid))}</b>", ""]
    if len(ids) == 1:
        lines.append(f"Stato: {source_text(monitor, ids[0])}")
    else:
        lines.append(f"Mercati accesi: {len(on)} di {len(ids)}")
        lines += [f"{dot_of(monitor, [sid])} {html.escape(monitor.sources[sid].name)}: {source_text(monitor, sid)}"
                  for sid in ids]
    lines += ["", f"Prossimo controllo: {next_text(monitor, gid)}"]
    if on:
        lines.append(f"Frequenza: ogni {_fmt_seconds(budget.effective)} circa")
    active = monitor.enabled_units()
    if gid in active:
        lines.append(f"Priorità: {active.index(gid) + 1} di {len(active)}")
    kb = [[BTN("Controlla ora", callback_data=f"run:{gid}"),
           BTN("Spegni" if on else "Accendi", callback_data=f"{'off' if on else 'on'}:{gid}")]]
    row = [BTN("Frequenza", callback_data=f"f:{gid}")] if on else []
    if gid in active:
        row.append(BTN("Priorità", callback_data=f"pm:{gid}"))
    if len(ids) > 1:
        row.append(BTN("Singoli mercati", callback_data=f"mk:{gid}"))
    if row:
        kb.append(row)
    kb.append([BTN("Aggiorna", callback_data=f"g:{gid}"),
               BTN("Indietro", callback_data="ge") if is_ebay(monitor, gid) else _back_to_sources(monitor, gid)])
    return fit("\n".join(lines)), InlineKeyboardMarkup(kb)


def view_members(ctx, gid: str):
    monitor = _monitor(ctx)
    ids = members(monitor, gid)
    on = {sid for sid in ids if monitor.source_state(sid) != "disabled"}
    text = (f"<b>{html.escape(group_name(gid))}</b>\n\nTocca un mercato per accenderlo o spegnerlo.\n"
            f"Accesi: {len(on)} di {len(ids)}. {OFF} vuol dire spento.")
    kb = _pairs([BTN(f"{dot_of(monitor, [sid])} {monitor.sources[sid].name}", callback_data=f"mt:{sid}")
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
        return BTN(("\u2705 " if seconds == current else "") + label, callback_data=f"fs:{value}:{gid}")

    kb = [[choice(fastest, f"La più veloce ({_fmt_seconds(fastest)})", 0)]]
    kb += _pairs([choice(s, f"ogni {_fmt_seconds(s)}", s) for s in FREQUENCIES if s > fastest])
    kb.append([BTN("Altro valore", callback_data=f"fc:{gid}"), BTN("Indietro", callback_data=f"g:{gid}")])
    return text, InlineKeyboardMarkup(kb)


def view_timer(ctx, page: int = 0):
    monitor = _monitor(ctx)
    lines = ["<b>Frequenze</b>", "", "Ogni quanto viene controllata ogni fonte. Tocca quella da cambiare.", ""]
    buttons = []
    for gid in monitor.groups():
        every = _fmt_seconds(monitor.group_budget(gid).effective)
        lines.append(f"{html.escape(group_name(gid))}: ogni {every}")
        buttons.append(BTN(f"{group_name(gid)}: {every}"[:60], callback_data=f"f:{gid}"))
    return fit("\n".join(lines)), InlineKeyboardMarkup([*_paged(buttons, page, "t"), [BTN("Indietro", callback_data="x")]])


def view_keywords(ctx, page: int = 0):
    store = _store(ctx)
    items, counts = store.keywords(), store.keyword_counts()
    lines = [f"- {html.escape(k.term)} ({counts.get(k.term, 0)} annunci)" for k in items] or ["Nessuna parola. Aggiungine una."]
    text = "<b>Parole monitorate</b>\n\n" + "\n".join(lines) + "\n\nTocca una parola per rimuoverla."
    kb = _paged([BTN(f"Rimuovi: {k.term}"[:60], callback_data=f"kd:{k.id}") for k in items], page, "k")
    kb.append([BTN("Aggiungi parola", callback_data="ka"),
               BTN(f"Escluse ({len(store.excludes())})", callback_data="e")])
    kb.append(BACK)
    return fit(text), InlineKeyboardMarkup(kb)


def view_excludes(ctx, page: int = 0):
    items = _store(ctx).excludes()
    lines = [f"- {html.escape(t)}" for _, t in items] or ["Nessuna esclusione."]
    text = (
        "<b>Parole escluse</b>\n\nUn annuncio che contiene una di queste parole nel titolo viene ignorato, "
        "per tutte le ricerche. Il confronto è per parola intera: 'cover' non blocca 'covers', aggiungi entrambe "
        "se servono. Tocca una parola per toglierla.\n\n" + "\n".join(lines)
    )
    kb = _paged([BTN(f"Rimuovi: {t}"[:60], callback_data=f"ed:{i}") for i, t in items], page, "e")
    kb.append([BTN("Aggiungi esclusione", callback_data="ea"), BTN("Indietro", callback_data="k")])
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
    return fit("\n".join(lines)), InlineKeyboardMarkup([[BTN("Aggiorna", callback_data="ev"), BTN("Indietro", callback_data="x")]])


def view_users(ctx):
    users = _store(ctx).users()
    if users:
        lines = [f"- {html.escape(u['name'])} (dal {datetime.fromtimestamp(u['added_at']).strftime('%d/%m/%Y')})"
                 for u in users]
        text = "<b>Persone collegate</b>\n\nOltre a te:\n" + "\n".join(lines) + "\n\nTocca un nome per rimuoverlo."
    else:
        text = "<b>Persone collegate</b>\n\nSolo tu."
    kb = [[BTN(f"Rimuovi: {u['name']}"[:60], callback_data=f"ud:{u['chat_id']}")] for u in users]
    kb.append([BTN("Invita una persona", callback_data="ui"), BTN("Indietro", callback_data="x")])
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
        head = f"{dot_of(monitor, ids)} <b>{html.escape(group_name(gid))}</b> (ogni {_fmt_seconds(monitor.group_budget(gid).effective)}, " \
               f"prossimo: {next_text(monitor, gid)})"
        if len(ids) == 1:
            lines += ["", head, source_text(monitor, ids[0])]
        else:
            lines += ["", head, *(f"{dot_of(monitor, [sid])} {html.escape(monitor.sources[sid].name)}: {source_text(monitor, sid)}"
                                  for sid in ids)]
    return fit("\n".join(lines)), InlineKeyboardMarkup([[BTN("Aggiorna", callback_data="s"), BTN("Indietro", callback_data="x")]])
