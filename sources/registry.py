"""Costruisce le fonti attive leggendo config.py.

Per aggiungere un sito: scrivere sources/<sito>.py con una funzione create()
che restituisce una lista di Source, poi aggiungerla qui sotto.
"""

import logging
from dataclasses import dataclass, field
from typing import Optional

import httpx

import config
from sources import (aukro, bazos, catawiki, ferrarichat_ads, forum, gumtree, kleinanzeigen, marktplaats, olx, ricardo, sbazar,
                     subito, vinted, willhaben)
from sources.ebay import EbayAuth, EbaySource

log = logging.getLogger(__name__)


@dataclass
class BuiltSources:
    sources: dict
    clients: list = field(default_factory=list)
    ebay_auth: Optional[EbayAuth] = None
    ebay_missing_credentials: bool = False


def ebay_group_of(market_id: str) -> str:
    for group, info in config.EBAY_GROUPS.items():
        if market_id in info["markets"]:
            return group
    return list(config.EBAY_GROUPS)[-1] if config.EBAY_GROUPS else "ebay"


def build_ebay(client: httpx.AsyncClient):
    if not (config.EBAY_CLIENT_ID and config.EBAY_CLIENT_SECRET):
        log.warning("EBAY_CLIENT_ID o EBAY_CLIENT_SECRET mancanti: eBay resta spento")
        return [], None
    auth = EbayAuth(client, config.EBAY_CLIENT_ID, config.EBAY_CLIENT_SECRET)
    return [EbaySource(mid, auth, client, group=ebay_group_of(mid)) for mid in config.EBAY_MARKETS], auth


def build_sources(ebay_client: httpx.AsyncClient) -> BuiltSources:
    built = BuiltSources(sources={})
    ebay_sources, auth = build_ebay(ebay_client)
    built.ebay_auth = auth
    built.ebay_missing_credentials = auth is None
    for src in ebay_sources:
        built.sources[src.id] = src
    for module in (subito, marktplaats, olx, kleinanzeigen, gumtree, willhaben, ricardo, catawiki, vinted,
                   bazos, aukro, sbazar, forum, ferrarichat_ads):
        for src in module.create():
            built.sources[src.id] = src
            built.clients.append(src.client)
    return built
