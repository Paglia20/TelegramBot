"""Vinted.it: pagina HTML del catalogo, ordinata per più recenti.

    https://www.vinted.it/catalog?search_text=<parola>&order=newest_first

L'API JSON di Vinted vuole prima una sessione, la pagina HTML no: usiamo solo quella, senza login
e presentandoci per quello che siamo. La pagina è pesante (circa 0,5 MB compressa), quindi ritmo lento.
Vinted usa Cloudflare e DataDome: oggi risponde, ma può smettere. Al primo 403 ci fermiamo.
Il sito non dà la data di pubblicazione, quindi usiamo SortedClock (vedi sources/common.py).
Vinted.it mostra anche annunci di altri paesi collegati (Francia, Germania, Spagna...).
"""

import re
from typing import Optional

import config
from models import Listing
from sources.base import SourceError
from sources.common import KeywordSource, SortedClock, json_after, make_client, next_stream, require_readable

BASE = "https://www.vinted.it"
_LIST = re.compile(r'"items":\{"items":(?=\[)')


def _amount(obj) -> tuple:
    try:
        return float(obj["amount"]), obj.get("currencyCode") or "EUR"
    except (KeyError, TypeError, ValueError):
        return None, ""


def to_listing(item: dict, stamps: dict) -> Optional[Listing]:
    item_id, title, path = item.get("id"), item.get("title"), item.get("url")
    if not item_id or not title or not path:
        return None
    price, currency = _amount(item.get("price"))
    photos = [p.get("url") for p in item.get("photos") or [] if isinstance(p, dict) and p.get("url")]
    user = item.get("user")
    return Listing(
        source="vinted", source_name="Vinted.it", item_key=f"vinted:{item_id}",
        title=" ".join(title.split()), url=BASE + path if path.startswith("/") else path,
        price=price, currency=currency,
        images=(photos or [u for u in [item.get("thumbnailUrl")] if u])[: config.MAX_PHOTOS],
        seller=str(user.get("id") or "") if isinstance(user, dict) else "",
        origin="vinted", origin_name="Vinted.it", created_at=stamps.get(item_id), date_known=False,
    )


class VintedSource(KeywordSource):
    id = "vinted"
    name = "Vinted.it"
    group = "vinted"
    country = "IT"

    def __init__(self, client=None):
        super().__init__(client or make_client(
            accept="text/html,application/xhtml+xml", language="it-IT,it;q=0.9", parallel=1), parallel=1)
        self.clock = SortedClock()

    def _forget(self, terms: list):
        self.clock.forget_except(terms)

    paged = True
    dated = False

    async def _search(self, term: str, page: int = 1) -> list:
        html = await self.get(f"{BASE}/catalog", {"search_text": term, "order": "newest_first",
                                                        **({"page": str(page)} if page > 1 else {})}, as_json=False)
        text = next_stream(html)
        m = _LIST.search(text)
        entries = json_after(text[m.start():], m.group(0)) if m else None
        if not isinstance(entries, list):
            raise SourceError("Vinted.it: manca l'elenco annunci nella pagina, formato cambiato o accesso bloccato")
        # Nell'elenco possono esserci riquadri che non sono annunci (banner): li saltiamo.
        items = [e["productItem"] for e in entries if isinstance(e, dict) and isinstance(e.get("productItem"), dict)]
        ids = [i.get("id") for i in items if i.get("id")]
        if page > 1:
            self.clock.stamp_old(term, ids)
        stamps = self.clock.stamp(term, ids)
        listings = [x for x in (to_listing(i, stamps) for i in items) if x]
        require_readable(self.name, len(entries), listings)
        return listings


def create() -> list:
    return [VintedSource()] if config.VINTED_ENABLED else []
