import html
import asyncio
import logging
from typing import Callable, Optional

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError, TimedOut

import config
from models import Listing
from storage import item_code

log = logging.getLogger(__name__)

try:
    from zoneinfo import ZoneInfo
    _LOCAL_TZ = ZoneInfo(config.DISPLAY_TIMEZONE)
except Exception:  # tzdata mancante: si usa l'ora del computer
    _LOCAL_TZ = None


def published_text(item: Listing) -> str:
    """Data di pubblicazione leggibile, oppure "" se il sito non la dà."""
    if not item.created_at or not item.date_known:
        return ""
    local = item.created_at.astimezone(_LOCAL_TZ)
    # Alcuni siti (Kleinanzeigen per gli annunci vecchi) danno solo il giorno: niente ora finta.
    if (local.hour, local.minute, local.second) == (0, 0, 0):
        return local.strftime("%d/%m/%Y")
    return local.strftime("%d/%m/%Y %H:%M")


def shorten(text: str) -> str:
    """Testo su una riga, tagliato a una parola intera."""
    text = " ".join(text.split())
    limit = config.FORUM_EXCERPT_CHARS
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "..."


def format_listing(item: Listing, keyword: str, old_price: Optional[float] = None) -> str:
    e = html.escape
    site = item.source_name
    if item.origin and item.origin != item.source:
        site += f" (pubblicato su {item.origin_name})"
    header = "Prezzo ribassato" if old_price is not None else item.header or "Nuovo annuncio trovato"
    price = e(item.price_text)
    if old_price is not None:
        old = Listing(source="", source_name="", item_key="", title="", url="", price=old_price,
                      currency=item.currency).price_text
        price = f"{price} (prima {e(old)})"
    return (
        f"<b>{e(header)}</b>\n\n"
        f"Categoria: {e(keyword)}\n"
        f"Titolo: {e(item.title)}\n"
        f"Prezzo: {price}\n"
        f"Sito: {e(site)}\n"
        + (f"Luogo: {e(item.location)}\n" if item.location else "")
        + (f"Pubblicato: {published_text(item)}\n" if published_text(item) else "")
        + (f"Testo: {e(shorten(item.excerpt))}\n" if item.excerpt else "")
        + f"Link: {e(item.url)}"
    )


def listing_keyboard(code: str, url: str, saved: bool = False) -> InlineKeyboardMarkup:
    """Pulsanti sotto una notifica. code: codice corto dell'annuncio (storage.item_code)."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Apri annuncio", url=url)],
        [InlineKeyboardButton("\u2B50 Salvato" if saved else "Salva", callback_data=f"sv:{code}"),
         InlineKeyboardButton("Escludi parola", callback_data=f"xw:{code}")],
    ])


class Notifier:
    def __init__(self, bot: Bot, recipients: Callable[[], list], http=None):
        self.bot = bot
        self.recipients = recipients
        self.http = http

    async def _download_photos(self, urls: list) -> list:
        """Scarica le foto per caricarle su Telegram, quando Telegram non riesce a prenderle da solo."""
        async def one(url):
            try:
                resp = await self.http.get(url, headers={"Accept": "image/jpeg,image/png;q=0.9,*/*;q=0.5"})
            except Exception as exc:
                log.warning("Foto non scaricata (%s): %s", url, exc)
                return None
            return resp.content if resp.status_code == 200 and 0 < len(resp.content) <= config.MAX_PHOTO_BYTES else None
        return [photo for photo in await asyncio.gather(*map(one, urls)) if photo]

    async def send_listing(self, item: Listing, keyword: str, old_price: Optional[float] = None) -> bool:
        text = format_listing(item, keyword, old_price)
        photos = item.images[: config.MAX_PHOTOS]
        if photos and self.http is not None and item.source in config.UPLOAD_PHOTOS_FOR_SOURCES:
            photos = await self._download_photos(photos)
        results = [await self._send_listing_to(chat_id, item, text, photos) for chat_id in self.recipients()]
        return any(results)

    async def _send_listing_to(self, chat_id: int, item: Listing, text: str, photos: list) -> bool:
        button = listing_keyboard(item_code(item.item_key), item.url)
        if len(photos) > 1:
            try:
                media = [InputMediaPhoto(url) for url in photos]
                media[0] = InputMediaPhoto(photos[0], caption=text, parse_mode=ParseMode.HTML)
                await self.bot.send_media_group(chat_id, media)
                await self._send_buttons(chat_id, item, button)
                return True
            except BadRequest as exc:
                log.warning("Album rifiutato da Telegram (%s), provo con la sola prima foto", exc)
                photos = photos[:1]
            except Forbidden as exc:
                log.warning("La chat %s ha bloccato il bot: %s", chat_id, exc)
                return False
            except (RetryAfter, TimedOut, NetworkError) as exc:
                log.warning("Telegram non disponibile, riprovo al prossimo ciclo: %s", exc)
                return False
            except TelegramError as exc:
                log.warning("Invio album fallito (%s), provo con la sola prima foto", exc)
                photos = photos[:1]
        try:
            if len(photos) == 1:
                await self.bot.send_photo(chat_id, photos[0], caption=text,
                                          parse_mode=ParseMode.HTML, reply_markup=button)
                return True
        except Forbidden as exc:
            log.warning("La chat %s ha bloccato il bot: %s", chat_id, exc)
            return False
        except BadRequest as exc:
            log.warning("Foto rifiutata da Telegram (%s), invio solo testo", exc)
        except (RetryAfter, TimedOut, NetworkError) as exc:
            log.warning("Telegram non disponibile, riprovo al prossimo ciclo: %s", exc)
            return False
        except TelegramError as exc:
            log.warning("Invio foto fallito (%s), invio solo testo", exc)
        try:
            await self.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML, reply_markup=button)
            return True
        except TelegramError as exc:
            log.error("Invio notifica a %s fallito: %s", chat_id, exc)
            return False

    async def _send_buttons(self, chat_id: int, item: Listing, button: InlineKeyboardMarkup):
        """Telegram non permette pulsanti sotto un album: vanno in un messaggio a parte, senza suono.

        Se non parte, l'annuncio è comunque arrivato: non va rimandato.
        """
        try:
            await self.bot.send_message(chat_id, f"\u2B06 {item.title[:100]}", reply_markup=button,
                                        disable_notification=True)
        except TelegramError as exc:
            log.warning("Pulsanti dell'album non inviati: %s", exc)

    async def alert(self, text: str):
        for chat_id in self.recipients():
            try:
                await self.bot.send_message(chat_id, f"Avviso: {text}")
            except TelegramError as exc:
                log.error("Invio avviso a %s fallito: %s", chat_id, exc)
