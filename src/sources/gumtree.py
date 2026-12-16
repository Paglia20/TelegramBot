"""Gumtree UK: si legge la pagina HTML dei risultati, ordinata per data.

    https://www.gumtree.com/search?search_category=all&q=<parola>&sort=date

Dentro la pagina c'è un blocco di dati "listListingDetails" (lo usa il sito per le statistiche)
con id, titolo, prezzo, luogo ed età dell'annuncio ("6 days", "2 hours").
Da lì prendiamo i dati; dalle schede HTML (data-q="search-result") prendiamo link e foto.

Limiti:
- la data è solo un'età approssimata, e su Gumtree un annuncio "ripubblicato" torna giovane;
- Gumtree Australia risponde con una "Browser Challenge" (anti-bot): non la usiamo.
"""

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from selectolax.lexbor import LexborHTMLParser as HTMLParser

import config
from models import Listing
from sources.base import SourceError
from sources.common import KeywordSource, make_client, require_readable

BASE = "https://www.gumtree.com"
SEARCH = f"{BASE}/search"
_AGE = re.compile(r"(\d+)\s*(sec|min|hour|hr|day|week|month|year)", re.I)
_UNITS = {"sec": 1, "min": 60, "hour": 3600, "hr": 3600, "day": 86400, "week": 7 * 86400,
          "month": 30 * 86400, "year": 365 * 86400}


def parse_age(text: str, now: Optional[datetime] = None) -> tuple:
    """"6 days" -> (data stimata, precisa_all_ora?). Testo sconosciuto -> (None, False)."""
    now = now or datetime.now(timezone.utc)
    text = (text or "").strip().lower()
    if text in ("just now", "now", "today"):
        return now, text != "today"
    m = _AGE.search(text)
    if not m:
        return None, False
    unit = m.group(2).lower()
    seconds = int(m.group(1)) * _UNITS[unit]
    return now - timedelta(seconds=seconds), unit in ("sec", "min", "hour", "hr")


def _details(html: str) -> Optional[list]:
    """Legge l'elenco JSON "listListingDetails". None se manca (formato cambiato)."""
    key = '"listListingDetails":'
    i = html.find(key)
    if i < 0:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(html, i + len(key))
    except ValueError:
        return None
    return data if isinstance(data, list) else None


def _tiles(tree) -> dict:
    """id annuncio -> (link, foto) dalle schede HTML."""
    # Con zero risultati Gumtree riempie la pagina di annunci che non c'entrano ("Results from outside
    # your search"). Non sono risultati: contarli farebbe credere che il formato sia cambiato.
    for box in tree.css('[data-q="nearby-results"]'):
        box.decompose()
    result = {}
    for tile in tree.css('[data-q="search-result"]'):
        anchor = tile.css_first('a[data-q="search-result-anchor"]')
        href = anchor.attributes.get("href") if anchor else None
        if not href:
            continue
        ad_id = href.rstrip("/").rsplit("/", 1)[-1]
        img = tile.css_first("img")
        photo = (img.attributes.get("src") or img.attributes.get("data-src")) if img else None
        result[ad_id] = (BASE + href if href.startswith("/") else href, photo)
    return result


def parse_page(html: str, now: Optional[datetime] = None) -> tuple:
    """Ritorna (numero schede trovate, annunci letti, dati_presenti)."""
    tree = HTMLParser(html)
    tiles = _tiles(tree)
    details = _details(html)
    if details is None:
        return len(tiles), [], False
    listings = []
    for d in details:
        if not isinstance(d, dict):
            continue
        ad_id = str(d.get("id") or "")
        title = " ".join(str(d.get("name") or "").split())
        if not ad_id or not title or ad_id not in tiles:
            continue
        url, photo = tiles[ad_id]
        pennies = d.get("pricePennies")
        price = pennies / 100 if isinstance(pennies, (int, float)) and pennies > 0 else None
        created, precise = parse_age(str(d.get("age") or ""), now)
        listings.append(Listing(
            source="gumtree_uk",
            source_name="Gumtree UK",
            item_key=f"gumtree_uk:{ad_id}",
            title=title,
            url=url,
            price=price,
            currency="GBP" if price is not None else "",
            images=[photo] if photo else [],
            origin="gumtree_uk",
            origin_name="Gumtree UK",
            location_country="GB",
            location=str(d.get("location") or ""),
            created_at=created,
            date_known=precise,
        ))
    return len(tiles), listings, True


class GumtreeSource(KeywordSource):
    id = "gumtree_uk"
    name = "Gumtree UK"
    group = "gumtree_uk"
    quota_group = None
    country = "GB"

    def __init__(self, client=None):
        super().__init__(client or make_client(
            accept="text/html,application/xhtml+xml", language="en-GB,en;q=0.9", parallel=1), parallel=1)

    async def _search(self, term: str) -> list:
        html = await self.get(SEARCH, {"search_category": "all", "q": term, "sort": "date"}, as_json=False)
        if "<html" not in html[:2000].lower():
            raise SourceError("Gumtree UK: la risposta non è una pagina HTML")
        count, listings, has_data = parse_page(html)
        if not has_data:
            raise SourceError("Gumtree UK: manca l'elenco annunci nella pagina, formato cambiato o accesso bloccato")
        require_readable(self.name, count, listings)
        return listings


def create() -> list:
    return [GumtreeSource()] if config.GUMTREE_UK_ENABLED else []
