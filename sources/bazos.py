"""Bazoš.cz: feed RSS ufficiale della ricerca, il modo più leggero e pulito di leggere un sito.

    https://www.bazos.cz/rss.php?hledat=<parola>

Il prezzo è in fondo al titolo: "LEGO Ferrari F40: 1 400" (corone), oppure un testo come "Dohodou".
"""

import re
from typing import Optional

import config
from models import Listing
from sources.common import KeywordSource, make_client, require_readable
from sources.rss import FeedItem, parse_feed

FEED = "https://www.bazos.cz/rss.php"
_ID = re.compile(r"/inzerat/(\d+)/")
_IMG = re.compile(r'<img[^>]+src="([^"]+)"')
_NUMBER = re.compile(r"\d[\d\s\xa0]*")
_NO_PRICE = {"", "dohodou", "v textu", "zdarma", "nabídněte", "nerozhoduje"}


def split_title(text: str) -> tuple:
    """"LEGO F40: 1 400" -> ("LEGO F40", 1400.0). Se in fondo non c'è un prezzo, il titolo resta intero."""
    title, sep, tail = text.rpartition(":")
    tail = tail.strip()
    if sep and _NUMBER.fullmatch(tail):
        return title.strip(), float(re.sub(r"\D", "", tail)) or None
    if sep and tail.casefold() in _NO_PRICE:
        return title.strip(), None
    return text.strip(), None


def to_listing(item: FeedItem) -> Optional[Listing]:
    m = _ID.search(item.link)
    title, price = split_title(item.title)
    if not m or not title:
        return None
    image = _IMG.search(item.description)
    return Listing(
        source="bazos", source_name="Bazoš.cz", item_key=f"bazos:{m.group(1)}", title=title, url=item.link,
        price=price, currency="CZK" if price is not None else "", images=[image.group(1)] if image else [],
        origin="bazos", origin_name="Bazoš.cz", location_country="CZ", created_at=item.date,
    )


class BazosSource(KeywordSource):
    id = "bazos"
    name = "Bazoš.cz"
    group = "bazos"
    country = "CZ"

    def __init__(self, client=None):
        super().__init__(client or make_client(
            accept="application/rss+xml,application/xml", language="cs-CZ,cs;q=0.9", parallel=1), parallel=1)

    async def _search(self, term: str) -> list:
        items = parse_feed(self.name, await self.get(FEED, {"hledat": term}, as_json=False))
        listings = [x for x in (to_listing(i) for i in items) if x]
        require_readable(self.name, len(items), listings)
        return listings


def create() -> list:
    return [BazosSource()] if config.BAZOS_ENABLED else []
