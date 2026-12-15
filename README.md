# Monitor annunci

Bot personale che controlla gli annunci su eBay, Subito.it e altri siti di annunci europei, cerca le parole che scegli tu e ti avvisa su Telegram quando esce un annuncio nuovo o quando un prezzo scende. Si gestisce da Telegram (anche dal telefono) e da una dashboard nel browser.

Progetto didattico per uso personale.

## Indice

1. [Cosa fa](#cosa-fa)
2. [Installazione e avvio](#installazione-e-avvio)
3. [Dashboard](#dashboard)
4. [Comandi Telegram e inviti](#comandi-telegram-e-inviti)
5. [Le notifiche](#le-notifiche)
6. [Come lavora il monitor](#come-lavora-il-monitor)
7. [Ritmo e cortesia verso i siti](#ritmo-e-cortesia-verso-i-siti)
8. [Configurazione](#configurazione)
9. [Stato delle fonti](#stato-delle-fonti)
10. [Prove, test e log](#prove-test-e-log)
11. [Documenti di progetto](#documenti-di-progetto)

## Cosa fa

- Cerca le tue parole chiave su tutte le fonti attive. Le parole valgono per tutte le fonti: non ci sono filtri diversi per sito.
- Scarta gli annunci che contengono una parola esclusa.
- Ti manda una notifica per ogni annuncio nuovo e quando un annuncio già visto abbassa il prezzo.
- Ricorda cosa ha già visto, così non ti manda due volte lo stesso annuncio.
- Ti avvisa se una fonte si blocca o se smette di leggere gli annunci senza dare errori.
- Ogni fonte ha il suo ritmo: Subito ogni minuto, le altre ogni 2-5 minuti, eBay in base alla sua quota.

## Installazione e avvio

Serve Python 3.13. Dalla cartella del progetto:

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Poi crea il file `.env` partendo da `.env.example` e riempilo:

- `TELEGRAM_TOKEN`: il token del bot, da BotFather.
- `CHAT_ID`: il tuo ID Telegram (il bot te lo dice con /id).
- `EBAY_CLIENT_ID` e `EBAY_CLIENT_SECRET`: le chiavi dell'app eBay. Senza, il bot gira lo stesso ma senza eBay.
- `EBAY_ENV`: `production` (normale) o `sandbox` (prove).
- `DASHBOARD_PUBLIC_URL` e `DASHBOARD_PORT`: facoltativi, vedi [Dashboard](#dashboard).

Le chiavi stanno solo nel `.env`, che non va mai nel commit.

Avvio: `python main.py`. Per fermarlo: Ctrl+C, il bot chiude in ordine e salva lo stato.

## Dashboard

Mentre il bot gira, apri http://127.0.0.1:8765 nel browser del computer dove gira. Vedi:

- se il bot è attivo, quando parte il prossimo giro di ogni fonte e quanta quota eBay resta;
- lo stato di ogni fonte (attiva, in pausa, bloccata, in errore);
- le parole, le esclusioni, gli ultimi annunci trovati e gli eventi recenti;
- la coda delle notifiche non ancora consegnate (diventa rossa se è ferma da più di 10 minuti).

Da lì puoi anche mettere in pausa, aggiungere o togliere parole ed esclusioni, accendere o spegnere fonti. Le fonti sono divise in due riquadri, "Siti di annunci" ed "eBay": accanto a ogni sito o gruppo eBay trovi tra quanto parte il prossimo giro, la frequenza (modificabile), il pulsante per controllare subito e l'interruttore. Per i siti la frequenza in `config.py` è la più veloce ammessa; per eBay il limite dipende dalla quota. `/timer` su Telegram imposta insieme i due gruppi eBay. Se la porta 8765 è occupata, cambiala con `DASHBOARD_PORT` nel `.env`.

La dashboard web si apre solo da quel computer. Dal telefono si usa il pannello Telegram, qui sotto: ha gli stessi comandi e non espone nulla su internet.

### Dashboard da un altro dispositivo (facoltativo, spento)

Metti in `DASHBOARD_PUBLIC_URL` l'indirizzo pubblico del server (per esempio quello del tunnel Cloudflare, quando il bot girerà su un Raspberry). Da quel momento /dashboard ti manda un link personale: vale 10 minuti, si usa una volta sola, e il browser con cui lo apri resta collegato per 30 giorni. Chi apre l'indirizzo senza link vede solo "accesso richiesto". /revoca_dashboard scollega tutti i browser. Usa sempre un indirizzo https.

## Comandi Telegram e inviti

/menu apre il pannello a pulsanti, che funziona dovunque giri il bot (Mac o Raspberry). La prima schermata dice se il monitor è attivo e quali siti sono bloccati o in errore. Da lì:

- **Siti** ed **eBay**: tocca una fonte per vederne lo stato e il prossimo controllo, controllarla subito, accenderla o spegnerla e cambiarne la frequenza. Per eBay puoi scegliere anche i singoli mercati.
- **Parole** ed **Escluse**: aggiungi e togli.
- **Frequenze**: tutte in una schermata.
- **Ultimi annunci**, **Stato completo**, **Avvisi**: cosa ha trovato e cosa non va.
- **Controlla tutto**, **Pausa**: valgono per tutte le fonti.
- **Persone**: inviti e rimozioni, solo per il proprietario.

Le scorciatoie:

| Comando | Cosa fa |
|---|---|
| /aggiungi | aggiunge parole da monitorare (più parole separate da virgola) |
| /rimuovi | toglie una parola |
| /escludi, /includi | aggiunge o toglie parole da escludere |
| /timer | vedi e cambia le frequenze; /timer 300 imposta insieme i gruppi eBay |
| /mercati | gestisce tutte le fonti |
| /stato | stato del monitor e consumo della quota eBay |
| /dashboard, /revoca_dashboard | indirizzo della dashboard web, scollega i browser |
| /invita, /utenti | crea un link d'invito, vedi e rimuovi le persone collegate |
| /pausa, /riprendi | ferma e riprende il monitoraggio |
| /annulla | annulla l'inserimento in corso |

Le persone invitate ricevono le stesse notifiche e condividono le stesse parole.

## Le notifiche

Ogni notifica contiene parola cercata, titolo, prezzo, sito, luogo, data di pubblicazione (quando il sito la dà) e link, più fino a 4 foto. Per Subito, Kleinanzeigen e Gumtree il bot scarica le foto e le carica lui, perché Telegram non riesce a prenderle da solo.

Se Telegram non risponde, la notifica non si perde: finisce in una coda salvata nel database e il bot riprova con attese crescenti (da 30 secondi a 15 minuti). Dopo 24 ore senza successo la scarta.

La data mostrata è nell'ora italiana. Dove il sito non dà una data vera (Marktplaats, 2dehands) la riga non compare: meglio niente che una data inventata.

## Come lavora il monitor

- **Gruppi di fonti.** Ogni fonte, o gruppo di fonti, ha un suo giro indipendente. Se un sito è lento o bloccato, gli altri vanno avanti.
- **Solo annunci nuovi.** Quando aggiungi una parola, il bot notifica solo gli annunci pubblicati dopo, con un margine di 15 minuti.
- **Dopo uno spegnimento.** Quando riparte, recupera al massimo le ultime 2 ore (`MAX_CATCHUP_HOURS`). Così, dopo giorni da spento, non ti arriva una valanga di annunci vecchi.
- **Prezzi.** Se un annuncio già visto abbassa il prezzo, arriva una notifica "Prezzo ribassato". I rialzi vengono ignorati.
- **Doppioni.** Su eBay lo stesso annuncio visto in più mercati arriva una volta sola. Tra siti diversi invece non si fa deduplica.
- **Guasti silenziosi.** Se un sito risponde ma il bot non riesce più a leggere gli annunci (il formato è cambiato), la fonte va in errore e lo vedi in /stato e in dashboard.
- **Blocchi.** Se un sito risponde 403 o 429, il bot si ferma su quel sito per un'ora e lo segnala.

### Il limite di eBay

eBay concede 5000 ricerche al giorno. Ogni giro fa una ricerca per mercato, e raggruppa fino a 5 parole in una sola ricerca. I 16 mercati sono divisi in due gruppi:

- **veloci** (Italia, Germania, Francia, Spagna, Austria, Belgio, Olanda, Svizzera, Regno Unito): 80% della quota, un giro ogni 3-4 minuti circa;
- **lenti** (Irlanda, Polonia, USA, Canada, Australia, Hong Kong, Singapore): 20% della quota, un giro ogni 11 minuti circa.

Se imposti un timer più corto di quanto la quota permette, il bot usa comunque il minimo sostenibile e te lo dice in /timer. Per andare più veloce puoi spegnere mercati che non ti servono, o chiedere più quota a eBay con l'Application Growth Check (gratuito).

## Ritmo e cortesia verso i siti

Il monitor non interroga i siti a ritmo di metronomo:

- ogni attesa tra due giri varia a caso del 15% (`INTERVAL_JITTER`): un giro "ogni 60 s" parte tra 51 e 69 secondi. Per eBay la variazione va solo in più, per non sforare la quota;
- dentro un giro, le ricerche delle varie parole partono a 0,5-1,5 secondi l'una dall'altra (`REQUEST_STAGGER_SECONDS`), non tutte insieme;
- al massimo 1-2 richieste contemporanee per sito;
- dopo un 403 o 429 il bot si ferma su quel sito per un'ora, senza insistere.

Non serve a nascondere il bot. Il monitor si presenta sempre con lo stesso User-Agent onesto, "annunci-monitor/2.0 (uso personale)". Serve a pesare poco sui siti e a evitare i picchi di richieste, che sono la prima cosa che fa scattare i limiti. Non usiamo finti browser, proxy o trucchi per superare i controlli anti-bot (vedi `docs/protezioni-anti-bot.md`).

## Configurazione

Parole, esclusioni, timer, fonti spente e storico stanno nel database `monitor.db`. Si cambiano dal bot o dalla dashboard.

Le impostazioni tecniche stanno in `config.py`. Le principali:

| Impostazione | Cosa regola |
|---|---|
| `EBAY_GROUPS`, `EBAY_ONLY_LOCAL_ITEMS`, `CROSS_MARKET_DEDUP` | gruppi e quota dei mercati eBay, solo oggetti del paese, un solo avviso per annuncio |
| `SUBITO_*` | ritmo, dimensione pagine e pausa dopo un blocco di Subito |
| `GROUP_INTERVALS` | ritmo delle altre fonti (Marktplaats, Kleinanzeigen, Gumtree...) |
| `OLX_ENABLED`, `KLEINANZEIGEN_ENABLED`, `GUMTREE_UK_ENABLED`, `MARKTPLAATS_SITES` | quali fonti esistono |
| `ON_LISTING_CHANGE` | cosa fare quando un annuncio cambia prezzo (oggi: solo ribassi) |
| `MAX_PHOTOS`, `UPLOAD_PHOTOS_FOR_SOURCES` | quante foto mandare e per quali siti caricarle |
| `MAX_CATCHUP_HOURS`, `NEW_KEYWORD_LOOKBACK_MINUTES` | quanto recuperare dopo uno stop e per una parola nuova |
| `INTERVAL_JITTER`, `REQUEST_STAGGER_SECONDS` | variazione del ritmo, vedi sopra |
| `DISPLAY_TIMEZONE` | fuso orario delle date nelle notifiche |

## Stato delle fonti

Aggiornato al 7 dicembre 2026.

### Implementate e funzionanti

| Fonte | Come | Ritmo | Limiti |
|---|---|---|---|
| eBay (16 mercati) | API ufficiale Browse, con chiavi OAuth | veloci ~3-4 min, lenti ~11 min | quota di 5000 richieste al giorno |
| Subito.it | JSON pubblico usato dal sito, più un controllo "ci sono novità?" di pochi byte | 60 s | protezione DataDome presente: oggi passa, domani potrebbe bloccare; il robots.txt vieta quel percorso |
| Marktplaats.nl | JSON pubblico usato dal sito | 2 min | niente ora di pubblicazione: la notifica non ha data, e gli annunci usciti a bot spento non arrivano |
| 2dehands.be | stesso sistema di Marktplaats | 2 min | gli stessi di Marktplaats |
| Kleinanzeigen.de | pagina HTML dei risultati | 5 min | protezione Akamai presente; per gli annunci vecchi c'è solo il giorno; l'HTML può cambiare |
| Gumtree UK | pagina HTML dei risultati (dati letti da un elenco interno alla pagina) | 5 min | solo età approssimata ("15 mins"); i venditori ripubblicano spesso e riempiono i risultati |

Solo eBay ha un'API ufficiale con regole scritte. Gli altri siti usano JSON o HTML pensati per le loro pagine, che possono cambiare senza preavviso. Per questo c'è il controllo dei guasti silenziosi.

### Provate e non riuscite

- **OLX.pl**: risponde 403 alle richieste del monitor. Spenta (`OLX_ENABLED = False`), il codice resta.
- **Gumtree Australia**: risponde con una "Browser Challenge" anti-bot.
- **Wallapop**: l'API c'è, ma un firewall (CloudFront) rifiuta tutto ciò che non è la loro web app. Per passare bisognerebbe fingersi l'app. Alternativa: gli avvisi delle ricerche salvate nell'app Wallapop.
- **ferrarichat.com**: challenge Cloudflare, anche sul feed RSS.
- **Facebook Marketplace**: escluso dall'inizio, perché serve il login.

### Non provate, probabilmente fattibili

Stima, da confermare con una prova come per le altre:

- **ferrarista.club**: la sezione "Petites annonces" del forum è HTML pubblico, senza RSS.
- **Bazoš.cz**: sito semplice in HTML.
- **Willhaben.at**: le pagine contengono già i dati in JSON.
- **Sbazar.cz** e **Aukro.cz**: siti con API JSON usate dalla pagina.
- **Ricardo.ch** e **Catawiki**: probabile JSON, protezioni da verificare. Catawiki è fatta di aste a tempo, quindi un controllo al minuto serve meno.

### Non provate, probabilmente non fattibili

Stima basata sulle protezioni note di questi siti:

- **Vinted**: anti-bot aggressivo, e l'API vuole una sessione del browser.
- **Leboncoin.fr**: DataDome in modalità severa, blocca anche le richieste semplici.
- **Milanuncios**: stesso gruppo di Wallapop, con protezioni simili.

Se un sito blocca, il monitor si ferma e lo documentiamo qui.

## Prove, test e log

- **Prova di una fonte dal vivo**, senza bot e senza Telegram: `python check_fonti.py "ferrari f40"` (tutte le fonti nuove) oppure `python check_fonti.py "ferrari f40" gumtree` (una sola). Per Subito ed eBay ci sono `check_subito.py` e `check_ebay.py`.
- **Test automatici**: `pip install -r requirements-dev.txt`, poi `python -m pytest -q`.
- **Log**: oltre che nel Terminale, finiscono in `logs/monitor.log` (al massimo 5 file da 2 MB).

## Documenti di progetto

In `docs/`:

- `fase-1-analisi.md`: analisi del codice di partenza;
- `fase-2-requisiti.md`: requisiti e decisioni;
- `fase-3-architettura.md`: architettura;
- `fase-4-fonti.md`: analisi delle fonti;
- `fase-5-stack.md`: librerie e strumenti;
- `protezioni-anti-bot.md`: come i siti riconoscono i bot, spiegato semplice.
