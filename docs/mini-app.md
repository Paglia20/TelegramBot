# Dashboard dal telefono: mini app Telegram con Tailscale Funnel

Data: 16 dicembre 2026.

## 1. Come funziona

```
Telefono (Telegram)  ->  https://annunci.<rete>.ts.net  ->  Tailscale Funnel  ->  127.0.0.1:8766  ->  bot
```

- **Tailscale Funnel** pubblica un indirizzo https fisso che porta a una sola porta del computer dove gira il bot. È gratis e non si apre niente sul router.
- La **mini app** è una pagina del bot, aperta dentro Telegram. Ha gli stessi comandi del menu.
- Gli annunci salvati con la stella sono personali: ogni persona collegata vede solo i suoi.
- La pagina **Annunci** si filtra per parola, fonte (anche un solo mercato eBay) e prezzo in euro. Cerca in tutto lo storico, cioè 45 giorni. Le altre valute sono convertite con i cambi indicativi di `EURO_RATES` in `config.py`, da aggiornare a mano ogni tanto.
- La **dashboard del Mac** resta su http://127.0.0.1:8765 e non passa da Funnel.
- I pulsanti di `/menu` restano come scorta, anche quando la mini app non è raggiungibile.
- Ogni apertura fa il giro telefono, Tailscale, computer del bot e ritorno. Per questo la pagina è un blocco solo, compresso, e i dati arrivano insieme all'accesso. La velocità dipende soprattutto dalla connessione del computer: con l'hotspot del telefono può servire qualche secondo.

## 2. Sicurezza

L'indirizzo è pubblico: chiunque può provare ad aprirlo. Ecco cosa lo ferma.

| Protezione           | Cosa fa                                                                                                     |
| -------------------- | ----------------------------------------------------------------------------------------------------------- |
| Firma di Telegram    | Telegram firma chi sei con il token del bot. Il server ricalcola la firma: senza token non si può imitare. |
| Scadenza             | La firma vale 15 minuti dall'apertura, poi serve riaprire. Dopo l'ingresso la chiave vale 12 ore.           |
| Lista di persone     | Entrano solo il proprietario e gli invitati. Si ricontrolla a ogni richiesta: chi rimuovi è fuori subito.  |
| Tutto chiuso di base | Senza chiave si scarica solo la pagina, che non contiene dati tuoi. Parte solo il codice che riconosce.       |
| Porta separata       | La mini app ascolta su 127.0.0.1:8766. La dashboard del Mac rifiuta comunque l'indirizzo pubblico.          |
| Niente cookie        | La chiave vive solo nella pagina aperta, quindi un altro sito non può usarla al posto tuo.                 |
| Titoli degli annunci | Vengono mostrati come testo, mai come codice.                                                               |

**Cosa resta a carico tuo**

- **Il token del bot è la chiave di tutto.** Chi ha `TELEGRAM_TOKEN` può fingersi te. Non mandarlo a nessuno. Se pensi che sia uscito, usa `/revoke` in @BotFather e aggiorna `.env`.
- **Il tuo account Telegram.** Attiva la verifica in due passaggi: chi entra nel tuo account entra anche qui.
- **Gli invitati** hanno gli stessi comandi, tranne la gestione delle persone.

**Limiti onesti**

- Nessun sistema pubblico è sicuro al 100%. Qui il danno massimo è limitato ai comandi del bot: non si leggono né `.env` né altri file.
- Qualcuno può rallentare la mini app con molte richieste. C'è un tetto alle connessioni. Se succede, spegni Funnel (punto 6): bot e menu continuano.
- Il nome del computer e della rete Tailscale finiscono in un registro pubblico dei certificati. Per questo si usa un nome neutro, `annunci`, e non "MacBook di" seguito dal tuo nome.
- Funnel è ancora segnato come "beta" da Tailscale.

## 3. Attivarla sul Mac

Su Mac serve la versione da riga di comando (Homebrew). La documentazione di Tailscale indica che Funnel non è supportato nell'app dell'App Store.

1. Crea un account gratuito su https://login.tailscale.com
2. Installa e avvia Tailscale. Ti chiede la password del Mac.

   ```bash
   brew install tailscale
   ```

   ```bash
   sudo brew services start tailscale
   ```
3. Collega il Mac al tuo account. Il comando mostra un link da aprire nel browser. **Scrivi il nome `annunci` come qui sotto**, perché diventa pubblico.

   ```bash
   sudo tailscale up --hostname=annunci --accept-dns=false
   ```
4. Pubblica solo la porta della mini app. La prima volta mostra un link per approvare Funnel e i certificati https: aprilo e conferma.

   ```bash
   sudo tailscale funnel --bg 8766
   ```

   Alla fine stampa il tuo indirizzo, tipo `https://annunci.tail1234.ts.net`.
5. Scrivi l'indirizzo nel file `.env`, senza niente dopo `.ts.net`, e riavvia il bot:

   ```
   MINIAPP_URL=https://annunci.tail1234.ts.net
   ```
6. Lascia il bot acceso e, da un'altra finestra del Terminale, controlla da fuori. La prima volta l'indirizzo può metterci fino a 10 minuti.

   ```bash
   .venv/bin/python check_miniapp.py
   ```
7. In https://login.tailscale.com/admin/machines apri il menu della macchina `annunci` e scegli **Disable key expiry**. Altrimenti dopo circa 6 mesi il collegamento scade e la mini app smette di aprirsi.

Non pubblicare mai la porta 8765, quella della dashboard del computer.

## 4. Collegarla al bot

**Lo fa già il bot.** Quando parte con `MINIAPP_URL`, mette il pulsante **Dashboard** accanto al campo di testo, solo nella tua chat e in quelle degli invitati. La trovi anche in cima a `/menu` e con `/dashboard`.

## 5. Passare al Raspberry

Se riusi il nome `annunci`, l'indirizzo resta uguale e in Telegram non cambi niente.

1. Sul Mac ferma il bot, poi togli il Mac dalla rete:

   ```bash
   sudo tailscale funnel reset
   ```

   ```bash
   sudo tailscale logout
   ```
2. In https://login.tailscale.com/admin/machines rimuovi la macchina `annunci`, così il nome si libera.
3. Prepara il Raspberry con la sua guida e copia `.env` e `monitor.db`.
4. Sul Raspberry:

   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   ```

   ```bash
   sudo tailscale up --hostname=annunci --accept-dns=false
   ```

   ```bash
   sudo tailscale funnel --bg 8766
   ```
5. Controlla che l'indirizzo stampato sia quello in `MINIAPP_URL`, avvia il bot e lancia `check_miniapp.py`.
6. Ripeti **Disable key expiry** per la nuova macchina.

Con `--bg` Funnel riparte da solo dopo un riavvio. Con la mini app attiva lascia vuoto `DASHBOARD_PUBLIC_URL`: la dashboard del Raspberry si apre dal Mac con il tunnel SSH.

## 6. Spegnerla

- Subito, da internet: `sudo tailscale funnel reset`
- Scollegare tutti: `/revoca_dashboard` nel bot. Chi è ancora autorizzato può riaprirla.
- Del tutto: svuota `MINIAPP_URL` e riavvia. Il bot toglie anche il pulsante.

## 7. Se qualcosa non va

| Cosa vedi                       | Cosa controllare                                                          |
| ------------------------------- | ------------------------------------------------------------------------- |
| La pagina non si apre           | Computer acceso e sveglio, bot avviato, `tailscale funnel status`       |
| "Accesso rifiutato"             | Chiudi e riapri. Se continua, controlla che l'ora del computer sia giusta |
| "Accesso scaduto"               | Normale dopo 12 ore o dopo un riavvio del bot: chiudi e riapri            |
| "Apri la dashboard da Telegram" | Hai aperto l'indirizzo dal browser: funziona solo dentro il bot           |
| Manca il pulsante Dashboard     | Cerca "Mini app" nel log, poi chiudi e riapri la chat                     |
