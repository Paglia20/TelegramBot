import dataclasses
import hashlib
import json
import logging
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import config
from matching import normalize
from models import Keyword, Listing

LEGACY_MARKETS = ("EBAY_IT", "EBAY_DE", "EBAY_CH", "EBAY_FR", "EBAY_BE", "EBAY_NL", "EBAY_US")

log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS keywords (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    term TEXT NOT NULL,
    norm TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS excludes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    term TEXT NOT NULL,
    norm TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS always (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    term TEXT NOT NULL,
    norm TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS seen (
    item_key TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    source TEXT NOT NULL,
    origin TEXT,
    markets TEXT NOT NULL,
    title TEXT NOT NULL,
    price REAL,
    currency TEXT,
    url TEXT NOT NULL,
    keyword TEXT NOT NULL,
    dup_of TEXT,
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_seen_fp ON seen(fingerprint, first_seen);
-- Tutte le parole con cui un annuncio corrisponde. seen.keyword è solo quella che lo ha fatto trovare.
CREATE TABLE IF NOT EXISTS seen_words (
    item_key TEXT NOT NULL,
    keyword TEXT NOT NULL,
    PRIMARY KEY (item_key, keyword)
);
CREATE INDEX IF NOT EXISTS idx_seen_words ON seen_words(keyword);
CREATE TRIGGER IF NOT EXISTS seen_words_gone AFTER DELETE ON seen
BEGIN DELETE FROM seen_words WHERE item_key = old.item_key; END;
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    chat_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    added_at REAL NOT NULL,
    invited_by INTEGER
);
CREATE TABLE IF NOT EXISTS invites (
    token_hash TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    created_by INTEGER
);
CREATE TABLE IF NOT EXISTS saved (
    user_id INTEGER NOT NULL,
    item_key TEXT NOT NULL,
    saved_at REAL NOT NULL,
    PRIMARY KEY (user_id, item_key)
);
CREATE TABLE IF NOT EXISTS outbox (
    item_key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    keyword TEXT NOT NULL,
    payload TEXT NOT NULL,
    old_price REAL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_try REAL NOT NULL,
    created_at REAL NOT NULL,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS api_usage (
    day TEXT PRIMARY KEY,
    calls INTEGER NOT NULL
);
"""


# Valore di dup_of per gli annunci fuori dai limiti di prezzo: ricordati, ma mai notificati né mostrati.
OUT_OF_PRICE = "prezzo"
# Le parole di un annuncio in una riga sola. {} è il nome della tabella esterna.
WORDS_OF = "(SELECT group_concat(w.keyword, ', ') FROM seen_words w WHERE w.item_key = {}.item_key)"
# Annunci che Clear Database può cancellare: non quelli salvati, né quelli che aspettano ancora di essere inviati.
_CLEARABLE = ("item_key NOT IN (SELECT item_key FROM saved) "
              "AND item_key NOT IN (SELECT item_key FROM outbox)")
BACKUPS_KEPT = 3


def item_code(item_key: str) -> str:
    """Codice corto di un annuncio per i pulsanti: Telegram accetta al massimo 64 byte."""
    return hashlib.sha256(item_key.encode()).hexdigest()[:16]


class Storage:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(_SCHEMA)
        columns = {r["name"] for r in self.db.execute("PRAGMA table_info(seen)")}
        if "image" not in columns:
            self.db.execute("ALTER TABLE seen ADD COLUMN image TEXT")
        # La prima versione di Clear Database lasciava una riga vuota per ogni annuncio cancellato.
        self.db.execute("DELETE FROM seen WHERE dup_of='svuotato'")
        self.db.execute("INSERT OR IGNORE INTO seen_words SELECT item_key, keyword FROM seen")
        columns = {r["name"] for r in self.db.execute("PRAGMA table_info(keywords)")}
        for name, kind in (("sources", "TEXT"), ("since", "REAL"), ("price_min", "REAL"), ("price_max", "REAL")):
            if name not in columns:
                self.db.execute(f"ALTER TABLE keywords ADD COLUMN {name} {kind}")
        if not self._get("always_ready", False):  # prima volta: lista già pronta, poi decide l'utente
            # Per poche ore del 16/12/2026 questa tabella conteneva le parole del filtro di vendita.
            for term in config.SALE_WORDS:
                self._remove_term("always", term)
            for term in config.ALWAYS_WORDS:
                self._add_term("always", term)
            self._set("always_units", None)
            self._set("always_ready", True)
        self.db.create_function("item_code", 1, item_code, deterministic=True)

    def close(self):
        self.db.close()

    def _get(self, key: str, default):
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def _set(self, key: str, value):
        self.db.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )

    @property
    def interval(self) -> int:
        return int(self._get("interval", config.DEFAULT_INTERVAL_SECONDS))

    @interval.setter
    def interval(self, seconds: int):
        """Timer generale (/timer): vale per eBay e sostituisce le scelte fatte sui singoli gruppi eBay."""
        self._set("interval", int(seconds))
        kept = {g: s for g, s in self._get("group_intervals", {}).items() if g in config.GROUP_INTERVALS}
        self._set("group_intervals", kept)

    def group_interval(self, group: str) -> Optional[int]:
        """Frequenza scelta dall'utente per un gruppo di fonti, None se non l'ha cambiata."""
        return self._get("group_intervals", {}).get(group)

    @property
    def windows(self) -> dict:
        """Fonte -> finestra di recupero in secondi (0 = senza limite). Chi manca usa quella predefinita."""
        return self._get("windows", {})

    def set_window(self, unit: str, seconds: Optional[int]):
        windows = {u: s for u, s in self.windows.items() if u != unit}
        self._set("windows", windows if seconds is None else {**windows, unit: int(seconds)})

    @property
    def window_done(self) -> list:
        """Ricerche ("fonte|parola") di cui sono già state lette le pagine vecchie."""
        return self._get("window_done", [])

    @window_done.setter
    def window_done(self, keys: list):
        self._set("window_done", list(keys))

    def group_memory(self, group: str) -> list:
        """Fonti che erano accese quando il gruppo è stato spento tutto insieme."""
        return self._get("group_memory", {}).get(group, [])

    def remember_group(self, group: str, source_ids: list):
        self._set("group_memory", {**self._get("group_memory", {}), group: source_ids})

    def set_group_interval(self, group: str, seconds: int):
        self._set("group_intervals", {**self._get("group_intervals", {}), group: int(seconds)})

    @property
    def source_order(self) -> list:
        """Priorità delle fonti scelta dall'utente. Vuota = ordine di config.SOURCE_PRIORITY."""
        return self._get("source_order", [])

    @source_order.setter
    def source_order(self, units: list):
        self._set("source_order", list(units))

    @property
    def last_active(self) -> float:
        """Ultima volta in cui un ciclo di controllo è terminato."""
        return float(self._get("last_active", 0) or 0)

    def mark_active(self):
        self._set("last_active", time.time())

    @property
    def paused(self) -> bool:
        return bool(self._get("paused", False))

    @paused.setter
    def paused(self, value: bool):
        self._set("paused", bool(value))

    def _disabled_markets(self) -> list:
        disabled = self._get("disabled_markets", None)
        if disabled is None:
            legacy = self._get("enabled_markets", None)
            disabled = [m for m in LEGACY_MARKETS if legacy is not None and m not in legacy]
            self._set("disabled_markets", disabled)
            self.db.execute("DELETE FROM settings WHERE key='enabled_markets'")
        return disabled

    @property
    def enabled_markets(self) -> list:
        disabled = set(self._disabled_markets())
        return [m for m in config.EBAY_MARKETS if m not in disabled]

    def disabled_sources(self) -> set:
        """Fonti spente dall'utente. Vale per i mercati eBay e per le altre fonti (stesso elenco)."""
        return set(self._disabled_markets())

    def is_enabled(self, source_id: str) -> bool:
        return source_id not in self.disabled_sources()

    def toggle_market(self, market_id: str) -> bool:
        disabled = set(self._disabled_markets())
        if market_id in disabled:
            disabled.discard(market_id)
            enabled = True
        else:
            disabled.add(market_id)
            enabled = False
        self._set("disabled_markets", sorted(disabled))
        return enabled

    def _add_term(self, table: str, term: str) -> bool:
        term = " ".join(term.split())
        norm = normalize(term)
        if not norm:
            return False
        cur = self.db.execute(
            f"INSERT OR IGNORE INTO {table}(term, norm, created_at) VALUES(?, ?, ?)",
            (term, norm, time.time()),
        )
        return cur.rowcount > 0

    def _remove_term(self, table: str, term_or_id) -> Optional[str]:
        if isinstance(term_or_id, int):
            row = self.db.execute(f"SELECT term FROM {table} WHERE id=?", (term_or_id,)).fetchone()
            self.db.execute(f"DELETE FROM {table} WHERE id=?", (term_or_id,))
        else:
            norm = normalize(term_or_id)
            row = self.db.execute(f"SELECT term FROM {table} WHERE norm=?", (norm,)).fetchone()
            self.db.execute(f"DELETE FROM {table} WHERE norm=?", (norm,))
        return row["term"] if row else None

    def add_keyword(self, term: str, units: Optional[list] = None) -> bool:
        added = self._add_term("keywords", term)
        if added and units:
            self.db.execute("UPDATE keywords SET sources=? WHERE norm=?", (json.dumps(units), normalize(term)))
        return added

    def keyword(self, keyword_id: int) -> Optional[Keyword]:
        return next((k for k in self.keywords() if k.id == keyword_id), None)

    def set_keyword_units(self, keyword_id: int, units: Optional[list]):
        """Dove cercare una parola. units vuoto o None = tutte le fonti."""
        old, units = self.keyword(keyword_id), list(units or []) or None
        if old is None:
            return
        wider = old.units is not None and (units is None or set(units) - set(old.units))
        self.db.execute("UPDATE keywords SET sources=?, since=? WHERE id=?",
                        (json.dumps(units) if units else None, time.time() if wider else old.since, keyword_id))

    def set_keyword_prices(self, keyword_id: int, price_min: Optional[float], price_max: Optional[float]):
        self.db.execute("UPDATE keywords SET price_min=?, price_max=? WHERE id=?", (price_min, price_max, keyword_id))

    def remove_keyword(self, term_or_id) -> Optional[str]:
        return self._remove_term("keywords", term_or_id)

    def keywords(self) -> list:
        rows = self.db.execute("SELECT * FROM keywords ORDER BY id").fetchall()
        return [Keyword(r["id"], r["term"], r["norm"], r["created_at"],
                        tuple(json.loads(r["sources"])) if r["sources"] else None, r["since"] or 0.0,
                        r["price_min"], r["price_max"]) for r in rows]

    def add_exclude(self, term: str) -> bool:
        return self._add_term("excludes", term)

    def remove_exclude(self, term_or_id) -> Optional[str]:
        return self._remove_term("excludes", term_or_id)

    def excludes(self) -> list:
        return [(r["id"], r["term"]) for r in self.db.execute("SELECT id, term FROM excludes ORDER BY id")]

    # Parole perenni: ricerche in più, "parola chiave + perenne", nelle fonti scelte.

    def always(self) -> list:
        return [(r["id"], r["term"]) for r in self.db.execute("SELECT id, term FROM always ORDER BY id")]

    def add_always(self, term: str) -> bool:
        return self._add_term("always", term)

    def remove_always(self, term_or_id) -> Optional[str]:
        return self._remove_term("always", term_or_id)

    @property
    def always_units(self) -> Optional[list]:
        """Fonti in cui fare le ricerche in più. None = tutte, vuota = nessuna."""
        return self._get("always_units", None)

    @always_units.setter
    def always_units(self, units: Optional[list]):
        self._set("always_units", None if units is None else list(units))

    def get_seen(self, item_key: str):
        return self.db.execute("SELECT * FROM seen WHERE item_key=?", (item_key,)).fetchone()

    def find_fingerprint(self, fp: str, since: float) -> Optional[str]:
        row = self.db.execute(
            "SELECT item_key FROM seen WHERE fingerprint=? AND first_seen>=? AND dup_of IS NOT ? LIMIT 1",
            (fp, since, OUT_OF_PRICE)).fetchone()
        return row["item_key"] if row else None

    def insert_seen(self, listing: Listing, fp: str, keyword: str, dup_of: Optional[str] = None,
                    words: Optional[list] = None):
        now = time.time()
        self.db.execute(
            "INSERT OR IGNORE INTO seen(item_key, fingerprint, source, origin, markets, title, price, "
            "currency, url, keyword, dup_of, first_seen, last_seen, image) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                listing.item_key, fp, listing.source, listing.origin, listing.source, listing.title,
                listing.price, listing.currency, listing.url, keyword, dup_of, now, now,
                listing.images[0] if listing.images else None,
            ),
        )
        self.add_words(listing.item_key, [keyword, *(words or [])])

    def add_words(self, item_key: str, words: list):
        """Associa un annuncio già visto ad altre parole, oltre a quelle che ha già."""
        self.db.executemany("INSERT OR IGNORE INTO seen_words(item_key, keyword) "
                            "SELECT item_key, ? FROM seen WHERE item_key=?", [(word, item_key) for word in words])

    def seen_listings(self) -> list:
        """Gli annunci dello storico, con quello che serve per confrontarli con le parole."""
        rows = self.db.execute("SELECT item_key, source, title, url, price, currency FROM seen").fetchall()
        return [Listing(r["source"], r["source"], r["item_key"], r["title"], r["url"], price=r["price"],
                        currency=r["currency"]) for r in rows]

    def touch_seen(self, row, listing: Listing, new_price: Optional[float] = None):
        markets = set(row["markets"].split(","))
        markets.add(listing.source)
        price = new_price if new_price is not None else row["price"]
        self.db.execute(
            "UPDATE seen SET markets=?, last_seen=?, price=? WHERE item_key=?",
            (",".join(sorted(markets)), time.time(), price, row["item_key"]),
        )

    def now_notified(self, item_key: str, keyword: str):
        """Un annuncio prima fuori prezzo è rientrato nei limiti ed è stato notificato."""
        self.db.execute("UPDATE seen SET dup_of=NULL, keyword=?, first_seen=? WHERE item_key=? AND dup_of=?",
                        (keyword, time.time(), item_key, OUT_OF_PRICE))

    def prune_seen(self, days: int) -> int:
        """Toglie gli annunci vecchi dallo storico. Quelli salvati restano."""
        cutoff = time.time() - days * 86400
        return self.db.execute(
            "DELETE FROM seen WHERE last_seen<? AND item_key NOT IN (SELECT item_key FROM saved)", (cutoff,)).rowcount

    # Annunci salvati: ogni persona ha i suoi.

    def find_item(self, code: str):
        """Annuncio dal codice corto di un pulsante, None se non è più nello storico."""
        return self.db.execute("SELECT * FROM seen WHERE item_code(item_key)=?", (code,)).fetchone()

    def is_saved(self, user_id: int, item_key: str) -> bool:
        return self.db.execute("SELECT 1 FROM saved WHERE user_id=? AND item_key=?",
                               (user_id, item_key)).fetchone() is not None

    def set_saved(self, user_id: int, item_key: str, saved: bool):
        if saved:
            self.db.execute("INSERT OR IGNORE INTO saved(user_id, item_key, saved_at) VALUES(?,?,?)",
                            (user_id, item_key, time.time()))
        else:
            self.db.execute("DELETE FROM saved WHERE user_id=? AND item_key=?", (user_id, item_key))

    def saved_count(self, user_id: int) -> int:
        return self.db.execute("SELECT COUNT(*) FROM saved WHERE user_id=?", (user_id,)).fetchone()[0]

    def seen_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM seen").fetchone()[0]

    # Clear Database.

    def size_bytes(self) -> int:
        pages, size = (self.db.execute(f"PRAGMA {name}").fetchone()[0] for name in ("page_count", "page_size"))
        return pages * size

    def clearable_count(self) -> int:
        return self.db.execute(f"SELECT COUNT(*) FROM seen WHERE {_CLEARABLE}").fetchone()[0]

    def backup(self) -> Path:
        """Copia completa del database nella cartella backup, accanto all'originale. Tiene le ultime copie."""
        folder = self.path.parent / "backup"
        folder.mkdir(mode=0o700, exist_ok=True)
        target = folder / f"{self.path.stem}-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
        target.touch(mode=0o600)
        try:
            copy = sqlite3.connect(str(target))
            try:
                self.db.backup(copy)
                if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise sqlite3.DatabaseError("la copia di sicurezza non è leggibile")
            finally:
                copy.close()
        except Exception:
            target.unlink(missing_ok=True)
            raise
        for old in sorted(folder.glob(f"{self.path.stem}-[0-9]*.db"))[:-BACKUPS_KEPT]:
            old.unlink(missing_ok=True)
        return target

    def clear_history(self) -> int:
        """Svuota lo storico degli annunci, dopo un backup. Parole, salvati, persone e impostazioni restano.

        Gli annunci cancellati sono dimenticati del tutto, quindi possono arrivare di nuovo. Si passa sempre da
        Monitor.clear_history, che decide da quando ripartire. Se il backup non riesce solleva un errore e non cancella niente.
        """
        if not self.clearable_count():
            return 0
        self.backup()
        removed = self.db.execute(f"DELETE FROM seen WHERE {_CLEARABLE}").rowcount
        # Chi resta non deve far scartare come doppione una copia dello stesso annuncio.
        self.db.execute("UPDATE seen SET fingerprint=''")
        try:
            self.db.execute("VACUUM")  # restituisce lo spazio al disco
        except sqlite3.Error as exc:
            log.warning("Storico svuotato, ma lo spazio non è stato liberato: %s", exc)
        return removed

    def recent_notified(self, limit: int = 20) -> list:
        rows = self.db.execute(
            "SELECT title, price, currency, url, source, origin, first_seen, image, "
            f"{WORDS_OF.format('seen')} AS keyword FROM seen "
            "WHERE dup_of IS NULL ORDER BY first_seen DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def search_notified(self, keyword: Optional[str] = None, sources: Optional[list] = None,
                        price_min: Optional[float] = None, price_max: Optional[float] = None, limit: int = 50,
                        user_id: int = 0, only_saved: bool = False):
        """(totale, annunci più recenti) che rispettano i filtri. I prezzi si confrontano in euro.

        user_id: di chi sono i salvataggi (campo "saved"). only_saved: solo i suoi salvati, dall'ultimo salvato.
        """
        rates = [(c, r) for c, r in config.EURO_RATES.items()]
        euro = "price / CASE COALESCE(currency, 'EUR') " + "WHEN ? THEN ? " * len(rates) + "END"
        euro_args = [x for pair in rates for x in pair]
        where, args = (["saved_at IS NOT NULL"] if only_saved else ["dup_of IS NULL"]), []
        if keyword is not None:
            where.append("item_key IN (SELECT item_key FROM seen_words WHERE keyword = ?)")
            args.append(keyword)
        if sources is not None:
            where.append(f"source IN ({','.join('?' * len(sources))})")
            args += sources
        if price_min is not None:
            where.append("euro >= ?")
            args.append(price_min)
        if price_max is not None:
            where.append("euro <= ?")
            args.append(price_max)
        query = (f"FROM (SELECT seen.*, saved_at, {euro} AS euro FROM seen LEFT JOIN saved "
                 f"ON saved.item_key = seen.item_key AND user_id = ?) AS ads WHERE {' AND '.join(where)}")
        args = [*euro_args, user_id, *args]
        total = self.db.execute(f"SELECT COUNT(*) {query}", args).fetchone()[0]
        rows = self.db.execute(
            "SELECT item_code(item_key) AS code, title, price, currency, euro, url, source, first_seen, "
            f"{WORDS_OF.format('ads')} AS keyword, image, saved_at IS NOT NULL AS saved {query} "
            f"ORDER BY {'saved_at' if only_saved else 'first_seen'} DESC LIMIT ?", [*args, limit]).fetchall()
        return total, [dict(r) for r in rows]

    def notified_filters(self) -> tuple:
        """(parole, fonti) che hanno almeno un annuncio nello storico."""
        sources = self.db.execute("SELECT DISTINCT source FROM seen WHERE dup_of IS NULL")
        return list(self.keyword_counts()), [r["source"] for r in sources]

    def notification_stats(self, since: float) -> dict:
        row = self.db.execute(
            "SELECT "
            "SUM(CASE WHEN dup_of IS NULL THEN 1 ELSE 0 END) AS notified_total, "
            "SUM(CASE WHEN dup_of IS NULL AND first_seen >= ? THEN 1 ELSE 0 END) AS notified_today, "
            "SUM(CASE WHEN dup_of IS NOT NULL AND dup_of <> 'prezzo' AND first_seen >= ? THEN 1 ELSE 0 END) AS duplicates_today "
            "FROM seen",
            (since, since),
        ).fetchone()
        return {k: int(row[k] or 0) for k in ("notified_total", "notified_today", "duplicates_today")}

    def keyword_counts(self) -> dict:
        rows = self.db.execute(
            "SELECT seen_words.keyword, COUNT(*) AS n FROM seen_words JOIN seen USING(item_key) "
            "WHERE dup_of IS NULL GROUP BY seen_words.keyword"
        ).fetchall()
        return {r["keyword"]: r["n"] for r in rows}

    def create_session(self, token_hash: str, expires_at: float):
        self.db.execute("DELETE FROM sessions WHERE expires_at<?", (time.time(),))
        self.db.execute("INSERT OR REPLACE INTO sessions(token_hash, created_at, expires_at) VALUES(?,?,?)",
                        (token_hash, time.time(), expires_at))

    def session_valid(self, token_hash: str) -> bool:
        row = self.db.execute("SELECT expires_at FROM sessions WHERE token_hash=?", (token_hash,)).fetchone()
        return bool(row) and row["expires_at"] > time.time()

    def clear_sessions(self) -> int:
        return self.db.execute("DELETE FROM sessions").rowcount

    def add_user(self, chat_id: int, name: str, invited_by: Optional[int] = None) -> bool:
        cur = self.db.execute(
            "INSERT OR IGNORE INTO users(chat_id, name, added_at, invited_by) VALUES(?,?,?,?)",
            (chat_id, name, time.time(), invited_by),
        )
        return cur.rowcount > 0

    def remove_user(self, chat_id: int) -> Optional[str]:
        row = self.db.execute("SELECT name FROM users WHERE chat_id=?", (chat_id,)).fetchone()
        self.db.execute("DELETE FROM users WHERE chat_id=?", (chat_id,))
        return row["name"] if row else None

    def users(self) -> list:
        return [dict(r) for r in self.db.execute("SELECT chat_id, name, added_at FROM users ORDER BY added_at")]

    def is_user(self, chat_id: int) -> bool:
        return self.db.execute("SELECT 1 FROM users WHERE chat_id=?", (chat_id,)).fetchone() is not None

    def create_invite(self, token_hash: str, expires_at: float, created_by: int):
        self.db.execute("DELETE FROM invites WHERE expires_at<?", (time.time(),))
        self.db.execute("INSERT INTO invites(token_hash, created_at, expires_at, created_by) VALUES(?,?,?,?)",
                        (token_hash, time.time(), expires_at, created_by))

    def use_invite(self, token_hash: str) -> Optional[int]:
        row = self.db.execute("SELECT created_by, expires_at FROM invites WHERE token_hash=?", (token_hash,)).fetchone()
        if row is None:
            return None
        self.db.execute("DELETE FROM invites WHERE token_hash=?", (token_hash,))
        return row["created_by"] if row["expires_at"] > time.time() else None

    # Coda delle notifiche non riuscite: sopravvive ai riavvii.

    def outbox_add(self, kind: str, listing: Listing, keyword: str, old_price: Optional[float] = None,
                   delay: float = 30.0):
        data = dataclasses.asdict(listing)
        data["created_at"] = listing.created_at.isoformat() if listing.created_at else None
        now = time.time()
        self.db.execute(
            "INSERT INTO outbox(item_key, kind, keyword, payload, old_price, attempts, next_try, created_at) "
            "VALUES(?,?,?,?,?,1,?,?) ON CONFLICT(item_key) DO UPDATE SET kind=excluded.kind, "
            "keyword=excluded.keyword, payload=excluded.payload, old_price=excluded.old_price",
            (listing.item_key, kind, keyword, json.dumps(data), old_price, now + delay, now),
        )

    def outbox_due(self, now: Optional[float] = None, limit: int = 50) -> list:
        rows = self.db.execute(
            "SELECT * FROM outbox WHERE next_try<=? ORDER BY created_at LIMIT ?", (now or time.time(), limit)
        ).fetchall()
        result = []
        for r in rows:
            data = json.loads(r["payload"])
            if data.get("created_at"):
                data["created_at"] = datetime.fromisoformat(data["created_at"])
            result.append({**dict(r), "listing": Listing(**data)})
        return result

    def outbox_retry_later(self, item_key: str, delay: float):
        self.db.execute("UPDATE outbox SET attempts=attempts+1, next_try=? WHERE item_key=?",
                        (time.time() + delay, item_key))

    def outbox_remove(self, item_key: str):
        self.db.execute("DELETE FROM outbox WHERE item_key=?", (item_key,))

    def outbox_stats(self) -> dict:
        row = self.db.execute("SELECT COUNT(*) AS n, MIN(created_at) AS oldest FROM outbox").fetchone()
        return {"pending": int(row["n"] or 0), "oldest": row["oldest"]}

    @staticmethod
    def _today() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def add_api_calls(self, n: int):
        if n <= 0:
            return
        self.db.execute(
            "INSERT INTO api_usage(day, calls) VALUES(?, ?) "
            "ON CONFLICT(day) DO UPDATE SET calls=calls+excluded.calls",
            (self._today(), n),
        )

    def api_calls_today(self) -> int:
        row = self.db.execute("SELECT calls FROM api_usage WHERE day=?", (self._today(),)).fetchone()
        return row["calls"] if row else 0
