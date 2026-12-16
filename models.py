from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass
class Listing:
    source: str
    source_name: str
    item_key: str
    title: str
    url: str
    price: Optional[float] = None
    currency: str = ""
    is_auction: bool = False
    bid_count: int = 0
    images: list = field(default_factory=list)
    seller: str = ""
    origin: str = ""
    origin_name: str = ""
    location_country: str = ""
    created_at: Optional[datetime] = None
    location: str = ""
    # False quando il sito non dà la data vera (Marktplaats): created_at è solo "quando l'abbiamo visto".
    date_known: bool = True
    # Solo per i forum: text = testo in cui cercare le parole, excerpt = testo da mostrare,
    # header = titolo del messaggio se non è un annuncio nuovo ("2 risposte nuove").
    text: str = ""
    excerpt: str = ""
    header: str = ""
    # Solo per i forum: titolo e primo post senza l'etichetta della sezione, dove si cercano le parole di vendita.
    context: str = ""

    @property
    def price_text(self) -> str:
        if self.price is None:
            return "n.d."
        amount = f"{self.price:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        text = f"{amount} {self.currency}".strip()
        if self.is_auction:
            text += f" (asta, {self.bid_count} offerte)"
        return text


@dataclass
class FetchResult:
    listings: list
    requests: int


@dataclass
class Keyword:
    id: int
    term: str
    norm: str
    created_at: float
    # Dove cercarla: None = tutte le fonti, altrimenti le voci della lista di priorità ("ebay", "subito"...).
    units: Optional[tuple] = None
    # Ultima volta in cui la ricerca è stata estesa ad altre fonti: lì gli annunci di prima non sono novità.
    since: float = 0.0
    # Limiti di prezzo in euro, facoltativi.
    price_min: Optional[float] = None
    price_max: Optional[float] = None

    def covers(self, unit: str) -> bool:
        return self.units is None or unit in self.units
