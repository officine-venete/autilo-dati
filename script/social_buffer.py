"""Carica su Buffer i post approvati di Autilo che escono nei prossimi giorni.

I post approvati sono in social/coda/*.json, le immagini in social/immagini/.
Ogni giorno questo script manda a Buffer, per Facebook e per X, i post che
escono entro ORIZZONTE: Buffer li pubblica all'ora stabilita. Così in Buffer
restano pochi post alla volta (il piano gratuito ne tiene 10 per canale).

Quello che è già stato caricato è in social/caricati.json, per non caricarlo
due volte. A ogni giro controlla anche la chiave e i canali collegati e
scrive l'esito, senza segreti, in social/stato.json. Senza il segreto
BUFFER_TOKEN lo script non fa niente.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

RADICE = pathlib.Path(__file__).resolve().parent.parent
SOCIAL = RADICE / "social"
CARICATI = SOCIAL / "caricati.json"
STATO = SOCIAL / "stato.json"
API = "https://api.buffer.com"
IMMAGINI = "https://raw.githubusercontent.com/officine-venete/autilo-dati/main/social/immagini/"
ITALIA = ZoneInfo("Europe/Rome")
ORIZZONTE = dt.timedelta(days=6)
ANTICIPO_MINIMO = dt.timedelta(minutes=20)

# Rete di Autilo -> nomi del servizio nei canali di Buffer.
RETI = {"facebook": ("facebook",), "x": ("twitter", "x")}
TESTO = {"facebook": "testo_facebook", "x": "testo_x"}


def quando(post: dict) -> dt.datetime:
    """Data e ora del post (ora italiana) in UTC."""
    locale = dt.datetime.fromisoformat(f"{post['data']}T{post['ora']}").replace(tzinfo=ITALIA)
    return locale.astimezone(dt.timezone.utc)


def leggi_coda() -> list[dict]:
    post = []
    for f in sorted((SOCIAL / "coda").glob("*.json")):
        post += json.loads(f.read_text(encoding="utf-8"))["post"]
    return post


def leggi_caricati() -> dict:
    if CARICATI.exists():
        return json.loads(CARICATI.read_text(encoding="utf-8"))
    return {}


def da_caricare(coda: list[dict], caricati: dict, adesso: dt.datetime) -> list[tuple[dict, str]]:
    """Post e reti da mandare a Buffer adesso: escono presto e non sono già là."""
    fatti = []
    for post in sorted(coda, key=quando):
        t = quando(post)
        if not (adesso + ANTICIPO_MINIMO <= t <= adesso + ORIZZONTE):
            continue
        for rete in RETI:
            if rete not in caricati.get(post["id"], {}):
                fatti.append((post, rete))
    return fatti


def stringa(s: str) -> str:
    """Stringa GraphQL: le regole di escape sono quelle di JSON."""
    return json.dumps(s, ensure_ascii=False)


def graphql(token: str, query: str) -> dict:
    richiesta = urllib.request.Request(
        API,
        data=json.dumps({"query": query}).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}",
                 "User-Agent": "autilo-dati"},
    )
    try:
        with urllib.request.urlopen(richiesta, timeout=60) as r:
            risposta = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Buffer ha risposto {e.code}: {e.read().decode(errors='replace')[:500]}")
    if risposta.get("errors"):
        raise RuntimeError(f"Buffer: {risposta['errors']}")
    return risposta["data"]


def canali(token: str) -> dict[str, dict]:
    """Canali Buffer di Autilo per ogni rete: {"facebook": {"id", "nome"}, ...}."""
    org = graphql(token, "query { account { organizations { id name } } }")
    organizzazioni = org["account"]["organizations"]
    trovati: dict[str, dict] = {}
    for o in organizzazioni:
        dati = graphql(token, f"query {{ channels(input: {{ organizationId: {stringa(o['id'])} }}) "
                              "{ id name service } }")
        for c in dati["channels"]:
            for rete, servizi in RETI.items():
                if c["service"].lower() in servizi:
                    trovati.setdefault(rete, {"id": c["id"], "nome": c["name"]})
    return trovati


def scrivi_stato(stato: dict) -> None:
    """Esito dell'ultimo controllo della chiave e dei canali (senza segreti)."""
    STATO.parent.mkdir(parents=True, exist_ok=True)
    STATO.write_text(json.dumps(stato, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                     encoding="utf-8")


# Dati che alcune reti vogliono in più: per Facebook il tipo di post.
METADATI = {"facebook": "metadata: { facebook: { type: post } }", "x": ""}


def crea_post(token: str, canale: str, testo: str, ora: dt.datetime, immagine: str,
              rete: str = "x") -> str:
    due_at = ora.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    query = f"""mutation {{
  createPost(input: {{
    text: {stringa(testo)}
    channelId: {stringa(canale)}
    schedulingType: automatic
    mode: customScheduled
    dueAt: {stringa(due_at)}
    assets: [{{ image: {{ url: {stringa(immagine)} }} }}]
    {METADATI[rete]}
  }}) {{
    ... on PostActionSuccess {{ post {{ id dueAt }} }}
    ... on MutationError {{ message }}
  }}
}}"""
    risultato = graphql(token, query)["createPost"]
    if "post" not in risultato:
        raise RuntimeError(f"Buffer non ha creato il post: {risultato.get('message')}")
    return risultato["post"]["id"]


def main() -> int:
    token = os.environ.get("BUFFER_TOKEN", "").strip()
    adesso = dt.datetime.now(dt.timezone.utc)
    caricati = leggi_caricati()
    lavoro = da_caricare(leggi_coda(), caricati, adesso)
    if not token:
        scrivi_stato({"chiave": "manca"})
        if lavoro:
            print(f"::notice::{len(lavoro)} post da caricare, ma manca il segreto BUFFER_TOKEN.")
        else:
            print("Manca il segreto BUFFER_TOKEN; nessun post da caricare adesso.")
        return 0
    # Ogni volta si controllano chiave e canali, anche senza post da caricare.
    try:
        trovati = canali(token)
    except Exception as e:  # noqa: BLE001 - l'esito va scritto comunque
        errore = f"{type(e).__name__}: {e}".replace(token, "***")[:300]
        scrivi_stato({"chiave": "non funziona", "errore": errore})
        print(f"::error::{errore}")
        return 1
    stato = {"chiave": "funziona",
             "canali": {rete: c["nome"] for rete, c in sorted(trovati.items())},
             "mancano": [rete for rete in RETI if rete not in trovati]}
    scrivi_stato(stato)
    for rete in RETI:
        if rete not in trovati:
            print(f"::warning::In Buffer non c'è un canale {rete} collegato.")
    if not lavoro:
        print("Nessun post da caricare su Buffer adesso.")
        return 0
    errori = 0
    problemi: list[str] = []
    for post, rete in lavoro:
        if rete not in trovati:
            print(f"::error::{post['id']}: in Buffer non c'è un canale {rete} collegato.")
            problemi.append(f"{post['id']}: manca il canale {rete}")
            errori += 1
            continue
        try:
            buffer_id = crea_post(token, trovati[rete]["id"], post[TESTO[rete]], quando(post),
                                  IMMAGINI + post["immagine"], rete)
        except Exception as e:  # noqa: BLE001 - si prova con gli altri post
            messaggio = f"{post['id']} su {rete}: {type(e).__name__}: {e}".replace(token, "***")
            print(f"::error::{messaggio}")
            problemi.append(messaggio[:300])
            errori += 1
            continue
        caricati.setdefault(post["id"], {})[rete] = {
            "buffer": buffer_id,
            "caricato": adesso.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        print(f"{post['id']} {post['ora']} su {rete}: caricato ({post['titolo']})")
    stato["errori"] = problemi
    scrivi_stato(stato)
    CARICATI.parent.mkdir(parents=True, exist_ok=True)
    CARICATI.write_text(json.dumps(caricati, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                        encoding="utf-8")
    return 1 if errori else 0


if __name__ == "__main__":
    sys.exit(main())
