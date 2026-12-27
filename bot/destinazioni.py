"""Applica le richieste inviate dalla pagina (Issue aperte dal proprietario) a config.json."""
import json
import os
import re
import sys
import unicodedata
from datetime import date
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent
AZIONI = ("salva", "sospendi", "riattiva", "elimina")
MAX_DESTINAZIONI = 12


def intero(v, nome, minimo, massimo):
    if isinstance(v, bool) or not isinstance(v, int) or not minimo <= v <= massimo:
        raise ValueError(f"{nome}: serve un numero tra {minimo} e {massimo}")
    return v


def scelta(v, nome, ammessi):
    if v not in ammessi:
        raise ValueError(f"{nome}: valore non valido")
    return v


def trova_luogo(luoghi, tipo, codice):
    """Codice da cercare e aeroporti accettati, presi solo dall'elenco interno."""
    tabella = {"paese": luoghi["paesi"], "citta": luoghi["citta"], "aeroporto": luoghi["aeroporti"]}.get(tipo, {})
    if not isinstance(codice, str) or codice not in tabella:
        raise ValueError("Destinazione non trovata nell'elenco")
    if tipo == "paese":
        return tabella[codice][1], sorted(k for k, a in luoghi["aeroporti"].items() if a[1] == codice)
    if tipo == "citta":
        return tabella[codice][2], tabella[codice][3]
    return codice, [codice]


def leggi_periodo(p):
    if not p:
        return None
    try:
        dal, al = date.fromisoformat(p["dal"]), date.fromisoformat(p["al"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("Periodo: date non valide")
    if al < dal:
        raise ValueError("Periodo: la data finale viene prima di quella iniziale")
    if (al - dal).days > 366:
        raise ValueError("Periodo: al massimo un anno")
    return {"dal": dal.isoformat(), "al": al.isoformat()}


def nuovo_id(nome, usati):
    base = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode().lower()).strip("-")[:24] or "meta"
    n, idd = 2, base
    while idd in usati:
        idd, n = f"{base}-{n}", n + 1
    return idd


def applica(cfg, luoghi, r):
    """Modifica cfg e restituisce (id da cercare subito o None, messaggio)."""
    if not isinstance(r, dict):
        raise ValueError("Richiesta illeggibile")
    azione = scelta(r.get("azione"), "Azione", AZIONI)
    esistente = next((d for d in cfg["destinazioni"] if d["id"] == r.get("id")), None)
    if r.get("id") and not esistente:
        raise ValueError("Questa destinazione non esiste più")
    if azione != "salva":
        if not esistente:
            raise ValueError("Destinazione mancante")
        if azione == "elimina":
            cfg["destinazioni"].remove(esistente)
            return None, f"{esistente['nome']} eliminata"
        esistente["attiva"] = azione == "riattiva"
        return (esistente["id"], f"{esistente['nome']} riattivata") if esistente["attiva"] else (None, f"{esistente['nome']} sospesa")

    nome = " ".join(str(r.get("nome") or "").split())[:60]
    if not nome or re.search(r"[<>`|]", nome):
        raise ValueError("Nome: manca o contiene caratteri non ammessi")
    cerca, aeroporti = trova_luogo(luoghi, r.get("tipo"), r.get("codice"))
    if set(aeroporti) & set(cfg["partenze"]):
        raise ValueError("La destinazione coincide con la partenza")
    gmin = intero(r.get("giorni_min"), "Notti minime", 1, 60)
    gmax = intero(r.get("giorni_max"), "Notti massime", gmin, 60)
    if gmax - gmin > 10:
        raise ValueError("Durata: al massimo 10 notti tra minima e massima")
    giorni = r.get("giorni_partenza") or []
    if not isinstance(giorni, list) or any(isinstance(g, bool) or g not in range(7) for g in giorni):
        raise ValueError("Giorni di partenza non validi")
    s = r.get("soglie") if isinstance(r.get("soglie"), dict) else {}
    chiavi = ("imperdibile", "molto_interessante", "interessante")
    valori = [intero(s.get(k), "Soglie", 5, 20000) for k in chiavi]
    if not valori[0] < valori[1] < valori[2]:
        raise ValueError("Soglie: devono crescere, da imperdibile a interessante")
    dati = {"nome": nome, "tipo": r["tipo"], "codice": r["codice"], "cerca": cerca, "aeroporti": aeroporti,
            "giorni_min": gmin, "giorni_max": gmax, "tolleranza": intero(r.get("tolleranza"), "Tolleranza", 0, 3),
            "periodo": leggi_periodo(r.get("periodo")), "giorni_partenza": sorted(set(giorni)) if len(set(giorni)) < 7 else [],
            "max_scali": intero(r.get("max_scali"), "Scali", 0, 2), "bagaglio": scelta(r.get("bagaglio"), "Bagaglio", ("trolley", "zaino")),
            "via_madrid": r.get("via_madrid") is True, "soglie": dict(zip(chiavi, valori)), "attiva": True}
    if esistente and esistente.get("cerca", esistente.get("aeroporto")) == cerca:
        esistente.clear()
        esistente.update({"id": r["id"], **dati})
        return esistente["id"], f"{nome} aggiornata"
    if not esistente and len(cfg["destinazioni"]) >= MAX_DESTINAZIONI:
        raise ValueError(f"Al massimo {MAX_DESTINAZIONI} destinazioni")
    # Meta diversa: nuovo id, così offerte e storico della precedente non si mescolano.
    nuova = {"id": nuovo_id(nome, {d["id"] for d in cfg["destinazioni"]}), **dati}
    if esistente:
        cfg["destinazioni"][cfg["destinazioni"].index(esistente)] = nuova
        return nuova["id"], f"{nome} aggiornata"
    cfg["destinazioni"].append(nuova)
    return nuova["id"], f"{nome} aggiunta"


def estrai(testo):
    m = re.search(r"```json\s*(\{.*?\})\s*```", testo or "", re.S)
    if not m or len(m.group(1)) > 5000:
        raise ValueError("Richiesta illeggibile")
    try:
        return json.loads(m.group(1))
    except ValueError:
        raise ValueError("Richiesta illeggibile")


def codice(r):
    req = r.get("richiesta") if isinstance(r, dict) else None
    return req if isinstance(req, str) and re.fullmatch(r"[a-z0-9]{6,20}", req) else None


def elabora(cfg, luoghi, issue):
    """Applica le richieste in ordine; una sbagliata non blocca le altre."""
    esiti, cercare = [], []
    for i in sorted(issue, key=lambda x: x["number"]):
        r = {}
        try:
            r = estrai(i.get("body"))
            if r.get("azione") == "controlla":
                # Controllo manuale: nessuna modifica, solo quale destinazione rifare ("" = tutte).
                idd = r.get("id") or ""
                if idd and idd not in {d["id"] for d in cfg["destinazioni"] if d["attiva"]}:
                    raise ValueError("Questa destinazione non esiste o è sospesa")
                esiti.append({"ok": True, "messaggio": "Controllo avviato", "ricontrolla": idd, "richiesta": codice(r)})
                continue
            copia = json.loads(json.dumps(cfg))
            idd, messaggio = applica(copia, luoghi, r)
            cfg.clear()
            cfg.update(copia)
            if idd:
                cercare.append(idd)
            esiti.append({"ok": True, "messaggio": messaggio})
        except ValueError as e:
            esiti.append({"ok": False, "messaggio": str(e)})
        esiti[-1]["richiesta"] = codice(r)
    presenti = {d["id"] for d in cfg["destinazioni"] if d["attiva"]}
    return esiti, [x for x in dict.fromkeys(cercare) if x in presenti]


def main():
    f_cfg, f_ric = RADICE / "config.json", RADICE / "dati/richieste.json"
    cfg = json.loads(f_cfg.read_text("utf-8"))
    luoghi = json.loads((RADICE / "sito/luoghi.json").read_text("utf-8"))
    esiti, cercare = elabora(cfg, luoghi, json.loads(Path(sys.argv[1]).read_text("utf-8")))
    f_cfg.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", "utf-8")
    vecchie = json.loads(f_ric.read_text("utf-8")) if f_ric.exists() else []
    f_ric.parent.mkdir(exist_ok=True)
    f_ric.write_text(json.dumps((vecchie + esiti)[-10:], ensure_ascii=False), "utf-8")
    for e in esiti:
        print(e)
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a", encoding="utf-8") as f:
        f.write(f"cercare={','.join(cercare)}\n")
        rifare = [e["ricontrolla"] for e in esiti if "ricontrolla" in e]
        if rifare:
            f.write(f"ricontrolla={'tutte' if '' in rifare else ','.join(dict.fromkeys(rifare))}\n")


if __name__ == "__main__":
    main()
