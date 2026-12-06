# Fase 1: analisi del progetto esistente

Data: 6 dicembre 2026. Nessun file del progetto è stato modificato.

## In breve

Il progetto non è un prototipo. È un monitor eBay già completo e ben fatto: circa 2.300 righe di Python, 152 test automatici che passano tutti, un'interfaccia comune per le fonti, database SQLite, bot Telegram con comandi, dashboard web.

L'integrazione eBay usa già le API moderne (Browse API REST con OAuth). Non è toccata dalla dismissione del 30 giugno 2027. Non serve nessuna migrazione.

Il vero lavoro non è "costruire il sistema", ma generalizzare un sistema nato solo per eBay, così che possa accogliere Subito e altre fonti senza rompere ciò che funziona.

## 1. Struttura del progetto

| File | Cosa fa |
|---|---|
| `main.py` | Avvio: crea il client HTTP condiviso, le fonti eBay, il monitor, il bot e la dashboard |
| `config.py` | Impostazioni come costanti Python, più i segreti letti da `.env` |
| `models.py` | Le strutture dati comuni: `Listing`, `Keyword`, `FetchResult` |
| `sources/base.py` | L'interfaccia comune delle fonti (`Source`, con `fetch()` e `requests_per_cycle()`) |
| `sources/ebay.py` | L'integrazione eBay: token OAuth, ricerca, conversione nel formato comune |
| `monitor.py` | Il ciclo: interroga le fonti in parallelo, filtra, deduplica, notifica |
| `matching.py` | Confronto tra titoli e parole chiave, con esclusioni |
| `storage.py` | Database SQLite: parole, esclusioni, storico annunci, utenti, impostazioni |
| `notifier.py` | Invio su Telegram (album di foto, poi foto singola, poi solo testo) |
| `telegram_ui.py` | Comandi del bot (/menu, /aggiungi, /timer, ...) |
| `dashboard.py` + `web/` | Dashboard web locale o pubblica con link temporanei |
| `check_ebay.py` | Script per provare a mano chiavi e ricerche eBay |
| `tests/` | 152 test con unittest |

Lo storico git mostra che una versione precedente (basata su Firebase e uno `scanner.py`) è stata rimossa e il progetto è stato riscritto a fine settembre 2026.

Il database contiene 616 annunci nello storico, 1 parola chiave, timer a 600 secondi. L'ultimo uso registrato è del 30 settembre 2026.

## 2. Come funziona l'integrazione eBay

**API usate**

- `POST /identity/v1/oauth2/token`: ottiene il token OAuth con il flusso "client credentials" (si autentica l'applicazione, non un utente). Il token dura 2 ore e viene rinnovato 5 minuti prima della scadenza, con un lock per evitare due rinnovi in contemporanea.
- `GET /buy/browse/v1/item_summary/search`: la ricerca vera e propria, con `sort=newlyListed`, l'header `X-EBAY-C-MARKETPLACE-ID` per scegliere il mercato e il filtro `itemLocationCountry`.
- `GET /developer/analytics/v1_beta/rate_limit/`: legge quante chiamate restano nella quota giornaliera. Serve solo alla dashboard.

**Accorgimenti già presenti, tutti buoni**

- Più parole chiave in una sola ricerca, con la sintassi OR di eBay `(a, b, c)`, fino a 5 per volta. Riduce molto le chiamate.
- Paginazione incrementale: legge la pagina successiva solo se la prima è piena di annunci più nuovi dell'ultimo controllo.
- Dimensione della pagina adattiva (50 o 200 risultati) in base a quanto è "affollata" una ricerca.
- Il filtro per parola chiave non si fida della ricerca eBay: ricontrolla ogni titolo in locale (`matching.py`).
- Su errore 401 il token viene invalidato e la richiesta ripetuta una volta. Su 429 il monitor mette in pausa tutto il gruppo eBay.
- Backoff esponenziale per i mercati che falliscono, avviso su Telegram dopo 5 errori di fila.
- Deduplicazione tra mercati diversi con un'impronta di venditore e titolo.
- Notifica dei ribassi di prezzo, configurabile con `ON_LISTING_CHANGE`.
- Niente annunci vecchi: per ogni parola notifica solo ciò che è stato pubblicato dopo che l'hai aggiunta (con 15 minuti di margine).

## 3. Le API sono legacy o moderne?

**Sono moderne. Non serve migrare.**

La dismissione che hai ricevuto riguarda le API Trading (XML/SOAP) e simili. La pagina ufficiale [API Deprecation Status](https://developer.ebay.com/develop/api-deprecation-status) elenca come già dismesse le vecchie Finding API e Shopping API (febbraio 2025) e indica come loro sostituto proprio la **Browse API**, cioè quella che usi. Le chiamate Trading con scadenza 30 giugno 2027 (per esempio GetOrders e CompleteSale) servono ai venditori per gestire ordini, e il progetto non le usa.

Il progetto non contiene nessuna chiamata XML o SOAP, nessun `appid` in stile Finding API, nessun token "Auth'n'Auth". Usa solo REST con OAuth.

Due piccole note, non urgenti:

1. L'endpoint della quota è `v1_beta`. Le API beta possono cambiare. Il codice già gestisce il caso in cui la chiamata fallisce (restituisce `None` e la dashboard mostra "non disponibile"), quindi il rischio è solo estetico.
2. Il `.env` ha `EBAY_ENV=production`, mentre `.env.example` suggerisce `sandbox`. Va bene così, è solo un modello.

Decisione proposta: **lasciare `sources/ebay.py` invariato.**

## 4. Problemi e punti deboli

Qui sono severo apposta. Nessuno di questi è un bug: sono i punti in cui il progetto è "fatto per eBay" e farà resistenza quando aggiungerai altre fonti.

### 4.1 Il requisito "ogni 60 secondi" non è compatibile con eBay come lo usi ora

Questo è il punto più importante. eBay concede 5.000 chiamate al giorno. Un giorno ha 1.440 minuti. Con 16 mercati attivi e un ciclo al minuto servirebbero almeno 16 x 1.440 = 23.040 chiamate al giorno, quasi 5 volte la quota.

Con ciclo a 60 secondi puoi tenere attivi al massimo 3 mercati (3 x 1.440 = 4.320, sotto il margine di sicurezza del 90%), e solo se le parole stanno in un'unica ricerca combinata. Il codice già lo sa: alza da solo il timer al minimo sostenibile.

Opzioni: ridurre i mercati a quelli che ti interessano davvero, accettare tempi diversi per fonte (Subito ogni minuto, eBay ogni 5), oppure chiedere più quota con l'Application Growth Check di eBay. La seconda mi sembra la più sensata: non tutte le fonti hanno lo stesso ritmo, e il sistema dovrebbe permetterlo.

### 4.2 Il monitor conosce eBay per nome

In `monitor.py` ci sono riferimenti diretti a eBay che andranno spostati:

- `QUOTA_LIMITS = {"ebay": ...}` e `EBAY_BUDGET_SAFETY`: il calcolo della quota vale solo per eBay.
- Il timeout di una fonte usa `EBAY_MAX_PAGES`.
- `missing_credentials`: se mancano le chiavi eBay, il ciclo salta **tutte** le fonti. Con Subito, che non ha chiavi, sarebbe sbagliato.
- `active_sources()` legge `store.enabled_markets`, cioè i mercati eBay.

### 4.3 Un solo intervallo per tutte le fonti

Il ciclo è unico. Ogni fonte viene interrogata a ogni ciclo. Per il punto 4.1 servirà un intervallo per fonte (o un "ogni N cicli").

### 4.4 Le parole chiave non hanno filtri

La tabella `keywords` ha solo il testo. Non ci sono prezzo minimo e massimo, categoria, condizioni, zona. Le esclusioni sono globali, non per parola. Il tuo documento chiede filtri per singola parola: è un'aggiunta al database e al matching, ma va progettata (Fase 2).

### 4.5 Il modello `Listing` ha campi solo eBay

`is_auction`, `bid_count`, `origin`, `origin_name` sono concetti eBay. Manca la data di rilevamento come campo del modello (c'è solo nel database come `first_seen`) e manca un campo per la zona o città, che su Subito è un dato centrale. Si può risolvere con pochi campi opzionali, senza rompere eBay.

### 4.6 Un unico client HTTP condiviso

`main.py` crea un solo client con `User-Agent: annunci-monitor/2.0` e massimo 6 connessioni. Per eBay va benissimo. Per Subito o altri siti serviranno header diversi, e un limite di connessioni condiviso fa sì che una fonte lenta tolga posto alle altre. Meglio un client per fonte.

### 4.7 Le notifiche non hanno una vera coda di retry

Se Telegram fallisce, l'annuncio non viene salvato come visto, quindi verrà ritrovato e rinotificato al ciclo dopo. Funziona finché l'annuncio è ancora nei primi risultati della ricerca. Se nel frattempo esce dalla prima pagina, la notifica si perde. Una piccola tabella "da inviare" nel database risolverebbe il problema e sopravviverebbe anche ai riavvii.

Inoltre gli invii sono sequenziali dentro il ciclo: con molti annunci nuovi il ciclo si allunga. Non è grave a questi volumi.

### 4.8 Log solo a schermo

I log vanno su console e in memoria (per la dashboard). Se il processo si riavvia si perde tutto. Le statistiche per ciclo esistono ma non sono salvate. Un file di log a rotazione e una piccola tabella di statistiche per ciclo bastano.

### 4.9 Parti fuori dal perimetro del tuo documento

Dashboard web con link pubblici, inviti multi utente, sessioni: ~1.000 righe che il tuo documento non chiede. Funzionano e hanno test, quindi non propongo di toglierle. Ma ogni modifica al cuore del sistema dovrà tenerle in piedi. Tienilo presente quando valuti quanto è "semplice da mantenere".

## 5. Cosa conservare così com'è

- `sources/ebay.py` intero.
- L'idea di un'interfaccia `Source` comune e del matching centralizzato sul titolo. È esattamente l'architettura che descrivi.
- SQLite in modalità WAL: per questi volumi (centinaia o poche migliaia di annunci al giorno) è la scelta giusta. Non serve un database server.
- httpx asincrono, python-telegram-bot con rate limiter, la logica di backoff, la deduplicazione.
- I test: sono la rete di sicurezza per tutti i cambiamenti futuri.

## 6. Avvertenze sulle fonti nuove (anticipo della Fase 4)

Te le dico ora perché cambiano le aspettative.

- **Facebook Marketplace**: richiede login per vedere i risultati in modo utile, e i termini di Meta vietano la raccolta automatica. Meta ha fatto causa a chi lo faceva. Visto che hai escluso giustamente di aggirare autenticazioni, la mia previsione onesta è che Marketplace resterà fuori o sarà documentato come "non fattibile". Lo verificherò in Fase 4, ma non progetterei il sistema contando su di esso.
- **Subito.it**: il frontend carica i risultati da un endpoint JSON. È il caso ideale per lo studio che vuoi fare. Ma i termini d'uso vietano l'estrazione automatica e il sito ha protezioni anti bot. Per un uso personale e didattico a bassa frequenza il rischio pratico è un blocco dell'IP, non altro. Va detto chiaramente: una richiesta al minuto, per sempre, è comunque traffico automatico non autorizzato.
- **Altri siti e forum**: ognuno va valutato. Molti forum hanno feed RSS, che sono la via più leggera e pulita.

## 7. Domande per te prima della Fase 2

1. **60 secondi per tutte le fonti o per fonte?** Ti va bene eBay a un ritmo più lento (o con meno mercati) e Subito ogni minuto?
2. **Quanti mercati eBay ti servono davvero?** 16 mercati sono tanti. Con 3 o 4 il minuto diventa possibile.
3. **Dashboard e inviti multi utente**: li usi? Se no, posso congelarli (non toccarli e non estenderli alle nuove fonti) per tenere il lavoro più semplice.
4. **Dove gira il bot?** Il `Procfile` fa pensare a Railway, il README cita anche un Raspberry. Conta per le scelte su IP, log e consumi.
5. **Facebook Marketplace**: sei d'accordo a trattarlo come "da verificare, probabilmente non fattibile" fin da ora?
