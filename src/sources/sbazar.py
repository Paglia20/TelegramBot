"""Sbazar.cz: endpoint JSON usato dal sito.

    https://www.sbazar.cz/api/v1/items/search?phrase=<parola>&limit=40&sort=-create_date

Le date sono in ora ceca, senza fuso scritto. Le foto richiedono un indirizzo con parametri
che non conosciamo (senza, il server risponde 401): le notifiche arrivano quindi solo con il testo.
"""

from datetime import timedelta, timezone
from typing import Optional

import config
from models import Listing
from sources.base import SourceError
from sources.common import KeywordSource, iso_date, make_client, require_readable

try:
    from zoneinfo import ZoneInfo
    PRAGUE = ZoneInfo("Europe/Prague")
except Exception:  # sistema senza database dei fusi orari
    PRAGUE = timezone(timedelta(hours=1))

API = "https://www.sbazar.cz/api/v1/items/search"


def to_listing(item: dict) -> Optional[Listing]:
    item_id, title, slug = item.get("id"), item.get("name"), item.get("seo_name")
    if not item_id or not title or not slug:
        return None
    price = item.get("price")
    price = float(price) if isinstance(price, (int, float)) and price > 0 and not item.get("price_by_agreement") else None
    created = iso_date(item.get("create_date"))
    if created and created.tzinfo is None:
        created = created.replace(tzinfo=PRAGUE)
    place = item.get("locality") or {}
    return Listing(
        source="sbazar", source_name="Sbazar.cz", item_key=f"sbazar:{item_id}",
        title=" ".join(title.split()), url=f"https://www.sbazar.cz/inzerat/{slug}",
        price=price, currency="CZK" if price is not None else "",
        seller=str((item.get("user") or {}).get("id") or ""), origin="sbazar", origin_name="Sbazar.cz",
        location_country="CZ", location=place.get("municipality") or place.get("district") or "",
        created_at=created,
    )


class SbazarSource(KeywordSource):
    id = "sbazar"
    name = "Sbazar.cz"
    group = "sbazar"
    country = "CZ"

    def __init__(self, client=None):
        super().__init__(client or make_client(language="cs-CZ,cs;q=0.9,en;q=0.5"))

    paged = True

    async def _search(self, term: str, page: int = 1) -> list:
        data = await self.get(API, {"phrase": term, "limit": str(config.SBAZAR_PAGE_SIZE), "sort": "-create_date",
                                    **({"offset": str((page - 1) * config.SBAZAR_PAGE_SIZE)} if page > 1 else {})})
        items = data.get("results") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise SourceError("Sbazar.cz: manca 'results' nella risposta, il formato potrebbe essere cambiato")
        listings = [x for x in (to_listing(i) for i in items) if x]
        require_readable(self.name, len(items), listings)
        return listings


def create() -> list:
    return [SbazarSource()] if config.SBAZAR_ENABLED else []
