"""OLX.pl: endpoint JSON pubblico usato dal sito.

    https://www.olx.pl/api/v1/offers/?query=...&sort_by=created_at:desc&limit=...

Attenzione: "created_at:desc" in realtà ordina per ultimo rinnovo (last_refresh_time).
Un annuncio vecchio che il venditore "rinnova" risale in cima. Noi usiamo created_time come
data di pubblicazione, così il monitor scarta i rinnovi di annunci vecchi.
Gli annunci a pagamento (promotion.top_ad) stanno sempre in cima: per questo leggiamo
qualche risultato in più.
"""

from datetime import datetime
from typing import Optional

import config
from models import Listing
from sources.base import SourceError
from sources.common import KeywordSource, make_client, require_readable

API = "https://www.olx.pl/api/v1/offers/"


def _price(item: dict):
    for param in item.get("params") or []:
        if param.get("key") == "price":
            value = param.get("value") or {}
            if value.get("value") is not None and not value.get("arranged"):
                try:
                    return float(value["value"]), value.get("currency", "PLN")
                except (TypeError, ValueError):
                    pass
    return None, ""


def _date(value: Optional[str]):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _images(item: dict) -> list:
    images = []
    for photo in item.get("photos") or []:
        link = photo.get("link")
        if link:
            size = f"{photo.get('width') or 1000}x{photo.get('height') or 1000}"
            images.append(link.replace("{width}x{height}", size))
    return images[: config.MAX_PHOTOS]


def to_listing(item: dict) -> Optional[Listing]:
    item_id = item.get("id")
    title = item.get("title")
    url = item.get("url")
    if not item_id or not title or not url:
        return None
    price, currency = _price(item)
    city = ((item.get("location") or {}).get("city") or {}).get("name", "")
    return Listing(
        source="olx",
        source_name="OLX.pl",
        item_key=f"olx:{item_id}",
        title=" ".join(title.split()),
        url=url.split("?")[0].split("#")[0],
        price=price,
        currency=currency,
        images=_images(item),
        seller=str((item.get("user") or {}).get("id") or ""),
        origin="olx",
        origin_name="OLX.pl",
        location_country="PL",
        location=city,
        created_at=_date(item.get("created_time")),
    )


class OlxSource(KeywordSource):
    id = "olx"
    name = "OLX.pl"
    group = "olx"
    quota_group = None
    country = "PL"

    def __init__(self, client=None):
        super().__init__(client or make_client(language="pl-PL,pl;q=0.9,en;q=0.5"))

    async def _search(self, term: str) -> list:
        data = await self.get(API, {
            "offset": "0",
            "limit": str(config.OLX_PAGE_SIZE),
            "query": term,
            "sort_by": "created_at:desc",
        })
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise SourceError("OLX.pl: manca 'data' nella risposta, il formato potrebbe essere cambiato")
        listings = [x for x in (to_listing(i) for i in items) if x]
        require_readable(self.name, len(items), listings)
        return listings


def create() -> list:
    return [OlxSource()] if config.OLX_ENABLED else []
