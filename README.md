# Monitor annunci

Bot personale che controlla gli annunci su eBay, Subito.it e altri siti di annunci europei, cerca le parole che scegli tu e ti avvisa su Telegram quando esce un annuncio nuovo o quando un prezzo scende. Si gestisce da Telegram (anche dal telefono) e da una dashboard nel browser.


## Indice

1. [Cosa fa](#cosa-fa)
2. [Installazione e avvio](#installazione-e-avvio)
3. [Dashboard](#dashboard)
4. [Comandi Telegram e inviti](#comandi-telegram-e-inviti)
5. [Le notifiche](#le-notifiche)
6. [Parole, fonti e prezzi](#parole-fonti-e-prezzi)
7. [Come lavora il monitor](#come-lavora-il-monitor)
8. [Il database](#il-database)
9. [Ritmo e cortesia verso i siti](#ritmo-e-cortesia-verso-i-siti)
10. [Configurazione](#configurazione)
11. [Stato delle fonti](#stato-delle-fonti)

## Cosa fa

- Cerca le tue parole chiave su tutte le fonti attive. Ogni parola vale per tutte le fonti, oppure solo per quelle che scegli, e può avere un limite di prezzo.
- Scarta gli annunci che contengono una parola esclusa.
- Ti manda una notifica per ogni annuncio nuovo e quando un annuncio già visto abbassa il prezzo.
- Ricorda cosa ha già visto, così non ti manda due volte lo stesso annuncio.
- Ti avvisa se una fonte si blocca o se smette di leggere gli annunci senza dare errori.
- Ogni fonte ha il suo ritmo: Subito ogni minuto, le altre ogni 2-15 minuti, eBay in base alla sua quota.
- Nei forum Ferrari legge anche il testo delle discussioni e ti avvisa delle risposte nuove.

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
- `MINIAPP_URL`, `DASHBOARD_PORT`, `MINIAPP_PORT` e `DASHBOARD_PUBLIC_URL`: facoltativi, vedi [Dashboard](#dashboard).

Le chiavi stanno solo nel `.env`, che non va mai nel commit.

Avvio: `python main.py`. Per fermarlo: Ctrl+C, il bot chiude in ordine, salva lo stato e ti scrive su Telegram che è spento. Lo fa anche se chiudi la finestra del terminale o lo ferma systemd. Il messaggio non può arrivare se il bot si blocca, se manca la corrente o la rete, o se il computer va in stop.

### Com'è organizzata la cartella

| Cartella o file       | Cosa contiene                                                             |
| --------------------- | ------------------------------------------------------------------------- |
| `main.py`             | avvio del bot                                                             |
| `src/`                | il codice del bot; `src/config.py` sono le impostazioni                   |
| `src/sources/`        | un file per ogni sito di annunci                                          |
| `web/`                | le pagine della dashboard e della mini app                                |
| `scripts/`            | controlli a mano, per esempio `python scripts/check_subito.py "ferrari f40"` |
| `tests/`              | i test: `python -m pytest` (serve `pip install -r requirements-dev.txt`)  |
| `data/`               | database, copie di sicurezza e log. Non va su GitHub                      |
| `docs/`               | documentazione personale. Non va su GitHub                                |

## Dashboard

Ci sono due dashboard. Mostrano gli stessi dati e comandano lo stesso bot: una parola aggiunta dal telefono compare subito anche sul computer. Funzionano solo mentre il bot è acceso.

Se nessuna delle due è raggiungibile, resta `/menu` nel bot.

### Cosa vogliono dire i colori e gli stati

| Colore         | Significato                                                            |
| -------------- | ---------------------------------------------------------------------- |
| verde          | la fonte risponde                                                      |
| giallo         | risponde solo una parte dei mercati, oppure aspetta il primo controllo |
| rosso          | non risponde                                                           |
| grigio o vuoto | l'hai spenta tu                                                        |

Quando una fonte è rossa, accanto c'è il motivo:

- **Bloccata dal sito (403 o 429)**: il sito ha rifiutato il bot. Il bot si ferma su quel sito e mostra a che ora riprova. Non devi fare niente.
- **Errore**: il sito non risponde, oppure il formato delle pagine è cambiato. Il bot riprova da solo, con attese sempre più lunghe.
- **Quota finita**: vale solo per eBay. Riprende quando la quota si azzera.

### Dashboard del computer

Con il bot acceso apri http://127.0.0.1:8765. La pagina si aggiorna da sola.

- **In alto**: lo stato del monitor, che diventa rosso anche quando Telegram non riceve le notifiche da più di 10 minuti. Accanto, il pulsante **Pausa** e **Controlla tutto**, che fa partire subito un controllo di tutte le fonti.
- **Chiamate eBay rimaste oggi**: quanta quota resta, quando si azzera e quanta ne userai al ritmo attuale.
- **Annunci notificati e doppioni evitati oggi.**
- **Siti di annunci**: una riga per sito, con stato, prossimo controllo, frequenza, pulsante per controllarlo subito e interruttore.
- **eBay**: due gruppi, veloci e lenti, per restare nella quota. Clicca sul nome per accendere o spegnere i singoli mercati.
- **Parole monitorate, perenni ed escluse**: scrivi una o più parole separate da virgola.
- **Ultimi annunci notificati**: gli ultimi 20, con il link.
- **Eventi**: cosa sta facendo il bot. "Solo avvisi ed errori" nasconde il resto.

**Frequenze.** Puoi rallentare un sito, ma non andare più veloce del valore in `src/config.py`, per non pesare sul sito. Per eBay il limite dipende dalla quota. `/timer` nel bot cambia insieme i due gruppi eBay.

**Se non si apre**: controlla che il bot sia acceso. Se la porta 8765 è occupata, scegline un'altra con `DASHBOARD_PORT` nel `.env`.

### Mini app sul telefono

Si apre dal pulsante **Dashboard** accanto al campo di testo, dalla prima riga di `/menu` oppure con `/dashboard`. In alto ci sono sempre lo stato e il pulsante **Pausa**. In basso ci sono cinque pagine:

| Pagina              | Cosa ci fai                                                                                                                                                                                                                      |
| ------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Fonti**     | Vedi prima quelle che non rispondono, poi quelle attive in ordine di priorità, poi quelle spente. Tocca una fonte per accenderla, spegnerla, controllarla subito o cambiarne la frequenza. Dentro eBay trovi i singoli mercati. |
| **Priorità** | Trascini le fonti dalla maniglia, oppure usi le frecce. "Torna all'ordine iniziale" annulla le tue modifiche.                                                                                                                    |
| **Parole**    | Aggiungi e togli le parole cercate e quelle escluse. Accanto a ogni parola vedi quanti annunci ha trovato. Tocca una parola per scegliere dove cercarla o metterle un limite di prezzo.                                          |
| **Annunci**   | Cerchi tra gli annunci già trovati, con i filtri qui sotto. La stella salva un annuncio, e **Salvati** mostra solo quelli.                                                                                                |
| **Altro**     | Numeri di oggi, spazio del database, quota eBay, avvisi ed errori. Il proprietario può anche invitare e rimuovere persone e usare [Clear Database](#il-database).                                                                |

**I filtri della pagina Annunci**

- **Parola**: una delle tue parole, comprese quelle tolte che hanno ancora annunci nello storico.
- **Fonte**: un sito, tutto eBay o un solo mercato eBay.
- **Prezzo da, fino a**: in euro. Puoi riempire anche uno solo dei due campi.
- I filtri si sommano e cercano in tutto lo storico, cioè negli ultimi 45 giorni, non solo tra gli ultimi arrivati. "Togli filtri" li azzera.
- I prezzi in altre valute vengono convertiti con i cambi scritti in `EURO_RATES`, in `src/config.py`. Sono indicativi e non si aggiornano da soli.
- Con un filtro sul prezzo non vedi gli annunci senza prezzo, per esempio quelli di Catawiki.

I filtri servono a cercare: non cambiano le notifiche che ricevi. Per quelle ci sono le fonti e i prezzi di ogni parola, spiegati in [Parole, fonti e prezzi](#parole-fonti-e-prezzi).

### Sicurezza

- **Computer**: la dashboard ascolta solo su 127.0.0.1, quindi dalla rete di casa e da internet non si raggiunge.
- **Telefono**: l'indirizzo è pubblico, ma chi non è autorizzato vede una pagina senza dati. Telegram firma l'identità di chi apre la pagina, e il bot controlla firma, scadenza e lista delle persone.
- La lista si ricontrolla a ogni richiesta: chi rimuovi è fuori subito. L'accesso scade comunque dopo 12 ore.
- `/revoca_dashboard` scollega tutti. `sudo tailscale funnel reset` toglie la mini app da internet.
- Il punto critico è `TELEGRAM_TOKEN`: chi lo ha può fingersi te. Non condividerlo.

## Comandi Telegram e inviti

/menu apre il pannello a pulsanti, che funziona dovunque giri il bot (Mac o Raspberry). La prima schermata divide le fonti in tre gruppi: quelle che **non rispondono**, quelle **attive** e quelle **spente**. Verde vuol dire che la fonte risponde, giallo che risponde solo in parte o aspetta il primo controllo, rosso che non risponde, blu che è accesa ma nessuna parola la usa, bianco che è spenta. Il numero è la priorità. Da lì:

- **Fonti**: tocca una fonte per vederne lo stato, controllarla subito, accenderla o spegnerla, cambiarne frequenza e priorità. Per eBay puoi scegliere anche i singoli mercati.
- **Priorità**: tocca una fonte e spostala con Su, Giù, Per prima, Per ultima. "Ordine iniziale" torna a `SOURCE_PRIORITY` in `src/config.py`.
- **Parole**: aggiungi e togli, anche le parole escluse. Tocca una parola per le sue fonti e il suo limite di prezzo.
- **Ultimi annunci**, con dentro i **Salvati**, e **Pausa**.
- **Altro**: controllo immediato di tutto, frequenze, avvisi, stato completo, persone e [Clear Database](#il-database) (solo per il proprietario).

La priorità decide l'ordine negli elenchi e chi invia per primo quando più fonti hanno annunci pronti nello stesso momento. Non ritarda nessuno ad aspettare le altre fonti: ogni sito ha il suo ritmo, quindi un annuncio di una fonte in fondo arriva comunque appena trovato. Se una fonte ha già iniziato a inviare, finisce prima lei.

Le scorciatoie:

| Comando                       | Cosa fa                                                              |
| ----------------------------- | -------------------------------------------------------------------- |
| /aggiungi                     | aggiunge parole da monitorare (più parole separate da virgola)      |
| /rimuovi                      | toglie una parola                                                    |
| /escludi, /includi            | aggiunge o toglie parole da escludere                                |
| /perenni                      | mostra le parole perenni; /perenni parts, car     le aggiunge        |
| /salvati                      | mostra gli annunci che hai salvato                                   |
| /timer                        | vedi e cambia le frequenze; /timer 300 imposta insieme i gruppi eBay |
| /mercati                      | gestisce tutte le fonti                                              |
| /priorita                     | sceglie quali fonti vengono prima                                    |
| /stato                        | stato del monitor e consumo della quota eBay                         |
| /dashboard, /revoca_dashboard | apre la dashboard, scollega tutti                                    |
| /invita, /utenti              | crea un link d'invito, vedi e rimuovi le persone collegate           |
| /pausa, /riprendi             | ferma e riprende il monitoraggio                                     |
| /annulla                      | annulla l'inserimento in corso                                       |

Le persone invitate ricevono le stesse notifiche e condividono le stesse parole. Gli annunci salvati invece sono personali.

## Le notifiche

Ogni notifica contiene parola cercata, titolo, prezzo, sito, luogo, data di pubblicazione (quando il sito la dà) e link, più fino a 4 foto. Per Subito, Kleinanzeigen e Gumtree il bot scarica le foto e le carica lui, perché Telegram non riesce a prenderle da solo.

Se Telegram non risponde, la notifica non si perde: finisce in una coda salvata nel database e il bot riprova con attese crescenti (da 30 secondi a 15 minuti). Dopo 24 ore senza successo la scarta.

La data mostrata è nell'ora italiana. Dove il sito non dà una data vera (Marktplaats, 2dehands) la riga non compare: meglio niente che una data inventata.

Sotto ogni notifica ci sono tre pulsanti:

- **Apri annuncio**.
- **Salva**: mette l'annuncio tra i tuoi salvati. Li ritrovi nella pagina Annunci della mini app o con /salvati. Restano anche dopo i 45 giorni dello storico, finché non li togli. Il bot conserva i dati e il link: se il venditore cancella l'annuncio, il link smette di funzionare.
- **Escludi parola**: propone le parole del titolo e ne scegli una. Da quel momento gli annunci che la contengono non arrivano più, per nessuna ricerca. Subito dopo compare il pulsante per annullare.

Quando l'annuncio ha più foto, i pulsanti arrivano in un secondo messaggio senza suono, perché Telegram non li permette sotto un album.

## Parole, fonti e prezzi

Una parola nuova si cerca in tutte le fonti e senza limiti di prezzo. Dalla pagina Parole della mini app, o da /menu, puoi cambiare:

- **Dove cercarla**: tutte le fonti, oppure solo alcune. eBay conta come una fonte sola, con tutti i suoi mercati. Una fonte accesa che nessuna parola usa non viene contattata.
- **Limite di prezzo** (facoltativo): minimo, massimo o tutti e due, in euro. Gli annunci senza prezzo arrivano comunque. Per le aste il minimo non conta, perché il prezzo parte basso. Se un annuncio troppo caro scende sotto il massimo, ti avviso in quel momento.

### I tre campi di parole

- **Parole cercate** (o monitorate): cosa vuoi trovare, per esempio "f355".
- **Parole perenni**: aggiungono ricerche, non filtrano niente. Con "ferrari f40" e le perenni "parts" e "car" il monitor cerca "ferrari f40", "ferrari f40 parts" e "ferrari f40 car". Un annuncio trovato due volte arriva una volta sola.
- **Parole escluse**: se una è nel titolo, l'annuncio viene ignorato.

Le ricerche in più vanno piano apposta, per non consumare la quota di eBay e non farsi bloccare: ogni sito ne fa una ogni 10 minuti (20 o 30 su Aukro, Catawiki e Vinted), ogni mercato eBay una ogni 2 ore, a turno. La ricerca normale mantiene il suo ritmo sui siti; su eBay rallenta di poco. Con 2 parole cercate e 2 perenni le combinazioni sono 4, quindi il giro completo dura 40 minuti sulla maggior parte dei siti e 8 ore su eBay: meglio tenere poche perenni. I tempi sono in `src/config.py` (`ALWAYS_SEARCH_SECONDS`, `EBAY_ALWAYS_SEARCH_SECONDS`), le fonti si scelgono dalla pagina Parole.

Aspettati pochi annunci nuovi: la ricerca semplice è ordinata dal più recente e di solito li contiene già. I forum e FerrariChat Ads vengono letti per intero, quindi lì non c'è nessuna ricerca in più.

Se un annuncio corrisponde a più parole, ti arriva una notifica sola che le elenca tutte, e nella pagina Annunci lo trovi filtrando per ciascuna. Quando aggiungi una parola, il bot la associa anche agli annunci già nello storico, senza mandarti altri avvisi.

Se allarghi una parola ad altre fonti o alzi il limite di prezzo, non ti arrivano gli annunci vecchi: solo quelli nuovi da lì in poi.

### Recupero: quanto tornare indietro

Di base il monitor ti manda solo le novità: dopo uno spegnimento recupera al massimo 2 ore dai siti e 3 giorni dai forum, e per una parola appena aggiunta parte da quel momento. Nella scheda di ogni fonte puoi scegliere un altro valore: 2 ore, 6 ore, 24 ore, 3 giorni, 1 settimana, 1 mese, 1 anno o sempre. Nella mini app è uno slider, in /menu sono pulsanti. eBay ha un valore solo per tutti i mercati.

Con un valore scelto ti arrivano tutti gli annunci di quel periodo che non hai ancora ricevuto, anche per le parole appena aggiunte e dopo Clear Database. Con "Predefinito" torni al comportamento di base.

**Nell'uso normale tieni un valore basso, fino a 3 giorni. Quelli alti servono solo per una prova.** Il monitor legge più pagine, quindi il sito può bloccarlo, e possono arrivare centinaia di messaggi. Per contenere il rischio:

- legge le parole a turno, una pagina vecchia per giro, al massimo 10 per parola (`WINDOW_MAX_PAGES`); su eBay 3 da 200 annunci per mercato;
- invia 10 annunci vecchi per volta (`WINDOW_SEND_PER_CYCLE`), e quelli appena usciti passano davanti;
- se riporti il valore in basso, quelli vecchi ancora in attesa non partono più.

Non tutti i siti permettono di tornare indietro quanto vuoi, quindi "sempre" vuol dire "fin dove arrivo":

| Fonte | Fin dove arrivo |
| --- | --- |
| eBay, Subito, Kleinanzeigen, Willhaben, Catawiki, Sbazar | pagine vecchie, fino al limite |
| Marktplaats, 2dehands | come sopra, ma dalle 24 ore in su: il sito dice solo il giorno |
| Vinted | annunci vecchi solo con "sempre": il sito non dice la data |
| Ricardo, Aukro, Bazoš, Gumtree | solo la prima pagina |
| Forum e FerrariChat Ads | solo quello che il sito mostra nel feed o nella pagina |

## Come lavora il monitor

- **Gruppi di fonti.** Ogni fonte, o gruppo di fonti, ha un suo giro indipendente. Se un sito è lento o bloccato, gli altri vanno avanti.
- **Solo annunci nuovi.** Quando aggiungi una parola, il bot notifica solo gli annunci pubblicati dopo, con un margine di 15 minuti.
- **Dopo uno spegnimento.** Quando riparte, recupera al massimo le ultime 2 ore (`MAX_CATCHUP_HOURS`), 3 giorni per i due forum, che sono lenti (`FORUM_CATCHUP_HOURS`). Così, dopo giorni da spento, non ti arriva una valanga di annunci vecchi.
- **Prezzi.** Se un annuncio già visto abbassa il prezzo, arriva una notifica "Prezzo ribassato". I rialzi vengono ignorati.
- **Doppioni.** Su eBay lo stesso annuncio visto in più mercati arriva una volta sola. Tra siti diversi invece non si fa deduplica.
- **Guasti silenziosi.** Se un sito risponde ma il bot non riesce più a leggere gli annunci (il formato è cambiato), la fonte va in errore e lo vedi in /stato e in dashboard.
- **Blocchi.** Se un sito risponde 403 o 429, il bot si ferma su quel sito per un'ora e lo segnala.

### Il limite di eBay

eBay concede 5000 ricerche al giorno. Ogni giro fa una ricerca per mercato, e raggruppa fino a 5 parole in una sola ricerca. I mercati sono divisi in due gruppi:

- **veloci** (Italia, Germania, Francia, Spagna, Austria, Belgio, Olanda, Svizzera, Regno Unito): 80% della quota, un giro ogni 3-4 minuti circa;
- **lenti** (Irlanda, Polonia, USA, Canada, Australia, Hong Kong, Singapore, resto del mondo): 20% della quota, un giro ogni 13 minuti circa.

Se imposti un timer più corto di quanto la quota permette, il bot usa comunque il minimo sostenibile e te lo dice in /timer. Per andare più veloce puoi spegnere mercati che non ti servono, o chiedere più quota a eBay con l'Application Growth Check (gratuito).

## Il database

Tutto sta in un solo file, `data/monitor.db`. È pensato per restare acceso 24 ore su 24 senza manutenzione:

- ogni 6 ore il bot toglie gli annunci che non compaiono più nelle ricerche da 45 giorni (`SEEN_RETENTION_DAYS`). Lo spazio liberato viene riusato, quindi il file smette di crescere;
- gli annunci salvati non scadono;
- i log si fermano a circa 12 MB, poi il più vecchio viene sovrascritto.

**Clear Database**, nella pagina Altro della mini app e in /menu, svuota lo storico quando vuoi tu. Chiede conferma due volte.

| Cancella                                                        | Tiene                                                                                   |
| --------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| Tutti gli annunci trovati, i doppioni e i conteggi               | Parole ed esclusioni, annunci salvati, persone, frequenze, priorità, notifiche in coda |

Il bot dimentica gli annunci cancellati, anche quelli che prima scartava come doppioni. Ai controlli successivi ti arrivano quindi di nuovo quelli recenti, se la parola esisteva già quando sono usciti: le ultime 2 ore per i siti (`MAX_CATCHUP_HOURS`), gli ultimi 3 giorni per i forum (`FORUM_CATCHUP_HOURS`). Quelli più vecchi non tornano. Fanno eccezione i pochi annunci di cui il sito non dà la data, che tornano finché sono nei risultati.

Prima di cancellare, il bot copia il database nella cartella `data/backup` e tiene le ultime 3 copie. Se la copia non riesce, non cancella niente. Per tornare indietro ferma il bot e, al posto di `NOME-COPIA`, scrivi il nome del file:

```bash
rm -f data/monitor.db-wal data/monitor.db-shm && cp data/backup/NOME-COPIA.db data/monitor.db
```

## Ritmo e cortesia verso i siti

Il monitor non interroga i siti a ritmo di metronomo:

- ogni attesa tra due giri varia a caso del 15% (`INTERVAL_JITTER`): un giro "ogni 60 s" parte tra 51 e 69 secondi. Per eBay la variazione va solo in più, per non sforare la quota;
- dentro un giro, le ricerche delle varie parole partono a 0,5-1,5 secondi l'una dall'altra (`REQUEST_STAGGER_SECONDS`), non tutte insieme;
- al massimo 1-2 richieste contemporanee per sito;
- dopo un 403 o 429 il bot si ferma su quel sito per un'ora, senza insistere.

Non serve a nascondere il bot. Il monitor si presenta sempre con lo stesso User-Agent onesto, "annunci-monitor/2.0 (uso personale)". Serve a pesare poco sui siti e a evitare i picchi di richieste, che sono la prima cosa che fa scattare i limiti. Non usiamo finti browser, proxy o trucchi per superare i controlli anti-bot (i dettagli sono in `docs/protezioni-anti-bot.md`, una cartella che resta solo sul computer).

## Configurazione

Parole, esclusioni, timer, fonti spente e storico stanno nel database `data/monitor.db`. Si cambiano dal bot o dalla dashboard.

Le impostazioni tecniche stanno in `src/config.py`. Le principali:

| Impostazione                                                                       | Cosa regola                                                                          |
| ---------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| `EBAY_GROUPS`, `EBAY_ONLY_LOCAL_ITEMS`, `CROSS_MARKET_DEDUP`                 | gruppi e quota dei mercati eBay, solo oggetti del paese, un solo avviso per annuncio |
| `SUBITO_*`                                                                       | ritmo, dimensione pagine e pausa dopo un blocco di Subito                            |
| `GROUP_INTERVALS`                                                                | ritmo delle altre fonti (Marktplaats, Kleinanzeigen, Gumtree...)                     |
| `OLX_ENABLED`, `VINTED_ENABLED` e simili, `MARKTPLAATS_SITES`, `RSS_SITES` | quali fonti esistono                                                                 |
| `ON_LISTING_CHANGE`                                                              | cosa fare quando un annuncio cambia prezzo (oggi: solo ribassi)                      |
| `MAX_PHOTOS`, `UPLOAD_PHOTOS_FOR_SOURCES`                                      | quante foto mandare e per quali siti caricarle                                       |
| `MAX_CATCHUP_HOURS`, `NEW_KEYWORD_LOOKBACK_MINUTES`                            | quanto recuperare dopo uno stop e per una parola nuova                               |
| `INTERVAL_JITTER`, `REQUEST_STAGGER_SECONDS`                                   | variazione del ritmo, vedi sopra                                                     |
| `SOURCE_PRIORITY`                                                                | ordine iniziale delle fonti                                                          |
| `FORUM_*`                                                                        | lettura dei forum: testo dei post, risposte nuove, pagine per giro                   |
| `SEEN_RETENTION_DAYS`, `EURO_RATES`                                            | giorni di storico, cambi per il filtro sul prezzo                                    |
| `DISPLAY_TIMEZONE`                                                               | fuso orario delle date nelle notifiche                                               |

## Stato delle fonti

Aggiornato al 15 dicembre 2026. Prove, limiti e robots.txt di ogni sito sono in `docs/Tabella-Fonti.md`, che resta solo sul computer.

### Funzionanti

| Fonte                                  | Come                           | Ritmo                        | Limiti                                                                                       |
| -------------------------------------- | ------------------------------ | ---------------------------- | -------------------------------------------------------------------------------------------- |
| eBay (16 mercati più resto del mondo) | API ufficiale Browse           | veloci ~4 min, lenti ~13 min | quota di 5000 richieste al giorno; "resto del mondo" vede solo chi vende su ebay.com         |
| Subito.it                              | JSON del sito                  | 60 s                         | protezione DataDome: oggi passa, domani potrebbe bloccare; il robots.txt vieta quel percorso |
| Marktplaats.nl, 2dehands.be            | JSON del sito                  | 2 min                        | niente data, e gli annunci usciti a bot spento non arrivano                                  |
| Sbazar.cz                              | JSON del sito                  | 2 min                        | notifiche senza foto; il robots.txt vieta tutto il sito                                      |
| Bazoš.cz                              | feed RSS                       | 3 min                        | il robots.txt vieta le ricerche                                                              |
| Kleinanzeigen.de                       | pagina HTML                    | 5 min                        | protezione Akamai; per gli annunci vecchi c'è solo il giorno                                |
| Gumtree UK                             | pagina HTML                    | 5 min                        | solo età approssimata; molti annunci ripubblicati                                           |
| Willhaben.at, Ricardo.ch               | pagina HTML                    | 5 min                        | il robots.txt vieta le ricerche                                                              |
| Aukro.cz                               | pagina HTML                    | 10 min                       | con parole generiche l'ordine per data si perde                                              |
| Catawiki                               | JSON del sito                  | 15 min                       | aste senza prezzo nella ricerca                                                              |
| Vinted.it                              | pagina HTML                    | 15 min                       | niente data; è la fonte più a rischio di blocco                                            |
| FerrariChat                            | RSS e pagine delle discussioni | 10 min                       | niente foto; Cloudflare può tornare a bloccare                                              |
| Ferrarista.club                        | RSS e pagine delle discussioni | 15 min                       | alcune discussioni sono riservate ai soci                                                    |

Solo eBay ha un'API ufficiale con regole scritte. Gli altri siti possono cambiare senza preavviso: per questo c'è il controllo dei guasti silenziosi.

### Provate e non riuscite

- **OLX.pl, Wallapop, Leboncoin, Milanuncios, Gumtree Australia**: rifiutano i programmi o chiedono una verifica anti-bot, che non aggiriamo. Alternativa: le ricerche salvate con avvisi via email, dove il sito le offre.
- **Facebook Marketplace**: escluso dall'inizio, perché serve il login.
