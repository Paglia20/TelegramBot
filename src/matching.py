import hashlib
import re
import unicodedata
from typing import Callable, Iterable, Optional

import config
from models import Keyword

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_ALPHA_DIGIT = re.compile(r"(?<=[a-z])(?=[0-9])|(?<=[0-9])(?=[a-z])")
_MAX_WINDOW = 6


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = _NON_ALNUM.sub(" ", text)
    text = _ALPHA_DIGIT.sub(" ", text)
    return " ".join(text.split())


class _Title:
    __slots__ = ("tokens", "windows")

    def __init__(self, title: str):
        tokens = normalize(title).split()
        self.tokens = set(tokens)
        self.windows = set()
        for i in range(len(tokens)):
            joined = ""
            for j in range(i, min(i + _MAX_WINDOW, len(tokens))):
                joined += tokens[j]
                self.windows.add(joined)


def _term_matches(norm_term: str, title: _Title) -> bool:
    parts = norm_term.split()
    if not parts:
        return False
    if all(p in title.tokens for p in parts):
        return True
    return "".join(parts) in title.windows


def contains_phrase(term: str, title: str, text: str = "") -> bool:
    """Vero se ogni parola di term compare nel titolo o nel testo, scritta di seguito.

    Più severo del confronto sul solo titolo: in un testo lungo "F40" non deve scattare per una "f"
    in un punto e un "40" in un altro.
    """
    words = ["".join(normalize(w).split()) for w in term.split()]
    words = [w for w in words if w]
    if not words:
        return False
    if _term_matches(normalize(term), _Title(title)):
        return True
    windows = _Title(title).windows | _Title(text).windows if text else set()
    return all(w in windows for w in words)


def price_allowed(kw: Keyword, item) -> bool:
    """Vero se il prezzo rispetta i limiti della parola. Nel dubbio sì: meglio un avviso in più che un affare perso."""
    rate = config.EURO_RATES.get(item.currency or "EUR")
    if item.price is None or not rate:
        return True
    euro = item.price / rate
    if kw.price_max is not None and euro > kw.price_max:
        return False
    # Un'asta parte bassa e sale: il minimo non dice ancora niente.
    return kw.price_min is None or item.is_auction or euro >= kw.price_min


# Escludere queste parole spegnerebbe quasi tutto: non si propongono.
_SMALL_WORDS = set("per con del della dei delle dal dalla gli una uno non the and for with von und mit der die das pour avec les des".split())


def exclusion_choices(title: str, keywords: Iterable[Keyword]) -> list:
    """Parole di un titolo che ha senso escludere: niente numeri, parole corte o parole che stai cercando."""
    searched = [_Title(k.term) for k in keywords]
    found = {}
    for raw in title.split():
        word = raw.strip(".,;:!?()[]{}<>\"'*/|+-_#&\u00ab\u00bb\u201c\u201d\u2018\u2019")
        norm = normalize(word)
        if sum(c.isalpha() for c in norm) < 3 or norm in _SMALL_WORDS or len(word) > 30:
            continue
        if not any(_term_matches(norm, s) for s in searched):
            found.setdefault(norm, word)
    return list(found.values())


class Matcher:
    def __init__(self, keywords: Iterable[Keyword], excludes: Iterable[str],
                 unit_of: Optional[Callable[[str], str]] = None, sale_words: Iterable[str] = (),
                 sale_units: Iterable[str] = ()):
        self.sale_words = [n for n in map(normalize, sale_words) if n]
        self.sale_units = set(sale_units)
        self.unit_of = unit_of or (lambda source: source)
        self.keywords = sorted(keywords, key=lambda k: len(k.norm), reverse=True)
        self.excludes = [normalize(e) for e in excludes if normalize(e)]

    def match(self, title: str) -> Optional[Keyword]:
        parsed = _Title(title)
        for word in self.excludes:
            if _term_matches(word, parsed):
                return None
        for kw in self.keywords:
            if _term_matches(kw.norm, parsed):
                return kw
        return None

    def looks_for_sale(self, item) -> bool:
        """Vero se l'annuncio contiene una parola di vendita, o se per la sua fonte non serve."""
        if not self.sale_words or self.unit_of(item.source) not in self.sale_units:
            return True
        text = f" {normalize(item.context or item.title)} "
        return any(f" {word} " in text for word in self.sale_words)

    def match_item(self, item, any_price: bool = False) -> Optional[Keyword]:
        """Come match, ma rispetta le fonti e i limiti di prezzo di ogni parola (any_price li ignora).

        Per i forum guarda anche il testo del post. Le esclusioni valgono sul titolo.
        """
        if self.excluded_by(item.title) or not self.looks_for_sale(item):
            return None
        unit, parsed = self.unit_of(item.source), _Title(item.title)
        usable = [kw for kw in self.keywords if kw.covers(unit) and (any_price or price_allowed(kw, item))]
        for kw in usable:
            if _term_matches(kw.norm, parsed):
                return kw
        if not item.text:
            return None
        return next((kw for kw in usable if contains_phrase(kw.term, item.title, item.text)), None)

    def words_for(self, item, sale: bool = True) -> list:
        """Tutte le parole con cui un annuncio corrisponde, dalla più precisa. La prima è quella di match_item.

        sale=False salta il controllo delle parole di vendita: serve per gli annunci già accettati.
        """
        if self.excluded_by(item.title) or (sale and not self.looks_for_sale(item)):
            return []
        unit, parsed = self.unit_of(item.source), _Title(item.title)
        usable = [kw for kw in self.keywords if kw.covers(unit) and price_allowed(kw, item)]
        in_title = [kw.term for kw in usable if _term_matches(kw.norm, parsed)]
        return in_title + [kw.term for kw in usable if item.text and kw.term not in in_title
                           and contains_phrase(kw.term, item.title, item.text)]

    def excluded_by(self, title: str) -> Optional[str]:
        parsed = _Title(title)
        for word in self.excludes:
            if _term_matches(word, parsed):
                return word
        return None


def split_terms(text: str) -> list:
    return [t.strip() for t in re.split(r"[,\n;]+", text) if t.strip()]


def fingerprint(seller: str, title: str) -> str:
    raw = f"{seller.casefold().strip()}|{normalize(title)}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]
