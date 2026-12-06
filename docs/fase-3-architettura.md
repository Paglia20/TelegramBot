# Fase 3: architettura

Data: 6 dicembre 2026. Si basa su `fase-1-analisi.md` e `fase-2-requisiti.md` (con le tue decisioni: niente filtri, niente riepilogo, tutto il resto come proposto).

## L'idea in una frase

Non riscriviamo il sistema. Teniamo lo scheletro che c'è, che è già quello giusto, e cambiamo quattro cose: **chi decide quando interrogare una fonte**, **come si spediscono le notifiche**, **come si registra una fonte** e **cosa si salva per capire se tutto funziona**.

## 1. Le parti del sistema

Pensa al sistema come a una piccola redazione.

- I **corrispondenti** (le fonti) vanno ognuno nel suo posto, raccolgono notizie e le scrivono su un modulo standard. Non sanno niente degli altri.
- Il **caporedattore** (il pianificatore) decide quando mandare ogni corrispondente.
- Il **redattore** (l'elaboratore) legge i moduli, scarta ciò che è già uscito o non interessa, e mette in coda ciò che va pubblicato.
- Il **fattorino** (il postino) prende la coda e consegna su Telegram, riprovando se trova chiuso.
- L'**archivio** (il database) ricorda tutto.

Ognuno fa una cosa sola. Se un corrispondente si ammala, gli altri lavorano. Se il fattorino trova chiuso, le notizie restano in coda e non si perdono.

```
                 config.py  +  .env  +  database (parole, esclusioni)
                                   |
                                   v
 +---------------------------------------------------------------+
 |  PIANIFICATORE  (scheduler.py, nuovo)                          |
 |  un "turno" per gruppo di fonti, ognuno col suo ritmo          |
 |   - Subito ............ ogni 60 s                              |
 |   - eBay Europa ....... ogni ~3 min  (calcolato dalla quota)   |
 |   - eBay resto ........ ogni ~13 min                           |
 +---------------------------------------------------------------+
            |  "tocca a te"            |                  |
            v                          v                  v
     +-------------+          +---------------+   +---------------+
     |  Subito     |          | eBay IT, DE.. |   | eBay US, AU.. |   FONTI
     |  sources/   |          | sources/      |   | sources/      |   (una cartella,
     |  subito.py  |          | ebay.py       |   | ebay.py       |    un file per sito)
     +-------------+          +---------------+   +---------------+
            |   lista di Listing (formato comune)       |
            +-------------------+-----------------------+
                                v
 +---------------------------------------------------------------+
 |  ELABORATORE  (monitor.py, ripulito)                           |
 |  1. confronta i titoli con parole ed esclusioni (matching.py)  |
 |  2. scarta i già visti e i doppioni                            |
 |  3. salva nello storico + mette in coda la notifica            |
 |     (tutto insieme, in un'unica operazione sul database)       |
 +---------------------------------------------------------------+
                                v
                       DATABASE SQLite
           seen | outbox (coda) | source_state | runs | ...
                                ^
                                |  legge la coda di continuo
 +---------------------------------------------------------------+
 |  POSTINO  (notifier.py + worker nuovo)                         |
 |  invia, riprova con attese crescenti, cancella quando riesce   |
 +---------------------------------------------------------------+
                                v
                            Telegram

  In parallelo, già esistenti: bot Telegram (comandi), dashboard web.
  Leggono e scrivono il database, e chiedono lo stato al pianificatore.
```

## 2. I moduli uno per uno

### 2.1 Fonti (`sources/`)

**Responsabilità:** parlare con un sito e restituire annunci nel formato comune. Nient'altro. Non sanno cos'è Telegram, non sanno cosa è già stato visto.

**Interfaccia comune** (evoluzione di quella che c'è in `sources/base.py`):

```python
class Source:
    id: str              # "EBAY_IT", "subito"
    name: str            # "eBay Italia", "Subito.it"
    group: str           # con chi condivide il turno: "ebay_eu", "subito"
    quota_group: str|None  # con chi condivide una quota: "ebay", None

    def requests_per_cycle(self, keywords) -> int   # c'è già
    async def fetch(self, keywords) -> FetchResult  # c'è già
```

Cosa cambia rispetto a oggi: solo il campo `group`. `EbaySource` resta identico, gli si passa il gruppo nel costruttore.

**Registrazione di una fonte.** Oggi `main.py` crea a mano le fonti eBay. Domani ogni file in `sources/` espone una funzione:

```python
def create(settings: dict, secrets: dict) -> list[Source]
```

e `main.py` legge da `config.py` quali fonti sono attive e chiama `create` di ognuna. Aggiungere un sito diventa: scrivere `sources/nuovosito.py` e aggiungere tre righe in `config.py`. Il resto del sistema non si tocca. Questo soddisfa RNF7.

Se le chiavi eBay mancano, `ebay.create()` restituisce una lista vuota e scrive un avviso. Oggi invece il monitor blocca tutto (`missing_credentials`): con Subito sarebbe sbagliato.

**Ogni fonte ha il suo client HTTP.** Oggi ce n'è uno condiviso. Separarli costa pochissimo e dà due vantaggi: header diversi per sito, e un sito lento non occupa le connessioni degli altri.

### 2.2 Pianificatore (`scheduler.py`, nuovo)

**Responsabilità:** decidere quando ogni gruppo di fonti deve lavorare, e impedire che lo stesso gruppo lavori due volte in contemporanea.

**Come funziona:** un compito asincrono per ogni gruppo. Ognuno fa un ciclo semplice: lavora, aspetta il suo intervallo, ricomincia. Così Subito gira ogni 60 secondi senza aspettare eBay, ed eBay rispetta la sua quota.

Perché raggruppare e non fare un compito per ogni fonte: i 16 mercati eBay condividono la quota e i doppioni (lo stesso oggetto su eBay Italia e Germania). Se girassero separati, due mercati potrebbero trovare lo stesso oggetto nello stesso istante e mandarti due notifiche. Nello stesso gruppo invece li vede insieme il redattore e ne tiene uno.

**L'intervallo di eBay** si calcola da solo, come oggi, con la formula della quota. La novità è che la quota viene divisa tra i due gruppi eBay: per esempio 80% all'Europa, 20% al resto. Con 1-5 parole viene circa 3 minuti per l'Europa (8 mercati) e circa 13 minuti per gli altri 8. Con 6-10 parole i tempi raddoppiano: circa 6 e 26 minuti. Oggi, con tutti insieme, sono circa 5 minuti per tutti: si guadagna sui mercati che contano e si perde su quelli lontani.

Da decidere in fase di sviluppo quali mercati sono "Europa". Proposta: IT, DE, FR, ES, AT, BE, NL, CH. Gli altri (GB, IE, PL, US, CA, AU, HK, SG) nel gruppo lento. Si cambia in `config.py`.

**Alternative considerate:**

| Alternativa | Perché no |
|---|---|
| Un ciclo unico come oggi | Costringe Subito al ritmo di eBay. È il motivo del cambiamento |
| Libreria di scheduling (APScheduler) | Fa ciò che servono 40 righe di asyncio, con una dipendenza in più e più concetti da imparare |
| cron che lancia lo script ogni minuto | Perdi le sessioni HTTP persistenti, il token eBay e lo stato in memoria. Riparte da zero ogni volta |

### 2.3 Elaboratore (`monitor.py`, ripulito)

**Responsabilità:** prendere gli annunci grezzi di un turno e decidere quali meritano una notifica.

La logica c'è già ed è buona: matching, scarto dei già visti, doppioni tra mercati, ribassi. Cambia questo:

- **Non invia più direttamente.** Invece di chiamare Telegram, scrive in un'unica operazione nel database: "annuncio visto" e "notifica da spedire". È il punto chiave per RF9 (vedi 2.4).
- **Un lucchetto** (`asyncio.Lock`) garantisce che due turni non elaborino nello stesso istante. Senza, Subito ed eBay potrebbero leggere lo storico nello stesso momento e sbagliare il conto dei doppioni. L'elaborazione dura millisecondi, quindi il lucchetto non rallenta nulla.
- **Più parole sullo stesso annuncio** (decisione D5): il matcher restituisce tutte le parole che corrispondono, non solo la più lunga.
- **Esclusioni per parola** (decisione D3): oltre alle esclusioni globali, ogni parola può avere le sue.
- **Nessun riferimento a eBay per nome.** Quote, timeout e mercati attivi diventano generici.

### 2.4 Postino (coda di notifiche)

**Responsabilità:** consegnare su Telegram ciò che è in coda, riprovando finché riesce.

Questo è uno schema classico che vale la pena imparare: si chiama **outbox** (posta in uscita).

Il problema che risolve: oggi il programma prima invia e poi salva. Se l'invio fallisce, l'annuncio non viene salvato e si spera di ritrovarlo al giro dopo. Se nel frattempo è sceso in seconda pagina, è perso.

Con l'outbox l'ordine si inverte:

1. L'elaboratore scrive nel database, insieme, "visto" e "da spedire". Insieme vuol dire in una **transazione**: o vengono salvati tutti e due, o nessuno.
2. Il postino, che è un compito separato, legge la coda, invia, e quando Telegram conferma cancella la riga.
3. Se Telegram non risponde, la riga resta lì con un orario "riprova dopo", che si allunga a ogni tentativo (10 secondi, 30, 1 minuto, 5...).
4. Se il programma si riavvia, la coda è ancora nel database e il postino riparte da dove era.

Il prezzo da pagare: se il programma si spegne esattamente tra "Telegram ha confermato" e "cancello la riga", al riavvio quella notifica parte due volte. È raro e innocuo.

Un vantaggio in più: i turni di Subito non aspettano più Telegram. Trovano, salvano, finiscono. Il ciclo resta corto anche se arrivano 20 annunci insieme.

**Alternativa considerata:** una coda esterna come Redis o RabbitMQ. Sono strumenti per sistemi con molti processi e migliaia di messaggi al secondo. Qui sono qualche messaggio all'ora, e SQLite basta.

### 2.5 Archivio (`storage.py`, database SQLite)

Tabelle che restano: `settings`, `keywords`, `excludes`, `seen`, `users`, `invites`, `sessions`, `api_usage`.

Tabelle nuove:

| Tabella | A cosa serve |
|---|---|
| `outbox` | La coda delle notifiche (2.4) |
| `keyword_excludes` | Le esclusioni legate a una sola parola (D3) |
| `source_state` | Per ogni fonte e ricerca: ultimo controllo riuscito, quanti turni di fila con zero risultati, ultima volta che ha trovato qualcosa. Serve alla paginazione dopo un riavvio (RNF6) e al guasto silenzioso (D8) |
| `runs` | Una riga per ogni turno: fonte, inizio, durata, annunci letti, nuovi, doppioni, errore. Si cancellano le righe più vecchie di 7 giorni. Serve a rispondere a "funziona tutto?" anche dopo un riavvio (RF11) |

Cambio alle impostazioni: `disabled_markets` diventa `disabled_sources`. Gli ID dei mercati eBay restano uguali, quindi la conversione è automatica e chi ha spento un mercato lo ritrova spento.

**Perché SQLite e non altro.** È un file, non un server da installare. Con la modalità WAL (già attiva) letture e scritture non si bloccano a vicenda. Regge tranquillamente migliaia di scritture al secondo, e qui ne servono poche al minuto. PostgreSQL avrebbe senso solo con più computer che scrivono nello stesso database.

### 2.6 Modello dati (`models.py`)

`Listing` resta, con piccole aggiunte:

- `location: str` (città o provincia, centrale su Subito)
- `published_at` resta `created_at` (per non toccare eBay)
- `detected_at` viene messo dall'elaboratore, non dalla fonte
- `is_auction`, `bid_count`, `origin` restano opzionali: Subito li lascia vuoti

`item_key` resta la chiave unica, sempre con il prefisso della fonte (`ebay:123`, `subito:456`). Così due siti non possono mai avere chiavi uguali per sbaglio.

### 2.7 Configurazione

Resta `config.py` più `.env` più database. Ogni livello ha un compito:

| Dove | Cosa | Chi lo cambia |
|---|---|---|
| `.env` | Token Telegram, chiavi eBay | Tu, a mano, raramente. Mai su git |
| `config.py` | Fonti attive, gruppi, intervalli, timeout, parametri dei siti | Tu, a mano, poi riavvii |
| Database | Parole, esclusioni, pausa, fonti spente | Tu, dal telefono, senza riavviare |

Una nuova sezione in `config.py`:

```python
SOURCES = {
    "ebay": {
        "enabled": True,
        "groups": {
            "ebay_eu":   {"markets": ["EBAY_IT", "EBAY_DE", ...], "quota_share": 0.8},
            "ebay_rest": {"markets": ["EBAY_US", "EBAY_AU", ...], "quota_share": 0.2},
        },
    },
    "subito": {
        "enabled": True,
        "interval": 60,
        "timeout": 10,
        # parametri del sito, decisi in Fase 4
    },
}
```

**Alternativa considerata:** un file YAML o TOML. È più leggibile per chi non programma e un errore di battitura non può eseguire codice. Ma aggiunge un passaggio di lettura e validazione, e tu sai già leggere Python. Propongo di restare su `config.py`. Se un giorno vuoi cambiare, è un cambio isolato.

### 2.8 Salute del sistema e log

Tre livelli, dal più semplice:

1. **Log su file** con rotazione (`logs/monitor.log`, massimo 5 file da 2 MB). È la libreria standard di Python, nessuna dipendenza.
2. **Tabella `runs`**: il comando `/stato` e la dashboard la leggono per mostrare, per ogni fonte, ultimo controllo, durata, esito.
3. **Avvisi su Telegram**, solo quando serve:
   - una fonte fallisce 5 volte di fila (c'è già);
   - una fonte torna a funzionare (c'è già);
   - **guasto silenzioso** (nuovo): una ricerca che negli ultimi 7 giorni ha sempre trovato qualcosa restituisce zero risultati per 30 minuti di fila;
   - la coda di notifiche è bloccata da più di 10 minuti (nuovo).

### 2.9 Bot Telegram e dashboard

Restano come sono, con due adattamenti:

- Il menu "Mercati" diventa "Fonti": mostra Subito e i mercati eBay raggruppati.
- `/stato` e la dashboard leggono lo stato per fonte dalla tabella `runs` invece che dalla memoria.

Il resto (inviti, link temporanei, sessioni) non si tocca.

## 3. Come comunicano i moduli

La regola è che le frecce vanno in una sola direzione, dall'alto in basso nel disegno:

- Le **fonti** non importano nulla del resto, solo `models.py` e `config.py`.
- L'**elaboratore** conosce le fonti solo attraverso l'interfaccia comune.
- Il **postino** conosce solo il database e Telegram.
- Il **pianificatore** conosce le fonti e l'elaboratore.
- Bot e dashboard leggono il database e chiedono lo stato al pianificatore.

Perché conta: se una freccia va al contrario (per esempio una fonte che chiama Telegram), modificare una parte ne rompe un'altra. Oggi c'è un caso: `telegram_ui.py` e `dashboard.py` importano direttamente `sources.ebay` per leggere la quota. Si sistema dando al pianificatore un metodo "stato delle quote".

## 4. I casi della Fase 2, visti con questa architettura

| Caso | Chi lo gestisce |
|---|---|
| Subito lento o giù | Solo il suo turno rallenta. Ha il suo client e il suo timeout. eBay non se ne accorge |
| Telegram giù | La coda cresce nel database. Il postino riprova. Le fonti continuano a lavorare |
| Riavvio | Coda e `source_state` sono nel database. Si riparte senza perdere né ripetere |
| Lo stesso oggetto su più mercati eBay | Stesso gruppo, quindi lo vede l'elaboratore in un colpo solo e ne tiene uno |
| Lo stesso oggetto su eBay e Subito | Due notifiche, come deciso (D4) |
| Una parola nuova aggiunta dal telefono | Il pianificatore rilegge le parole a ogni turno |
| Subito cambia formato | Il guasto silenzioso lo segnala entro 30 minuti |
| Due turni elaborano nello stesso istante | Il lucchetto li mette in fila |

## 5. Come ci arriviamo senza rompere eBay

Questa è la scaletta per la Fase 6. Ogni passo finisce con tutti i test verdi e il bot funzionante solo con eBay, prima di toccare Subito.

1. **Log su file e tabella `runs`.** Cambio piccolo, utile subito per vedere il resto.
2. **Coda di notifiche (outbox).** Il cambio più delicato, quindi si fa presto, con test dedicati.
3. **Registrazione delle fonti e rimozione dei riferimenti a eBay dal monitor.** eBay diventa "una fonte come le altre".
4. **Pianificatore a gruppi.** eBay diviso in due gruppi.
5. **Più parole per annuncio, esclusioni per parola.**
6. **Guasto silenzioso e `source_state`.**
7. **Fonte Subito**, con i test su risposte salvate.
8. **Menu "Fonti" nel bot e nella dashboard.**

Dopo il passo 6 il sistema è pronto per qualsiasi fonte. Il passo 7 è l'unico che dipende dalla Fase 4.

## 6. Cosa non faccio, e perché

- **Nessun browser automatizzato** (Selenium, Playwright). Centinaia di MB di RAM per fonte. Lo terrei come ultima risorsa, e solo se un sito non ha alternative.
- **Nessun processo separato per fonte.** Tutto in un unico processo asincrono: per poche richieste al minuto è più leggero e più semplice da gestire.
- **Nessuna riscrittura di `sources/ebay.py`.** Riceve solo il nome del gruppo.

## 7. Domande per te

Solo due, e brevi:

1. **Divisione dei mercati eBay.** Ti va bene veloci IT, DE, FR, ES, AT, BE, NL, CH e lenti GB, IE, PL, US, CA, AU, HK, SG? Se per esempio compri spesso dal Regno Unito, lo sposto tra i veloci (ma il gruppo veloce rallenta un po').
2. **Avviso "coda bloccata".** Se Telegram non accetta messaggi per 10 minuti, non posso avvisarti su Telegram. Ti basta vederlo nella dashboard e nel log?
