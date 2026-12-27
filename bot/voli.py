"""Bot voli: cerca, verifica e classifica le offerte. Solo libreria standard.

Regola di fondo: il calendario serve solo a TROVARE date promettenti.
Un prezzo diventa un'offerta soltanto dopo la verifica in tre passaggi
(andata, ritorno, venditore). Se un passaggio fallisce, non si pubblica nulla.
"""
import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

RADICE = Path(__file__).resolve().parent.parent
ROMA = ZoneInfo("Europe/Rome")
COSTO_VERIFICA = 3            # ricerche: andata, ritorno, venditori
VALIDITA_SCANSIONE = 6        # giorni: oltre, i prezzi del calendario si ignorano
VALIDITA_OFFERTA_ORE = 48     # oltre, un'offerta sparisce dalla pagina
LIVELLI = ("imperdibile", "molto_interessante", "interessante")


class ErroreApi(Exception):
    pass


class NonVerificabile(Exception):
    """La tariffa del calendario non è stata confermata."""


# ---------------------------------------------------------------- accesso API
class SerpApi:
    BASE = "https://serpapi.com/"

    def __init__(self, chiave):
        self.chiave = chiave
        self.usate = 0

    def _get(self, percorso, parametri):
        url = self.BASE + percorso + "?" + urllib.parse.urlencode({**parametri, "api_key": self.chiave})
        motivo = "errore sconosciuto"
        for tentativo in range(3):
            if tentativo:
                time.sleep(5 * tentativo)
            try:
                with urllib.request.urlopen(url, timeout=120) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                try:
                    motivo = str(json.load(e).get("error", e.code))
                except Exception:
                    motivo = f"HTTP {e.code}"
                if e.code in (400, 401, 403):
                    break
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
                motivo = type(e).__name__
        raise ErroreApi(motivo.replace(self.chiave, "***"))

    def conto(self):
        return self._get("account.json", {})

    def cerca(self, **parametri):
        self.usate += 1
        dati = self._get("search.json", {"gl": "it", "hl": "en", "currency": "EUR", "adults": 1, **parametri})
        errore = dati.get("error")
        if errore:
            if "any results" in errore:      # "Google hasn't returned any results"
                return {}
            raise ErroreApi(str(errore).replace(self.chiave, "***"))
        if dati.get("search_metadata", {}).get("status") not in (None, "Success"):
            raise ErroreApi("ricerca non completata")
        valuta = dati.get("search_parameters", {}).get("currency")
        if valuta not in (None, "EUR"):
            raise ErroreApi(f"valuta inattesa: {valuta}")
        return dati


# ------------------------------------------------------------------ utilità
def prezzo_valido(p):
    return isinstance(p, (int, float)) and not isinstance(p, bool) and 20 <= p <= 20000


def livello(prezzo, soglie):
    if prezzo <= soglie["imperdibile"]:
        return "imperdibile"
    if prezzo < soglie["molto_interessante"]:
        return "molto_interessante"
    if prezzo < soglie["interessante"]:
        return "interessante"
    return None


def quando(testo):
    return datetime.strptime(testo, "%Y-%m-%d %H:%M")


def durate(d):
    """(giorni, principale?) — prima 10-14, poi la tolleranza 8-9 e 15-16."""
    principali = list(range(d["giorni_min"], d["giorni_max"] + 1))
    extra = [g for i in range(1, d["tolleranza"] + 1) for g in (d["giorni_min"] - i, d["giorni_max"] + i) if g > 0]
    return [(g, True) for g in principali] + [(g, False) for g in extra]


# --------------------------------------------------------------- scansione
def compiti(cfg):
    lista = []
    for d in cfg["destinazioni"]:
        if not d.get("attiva", True):
            continue
        for g, principale in durate(d):
            lista.append({"chiave": f"{d['id']}|{cfg['partenza_calendario']}|{g}", "dest": d, "da": cfg["partenza_calendario"],
                          "giorni": g, "peso": 2 if principale else 1, "separato": False})
        for scalo in cfg["scali_separati"]:
            if scalo == d["aeroporto"]:
                continue
            for g, principale in durate(d):
                if principale:
                    lista.append({"chiave": f"{d['id']}|{scalo}|{g}", "dest": d, "da": scalo,
                                  "giorni": g, "peso": 1, "separato": True})
    return lista


def ordina_compiti(lista, scansioni, oggi):
    def urgenza(c):
        s = scansioni.get(c["chiave"])
        eta = (oggi - date.fromisoformat(s["giorno"])).days if s else 100
        return -(eta * c["peso"])
    return sorted(lista, key=urgenza)


def leggi_calendario(dati, giorni, inizio, fine):
    """Tiene solo le righe coerenti con quanto richiesto."""
    righe = []
    for r in dati.get("prices") or []:
        try:
            a, b = date.fromisoformat(r["outbound_date"]), date.fromisoformat(r["return_date"])
        except (KeyError, TypeError, ValueError):
            continue
        if prezzo_valido(r.get("price")) and inizio <= a <= fine and (b - a).days == giorni:
            righe.append([a.isoformat(), b.isoformat(), r["price"]])
    return sorted(righe, key=lambda x: x[2])


def scansiona(api, cfg, compito, oggi):
    inizio = oggi + timedelta(days=cfg["anticipo_minimo_giorni"])
    fine = inizio + timedelta(days=min(cfg["orizzonte_giorni"], 200) - 1)
    dati = api.cerca(engine="google_flights_calendar", type=1, departure_id=compito["da"],
                     arrival_id=compito["dest"]["aeroporto"], round_trip_days=compito["giorni"],
                     date_range_start=inizio.isoformat(), date_range_end=fine.isoformat(),
                     stops=cfg["max_scali"] + 1)
    righe = leggi_calendario(dati, compito["giorni"], inizio, fine)
    if dati.get("prices") and not righe:
        raise ErroreApi("calendario in un formato inatteso")
    return {"giorno": oggi.isoformat(), "dest": compito["dest"]["id"], "da": compito["da"], "giorni": compito["giorni"],
            "separato": compito["separato"], "mediana": round(statistics.median(r[2] for r in righe)) if righe else None,
            "migliori": righe[:12]}


# ---------------------------------------------------------------- verifica
def scegli(itinerari, da, verso, giorno, extra=None):
    buoni = []
    for it in itinerari:
        try:
            voli = it["flights"]
            parte, arriva = voli[0]["departure_airport"], voli[-1]["arrival_airport"]
            ok = (prezzo_valido(it.get("price")) and parte["id"] in da and arriva["id"] in verso
                  and quando(parte["time"]).date() == giorno and quando(arriva["time"]))
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        if ok and (extra is None or extra(it)):
            buoni.append(it)
    if not buoni:
        raise NonVerificabile("nessun volo corrispondente")
    return min(buoni, key=lambda i: i["price"])


def tratta(it):
    v = it["flights"]
    return {"parte": v[0]["departure_airport"]["time"], "da": v[0]["departure_airport"]["id"],
            "arriva": v[-1]["arrival_airport"]["time"], "a": v[-1]["arrival_airport"]["id"],
            "scali": [x["arrival_airport"]["id"] for x in v[:-1]], "minuti": it.get("total_duration"),
            "soste": [{"id": s.get("id"), "minuti": s.get("duration"), "notte": bool(s.get("overnight"))} for s in it.get("layovers") or []],
            "compagnie": sorted({x.get("airline", "?") for x in v}),
            "voli": [x.get("flight_number", "") for x in v]}


def costo_stiva(righe, volte):
    """Costo del primo bagaglio da stiva; None se non dichiarato. Prende il valore più alto."""
    for r in righe or []:
        t = str(r).lower()
        if "checked" not in t:
            continue
        if re.search(r"\bfree\b|included", t):
            return 0
        if ":" in t and re.search(r"\b1st\b|\bfirst\b|\b1 checked\b", t):
            numeri = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", t.split(":", 1)[1])]
            if numeri:
                return round(max(numeri) * volte)
    return None


def mano_inclusa(righe):
    return any("free" in str(r).lower() and "carry-on" in str(r).lower() for r in righe or [])


def leggi_venditori(dati, affidabili):
    """Restituisce [(prezzo, stiva, venditore, trolley incluso)] solo per compagnie e agenzie in elenco."""
    noti = {a.lower() for a in affidabili}
    dichiarato = dati.get("baggage_prices")
    dichiarato = dichiarato if isinstance(dichiarato, dict) else {"together": dichiarato or []}
    esito = []
    for o in dati.get("booking_options") or []:
        insieme = o.get("together")
        parti = [insieme] if insieme else [o.get("departing"), o.get("returning")]
        # Con biglietti separati servono entrambe le tratte: mai mostrare metà prezzo.
        if not all(isinstance(p, dict) and prezzo_valido(p.get("price")) for p in parti):
            continue
        if not all(p.get("airline") is True or str(p.get("book_with", "")).lower() in noti for p in parti):
            continue
        prezzo = sum(p["price"] for p in parti)
        # Le regole bagagli generali sono della compagnia: per un'agenzia vale solo ciò che dichiara lei.
        generale = dichiarato if all(p.get("airline") is True for p in parti) else {}
        if insieme:
            # Non è dichiarato se la tariffa vale a tratta: si conta due volte, per eccesso.
            stiva = costo_stiva(insieme.get("baggage_prices"), 2)
            if stiva is None and generale.get("together"):
                stiva = costo_stiva(generale["together"], 2)
            if stiva is None and generale.get("departing"):
                x, y = costo_stiva(generale["departing"], 1), costo_stiva(generale.get("returning"), 1)
                stiva = None if None in (x, y) else x + y
        else:
            pezzi = []
            for p, nome in zip(parti, ("departing", "returning")):
                c = costo_stiva(p.get("baggage_prices"), 1)
                pezzi.append(c if c is not None else costo_stiva(generale.get(nome), 1))
            stiva = None if None in pezzi else sum(pezzi)
        nomi = " + ".join(dict.fromkeys(str(p.get("book_with", "?")) for p in parti))
        mano = all(mano_inclusa(p.get("baggage_prices") or generale.get("together") or generale.get(nome))
                   for p, nome in zip(parti, ("departing", "returning")))
        if insieme and not mano and not insieme.get("baggage_prices") and generale.get("departing"):
            mano = mano_inclusa(generale["departing"]) and mano_inclusa(generale.get("returning"))
        esito.append((prezzo, stiva, nomi, mano))
    return esito


def verifica(api, cfg, da, verso, andata, ritorno, extra=None, filtro_andata=None, filtro_ritorno=None):
    base = {"engine": "google_flights", "type": 1, "departure_id": ",".join(da), "arrival_id": ",".join(verso),
            "outbound_date": andata.isoformat(), "return_date": ritorno.isoformat(), "sort_by": 2,
            "stops": cfg["max_scali"] + 1, "bags": 1, "deep_search": "true", "no_cache": "true", **(extra or {})}
    d1 = api.cerca(**base)
    a = scegli((d1.get("best_flights") or []) + (d1.get("other_flights") or []), da, verso, andata, filtro_andata)
    if not a.get("departure_token"):
        raise NonVerificabile("ritorno non disponibile")
    d2 = api.cerca(**base, departure_token=a["departure_token"])
    r = scegli((d2.get("best_flights") or []) + (d2.get("other_flights") or []), verso, da, ritorno, filtro_ritorno)
    if not r.get("booking_token"):
        raise NonVerificabile("nessun venditore")
    d3 = api.cerca(**base, booking_token=r["booking_token"])
    venditori = leggi_venditori(d3, cfg["venditori_affidabili"])
    # Un totale molto sotto quello dell'itinerario indica una tratta mancante o un errore.
    # (Se il trolley non è incluso, il prezzo dell'itinerario può contenere anche quello.)
    venditori = [v for v in venditori if v[0] >= r["price"] * 0.7 or (not v[3] and r["price"] - v[0] <= 160)]
    if not venditori:
        raise NonVerificabile("nessun venditore affidabile")
    prezzo, _, nome, completo = min(venditori, key=lambda v: (not v[3], v[0]))
    if not completo and r["price"] - prezzo > 5:
        prezzo, completo = r["price"], True      # Google ha già sommato il costo del trolley
    con_stiva = min((max(v[0], prezzo) + v[1] for v in venditori if v[1] is not None), default=None) if completo else None
    link = d3.get("search_metadata", {}).get("google_flights_url", "")
    return {"prezzo": round(prezzo), "con_stiva": round(con_stiva) if con_stiva is not None else None,
            "venditore": nome, "completo": completo, "andata": tratta(a), "ritorno": tratta(r),
            "link": link if link.startswith("https://www.google.com/") else "https://www.google.com/travel/flights"}


def verifica_diretta(api, cfg, c):
    o = verifica(api, cfg, cfg["partenze"], [c["verso"]], c["andata"], c["ritorno"])
    return {"totale": o["prezzo"], "totale_stiva": o["con_stiva"], "completo": o["completo"], "biglietti": [o]}


def verifica_separata(api, cfg, c):
    """Lungo raggio dallo scalo + volo Milano-scalo, con margine di sicurezza."""
    margine, attesa = timedelta(hours=cfg["ore_minime_scalo_separato"]), timedelta(hours=cfg["ore_massime_scalo_separato"])
    lungo = verifica(api, cfg, [c["da"]], [c["verso"]], c["andata"], c["ritorno"])
    if lungo["prezzo"] >= c["tetto"]:
        raise NonVerificabile("non conviene rispetto al biglietto unico")
    parte, torna = quando(lungo["andata"]["parte"]), quando(lungo["ritorno"]["arriva"])
    limite_arrivo, limite_ripartenza = parte - margine, torna + margine
    if limite_arrivo.date() != parte.date() or limite_arrivo.hour < 9 or limite_ripartenza.date() != torna.date() or limite_ripartenza.hour > 21:
        raise NonVerificabile("servirebbe una notte allo scalo")
    corto = verifica(
        api, cfg, cfg["partenze"], [c["da"]], parte.date(), torna.date(),
        extra={"stops": 1, "outbound_times": f"0,{limite_arrivo.hour}",
               "return_times": f"{limite_ripartenza.hour},{min(23, torna.hour + cfg['ore_massime_scalo_separato'])}"},
        filtro_andata=lambda i: parte - attesa <= quando(i["flights"][-1]["arrival_airport"]["time"]) <= limite_arrivo,
        filtro_ritorno=lambda i: limite_ripartenza <= quando(i["flights"][0]["departure_airport"]["time"]) <= torna + attesa)
    stive = (lungo["con_stiva"], corto["con_stiva"])
    return {"totale": lungo["prezzo"] + corto["prezzo"], "totale_stiva": None if None in stive else sum(stive),
            "completo": lungo["completo"] and corto["completo"],
            "attese": [round((parte - quando(corto["andata"]["arriva"])).total_seconds() / 60),
                       round((quando(corto["ritorno"]["parte"]) - torna).total_seconds() / 60)],
            "biglietti": [corto, lungo]}


# -------------------------------------------------------------- candidati
def chiave_candidato(c):
    return f"{c['dest']['id']}|{c['da']}|{c['andata']}|{c['ritorno']}"


def candidati(cfg, stato, adesso):
    """Date da verificare, dalla più promettente. Quelle già verificate di recente si saltano."""
    oggi = adesso.date()
    dest = {d["id"]: d for d in cfg["destinazioni"] if d.get("attiva", True)}
    migliori_diretti, lista = {}, []
    for s in stato["scansioni"].values():
        if s["dest"] not in dest or (oggi - date.fromisoformat(s["giorno"])).days > VALIDITA_SCANSIONE:
            continue
        for a, r, p in s["migliori"]:
            if date.fromisoformat(a) < oggi + timedelta(days=2):
                continue
            c = {"dest": dest[s["dest"]], "da": s["da"], "verso": dest[s["dest"]]["aeroporto"], "separato": s["separato"],
                 "andata": date.fromisoformat(a), "ritorno": date.fromisoformat(r), "stima": p, "mediana": s["mediana"]}
            lista.append(c)
            if not s["separato"]:
                migliori_diretti[s["dest"]] = min(p, migliori_diretti.get(s["dest"], 10**9))
    # Prima un biglietto unico da Milano aggiornato, poi le combinazioni con scalo separato.
    coperte = {o["dest"] for o in stato["offerte"].values() if not o["separato"] and o["completo"]
               and (adesso - datetime.fromisoformat(o["verificata"])).total_seconds() < 36 * 3600}
    utili = []
    for c in lista:
        prec = stato["verifiche"].get(chiave_candidato(c))
        if prec:
            ore = (adesso - datetime.fromisoformat(prec["quando"])).total_seconds() / 3600
            if ore < (20 if prec["ok"] else 72):
                continue
        massimo = c["dest"]["soglie"]["interessante"]
        if c["separato"]:
            # Lo scalo separato vale lo scomodo solo se fa risparmiare davvero.
            c["tetto"] = min(massimo, migliori_diretti.get(c["dest"]["id"], massimo)) - 60
            if c["stima"] >= c["tetto"]:
                continue
            c["ordine"] = (c["stima"] + 60) / massimo + (0 if c["dest"]["id"] in coperte else 10)
        else:
            c["ordine"] = c["stima"] / massimo
        d = c["dest"]
        if not d["giorni_min"] <= (c["ritorno"] - c["andata"]).days <= d["giorni_max"]:
            c["ordine"] += 0.03      # lo scarto sui giorni deve far risparmiare qualcosa
        utili.append(c)
    return sorted(utili, key=lambda c: (c["ordine"], c["andata"]))


# ---------------------------------------------------------------- programma
def carica(percorso, predefinito):
    return json.loads(percorso.read_text("utf-8")) if percorso.exists() else predefinito


def salva(percorso, dati):
    percorso.parent.mkdir(parents=True, exist_ok=True)
    tmp = percorso.with_suffix(".tmp")
    tmp.write_text(json.dumps(dati, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(percorso)


def stato_vuoto():
    return {"scansioni": {}, "verifiche": {}, "offerte": {}, "storico": {}, "avvisi": {}, "ultimo": None}


def budget_giornaliero(conto, cfg, oggi):
    rimaste = int(conto.get("total_searches_left") or 0)
    mese = int(conto.get("searches_per_month") or 250)
    tetto = cfg.get("ricerche_max_al_giorno") or max(1, mese // 31)
    rinnovo = conto.get("plan_renewal_date")
    if rinnovo:
        try:
            giorni = max(1, (date.fromisoformat(str(rinnovo)[:10]) - oggi).days)
            tetto = min(tetto, max(1, rimaste // giorni))
        except ValueError:
            pass
    return min(tetto, rimaste), rimaste


def esegui(api, cfg, stato, adesso):
    oggi = adesso.date()
    errori, fatte, riuscite = [], 0, 0
    budget, rimaste = budget_giornaliero(api.conto(), cfg, oggi)
    if budget < 1:
        raise ErroreApi("ricerche mensili esaurite")

    # Riserva per le verifiche: 6 se in cima c'è un viaggio con scalo separato, altrimenti 3.
    prima = candidati(cfg, stato, adesso)
    riserva = COSTO_VERIFICA * (2 if prima and prima[0]["separato"] else 1)
    if riserva > COSTO_VERIFICA and rimaste > riserva:
        budget = max(budget, riserva + 1)      # altrimenti con poche ricerche al giorno lo scalo non si verificherebbe mai
    for c in ordina_compiti(compiti(cfg), stato["scansioni"], oggi)[:max(1, min(budget - riserva, -(-budget * 6 // 10)))]:
        fatte += 1
        try:
            stato["scansioni"][c["chiave"]] = scansiona(api, cfg, c, oggi)
            riuscite += 1
        except ErroreApi as e:
            errori.append(f"{c['dest']['nome']}, {c['giorni']} giorni da {c['da']}: {e}")

    # Verifiche: una destinazione alla volta, così nessuna resta indietro.
    nuove, provate, turni = [], set(), {}
    while True:
        lista = [c for c in candidati(cfg, stato, adesso) if chiave_candidato(c) not in provate
                 and api.usate + COSTO_VERIFICA * (2 if c["separato"] else 1) <= budget]
        if not lista:
            break
        c = min(lista, key=lambda x: (turni.get(x["dest"]["id"], 0), x["ordine"]))
        idd = c["dest"]["id"]
        turni[idd] = turni.get(idd, 0) + 1
        provate.add(chiave_candidato(c))
        k = chiave_candidato(c)
        try:
            esito = (verifica_separata if c["separato"] else verifica_diretta)(api, cfg, c)
        except NonVerificabile as e:
            stato["verifiche"][k] = {"quando": adesso.isoformat(), "ok": False, "motivo": str(e)}
            stato["offerte"].pop(k, None)
        except ErroreApi as e:
            errori.append(f"verifica {c['dest']['nome']}: {e}")
        else:
            stato["verifiche"][k] = {"quando": adesso.isoformat(), "ok": True}
            offerta = {**esito, "dest": idd, "giorni": (c["ritorno"] - c["andata"]).days, "andata": c["andata"].isoformat(),
                       "ritorno": c["ritorno"].isoformat(), "separato": c["separato"], "scalo": c["da"] if c["separato"] else None,
                       "verificata": adesso.isoformat(),
                       "anomalo": bool(c["mediana"] and esito["totale"] < c["mediana"] * 0.4)}
            stato["offerte"][k] = offerta
            nuove.append((k, offerta))

    pulisci(cfg, stato, adesso)
    for d in cfg["destinazioni"]:
        validi = [o["totale"] for o in stato["offerte"].values() if o["dest"] == d["id"] and o["completo"]]
        if validi:
            storia = [x for x in stato["storico"].get(d["id"], []) if x[0] != oggi.isoformat()]
            stato["storico"][d["id"]] = (storia + [[oggi.isoformat(), min(validi)]])[-365:]
    guasto = riuscite == 0 or len(errori) > max(1, fatte // 2)
    stato["ultimo"] = {"quando": adesso.isoformat(), "scansioni": riuscite, "verifiche": len(nuove), "errori": errori,
                       "ricerche_usate": api.usate, "ricerche_rimaste": max(0, rimaste - api.usate), "guasto": guasto}
    return nuove, guasto


def pulisci(cfg, stato, adesso):
    attive = {d["id"] for d in cfg["destinazioni"]}
    chiavi = {c["chiave"] for c in compiti(cfg)}
    vecchia = lambda t, ore: (adesso - datetime.fromisoformat(t)).total_seconds() > ore * 3600
    stato["offerte"] = {k: o for k, o in stato["offerte"].items() if o["dest"] in attive and not vecchia(o["verificata"], VALIDITA_OFFERTA_ORE)}
    stato["verifiche"] = {k: v for k, v in stato["verifiche"].items() if not vecchia(v["quando"], 24 * 7)}
    stato["scansioni"] = {k: s for k, s in stato["scansioni"].items() if k in chiavi}
    stato["storico"] = {k: s for k, s in stato["storico"].items() if k in attive}


def data_it(iso):
    return date.fromisoformat(iso[:10]).strftime("%d/%m/%Y")


def euro(n):
    return f"{n:,.0f} €".replace(",", ".")


def prepara_avviso(cfg, stato, nuove):
    """Solo offerte imperdibili, e mai due volte la stessa (salvo calo di almeno 20 €)."""
    dest = {d["id"]: d for d in cfg["destinazioni"]}
    scelte = []
    for k, o in sorted(nuove, key=lambda x: x[1]["totale"]):
        if not o["completo"] or livello(o["totale"], dest[o["dest"]]["soglie"]) != "imperdibile":
            continue
        gia = stato["avvisi"].get(k)
        if gia is not None and o["totale"] > gia - 20:
            continue
        stato["avvisi"][k] = o["totale"]
        scelte.append(o)
    if not scelte:
        return None
    p = scelte[0]
    righe = []
    for o in scelte:
        righe += [f"## {dest[o['dest']]['nome']}: {euro(o['totale'])} andata e ritorno", "",
                  f"- **Date:** {data_it(o['andata'])} → {data_it(o['ritorno'])} ({o['giorni']} giorni)",
                  f"- **Con bagaglio da stiva:** " + (f"al massimo {euro(o['totale_stiva'])}" if o["totale_stiva"] is not None else "a pagamento o non specificato, controlla il costo dal venditore")]
        for b in o["biglietti"]:
            righe.append(f"- **{b['andata']['da']} → {b['andata']['a']}** con {', '.join(b['andata']['compagnie'])}: {euro(b['prezzo'])} su {b['venditore']} — [apri il volo]({b['link']})")
        if o["separato"]:
            righe.append(f"- ⚠️ Due biglietti separati con cambio a {o['scalo']}: se perdi la coincidenza, il secondo volo non è protetto.")
        if o["anomalo"]:
            righe.append("- ⚠️ Prezzo insolitamente basso: controlla bene il totale prima di pagare.")
        righe.append("")
    righe.append("Prezzo per 1 adulto, tasse incluse, letto al momento del controllo. Può cambiare in poche ore.")
    return {"titolo": f"Imperdibile: {dest[p['dest']]['nome']} a {euro(p['totale'])}", "testo": "\n".join(righe)}


def pagina(cfg, stato, adesso):
    pulisci(cfg, stato, adesso)
    dest = []
    for d in cfg["destinazioni"]:
        offerte = sorted((o for o in stato["offerte"].values() if o["dest"] == d["id"]), key=lambda o: (not o["completo"], o["totale"]))
        mie = [c for c in compiti(cfg) if c["dest"]["id"] == d["id"]]
        dest.append({**d, "offerte": [{**o, "livello": livello(o["totale"], d["soglie"]) if o["completo"] else None} for o in offerte],
                     "storico": stato["storico"].get(d["id"], []),
                     "copertura": [sum(1 for c in mie if c["chiave"] in stato["scansioni"]), len(mie)]})
    return {"generata": adesso.isoformat(), "ultimo": stato["ultimo"], "destinazioni": dest,
            "repo": os.environ.get("GITHUB_REPOSITORY", "")}


def main(argomenti):
    adesso = datetime.now(ROMA).replace(microsecond=0)
    cfg = carica(RADICE / "config.json", None)
    f_stato, f_pagina, uscita = RADICE / "dati/stato.json", RADICE / "sito/dati.json", RADICE / "uscita"
    stato = {**stato_vuoto(), **carica(f_stato, {})}
    if "--solo-pagina" in argomenti:
        salva(f_pagina, pagina(cfg, stato, adesso))
        return 0
    if "--se-serve" in argomenti and stato["ultimo"]:
        u = stato["ultimo"]
        if u["quando"][:10] == adesso.date().isoformat() and not u["guasto"]:
            print("Controllo di oggi già riuscito.")
            salva(f_pagina, pagina(cfg, stato, adesso))
            return 0
    chiave = os.environ.get("SERPAPI_KEY", "").strip()
    try:
        if not chiave:
            raise ErroreApi("manca la chiave SERPAPI_KEY nei Secrets di GitHub")
        nuove, guasto = esegui(SerpApi(chiave), cfg, stato, adesso)
        avviso = prepara_avviso(cfg, stato, nuove)
        if avviso:
            uscita.mkdir(exist_ok=True)
            (uscita / "titolo.txt").write_text(avviso["titolo"], "utf-8")
            (uscita / "testo.md").write_text(avviso["testo"], "utf-8")
    except ErroreApi as e:
        guasto = True
        stato["ultimo"] = {"quando": adesso.isoformat(), "scansioni": 0, "verifiche": 0, "errori": [str(e)],
                           "ricerche_usate": 0, "ricerche_rimaste": None, "guasto": True}
    stato["guasti_di_fila"] = stato.get("guasti_di_fila", 0) + 1 if guasto else 0
    salva(f_stato, stato)
    salva(f_pagina, pagina(cfg, stato, adesso))
    print(json.dumps(stato["ultimo"], ensure_ascii=False, indent=1))
    if guasto:
        # Il workflow pubblica comunque la pagina e poi segnala il guasto.
        uscita.mkdir(exist_ok=True)
        if stato["guasti_di_fila"] >= 2:
            (uscita / "avvisa_guasto").touch()
        (uscita / "guasto.txt").write_text("; ".join(stato["ultimo"]["errori"]) or "nessuna scansione riuscita", "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
