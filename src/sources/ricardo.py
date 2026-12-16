"""Ricardo.ch: aste e vendite, pagina HTML dei risultati con i dati dentro i "pezzi" di Next.js.

    https://www.ricardo.ch/de/s/<parola>?sort=newest

Dati presenti: titolo, prezzi (asta e "compra subito"), foto, luogo, creationDate e startDate.
Un annuncio rimesso in vendita in automatico ha startDate di oggi ma creationDate vecchia:
in quel caso usiamo creationDate, così non sembra una novità.
Quando una ricerca non ha risultati il sito risponde 404: per noi vuol dire "zero annunci".
"""

from datetime import timedelta
from typing import Optional
from urllib.parse import quote

import config
from models import Listing
from sources.base import SourceError
from sources.common import KeywordSource, iso_date, json_after, make_client, next_stream, require_readable

BASE = "https://www.ricardo.ch"
RELISTED_AFTER = timedelta(days=2)


def _created(item: dict):
    created, start = iso_date(item.get("creationDate")), iso_date(item.get("startDate"))
    if created and start and start - created < RELISTED_AFTER:
        return start  # preparato e messo online poco dopo
    return created or start


def to_listing(item: dict) -> Optional[Listing]:
    item_id, title = item.get("id"), item.get("title")
    if not item_id or not title:
        return None
    is_auction = bool(item.get("hasAuction")) and not item.get("hasBuyNow")
    price = item.get("bidPrice") if is_auction else (item.get("buyNowPrice") or item.get("bidPrice"))
    image = item.get("image") or ""
    place = next((s.get("city") for s in item.get("shipping") or [] if s.get("city")), "")
    return Listing(
        source="ricardo", source_name="Ricardo.ch", item_key=f"ricardo:{item_id}",
        title=" ".join(title.split()), url=f"{BASE}/de/a/{item_id}/",
        price=float(price) if price else None, currency="CHF" if price else "",
        is_auction=is_auction, bid_count=int(item.get("bidsCount") or 0),
        images=[image.replace("/t_265x200/", "/t_1000x750/")] if image else [],
        seller=str(item.get("sellerId") or ""), origin="ricardo", origin_name="Ricardo.ch",
        location_country="CH", location=place, created_at=_created(item),
    )


class RicardoSource(KeywordSource):
    id = "ricardo"
    name = "Ricardo.ch"
    group = "ricardo"
    country = "CH"

    def __init__(self, client=None):
        super().__init__(client or make_client(
            accept="text/html,application/xhtml+xml", language="de-CH,de;q=0.9,en;q=0.5", parallel=1), parallel=1)

    async def _search(self, term: str) -> list:
        html = await self.get(f"{BASE}/de/s/{quote(term, safe='')}", {"sort": "newest"}, as_json=False,
                              empty_on=(404,))
        if html is None:
            return []
        items = json_after(next_stream(html), '"articles":')
        if not isinstance(items, list):
            raise SourceError("Ricardo.ch: manca l'elenco annunci nella pagina, formato cambiato o accesso bloccato")
        listings = [x for x in (to_listing(i) for i in items if isinstance(i, dict)) if x]
        require_readable(self.name, len(items), listings)
        return listings


def create() -> list:
    return [RicardoSource()] if config.RICARDO_ENABLED else []
