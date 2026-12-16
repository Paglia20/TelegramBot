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
from monitor import WINDOW_HELP, WINDOW_WARNING, group_name, source_group, window_text
from sources.ebay import get_rate_limits

BTN = InlineKeyboardButton
BACK = [BTN("Indietro", callback_data="m")]
MAX_TEXT = 3900  # Telegram rifiuta i messaggi oltre 4096 caratteri
PER_PAGE = 6  # fonti o parole per schermata, per non riempire il telefono di pulsanti
CLEAR_CONFIRM_SECONDS = 120
GREEN, YELLOW, RED, OFF, BLUE = "\U0001F7E2", "\U0001F7E1", "\U0001F534", "\u26AA", "\U0001F535"
STATE_DOTS = {"ok": GREEN, "waiting": YELLOW, "error": RED, "blocked": RED, "quota": RED, "disabled": OFF, "idle": BLUE}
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
    if state == "idle":
        return "accesa, ma nessuna parola la usa"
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
    if all(s == "idle" for s in on):
        return "nessuna parola"
    return "in attesa" if all(s == "waiting" for s in on) else "ok"


def dot_of(monitor, ids: list) -> str:
    """Verde: risponde. Giallo: risponde solo in parte, o non ancora controllata. Rosso: non risponde.
    Blu: accesa, ma nessuna parola la usa. Bianco: spenta."""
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
    if all(monitor.source_state(sid) == "idle" for sid in ids):
        return "nessuna parola la usa"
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
    if all(s in ("disabled", "blocked", "quota", "idle") for s in states):
        return "nessuna parola"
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
            f"Chiamate eBay oggi: {store.api_calls_today()} su {config.EBAY_DAILY_CALL_LIMIT}\n"
            f"Database: {store.seen_count()} annunci, {store.size_bytes() / 1e6:.1f} MB")
    kb = [
        [BTN("Controlla tutto", callback_data="run"), BTN("Frequenze", callback_data="t")],
        [BTN("Avvisi", callback_data="ev"), BTN("Stato completo", callback_data="s")],
        [BTN("Persone", callback_data="u"), BTN("Clear Database", callback_data="cx")],
        BACK,
    ]
    return text, InlineKeyboardMarkup(kb)


def view_clear(ctx, last_step: bool = False):
    """Clear Database, in due conferme. Il secondo pulsante scade dopo CLEAR_CONFIRM_SECONDS."""
    count = _store(ctx).clearable_count()
    if not count:
        return ("<b>Clear Database</b>\n\nLo storico è già vuoto: non c'è niente da cancellare.",
                InlineKeyboardMarkup([[BTN("Indietro", callback_data="x")]]))
    if last_step:
        return (f"<b>Ultima conferma</b>\n\nCancello {count} annunci dallo storico?",
                InlineKeyboardMarkup([[BTN(f"Sì, cancella {count} annunci", callback_data=f"cx:{int(time.time())}")],
                                      [BTN("No, torna indietro", callback_data="x")]]))
    text = (f"<b>Clear Database</b>\n\nCancella lo storico: {count} annunci.\n\n"
            "<b>Restano</b>: parole, parole escluse, annunci salvati, persone, frequenze e priorità.\n"
            f"<b>Arrivano di nuovo</b> gli annunci recenti, anche se li hai già visti: quelli delle ultime "
            f"{config.MAX_CATCHUP_HOURS} ore dai siti e degli ultimi {config.FORUM_CATCHUP_HOURS // 24} giorni dai forum, o il recupero che hai scelto per la fonte.\n\nPrima faccio una copia di sicurezza sul computer del bot.")
    return text, InlineKeyboardMarkup([[BTN("Continua", callback_data="cx:ok")], [BTN("Annulla", callback_data="x")]])


def view_sources(ctx, page: int = 0):
    """Le fonti, poche per pagina: si tocca una fonte per aprire la sua scheda."""
    monitor = _monitor(ctx)
    items = ranked(monitor)
    page = max(0, min(page, (len(items) - 1) // PER_PAGE))
    lines = ["<b>Fonti</b>", f"{GREEN} risponde  {YELLOW} in parte o in attesa  {RED} non risponde  {BLUE} nessuna parola la usa  {OFF} spenta", ""]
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
        lines.append(f"Recupero: {window_line(monitor, 'ebay')}")
        kb.append([BTN("Priorità", callback_data="pm:ebay"), BTN("Recupero", callback_data="wi:ebay")])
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
    if gid in monitor.units():
        lines.append(f"Recupero: {window_line(monitor, gid)}")
    kb = [[BTN("Controlla ora", callback_data=f"run:{gid}"),
           BTN("Spegni" if on else "Accendi", callback_data=f"{'off' if on else 'on'}:{gid}")]]
    row = [BTN("Frequenza", callback_data=f"f:{gid}")] if on else []
    if gid in active:
        row.append(BTN("Priorità", callback_data=f"pm:{gid}"))
    if len(ids) > 1:
        row.append(BTN("Singoli mercati", callback_data=f"mk:{gid}"))
    if row:
        kb.append(row)
    if on and gid in monitor.units():
        kb.append([BTN("Recupero", callback_data=f"wi:{gid}")])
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


def window_line(monitor, unit: str) -> str:
    seconds = monitor.store.windows.get(unit)
    if seconds is None:
        return f"{window_text(monitor.default_window(unit))} (predefinito)"
    return window_text(seconds)


def view_window(ctx, unit: str):
    monitor = _monitor(ctx)
    chosen = monitor.store.windows.get(unit)
    limits = monitor.window_limits(unit)
    text = (f"<b>Recupero di {html.escape(unit_name(unit))}</b>\n\nAdesso: {window_line(monitor, unit)}\n"
            f"{html.escape(monitor.window_progress(unit))}\n\n"
            f"{html.escape(WINDOW_HELP)}\n\n" + (f"{html.escape(limits)}\n\n" if limits else "")
            + f"\u26A0 <b>Attenzione.</b> {html.escape(WINDOW_WARNING)}")
    kb = _pairs([BTN(("\u2705 " if s == chosen else "") + window_text(s),
                     callback_data=f"{'ws' if 0 < s <= config.WINDOW_SAFE_SECONDS else 'wc'}:{s}:{unit}") for s in config.WINDOWS])
    kb.append([BTN(("\u2705 " if chosen is None else "") + "Predefinito", callback_data=f"ws:d:{unit}"),
               BTN("Indietro", callback_data="ge" if unit == "ebay" else f"g:{unit}")])
    return fit(text), InlineKeyboardMarkup(kb)


def view_window_confirm(ctx, seconds: int, unit: str):
    text = (f"<b>{html.escape(unit_name(unit))}: recupero {window_text(seconds)}?</b>\n\n{html.escape(WINDOW_WARNING)}")
    return text, InlineKeyboardMarkup([[BTN("Sì, è una prova", callback_data=f"ws:{seconds}:{unit}")],
                                       [BTN("No, torna indietro", callback_data=f"wi:{unit}")]])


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
    _monitor(ctx).link_words()
    items, counts = store.keywords(), store.keyword_counts()
    lines = []
    for k in items:
        details = [f"{counts.get(k.term, 0)} annunci", *([units_text(k)] if k.units else []), *filter(None, [prices_text(k)])]
        lines.append(f"- {html.escape(k.term)} ({html.escape(', '.join(details))})")
    text = ("<b>Parole monitorate</b>\n\n" + "\n".join(lines or ["Nessuna parola. Aggiungine una."])
            + "\n\nTocca una parola per scegliere dove cercarla, mettere un limite di prezzo o toglierla.")
    kb = _paged([BTN(k.term[:60], callback_data=f"kw:{k.id}") for k in items], page, "k")
    kb.append([BTN("Aggiungi parola", callback_data="ka")])
    kb.append([BTN(f"Perenni ({len(store.always())})", callback_data="al"),
               BTN(f"Escluse ({len(store.excludes())})", callback_data="e")])
    kb.append(BACK)
    return fit(text), InlineKeyboardMarkup(kb)


def units_text(keyword) -> str:
    return "solo " + ", ".join(unit_name(u) for u in keyword.units) if keyword.units else "tutte le fonti"


def prices_text(keyword) -> str:
    """Limiti di prezzo in parole, vuoto se non ce ne sono."""
    low, high = keyword.price_min, keyword.price_max
    return " ".join([*([f"da {low:g} €"] if low is not None else []), *([f"fino a {high:g} €"] if high is not None else [])])


def view_keyword(ctx, keyword_id: int):
    """Dettaglio di una parola: dove si cerca, limiti di prezzo, rimozione."""
    k = _store(ctx).keyword(keyword_id)
    if k is None:
        return view_keywords(ctx)
    _monitor(ctx).link_words()
    text = (f"<b>{html.escape(k.term)}</b>\n\nAnnunci trovati: {_store(ctx).keyword_counts().get(k.term, 0)}\n"
            f"Cerca in: {html.escape(units_text(k))}\nPrezzo: {prices_text(k) or 'nessun limite'}")
    kb = [[BTN("Dove cercare", callback_data=f"kc:{k.id}"), BTN("Limite di prezzo", callback_data=f"kp:{k.id}")],
          [BTN("Rimuovi", callback_data=f"kd:{k.id}"), BTN("Indietro", callback_data="k")]]
    return fit(text), InlineKeyboardMarkup(kb)


def view_keyword_units(ctx, keyword_id: int, page: int = 0):
    monitor, k = _monitor(ctx), _store(ctx).keyword(keyword_id)
    if k is None:
        return view_keywords(ctx)
    text = (f"<b>Dove cercare {html.escape(k.term)}</b>\n\nAdesso: {html.escape(units_text(k))}.\n\n"
            + ("Tocca una fonte per aggiungerla o toglierla." if k.units else "Tocca una fonte per cercare solo lì. Poi puoi aggiungerne altre.")
            + " Vale dal prossimo controllo.")
    page = max(0, min(page, (len(monitor.units()) - 1) // PER_PAGE))
    kb = _paged([BTN(("\u2705 " if k.units and u in k.units else "") + unit_name(u), callback_data=f"ks:{k.id}:{page}:{u}")
                 for u in monitor.units()], page, f"kc:{k.id}")
    if k.units:
        kb.append([BTN("Cerca in tutte le fonti", callback_data=f"kt:{k.id}")])
    kb.append([BTN("Indietro", callback_data=f"kw:{k.id}")])
    return text, InlineKeyboardMarkup(kb)


def always_where_text(store) -> str:
    units = store.always_units
    return "tutte le fonti" if units is None else ", ".join(unit_name(u) for u in units) or "nessuna fonte"


def view_always(ctx, page: int = 0):
    """Parole perenni: per ogni parola chiave, ricerche in più nelle fonti scelte."""
    store = _store(ctx)
    items = store.always()
    text = (
        "<b>Parole perenni</b>\n\nAggiungono ricerche, non filtrano niente. Con <b>ferrari f40</b> e la perenne "
        "<b>parts</b> cerco sia ferrari f40 sia ferrari f40 parts.\n\n"
        f"Dove: {html.escape(always_where_text(store))}.\n{html.escape(_monitor(ctx).extra_text())}\n\n"
        "Tocca una parola per toglierla.\n\n"
        + html.escape(", ".join(t for _, t in items) or "Nessuna parola perenne.")
    )
    kb = _paged([BTN(f"Rimuovi: {t}"[:60], callback_data=f"ad:{i}") for i, t in items], page, "al")
    kb.append([BTN("Aggiungi parola perenne", callback_data="aa"), BTN("Dove cercare", callback_data="aw")])
    kb.append([BTN("Indietro", callback_data="k")])
    return fit(text), InlineKeyboardMarkup(kb)


def view_always_units(ctx, page: int = 0):
    monitor, store = _monitor(ctx), _store(ctx)
    text = (f"<b>Dove cercare con le parole perenni</b>\n\nAdesso: {html.escape(always_where_text(store))}.\n\n"
            "Tocca una fonte per aggiungerla o toglierla. I forum e FerrariChat Ads li leggo già per intero: "
            "lì non serve nessuna ricerca in più.")
    page = max(0, min(page, (len(monitor.units()) - 1) // PER_PAGE))
    units = monitor.units() if store.always_units is None else store.always_units
    kb = _paged([BTN(("\u2705 " if u in units else "") + unit_name(u), callback_data=f"as:{page}:{u}")
                 for u in monitor.units()], page, "aw")
    kb.append([BTN("Indietro", callback_data="al")])
    return text, InlineKeyboardMarkup(kb)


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
    lines += _listing_lines(monitor, rows)
    if not rows:
        lines.append("Ancora nessuno. Arrivano solo quelli pubblicati dopo che hai aggiunto la parola.")
    return fit("\n".join(lines)), InlineKeyboardMarkup([[BTN("Salvati", callback_data="sa"), BTN("Aggiorna", callback_data="r")], BACK])


def view_saved(ctx, user_id: int, page: int = 0):
    """Annunci salvati da questa persona. Ognuna vede solo i suoi."""
    store = _store(ctx)
    total = store.saved_count(user_id)
    page = max(0, min(page, (total - 1) // PER_PAGE)) if total else 0
    _, rows = store.search_notified(limit=(page + 1) * PER_PAGE, user_id=user_id, only_saved=True)
    rows = rows[page * PER_PAGE:]
    lines = [f"<b>Annunci salvati ({total})</b>", "", *_listing_lines(_monitor(ctx), rows, start=page * PER_PAGE + 1)]
    if not rows:
        lines.append("Nessuno. Tocca Salva sotto una notifica, o nella pagina Annunci della dashboard.")
    else:
        lines.append("Tocca un numero per toglierlo dai salvati.")
    numbers = [BTN(f"Togli {i}", callback_data=f"sd:{page}:{r['code']}") for i, r in enumerate(rows, page * PER_PAGE + 1)]
    kb = [numbers[i:i + 3] for i in range(0, len(numbers), 3)]
    nav = [BTN("\u25C0 Precedenti", callback_data=f"sa:{page - 1}")] if page else []
    if (page + 1) * PER_PAGE < total:
        nav.append(BTN("Altri \u25B6", callback_data=f"sa:{page + 1}"))
    return fit("\n".join(lines)), InlineKeyboardMarkup([*kb, *([nav] if nav else []), [BTN("Indietro", callback_data="r")]])


def _listing_lines(monitor, rows: list, start: int = 0) -> list:
    lines = []
    for number, r in enumerate(rows, start):
        price = f"{r['price']:.2f} {r['currency'] or ''}".strip() if r["price"] is not None else "prezzo n.d."
        site = monitor.sources[r["source"]].name if r["source"] in monitor.sources else r["source"]
        title = html.escape(r["title"][:90])
        if str(r["url"]).startswith("https://"):
            title = f'<a href="{html.escape(r["url"], quote=True)}">{title}</a>'
        lines += [f"{number}. {title}" if start else title, f"{price}, {html.escape(site)}, {_clock(r['first_seen'])}", ""]
    return lines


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
