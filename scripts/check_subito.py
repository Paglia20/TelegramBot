"""Prova a mano la fonte Subito.it, senza bot e senza Telegram.

Uso: python scripts/check_subito.py "ferrari f40"
Fa una ricerca vera, mostra i primi annunci, poi un controllo delle novità.
"""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))  # il codice del bot sta in src/

from models import Keyword
from matching import normalize
from sources import SourceError
from sources.subito import SubitoSource, make_client


async def main(term: str):
    async with make_client() as client:
        src = SubitoSource(client)
        kw = [Keyword(1, term, normalize(term), 0)]
        t0 = time.monotonic()
        try:
            first = await src.fetch(kw)
        except SourceError as exc:
            print(f"Errore: {exc}")
            return
        print(f"Lista: {len(first.listings)} annunci, {first.requests} richiesta, {time.monotonic() - t0:.2f} s\n")
        for item in first.listings[:5]:
            when = item.created_at.astimezone().strftime("%d/%m %H:%M") if item.created_at else "?"
            print(f"- {item.title} | {item.price_text} | {item.location} | {when}\n  {item.url}")
        t0 = time.monotonic()
        second = await src.fetch(kw)
        print(f"\nControllo novità: {len(second.listings)} annunci nuovi, {second.requests} richiesta, "
              f"{time.monotonic() - t0:.2f} s")


if __name__ == "__main__":
    asyncio.run(main(" ".join(sys.argv[1:]) or "ferrari f40"))
