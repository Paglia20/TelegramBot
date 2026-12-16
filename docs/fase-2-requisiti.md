# Fase 2: requisiti

Data: 6 dicembre 2026. Si basa sulla Fase 1 (`fase-1-analisi.md`) e sulle tue risposte:
ritmo diverso per fonte, tutti i 16 mercati eBay, dashboard e inviti restano, il bot per ora gira sul Mac, Facebook Marketplace fuori e attenzione su Subito.

## Prima di tutto: due conseguenze delle tue risposte

### Tutti i 16 mercati eBay: cosa significa in pratica

La quota è 5.000 chiamate al giorno. Il programma ne usa al massimo il 90% (4.500) per sicurezza. Ogni ciclo fa almeno una chiamata per mercato.

Il conto è semplice: secondi in un giorno diviso cicli possibili.

| Parole chiave | Chiamate per ciclo (16 mercati) | Ciclo eBay più veloce |
|---|---|---|
| da 1 a 5 | 16 | circa 5 minuti |
| da 6 a 10 | 32 | circa 10 minuti |
| da 11 a 15 | 48 | circa 15 minuti |

Le parole vengono raggruppate fino a 5 per ricerca, per questo il salto avviene ogni 5 parole. E se un mercato ha molti annunci nuovi, legge una seconda pagina, che consuma altra quota.

Quindi, con tutti i mercati, **eBay non sarà mai "al minuto"**. Sarà 5 minuti nel caso migliore e peggiora man mano che aggiungi parole. È un compromesso accettabile se sai che c'è. Due modi per migliorarlo senza togliere mercati, da valutare più avanti:

- **Mercati a due velocità.** Italia e Germania ogni 5 minuti, Australia e Hong Kong ogni 30. Per oggetti da collezione spediti dall'Asia arrivare 25 minuti dopo cambia poco.
- **Più quota.** eBay offre gratis un "Application Growth Check" per alzare il limite. Richiede di compilare un modulo e spiegare l'uso. Per un progetto personale non è garantito.

Subito invece non ha una quota dichiarata, quindi lì il minuto è possibile. Ma "possibile" dipende da quanto il sito tollera, e lo vedremo in Fase 4.

### Dove far girare il bot

Ci sono quattro opzioni realistiche. Il criterio che pesa di più è uno che forse non hai considerato: **il tipo di indirizzo IP**.

I siti come Subito usano sistemi anti bot. Questi sistemi trattano in modo molto diverso un IP di casa (una normale linea Fastweb o TIM) e un IP di un datacenter (Railway, AWS, un VPS). Il traffico dai datacenter viene spesso bloccato a priori, perché le persone vere non navigano da lì. È un'ipotesi da verificare in Fase 4, ma è un caso molto comune.

| Opzione | Pro | Contro |
|---|---|---|
| **Mac** | Gratis, già pronto, IP di casa | Se si chiude il coperchio o va in stop, il monitor si ferma. Non è fatto per stare acceso sempre |
| **Raspberry Pi a casa** | Acceso sempre, consuma 3-5 W (pochi euro all'anno), IP di casa | Costa circa 80-100 euro una volta. Va configurato |
| **Railway / VPS** | Sempre acceso, niente hardware | Circa 5 euro al mese. IP di datacenter, probabile blocco su Subito. Su Railway il disco si azzera a ogni deploy se non aggiungi un volume, e perderesti lo storico |
| **Mac mini o vecchio PC sempre acceso** | Come il Raspberry, più potente | Consuma di più. Ha senso solo se ce l'hai già |

**La mia proposta:** sviluppa e prova sul Mac adesso. Quando il sistema è stabile, spostalo su un Raspberry Pi. Per vedere la dashboard dal telefono usa un **Cloudflare Tunnel**: è gratuito, non richiede di aprire porte sul router, e il codice lo supporta già (`DASHBOARD_PUBLIC_URL`). Il tunnel funziona anche dal Mac, quindi puoi provarlo subito.

Una nota sul "consultare dal telefono": il bot Telegram è già un'interfaccia da telefono. Comandi, parole, pausa e stato funzionano da lì senza dashboard. La dashboard pubblica serve solo se vuoi vedere grafici e tabelle. Tienila, ma sappi che è l'unica parte del sistema esposta su internet, quindi quella da curare di più per la sicurezza.

Se resti sul Mac per un po': in Impostazioni di Sistema, sezione Batteria o Risparmio energia, impedisci lo stop automatico quando è collegato all'alimentazione. Oppure avvia il bot con `caffeinate -i python main.py`.

---

## Come leggere i requisiti

Un **requisito** è una frase che dice cosa deve essere vero del software quando è finito. Serve a due cose: sapere cosa costruire e sapere quando hai finito.

Ci sono tre tipi:

- **Funzionale**: una cosa che il sistema *fa*. "Manda una notifica quando trova un annuncio nuovo."
- **Non funzionale**: *come* lo fa, cioè una qualità. "Lo fa entro due minuti." "Non si blocca se un sito è giù."
- **Vincolo**: un limite che non scegli tu, ti viene imposto. "eBay concede 5.000 chiamate al giorno."

Un trucco per distinguerli: se togli un requisito funzionale, manca una funzione. Se togli un non funzionale, la funzione c'è ancora, ma funziona male. Se ignori un vincolo, qualcuno o qualcosa ti ferma.

Per ogni requisito indico anche lo **stato**: *c'è già*, *parziale* o *da fare*.

---

## Requisiti funzionali

### RF1. Gestire le parole chiave mentre il programma gira
- **Cosa significa:** puoi aggiungere, togliere o modificare parole senza riavviare.
- **Perché conta:** il monitor gira per settimane. Fermarlo per cambiare una parola fa perdere annunci.
- **Esempio:** dal telefono scrivi `/aggiungi Lego Technic 42143` e al ciclo successivo viene già cercata.
- **Stato:** c'è già.

### RF2. Filtri per singola parola chiave
- **Decisione (6 dicembre):** niente filtri. Ogni parola chiave viene cercata così com'è su tutte le fonti attive. Restano solo le esclusioni (globali e per parola, vedi D3).
- **Nota:** il documento iniziale li prevedeva (prezzo, categoria, condizioni, zona). Toglierli semplifica molto il sistema. Se un giorno servono, si aggiungono come colonne della tabella delle parole senza cambiare l'architettura.

### RF3. Più fonti, ognuna indipendente
- **Cosa significa:** ogni sito è un modulo separato. Puoi accenderlo, spegnerlo e configurarlo da solo.
- **Perché conta:** i siti cambiano senza avvisare. Se Subito cambia il suo JSON, devi poter riparare o spegnere solo Subito.
- **Esempio:** spegni eBay Hong Kong dal menu e tutto il resto continua.
- **Stato:** parziale. L'interfaccia comune c'è, ma il monitor conosce eBay per nome (vedi Fase 1, punto 4.2).

### RF4. Riconoscere gli annunci nuovi
- **Cosa significa:** a ogni controllo il sistema confronta i risultati con quelli già visti e tiene solo quelli mai visti prima.
- **Perché conta:** è il cuore del progetto. Senza, ogni minuto riceveresti gli stessi 50 annunci.
- **Esempio:** alle 10:00 Subito restituisce 30 annunci, tutti già visti. Alle 10:01 ne restituisce 30, di cui uno nuovo in cima. Solo quello genera una notifica.
- **Stato:** c'è già.

### RF5. Formato comune dei dati
- **Cosa significa:** ogni fonte traduce i suoi dati in una stessa struttura: titolo, prezzo, valuta, link, immagini, fonte, ID originale, parola chiave, data di pubblicazione, data di rilevamento, zona.
- **Perché conta:** il resto del sistema (database, notifiche, dashboard) non deve sapere da che sito arriva un annuncio. Così aggiungere un sito non tocca il resto.
- **Esempio:** eBay chiama il prezzo `price.value`, Subito lo mette in un elenco di "features". Entrambi diventano `Listing.price`.
- **Stato:** parziale. Mancano zona e data di rilevamento nel modello. Alcuni campi sono solo eBay (aste, offerte), e vanno resi opzionali.

### RF6. Storico e niente doppioni
- **Cosa significa:** ogni annuncio notificato viene salvato. Lo stesso annuncio non viene mai notificato due volte. L'identità si basa, in ordine, su ID del sito, URL normalizzato, impronta di venditore e titolo.
- **Perché conta:** una notifica ripetuta è fastidiosa. Dieci notifiche ripetute ti fanno silenziare il bot.
- **Esempio:** l'annuncio Subito 12345 viene trovato alle 10:01 e notificato. Alle 10:02 è ancora in cima ai risultati: viene riconosciuto e ignorato.
- **Stato:** c'è già.

### RF7. Comportamento configurabile quando un annuncio cambia
- **Cosa significa:** scegli cosa fare se un annuncio già visto cambia: ignorare, aggiornare in silenzio, oppure notificare.
- **Perché conta:** un ribasso di prezzo è spesso l'occasione migliore. Un cambio di una virgola nel titolo invece non interessa.
- **Esempio:** la Ferrari F40 Burago passa da 45 a 30 euro. Ricevi "Prezzo ribassato: 30 euro (prima 45)".
- **Stato:** parziale. Esistono "ignora" e "notifica solo i ribassi". Si possono aggiungere gli altri casi con poco lavoro.
- **Limite da conoscere:** te ne accorgi solo se l'annuncio ricompare nei risultati recenti. Un annuncio di tre giorni fa che cambia prezzo non risale in cima a una ricerca ordinata per data, quindi non lo vedrai. Controllarlo richiederebbe di rileggere gli annunci uno per uno, cosa costosa. Propongo di accettare questo limite.

### RF8. Notifica Telegram con foto
- **Cosa significa:** ogni annuncio nuovo arriva come messaggio con titolo, prezzo, sito, link e foto.
- **Perché conta:** è l'unico modo in cui vedi il risultato.
- **Stato:** c'è già, con tre tentativi in cascata (album, foto singola, solo testo).

### RF9. Coda di invio che sopravvive agli errori
- **Cosa significa:** se Telegram non risponde, la notifica resta in una coda salvata nel database e viene ritentata, anche dopo un riavvio.
- **Perché conta:** oggi, se l'invio fallisce, la notifica si ritenta solo se l'annuncio è ancora tra i primi risultati. Su una ricerca molto attiva può sparire e la notifica è persa.
- **Esempio:** il Mac perde il Wi-Fi per 3 minuti. In quel tempo trovi due annunci. Quando torna la rete, arrivano entrambi.
- **Stato:** da fare.

### RF10. Uso da telefono e più utenti
- **Cosa significa:** gestire tutto dal telefono (bot e dashboard) e condividere il bot con persone invitate.
- **Stato:** c'è già. Da decidere: le persone invitate vedono le tue stesse parole o ognuna le sue? Oggi sono condivise.

### RF11. Stato e statistiche
- **Cosa significa:** poter rispondere sempre a: quando è stato l'ultimo controllo, quanto è durato, quali fonti hanno risposto, quanti annunci analizzati, quanti nuovi, quanti doppioni, quali errori.
- **Perché conta:** un monitor che si ferma in silenzio è peggio di uno che non c'è, perché ti fa credere di essere coperto.
- **Stato:** parziale. I dati esistono, ma vivono in memoria e si perdono al riavvio. Mancano per fonte nel tempo.

### RF12. Avvisi quando una fonte smette di funzionare
- **Cosa significa:** se una fonte fallisce più volte di fila, ricevi un avviso su Telegram, e un altro quando torna.
- **Stato:** c'è già per gli errori. **Manca per il guasto silenzioso**, vedi sotto.

---

## Requisiti non funzionali

### RNF1. Frequenza per fonte
- **Cosa significa:** ogni fonte ha il suo intervallo. Subito ogni 60 secondi, eBay al minimo permesso dalla quota.
- **Perché conta:** le fonti hanno limiti diversi. Un ritmo unico costringe tutte al passo della più lenta.
- **Stato:** da fare. Oggi il ciclo è unico.

### RNF2. Tempo di rilevamento
- **Cosa significa:** il tempo tra la pubblicazione di un annuncio e la tua notifica.
- **Valore realistico:** Subito circa 1-2 minuti. eBay circa 5-10 minuti con 16 mercati. Va detto che anche il sito ci mette del tempo a mostrare un annuncio nella ricerca: non controlli quel ritardo.

### RNF3. Leggerezza
- **Cosa significa:** poche richieste, pochi dati, poca CPU e RAM.
- **Valore proposto:** meno di 100 MB di RAM, CPU quasi sempre ferma, un ciclo Subito sotto i 3 secondi. Su un Raspberry si misura facilmente.
- **Come:** richieste JSON invece di pagine HTML, una sessione HTTP per fonte riusata, niente browser automatizzati (Selenium o Playwright pesano centinaia di MB e li eviterei).

### RNF4. Isolamento dei guasti
- **Cosa significa:** un problema in una fonte non tocca le altre.
- **Esempio:** Subito risponde dopo 30 secondi. eBay deve comunque completare il suo controllo in tempo.
- **Stato:** parziale. Gli errori sono già isolati. Il client HTTP però è condiviso, e con un ciclo unico una fonte lenta allunga il ciclo di tutte.

### RNF5. Niente cicli sovrapposti
- **Cosa significa:** se un controllo di una fonte non è finito, il successivo della stessa fonte non parte.
- **Stato:** c'è già (il ciclo aspetta la fine del precedente). Con ritmi per fonte la regola diventa "per fonte".

### RNF6. Riavvio senza danni
- **Cosa significa:** se il programma si ferma e riparte, non rimanda annunci vecchi e non perde quelli trovati nel frattempo.
- **Stato:** parziale. Lo storico è salvato, quindi niente doppioni. Ma la "memoria" dell'ultimo controllo per la paginazione è in RAM. E durante il tempo spento gli annunci si perdono se escono dalla prima pagina.

### RNF7. Estendibilità
- **Cosa significa:** aggiungere un sito vuol dire scrivere un file nuovo in `sources/` e una sezione nella configurazione. Nient'altro.
- **Test pratico:** se per aggiungere Subito devi modificare `monitor.py`, il requisito non è soddisfatto.

### RNF8. Configurazione semplice, segreti separati
- **Stato:** c'è già. `config.py` per le impostazioni, `.env` per i token, database per ciò che cambi dal telefono. Da valutare in Fase 3 se spostare le impostazioni delle fonti in un file più leggibile.

### RNF9. Log su file
- **Cosa significa:** i log restano anche dopo un riavvio, con una dimensione massima.
- **Stato:** da fare. Oggi vanno solo a schermo.

### RNF10. Testabilità
- **Cosa significa:** ogni fonte si può provare senza internet, con risposte salvate in un file.
- **Perché conta:** quando Subito cambia il JSON, vuoi un test che fallisce, non un bot che resta muto.
- **Stato:** c'è già per eBay. Va mantenuto per ogni fonte nuova.

### RNF11. Comportamento rispettoso verso i siti
- **Cosa significa:** frequenza moderata, nessun aggiramento di login o CAPTCHA. Se un sito blocca, ci si ferma e si avvisa invece di insistere.
- **Perché conta:** è un tuo requisito esplicito. E insistere dopo un blocco peggiora solo la situazione (blocco più lungo, o dell'IP).

---

## Vincoli

- **V1. Quota eBay:** 5.000 chiamate al giorno.
- **V2. Niente login, CAPTCHA o aree private.** Esclude Facebook Marketplace.
- **V3. Termini d'uso dei siti.** Subito vieta l'estrazione automatica nei suoi termini. Per un progetto personale e didattico è una tua scelta consapevole. Tienila presente.
- **V4. Il codice eBay non va riscritto.**
- **V5. Hardware domestico** (Mac ora, forse Raspberry dopo): niente soluzioni che chiedono server dedicati o servizi a pagamento.

---

## Le tue domande sui casi limite

**Due fonti restituiscono lo stesso annuncio.**
Dentro eBay succede spesso: lo stesso oggetto appare su eBay Italia e eBay Germania. È già gestito con l'impronta venditore e titolo. Tra siti diversi (stesso oggetto su eBay e su Subito) il venditore ha nomi diversi e i titoli cambiano, quindi non c'è un modo affidabile di riconoscerlo. Propongo di **non deduplicare tra siti diversi**: due notifiche per lo stesso oggetto su due siti sono un'informazione utile (puoi scegliere il prezzo migliore), non rumore.

**Un annuncio cambia prezzo.**
Vedi RF7. Si gestisce, ma solo finché l'annuncio è tra i risultati recenti.

**Una fonte non risponde per dieci minuti.**
Il sistema riprova con attese crescenti (backoff) e dopo 5 errori ti avvisa. Il rischio vero è al ritorno: se nei dieci minuti sono usciti molti annunci, alcuni potrebbero essere già scesi in seconda pagina. La paginazione incrementale, che eBay ha già, va replicata per Subito: "leggi pagine finché non trovi un annuncio già visto, con un massimo".

**Il programma viene riavviato.**
Lo storico è nel database, quindi niente doppioni. Al riavvio il programma non sa più quando ha controllato l'ultima volta, quindi legge solo la prima pagina. Proposta: salvare nel database l'ora dell'ultimo controllo riuscito per ogni fonte e ricerca.

**Aggiungi parole mentre il programma gira.**
Già gestito: al ciclo successivo vengono cercate. E il sistema notifica solo annunci pubblicati dopo l'aggiunta (con 15 minuti di margine), così non ricevi 200 annunci vecchi in un colpo. Attenzione: su Subito la data di pubblicazione va verificata (Fase 4). Se non è affidabile, la regola diventa "al primo controllo segna tutto come visto senza notificare".

**Un annuncio viene pubblicato e rimosso prima del controllo.**
Non lo vedrai mai. Nessun sistema a controllo periodico può vederlo. Con un ciclo di un minuto il caso è raro, ed è un limite da accettare.

**Più parole corrispondono allo stesso annuncio.**
Oggi vince la parola più lunga e arriva una sola notifica. Con i filtri per parola (RF2) la regola diventa: vince la prima parola il cui testo **e** i cui filtri corrispondono. Propongo una sola notifica che elenca tutte le parole corrispondenti, per esempio "Categoria: Ferrari F40, Modellini".

**Come evitare notifiche doppie.**
Tre livelli: storico per ID, impronta venditore e titolo dentro lo stesso sito, e registrazione nello storico **solo dopo** l'invio riuscito. Il caso rimasto scoperto è il crash esatto tra invio e salvataggio: ricevi un doppione al riavvio. È raro e accettabile.

**Come sapere che il sistema controlla davvero tutte le fonti.**
Questo è il punto più sottovalutato, e lo spiego sotto.

---

## Requisiti che non avevi considerato

### Il guasto silenzioso
È il problema più pericoloso di questi sistemi. Un giorno Subito cambia un nome nel JSON. La richiesta funziona (codice 200), nessun errore, ma il parser trova **zero annunci**. Il bot sembra sano e tu non ricevi più niente da Subito, per settimane.

Soluzione proposta: per ogni fonte, se per N controlli di fila la risposta contiene zero risultati su una ricerca che di solito ne ha, oppure se i campi principali spariscono, lo si tratta come un errore e arriva un avviso. (Il riepilogo giornaliero è stato scartato: lo stato si controlla con /stato o dalla dashboard.)

### Annunci ripubblicati
Su Subito molti venditori cancellano e ripubblicano lo stesso annuncio per farlo risalire. Ha un ID nuovo, quindi per il sistema è nuovo. L'impronta venditore e titolo lo riconosce, se Subito espone un identificativo del venditore. Da verificare in Fase 4.

### Parole troppo generiche
"Modellini" su Subito può dare decine di annunci all'ora. Esiste già un limite di notifiche per ciclo con una coda. Va deciso se e come avvisarti ("questa parola genera troppi risultati").

### Limiti di Telegram
Telegram accetta circa 30 messaggi al secondo in totale e circa 20 al minuto verso un gruppo. Con più utenti invitati e molti annunci si arriva al limite. La libreria lo gestisce già rallentando, ma il ciclo si allunga. Un motivo in più per la coda separata (RF9).

### Fuso orario e date
Le fonti danno le date in formati e fusi diversi. Tutto va salvato in UTC e mostrato in ora italiana.

### Privacy degli invitati
Se condividi il bot, gli invitati vedono le tue parole chiave. Decidi se va bene.

### Sicurezza della dashboard pubblica
Esposta su internet, va protetta. Il sistema a link temporanei che hai è una buona base. Va solo verificato in Fase 3.

---

## Decisioni

Confermate il 6 dicembre 2026: tutte come proposte, tranne D2 (nessun filtro) e D9 (nessun riepilogo).

| # | Decisione | Mia proposta |
|---|---|---|
| D1 | eBay a due velocità per mercato? | Sì: mercati europei principali ogni 5 minuti, gli altri ogni 15-30 |
| D2 | Filtri da supportare subito | **Deciso: nessun filtro.** Solo la parola chiave su tutte le fonti. Cambiato il 16 dicembre 2026: ogni parola può valere solo per alcune fonti e avere un limite di prezzo, entrambi facoltativi |
| D3 | Esclusioni globali o per parola? | Entrambe: le globali restano, ogni parola può averne di proprie |
| D4 | Deduplicare tra siti diversi? | No |
| D5 | Più parole sullo stesso annuncio | Una notifica con tutte le parole |
| D6 | Cambi di un annuncio | Notificare solo i ribassi (come oggi), aggiornare in silenzio il resto |
| D7 | Invitati: parole condivise o personali? | Condivise per ora. Personali complicano molto il sistema |
| D8 | Avviso per guasto silenzioso | Sì, dopo 30 minuti di zero risultati su una ricerca abituata ad averne |
| D9 | Riepilogo giornaliero | **Deciso: no** |
| D10 | Hosting | Mac ora, Raspberry Pi con Cloudflare Tunnel quando è stabile |
