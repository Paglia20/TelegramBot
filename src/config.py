import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent  # la cartella del progetto, sopra src/
DATA_DIR = BASE_DIR / "data"  # database, copie di sicurezza e log: mai su GitHub
load_dotenv(BASE_DIR / ".env")

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = int(os.getenv("CHAT_ID", "0").strip() or 0)
EBAY_CLIENT_ID = os.getenv("EBAY_CLIENT_ID", "").strip()
EBAY_CLIENT_SECRET = os.getenv("EBAY_CLIENT_SECRET", "").strip()
EBAY_ENV = os.getenv("EBAY_ENV", "production").strip().lower()
EBAY_SANDBOX = EBAY_ENV == "sandbox"
DB_PATH = Path(os.getenv("DB_PATH", str(DATA_DIR / ("monitor-sandbox.db" if EBAY_SANDBOX else "monitor.db"))))

EBAY_MARKETS = {
    "EBAY_IT": {"name": "eBay Italia", "country": "IT"},
    "EBAY_DE": {"name": "eBay Germania", "country": "DE"},
    "EBAY_CH": {"name": "eBay Svizzera", "country": "CH"},
    "EBAY_FR": {"name": "eBay Francia", "country": "FR"},
    "EBAY_BE": {"name": "eBay Belgio", "country": "BE"},
    "EBAY_NL": {"name": "eBay Olanda", "country": "NL"},
    "EBAY_AT": {"name": "eBay Austria", "country": "AT"},
    "EBAY_ES": {"name": "eBay Spagna", "country": "ES"},
    "EBAY_PL": {"name": "eBay Polonia", "country": "PL"},
    "EBAY_IE": {"name": "eBay Irlanda", "country": "IE"},
    "EBAY_GB": {"name": "eBay Regno Unito", "country": "GB"},
    "EBAY_US": {"name": "eBay USA", "country": "US"},
    "EBAY_CA": {"name": "eBay Canada", "country": "CA"},
    "EBAY_AU": {"name": "eBay Australia", "country": "AU"},
    "EBAY_HK": {"name": "eBay Hong Kong", "country": "HK"},
    "EBAY_SG": {"name": "eBay Singapore", "country": "SG"},
    # La Browse API accetta solo i 16 mercati qui sopra. Questa voce cerca su eBay USA senza filtro
    # sul paese e tiene solo gli oggetti che si trovano in paesi non coperti sopra (Giappone, Cina...).
    "EBAY_WORLD": {"name": "eBay resto del mondo", "country": "", "marketplace": "EBAY_US"},
}

# Gruppi di fonti: ogni gruppo ha il suo ritmo. I mercati eBay sono divisi in due gruppi
# che si spartiscono la quota giornaliera (quota_share). Un mercato non elencato finisce
# nel gruppo lento. Il timer impostato dal bot (/timer) vale per i gruppi senza "interval".
EBAY_GROUPS = {
    "ebay_fast": {
        "name": "eBay veloci",
        "markets": ["EBAY_IT", "EBAY_DE", "EBAY_FR", "EBAY_ES", "EBAY_AT", "EBAY_BE", "EBAY_NL", "EBAY_CH", "EBAY_GB"],
        "quota_share": 0.8,
    },
    "ebay_slow": {
        "name": "eBay lenti",
        "markets": ["EBAY_IE", "EBAY_PL", "EBAY_US", "EBAY_CA", "EBAY_AU", "EBAY_HK", "EBAY_SG",
                    "EBAY_WORLD"],
        "quota_share": 0.2,
    },
}

# Subito.it: endpoint JSON usato dal sito (vedi docs/fase-4-fonti.md).
SUBITO_ENABLED = True
SUBITO_INTERVAL_SECONDS = 60
SUBITO_PAGE_SIZE = 10
SUBITO_MAX_PAGE_SIZE = 50
SUBITO_FULL_REFRESH_SECONDS = 900
SUBITO_MAX_PARALLEL = 2
SUBITO_TITLE_ONLY = True
SUBITO_BLOCK_PAUSE_SECONDS = 3600
SUBITO_USER_AGENT = "annunci-monitor/2.0 (uso personale)"
SUBITO_IMAGE_RULE = "gallery-desktop-2x-auto"

# Altre fonti. Ognuna è un gruppo con il suo ritmo (secondi).
MONITOR_USER_AGENT = "annunci-monitor/2.0 (uso personale)"
MARKTPLAATS_SITES = ["marktplaats", "2dehands"]
MARKTPLAATS_PAGE_SIZE = 30
# OLX.pl risponde 403 alle richieste del monitor (prova del 2026-12-07): spenta.
OLX_ENABLED = False
OLX_PAGE_SIZE = 40
KLEINANZEIGEN_ENABLED = True
# Gumtree Australia risponde con una "Browser Challenge" (anti-bot): solo UK.
GUMTREE_UK_ENABLED = True
# Fonti aggiunte il 2026-12-15 (vedi docs/Tabella-Fonti.md). False = il modulo non viene nemmeno caricato;
# per spegnerne una al volo basta l'interruttore nella dashboard o nel menu Fonti.
WILLHABEN_ENABLED = True
RICARDO_ENABLED = True
CATAWIKI_ENABLED = True
CATAWIKI_PAGE_SIZE = 100
VINTED_ENABLED = True
BAZOS_ENABLED = True
AUKRO_ENABLED = True
SBAZAR_ENABLED = True
SBAZAR_PAGE_SIZE = 40
FERRARICHAT_ADS_ENABLED = True  # vetrina auto ads.ferrarichat.com/buy

# Forum letti via RSS. "label" viene aggiunta al titolo: nei forum Ferrari quasi nessuno scrive
# "Ferrari" nel titolo ("F40 wheels"), e senza l'etichetta la parola "ferrari f40" non troverebbe niente.
# "date_is_activity": la data del feed è quella dell'ultima risposta, non dell'apertura.
# "title_only": la parola cercata deve essere nel titolo, e chi cerca invece di vendere viene scartato.
# Per togliere una sezione basta cancellare la sua riga.
_FC = "https://www.ferrarichat.com/forum/forums/{}/index.rss?order=post_date&direction=desc"
_FL = "https://www.ferrarista.club/ferrari-forum/forums/forum/{}.xml/"
RSS_SITES = {
    "ferrarichat": {
        "enabled": True, "name": "FerrariChat", "country": "US", "date_is_activity": True, "engine": "xenforo",
        "feeds": [
            {"label": "Ferrari in vendita", "url": _FC.format("ferraris.242")},
            {"label": "Ferrari ricambi e collezione", "url": _FC.format("ferrari-parts-collectibles.243")},
            {"label": "Ferrari modellini e libri", "url": _FC.format("collectables-literature-models.7")},
            {"label": "auto, venditori professionali", "url": _FC.format("cars.303")},
            {"label": "ricambi, venditori professionali", "url": _FC.format("parts-collectibles.304")},
        ],
    },
    "ferrarista": {
        "enabled": True, "name": "Ferrarista.club", "country": "FR", "date_is_activity": False, "engine": "invision",
        "feeds": [
            {"label": "Ferrari in vendita", "url": _FL.format(
                "25-le-march%C3%A9-des-r%C3%AAves-ferrari-%C3%A0-vendre-%C3%A0-trouver-et-%C3%A0-ch%C3%A9rir")},
            {"label": "Ferrari ricambi e accessori", "url": _FL.format(
                "27-l%E2%80%99atelier-du-collectionneur-pi%C3%A8ces-accessoires-ferrari-rares"), "title_only": True},
            {"label": "Ferrari libri e modellini", "url": _FL.format(
                "11-livres-mod%C3%A8les-r%C3%A9duits-et-produits-d%C3%A9riv%C3%A9s"), "title_only": True},
        ],
    },
}

# Pagine HTML dei forum: si aprono solo le discussioni che contengono una parola cercata.
FORUM_MATCH_TEXT = True        # cerca le parole anche nel testo del primo post, non solo nel titolo
FORUM_NOTIFY_REPLIES = True    # avvisa quando arrivano risposte nuove nelle discussioni trovate
FORUM_MAX_PAGES_PER_CYCLE = 6  # pagine al massimo per giro
FORUM_PAGE_PAUSE_SECONDS = (1.5, 3.0)
FORUM_RECHECK_SECONDS = 3 * 3600  # Ferrarista non segnala le risposte nel feed: ogni quanto ripassare
# Nelle sezioni "title_only" si scarta chi cerca ("Cherche jantes 360"), a meno che scriva anche di vendere.
# Senza accenti e in minuscolo.
FORUM_WANTED_WORDS = ["cherche", "recherche", "wanted", "wtb", "looking for", "cerco", "suche", "gezocht"]
FORUM_SALE_WORDS = [
    "sell", "selling", "sells", "sale", "vend", "vends", "vendre", "vendons", "vente", "cede", "je me separe",
    "vendo", "vendesi", "vendita", "vende", "venta", "verkaufe", "verkaufen", "verkauf", "te koop", "verkoop",
]
FORUM_EXCERPT_CHARS = 300      # quanto testo del post mostrare su Telegram

# Filtro di vendita: nelle fonti di SALE_UNITS un annuncio passa solo se contiene anche una di queste parole.
# Spento con SALE_UNITS = [].
SALE_UNITS = ["ferrarista"]
SALE_WORDS = [
    "parts", "part", "spares", "pièces", "pièce", "accessoires", "ricambi", "ricambio", "pezzi", "accessori",
    "ersatzteile", "teile", "onderdelen",
    "for sale", "sell", "selling", "vends", "vend", "à vendre", "vendre", "vente", "je me sépare", "je propose", "il me reste",
    "vendo", "vendesi", "in vendita", "verkaufe", "zu verkaufen", "te koop",
    "price", "asking", "prix", "tarif", "prezzo",
]

# Parole perenni: per ogni parola chiave si cerca anche "parola chiave + perenne" ("f355" e poi "f355 parts").
# La lista serve solo al primo avvio: poi si cambia dalla mini app, da /menu o dalla dashboard.
# Per non moltiplicare le richieste, ogni fonte fa una sola di queste ricerche ogni ALWAYS_SEARCH_SECONDS, a turno.
ALWAYS_WORDS = ["parts", "car"]
ALWAYS_SEARCH_SECONDS = 600     # sui siti già lenti (Vinted, Catawiki, Aukro) il doppio del loro ritmo
EBAY_ALWAYS_SEARCH_SECONDS = 7200  # 17 mercati per volta: più spesso consumerebbe la quota giornaliera di chiamate

GROUP_INTERVALS = {
    "subito": SUBITO_INTERVAL_SECONDS,
    "marktplaats": 120,
    "2dehands": 120,
    "olx": 120,
    "kleinanzeigen": 300,
    "gumtree_uk": 300,
    "sbazar": 120,
    "bazos": 180,
    "willhaben": 300,
    "ricardo": 300,
    "aukro": 600,
    "catawiki": 900,
    "vinted": 900,
    "ferrarichat": 600,
    "ferrarista": 900,
    "ferrarichat_ads": 1800,
}

# Priorità iniziale delle fonti: ordine nel pannello e ordine di invio quando più annunci aspettano insieme.
# Si cambia dal bot (/priorita). "ebay" vale per tutti i mercati eBay insieme.
SOURCE_PRIORITY = [
    "ebay", "subito", "kleinanzeigen", "ricardo", "catawiki", "vinted", "wallapop", "willhaben", "leboncoin",
    "marktplaats", "2dehands", "bazos", "aukro", "sbazar", "olx", "milanuncios", "gumtree_uk",
    "ferrarista", "ferrarichat", "ferrarichat_ads",
]
# Siti chiesti ma che rifiutano il monitor (vedi docs/Tabella-Fonti.md): il pannello li nomina e basta.
UNAVAILABLE_SOURCES = ["Wallapop", "Leboncoin", "OLX", "Milanuncios"]

LOG_FILE = DATA_DIR / "logs" / "monitor.log"
LOG_FILE_MAX_BYTES = 2_000_000
LOG_FILE_BACKUPS = 5

DEFAULT_INTERVAL_SECONDS = 120
MIN_INTERVAL_SECONDS = 30
MAX_INTERVAL_SECONDS = 3600
TIMER_PRESETS = [60, 90, 120, 180, 300, 600]
CYCLE_JITTER_SECONDS = 3
# Ritmo meno rigido: ogni attesa tra due giri varia a caso di +/- questa frazione
# (0.15 = 15%: un giro "ogni 60 s" parte tra 51 e 69 s). Per eBay la variazione è solo
# in più, così non si supera mai la quota giornaliera.
INTERVAL_JITTER = 0.15
# Dentro un giro, le ricerche delle varie parole partono scaglionate di questo intervallo
# casuale (secondi), invece che tutte nello stesso istante.
REQUEST_STAGGER_SECONDS = (0.5, 1.5)

EBAY_DAILY_CALL_LIMIT = 5000
EBAY_BUDGET_SAFETY = 0.9
EBAY_ONLY_LOCAL_ITEMS = True
EBAY_QUERY_MODE = "combined"
EBAY_MAX_KEYWORDS_PER_QUERY = 5
EBAY_MAX_QUERY_CHARS = 100
EBAY_PAGE_SIZE = 50
EBAY_PAGE_SIZE_LARGE = 200
EBAY_MAX_PAGES = 3
EBAY_UPSCALE_IMAGES = True

HTTP_TIMEOUT_SECONDS = 10
MAX_PARALLEL_REQUESTS = 6
FAILURES_BEFORE_ALERT = 5
MAX_BACKOFF_SECONDS = 900

NEW_KEYWORD_LOOKBACK_MINUTES = 15
CROSS_MARKET_DEDUP = True
CROSS_MARKET_WINDOW_DAYS = 14
ON_LISTING_CHANGE = "price_drop"
SEEN_RETENTION_DAYS = 45
# Quanto vale 1 euro nelle altre valute: cambi BCE del 15/12/2026. Indicativi, servono solo al filtro per prezzo.
EURO_RATES = {
    "EUR": 1, "USD": 1.0733, "GBP": 0.83685, "CHF": 0.9321, "AUD": 1.6661, "CAD": 1.5490, "CZK": 24.494,
    "PLN": 4.4655, "SEK": 11.3465, "DKK": 7.4758, "HUF": 368.45, "HKD": 8.4080, "SGD": 1.3963, "MYR": 4.4864,
    "PHP": 68.759,
}

MAX_PHOTOS = 4
MAX_NOTIFICATIONS_PER_CYCLE = None
MAX_BACKLOG = 3000

DASHBOARD_ENABLED = True
DASHBOARD_PUBLIC_URL = os.getenv("DASHBOARD_PUBLIC_URL", "").strip().rstrip("/")
DASHBOARD_HOST = "0.0.0.0" if DASHBOARD_PUBLIC_URL else "127.0.0.1"
DASHBOARD_PORT = int(os.getenv("DASHBOARD_PORT") or os.getenv("PORT") or 8765)
DASHBOARD_EXTRA_HOSTS: list = []
DASHBOARD_LINK_MINUTES = 10
INVITE_HOURS = 24

# Mini app Telegram (dashboard dal telefono, vedi docs/mini-app.md). Spenta finché MINIAPP_URL è vuoto.
# Ascolta solo su 127.0.0.1: da internet ci si arriva soltanto con Tailscale Funnel.
MINIAPP_URL = os.getenv("MINIAPP_URL", "").strip().rstrip("/")
MINIAPP_PORT = int(os.getenv("MINIAPP_PORT") or 8766)
MINIAPP_LOGIN_MINUTES = 15  # quanto vale la firma di Telegram dopo l'apertura
MINIAPP_SESSION_HOURS = 12  # poi la mini app va riaperta
DASHBOARD_SESSION_DAYS = 30

NOTIFY_OLD_LISTINGS = False
# Se il bot è rimasto spento, al riavvio notifica solo gli annunci delle ultime N ore,
# non tutto quello che è uscito nel frattempo (evita valanghe dopo settimane di pausa).
MAX_CATCHUP_HOURS = 2
# I forum sono lenti (pochi annunci al giorno): con 2 ore si perderebbe quasi tutto ciò che esce a bot spento.
FORUM_CATCHUP_HOURS = 72
# Finestra di recupero scelta dall'utente per una fonte: arrivano tutti gli annunci di quel periodo non ancora
# ricevuti, anche per le parole appena aggiunte. Secondi, 0 = senza limite. Senza scelta valgono le due righe sopra.
WINDOWS = [7200, 6 * 3600, 86400, 3 * 86400, 7 * 86400, 30 * 86400, 365 * 86400, 0]
WINDOW_SAFE_SECONDS = 3 * 86400   # oltre questo valore le schermate avvisano: solo per prova
# Per arrivare più indietro della prima pagina se ne leggono altre, una per giro, con questo limite per parola.
WINDOW_MAX_PAGES = 10
EBAY_WINDOW_MAX_PAGES = 3         # da 200 annunci l'una, per ogni mercato
WINDOW_SOURCES_PER_CYCLE = 3      # mercati dello stesso gruppo che leggono pagine vecchie nello stesso giro
WINDOW_MAX_WAITING = 100          # con più annunci vecchi in attesa non si leggono altre pagine
WINDOW_SEND_PER_CYCLE = 10        # annunci vecchi inviati per volta: quelli appena usciti passano davanti

# Fuso orario per le date mostrate nelle notifiche.
DISPLAY_TIMEZONE = "Europe/Rome"
# Siti le cui foto Telegram non riesce a scaricare da solo: le scarichiamo noi e le carichiamo.
# Nomi leggibili dei gruppi non eBay (menu Fonti e dashboard).
GROUP_NAMES = {"subito": "Subito.it", "marktplaats": "Marktplaats.nl", "2dehands": "2dehands.be",
               "olx": "OLX.pl", "kleinanzeigen": "Kleinanzeigen.de", "gumtree_uk": "Gumtree UK",
               "sbazar": "Sbazar.cz", "bazos": "Bazoš.cz", "willhaben": "Willhaben.at", "ricardo": "Ricardo.ch",
               "aukro": "Aukro.cz", "catawiki": "Catawiki", "vinted": "Vinted.it",
               "ferrarichat": "FerrariChat", "ferrarista": "Ferrarista.club",
               "ferrarichat_ads": "FerrariChat Ads"}
UPLOAD_PHOTOS_FOR_SOURCES = {"subito", "kleinanzeigen", "gumtree_uk", "willhaben", "ricardo", "catawiki",
                             "vinted", "bazos", "aukro"}
MAX_PHOTO_BYTES = 5_000_000

if EBAY_SANDBOX:
    EBAY_ONLY_LOCAL_ITEMS = False
    NOTIFY_OLD_LISTINGS = True
    MAX_NOTIFICATIONS_PER_CYCLE = 5
