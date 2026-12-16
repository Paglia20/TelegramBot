"""Willhaben.at: pagina HTML dei risultati, con i dati già pronti dentro __NEXT_DATA__.

    https://www.willhaben.at/iad/kaufen-und-verkaufen/marktplatz?keyword=<parola>&sort=1

sort=1 = "Aktualität" (più recenti prima). Ogni annuncio ha un elenco di attributi nome/valori.
Attenzione alle date: PUBLISHED è in millisecondi ed è giusta. PUBLISHED_String finisce con "Z"
(che vorrebbe dire ora UTC) ma in realtà è ora austriaca: non la usiamo.
Gli annunci "rilanciati" dal venditore hanno una data nuova ma lo stesso ID.
"""

from datetime import datetime, timezone
from typing import Optional

import config
from models import Listing
from sources.base import SourceError
from sources.common import KeywordSource, make_client, next_data, require_readable

SEARCH = "https://www.willhaben.at/iad/kaufen-und-verkaufen/marktplatz"


def _attributes(ad: dict) -> dict:
    items = (ad.get("attributes") or {}).get("attribute") or []
    return {a.get("name"): (a.get("values") or [""])[0] for a in items}


def to_listing(ad: dict) -> Optional[Listing]:
    attr = _attributes(ad)
    ad_id = ad.get("id") or attr.get("ADID")
    title = attr.get("HEADING") or ad.get("description")
    path = attr.get("SEO_URL")
    if not ad_id or not title or not path:
        return None
    try:
        price = float(attr.get("PRICE/AMOUNT") or attr.get("PRICE") or "")
    except ValueError:
        price = None
    try:
        created = datetime.fromtimestamp(int(attr["PUBLISHED"]) / 1000, timezone.utc)
    except (KeyError, ValueError):
        created = None
    photos = [p.get("referenceImageUrl") for p in (ad.get("advertImageList") or {}).get("advertImage") or []]
    return Listing(
        source="willhaben", source_name="Willhaben.at", item_key=f"willhaben:{ad_id}",
        title=" ".join(title.split()), url=f"https://www.willhaben.at/iad/{path.lstrip('/')}",
        price=price, currency="EUR" if price is not None else "",
        images=[p for p in photos if p][: config.MAX_PHOTOS], seller=attr.get("ORGID", ""),
        origin="willhaben", origin_name="Willhaben.at", location_country="AT",
        location=attr.get("LOCATION", ""), created_at=created,
    )


class WillhabenSource(KeywordSource):
    id = "willhaben"
    name = "Willhaben.at"
    group = "willhaben"
    country = "AT"

    def __init__(self, client=None):
        super().__init__(client or make_client(
            accept="text/html,application/xhtml+xml", language="de-AT,de;q=0.9,en;q=0.5", parallel=1), parallel=1)

    paged = True

    async def _search(self, term: str, page: int = 1) -> list:
        html = await self.get(SEARCH, {"keyword": term, "sort": "1", **({"page": str(page)} if page > 1 else {})}, as_json=False)
        try:
            ads = next_data(html)["props"]["pageProps"]["searchResult"]["advertSummaryList"]["advertSummary"]
        except (KeyError, TypeError):
            ads = None
        if not isinstance(ads, list):
            raise SourceError("Willhaben.at: manca l'elenco annunci nella pagina, formato cambiato o accesso bloccato")
        listings = [x for x in (to_listing(a) for a in ads) if x]
        require_readable(self.name, len(ads), listings)
        return listings


def create() -> list:
    return [WillhabenSource()] if config.WILLHABEN_ENABLED else []
