"""Controlla da fuori che la mini app sia raggiungibile e chiusa a chi non è autorizzato.

Uso, con il bot acceso:  .venv/bin/python scripts/check_miniapp.py
Non usa e non stampa il token del bot.
"""
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))  # il codice del bot sta in src/

import config
from miniapp import public_host

FORGED = f"auth_date={int(time.time())}&user=%7B%22id%22%3A{config.TELEGRAM_CHAT_ID}%7D&hash={'0' * 64}"


def check(client) -> list:
    """(va bene, cosa è stato controllato) per ogni prova."""
    page = client.get("/")
    data = client.get("/api/status")
    forged = client.post("/api/login", json={"init_data": FORGED})
    other = client.post("/api/pause", json={"paused": True})
    return [
        (page.status_code == 200 and 'id="lock"' in page.text, "la pagina si apre da internet"),
        (data.status_code == 401, "i dati sono chiusi a chi non è entrato da Telegram"),
        (forged.status_code == 403, "una firma falsa con il tuo id viene rifiutata"),
        (other.status_code == 401, "i comandi sono chiusi a chi non è entrato da Telegram"),
        ("frame-ancestors" in page.headers.get("content-security-policy", ""), "le protezioni della pagina sono attive"),
    ]


def bot_is_listening() -> bool:
    """La mini app la serve il bot: se è spento, Funnel non ha niente da mostrare."""
    try:
        socket.create_connection(("127.0.0.1", config.MINIAPP_PORT), timeout=3).close()
        return True
    except OSError:
        return False


def exposed_ports():
    """Porte locali pubblicate da Tailscale, None se non si riesce a saperlo."""
    try:
        out = subprocess.run(["tailscale", "funnel", "status"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {int(p) for p in re.findall(r"(?:127\.0\.0\.1|localhost):(\d+)", out.stdout)} if out.returncode == 0 else None


def main():
    if not public_host(config.MINIAPP_URL):
        sys.exit("MINIAPP_URL nel file .env è vuoto o non valido. Esempio: https://annunci.nome-rete.ts.net")
    print("Indirizzo:", config.MINIAPP_URL)
    if not bot_is_listening():
        sys.exit(f"La mini app non è accesa su questo computer (porta {config.MINIAPP_PORT}). "
                 "Avvia il bot con '.venv/bin/python main.py', lascialo aperto e rilancia questo controllo "
                 "da un'altra finestra del Terminale. Se il bot è già acceso, riavvialo: legge il file .env solo all'avvio.")
    try:
        with httpx.Client(base_url=config.MINIAPP_URL, timeout=20, headers={"User-Agent": "annunci-monitor/2.0"}) as client:
            results = check(client)
    except httpx.HTTPError as exc:
        sys.exit(f"Non raggiungibile ({type(exc).__name__}). Il bot è acceso? Hai lanciato 'tailscale funnel'? "
                 "La prima volta l'indirizzo può metterci fino a 10 minuti ad attivarsi.")
    ports = exposed_ports()
    if ports is None:
        print("[non controllato] quali porte pubblica Tailscale")
    else:
        results.append((ports == {config.MINIAPP_PORT}, f"Tailscale pubblica solo la porta {config.MINIAPP_PORT}"))
    for ok, text in results:
        print("[ok]    " if ok else "[ERRORE]", text)
    if not all(ok for ok, _ in results):
        sys.exit("\nQualcosa non va: spegni Funnel con 'sudo tailscale funnel reset' finché non è chiaro.")
    print("\nTutto a posto.")


if __name__ == "__main__":
    main()
