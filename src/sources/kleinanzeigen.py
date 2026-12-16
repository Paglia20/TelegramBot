"""Kleinanzeigen.de: nessun JSON pubblico, si legge la pagina HTML dei risultati.

    https://www.kleinanzeigen.de/s-sortierung:neueste/<parola-con-trattini>/k0

È il primo caso di parsing HTML del progetto. Le classi CSS del sito sono "Tailwind"
(nomi come "flex justify-between p-medium") e cambiano spesso, quindi non le usiamo.
Ci appoggiamo a cose più stabili:
- ogni annuncio è un <article data-adid="..." data-href="...">;
- dentro c'è un blocco JSON-LD (schema.org) con titolo e foto;
- data, prezzo e luogo si leggono dal testo con espressioni regolari
  ("Heute, 15:49", "12 € VB", "91757 Treuchtlingen").

L'app di Kleinanzeigen ha un'API, ma usa credenziali dell'app: non la usiamo.
Il sito è protetto da Akamai Bot Manager: se risponde 403 ci fermiamo e avvisiamo.
"""

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import quote

from selectolax.lexbor import LexborHTMLParser as HTMLParser

import config
from models import Listing
from sources.base import SourceError
from sources.common import KeywordSource, make_client, require_readable

BASE = "https://www.kleinanzeigen.de"
try:
    from zoneinfo import ZoneInfo
    _BERLIN = ZoneInfo("Europe/Berlin")
except Exception:  # sistema senza database dei fusi orari
    _BERLIN = timezone(timedelta(hours=1))
_DATE = re.compile(r"\b(Heute|Gestern),\s*(\d{1,2}):(\d{2})|\b(\d{2})\.(\d{2})\.(\d{4})\b")
_PRICE = re.compile(r"(\d{1,3}(?:\.\d{3})*|\d+)(?:,(\d{2}))?\s*€")
_PLACE = re.compile(r"\b\d{5}\s+[^\n|]+")


def search_url(term: str, page: int = 1) -> str:
    slug = "-".join(term.lower().split())
    seite = f"seite:{page}/" if page > 1 else ""
    return f"{BASE}/s-sortierung:neueste/{seite}{quote(slug, safe='-')}/k0"


def parse_date(text: str, now: Optional[datetime] = None) -> Optional[datetime]:
    now = (now or datetime.now(_BERLIN)).astimezone(_BERLIN)
    m = _DATE.search(text)
    if not m:
        return None
    if m.group(1):
        day = now if m.group(1) == "Heute" else now - timedelta(days=1)
        return day.replace(hour=int(m.group(2)), minute=int(m.group(3)), second=0, microsecond=0)
    try:
        return datetime(int(m.group(6)), int(m.group(5)), int(m.group(4)), tzinfo=_BERLIN)
    except ValueError:
        return None


def parse_price(text: str) -> Optional[float]:
    m = _PRICE.search(text)
    if not m:
        return None
    whole = m.group(1).replace(".", "")
    cents = m.group(2) or "00"
    return float(f"{whole}.{cents}")


def _ld(article) -> dict:
    node = article.css_first('script[type="application/ld+json"]')
    if not node:
        return {}
    try:
        data = json.loads(node.text())
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def parse_page(html: str, now: Optional[datetime] = None) -> tuple:
    tree = HTMLParser(html)
    articles = tree.css("article[data-adid]")
    listings = []
    for art in articles:
        ad_id = art.attributes.get("data-adid")
        href = art.attributes.get("data-href")
        ld = _ld(art)
        title = ld.get("title")
        if not title:
            heading = art.css_first("h2") or art.css_first("a[href*='/s-anzeige/']")
            title = heading.text(strip=True) if heading else ""
        if not ad_id or not href or not title:
            continue
        for script in art.css("script"):
            script.decompose()
        text = art.text(separator="\n")
        place = _PLACE.search(text)
        image = ld.get("contentUrl")
        listings.append(Listing(
            source="kleinanzeigen",
            source_name="Kleinanzeigen.de",
            item_key=f"kleinanzeigen:{ad_id}",
            title=" ".join(title.split()),
            url=BASE + href if href.startswith("/") else href,
            price=(price := parse_price(text)),
            currency="EUR" if price is not None else "",
            images=[image] if image else [],
            origin="kleinanzeigen",
            origin_name="Kleinanzeigen.de",
            location_country="DE",
            location=" ".join(place.group(0).split()) if place else "",
            created_at=parse_date(text, now),
        ))
    return len(articles), listings


class KleinanzeigenSource(KeywordSource):
    id = "kleinanzeigen"
    name = "Kleinanzeigen.de"
    group = "kleinanzeigen"
    quota_group = None
    country = "DE"

    def __init__(self, client=None):
        super().__init__(client or make_client(
            accept="text/html,application/xhtml+xml", language="de-DE,de;q=0.9,en;q=0.5", parallel=1), parallel=1)

    paged = True

    async def _search(self, term: str, page: int = 1) -> list:
        html = await self.get(search_url(term, page), as_json=False)
        if "<html" not in html[:2000].lower():
            raise SourceError("Kleinanzeigen.de: la risposta non è una pagina HTML")
        count, listings = parse_page(html)
        require_readable(self.name, count, listings)
        if count == 0 and "data-adid" not in html and "keine Ergebnisse" not in html and "Keine Ergebnisse" not in html:
            # Pagina senza annunci e senza il messaggio "nessun risultato": formato cambiato o pagina di blocco.
            raise SourceError("Kleinanzeigen.de: nessun annuncio nella pagina, formato cambiato o accesso bloccato")
        return listings


def create() -> list:
    return [KleinanzeigenSource()] if config.KLEINANZEIGEN_ENABLED else []
