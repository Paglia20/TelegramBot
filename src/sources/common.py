"""Pezzi comuni alle fonti che cercano una parola alla volta (Marktplaats, OLX, Kleinanzeigen...).

Ogni fonte deve solo dire come si fa una ricerca (_search) e come si legge un annuncio.
Qui stanno le cose uguali per tutte: client HTTP, ricerche in parallelo con un limite,
gestione dei blocchi (403/429) e degli errori, orologio per i siti senza data.
"""

import asyncio
import json
import logging
import random
import re
import time
from datetime import datetime, timezone
from typing import Optional

import httpx

import config
from models import FetchResult
from sources.base import QuotaExceeded, Source, SourceError

log = logging.getLogger(__name__)


def make_client(accept: str = "application/json", language: str = "en", parallel: int = 2) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(config.HTTP_TIMEOUT_SECONDS),
        limits=httpx.Limits(max_connections=parallel, max_keepalive_connections=parallel),
        headers={"User-Agent": config.MONITOR_USER_AGENT, "Accept": accept, "Accept-Language": language},
        follow_redirects=True,
    )


class FirstSeenClock:
    """Per i siti che non danno una data precisa (Marktplaats scrive solo "Vandaag").

    La prima lettura di una ricerca serve solo a imparare cosa c'è già: quegli annunci
    ricevono una data molto vecchia, così il monitor non li notifica. Da lì in poi, un ID
    mai visto riceve come data "adesso". Limite noto: dopo un riavvio la prima lettura
    ricomincia da capo, quindi gli annunci usciti mentre il bot era spento non arrivano.
    """

    OLD = datetime(2000, 1, 1, tzinfo=timezone.utc)

    def __init__(self, max_ids: int = 2000):
        self._known: dict = {}
        self.max_ids = max_ids

    def stamp(self, term: str, ids: list) -> dict:
        first_time = term not in self._known
        known = self._known.setdefault(term, {})
        now = datetime.now(timezone.utc)
        result = {}
        others = [k for t, k in self._known.items() if t != term]
        for item_id in ids:
            if item_id not in known:
                # Già visto con un'altra ricerca ("f355" e "f355 parts"): non è una novità.
                dates = [k[item_id] for k in others if item_id in k]
                known[item_id] = self.OLD if first_time else min(dates, default=now)
            result[item_id] = known[item_id]
        if len(known) > self.max_ids:
            for key in list(known)[: len(known) - self.max_ids]:
                del known[key]
        return result

    def stamp_old(self, term: str, ids: list):
        """Annunci letti nelle pagine vecchie: se ricompaiono in prima pagina non sono novità."""
        known = self._known.setdefault(term, {})
        for item_id in ids:
            known.setdefault(item_id, self.OLD)

    def forget_except(self, terms: list):
        self._known = {t: v for t, v in self._known.items() if t in terms}


class SortedClock(FirstSeenClock):
    """Come FirstSeenClock, per elenchi ordinati dal più recente (Vinted).

    Quando un annuncio viene venduto o cancellato, in fondo alla pagina ne "risale" uno vecchio
    mai visto prima. Non è una novità: tutto ciò che sta sotto l'ultimo annuncio già noto è vecchio.
    """

    def stamp(self, term: str, ids: list) -> dict:
        known = self._known.get(term)
        if known:
            positions = [i for i, item_id in enumerate(ids) if item_id in known]
            if positions:
                for item_id in ids[positions[-1] + 1:]:
                    known[item_id] = self.OLD
        return super().stamp(term, ids)


_NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_NEXT_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')


def next_data(html: str) -> Optional[dict]:
    """Dati di una pagina Next.js "classica" (Willhaben). None se mancano."""
    m = _NEXT_DATA.search(html)
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def next_stream(html: str) -> str:
    """Dati di una pagina Next.js "nuova" (Ricardo, Vinted): tanti pezzi di testo da ricucire."""
    parts = []
    for chunk in _NEXT_CHUNK.findall(html):
        try:
            parts.append(json.loads(chunk))
        except ValueError:
            continue
    return "".join(parts)


def json_after(text: str, marker: str):
    """Legge il valore JSON che inizia subito dopo marker. None se non c'è o non è leggibile."""
    i = text.find(marker)
    if i < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(text, i + len(marker))[0]
    except ValueError:
        return None


def iso_date(value) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


class KeywordSource(Source):
    """Fonte che fa una ricerca per ogni parola chiave."""

    block_pause = 3600
    by_keyword = True  # False per chi legge le stesse pagine qualunque sia la parola
    extra_terms = ()   # ricerche con le parole perenni: si fanno ogni tanto, ma i loro ricordi vanno tenuti

    def __init__(self, client: httpx.AsyncClient, parallel: int = 2):
        self.client = client
        self.timeout = config.HTTP_TIMEOUT_SECONDS * 4
        self._sem = asyncio.Semaphore(parallel)

    def requests_per_cycle(self, keywords: list) -> int:
        return len(keywords)

    async def get(self, url: str, params: Optional[dict] = None, as_json: bool = True, empty_on: tuple = ()):
        """empty_on: codici HTTP che per questo sito vogliono dire "nessun risultato" (ritorna None)."""
        async with self._sem:
            resp = await self.client.get(url, params=params)
        if resp.status_code in empty_on:
            return None
        if resp.status_code in (403, 429):
            retry = float(resp.headers.get("Retry-After", 0) or 0) or self.block_pause
            raise QuotaExceeded(f"{self.name} ha risposto {resp.status_code}: pausa", retry, resp.status_code)
        if resp.status_code >= 400:
            raise SourceError(f"{self.name}: HTTP {resp.status_code} {resp.text[:150]}")
        if not as_json:
            return resp.text
        try:
            return resp.json()
        except ValueError:
            raise SourceError(f"{self.name}: risposta non JSON ({resp.headers.get('content-type', '?')})")

    async def _search(self, term: str) -> list:
        raise NotImplementedError

    async def _staggered(self, index: int, term: str) -> list:
        """La prima ricerca parte subito, le altre una dopo l'altra con una pausa casuale."""
        if index:
            low, high = config.REQUEST_STAGGER_SECONDS
            await asyncio.sleep(sum(random.uniform(low, high) for _ in range(index)))
        return await self._search(term)

    async def search_extra(self, term: str) -> list:
        """Una sola ricerca in più, fuori dal giro normale."""
        return await self._search(term)

    async def page(self, term: str, number: int) -> tuple:
        """(annunci, ce ne sono altre). number parte da 1."""
        listings = await self._search(term, number)
        return listings, bool(listings)

    def _forget(self, terms: list):
        pass

    async def fetch(self, keywords: list) -> FetchResult:
        terms = list(dict.fromkeys(k.term for k in keywords))
        self._forget(terms + list(self.extra_terms))
        started = time.monotonic()
        results = await asyncio.gather(*(self._staggered(i, t) for i, t in enumerate(terms)), return_exceptions=True)
        listings, errors = [], []
        for res in results:
            if isinstance(res, QuotaExceeded):
                raise res
            if isinstance(res, Exception):
                errors.append(res)
                continue
            listings.extend(res)
        if errors and len(errors) == len(terms):
            raise errors[0]
        for err in errors:
            log.warning("%s: una ricerca è fallita: %s", self.name, err)
        log.debug("%s: %d annunci in %.2f s", self.name, len(listings), time.monotonic() - started)
        return FetchResult(listings=listings, requests=len(terms))


def require_readable(name: str, raw_count: int, parsed: list):
    """Guasto silenzioso: il sito risponde ma non riusciamo a leggere niente."""
    if raw_count and not parsed:
        raise SourceError(f"{name}: {raw_count} risultati ma nessuno leggibile, il formato è probabilmente cambiato")
