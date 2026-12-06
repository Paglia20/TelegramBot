# Fase 5: stack tecnologico

Data: 6 dicembre 2026.

## In breve

Quasi tutto lo stack c'è già, ed è quello giusto. Lo confermo uno strumento alla volta, spiegando perché. Aggiungo solo **due librerie**, e solo quando servono: una per i feed RSS e una per il parsing HTML. Non propongo nessun cambio "per moda".

Cosa usi oggi sul Mac: Python 3.13, httpx 0.28, python-telegram-bot 22.8, Starlette 1.7, Uvicorn 0.54, python-dotenv 1.2.

## La regola che ho usato

Per ogni strumento mi sono chiesto: **risolve un problema che abbiamo davvero?** Ogni dipendenza in più è codice che non controlli, che può rompersi a un aggiornamento e che devi imparare. In un progetto da mantenere da solo, "meno pezzi" vale più di "pezzo più veloce".

## Gli strumenti, uno per uno

### Linguaggio: Python 3.13 (resta)
- **Perché:** è il linguaggio più usato per questo tipo di lavoro, ha ottime librerie per HTTP e Telegram, e il progetto è già scritto così.
- **Alternative:** Go o Node.js sarebbero un po' più veloci e leggeri. Ma qui il programma passa il 99% del tempo ad **aspettare** risposte dalla rete, non a calcolare. Un linguaggio più veloce non accorcerebbe l'attesa.

### Concorrenza: asyncio (resta)
- **Cosa fa:** permette a un solo programma di fare molte richieste "in contemporanea". Mentre aspetta Subito, manda la richiesta a eBay. Mentre aspetta eBay, risponde a un comando Telegram.
- **Perché:** il nostro lavoro è fatto di attese. asyncio gestisce centinaia di attese con un solo processo e pochi MB di RAM.
- **Alternative:**
  - *Thread*: funzionano, ma ogni thread pesa di più e sono più difficili da coordinare senza errori.
  - *Processi separati*: utili per calcoli pesanti, che qui non ci sono.

### Client HTTP: httpx (resta)
- **Perché:** supporta asyncio, ha sessioni persistenti (riusa le connessioni invece di riaprirle ogni volta), un connection pool configurabile, timeout chiari e la decompressione automatica. È anche la libreria che usa python-telegram-bot internamente, quindi è già installata.
- **Alternative:**
  - *aiohttp*: un po' più veloce sotto carico molto alto. Qui facciamo poche richieste al minuto, quindi la differenza non si vede, e l'API è meno comoda.
  - *requests*: la più famosa, ma non è asincrona. Bloccherebbe tutto il programma durante ogni attesa.
  - *curl_cffi*: imita la "firma" di un browser per non farsi riconoscere dai sistemi anti bot. **La escludo apposta**: serve proprio ad aggirare protezioni, cosa fuori dai tuoi vincoli.

### JSON: modulo `json` di Python (resta)
- **Perché:** è incluso in Python. Una risposta di Subito di 130 KB si legge in circa un millisecondo.
- **Alternativa:** *orjson* è da 3 a 10 volte più veloce. Ma 10 volte più veloce di un millisecondo non cambia niente. Lo terrei in mente solo se un giorno elaborassi migliaia di risposte al secondo.

### Parsing HTML: selectolax (nuovo, solo quando arriva Bazoš)
- **Perché:** è molto veloce e leggera e usa i selettori CSS, gli stessi che vedi negli strumenti per sviluppatori del browser. Scrivi `div.inzeraty h2 a` e ottieni i titoli.
- **Alternative:**
  - *BeautifulSoup*: la più conosciuta e la più facile da imparare, ma circa 20-30 volte più lenta e più pesante in memoria.
  - *lxml*: veloce, ma la sintassi (XPath) è meno intuitiva.
- **Nota:** per Subito, Willhaben e Ricardo **non serve**, perché i dati sono già in JSON (o nel blocco `__NEXT_DATA__`, che è JSON dentro l'HTML e si estrae con una sola ricerca di testo).

### Feed RSS: feedparser (nuovo, per i forum)
- **Perché:** i feed RSS reali sono spesso scritti male (date in formati strani, caratteri speciali, versioni diverse di RSS e Atom). feedparser gestisce tutti questi casi da quasi vent'anni.
- **Alternativa:** leggerli con il modulo XML di Python. Si può fare in 30 righe, ma si rompe al primo feed un po' fuori standard.
- **Come lo useremo:** scarichiamo il feed con httpx, in modo asincrono e con il nostro timeout, e passiamo il testo a feedparser solo per l'interpretazione. Così non blocca il resto del programma.

### Database: SQLite con il modulo `sqlite3` (resta)
- **Perché:** è un file, non un server. Zero installazione e zero manutenzione. In modalità WAL (già attiva) chi legge e chi scrive non si blocca a vicenda. Regge migliaia di scritture al secondo, e a noi ne servono poche al minuto.
- **Una domanda che potresti farti:** "`sqlite3` non è asincrono, non blocca asyncio?" In teoria sì. In pratica ogni operazione dura meno di un millisecondo, quindi il blocco è invisibile. *aiosqlite* risolverebbe un problema che non abbiamo.
- **Alternative:**
  - *PostgreSQL*: serve quando più programmi o più computer scrivono nello stesso database. Qui è uno solo.
  - *Redis*: è velocissimo, ma tiene i dati in RAM e va configurato per non perderli. È adatto a code e cache condivise tra più processi.
  - *File JSON*: sembra più semplice, ma si corrompe se il programma si spegne a metà scrittura, e non permette ricerche veloci.

### Scheduling: cicli asyncio scritti da noi (resta e si estende)
- **Perché:** un gruppo di fonti è un ciclo di circa 20 righe: lavora, aspetta il suo intervallo, ricomincia. È facile da leggere e da testare, e non ha dipendenze.
- **Alternative:**
  - *APScheduler*: fa molte cose (orari tipo cron, job salvati su database), ma non ci servono. Aggiunge concetti da imparare.
  - *cron*: lancia lo script da zero ogni minuto. Perderesti le connessioni persistenti, il token eBay in memoria e lo stato dei cicli.

### Telegram: python-telegram-bot 22 (resta)
- **Perché:** è asincrona, ha un rate limiter integrato (rispetta da sola i limiti di Telegram), ha tutti i comandi e menu che usi, ed è molto documentata.
- **Alternativa:** *aiogram* è altrettanto buona. Cambiare vorrebbe dire riscrivere `telegram_ui.py` e `notifier.py` senza nessun guadagno.

### Dashboard: Starlette + Uvicorn (resta)
- **Perché:** Starlette è un framework web minimo e asincrono, gira nello stesso processo del bot e condivide lo stato. Uvicorn è il server che la espone.
- **Alternative:**
  - *FastAPI*: è costruita sopra Starlette e aggiunge la validazione automatica, utile per API pubbliche. Qui non serve.
  - *Flask*: non è asincrono, quindi andrebbe in un thread separato.

### Configurazione: `config.py` + `.env` con python-dotenv (resta)
Ne abbiamo parlato in Fase 3. I segreti restano in `.env`, che non va mai su git (il `.gitignore` lo esclude già).

### Log: modulo `logging` con `RotatingFileHandler` (nuovo, ma è già in Python)
- **Cosa fa:** scrive i log su file. Quando un file arriva a 2 MB ne apre un altro, e tiene solo gli ultimi 5. Il disco non si riempie mai.
- **Alternativa:** *loguru* ha una sintassi più comoda, ma aggiunge una dipendenza per una comodità minima.

### Test: unittest (resta)
- **Perché:** ci sono già 152 test che passano. Ogni fonte nuova avrà i suoi test con risposte salvate in file (cartella `tests/fixtures/`), così si prova senza internet.
- **Alternativa:** *pytest* ha una sintassi più snella e messaggi d'errore migliori, e sa lanciare anche i test unittest esistenti. Se vuoi, puoi installarlo solo come strumento per lanciare i test, senza riscrivere niente.

### Avvio automatico e riavvio: launchd sul Mac, systemd sul Raspberry (nuovo, è configurazione)
- **Il problema:** se il programma va in crash alle 3 di notte, o il Mac si riavvia, il monitor resta spento finché non te ne accorgi.
- **Sul Mac:** un file `.plist` in `~/Library/LaunchAgents` dice a macOS "avvia questo programma quando faccio login e riavvialo se si ferma". È il sistema integrato di macOS, nessuna installazione.
- **Sul Raspberry:** lo stesso con un file di servizio systemd.
- **Alternative:** *pm2* o *supervisor* fanno la stessa cosa, ma sono programmi in più da installare. Il sistema operativo lo fa già.

### Accesso dal telefono: Cloudflare Tunnel (nuovo, è un programma esterno)
Ne abbiamo parlato in Fase 2. Si chiama `cloudflared` ed è gratuito. Crea un collegamento in uscita dal tuo computer verso Cloudflare, quindi non apri porte sul router. Il codice supporta già l'indirizzo pubblico.

## Riepilogo

| Area | Scelta | Stato |
|---|---|---|
| Linguaggio | Python 3.13 | c'è |
| Concorrenza | asyncio | c'è |
| HTTP | httpx | c'è |
| JSON | json (standard) | c'è |
| HTML | selectolax | da aggiungere con Bazoš |
| RSS | feedparser | da aggiungere con i forum |
| Database | SQLite (sqlite3, WAL) | c'è |
| Scheduling | cicli asyncio nostri | da estendere |
| Telegram | python-telegram-bot 22 | c'è |
| Dashboard | Starlette + Uvicorn | c'è |
| Configurazione | config.py + .env | c'è |
| Log | logging + RotatingFileHandler | da aggiungere (standard) |
| Test | unittest | c'è |
| Avvio automatico | launchd / systemd | da configurare |
| Accesso remoto | Cloudflare Tunnel | da configurare quando serve |

Dipendenze nuove in tutto il progetto: **due**, ed entrambe arrivano più avanti.

## Cosa ho escluso apposta, e perché

- **Selenium, Playwright, browser headless:** pesano 200-500 MB di RAM ciascuno, sono lenti e servono soprattutto per i siti che richiedono di eseguire JavaScript o per aggirare protezioni. Nessuna delle fonti scelte finora ne ha bisogno.
- **Scrapy:** è un framework per scansionare interi siti (crawling), con le sue regole e la sua struttura. Noi facciamo poche richieste mirate. Sarebbe come usare un camion per portare la spesa.
- **Docker:** utile per spostare il programma tra computer diversi. Sul Raspberry aggiunge un livello di complessità senza un vantaggio reale per un progetto di questa dimensione. Si può rivalutare dopo.
- **Proxy a rotazione e servizi anti CAPTCHA:** fuori dai tuoi vincoli.

## Domanda per te

Solo una: **vuoi installare pytest** come strumento per lanciare i test (i test esistenti restano uguali)? È facoltativo. Io lo consiglio perché i messaggi d'errore sono molto più chiari, e quando un test fallisce capisci subito perché.

Dopo questa risposta la fase di progettazione è chiusa e passo alla Fase 6, il codice, seguendo la scaletta in 8 passi della Fase 3.
