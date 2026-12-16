"""Forum (FerrariChat, Ferrarista.club): feed RSS per sapere cosa c'è, pagine HTML per leggere i post.

Come funziona un giro:
1. si leggono i feed RSS delle sezioni di vendita (config.RSS_SITES): titoli e inizio del primo post;
2. si tengono solo le discussioni che contengono una parola cercata, nel titolo o nel testo;
3. di queste, e solo se c'è stato movimento da poco, si apre la pagina HTML e si leggono
   testo completo, prezzo, foto, data vera e risposte nuove.

Così le pagine scaricate sono poche. Non si aprono mai le discussioni che non ci interessano.

Le pagine riservate ai soci rispondono 403: non è un blocco, la discussione resta con i soli dati del
feed e non si riprova. Se invece il 403 arriva da una verifica di Cloudflare, la fonte si ferma.
"""

import asyncio
import logging
import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html import unescape
from typing import Optional
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser

import config
from matching import contains_phrase, normalize
from models import FetchResult, Listing
from sources.base import QuotaExceeded, SourceError
from sources.common import FirstSeenClock, KeywordSource, make_client, require_readable
from sources.rss import parse_feed

log = logging.getLogger(__name__)

try:
    from zoneinfo import ZoneInfo
    _FC_TZ = ZoneInfo("America/Chicago")  # l'ora che FerrariChat mostra a chi non è iscritto
except Exception:  # sistema senza database dei fusi orari
    _FC_TZ = timezone(timedelta(hours=-6))

_THREAD = re.compile(r"(?:\.|/topic/)(\d+)(?:-[^/]*)?/?$")

# --- Prezzo scritto a parole nel testo ---

_CUR = {"$": "USD", "usd": "USD", "€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR", "£": "GBP", "gbp": "GBP",
        "chf": "CHF"}
_SYMBOL = r"\$|€|£|\b(?:usd|eur|euros?|gbp|chf)\b"
_NUMBER = r"\d{1,3}(?:[.,'\s  ]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
_MONEY = re.compile(rf"(?:(?P<c1>{_SYMBOL})\s?(?P<n1>{_NUMBER})\s?(?P<k1>k\b)?)"
                    rf"|(?:(?<![\d.,-])(?P<n2>{_NUMBER})\s?(?P<k2>k)?\s?(?P<c2>{_SYMBOL})(?!\d))", re.I)
_GOOD = re.compile(r"asking|price|prix|prezzo|\bobo\b|sell(?:ing)? for|for sale|vends|vendu|demand", re.I)
_WANTED = re.compile(r"\bwanted\b|\bwtb\b|\bre?cherche\b|looking for", re.I)  # chi compra non ha un prezzo
_BAD = re.compile(r"shipping|shipped from|msrp|retail|paid|worth|value|invoice|cost me|sold for|livraison|\bport\b|"
                  r"fdp|neuf|spent|service|factur|frais|pay[ée]|valeur|deposit", re.I)


def _to_number(text: str) -> float:
    text = re.sub(r"[\s  ']", "", text)
    decimals = re.search(r"[.,](\d{1,2})$", text)
    whole = re.sub(r"[.,]", "", text[: decimals.start()] if decimals else text)
    return float(f"{whole}.{decimals.group(1)}" if decimals else whole)


def find_price(text: str) -> tuple:
    """Cerca nel testo il prezzo richiesto: "Asking $3k" -> (3000.0, "USD"). Se è dubbio -> (None, "").

    Meglio nessun prezzo che uno sbagliato: le cifre vicine a "shipping", "MSRP" o "facture" si saltano,
    e se ne restano più d'una diversa, senza che una sia indicata come prezzo, non si sceglie.
    """
    asked, others = set(), set()
    for m in _MONEY.finditer(text):
        line_start = text.rfind("\n", 0, m.start()) + 1
        before = text[max(line_start, m.start() - 40): m.start()]
        line_end = text.find("\n", m.end())
        after = text[m.end(): min(m.end() + 15, line_end if line_end >= 0 else len(text))]
        good = bool(_GOOD.search(before))
        value = _to_number(m.group("n1") or m.group("n2")) * (1000 if m.group("k1") or m.group("k2") else 1)
        found = (value, _CUR[(m.group("c1") or m.group("c2")).lower()])
        if value <= 0:
            continue
        if good:
            asked.add(found)
        else:
            others.add(None if _BAD.search(before) or _BAD.search(after) else found)
    others.discard(None)
    choice = asked or others
    return choice.pop() if len(choice) == 1 else (None, "")


# --- Parole ---

def model_aliases(title: str) -> str:
    """"1999 Ferrari 355 Spider" -> "F355": sui siti Ferrari lo stesso modello si scrive con o senza la F."""
    return " ".join(f"F{n}" for n in dict.fromkeys(re.findall(r"(?<!\d)\d{3}(?!\d)", title)))


def _has_any(phrases: list, text: str) -> bool:
    return any(f" {p} " in text for p in phrases)


def is_wanted(title: str, text: str) -> bool:
    """Vero se chi scrive cerca qualcosa invece di venderla. Il titolo conta più del testo."""
    title, text = f" {normalize(title)} ", f" {normalize(text)} "
    for part in (title, text):
        if _has_any(config.FORUM_SALE_WORDS, part):
            return False
        if _has_any(config.FORUM_WANTED_WORDS, part):
            return True
    return False


# --- Lettura delle pagine ---

@dataclass
class Post:
    id: int
    author: str
    date: Optional[datetime]
    text: str
    images: list = field(default_factory=list)


@dataclass
class ThreadPage:
    posts: list
    prefix: str = ""  # "For Sale", "Wanted"
    last_page: str = ""  # indirizzo dell'ultima pagina, "" se è questa


_JUNK = (".bbCodeQuote, blockquote.ipsQuote, .ipsQuote, script, style, .ferrari_guestImage, "
         ".messageTextEndMarker")
_NEW_LINE = re.compile(r"<br[^>]*>|</(?:p|div|li|h\d|tr|blockquote)>", re.I)


def html_to_text(node) -> str:
    """Testo di un post, con gli a capo e senza le citazioni degli altri messaggi."""
    for junk in node.css(_JUNK):
        junk.decompose()
    text = _NEW_LINE.sub("\n", " ".join((node.html or "").split()))
    text = unescape(re.sub(r"<[^>]+>", "", text))
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return "\n".join(line for line in lines if line and not line.startswith("View attachment"))


def fragment_text(html: str) -> str:
    """Come html_to_text, per il pezzo di HTML contenuto in un feed."""
    body = HTMLParser(f"<div>{html}</div>").body
    return html_to_text(body) if body else ""


def _xenforo_date(node) -> Optional[datetime]:
    if node is None:
        return None
    stamp = node.attributes.get("data-time")
    if stamp and stamp.isdigit():
        return datetime.fromtimestamp(int(stamp), timezone.utc)
    try:
        return datetime.strptime(node.attributes.get("title") or "", "%b %d, %Y at %I:%M %p").replace(tzinfo=_FC_TZ)
    except ValueError:
        return None


def parse_xenforo(html: str, base: str) -> ThreadPage:
    """FerrariChat. Le foto allegate si vedono solo da iscritti: qui ci sono solo quelle ospitate altrove."""
    tree = HTMLParser(html)
    posts = []
    for li in tree.css("li.message[data-author]"):
        number = (li.attributes.get("id") or "").removeprefix("post-")
        body = li.css_first("blockquote.messageText")
        if not number.isdigit() or body is None:
            continue
        text = html_to_text(body)  # prima delle foto: toglie anche quelle citate da altri post
        images = [i.attributes.get("src") or "" for i in body.css("img.bbCodeImage")]
        posts.append(Post(int(number), li.attributes.get("data-author") or "",
                          _xenforo_date(li.css_first(".messageDetails .DateTime, .messageMeta .DateTime")),
                          text, [u for u in images if u.startswith("https://")]))
    prefix = tree.css_first("h1 .prefix")
    nav = tree.css_first(".PageNav[data-last]")
    last = ""
    if nav and (nav.attributes.get("data-page") or "1") != nav.attributes.get("data-last"):
        last = urljoin(base, (nav.attributes.get("data-baseurl") or "").replace(
            "{{sentinel}}", nav.attributes.get("data-last") or "1"))
    return ThreadPage(posts, prefix.text(strip=True) if prefix else "", last)


def parse_invision(html: str, base: str) -> ThreadPage:
    """Ferrarista.club. Le foto dei post sono pubbliche."""
    tree = HTMLParser(html)
    posts = []
    for art in tree.css("article[id^=elComment_]"):
        number = (art.attributes.get("id") or "").removeprefix("elComment_")
        body = art.css_first("[data-role=commentContent]")
        if not number.isdigit() or body is None:
            continue
        stamp = art.css_first(".ipsComment_meta time[datetime]") or art.css_first("time[datetime]")
        try:
            date = datetime.fromisoformat((stamp.attributes.get("datetime") or "").replace("Z", "+00:00")) if stamp else None
        except ValueError:
            date = None
        text = html_to_text(body)
        # src dell'immagine = versione ridotta, più leggera da mandare su Telegram
        images = [i.attributes.get("data-src") or i.attributes.get("src") or "" for i in body.css("img.ipsImage")]
        author = art.css_first(".cAuthorPane_author strong, .cAuthorPane_author span")
        posts.append(Post(int(number), author.text(strip=True) if author else "", date, text,
                          [u for u in images if u.startswith("https://") and "/emoticons/" not in u]))
    link = tree.css_first("ul.ipsPagination li.ipsPagination_last:not(.ipsPagination_inactive) a[href]")
    return ThreadPage(posts, last_page=urljoin(base, link.attributes.get("href")) if link else "")


PARSERS = {"xenforo": (parse_xenforo, "https://www.ferrarichat.com/forum/"),
           "invision": (parse_invision, "https://www.ferrarista.club/")}


@dataclass
class _Thread:
    """Cosa sappiamo di una discussione che ci interessa."""
    checked_at: datetime
    first: Optional[Post] = None
    prefix: str = ""
    last_page: str = ""
    last_post: int = 0
    reserved: bool = False
    updates: list = field(default_factory=list)


@dataclass
class _Feed:
    """Un feed al posto di una parola chiave, per riusare KeywordSource."""
    term: str


class ForumSource(KeywordSource):
    def __init__(self, site: str, client=None):
        info = config.RSS_SITES[site]
        self.id = self.group = site
        self.name = info["name"]
        self.country = info["country"]
        self.feeds = info["feeds"]
        self.date_is_activity = info["date_is_activity"]
        self.parse, self.base = PARSERS[info["engine"]]
        self.catchup_hours = config.FORUM_CATCHUP_HOURS
        self.window: Optional[int] = None  # finestra scelta dall'utente, la imposta il monitor
        self.catchup_floor: Optional[float] = None  # lo imposta il monitor: da quando recuperare dopo uno stop
        self._highest: dict = {}
        self._new_since: dict = {}
        self._threads: dict = {}
        self._activity: dict = {}
        self._title_only: set = set()  # discussioni delle sezioni "title_only"
        self._failures: dict = {}
        self._keywords: list = []
        super().__init__(client or make_client(
            accept="application/rss+xml,text/html;q=0.9,application/xml;q=0.8", parallel=1), parallel=1)
        # Feed più pagine, una alla volta e con una pausa in mezzo.
        self.timeout = config.HTTP_TIMEOUT_SECONDS * (len(self.feeds) + config.FORUM_MAX_PAGES_PER_CYCLE)

    by_keyword = False

    def requests_per_cycle(self, keywords: list) -> int:
        return len(self.feeds) if keywords else 0

    async def fetch(self, keywords: list) -> FetchResult:
        self._keywords = [k.term for k in keywords]
        result = await super().fetch([_Feed(f["url"]) for f in self.feeds])
        pages = await self._read_threads(result.listings)
        listings = [self._complete(x) for x in result.listings]
        if self.window == 0 and self.date_is_activity:
            # Senza limite di tempo passerebbero anche le discussioni non ancora aperte, senza prezzo né foto: si aspetta.
            now = datetime.now(timezone.utc)
            listings = [x for x in listings if x.date_known or not (self._interesting(x) and self._needs_page(x, now))]
        if config.FORUM_NOTIFY_REPLIES:
            listings += [u for t in self._threads.values() for u in t.updates]
        return FetchResult(listings=listings, requests=result.requests + pages)

    # --- 1. i feed ---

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
        feed = next(f for f in self.feeds if f["url"] == url)
        label, title_only = feed["label"], feed.get("title_only", False)
        found = [(int(m.group(1)), item) for item in items if item.title and (m := _THREAD.search(item.link))]
        dates = self._first_seen(url, [i for i, _ in found]) if self.date_is_activity else {}
        listings = []
        for thread_id, item in found:
            excerpt = fragment_text(item.description).removesuffix(item.title).strip()
            listing = Listing(
                source=self.id, source_name=self.name, item_key=f"{self.id}:{thread_id}",
                title=f"{item.title} [{label}]", url=item.link, origin=self.id, origin_name=self.name,
                created_at=dates.get(thread_id, item.date), date_known=not self.date_is_activity,
                excerpt=excerpt, context=f"{item.title}\n{excerpt}",
            )
            if title_only:
                self._title_only.add(listing.item_key)
            listing.text = self._searchable(listing.item_key, item.title, excerpt)
            self._activity[listing.item_key] = item.date
            listings.append(listing)
        require_readable(self.name, len(items), listings)
        if title_only:
            listings = [x for x in listings if not is_wanted(x.title.removesuffix(f"[{label}]"), x.excerpt)]
        return listings

    def _searchable(self, item_key: str, title: str, post: str) -> str:
        """Testo in cui cercare le parole oltre al titolo."""
        aliases = model_aliases(title)
        if item_key in self._title_only or not config.FORUM_MATCH_TEXT:
            return aliases
        return f"{aliases}\n{post}".strip()

    # --- 2. quali discussioni aprire ---

    def _interesting(self, item: Listing) -> bool:
        return any(contains_phrase(term, item.title, item.text) for term in self._keywords)

    def _floor(self, now: datetime) -> datetime:
        """Per una discussione mai aperta: i movimenti più vecchi di così non fanno notizia."""
        floor = now - timedelta(hours=self.catchup_hours)
        if self.catchup_floor is None:
            return floor
        return max(floor, datetime.fromtimestamp(self.catchup_floor, timezone.utc))

    def _topic_floor(self, now: datetime) -> datetime:
        """Da quando interessano le discussioni. Le risposte seguono sempre _floor: quelle vecchie non fanno notizia."""
        if self.window is None:
            return self._floor(now)
        return now - timedelta(seconds=self.window) if self.window else FirstSeenClock.OLD

    def _needs_page(self, item: Listing, now: datetime) -> bool:
        thread = self._threads.get(item.item_key)
        if (thread and thread.reserved) or self._failures.get(item.item_key, 0) >= 3:
            return False
        activity = self._activity.get(item.item_key)
        if self.date_is_activity:
            # Il feed dice quando c'è stata l'ultima risposta: si apre solo se è cambiato qualcosa.
            return bool(activity) and activity > (thread.checked_at if thread else self._topic_floor(now))
        # Il feed non parla delle risposte: si apre se è nuova, poi si ripassa ogni tanto.
        if thread is None:
            return True
        return now - thread.checked_at > timedelta(seconds=config.FORUM_RECHECK_SECONDS)

    async def _read_threads(self, listings: list) -> int:
        wanted = {x.item_key: x for x in listings if self._interesting(x)}
        self._threads = {k: t for k, t in self._threads.items() if k in wanted}
        self._failures = {k: n for k, n in self._failures.items() if k in wanted}
        now = datetime.now(timezone.utc)
        todo = [x for x in wanted.values() if self._needs_page(x, now)]
        # Prima quelle mai aperte, poi quelle controllate da più tempo: nessuna resta sempre in fondo.
        todo.sort(key=lambda x: (self._failures.get(x.item_key, 0),
                                 self._threads[x.item_key].checked_at.timestamp() if x.item_key in self._threads else 0))
        requests, deadline = 0, time.monotonic() + self.timeout * 0.7
        for position, item in enumerate(todo):
            if requests >= config.FORUM_MAX_PAGES_PER_CYCLE or time.monotonic() > deadline:
                log.info("%s: %d discussioni da aprire al prossimo giro", self.name, len(todo) - position)
                break
            try:
                requests += await self._read_thread(item)
                self._failures.pop(item.item_key, None)
            except QuotaExceeded:
                raise
            except Exception as exc:  # una pagina illeggibile non deve far perdere il giro
                requests += 1
                # Dopo tre tentativi falliti si lascia perdere, fino al riavvio del bot.
                self._failures[item.item_key] = self._failures.get(item.item_key, 0) + 1
                log.warning("%s: discussione non letta (%s): %s", self.name, item.url, exc)
        return requests

    # --- 3. la pagina ---

    async def _page(self, url: str) -> Optional[ThreadPage]:
        """None se la discussione è riservata o cancellata."""
        await asyncio.sleep(random.uniform(*config.FORUM_PAGE_PAUSE_SECONDS))
        async with self._sem:
            resp = await self.client.get(url)
        challenge = resp.headers.get("cf-mitigated") or "Just a moment" in resp.text[:2000]
        if resp.status_code == 429 or (resp.status_code == 403 and challenge):
            retry = float(resp.headers.get("Retry-After", 0) or 0) or self.block_pause
            raise QuotaExceeded(f"{self.name} ha risposto {resp.status_code}: pausa", retry, resp.status_code)
        if resp.status_code in (401, 403, 404, 410):
            return None
        if resp.status_code >= 400:
            raise SourceError(f"HTTP {resp.status_code}")
        page = self.parse(resp.text, self.base)
        if not page.posts:
            raise SourceError("nessun post leggibile nella pagina, il formato potrebbe essere cambiato")
        return page

    async def _read_thread(self, item: Listing) -> int:
        started = datetime.now(timezone.utc)
        known = self._threads.get(item.item_key)
        # Una discussione già letta si riapre dall'ultima pagina, dove stanno le risposte nuove.
        page = await self._page((known and known.last_page) or item.url)
        requests = 1
        if page is None:
            log.info("%s: discussione riservata o cancellata, uso solo i dati del feed: %s", self.name, item.url)
            self._threads[item.item_key] = _Thread(started, reserved=True)
            return requests
        thread = known or _Thread(started, first=page.posts[0], prefix=page.prefix)
        posts = page.posts
        if page.last_page:
            last = await self._page(page.last_page)
            requests += 1
            if last:
                thread.last_page, posts = page.last_page, posts + last.posts
        new = [p for p in posts if p.id != thread.first.id and p.date
               and (p.id > thread.last_post if thread.last_post else p.date > self._floor(started))]
        # Se la discussione stessa è appena nata basta l'annuncio: le prime risposte non fanno notizia.
        if known is None and thread.first.date and thread.first.date > self._topic_floor(started):
            new = []
        thread.updates = [self._update(item, thread, new)] if new else []
        thread.last_post = max([thread.last_post, *(p.id for p in posts)])
        thread.checked_at = started
        self._threads[item.item_key] = thread
        return requests

    def _titled(self, item: Listing, thread: _Thread) -> str:
        return f"{thread.prefix}: {item.title}" if thread.prefix else item.title

    def _complete(self, item: Listing) -> Listing:
        """Aggiunge all'annuncio del feed quello che abbiamo letto nella pagina."""
        thread = self._threads.get(item.item_key)
        if not thread or not thread.first:
            return item
        first = thread.first
        title = self._titled(item, thread)
        if not _WANTED.search(title):
            item.price, item.currency = find_price(item.title)
            if item.price is None:
                item.price, item.currency = find_price(first.text)
        item.title = title
        item.images = first.images[: config.MAX_PHOTOS]
        item.text = self._searchable(item.item_key, item.title, first.text)
        item.excerpt = first.text
        item.context += f"\n{thread.prefix}\n{first.text}"
        if first.date:
            item.created_at, item.date_known = first.date, True
        return item

    def _update(self, item: Listing, thread: _Thread, new: list) -> Listing:
        last = new[-1]
        by_seller = [p for p in new if p.author == thread.first.author]
        price, currency = find_price("\n".join(p.text for p in by_seller))
        count = "1 risposta nuova" if len(new) == 1 else f"{len(new)} risposte nuove"
        who = "venditore" if last.author == thread.first.author else last.author
        return Listing(
            source=self.id, source_name=self.name, item_key=f"{item.item_key}#r{last.id}",
            header=count, title=self._titled(item, thread), url=self._post_url(item.url, new[0].id),
            price=price, currency=currency, images=[u for p in new for u in p.images][: config.MAX_PHOTOS],
            origin=self.id, origin_name=self.name, created_at=last.date,
            text=self._searchable(item.item_key, item.title, thread.first.text),
            context=f"{item.context}\n{thread.prefix}\n{thread.first.text}", excerpt=f"{who}: {last.text}",
        )

    def _post_url(self, url: str, post_id: int) -> str:
        if self.parse is parse_xenforo:
            return f"{self.base}posts/{post_id}/"
        return f"{url}?do=findComment&comment={post_id}"


def create() -> list:
    return [ForumSource(site) for site, info in config.RSS_SITES.items() if info["enabled"]]
