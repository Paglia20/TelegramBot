# Monitor annunci

Controlla 16 mercati eBay (Italia, Germania, Svizzera, Francia, Belgio, Olanda, Austria, Spagna, Polonia, Irlanda, Regno Unito, USA, Canada, Australia, Hong Kong e Singapore) tramite la Browse API ufficiale e manda su Telegram i nuovi annunci che contengono le tue parole. Parole, esclusioni, timer e mercati si gestiscono dal bot.

## Dashboard

Mentre il bot gira, apri http://127.0.0.1:8765 nel browser del computer dove gira. Vedi se il bot è attivo, quante chiamate eBay ti restano, lo stato di ogni mercato, le parole, gli ultimi annunci trovati e gli eventi recenti. Da lì puoi anche mettere in pausa, aggiungere o togliere parole ed esclusioni, attivare mercati e cambiare il timer. La pagina è raggiungibile solo dal tuo computer. Se la porta 8765 è occupata, cambiala con `DASHBOARD_PORT` nel file `.env`.

### Dashboard da link Telegram

Metti nel file `.env` l'indirizzo pubblico del server (su Railway è il dominio che ti assegna, su un Raspberry quello del tunnel Cloudflare). Da quel momento il comando /dashboard, o il bottone "Dashboard" in /menu, ti manda un link personale: vale 10 minuti, si usa una volta sola e il browser con cui lo apri resta collegato per 30 giorni. Chi apre l'indirizzo senza link vede solo "accesso richiesto". Se perdi il telefono o pensi che un link sia finito nelle mani sbagliate, /revoca_dashboard scollega tutti i browser. Usa sempre un indirizzo https.

## Comandi

/menu apre il pannello con i bottoni. Poi ci sono le scorciatoie: /aggiungi, /rimuovi, /escludi, /includi, /timer, /mercati, /stato, /dashboard, /pausa, /riprendi. Puoi aggiungere più parole insieme separandole con una virgola.

## Il limite di eBay

eBay concede 5000 ricerche al giorno. Ogni ciclo fa una ricerca per mercato (le parole vengono raggruppate in una sola ricerca, fino a 5 per volta). Con tutti i 16 mercati attivi il ciclo più veloce sostenibile è circa ogni 5 minuti; con 7 mercati circa ogni 2 minuti e un quarto. I mercati aggiunti in futuro partono accesi, quelli che hai spento restano spenti. Se imposti un timer più corto il programma usa comunque il minimo sostenibile e te lo dice in /timer. Per andare più veloce: disattiva mercati che non ti servono, oppure chiedi più quota a eBay con l'Application Growth Check (gratuito).

## Impostazioni avanzate

Tutto in cima a `config.py`: cosa fare quando un annuncio cambia prezzo (`ON_LISTING_CHANGE`), la deduplicazione tra mercati, quante foto mandare, se cercare solo oggetti che si trovano nel paese del mercato (`EBAY_ONLY_LOCAL_ITEMS`).

Parole, esclusioni, timer e storico stanno in `monitor.db`. Il programma non ti manda mai annunci vecchi: per ogni parola notifica solo quelli pubblicati dopo che l'hai aggiunta, con un margine di 15 minuti.

## Subito.it

Oltre a eBay il monitor controlla Subito.it ogni 60 secondi, con le stesse parole. Non scarica le pagine: usa l'endpoint JSON del sito e, tra un controllo e l'altro, chiede solo "ci sono novità?" (poche decine di byte). Se Subito risponde 403 o 429 il monitor si ferma su Subito per un'ora e ti avvisa. Subito si accende e si spegne da /mercati come i mercati eBay. Impostazioni in `config.py` (sezione `SUBITO_`). Prova a mano: `python check_subito.py "ferrari f40"`.

I mercati eBay sono divisi in due gruppi con ritmi diversi (`EBAY_GROUPS` in `config.py`): i veloci usano l'80% della quota, i lenti il 20%.

## Stato delle fonti

Aggiornato al 7 dicembre 2026. Prova a mano di una fonte: `python check_fonti.py "ferrari f40"` (tutte) oppure `python check_fonti.py "ferrari f40" gumtree` (una sola).

### Implementate e funzionanti

| Fonte | Come | Ritmo | Limiti |
|---|---|---|---|
| eBay (16 mercati) | API ufficiale Browse, con chiavi OAuth | veloci ~3-4 min, lenti ~11 min | quota di 5000 richieste al giorno, divisa 80/20 tra mercati veloci e lenti |
| Subito.it | JSON pubblico usato dal sito, più un controllo "ci sono novità?" da pochi byte | 60 s | protezione DataDome presente: oggi passa, domani potrebbe bloccare; robots.txt vieta quel percorso |
| Marktplaats.nl | JSON pubblico usato dal sito | 2 min | niente ora di pubblicazione: la notifica non ha data, e gli annunci usciti a bot spento non arrivano |
| 2dehands.be | stesso sistema di Marktplaats | 2 min | gli stessi di Marktplaats |
| Kleinanzeigen.de | pagina HTML dei risultati | 5 min | protezione Akamai presente; per gli annunci vecchi c'è solo il giorno; l'HTML può cambiare |
| Gumtree UK | pagina HTML dei risultati (dati letti da un elenco interno alla pagina) | 5 min | solo età approssimata ("15 mins"); i venditori ripubblicano spesso e riempiono i risultati |

Rispetto a un'API ufficiale, JSON e HTML del sito possono cambiare senza preavviso. Per questo il monitor avvisa se un sito risponde ma non riesce più a leggere gli annunci.

### Provate e non riuscite

- **OLX.pl**: risponde 403 alle richieste del monitor. Spenta (`OLX_ENABLED = False`), il codice resta.
- **Gumtree Australia**: risponde con una "Browser Challenge" anti-bot.
- **Wallapop**: l'API c'è, ma un firewall (CloudFront) rifiuta tutto ciò che non è la loro web app. Per passare bisognerebbe fingersi l'app. Alternativa: gli avvisi delle ricerche salvate nell'app Wallapop.
- **ferrarichat.com**: challenge Cloudflare, anche sul feed RSS.
- **Facebook Marketplace**: escluso dall'inizio (serve login).

### Non provate, probabilmente fattibili

Stima, da verificare con una prova come per le altre:

- **ferrarista.club**: la sezione "Petites annonces" del forum è HTML pubblico, senza RSS.
- **Bazoš.cz**: sito semplice in HTML.
- **Willhaben.at**: le pagine contengono già i dati in JSON.
- **Sbazar.cz** e **Aukro.cz**: siti con API JSON usate dalla pagina.
- **Ricardo.ch** e **Catawiki**: probabile JSON, protezioni da verificare. Catawiki è fatta di aste a tempo, quindi serve meno un controllo al minuto.

### Non provate, probabilmente non fattibili

Stima basata sulle protezioni note di questi siti:

- **Vinted**: anti-bot aggressivo, e l'API vuole una sessione del browser.
- **Leboncoin.fr**: DataDome in modalità severa, blocca anche richieste semplici.
- **Milanuncios**: stesso gruppo di Wallapop e protezioni simili.

Se un sito blocca, il monitor si ferma e lo documentiamo qui. Non usiamo finti browser, proxy o trucchi per superare i controlli.

## Ritmo e cortesia verso i siti

Il monitor non interroga i siti a ritmo di metronomo:

- ogni attesa tra due giri varia a caso del 15% (`INTERVAL_JITTER`): un giro "ogni 60 s" parte tra 51 e 69 s. Per eBay la variazione è solo in più, per non sforare la quota;
- dentro un giro, le ricerche delle varie parole partono scaglionate di 0,5-1,5 s l'una dall'altra (`REQUEST_STAGGER_SECONDS`), non tutte insieme;
- al massimo 1-2 richieste contemporanee per sito;
- dopo un 403 o 429 il monitor si ferma su quel sito per un'ora e ti avvisa, senza insistere.

Non serve a nascondere il bot: il monitor si presenta sempre con lo stesso User-Agent onesto ("annunci-monitor/2.0 (uso personale)"). Serve a pesare poco sui siti e a non creare picchi di richieste, che sono la prima cosa che fa scattare i limiti. Non usiamo finti browser, proxy o trucchi per superare i controlli anti-bot (vedi `docs/protezioni-anti-bot.md`).

## Log e test

I log finiscono anche in `logs/monitor.log` (massimo 5 file da 2 MB). Per i test: `pip install -r requirements-dev.txt` e poi `python -m pytest -q`.

Documenti di progetto in `docs/`.
