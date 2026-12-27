"""Aggiunge, sospende, riattiva o elimina una destinazione (usato dal modulo su GitHub)."""
import json
import os
import re
import sys
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / "config.json"


def intero(v, nome, minimo, massimo):
    try:
        n = int(str(v).strip())
    except ValueError:
        raise ValueError(f"{nome}: serve un numero intero")
    if not minimo <= n <= massimo:
        raise ValueError(f"{nome}: deve stare tra {minimo} e {massimo}")
    return n


def applica(cfg, dati):
    iata = dati.get("aeroporto", "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", iata):
        raise ValueError("Aeroporto: servono le 3 lettere del codice, per esempio VVI")
    if iata in cfg["partenze"]:
        raise ValueError("La destinazione coincide con una partenza")
    esistente = next((d for d in cfg["destinazioni"] if d["aeroporto"] == iata), None)
    azione = dati.get("azione", "")
    if azione != "aggiungi o modifica":
        if not esistente:
            raise ValueError(f"{iata} non è tra le destinazioni")
        if azione == "elimina":
            cfg["destinazioni"].remove(esistente)
        elif azione in ("sospendi", "riattiva"):
            esistente["attiva"] = azione == "riattiva"
        else:
            raise ValueError("Azione sconosciuta")
        return cfg
    nome = " ".join(dati.get("nome", "").split())[:60]
    if not nome:
        raise ValueError("Nome: è obbligatorio")
    gmin = intero(dati.get("giorni_min"), "Durata minima", 1, 60)
    gmax = intero(dati.get("giorni_max"), "Durata massima", gmin, 60)
    if gmax - gmin > 10:
        raise ValueError("Durata: al massimo 10 giorni tra minima e massima")
    s = [intero(dati.get(k), k, 20, 20000) for k in ("imperdibile", "molto_interessante", "interessante")]
    if not s[0] < s[1] < s[2]:
        raise ValueError("Soglie: devono crescere (imperdibile < molto interessante < interessante)")
    nuova = {"id": iata.lower(), "nome": nome, "aeroporto": iata, "giorni_min": gmin, "giorni_max": gmax,
             "tolleranza": intero(dati.get("tolleranza", 2), "Tolleranza", 0, 3),
             "soglie": dict(zip(("imperdibile", "molto_interessante", "interessante"), s)), "attiva": True}
    if esistente:
        esistente.update(nuova)
    else:
        cfg["destinazioni"].append(nuova)
    return cfg


if __name__ == "__main__":
    campi = ("azione", "nome", "aeroporto", "giorni_min", "giorni_max", "tolleranza", "imperdibile", "molto_interessante", "interessante")
    try:
        nuovo = applica(json.loads(CONFIG.read_text("utf-8")), {c: os.environ.get("IN_" + c.upper(), "") for c in campi})
    except ValueError as e:
        print(f"::error::{e}")
        sys.exit(1)
    CONFIG.write_text(json.dumps(nuovo, ensure_ascii=False, indent=2) + "\n", "utf-8")
    print("Destinazioni aggiornate:", ", ".join(d["nome"] for d in nuovo["destinazioni"]))
