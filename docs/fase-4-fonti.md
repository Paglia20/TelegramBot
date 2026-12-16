# Fase 4: analisi delle fonti

> Aggiornamento del 15 dicembre 2026: lo stato attuale di ogni fonte è in [Tabella-Fonti.md](Tabella-Fonti.md). Questo documento resta come analisi iniziale: alcune previsioni (Vinted, FerrariChat, OLX) sono cambiate alla prova dei fatti.

Data: 6 dicembre 2026. Le prove su Subito, Marktplaats e OLX le ho fatte dal browser del tuo Mac, quindi con il tuo IP di casa. Per le altre fonti ho fatto ricerche e non prove dirette, e lo indico ogni volta.

# Parte 1: Subito.it

## 1.1 Come ho fatto (il metodo, da ripetere per ogni sito)

Questo è il procedimento che ti serve imparare. Vale per qualsiasi sito.

1. Apri la ricerca nel browser, apri gli Strumenti per sviluppatori (su Mac `Cmd + Option + I`) e vai nella scheda **Rete** (Network). Metti il filtro su **Fetch/XHR**: così vedi solo le richieste di dati, non immagini e stili.
2. **Ricarica la pagina** e guarda cosa arriva. Su molti siti moderni il primo caricamento non fa nessuna richiesta di dati, perché i risultati sono già dentro l'HTML (si chiama "rendering lato server").
3. **Fai un'azione che costringe il sito a chiedere nuovi dati senza ricaricare**: cambia pagina, cambia l'ordinamento, aggiungi un filtro. Ora nella scheda Rete compare la richiesta che ti interessa.
4. **Clicca sulla richiesta** e guarda: l'URL con i suoi parametri, gli header inviati, la risposta (scheda Anteprima).
5. **Riproduci la richiesta da solo**: tasto destro, "Copia come cURL", e prova nel Terminale. Poi togli i parametri e gli header uno alla volta, per capire quali servono davvero.

## 1.2 Cosa ho trovato

**Primo caricamento.** La pagina dei risultati è fatta con Next.js. I primi 30 annunci sono già scritti nell'HTML, dentro un blocco di dati chiamato `__NEXT_DATA__`. La pagina intera pesa circa **440 KB**. Il blocco di dati da solo circa 120 KB.

**Cambio pagina.** Quando ho cliccato "pagina 2", il browser ha chiamato questo indirizzo:

```
https://hades.subito.it/v1/search/items
    ?q=ferrari+f40      parola cercata
    &t=s                tipo: s = in vendita
    &qso=false          cerca solo nel titolo? (vedi sotto)
    &shp=false          solo annunci con spedizione
    &urg=false          solo annunci urgenti
    &sort=datedesc      ordine: più recenti prima
    &lim=30             quanti risultati
    &start=30           da quale risultato (paginazione)
```

`hades` è il nome interno del servizio di ricerca di Subito. Gli altri ordinamenti disponibili sono `relevance`, `priceasc` e `pricedesc`. L'ordinamento predefinito è già per data.

**Paginazione.** Funziona con `start` e `lim`, cioè "salta i primi N, dammene M". Non con un numero di pagina. È il tipo più semplice da gestire.

**Risposta.** Un JSON con questi campi principali:

```
count_all   numero totale di risultati (si ferma a 999)
start       dove inizia la prossima pagina
checknew    un indirizzo già pronto per chiedere "ci sono novità?" (vedi 1.3)
ads         l'elenco degli annunci
```

E per ogni annuncio:

| Campo Subito | Cosa contiene | Nel nostro `Listing` |
|---|---|---|
| `urn` | `id:ad:<uuid>:list:670939280` | `item_key = "subito:670939280"` |
| `subject` | Titolo | `title` |
| `body` | Descrizione completa | (non serve) |
| `dates.display_iso8601` | `2026-12-06T12:02:02+0100` | `created_at` |
| `features` → `/price` | `{"key": "60", "value": "60 €"}` | `price = 60`, `currency = "EUR"` |
| `features` → `/item_condition` | "Buono, usato ma ben conservato" | (facoltativo) |
| `images[].cdn_base_url` | Indirizzo base della foto | `images`, aggiungendo `?rule=gallery-desktop-2x-auto` o simili per la dimensione |
| `urls.default` | Link all'annuncio | `url` |
| `geo.town.value`, `geo.city.short_name` | "Pisa", "PI" | `location = "Pisa (PI)"` |
| `advertiser.user_id` | ID del venditore | `seller`, per riconoscere gli annunci ripubblicati |

Il numero finale dell'`urn` è lo stesso che compare nell'URL dell'annuncio (`...-torino-670939280.htm`). È l'ID da usare: stabile, corto, univoco.

**Peso.** Con 30 annunci la risposta è 129 KB, ma viaggia compressa: **23 KB**. Con `lim=10` scende a **8 KB**. La pagina HTML invece ne pesa 440. Già qui il JSON è circa 20 volte più leggero.

**Il parametro `qso`.** Con `qso=false` Subito cerca anche nelle descrizioni. Il primo risultato per "ferrari f40" era una "McLaren F1 1/18" che nomina la F40 nel testo. Con `qso=true` cerca solo nel titolo: i risultati scendono da 999 a 461 e sono tutti pertinenti. Visto che il nostro matching controlla il titolo, useremo `qso=true`.

## 1.3 La scoperta più interessante: `checknew`

Ogni risposta contiene un campo `checknew` con un indirizzo come questo:

```
https://hades.subito.it/v1/search/items/check?q=ferrari f40&...&last=id:ad:...:list:670908799
```

Il parametro `last` è l'`urn` dell'annuncio più recente ricevuto. L'ho provato. La risposta è:

```json
{"newads": false, "count": 0}
```

oppure, quando c'è qualcosa di nuovo:

```json
{"newads": true, "count": 1}
```

**26 byte.** È il meccanismo che il sito stesso usa per mostrarti "ci sono nuovi annunci" senza ricaricare la pagina.

Questo cambia tutto il calcolo del costo:

| Strategia ogni 60 secondi, per una parola | Dati al minuto | Dati al giorno |
|---|---|---|
| Scaricare la pagina HTML | circa 440 KB | circa 630 MB |
| Scaricare il JSON con 30 risultati | circa 23 KB | circa 33 MB |
| Chiedere solo `check`, e la lista solo quando serve | circa 0,5 KB (con gli header) | circa 1 MB, più le liste quando c'è una novità |

È esattamente la "richiesta incrementale" che chiedevi nel documento iniziale, e il sito ce l'ha già pronta.

**Il ciclo per ogni parola diventa:**

1. La prima volta: scarico la lista (`lim=10`), salvo l'`urn` più recente.
2. Ogni minuto: chiamo `check` con quell'`urn`.
3. Se `newads` è `false`: fine, nessun altro traffico.
4. Se è `true` con `count = N`: scarico la lista con `lim` almeno N (con un minimo di 10), prendo gli annunci nuovi, aggiorno l'`urn`.
5. Se `count` supera `lim`, leggo anche la pagina successiva.

**Da verificare in sviluppo:** se l'annuncio indicato in `last` viene cancellato, cosa risponde `check`? Probabilmente un conteggio sbagliato o un errore. La soluzione prudente: ogni 15-30 minuti scaricare comunque la lista, anche se `check` dice niente. Costa poco e copre i casi strani.

## 1.4 Protezioni e limiti: le cose da sapere

Qui devo essere molto chiaro.

**Anti bot.** Il codice della pagina contiene `window.ddjskey`. È la chiave di **DataDome**, uno dei sistemi anti bot più diffusi e più severi. Analizza l'IP, gli header, la "firma" della connessione TLS e il comportamento. Un browser vero lo supera senza accorgersene. Un programma Python può essere bloccato anche se manda esattamente gli stessi parametri.

**Cosa ho potuto verificare.** Dal tuo browser, la chiamata a `hades` funziona anche **senza cookie**. Quindi non serve una sessione o un login, ed è un buon segno. **Non ho potuto verificare** se funziona da Python, perché dal mio ambiente Subito non è raggiungibile. Lo proviamo insieme all'inizio della Fase 6 con un test minimo. Se DataDome blocca le richieste di Python, non lo aggiriamo: è un tuo vincolo esplicito. In quel caso Subito diventa "non fattibile in modo pulito" e lo documentiamo.

Una prova che puoi fare tu ora, dal Terminale del Mac:

```
curl -s --compressed "https://hades.subito.it/v1/search/items/check?q=ferrari%20f40&t=s&qso=true&sort=datedesc&lim=10&start=0" -w "\n%{http_code}\n"
```

Se vedi `{"newads":...}` seguito da `200`, la strada è aperta. Se vedi `403` o una pagina HTML, DataDome ti ha fermato.

**Verifica del 6 dicembre (dal Terminale del Mac, con curl).** La lista ha risposto `200` con 3.766 byte per 3 annunci, e `check` ha risposto `{"newads":false,"count":0}` con `200`. Quindi da un programma, con il tuo IP di casa, DataDome per ora non blocca l'endpoint. Resta da vedere se regge una chiamata al minuto per giorni: lo misureremo nei primi giorni di uso.

**Termini e robots.txt.** Il file `robots.txt` di Subito dice in apertura che l'accesso automatico è vietato senza permesso, e blocca il percorso `/hades/`. Il tuo uso è personale e a bassa frequenza, ma resta un accesso automatico non autorizzato. Il rischio pratico è un blocco del tuo IP di casa, che vale anche quando navighi normalmente su Subito. Per questo:

- una chiamata `check` al minuto per parola, non di più;
- un intervallo minimo tra le richieste, anche con molte parole;
- alla prima risposta `403` o `429`: stop di Subito per un'ora e avviso su Telegram. Niente tentativi ripetuti.

**Date.** Le date sono in ora italiana con il fuso indicato (`+0100`), quindi la conversione è semplice. Attenzione: un annuncio "ripubblicato" o messo in evidenza può avere una data nuova. Il controllo per ID e per impronta venditore e titolo lo gestisce.

## 1.5 Come sarà `sources/subito.py`

- Un client HTTP proprio, con header normali da browser (lingua italiana, `Accept: application/json`). Niente trucchi per nascondere che è un programma.
- Per ogni parola, il ciclo `check` e poi lista descritto sopra.
- Le parole **non** si possono raggruppare in una ricerca come su eBay: Subito non ha una sintassi "OR". Quindi 10 parole vogliono dire 10 chiamate `check` al minuto. Leggere, ma da tenere d'occhio.
- `requests_per_cycle()` restituisce il numero di parole: serve al pianificatore e alla dashboard.

---

# Parte 2: le altre fonti

## 2.1 Come le ho valutate

Per ogni sito mi sono chiesto tre cose:

1. **Esiste un endpoint JSON pubblico,** cioè senza login?
2. **Che protezione anti bot usa?** Le più severe (DataDome, Akamai Bot Manager, Cloudflare in modalità aggressiva) di solito bloccano Python anche quando le richieste sono identiche a quelle del browser. Superarle vuol dire imitare il browser in modi che sono proprio "aggirare protezioni", e quindi fuori dai tuoi vincoli.
3. **Che tipo di sito è?** Un sito di annunci classico va bene. Un sito d'aste o un'app di moda funzionano in modo diverso.

Livello di verifica: **provato** (ho chiamato l'endpoint dal tuo browser), **noto** (documentato da altri sviluppatori, da riprovare), **ipotesi**.

## 2.2 La tabella

| Sito | Paese | Metodo probabile | Protezione | Difficoltà | Verifica |
|---|---|---|---|---|---|
| **Marktplaats** | NL | JSON pubblico `/lrp/api/search` | bassa | facile | **provato**: funziona, risponde con titolo, prezzo, ID e link |
| **2dehands / 2ememain** | BE | Stessa piattaforma di Marktplaats, stesso endpoint | bassa | facile | noto. Riusa quasi tutto il codice di Marktplaats |
| **OLX** | PL | JSON pubblico `/api/v1/offers/` | media | facile | **provato**: funziona. L'ordinamento per data va sistemato, il mio parametro è stato ignorato |
| **Bazoš** | CZ | HTML molto semplice, con feed RSS per le ricerche | bassa | facile | noto. È un sito vecchio stile, quindi è il caso giusto per imparare anche il parsing HTML |
| **Sbazar** | CZ | JSON del frontend (Seznam) | media | media | ipotesi. Il sito è attivo e rinnovato nel 2025 |
| **Willhaben** | AT | Next.js, dati dentro `__NEXT_DATA__` come Subito, forse un'API interna | media | media | noto |
| **Kleinanzeigen** | DE | HTML lato server. L'API dell'app esiste ma usa credenziali dell'app: da non usare | media-alta | media | noto |
| **Ricardo** | CH | Next.js, JSON interno. Sito d'aste e vendite | media | media | ipotesi |
| **Aukro** | CZ | API interna di un'app Angular. Sito d'aste | media | media | ipotesi |
| **Wallapop** | ES | API JSON `api.wallapop.com` | alta | media-alta | **provato**: risposta 403 senza gli header dell'app. Da approfondire |
| **Catawiki** | EU | JSON interno. Sono **aste a tempo** curate, non annunci | alta | media-alta | ipotesi. Ha senso solo per "nuovo lotto in asta" |
| **Vinted** | EU | API JSON che richiede un cookie di sessione anonimo | **DataDome e Cloudflare** | difficile | noto. Gli articoli tecnici del 2026 parlano solo di come "superare" DataDome, ed è proprio quello che escludiamo |
| **Milanuncios** | ES | JSON interno | molto alta | difficile | noto. Ha una protezione anti bot aggressiva |
| **Leboncoin** | FR | API interna | **DataDome** | molto difficile | noto. DataDome cita Leboncoin come proprio cliente di riferimento. Probabilmente non fattibile in modo pulito |
| **Gumtree** | UK e AU | Due siti diversi, da studiare separatamente | media-alta | da capire | deciso: tutti e due |
| **ferrarichat.com** | forum | Forum XenForo: feed RSS per sezione, compresa la sezione vendite | bassa | facile | noto |
| **ferrarista.club** | forum | Forum Invision: feed RSS (`?rss=1`). Una parte è riservata ai soci | bassa | facile per le parti pubbliche | noto. Le aree per soci restano escluse (sono private) |

## 2.3 Una distinzione importante: i forum

Per i forum la via giusta non è lo scraping ma l'**RSS**. È un formato pensato apposta perché programmi esterni seguano le novità. È leggero, stabile e legittimo. Quindi la fonte "forum" sarà un unico modulo generico (`sources/rss.py`) che legge qualsiasi feed. La configurazione dirà solo quali feed seguire. Con un modulo copri entrambi i forum, e in futuro qualsiasi altro sito con RSS.

Una differenza: nei forum non c'è un prezzo strutturato. Il messaggio Telegram mostrerà titolo, sezione e link, con il prezzo "n.d.".

## 2.4 Ordine proposto

Il criterio: prima ciò che insegna di più con meno rischio, poi ciò che riusa codice già scritto. Le fonti con protezioni forti vanno in fondo, con aspettative basse.

1. **Subito**: la priorità che hai scelto, e il caso didattico migliore (`check` incrementale).
2. **Modulo RSS e i due forum**: facile, e ti mostra una terza tecnica, i feed.
3. **Marktplaats e 2dehands**: JSON pubblico già provato. Due siti con un modulo solo.
4. **OLX**: JSON pubblico già provato.
5. **Bazoš**: il tuo primo parsing HTML vero, su un sito semplice.
6. **Willhaben e Ricardo**: tecnica `__NEXT_DATA__`, simile a Subito.
7. **Kleinanzeigen, Sbazar, Aukro**: da studiare uno per uno.
8. **Wallapop, Catawiki**: solo se la prova iniziale funziona senza trucchi.
9. **Vinted, Milanuncios, Leboncoin**: li proverei una volta, con una sola richiesta pulita. Se rispondono 403, li segno come "non fattibili senza aggirare protezioni" e mi fermo.

Una considerazione onesta sulla quantità. 18 fonti sono tante da mantenere: i siti cambiano, e ogni modulo prima o poi si rompe. Con il guasto silenzioso te ne accorgi, ma ogni rottura è lavoro tuo. Ti suggerirei di arrivare ai primi 4 punti, usarlo per qualche settimana, e solo dopo decidere quali altre fonti valgono la manutenzione.

## 2.5 Cosa cambia per l'architettura

Niente di sostanziale, ed è una buona verifica che la Fase 3 regge:

- Ogni sito ha il suo file in `sources/`, come previsto.
- Il modulo RSS è generico, quindi ogni feed è una "fonte" diversa con lo stesso codice.
- Marktplaats e 2dehands condividono un modulo con un parametro "dominio". È lo stesso schema dei mercati eBay.
- Una cosa nuova: **la valuta**. Polonia, Repubblica Ceca e Svizzera non usano l'euro. Il modello ha già il campo `currency`, basta che ogni fonte lo compili. Nessuna conversione: il prezzo si mostra nella sua valuta.

---

## Decisioni prese (6 dicembre)

1. Subito via JSON: verificato da curl, si procede.
2. Gumtree: sia Regno Unito sia Australia.
3. Ordine del punto 2.4 approvato, con una pausa d'uso dopo le prime 4 fonti.

## Fonti consultate

- [Subito robots.txt](https://www.subito.it/robots.txt)
- [DataDome: caso Leboncoin](https://datadome.co/customers-stories/how-leboncoin-blocks-millions-of-malicious-requests-every-day/)
- [Articoli 2026 sullo scraping di Vinted e DataDome](https://dev.to/datakaz/why-python-fails-at-scraping-vinted-in-2026-and-how-to-fix-it-30lc)
- [Feed RSS di ferrarista.club](https://www.ferrarista.club/ferrari-blog/?rss=1)
- [Sbazar rinnovato nel 2025](https://samsungmagazine.eu/2025/11/16/seznam-cz-spousti-novou-socialni-sit-a-vylepsuje-sbazar-cz/)
