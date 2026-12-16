"""Aukro.cz: aste e vendite. Pagina HTML dei risultati, con i dati nel blocco "ng-state" (Angular).

    https://aukro.cz/vysledky-vyhledavani?text=<parola>&sort=startingTime:DESC

La data di inizio vendita è precisa. Limite: per le parole molto generiche ("ferrari") il sito
rimanda a una pagina speciale non ordinata per data, e qualche annuncio può sfuggire.
"""

import json
import logging
import re
from typing import Optional

import config
from models import Listing
from sources.base import SourceError
from sources.common import KeywordSource, iso_date, make_client, require_readable

log = logging.getLogger(__name__)

SEARCH = "https://aukro.cz/vysledky-vyhledavani"
_STATE = re.compile(r'<script[^>]*id="ng-state"[^>]*>(.*?)</script>', re.S)


def read_results(html: str) -> Optional[dict]:
    """Il risultato della ricerca (chiavi "content" e "resultReport"). None se manca."""
    m = _STATE.search(html)
    try:
        cache = json.loads(m.group(1))["aukCache"] if m else {}
    except (ValueError, KeyError, TypeError):
        return None
    for key, value in cache.items():
        if "searchItemsCommon" in key and isinstance(value, dict):
            body = value.get("b", value)
            if isinstance(body, dict) and isinstance(body.get("content"), list):
                return body
    return None


def _amount(obj) -> tuple:
    value = (obj or {}).get("amount")
    return (float(value), obj.get("currency") or "CZK") if value else (None, "")


def to_listing(item: dict) -> Optional[Listing]:
    item_id, title = item.get("itemId"), item.get("itemName")
    if not item_id or not title:
        return None
    buy_now = bool(item.get("buyNowActive"))
    is_auction = bool(item.get("auction")) and not buy_now
    price, currency = _amount(item.get("buyNowPrice")) if buy_now else (None, "")
    if price is None:
        price, currency = _amount(item.get("price"))
    image = (item.get("titleImageUrl") or "").replace("/thumbnail/", "/730x548/")
    return Listing(
        source="aukro", source_name="Aukro.cz", item_key=f"aukro:{item_id}",
        title=" ".join(title.split()), url=f"https://aukro.cz/{item.get('seoUrl') or 'nabidka'}-{item_id}",
        price=price, currency=currency, is_auction=is_auction,
        bid_count=int(item.get("buyersCountRelative") or 0), images=[image] if image else [],
        seller=item.get("sellerLogin") or "", origin="aukro", origin_name="Aukro.cz",
        location_country="CZ", location=item.get("location") or "", created_at=iso_date(item.get("startingTime")),
    )


class AukroSource(KeywordSource):
    id = "aukro"
    name = "Aukro.cz"
    group = "aukro"
    country = "CZ"

    def __init__(self, client=None):
        super().__init__(client or make_client(
            accept="text/html,application/xhtml+xml", language="cs-CZ,cs;q=0.9,en;q=0.5", parallel=1), parallel=1)

    async def _search(self, term: str) -> list:
        html = await self.get(SEARCH, {"text": term, "sort": "startingTime:DESC"}, as_json=False)
        data = read_results(html)
        if data is None:
            raise SourceError("Aukro.cz: manca l'elenco annunci nella pagina, formato cambiato o accesso bloccato")
        items = data["content"]
        if items and (data.get("resultReport") or {}).get("sort") != "startingTime":
            log.info("Aukro.cz: %r è troppo generica, l'elenco non è ordinato per data", term)
        listings = [x for x in (to_listing(i) for i in items) if x]
        require_readable(self.name, len(items), listings)
        return listings


def create() -> list:
    return [AukroSource()] if config.AUKRO_ENABLED else []
