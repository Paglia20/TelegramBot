"""Fonte Subito.it.

Usa l'endpoint JSON che il sito stesso chiama quando cambi pagina nei risultati
(vedi docs/fase-4-fonti.md). Per ogni parola chiave:

1. la prima volta scarica la lista dei risultati più recenti;
2. poi, a ogni ciclo, chiede soltanto "ci sono novità?" all'endpoint /check,
   che risponde in poche decine di byte;
3. scarica di nuovo la lista solo quando /check dice che c'è qualcosa di nuovo,
   oppure ogni SUBITO_FULL_REFRESH_SECONDS per sicurezza.

/check vuole l'identificativo (urn) di un annuncio già visto e risponde quanti annunci
più nuovi ci sono. Se quell'annuncio viene cancellato risponde "zero novità" per sempre,
senza errori. Per accorgercene non usiamo il primo annuncio come riferimento, ma il terzo:
la risposta attesa è "2". Meno di 2 vuol dire che qualcosa è sparito, e rileggiamo la lista.
"""

import asyncio
import logging
import random
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx

import config
from models import FetchResult, Listing
from sources.base import QuotaExceeded, Source, SourceError

log = logging.getLogger(__name__)

API_ROOT = "https://hades.subito.it/v1/search/items"
CHECK_URL = f"{API_ROOT}/check"
ANCHOR_POSITION = 2
_ROME = timezone(timedelta(hours=1))


@dataclass
class _QueryState:
    anchor: Optional[str] = None
    anchor_position: int = 0
    last_full: float = 0.0


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(config.HTTP_TIMEOUT_SECONDS),
        limits=httpx.Limits(max_connections=config.SUBITO_MAX_PARALLEL,
                            max_keepalive_connections=config.SUBITO_MAX_PARALLEL),
        headers={
            "User-Agent": config.SUBITO_USER_AGENT,
            "Accept": "application/json",
            "Accept-Language": "it-IT,it;q=0.9",
        },
    )


def _parse_date(ad: dict) -> Optional[datetime]:
    dates = ad.get("dates") or {}
    iso = dates.get("display_iso8601")
    if iso:
        try:
            return datetime.fromisoformat(iso)
        except ValueError:
            pass
    plain = dates.get("display")
    if plain:
        try:
            return datetime.strptime(plain, "%Y-%m-%d %H:%M:%S").replace(tzinfo=_ROME)
        except ValueError:
            pass
    return None


def _feature(ad: dict, uri: str) -> Optional[dict]:
    for feat in ad.get("features") or []:
        if feat.get("uri") == uri:
            values = feat.get("values") or []
            return values[0] if values else None
    return None


def _price(ad: dict) -> Optional[float]:
    value = _feature(ad, "/price")
    if not value:
        return None
    try:
        return float(value.get("key"))
    except (TypeError, ValueError):
        return None


def _ad_id(urn: str) -> Optional[str]:
    tail = urn.rsplit(":", 1)[-1] if urn else ""
    return tail if tail.isdigit() else None


def _location(ad: dict) -> str:
    geo = ad.get("geo") or {}
    town = (geo.get("town") or {}).get("value", "")
    city = (geo.get("city") or {}).get("short_name", "")
    if town and city:
        return f"{town} ({city})"
    return town or (geo.get("city") or {}).get("value", "")


def to_listing(ad: dict) -> Optional[Listing]:
    ad_id = _ad_id(ad.get("urn", ""))
    title = ad.get("subject")
    url = (ad.get("urls") or {}).get("default")
    if not ad_id or not title or not url:
        return None
    images = []
    for img in ad.get("images") or []:
        base = img.get("cdn_base_url")
        if base and len(images) < config.MAX_PHOTOS:
            images.append(f"{base}?rule={config.SUBITO_IMAGE_RULE}")
    price = _price(ad)
    return Listing(
        source="subito",
        source_name="Subito.it",
        item_key=f"subito:{ad_id}",
        title=" ".join(title.split()),
        url=url.split("?")[0],
        price=price,
        currency="EUR" if price is not None else "",
        images=images,
        seller=str((ad.get("advertiser") or {}).get("user_id") or ""),
        origin="subito",
        origin_name="Subito.it",
        location_country="IT",
        location=_location(ad),
        created_at=_parse_date(ad),
    )


class SubitoSource(Source):
    id = "subito"
    name = "Subito.it"
    group = "subito"
    quota_group = None
    by_keyword = True
    country = "IT"

    def __init__(self, client: httpx.AsyncClient):
        self.client = client
        self.timeout = config.HTTP_TIMEOUT_SECONDS * 4
        self._state: dict = {}
        self._sem = asyncio.Semaphore(config.SUBITO_MAX_PARALLEL)

    def requests_per_cycle(self, keywords: list) -> int:
        return len(keywords)

    def _params(self, term: str, lim: int, start: int = 0) -> dict:
        return {
            "q": term,
            "t": "s",
            "qso": "true" if config.SUBITO_TITLE_ONLY else "false",
            "shp": "false",
            "urg": "false",
            "sort": "datedesc",
            "lim": str(lim),
            "start": str(start),
        }

    async def _get(self, url: str, params: dict) -> dict:
        async with self._sem:
            resp = await self.client.get(url, params=params)
        if resp.status_code in (403, 429):
            # Blocco anti bot o troppe richieste: ci fermiamo, non insistiamo.
            retry = float(resp.headers.get("Retry-After", 0) or 0) or config.SUBITO_BLOCK_PAUSE_SECONDS
            raise QuotaExceeded(f"Subito.it ha risposto {resp.status_code}: pausa", retry, resp.status_code)
        if resp.status_code >= 400:
            raise SourceError(f"Subito.it: HTTP {resp.status_code} {resp.text[:200]}")
        try:
            data = resp.json()
        except ValueError:
            raise SourceError(f"Subito.it: risposta non JSON ({resp.headers.get('content-type', '?')})")
        if not isinstance(data, dict):
            raise SourceError("Subito.it: risposta JSON inattesa")
        return data

    async def _check(self, term: str, state: _QueryState) -> Optional[int]:
        """Quanti annunci ci sono sopra l'annuncio di riferimento. None se non si può dire."""
        params = self._params(term, config.SUBITO_PAGE_SIZE)
        params["last"] = state.anchor
        try:
            data = await self._get(CHECK_URL, params)
        except SourceError as exc:
            log.info("Subito: check fallito per %r (%s), rileggo la lista", term, exc)
            return None
        try:
            return int(data.get("count", 0)) if data.get("newads") else 0
        except (TypeError, ValueError):
            return None

    async def _list(self, term: str, lim: int, start: int = 0) -> tuple:
        lim = max(1, min(lim, config.SUBITO_MAX_PAGE_SIZE))
        data = await self._get(API_ROOT, self._params(term, lim, start))
        ads = data.get("ads")
        if not isinstance(ads, list):
            raise SourceError("Subito.it: manca l'elenco 'ads' nella risposta, il formato potrebbe essere cambiato")
        # Guasto silenzioso: la risposta arriva (200) ma non contiene niente di utilizzabile.
        try:
            total = int(data.get("count_all") or 0)
        except (TypeError, ValueError):
            total = 0
        if not ads and total > start:
            raise SourceError(f"Subito.it: dice {total} risultati ma l'elenco è vuoto, il formato potrebbe essere cambiato")
        if ads and not any(to_listing(ad) for ad in ads):
            raise SourceError("Subito.it: nessun annuncio leggibile nella risposta, il formato è probabilmente cambiato")
        return ads, 1

    async def _fetch_term(self, term: str) -> tuple:
        state = self._state.setdefault(term, _QueryState())
        now = time.time()
        requests = 0
        lim = config.SUBITO_PAGE_SIZE
        stale = now - state.last_full > config.SUBITO_FULL_REFRESH_SECONDS
        if state.anchor and not stale:
            count = await self._check(term, state)
            requests += 1
            if count is not None and count == state.anchor_position:
                return [], requests
            if count is not None and count > state.anchor_position:
                lim = max(lim, count + 1)
                log.info("Subito: %d annunci nuovi per %r", count - state.anchor_position, term)
            else:
                log.info("Subito: l'annuncio di riferimento per %r è sparito, rileggo la lista", term)
        ads, n = await self._list(term, lim)
        requests += n
        state.last_full = now
        if ads:
            position = min(ANCHOR_POSITION, len(ads) - 1)
            state.anchor = ads[position].get("urn")
            state.anchor_position = position
        else:
            state.anchor = None
        listings = [x for x in (to_listing(ad) for ad in ads) if x]
        return listings, requests

    paged = True

    async def page(self, term: str, number: int) -> tuple:
        size = config.SUBITO_MAX_PAGE_SIZE
        ads, _ = await self._list(term, size, (number - 1) * size)
        return [x for x in map(to_listing, ads) if x], len(ads) >= size

    async def search_extra(self, term: str) -> list:
        ads, _ = await self._list(term, config.SUBITO_PAGE_SIZE)
        return [x for x in map(to_listing, ads) if x]

    async def _staggered(self, index: int, term: str):
        """Le ricerche delle varie parole partono una dopo l'altra, con una pausa casuale."""
        if index:
            low, high = config.REQUEST_STAGGER_SECONDS
            await asyncio.sleep(sum(random.uniform(low, high) for _ in range(index)))
        return await self._fetch_term(term)

    async def fetch(self, keywords: list) -> FetchResult:
        terms = list(dict.fromkeys(k.term for k in keywords))
        self._state = {t: s for t, s in self._state.items() if t in terms}
        results = await asyncio.gather(*(self._staggered(i, t) for i, t in enumerate(terms)), return_exceptions=True)
        listings, requests, errors = [], 0, []
        for res in results:
            if isinstance(res, QuotaExceeded):
                raise res
            if isinstance(res, Exception):
                errors.append(res)
                continue
            items, n = res
            listings.extend(items)
            requests += n
        if errors and len(errors) == len(terms):
            raise errors[0]
        for err in errors:
            log.warning("Subito: una ricerca è fallita: %s", err)
        return FetchResult(listings=listings, requests=requests)


def create(client: Optional[httpx.AsyncClient] = None) -> list:
    if not config.SUBITO_ENABLED:
        return []
    return [SubitoSource(client or make_client())]
