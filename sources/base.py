from abc import ABC, abstractmethod
from typing import Optional

from models import FetchResult


class SourceError(Exception):
    pass


class QuotaExceeded(SourceError):
    def __init__(self, message: str, retry_after: float, status: int = 0):
        super().__init__(message)
        self.retry_after = retry_after
        self.status = status  # codice HTTP del rifiuto (403, 429), 0 se non c'è


class Source(ABC):
    """Interfaccia comune di tutte le fonti.

    id: identificativo unico ("EBAY_IT", "subito").
    name: nome mostrato all'utente.
    group: le fonti dello stesso gruppo vengono interrogate insieme, con lo stesso ritmo.
    quota_group: le fonti che condividono una quota giornaliera ("ebay"), oppure None.
    country: paese, per la dashboard.
    timeout: tempo massimo per un fetch completo, in secondi.
    by_keyword: True se il sito fa una ricerca per parola, e quindi ha search_extra(term).
    """
    id: str
    name: str
    group: str = "default"
    quota_group: Optional[str] = None
    country: str = ""
    timeout: float = 50.0
    by_keyword: bool = False

    @abstractmethod
    def requests_per_cycle(self, keywords: list) -> int:
        ...

    @abstractmethod
    async def fetch(self, keywords: list) -> FetchResult:
        ...
