# Come i siti riconoscono i robot

Una spiegazione semplice, con esempi presi dal tuo monitor.

Questo documento spiega **come funzionano** le protezioni anti-bot e **come i siti capiscono** chi è un robot. Non spiega come superarle. Alla fine trovi cosa fare quando una fonte ti blocca.

---

## 2. robots.txt: il cartello sulla porta

Ogni sito può mettere un file chiamato `robots.txt`. Lo trovi sempre allo stesso indirizzo, per esempio `subito.it/robots.txt`.

È come un **cartello appeso alla porta**: "I robot non possono entrare in cucina".

Il cartello **non chiude niente**. Non c'è un lucchetto. Un programma maleducato può ignorarlo e entrare lo stesso. Ma il cartello dice chiaramente cosa vuole il padrone di casa. Se lo ignori, non puoi dire "non lo sapevo".

**Nel tuo progetto.** Il `robots.txt` di Subito dice che l'accesso automatico è vietato senza permesso e blocca il percorso `/hades/`. Il tuo monitor funziona lo stesso, perché il cartello non è un lucchetto. Ma è giusto sapere che Subito non è d'accordo. Per questo il monitor va piano e si ferma al primo segnale di fastidio.

---

## 3. Rate limiting: il negoziante che conta

Pensa a un negoziante. Entri e chiedi "avete la F40 in scala 1:18?". Ti risponde. Dopo cinque secondi rientri e chiedi la stessa cosa. E poi ancora. E ancora. Dopo un po' il negoziante ti dice: "Basta, torna più tardi".

Il **rate limiting** è questo. Il sito **conta quante richieste** arrivano da te in un certo tempo. Se superi un limite, ti ferma per un po'.

Di solito te lo dice con un codice:

- `429` vuol dire "troppe richieste, rallenta".
- `403` vuol dire "non ti faccio entrare".

**Nel tuo progetto.** Questo è il motivo dello **stop di 2 ore** quando una fonte risponde `403` o `429`. Il negoziante ti ha detto basta. La cosa educata è andare via e tornare dopo, non bussare ancora. Se continui a bussare, il negoziante si ricorda di te e la prossima volta ti caccia prima.

---

## 4. Reputazione dell'IP: da dove arrivi

Ogni dispositivo connesso a internet ha un **indirizzo IP**. È come l'indirizzo di casa della tua connessione.

I siti sanno da che tipo di posto arriva un indirizzo. Ci sono due grandi famiglie:

- **IP di casa.** Quello del tuo router di Fastweb, TIM, Iliad. Dietro ci sono di solito persone vere.
- **IP di datacenter.** Quello dei server in affitto, come Amazon, Google Cloud, Hetzner. Dietro ci sono quasi sempre programmi.

Immagina due persone che suonano alla porta. Una arriva a piedi dal palazzo di fronte. L'altra scende da un furgone senza scritte, insieme ad altri cento furgoni uguali. Il buttafuori si fida di più della prima.

In più i siti tengono una **lista di cattiva reputazione**. Se da un indirizzo sono arrivati molti robot in passato, quell'indirizzo è sospetto anche quando lo usa una persona onesta.

**Nel tuo progetto.** Dal tuo Mac, con l'IP di casa, Subito risponde. Dal mio ambiente di lavoro, che è un server in un datacenter, Subito non risponde proprio. È uno dei motivi per cui abbiamo deciso di far girare il monitor sul Mac e poi magari su un Raspberry Pi a casa, e non su un server in affitto.

Attenzione a un rischio: se il tuo IP di casa prende una brutta reputazione, il blocco vale **anche quando navighi tu** su Subito dal browser. Un motivo in più per andare piano.

---

## 5. Gli header: come ti presenti

Ogni richiesta porta con sé dei piccoli biglietti chiamati **header**. Dicono cose come:

- "Sono Chrome, versione 131, su un Mac" (questo si chiama `User-Agent`).
- "Parlo italiano e inglese".
- "Accetto pagine compresse".

È come **presentarsi alla porta**. Una persona normale dice "Ciao, sono Marco, vengo per la festa". Un programma semplice a volte dice "Sono python-httpx 0.27". Il buttafuori capisce subito.

Questo è il controllo **più facile** da fare per un sito, e anche il più debole. Infatti i siti seri non si fermano qui.

---

## 6. La firma TLS: la stretta di mano

Quando il tuo programma si collega a un sito con `https`, prima di tutto fa una **stretta di mano** segreta per creare un canale cifrato. Si chiama **TLS**.

Ogni programma stringe la mano in un modo un po' diverso. Chrome la stringe in un modo. Firefox in un altro. Python con `httpx` in un altro ancora. Cambia l'ordine delle cose che propone, le opzioni che supporta, piccoli dettagli.

Immagina che ognuno abbia una stretta di mano tutta sua. Il buttafuori non ti ha ancora sentito parlare, ma dalla stretta di mano sa già **che tipo di persona sei**.

Questa "firma" della stretta di mano si chiama spesso **impronta TLS**. E qui c'è il punto importante:

> Puoi scrivere negli header "sono Chrome". Ma se la tua stretta di mano è quella di Python, il buttafuori vede che **stai dicendo una cosa e ne stai facendo un'altra**. Ed è proprio questo che lo insospettisce di più.

Per questo, nella Fase 4, abbiamo scritto che un programma Python può essere bloccato **anche se manda gli stessi identici parametri** del browser.

---

## 7. L'impronta del browser: come sei fatto

Un browser vero, quando apre una pagina, esegue del codice JavaScript. Quel codice può raccogliere tanti piccoli dettagli:

- quanto è grande lo schermo,
- che caratteri (font) sono installati,
- che scheda video c'è,
- che fuso orario e che lingua usi,
- come disegna un'immagine invisibile (ogni computer la disegna in modo leggermente diverso).

Messi insieme, questi dettagli formano un'**impronta**. Come un'impronta digitale. Ogni computer ne ha una un po' diversa.

Un programma come il tuo monitor **non esegue JavaScript**. Quindi non ha nessuna impronta da mostrare. Per il buttafuori è come una persona senza faccia. Molto sospetto.

---

## 8. La sfida JavaScript di Cloudflare: il compito da fare

**Cloudflare** è un'azienda che sta "davanti" a milioni di siti. Tutte le richieste passano prima da lei, poi arrivano al sito.

Quando Cloudflare ha un dubbio, invece di farti entrare ti dà **un compito**. È quella pagina che dice "Verifica in corso, attendi qualche secondo".

In quella pagina c'è un piccolo programma JavaScript. Il browser lo esegue da solo, senza che tu faccia niente. Il programma:

1. fa dei calcoli,
2. controlla l'impronta del browser (punto 7),
3. manda il risultato a Cloudflare.

Se il risultato va bene, Cloudflare ti dà un **biglietto d'ingresso** (un cookie). Con quel biglietto entri per un po' senza rifare il compito.

Pensa a un buttafuori che ti dice: "Prima di entrare, risolvi questo indovinello". Una persona con un browser lo risolve senza accorgersene. Un programma che non sa leggere JavaScript non capisce nemmeno che c'è un indovinello. Vede solo una pagina strana e resta fuori.

**Nel tuo progetto: ferrarichat.** Hai visto che ferrarichat blocca **anche il feed RSS**. Il motivo è semplice: gli amministratori hanno acceso la sfida di Cloudflare su **tutto il sito**, porta d'ingresso e porta di servizio. Un lettore RSS è un programma. Riceve l'indovinello invece del feed e non sa cosa farci. E siccome ferrarichat mostra la sfida perfino al browser del tuo Mac, vuol dire che la protezione è impostata in modo molto severo. Non c'è una strada pulita.

---

## 9. Turnstile e CAPTCHA: il test per umani

Un **CAPTCHA** è il test che conosci: "seleziona tutte le immagini con un semaforo", oppure "scrivi le lettere storte". È pensato per essere facile per una persona e difficile per un programma.

**Turnstile** è la versione nuova di Cloudflare. Spesso è solo una casella "Verifica di essere umano". A volte non devi nemmeno cliccare. Dietro le quinte guarda le stesse cose della sfida JavaScript: impronta, comportamento, reputazione.

Quando un sito arriva a mostrarti un CAPTCHA, sta dicendo in modo chiarissimo: **"qui voglio solo persone"**. Per questo nel progetto abbiamo fissato una regola fin dall'inizio: niente risoluzione di CAPTCHA, né a mano né con servizi esterni.

---

## 10. DataDome: il buttafuori che guarda tutto insieme

**DataDome** è uno dei sistemi anti-bot più severi. È usato da Subito, Leboncoin, Vinted e molti altri.

La sua forza è che **non guarda una cosa sola**. Mette insieme tutto quello che abbiamo visto:

- la reputazione dell'IP (punto 4),
- gli header (punto 5),
- la stretta di mano TLS (punto 6),
- l'impronta del browser (punto 7),
- il **comportamento**: quanto spesso chiedi, a che ritmo, se ti muovi come una persona.

Poi dà un **punteggio**. Pensa a un voto da 0 a 100 su "quanto sembri un robot". Sotto una soglia entri. Sopra la soglia ricevi una sfida o un `403`.

Il comportamento conta molto. Una persona vera guarda la pagina, scorre, clicca un annuncio, torna indietro. Un robot chiede la stessa ricerca **ogni 60 secondi esatti**, giorno e notte. Anche se ogni singola richiesta sembra normale, la **regolarità** è un indizio.

E c'è una cosa importante: DataDome **impara**. Ogni sito che lo usa gli insegna qualcosa. Le regole cambiano spesso. Quello che passa oggi può non passare domani.

**Nel tuo progetto: Subito.** Subito usa DataDome. Hai visto che:

- l'indirizzo `hades.subito.it` risponde `200` anche da `curl` sul tuo Mac,
- le normali pagine HTML del sito invece ti bloccano.

Perché? Non lo sappiamo con certezza, perché le regole di DataDome sono segrete. Ma la spiegazione più probabile è questa. Ogni "porta" del sito può avere regole diverse. Le pagine HTML sono fatte per i browser: lì DataDome si aspetta di poter eseguire il suo JavaScript e controllare l'impronta. Un programma che non lo esegue è subito sospetto. L'indirizzo `hades` invece è usato anche dall'app di Subito sul telefono, che non è un browser. Quindi lì le regole sono, per ora, più morbide.

La parola importante è **per ora**. Subito può cambiare le regole in qualsiasi momento, senza avvisare. Per questo il monitor deve accettare un `403` come una risposta normale, fermarsi e avvisarti, non insistere.

**Nel tuo progetto: Vinted e Leboncoin.** Questi due sono i casi più difficili:

- **Leboncoin** è il cliente "vetrina" di DataDome. DataDome lo usa come esempio di successo. Vuol dire che lì le regole sono al massimo.
- **Vinted** usa DataDome **e** Cloudflare insieme. Due buttafuori uno dopo l'altro. In più chiede un biglietto di sessione anche per guardare.

In entrambi i casi, un programma semplice viene fermato quasi subito. E gli articoli che trovi online su questi siti parlano solo di come **ingannare** le protezioni. Che è proprio quello che non facciamo.

---

## 11. Riassunto in una tabella

| Protezione | L'esempio di tutti i giorni | Cosa controlla | Quanto è severa |
|---|---|---|---|
| robots.txt | Cartello sulla porta | Niente, è solo un avviso | Nessun blocco vero |
| Rate limiting | Negoziante che conta le visite | Quante richieste fai | Bassa o media |
| Reputazione IP | Da dove arrivi | Casa o datacenter, passato dell'indirizzo | Media |
| Header | Come ti presenti | Chi dici di essere | Bassa |
| Impronta TLS | La stretta di mano | Che programma sei davvero | Alta |
| Impronta browser | Come sei fatto | Schermo, font, scheda video | Alta |
| Sfida JavaScript | Indovinello prima di entrare | Se sai eseguire JavaScript come un browser | Alta |
| CAPTCHA e Turnstile | Test per umani | Se sei una persona | Molto alta |
| DataDome | Buttafuori che dà un voto | Tutto insieme, anche il comportamento | Molto alta |

---

## 12. Perché non le aggiriamo

Si potrebbe pensare: "Basta far finta di essere Chrome in tutto e per tutto". Esistono strumenti fatti apposta. Non li usiamo, per tre motivi.

1. **Il padrone di casa ha detto no.** Se un sito mette una sfida o un CAPTCHA, ha deciso di non volere programmi. Ingannare il buttafuori non cambia quella decisione. La rende solo più nascosta.
2. **È una corsa che perdi.** Le protezioni cambiano ogni settimana. Un trucco che funziona oggi si rompe domani. Il tuo monitor diventerebbe un lavoro infinito di riparazioni, invece di un progetto per imparare.
3. **Rischi il tuo IP di casa.** Se il sito capisce che lo stai ingannando, può bloccare il tuo indirizzo. E allora non entri più nemmeno tu, dal browser, per comprare.

---

## 13. Cosa fare quando una fonte ti blocca

Quando una fonte risponde `403`, `429`, una pagina di verifica o un CAPTCHA, hai quattro strade pulite. Sono in ordine, dalla migliore alla peggiore.

**1. Cercare una strada ufficiale.**
Molti siti hanno delle **API ufficiali**: porte fatte apposta per i programmi, con regole chiare. eBay è l'esempio perfetto: il tuo monitor usa la Browse API con una chiave tua, e nessuno ti blocca finché rispetti la quota. Prima di provare un sito, cerca sempre "nome del sito API" o "developer".

**2. Cercare un feed pubblico.**
RSS, Atom, newsletter, notifiche via email. Molti forum e siti di annunci hanno già un modo per avvisarti delle novità. Se c'è, è la strada più semplice e più educata.

**3. Chiedere il permesso.**
Scrivi agli amministratori. Spiega che è un progetto personale, che fai una richiesta ogni tanto, che non rivendi i dati. A volte dicono sì, a volte ti danno un feed, a volte ti mettono in una lista di accesso. Per ferrarichat questa è l'unica strada possibile. Il peggio che può succedere è un no.

**4. Rinunciare alla fonte.**
Non è una sconfitta. È una decisione. Nel documento delle fonti la segni come "non fattibile in modo pulito" e passi alla prossima. Ci sono molte fonti aperte: Marktplaats, 2dehands, OLX, Kleinanzeigen. Il tempo che spenderesti a combattere un buttafuori lo usi meglio su queste.

**E mentre la fonte funziona, comportati bene:**

- vai piano, una richiesta al minuto basta e avanza,
- al primo `403` o `429` fermati per **2 ore** e mandati un avviso,
- non riprovare a raffica,
- usa una sola connessione, quella di casa,
- presentati in modo onesto negli header.

Un visitatore educato viene tollerato molto più a lungo di uno insistente.

---

## Parole da ricordare

- **Bot**: un programma che visita i siti da solo.
- **IP**: l'indirizzo della tua connessione a internet.
- **Header**: i biglietti che accompagnano ogni richiesta.
- **TLS**: la stretta di mano cifrata all'inizio di ogni collegamento `https`.
- **Impronta (fingerprint)**: l'insieme di dettagli che rende riconoscibile un programma o un computer.
- **Cookie**: un biglietto che il sito ti dà e che rimostri alla visita dopo.
- **403**: "non entri".
- **429**: "troppe richieste, rallenta".
- **API ufficiale**: una porta costruita dal sito apposta per i programmi.
