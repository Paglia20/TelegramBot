# Tabella delle fonti

Data: 15 dicembre 2026. Tutte le prove sono state fatte dal tuo Mac, con la tua connessione di casa, cercando "ferrari f40".

In breve: delle 19 fonti che hai chiesto, **15 funzionano** (Gumtree solo per il Regno Unito) e **4 no**: OLX, Wallapop, Leboncoin e Milanuncios.

## 1. Come leggere la tabella

- **JSON**: il sito risponde con dati ordinati, pensati per i programmi. È il caso più comodo.
- **RSS**: un elenco di novità fatto apposta per essere letto da programmi. È il più leggero.
- **HTML**: scarichiamo la pagina normale e cerchiamo i dati al suo interno. Funziona, ma si rompe più facilmente se il sito cambia.
- **Frequenza**: ogni quanto il monitor controlla quel sito. È il ritmo più veloce ammesso. Dalla dashboard puoi solo rallentarlo.
- **robots.txt**: il "cartello sulla porta" del sito. "Vieta" vuol dire che il sito chiede ai programmi di non leggere quelle pagine. Non è un blocco tecnico, ma è giusto che tu lo sappia.

Il monitor si presenta sempre con il suo vero nome, `annunci-monitor/2.0 (uso personale)`. Non finge di essere un browser.

## 2. Fonti implementate

### Già presenti prima di oggi

| Fonte | Indirizzo letto | Metodo | Frequenza | Esito |
|---|---|---|---|---|
| eBay, 16 mercati | `api.ebay.com/buy/browse/v1/item_summary/search` | API ufficiale | dipende dalla quota, vedi punto 3 | funziona |
| Subito.it | `hades.subito.it/v1/search/items` | JSON | 60 s | funziona, vedi punto 5 |
| Marktplaats.nl | `marktplaats.nl/lrp/api/search` | JSON | 120 s | funziona, vedi punto 5 |
| 2dehands.be | `2dehands.be/lrp/api/search` | JSON | 120 s | funziona, vedi punto 5 |
| Kleinanzeigen.de | `kleinanzeigen.de/s-sortierung:neueste/...` | HTML | 300 s | funziona, vedi punto 5 |
| Gumtree UK | `gumtree.com/search` | HTML | 300 s | funziona, vedi punto 5 |

### Aggiunte oggi

| Fonte | Indirizzo letto | Metodo | Frequenza | Esito della prova | Limiti | robots.txt |
|---|---|---|---|---|---|---|
| eBay resto del mondo | Browse API, mercato USA senza filtro sul paese | API ufficiale | gruppo lento | 17 annunci, quasi tutti dal Giappone | vede solo chi vende su ebay.com | non si applica, è un'API ufficiale |
| Willhaben.at | `/iad/kaufen-und-verkaufen/marktplatz?keyword=...&sort=1` | HTML | 300 s | 30 annunci | nessuno importante | vieta le ricerche (`keyword=`) |
| Ricardo.ch | `/de/s/<parola>?sort=newest` | HTML | 300 s | 60 annunci | prezzi in franchi | vieta le ricerche con parametri |
| Catawiki | `/buyer/api/v1/search` | JSON | 900 s | 56 lotti | la ricerca non dà il prezzo: leggerai "n.d.". Legge i 100 lotti più pertinenti | non leggibile: il file risponde 403 |
| Vinted.it | `/catalog?search_text=...&order=newest_first` | HTML | 900 s | 96 annunci | non dà la data. Pagina pesante, circa 0,5 MB. È la fonte più a rischio di blocco | non trovato un divieto per il catalogo |
| Bazoš.cz | `/rss.php?hledat=...` | RSS | 180 s | 49 annunci | prezzi in corone | vieta le ricerche (`hledat=`), anche se offre il feed |
| Aukro.cz | `/vysledky-vyhledavani?text=...&sort=startingTime:DESC` | HTML | 600 s | 29 annunci | con parole generiche come "ferrari" l'ordine per data si perde | non trovato un divieto per la ricerca |
| Sbazar.cz | `/api/v1/items/search` | JSON | 120 s | 38 annunci | notifiche senza foto: il server delle immagini le rifiuta | **vieta tutto il sito** |
| FerrariChat | RSS di 5 sezioni di vendita, più le pagine delle discussioni che ti interessano | RSS + HTML | 600 s | 250 discussioni | foto visibili solo agli iscritti. Vedi "Come si leggono i forum" | non leggibile: al suo posto arriva una verifica di Cloudflare |
| FerrariChat Ads | `ads.ferrarichat.com/buy` | HTML | 1800 s | 10 auto | solo auto intere, niente ricambi. Non dà la data | consente la pagina |
| Ferrarista.club | RSS di 3 sezioni, più le pagine delle discussioni che ti interessano | RSS + HTML | 900 s | 75 discussioni | alcune discussioni sono riservate ai soci. Vedi "Come si leggono i forum" | non trovato un divieto per i feed |

Due cose diverse da quello che sapevamo:

- **FerrariChat** era segnato come bloccato da Cloudflare. Oggi i feed rispondono senza nessuna verifica, ma altre pagine del sito la mostrano ancora. Può tornare a bloccare.
- **Ferrarista.club** ha spostato il forum. Il vecchio indirizzo `forum/6-petites-annonces` non esiste più, e le nuove sezioni hanno un feed RSS.

### Come si leggono i forum

Un forum non offre dati in JSON, ma le sue pagine sono pubbliche e il testo dei post è dentro l'HTML. Il monitor lavora in due passi:

1. Legge i feed RSS, che elencano le discussioni con il titolo e l'inizio del primo post.
2. Apre la pagina HTML **solo** delle discussioni che contengono una tua parola, al massimo 6 pagine per giro e con una pausa tra l'una e l'altra.

| Dato | Prima (solo RSS) | Adesso (RSS + pagina) |
|---|---|---|
| Parola cercata | solo nel titolo | anche nel testo del primo post |
| Testo dell'annuncio | no | sì, le prime righe nel messaggio |
| Prezzo | no | sì, se chi vende lo scrive in modo chiaro |
| Data di apertura | solo Ferrarista | tutti e due |
| Vendo o cerco | no | "For Sale" o "Wanted" su FerrariChat |
| Foto | no | sì su Ferrarista, no su FerrariChat (serve essere iscritti) |
| Risposte nuove | no | sì, un messaggio per discussione, per esempio "2 risposte nuove" |

**Il prezzo è prudente.** Nel testo si trovano anche spese di spedizione, fatture e prezzi del nuovo. Se ci sono più cifre e nessuna è indicata come prezzo richiesto, leggi "n.d." e controlli nel testo. Resta una lettura automatica: può sbagliare.

**Le risposte nuove.** FerrariChat le segnala nel feed, quindi arrivano entro un giro. Ferrarista no, quindi il monitor ripassa ogni 3 ore sulle discussioni che ti interessano. Vengono seguite solo le discussioni ancora presenti nei feed (50 per sezione su FerrariChat, 25 su Ferrarista).

**Sono fonti lente, e solo di auto.** Il 16 dicembre 2026 FerrariChat ha avuto 9 discussioni con movimento in 24 ore, Ferrarista 4 in una settimana. Per questo, dopo uno spegnimento, i forum recuperano fino a 3 giorni (`FORUM_CATCHUP_HOURS`) e non 2 ore come gli altri siti. Serve anche una parola adatta: con "Pokemon" non troveranno mai niente, con "ferrari" quasi tutto.

**Ferrarista: parola nel titolo e parole perenni.** Una discussione passa solo se contiene una tua parola e almeno una **parola perenne** ("pièces", "parts", "vends", "prix"...), nel titolo o nel primo post. La lista e le fonti in cui vale si cambiano dalla mini app, vedi il README. In più, nelle aree 27 (ricambi e accessori) e 11 (libri, modellini e gadget):

- la tua parola deve essere nel titolo, non solo nel testo;
- chi cerca invece di vendere ("cherche", "recherche") viene scartato (`FORUM_WANTED_WORDS`).

Queste due regole valgono per le sezioni con `"title_only": True` in `RSS_SITES`. L'area 25 (auto) non le ha. Il limite: chi vende senza scrivere nessuna parola perenne viene scartato.

**FerrariChat Ads** è la vetrina delle auto, separata dal forum. La sua ricerca (`?search=`) non filtra niente, quindi il monitor legge l'elenco intero, che sta in una sola pagina. Siccome la data non c'è e le auto sono poche, ricevi un avviso la prima volta anche per quelle già online. Poi solo per le nuove e per i ribassi.

**"F355" e "355"** sui siti Ferrari valgono uguale: "f355" trova anche "1999 Ferrari 355 Spider".

**Le pagine riservate ai soci** vengono saltate, senza fermare la fonte. Se invece compare una verifica di Cloudflare, la fonte si ferma per un'ora come tutte le altre.

Si regola tutto in `config.py`: `FORUM_MATCH_TEXT`, `FORUM_NOTIFY_REPLIES`, `FORUM_MAX_PAGES_PER_CYCLE`, `FORUM_RECHECK_SECONDS`. Il codice è in `sources/forum.py` e `sources/ferrarichat_ads.py`.

**Perché nei forum vedi un'etichetta nel titolo.** Su un forum Ferrari quasi nessuno scrive "Ferrari": il titolo è "F40 wheels". La tua parola "ferrari f40" non lo troverebbe. Per questo il monitor aggiunge il nome della sezione, per esempio "F40 wheels [Ferrari ricambi e collezione]".

**Come si riconosce una novità senza la data.** Vale per Vinted e FerrariChat. La prima lettura serve solo a imparare cosa c'è già. Da lì in poi è nuovo solo ciò che compare in cima (Vinted) o ha un numero più alto di tutti i precedenti (FerrariChat). Il limite: gli annunci usciti mentre il bot è spento non arrivano.

## 3. eBay "tutto il mondo" e la quota

La Browse API accetta **solo 16 mercati**, e li avevamo già tutti. Ho provato Giappone, Malesia, Filippine, Taiwan e India: eBay risponde "marketplace is not supported" ed elenca gli stessi 16.

Per coprire gli altri paesi ho aggiunto una voce, "eBay resto del mondo". Cerca su eBay USA senza filtro sul paese, e tiene solo gli oggetti che si trovano in paesi non coperti dagli altri mercati.

**Quanto costa.** eBay permette 5000 chiamate al giorno. Ne usiamo al massimo 4500, per sicurezza: 80% ai mercati veloci e 20% a quelli lenti. La nuova voce sta nel gruppo lento, che passa da 7 a 8 mercati.

| Parole da cercare | Mercati veloci | Mercati lenti, prima | Mercati lenti, ora |
|---|---|---|---|
| da 1 a 5 | ogni 3 min 36 s | ogni 11 min 12 s | ogni 12 min 48 s |
| da 6 a 10 | ogni 7 min 12 s | ogni 22 min 24 s | ogni 25 min 36 s |

Sono i tempi minimi. Se il timer generale è più lento, vale il timer: oggi è impostato a 10 minuti. Se le parole sono lunghe, il cambio di riga può arrivare prima di 5, perché una ricerca eBay può contenere al massimo 100 caratteri.

## 4. Fonti non implementate, e perché

| Fonte | Cosa ho provato | Risposta | Perché ci fermiamo |
|---|---|---|---|
| OLX.pl | JSON `/api/v1/offers/`, pagina HTML, RSS | 403 sul JSON. 202 con una pagina senza annunci su HTML, 202 vuoto su RSS | Il sito rifiuta i programmi. Il modulo esiste già, ma resta spento (`OLX_ENABLED = False`) |
| Wallapop | JSON `api.wallapop.com/api/v3/search`, pagina HTML, RSS | 403 sul JSON. La pagina si apre ma non contiene annunci. L'RSS non esiste | I dati passano solo dall'API, che ci rifiuta. Per entrare dovremmo fingerci la loro app |
| Leboncoin.fr | pagina HTML, RSS | 403 con CAPTCHA di DataDome | È una verifica per persone: non la aggiriamo |
| Milanuncios | pagina HTML, RSS | 405, "Pardon Our Interruption" | È una pagina anti-bot: non la aggiriamo |
| Gumtree Australia | pagina HTML, RSS | 403, "Browser Challenge" | Come sopra. Gumtree UK invece funziona |

Ho provato anche Gumtree Sudafrica: risponde con una verifica di Cloudflare.

**Cosa potrebbe sbloccarle in modo pulito:** un permesso scritto del sito, oppure gli avvisi via email. Molti di questi siti permettono di salvare una ricerca e ricevere le novità per posta.

## 5. La prova completa

Questa prova è precedente alla lettura delle pagine dei forum, provata a parte più sotto.

Ho fatto girare il monitor vero, con un database di prova e senza mandare niente su Telegram. Due giri a circa 90 secondi di distanza, parola "ferrari f40".

| Fonte | Annunci letti | Con "ferrari f40" nel titolo | Nuovi al primo giro | Nuovi al secondo giro |
|---|---|---|---|---|
| eBay resto del mondo | 17 | 14 | 7 | 0 |
| Subito | 10 | 10 | 0 | 0 |
| Marktplaats | 30 | 21 | 0 | 0 |
| 2dehands | 30 | 25 | 0 | 0 |
| Kleinanzeigen | 26 | 26 | 3 | 0 |
| Gumtree UK | 25 | 25 | 1 | 0 |
| Willhaben | 30 | 19 | 1 | 0 |
| Ricardo | 60 | 51 | 0 | 0 |
| Catawiki | 56 | 45 | 0 | 0 |
| Vinted | 96 | 65 | 0 | 0 |
| Bazoš | 49 | 27 | 1 | 0 |
| Aukro | 29 | 29 | 0 | 0 |
| Sbazar | 38 | 29 | 0 | 0 |
| FerrariChat | 250 | 4 | 0 | 0 |
| Ferrarista.club | 50 | 1 | 0 | 0 |

Nessun errore e nessun blocco. Al primo giro arrivano gli annunci delle ultime 2 ore, come previsto. Al secondo giro zero: vuol dire che non ci sono falsi "nuovi".

I 16 mercati eBay li ho provati a parte, con una chiamata ciascuno: rispondono tutti.

**I due forum con la lettura delle pagine.** Prova a parte con il monitor vero e le parole "360 modena", "348" e "f355". Con la finestra normale di 2 ore non c'era niente di nuovo, quindi solo per la prova l'ho allargata a 3 giorni. Al primo giro: 3 annunci e 3 avvisi di risposte nuove, tra cui "venditore: Price dropped: $100,000". Al secondo giro zero, quindi nessun doppione. Nessun errore.

**Cosa questa prova non dice.** Due giri non dimostrano che un sito ci sopporti per settimane. Vinted e FerrariChat usano protezioni severe e sono i primi da tenere d'occhio. In più non ho mandato notifiche vere, quindi le foto delle nuove fonti su Telegram sono da vedere dal vivo.

## 6. Accendere e spegnere una fonte

- **Al volo:** dalla dashboard o dal menu Fonti su Telegram. Non serve riavviare.
- **Del tutto:** in `config.py`, per esempio `VINTED_ENABLED = False`. Per i forum, `"enabled": False` dentro `RSS_SITES`. Serve riavviare il bot.
- **Se un sito blocca:** alla prima risposta 403 o 429 il monitor si ferma su quella fonte per un'ora e ti avvisa su Telegram. Le altre continuano.

Per provare una fonte a mano, senza bot e senza Telegram:

```
.venv/bin/python check_fonti.py "ferrari f40" vinted
```
