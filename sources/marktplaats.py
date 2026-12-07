"""Marktplaats.nl e 2dehands.be: stessa piattaforma, stesso endpoint JSON.

Endpoint usato dal sito quando cambi pagina o ordinamento:
    https://www.marktplaats.nl/lrp/api/search?query=...&sortBy=SORT_INDEX&sortOrder=DECREASING
SORT_INDEX decrescente = più recenti prima. Il sito non dà una data precisa (solo "Vandaag",
"Gisteren"), quindi usiamo FirstSeenClock (vedi sources/common.py).
Gli annunci a pagamento ("DAGTOPPER") compaiono in cima anche se vecchi: il controllo per ID
li riconosce, e se sono vecchi li ha già visti la prima lettura.
"""

from typing import Optional

import config
from models import Listing
from sources.common import FirstSeenClock, KeywordSource, make_client, require_readable

SITES = {
    "marktplaats": {"name": "Marktplaats.nl", "base": "https://www.marktplaats.nl", "country": "NL",
                    "language": "nl-NL,nl;q=0.9,en;q=0.5"},
    "2dehands": {"name": "2dehands.be", "base": "https://www.2dehands.be", "country": "BE",
                 "language": "nl-BE,nl;q=0.9,fr;q=0.7,en;q=0.5"},
}


def _price(info: dict) -> Optional[float]:
    cents = (info or {}).get("priceCents")
    kind = (info or {}).get("priceType", "")
    if not cents or kind in ("SEE_DESCRIPTION", "FAST_BID", "RESERVED", "EXCHANGE", "FREE"):
        return None
    return cents / 100


def _image(item: dict) -> list:
    images = []
    for pic in item.get("pictures") or []:
        url = pic.get("extraExtraLargeUrl") or pic.get("largeUrl") or pic.get("mediumUrl")
        if url:
            images.append(url)
    if not images:
        images = ["https:" + u if u.startswith("//") else u for u in item.get("imageUrls") or []]
    return images[: config.MAX_PHOTOS]


class MarktplaatsSource(KeywordSource):
    quota_group = None

    def __init__(self, site: str, client=None):
        info = SITES[site]
        self.id = site
        self.group = site
        self.name = info["name"]
        self.country = info["country"]
        self.base = info["base"]
        super().__init__(client or make_client(language=info["language"]))
        self.clock = FirstSeenClock()

    def _forget(self, terms: list):
        self.clock.forget_except(terms)

    def to_listing(self, item: dict, stamps: dict) -> Optional[Listing]:
        item_id = item.get("itemId")
        title = item.get("title")
        path = item.get("vipUrl")
        if not item_id or not title or not path:
            return None
        price = _price(item.get("priceInfo"))
        city = (item.get("location") or {}).get("cityName", "")
        return Listing(
            source=self.id,
            source_name=self.name,
            item_key=f"{self.id}:{item_id}",
            title=" ".join(title.split()),
            url=self.base + path if path.startswith("/") else path,
            price=price,
            currency="EUR" if price is not None else "",
            is_auction=(item.get("priceInfo") or {}).get("priceType") in ("MIN_BID", "FAST_BID"),
            images=_image(item),
            seller=str((item.get("sellerInformation") or {}).get("sellerId") or ""),
            origin=self.id,
            origin_name=self.name,
            location_country=self.country,
            location=city,
            created_at=stamps.get(item_id),
            date_known=False,
        )

    async def _search(self, term: str) -> list:
        data = await self.get(f"{self.base}/lrp/api/search", {
            "query": term,
            "limit": str(config.MARKTPLAATS_PAGE_SIZE),
            "offset": "0",
            "sortBy": "SORT_INDEX",
            "sortOrder": "DECREASING",
        })
        items = data.get("listings") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise self._format_error()
        stamps = self.clock.stamp(term, [i.get("itemId") for i in items if i.get("itemId")])
        listings = [x for x in (self.to_listing(i, stamps) for i in items) if x]
        require_readable(self.name, len(items), listings)
        return listings

    def _format_error(self):
        from sources.base import SourceError
        return SourceError(f"{self.name}: manca 'listings' nella risposta, il formato potrebbe essere cambiato")


def create() -> list:
    return [MarktplaatsSource(site) for site in config.MARKTPLAATS_SITES]
