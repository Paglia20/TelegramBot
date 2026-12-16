"""Catawiki: aste a tempo. Endpoint JSON usato dal sito per la ricerca.

    https://www.catawiki.com/buyer/api/v1/search?q=<parola>&page=1&per_page=100

Limiti:
- si può ordinare solo per rilevanza: leggiamo 100 lotti. Se una parola è generica
  ("ferrari" ha più di 1000 lotti) qualcuno può sfuggire; con "ferrari f40" li vediamo tutti;
- la ricerca non dà il prezzo, quindi nel messaggio compare "n.d.";
- la data è l'inizio dell'asta, cioè il momento in cui il lotto diventa visibile.
"""

from typing import Optional

import config
from models import Listing
from sources.base import SourceError
from sources.common import KeywordSource, iso_date, make_client, require_readable

API = "https://www.catawiki.com/buyer/api/v1/search"


def to_listing(lot: dict) -> Optional[Listing]:
    lot_id, title, url = lot.get("id"), lot.get("title"), lot.get("url")
    if not lot_id or not title or not url:
        return None
    image = lot.get("originalImageUrl") or lot.get("thumbImageUrl")
    return Listing(
        source="catawiki", source_name="Catawiki", item_key=f"catawiki:{lot_id}",
        title=" ".join(title.split()), url=url.split("?")[0].replace(".com/en/l/", ".com/it/l/"), is_auction=True,
        images=[image] if image else [], origin="catawiki", origin_name="Catawiki",
        created_at=iso_date(lot.get("biddingStartTime")),
    )


class CatawikiSource(KeywordSource):
    id = "catawiki"
    name = "Catawiki"
    group = "catawiki"

    def __init__(self, client=None):
        super().__init__(client or make_client(parallel=1), parallel=1)

    paged = True

    async def _search(self, term: str, page: int = 1) -> list:
        data = await self.get(API, {"q": term, "page": str(page), "per_page": str(config.CATAWIKI_PAGE_SIZE)})
        lots = data.get("lots") if isinstance(data, dict) else None
        if not isinstance(lots, list):
            raise SourceError("Catawiki: manca 'lots' nella risposta, il formato potrebbe essere cambiato")
        listings = [x for x in (to_listing(i) for i in lots) if x]
        require_readable(self.name, len(lots), listings)
        return listings


def create() -> list:
    return [CatawikiSource()] if config.CATAWIKI_ENABLED else []
