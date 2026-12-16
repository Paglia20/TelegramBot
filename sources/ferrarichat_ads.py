"""Vetrina auto di FerrariChat: https://ads.ferrarichat.com/buy (separata dal forum).

Sono le auto in vendita messe dai venditori, poche alla volta (10 il 16 dicembre 2026), tutte in una pagina
HTML. Il parametro ?search= della pagina non filtra niente: si legge l'elenco una volta per giro,
qualunque siano le parole, e il confronto lo fa il monitor.

La data di pubblicazione non c'è. Gli annunci sono così pochi che non serve stimarla: created_at resta
vuoto e il monitor avvisa la prima volta che vede ogni auto, anche se era già online. Poi la ricorda.
"""

import re
from typing import Optional

from selectolax.lexbor import LexborHTMLParser as HTMLParser

import config
from models import FetchResult, Listing
from sources.base import SourceError
from sources.common import KeywordSource, make_client, require_readable
from sources.forum import model_aliases

BASE = "https://ads.ferrarichat.com"
_PRICE = re.compile(r"\$\s*(\d[\d,]*)")


def parse_card(card) -> Optional[Listing]:
    href = card.attributes.get("href") or ""
    photos = [i.attributes.get("src") or "" for i in card.css(".card__img img")]
    label = card.css_first(".card__label")
    image = card.css_first(".card__img img[alt]")
    title = (image.attributes.get("alt") if image else "") or (label.text(separator=" ") if label else "")
    title = " ".join(title.split())
    if not href.startswith("/buy-ferrari/") or not title:
        return None
    price_node, miles = card.css_first(".card__price"), card.css_first(".card__mileage")
    price = _PRICE.search(price_node.text()) if price_node else None
    flag = re.search(r"flag-icon-([a-z]{2})\b", card.html or "")
    return Listing(
        source="ferrarichat_ads", source_name="FerrariChat Ads",
        item_key=f"ferrarichat_ads:{href.rstrip('/').rsplit('/', 1)[-1]}",  # numero di telaio
        title=title, url=BASE + href,
        price=float(price.group(1).replace(",", "")) if price else None, currency="USD" if price else "",
        images=[p for p in photos if p.startswith("https://")][: config.MAX_PHOTOS],
        origin="ferrarichat_ads", origin_name="FerrariChat Ads",
        location_country=flag.group(1).upper() if flag else "", date_known=False,
        text=model_aliases(title), excerpt=" ".join(miles.text().split()) if miles else "",
    )


class FerrariChatAdsSource(KeywordSource):
    id = "ferrarichat_ads"
    name = "FerrariChat Ads"
    group = "ferrarichat_ads"
    country = "US"

    def __init__(self, client=None):
        super().__init__(client or make_client(accept="text/html,application/xhtml+xml", parallel=1), parallel=1)

    by_keyword = False

    def requests_per_cycle(self, keywords: list) -> int:
        return 1 if keywords else 0

    async def fetch(self, keywords: list) -> FetchResult:
        tree = HTMLParser(await self.get(f"{BASE}/buy", as_json=False))
        if tree.css_first(".listings__resultsTitle") is None:
            raise SourceError(f"{self.name}: manca l'elenco nella pagina, formato cambiato o accesso bloccato")
        cards = tree.css(".catalog__item a.card")
        listings = [x for x in map(parse_card, cards) if x]
        require_readable(self.name, len(cards), listings)
        return FetchResult(listings=listings, requests=1)


def create() -> list:
    return [FerrariChatAdsSource()] if config.FERRARICHAT_ADS_ENABLED else []
