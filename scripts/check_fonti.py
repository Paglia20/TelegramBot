"""Prova a mano le nuove fonti, senza bot e senza Telegram.

Uso:
  python scripts/check_fonti.py "ferrari f40"              (tutte le nuove fonti)
  python scripts/check_fonti.py "ferrari f40" olx          (solo una)
Fonti: marktplaats, 2dehands, olx, kleinanzeigen, gumtree, willhaben, ricardo, catawiki, vinted,
bazos, aukro, sbazar, ferrarichat, ferrarista, ferrarichat_ads. Per eBay usa scripts/check_ebay.py.
Fa una ricerca vera per fonte e mostra i primi annunci letti.
"""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))  # il codice del bot sta in src/

from matching import contains_phrase, normalize
from models import Keyword
from notifier import published_text
from sources import SourceError
from sources.base import QuotaExceeded
from sources.aukro import AukroSource
from sources.bazos import BazosSource
from sources.catawiki import CatawikiSource
from sources.ferrarichat_ads import FerrariChatAdsSource
from sources.forum import ForumSource
from sources.gumtree import GumtreeSource
from sources.kleinanzeigen import KleinanzeigenSource
from sources.marktplaats import MarktplaatsSource
from sources.olx import OlxSource
from sources.ricardo import RicardoSource
from sources.sbazar import SbazarSource
from sources.vinted import VintedSource
from sources.willhaben import WillhabenSource

BUILDERS = {
    "marktplaats": lambda: MarktplaatsSource("marktplaats"),
    "2dehands": lambda: MarktplaatsSource("2dehands"),
    "olx": OlxSource,
    "kleinanzeigen": KleinanzeigenSource,
    "gumtree": GumtreeSource,
    "willhaben": WillhabenSource,
    "ricardo": RicardoSource,
    "catawiki": CatawikiSource,
    "vinted": VintedSource,
    "bazos": BazosSource,
    "aukro": AukroSource,
    "sbazar": SbazarSource,
    "ferrarichat": lambda: ForumSource("ferrarichat"),
    "ferrarista": lambda: ForumSource("ferrarista"),
    "ferrarichat_ads": FerrariChatAdsSource,
}


async def check(key: str, term: str):
    src = BUILDERS[key]()
    print(f"\n=== {src.name} ===")
    t0 = time.monotonic()
    try:
        # fetch e non _search: i forum leggono le sezioni intere, non una parola
        listings = (await src.fetch([Keyword(1, term, normalize(term), 0.0)])).listings
    except QuotaExceeded as exc:
        print(f"BLOCCATO: {exc}")
        return
    except SourceError as exc:
        print(f"Errore: {exc}")
        return
    except Exception as exc:  # rete, timeout...
        print(f"Errore di rete: {type(exc).__name__}: {exc}")
        return
    finally:
        await src.client.aclose()
    print(f"{len(listings)} annunci in {time.monotonic() - t0:.2f} s")
    if isinstance(src, ForumSource):  # i forum danno le sezioni intere: mostra solo ciò che interessa
        listings = [x for x in listings if contains_phrase(term, x.title, x.text)]
        print(f"{len(listings)} contengono {term!r} nel titolo o nel testo")
    for item in listings[:5]:
        when = published_text(item) or "data non fornita dal sito"
        print(f"- {item.title} | {item.price_text} | {item.location} | {when}\n  {item.url}")


async def main():
    term = sys.argv[1] if len(sys.argv) > 1 else "ferrari f40"
    keys = sys.argv[2:] or list(BUILDERS)
    for key in keys:
        if key not in BUILDERS:
            print(f"Fonte sconosciuta: {key}. Scegli tra: {', '.join(BUILDERS)}")
            continue
        await check(key, term)


if __name__ == "__main__":
    asyncio.run(main())
