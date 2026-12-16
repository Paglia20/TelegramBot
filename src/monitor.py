import asyncio
import logging
import math
import random
import time
from dataclasses import dataclass, field
from typing import Optional

import config
from matching import Matcher, fingerprint, normalize
from sources import QuotaExceeded, Source
from storage import OUT_OF_PRICE

log = logging.getLogger(__name__)

QUOTA_LIMITS = {"ebay": config.EBAY_DAILY_CALL_LIMIT}
MIN_GAP_BETWEEN_CYCLES = 10
TOUCH_EVERY_SECONDS = 3600
OUTBOX_MAX_AGE_SECONDS = 24 * 3600
OUTBOX_MAX_DELAY_SECONDS = 900
PRUNE_EVERY_SECONDS = 6 * 3600


@dataclass
class SourceHealth:
    failures: int = 0
    next_try: float = 0.0
    alerted: bool = False
    last_error: str = ""
    last_ok: float = 0.0
    last_requests: int = 0
    last_matches: int = 0
    blocked_status: int = 0  # 403 o 429 se il sito ci ha rifiutato, 0 dopo la prima risposta buona


@dataclass
class CycleStats:
    started_at: float = 0.0
    duration: float = 0.0
    fetched: int = 0
    matched: int = 0
    notified: int = 0
    duplicates: int = 0
    requests: int = 0
    skipped_reason: str = ""
    quota_requests: int = 0

    def add_requests(self, n: int, has_quota: bool):
        self.requests += n
        if has_quota:
            self.quota_requests += n


@dataclass
class Budget:
    calls_per_cycle: int
    min_interval: int
    requested: int
    effective: int
    daily_calls: int = field(default=0)


def source_group(src) -> str:
    return getattr(src, "group", None) or "default"


def source_unit(src) -> str:
    """Voce della lista di priorità: tutti i mercati eBay contano come una sola, "ebay"."""
    return getattr(src, "quota_group", None) or source_group(src)


class PriorityTurn:
    """Un gruppo alla volta invia le notifiche. Se più gruppi aspettano, passa quello con priorità più alta."""

    def __init__(self, rank):
        self._rank = rank  # funzione: gruppo -> posizione, 0 = la più importante
        self._busy = False
        self._waiting: list = []

    async def acquire(self, group):
        if not self._busy:
            self._busy = True
            return
        entry = (group, asyncio.get_running_loop().create_future())
        self._waiting.append(entry)
        try:
            await entry[1]
        except asyncio.CancelledError:
            if entry in self._waiting:
                self._waiting.remove(entry)
            else:
                self.release()  # il turno era già arrivato: lo passa al prossimo
            raise

    def release(self):
        if not self._waiting:
            self._busy = False
            return
        entry = min(self._waiting, key=lambda e: self._rank(e[0]))
        self._waiting.remove(entry)
        if entry[1].done():  # attesa annullata
            self.release()
        else:
            entry[1].set_result(None)


def group_settings(group: str):
    """Intervallo fisso (o None per usare il timer del bot) e quota del gruppo."""
    if group in config.GROUP_INTERVALS:
        return config.GROUP_INTERVALS[group], 1.0
    info = config.EBAY_GROUPS.get(group)
    if info:
        return info.get("interval"), float(info.get("quota_share", 1.0))
    return None, 1.0


def jittered(interval: float, fixed: bool) -> float:
    """Intervallo con una piccola variazione casuale, per non interrogare i siti a ritmo di metronomo.

    fixed=True (Subito, Marktplaats...): +/- INTERVAL_JITTER.
    fixed=False (eBay, legato alla quota): solo in più, mai più veloce di quanto la quota permette.
    """
    j = config.INTERVAL_JITTER
    factor = random.uniform(1 - j, 1 + j) if fixed else random.uniform(1, 1 + j)
    return interval * factor + random.uniform(0, config.CYCLE_JITTER_SECONDS)


def group_name(group: str) -> str:
    if group in config.GROUP_NAMES:
        return config.GROUP_NAMES[group]
    info = config.EBAY_GROUPS.get(group)
    return info.get("name", group) if info else group


def window_text(seconds: int) -> str:
    names = {0: "sempre", 7 * 86400: "1 settimana", 30 * 86400: "1 mese", 365 * 86400: "1 anno"}
    if seconds in names:
        return names[seconds]
    return f"{seconds // 86400} giorni" if seconds > 86400 else f"{seconds // 3600} ore"


# La stessa spiegazione in mini app e /menu.
WINDOW_HELP = ("Ti arrivano tutti gli annunci di questo periodo che non hai ancora ricevuto, anche per le parole appena "
               "aggiunte e dopo Clear Database.")
WINDOW_WARNING = ("Nell'uso normale tieni un valore basso, fino a 3 giorni. Con uno alto leggo molte più pagine: il sito può "
                  "bloccarmi e possono arrivarti centinaia di messaggi. Usalo solo per una prova, poi torna basso.")


class Monitor:
    def __init__(self, store, notifier, sources: dict, missing_credentials: bool = False):
        self.store = store
        self.notifier = notifier
        self.sources: dict = sources
        self.missing_credentials = missing_credentials
        self.health = {sid: SourceHealth() for sid in sources}
        self.quota_pause_until: dict = {}
        self.last = CycleStats()
        self.last_by_group: dict = {}
        self._wake = asyncio.Event()
        self._wakes: dict = {None: self._wake}
        self._last_prune = 0.0
        self.started_at = time.time()
        self.next_cycle_by_group: dict = {}
        self._running = 0
        self._stopping = False
        self._turn = PriorityTurn(self._group_rank)
        self.backlog: list = []
        self._extra_next: dict = {}  # fonte -> quando fare la prossima ricerca con le parole perenni
        self._extra_turn: dict = {}  # fonte -> a che punto è il giro
        self.catchup_floor = self._compute_catchup_floor(config.MAX_CATCHUP_HOURS)
        for src in sources.values():  # le fonti lente recuperano più ore, vedi ForumSource
            if getattr(src, "catchup_hours", None):
                src.catchup_floor = self._compute_catchup_floor(src.catchup_hours)
        self._deep: dict = {}  # "fonte|parola" -> a che punto è la lettura delle pagine vecchie
        self._linked = None  # parole ed esclusioni dell'ultimo link_words
        self._last_send = 0.0
        if store.last_active and time.time() - store.last_active > 3600:
            store.window_done = []  # spento a lungo: può mancare qualcosa anche oltre la prima pagina
        self._apply_windows()

    def _floor_for(self, source_id: str) -> float:
        own = getattr(self.sources.get(source_id), "catchup_floor", None)
        return self.catchup_floor if own is None else own

    def _compute_catchup_floor(self, hours: float) -> float:
        """Annunci pubblicati prima di questo momento non vengono notificati.

        Se il bot era spento da poco, si riparte da dove si era rimasti (con 15 minuti di margine).
        Se era spento da molto, si recuperano solo le ultime `hours` ore.
        """
        now = time.time()
        floor = now - hours * 3600
        last = self.store.last_active
        if last:
            floor = max(floor, last - config.NEW_KEYWORD_LOOKBACK_MINUTES * 60)
            if now - last > 3600 and hours == config.MAX_CATCHUP_HOURS:
                log.info("Il bot era spento da %d minuti: notifico solo gli annunci dopo le %s",
                         (now - last) // 60, time.strftime("%d/%m %H:%M", time.localtime(floor)))
        return min(floor, now)

    # --- finestra di recupero scelta dall'utente ---

    def window(self, source_id: str) -> Optional[int]:
        """Secondi da recuperare su questa fonte, 0 = senza limite, None = comportamento predefinito."""
        return self.store.windows.get(self.unit_of(source_id))

    def default_window(self, unit: str) -> int:
        hours = max((getattr(self.sources[sid], "catchup_hours", 0) for sid in self.unit_members(unit)), default=0)
        return (hours or config.MAX_CATCHUP_HOURS) * 3600

    def high_windows(self) -> list:
        """Fonti accese con una finestra lunga: va bene per una prova, non per l'uso di tutti i giorni."""
        return [u for u, s in self.store.windows.items()
                if u in self.enabled_units() and (s == 0 or s > config.WINDOW_SAFE_SECONDS)]

    def _apply_windows(self):
        for src in self.sources.values():
            if hasattr(src, "window"):
                src.window = self.window(src.id)

    def set_window(self, unit: str, seconds: Optional[int]):
        self.store.set_window(unit, seconds)
        self._apply_windows()
        ids = set(self.unit_members(unit))
        self._deep = {k: v for k, v in self._deep.items() if k.split("|")[0] not in ids}
        self.store.window_done = [k for k in self.store.window_done if k.split("|")[0] not in ids]
        now = time.time()  # accorciando la finestra si fermano anche gli annunci vecchi già in attesa
        self.backlog = [e for e in self.backlog if e[0] != "new" or e[1].source not in ids or not e[1].created_at
                        or e[1].created_at.timestamp() >= self._oldest_allowed(e[1], e[2], now)]
        for group in {source_group(self.sources[sid]) for sid in ids}:
            self.trigger(group)

    def _default_oldest(self, item, word) -> float:
        lookback = config.NEW_KEYWORD_LOOKBACK_MINUTES * 60
        return max(max(word.created_at, word.since) - lookback, self._floor_for(item.source))

    def _oldest_allowed(self, item, word, now: float) -> float:
        """Gli annunci usciti prima di questo momento non vengono notificati."""
        window = self.window(item.source)
        if window is None:
            return self._default_oldest(item, word)
        return now - window if window else 0.0

    def _is_old(self, entry) -> bool:
        """Annuncio che arriva solo grazie alla finestra scelta: può aspettare il suo turno."""
        kind, item, word, _ = entry
        return kind == "new" and item.created_at is not None and self.window(item.source) is not None \
            and item.created_at.timestamp() < self._default_oldest(item, word)

    def window_limits(self, unit: str) -> str:
        """Fin dove si può tornare indietro su questa fonte, in una frase. Vuota se non c'è niente da dire."""
        src = next((s for s in self.sources.values() if source_unit(s) == unit), None)
        if not getattr(src, "by_keyword", False):
            return "Qui leggo solo quello che il sito mostra nella pagina o nel feed delle novità, quindi non vado più indietro di così."
        if not src.dated:
            return "Questo sito non dice quando è uscito un annuncio: gli annunci vecchi arrivano solo con \"sempre\"."
        if not src.paged:
            return "Di questo sito leggo solo la prima pagina, quindi non vado più indietro di così."
        return "Questo sito dice solo il giorno, non l'ora: sotto le 24 ore non recupero niente di vecchio." if src.day_dates else ""

    def _deep_todo(self, src, keywords: list) -> list:
        """Le parole di cui recuperare ancora qualcosa su questa fonte."""
        window = self.window(src.id)
        if window is None or not getattr(src, "paged", False):
            return []
        if window and (not src.dated or (src.day_dates and window < 86400)):
            return []
        done = set(self.store.window_done)
        return [k.term for k in self.keywords_for(src, keywords) if f"{src.id}|{k.term}" not in done]

    def _deep_next(self, src, keywords: list) -> Optional[str]:
        """La prossima parola da leggere: a turno, così una parola con tanti annunci non fa aspettare le altre."""
        if self.health[src.id].failures:
            return None
        states = {term: self._deep.get(f"{src.id}|{term}") for term in self._deep_todo(src, keywords)}
        open_terms = [t for t, state in states.items() if not (state and state["end"])]
        return min(open_terms, key=lambda t: states[t]["page"] + states[t]["errors"] if states[t] else 0, default=None)

    def _deep_finish(self, src, keywords: list):
        """Segna come fatto solo a coda vuota: se il bot si spegne prima, al riavvio si ricomincia."""
        keys = [f"{src.id}|{term}" for term in self._deep_todo(src, keywords)]
        if not keys or any(not self._deep.get(k, {}).get("end") for k in keys) \
                or any(e[1].source == src.id and self._is_old(e) for e in self.backlog):
            return
        for key in keys:
            self._deep.pop(key)
        current = {f"{s.id}|{k.term}" for s in self.sources.values() for k in keywords}
        self.store.window_done = [k for k in self.store.window_done if k in current] + keys
        log.info("%s: recupero completato", src.name)

    def window_progress(self, unit: str) -> str:
        """A che punto è il recupero di una fonte, vuota se non c'è niente in corso."""
        keywords, waiting, words = self.store.keywords(), 0, {}
        for entry in self.backlog:
            waiting += self.unit_of(entry[1].source) == unit and self._is_old(entry)
        for src in self.active_sources():
            if source_unit(src) == unit:
                for term in self._deep_todo(src, keywords):
                    if not self._deep.get(f"{src.id}|{term}", {}).get("end"):
                        words[term] = True
        parts = ([f"{waiting} {'annuncio' if waiting == 1 else 'annunci'} da inviare"] if waiting else []) \
            + ([f"da leggere ancora {', '.join(words)}"] if words else [])
        return f"Recupero in corso: {'; '.join(parts)}." if parts else ""

    async def _fetch_deep(self, src, keywords: list, stats: CycleStats) -> list:
        """Legge una pagina vecchia per volta, dalla più recente, finché arriva al limite della finestra."""
        term = self._deep_next(src, keywords)
        if term is None or self._halted() or self.is_paused_by_quota(src) \
                or sum(map(self._is_old, self.backlog)) >= config.WINDOW_MAX_WAITING:
            return []
        state = self._deep.setdefault(f"{src.id}|{term}", {"page": 1, "errors": 0, "seen": set(), "end": False})
        has_quota = bool(getattr(src, "quota_group", None))
        stats.add_requests(1, has_quota)
        try:
            found, more = await asyncio.wait_for(src.page(term, state["page"]), timeout=config.HTTP_TIMEOUT_SECONDS * 4)
        except QuotaExceeded as exc:
            await self._on_quota(src, exc)
            return []
        except Exception as exc:
            state["errors"] += 1
            state["end"] = state["errors"] >= 3
            log.warning("%s: pagina vecchia %d di %r non letta: %s", src.name, state["page"], term, exc)
            return []
        window, keys = self.window(src.id), {x.item_key for x in found}
        limit = config.EBAY_WINDOW_MAX_PAGES if has_quota else config.WINDOW_MAX_PAGES
        too_old = bool(window) and bool(found) and all(
            x.created_at and x.created_at.timestamp() < time.time() - window for x in found)
        log.info("%s: recupero %r, pagina %d, %d annunci", src.name, term, state["page"], len(found))
        state["end"] = not more or too_old or keys <= state["seen"] or state["page"] >= limit
        state["seen"] |= keys
        state["page"] += 1
        return found

    async def _send_waiting(self):
        """Tra un controllo e l'altro invia gli annunci vecchi in attesa, pochi per volta."""
        if not self.backlog or self._halted() or time.time() - self._last_send < 30:
            return
        keywords = self.store.keywords()
        await self._turn.acquire(None)
        try:
            await self._process([], keywords, CycleStats(started_at=time.time()))
        finally:
            self._turn.release()

    def clear_history(self) -> int:
        """Clear Database: dimentica gli annunci visti. Quelli recenti arrivano di nuovo, come dopo un lungo stop.

        Senza spostare l'inizio, un bot acceso da settimane rimanderebbe tutto ciò che è ancora online.
        """
        removed = self.store.clear_history()
        if removed:
            now = time.time()
            self.catchup_floor = now - config.MAX_CATCHUP_HOURS * 3600
            for src in self.sources.values():
                if getattr(src, "catchup_hours", None):
                    src.catchup_floor = now - src.catchup_hours * 3600
            self._deep.clear()
            self.store.window_done = []
            log.info("Clear Database: tolti %d annunci dallo storico", removed)
        return removed

    @property
    def in_cycle(self) -> bool:
        return self._running > 0

    @property
    def next_cycle_at(self) -> float:
        pending = [t for t in self.next_cycle_by_group.values() if t]
        return min(pending) if pending else 0.0

    def groups(self) -> list:
        """I gruppi, in ordine di priorità."""
        ranks = self._ranks()
        ordered = sorted(self.sources.values(), key=lambda s: ranks[source_unit(s)])
        return list(dict.fromkeys(source_group(s) for s in ordered))

    def units(self) -> list:
        """Le fonti in ordine di priorità: quello scelto dall'utente, altrimenti quello di config.py."""
        place = {u: i for i, u in enumerate(config.SOURCE_PRIORITY)}
        default = sorted(dict.fromkeys(source_unit(s) for s in self.sources.values()),
                         key=lambda u: place.get(u, len(place)))
        order = [u for u in self.store.source_order if u in default]
        for i, unit in enumerate(default):
            if unit not in order:  # fonte aggiunta dopo: subito dietro a quella che la precede in config.py
                order.insert(order.index(default[i - 1]) + 1 if i else 0, unit)
        return order

    def unit_members(self, unit: str) -> list:
        return [s.id for s in self.sources.values() if source_unit(s) == unit]

    def unit_of(self, source_id: str) -> str:
        src = self.sources.get(source_id)
        return source_unit(src) if src else source_id

    def keywords_for(self, src, keywords: Optional[list] = None) -> list:
        """Le parole da cercare su questa fonte: quelle per tutte le fonti più quelle legate a lei."""
        unit = source_unit(src)
        return [k for k in (self.store.keywords() if keywords is None else keywords) if k.covers(unit)]

    def extra_terms(self, src, keywords: Optional[list] = None) -> list:
        """Le ricerche in più di una fonte: ogni sua parola chiave combinata con ogni parola perenne."""
        units = self.store.always_units
        if not getattr(src, "by_keyword", False) or (units is not None and source_unit(src) not in units):
            return []
        always = [(word, normalize(word)) for _, word in self.store.always()]
        return list(dict.fromkeys(f"{k.term} {word}" for word, norm in always for k in self.keywords_for(src, keywords)
                                  if f" {norm} " not in f" {k.norm} "))

    def extra_text(self) -> str:
        """Quanto costano le parole perenni adesso, in una frase per mini app, /menu e dashboard."""
        keywords = self.store.keywords()
        counts = {source_unit(src): len(self.extra_terms(src, keywords)) for src in self.active_sources()}
        ebay, sites = counts.pop("ebay", 0), max(counts.values(), default=0)
        if not ebay and not sites:
            return "Adesso non c'è nessuna ricerca in più."

        def tour(n, every):
            minutes = n * every // 60
            total = f"{minutes} minuti" if minutes < 120 else f"circa {round(minutes / 60)} ore"
            return f"{n} {'ricerca' if n == 1 else 'ricerche'} in più, una ogni {every // 60} minuti: giro completo in {total}"
        parts = [tour(sites, config.ALWAYS_SEARCH_SECONDS)] if sites else []
        if ebay:
            parts.append("su eBay " + tour(ebay, config.EBAY_ALWAYS_SEARCH_SECONDS))
        text = "; ".join(parts) + "."
        return text[0].upper() + text[1:]

    @staticmethod
    def _extra_every(src) -> int:
        if getattr(src, "quota_group", None):
            return config.EBAY_ALWAYS_SEARCH_SECONDS
        return max(config.ALWAYS_SEARCH_SECONDS, 2 * config.GROUP_INTERVALS.get(source_group(src), 0))

    async def _fetch_extra(self, src, keywords: list, stats: CycleStats) -> list:
        """Al massimo una ricerca in più per volta, a turno. Se fallisce si passa oltre: il giro normale non ne risente."""
        terms = self.extra_terms(src, keywords)
        if getattr(src, "by_keyword", False):
            src.extra_terms = terms
        now = time.time()
        # La prima parte in un momento a caso, così le fonti non cercano tutte insieme.
        due = self._extra_next.setdefault(src.id, now + random.uniform(0, self._extra_every(src)))
        if not terms or now < due or self._halted() or self.is_paused_by_quota(src, now) or self.health[src.id].failures:
            return []
        self._extra_next[src.id] = now + self._extra_every(src)
        turn = self._extra_turn.get(src.id, 0)
        self._extra_turn[src.id] = turn + 1
        term = terms[turn % len(terms)]
        stats.add_requests(1, bool(getattr(src, "quota_group", None)))
        try:
            found = await asyncio.wait_for(src.search_extra(term), timeout=config.HTTP_TIMEOUT_SECONDS * 4)
        except QuotaExceeded as exc:
            await self._on_quota(src, exc)
            return []
        except Exception as exc:
            log.warning("%s: ricerca in più %r fallita: %s", src.name, term, exc)
            return []
        log.info("%s: ricerca in più %r, %d annunci letti", src.name, term, len(found))
        # Senza data non si può dire se è nuovo, e una ricerca diversa fa emergere soprattutto annunci vecchi.
        return [x for x in found if x.created_at]

    def enabled_units(self) -> list:
        disabled = self.store.disabled_sources()
        return [u for u in self.units() if any(sid not in disabled for sid in self.unit_members(u))]

    def move_unit(self, unit: str, how: str) -> bool:
        """Sposta una fonte accesa: up, down, top, bottom. Le fonti spente non contano come posto."""
        active = self.enabled_units()
        if unit not in active:
            return False
        i = active.index(unit)
        j = {"up": i - 1, "down": i + 1, "top": 0, "bottom": len(active) - 1}.get(how, i)
        if j == i or not 0 <= j < len(active):
            return False
        order = self.units()
        order.remove(unit)
        order.insert(order.index(active[j]) + (j > i), unit)
        self.store.source_order = order
        return True

    def set_priority(self, order) -> bool:
        """Nuovo ordine completo delle fonti accese. Le spente restano al loro posto."""
        active = self.enabled_units()
        if not isinstance(order, list) or not all(isinstance(u, str) for u in order) or sorted(order) != sorted(active):
            return False
        wanted = iter(order)
        self.store.source_order = [next(wanted) if u in active else u for u in self.units()]
        return True

    def reset_priority(self):
        self.store.source_order = []

    def _ranks(self) -> dict:
        return {unit: i for i, unit in enumerate(self.units())}

    def _group_rank(self, group) -> int:
        groups = self.groups()
        return groups.index(group) if group in groups else len(groups)

    def _by_priority(self, entries: list, source_of) -> list:
        """Ordina per priorità della fonte. A pari priorità resta l'ordine di prima."""
        ranks = self._ranks()

        def rank(entry):
            src = self.sources.get(source_of(entry))
            return ranks[source_unit(src)] if src else len(ranks)
        return sorted(entries, key=rank)

    def catalog(self) -> list:
        """Tutte le fonti conosciute, accese e spente, nell'ordine in cui sono state registrate."""
        return [
            {"id": s.id, "name": s.name, "country": getattr(s, "country", ""), "group": source_group(s),
             "quota_group": getattr(s, "quota_group", None)}
            for s in self.sources.values()
        ]

    def trigger(self, group: Optional[str] = None):
        """Fa partire subito il prossimo controllo: di un solo gruppo, oppure di tutti."""
        if group is not None:
            self._wakes.setdefault(group, asyncio.Event()).set()
            self.next_cycle_by_group.pop(group, None)
            return
        for event in self._wakes.values():
            event.set()
        self.next_cycle_by_group.clear()

    def request_stop(self):
        self._stopping = True
        self.trigger()

    def _halted(self) -> bool:
        return self._stopping or self.store.paused

    def is_paused_by_quota(self, src, now: Optional[float] = None) -> bool:
        key = getattr(src, "quota_group", None) or src.id
        return self.quota_pause_until.get(key, 0) > (now or time.time())

    def pause_until(self, src) -> float:
        return self.quota_pause_until.get(getattr(src, "quota_group", None) or src.id, 0)

    def source_state(self, sid: str, now: Optional[float] = None) -> str:
        """disabled, blocked (403/429), quota, idle (accesa ma nessuna parola la usa), waiting, error oppure ok."""
        h = self.health[sid]
        if not self.store.is_enabled(sid):
            return "disabled"
        if h.blocked_status:
            return "blocked"
        if self.is_paused_by_quota(self.sources[sid], now):
            return "quota"
        keywords = self.store.keywords()
        if keywords and not self.keywords_for(self.sources[sid], keywords):
            return "idle"
        if h.failures:
            return "error"
        return "ok" if h.last_ok else "waiting"

    def fastest_interval(self, group: str) -> int:
        """La frequenza più alta ammessa: dal ritmo in config.py per i siti, dalla quota per eBay."""
        return max(group_settings(group)[0] or 0, self.group_budget(group).min_interval, config.MIN_INTERVAL_SECONDS)

    def set_group_interval(self, group: str, seconds: int):
        lowest = group_settings(group)[0] or config.MIN_INTERVAL_SECONDS
        self.store.set_group_interval(group, max(lowest, min(config.MAX_INTERVAL_SECONDS, seconds)))
        self.trigger(group)

    def set_group_enabled(self, group: str, enabled: bool):
        """Accende o spegne un gruppo. Riaccendendolo tornano solo le fonti che erano accese prima."""
        ids = [s.id for s in self.sources.values() if source_group(s) == group]
        on = [sid for sid in ids if self.store.is_enabled(sid)]
        if enabled:
            wanted = set(self.store.group_memory(group)) & set(ids) or set(ids)
            for sid in ids:
                if sid in wanted and sid not in on:
                    self.store.toggle_market(sid)
            self.trigger(group)
        elif on:
            self.store.remember_group(group, on)
            for sid in on:
                self.store.toggle_market(sid)

    def active_sources(self, group: Optional[str] = None) -> list:
        disabled = self.store.disabled_sources()
        return [s for s in self.sources.values()
                if s.id not in disabled and (group is None or source_group(s) == group)]

    def _make_budget(self, sources: list, requested: int, share: float) -> Budget:
        keywords = self.store.keywords()
        per_group: dict = {}
        extra: dict = {}  # chiamate al giorno per le ricerche con le parole perenni
        total = 0
        for src in sources:
            wanted = self.keywords_for(src, keywords)
            n = src.requests_per_cycle(wanted) if wanted else 0
            total += n
            if getattr(src, "quota_group", None):
                per_group[src.quota_group] = per_group.get(src.quota_group, 0) + n
                if self.extra_terms(src, keywords):
                    extra[src.quota_group] = extra.get(src.quota_group, 0) + 86400 // self._extra_every(src)
        min_interval = 0
        for quota, calls in per_group.items():
            limit = QUOTA_LIMITS.get(quota)
            if limit and calls:
                full = limit * config.EBAY_BUDGET_SAFETY * share
                usable = max(full / 2, full - extra.get(quota, 0))
                min_interval = max(min_interval, math.ceil(calls * 86400 / usable))
        effective = max(requested, min_interval, config.MIN_INTERVAL_SECONDS)
        return Budget(total, min_interval, requested, effective, total * 86400 // max(effective, 1) + sum(extra.values()))

    def budget(self) -> Budget:
        """Riepilogo delle fonti con quota (eBay), come se fossero un gruppo unico."""
        quota_sources = [s for s in self.active_sources() if getattr(s, "quota_group", None)]
        return self._make_budget(quota_sources, self.store.interval, 1.0)

    def group_budget(self, group: str) -> Budget:
        fixed, share = group_settings(group)
        requested = self.store.group_interval(group) or fixed or self.store.interval
        if fixed:
            requested = max(requested, fixed)  # il ritmo in config.py è il più veloce ammesso per quel sito
        return self._make_budget(self.active_sources(group), requested, share)

    async def run_forever(self):
        log.info("Monitor avviato: gruppi %s", ", ".join(self.groups()) or "nessuno")
        tasks = [asyncio.create_task(self._group_loop(g), name=f"gruppo-{g}") for g in self.groups()]
        if not tasks:
            tasks = [asyncio.create_task(self._group_loop(None), name="gruppo-vuoto")]
        try:
            await asyncio.gather(*tasks)
        finally:
            for t in tasks:
                t.cancel()
        log.info("Monitor fermato")

    async def _group_loop(self, group: Optional[str]):
        wake = self._wakes.setdefault(group, asyncio.Event())
        last_start = 0.0
        while not self._stopping:
            gap = last_start + MIN_GAP_BETWEEN_CYCLES - time.monotonic()
            if gap > 0:
                await asyncio.sleep(gap)
            last_start = time.monotonic()
            self.next_cycle_by_group[group] = 0.0
            if self._stopping:
                break
            try:
                await self.run_cycle(group)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Errore inatteso nel ciclo del gruppo %s", group)
            elapsed = time.monotonic() - last_start
            interval = self.group_budget(group).effective if group else self.budget().effective
            wait = max(1.0, jittered(interval, fixed=group in config.GROUP_INTERVALS) - elapsed)
            self.next_cycle_by_group[group] = time.time() + wait
            until = time.monotonic() + wait
            while (left := until - time.monotonic()) > 0:
                try:
                    await asyncio.wait_for(wake.wait(), timeout=min(left, 30) if self.backlog else left)
                    break
                except asyncio.TimeoutError:
                    try:
                        await self._send_waiting()
                    except Exception:
                        log.exception("Errore inatteso inviando gli annunci in attesa")
            wake.clear()

    async def run_cycle(self, group: Optional[str] = None) -> CycleStats:
        stats = CycleStats(started_at=time.time())
        self.last = stats
        self.last_by_group[group] = stats
        t0 = time.monotonic()
        self._running += 1
        try:
            await self._cycle(stats, group)
        finally:
            self._running -= 1
            stats.duration = time.monotonic() - t0
            if group and not stats.skipped_reason:
                log.info("Gruppo %s: ciclo in %.1f s", group, stats.duration)
        return stats

    async def _cycle(self, stats: CycleStats, group: Optional[str] = None):
        if self._stopping:
            stats.skipped_reason = "spegnimento in corso"
            return
        if self.store.paused:
            stats.skipped_reason = "in pausa"
            return
        if self.missing_credentials and not self.sources:
            stats.skipped_reason = "credenziali eBay mancanti nel file .env"
            return
        keywords = self.store.keywords()
        if not keywords:
            stats.skipped_reason = "nessuna parola da monitorare"
            return
        now = time.time()
        ready, words = [], {}
        for src in self.active_sources(group):
            words[src.id] = self.keywords_for(src, keywords)
            if not words[src.id]:
                # Alcune fonti ricordano cosa c'era per ogni parola: un ricordo vecchio farebbe sembrare tutto nuovo.
                forget = getattr(src, "_forget", None)
                if forget:
                    forget([])
                continue
            if self.is_paused_by_quota(src, now):
                continue
            if self.health[src.id].next_try > now:
                continue
            ready.append(src)
        if words and not any(words.values()):
            stats.skipped_reason = "nessuna parola per questa fonte"
            return
        if not ready:
            stats.skipped_reason = "nessuna fonte disponibile in questo momento"
            return

        results = await asyncio.gather(*(self._fetch(src, words[src.id], stats) for src in ready))
        results += await asyncio.gather(*(self._fetch_extra(src, keywords, stats) for src in ready))
        for src in ready:
            self._deep_finish(src, keywords)
        deep = [src for src in ready if self._deep_next(src, keywords)][: config.WINDOW_SOURCES_PER_CYCLE]
        # Prima le pagine vecchie: dove il sito dà solo il giorno, la data giusta è la loro.
        results = await asyncio.gather(*(self._fetch_deep(src, keywords, stats) for src in deep)) + results
        listings = [item for batch in results for item in batch]
        stats.fetched = len(listings)
        self.store.add_api_calls(stats.quota_requests)
        if self._halted():
            stats.skipped_reason = "messo in pausa durante il controllo: nessuna notifica inviata"
            log.info("Pausa arrivata durante il controllo: %d annunci letti non notificati", stats.fetched)
            return

        await self._turn.acquire(group)
        try:
            matches = await self._process(listings, keywords, stats)
        finally:
            self._turn.release()
        for src in ready:
            health = self.health[src.id]
            if health.failures == 0 and health.last_ok >= stats.started_at:
                health.last_matches = matches.get(src.id, 0)

        self.store.mark_active()
        if now - self._last_prune > PRUNE_EVERY_SECONDS:
            windows = self.store.windows.values()
            # Con una finestra lunga serve una memoria più lunga, altrimenti gli stessi annunci tornerebbero.
            removed = 0 if 0 in windows else self.store.prune_seen(
                config.SEEN_RETENTION_DAYS + max(windows, default=0) // 86400)
            self._last_prune = now
            if removed:
                log.info("Storico: rimossi %d annunci vecchi", removed)
        log.info(
            "Ciclo: %d fonti, %d annunci letti, %d riscontri, %d notificati, %d doppioni, %d chiamate",
            len(ready), stats.fetched, stats.matched, stats.notified, stats.duplicates, stats.requests,
        )

    async def _fetch(self, src: Source, keywords: list, stats: CycleStats) -> list:
        health = self.health[src.id]
        timeout = getattr(src, "timeout", None) or config.HTTP_TIMEOUT_SECONDS * (config.EBAY_MAX_PAGES + 2)
        has_quota = bool(getattr(src, "quota_group", None))
        try:
            result = await asyncio.wait_for(src.fetch(keywords), timeout=timeout)
        except QuotaExceeded as exc:
            stats.add_requests(src.requests_per_cycle(keywords), has_quota)
            await self._on_quota(src, exc)
            return []
        except Exception as exc:
            stats.add_requests(src.requests_per_cycle(keywords), has_quota)
            await self._on_failure(src, exc)
            return []
        stats.add_requests(result.requests, has_quota)
        if health.alerted:
            await self.notifier.alert(f"{src.name} di nuovo raggiungibile.")
        self.health[src.id] = SourceHealth(last_ok=time.time(), last_requests=result.requests)
        return result.listings

    async def _on_failure(self, src: Source, exc: Exception):
        health = self.health[src.id]
        health.failures += 1
        health.blocked_status = 0
        health.last_error = f"{type(exc).__name__}: {exc}"[:300]
        base = self.group_budget(source_group(src)).effective
        backoff = min(base * 2 ** (health.failures - 1), config.MAX_BACKOFF_SECONDS)
        health.next_try = time.time() + backoff
        log.warning("%s fallito (%d di fila), riprovo tra %d s: %s", src.name, health.failures, backoff, health.last_error)
        if health.failures >= config.FAILURES_BEFORE_ALERT and not health.alerted:
            health.alerted = True
            await self.notifier.alert(f"{src.name} non risponde da {health.failures} tentativi.\n{health.last_error}")

    async def _on_quota(self, src: Source, exc: QuotaExceeded):
        pause = exc.retry_after if exc.retry_after > 0 else 3600
        group = getattr(src, "quota_group", None) or src.id
        already = self.quota_pause_until.get(group, 0) > time.time()
        self.quota_pause_until[group] = time.time() + pause
        if not getattr(src, "quota_group", None):
            self.health[src.id].blocked_status = exc.status
        log.warning("%s: limite raggiunto o accesso bloccato, pausa di %d s (%s)", group, pause, exc)
        if not already:
            if getattr(src, "quota_group", None):
                text = f"Limite giornaliero di chiamate {group} raggiunto. Riprendo tra circa {int(pause // 60)} minuti."
            else:
                text = (f"{src.name} ha rifiutato le richieste ({exc}). Mi fermo su questa fonte per circa "
                        f"{int(pause // 60)} minuti, senza insistere.")
            await self.notifier.alert(text)

    async def _flush_outbox(self, stats: CycleStats):
        """Ritenta le notifiche fallite nei cicli precedenti (anche prima di un riavvio)."""
        due = self.store.outbox_due()
        if not due:
            return
        now = time.time()
        matcher = self._current_matcher()
        for row in self._by_priority(due, lambda r: r["listing"].source):
            if self._halted():
                return
            item = row["listing"]
            if now - row["created_at"] > OUTBOX_MAX_AGE_SECONDS:
                log.warning("Notifica abbandonata dopo 24 ore di tentativi: %s", item.title)
                self.store.outbox_remove(item.item_key)
                continue
            kw = matcher.match_item(item)
            if kw is None:
                self.store.outbox_remove(item.item_key)
                continue
            old_price = row["old_price"] if row["kind"] == "drop" else None
            if await self.notifier.send_listing(item, ", ".join(matcher.words_for(item)), old_price=old_price):
                self.store.outbox_remove(item.item_key)
                stats.notified += 1
                log.info("Notifica in coda inviata al tentativo %d: %s", row["attempts"] + 1, item.title)
            else:
                delay = min(30 * 2 ** row["attempts"], OUTBOX_MAX_DELAY_SECONDS)
                self.store.outbox_retry_later(item.item_key, delay)

    def link_words(self):
        """Se parole o esclusioni sono cambiate, associa gli annunci già visti anche alle parole nuove. Non avvisa."""
        state = (self.store.keywords(), self.store.excludes())
        if state == self._linked:
            return
        self._linked, matcher = state, self._current_matcher()
        for item in self.store.seen_listings():
            self.store.add_words(item.item_key, matcher.words_for(item, sale=False))

    async def _process(self, listings: list, keywords: list, stats: CycleStats):
        self.link_words()
        await self._flush_outbox(stats)
        matcher = self._matcher(keywords)
        found: dict = {}

        def any_price(item):
            """La parola trovata senza guardare il prezzo. Lo stesso titolo torna spesso: si calcola una volta."""
            key = (self.unit_of(item.source), item.title, item.text, item.context)
            if key not in found:
                found[key] = matcher.match_item(item, any_price=True)
            return found[key]

        matches_by_source: dict = {}
        for item in listings:
            if any_price(item) is not None:
                matches_by_source[item.source] = matches_by_source.get(item.source, 0) + 1
        best: dict = {}
        for item in listings:
            current = best.get(item.item_key)
            if current is None or (item.source == item.origin and current.source != current.origin):
                best[item.item_key] = item
        ordered = sorted(best.values(), key=lambda x: x.created_at.timestamp() if x.created_at else float("inf"))

        now = time.time()
        self._last_send = now
        window_start = now - config.CROSS_MARKET_WINDOW_DAYS * 86400
        backlog = []
        for kind, item, _, extra in self.backlog:
            kw = matcher.match_item(item)
            if kw is None or (kind == "new" and self.store.get_seen(item.item_key) is not None):
                continue
            backlog.append((kind, item, kw, extra))
        queued = {entry[1].item_key for entry in backlog}
        cycle_fps: set = {entry[3] for entry in backlog if entry[0] == "new"}
        outbox = []

        for item in ordered:
            found_kw = any_price(item)
            if found_kw is None:
                continue
            stats.matched += 1
            kw = matcher.match_item(item)  # None se il prezzo è fuori dai limiti della parola
            if item.item_key in queued:
                continue
            row = self.store.get_seen(item.item_key)
            if row is not None:
                self.store.add_words(item.item_key, matcher.words_for(item))
                if kw is not None and self._is_price_drop(row, item):
                    outbox.append(("drop", item, kw, row))
                elif now - row["last_seen"] > TOUCH_EVERY_SECONDS:
                    self.store.touch_seen(row, item)
                continue
            w = kw or found_kw
            if (not config.NOTIFY_OLD_LISTINGS and item.created_at
                    and item.created_at.timestamp() < self._oldest_allowed(item, w, now)):
                continue
            fp = fingerprint(item.seller, item.title)
            if kw is None:
                # Ricordato in silenzio: se il prezzo scende dentro i limiti, si avvisa allora.
                self.store.insert_seen(item, fp, w.term, dup_of=OUT_OF_PRICE)
                continue
            if config.CROSS_MARKET_DEDUP and item.seller:
                if fp in cycle_fps:
                    stats.duplicates += 1
                    continue
                original = self.store.find_fingerprint(fp, window_start)
                if original:
                    self.store.insert_seen(item, fp, kw.term, dup_of=original, words=matcher.words_for(item))
                    stats.duplicates += 1
                    log.info("Doppione di %s ignorato: %s (%s)", original, item.title, item.source_name)
                    continue
            cycle_fps.add(fp)
            outbox.append(("new", item, kw, fp))

        outbox = self._by_priority(backlog + outbox, lambda entry: entry[1].source)
        limit = config.MAX_NOTIFICATIONS_PER_CYCLE
        if limit:
            self.backlog = outbox[limit:][: config.MAX_BACKLOG]
            outbox = outbox[:limit]
        else:
            # I vecchi partono dal più recente, come nella ricerca del sito.
            old = self._by_priority(sorted((entry for entry in outbox if self._is_old(entry)),
                                           key=lambda entry: entry[1].created_at.timestamp(), reverse=True),
                                    lambda entry: entry[1].source)
            waiting = old[config.WINDOW_SEND_PER_CYCLE:][: config.MAX_BACKLOG]
            fresh = [entry for entry in outbox if not self._is_old(entry)]
            outbox, self.backlog = fresh + old[: config.WINDOW_SEND_PER_CYCLE], waiting
            if waiting:
                log.info("Recupero: %d annunci vecchi in attesa, ne invio %d per volta",
                         len(waiting), config.WINDOW_SEND_PER_CYCLE)
        if limit and self.backlog:
            log.warning("%d annunci in attesa: ne invio %d ora, gli altri %d al prossimo ciclo. "
                        "Se succede spesso, una parola è troppo generica.",
                        len(outbox) + len(self.backlog), len(outbox), len(self.backlog))

        dropped = 0
        for position, (kind, item, kw, extra) in enumerate(outbox):
            if self._halted():
                self.backlog = (outbox[position:] + self.backlog)[: config.MAX_BACKLOG]
                log.info("Pausa: %d notifiche non inviate, partiranno quando riprende il monitoraggio",
                         len(outbox) - position)
                break
            current = self._current_matcher()
            kw = current.match_item(item)
            if kw is None:
                dropped += 1
                continue
            words = current.words_for(item)
            if kind == "new":
                sent = await self.notifier.send_listing(item, ", ".join(words))
                self.store.insert_seen(item, extra, kw.term, words=words)
                if not sent:
                    self.store.outbox_add("new", item, kw.term)
                    log.warning("Notifica non inviata, messa in coda: %s", item.title)
            else:
                sent = await self.notifier.send_listing(item, ", ".join(words), old_price=extra["price"])
                self.store.touch_seen(extra, item, new_price=item.price)
                if extra["dup_of"]:
                    self.store.now_notified(item.item_key, kw.term)
                self.store.add_words(item.item_key, words)
                if not sent:
                    self.store.outbox_add("drop", item, kw.term, old_price=extra["price"])
            if sent:
                stats.notified += 1
        if dropped:
            log.info("%d annunci in attesa scartati: parole o esclusioni cambiate durante l'invio", dropped)
        return matches_by_source

    def _current_matcher(self) -> Matcher:
        return self._matcher(self.store.keywords())

    def _matcher(self, keywords: list) -> Matcher:
        return Matcher(keywords, [term for _, term in self.store.excludes()], self.unit_of,
                       config.SALE_WORDS, config.SALE_UNITS)

    @staticmethod
    def _is_price_drop(row, item) -> bool:
        if config.ON_LISTING_CHANGE != "price_drop":
            return False
        if item.is_auction or item.price is None or row["price"] is None or row["dup_of"] not in (None, OUT_OF_PRICE):
            return False
        if item.source != row["source"] or item.currency != row["currency"]:
            return False
        return item.price < row["price"] - 0.009
