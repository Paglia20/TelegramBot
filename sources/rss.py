"""Lettura di un feed RSS. Usato da Bazoš (sources/bazos.py) e dai forum (sources/forum.py)."""

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Optional

from sources.base import SourceError

_CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"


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
                              node.findtext(_CONTENT) or node.findtext("description") or "", date))
    return items
