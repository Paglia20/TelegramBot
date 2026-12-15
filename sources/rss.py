"""Forum letti via RSS (FerrariChat, Ferrarista.club). Quali feed seguire si decide in config.RSS_SITES.

Differenza dai siti di annunci: non si cerca una parola, si legge la sezione "vendite" intera e poi
il monitor confronta i titoli. Quindi le richieste dipendono dal numero di feed, non di parole.
Non c'è un prezzo strutturato: nel messaggio compare "n.d.".

Data: su Ferrarista è quella di apertura. Su FerrariChat è quella dell'ultima risposta, quindi una
vecchia discussione commentata oggi sembrerebbe nuova: lì guardiamo il numero della discussione, che
cresce sempre. È nuova solo se il numero è più alto di tutti quelli già visti.
"""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional

import config
from models import FetchResult, Listing
from sources.base import SourceError
from sources.common import FirstSeenClock, KeywordSource, make_client, require_readable

_THREAD = re.compile(r"(?:\.|/topic/)(\d+)(?:-[^/]*)?/?$")


@dataclass
class FeedItem:
    title: str
    link: str
    description: str = ""
    date: Optional[datetime] = None


def parse_feed(name: str, text: str) -> list:
    if "<!DOCTYPE" in text[:500] or "<!ENTITY" in text[:2000]:
        raise SourceError(f"{name}: al posto del feed è arrivata una pagina web, probabile accesso bloccato")
    try:
        root = ET.fromstring(text.strip().encode())
    except ET.ParseError as exc:
        raise SourceError(f"{name}: feed RSS non leggibile ({exc})")
    items = []
    for node in root.iter("item"):
        try:
            date = parsedate_to_datetime(node.findtext("pubDate") or "")
        except ValueError:
            date = None
        items.append(FeedItem(" ".join((node.findtext("title") or "").split()), (node.findtext("link") or "").strip(),
                              node.findtext("description") or "", date))
    return items


class ForumSource(KeywordSource):
    def __init__(self, site: str, client=None):
        info = config.RSS_SITES[site]
        self.id = self.group = site
        self.name = info["name"]
        self.country = info["country"]
        self.feeds = info["feeds"]
        self.date_is_activity = info["date_is_activity"]
        self._highest: dict = {}
        self._new_since: dict = {}
        super().__init__(client or make_client(accept="application/rss+xml,application/xml", parallel=1), parallel=1)

    def requests_per_cycle(self, keywords: list) -> int:
        return len(self.feeds) if keywords else 0

    async def fetch(self, keywords: list) -> FetchResult:
        # Riusa lo scaglionamento e la gestione errori di KeywordSource, con i feed al posto delle parole.
        return await super().fetch([_Feed(f["url"]) for f in self.feeds])

    def _first_seen(self, url: str, ids: list) -> dict:
        highest = self._highest.get(url)
        now = datetime.now(timezone.utc)
        dates = {}
        for thread_id in ids:
            if highest is not None and thread_id > highest:
                self._new_since.setdefault(thread_id, now)
            dates[thread_id] = self._new_since.get(thread_id, FirstSeenClock.OLD)
        self._highest[url] = max([highest or 0, *ids])
        return dates

    async def _search(self, url: str) -> list:
        items = parse_feed(self.name, await self.get(url, as_json=False))
        label = next(f["label"] for f in self.feeds if f["url"] == url)
        found = [(int(m.group(1)), item) for item in items if item.title and (m := _THREAD.search(item.link))]
        dates = self._first_seen(url, [i for i, _ in found]) if self.date_is_activity else {}
        listings = [Listing(
            source=self.id, source_name=self.name, item_key=f"{self.id}:{thread_id}",
            title=f"{item.title} [{label}]", url=item.link, origin=self.id, origin_name=self.name,
            created_at=dates.get(thread_id, item.date), date_known=not self.date_is_activity,
        ) for thread_id, item in found]
        require_readable(self.name, len(items), listings)
        return listings


@dataclass
class _Feed:
    term: str


def create() -> list:
    return [ForumSource(site) for site, info in config.RSS_SITES.items() if info["enabled"]]
