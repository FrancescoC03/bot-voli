import copy, json, sys, unittest
from datetime import date, datetime, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bot"))
import destinazioni, voli

RADICE = Path(__file__).resolve().parent.parent
LUOGHI = json.loads((RADICE / "sito/luoghi.json").read_text("utf-8"))
VVI = {"id": "vvi", "nome": "Santa Cruz", "tipo": "aeroporto", "codice": "VVI", "cerca": "VVI", "aeroporti": ["VVI"], "giorni_min": 10, "giorni_max": 14,
       "tolleranza": 2, "periodo": None, "giorni_partenza": [], "max_scali": 2, "bagaglio": "trolley", "via_madrid": True,
       "soglie": {"imperdibile": 650, "molto_interessante": 800, "interessante": 1000}, "attiva": True}
BKK = {**VVI, "id": "bkk", "nome": "Bangkok", "codice": "BKK", "cerca": "BKK", "aeroporti": ["BKK"]}
RO = {**VVI, "id": "romania", "nome": "Romania", "tipo": "paese", "codice": "RO", "cerca": "/m/06c1y", "aeroporti": ["OTP", "CLJ", "TSR", "IAS"], "giorni_min": 1,
      "giorni_max": 2, "tolleranza": 0, "periodo": {"dal": "2027-01-01", "al": "2027-02-28"}, "giorni_partenza": [4, 5], "max_scali": 0, "bagaglio": "zaino",
      "via_madrid": False, "soglie": {"imperdibile": 25, "molto_interessante": 45, "interessante": 80}}
CFG = {**json.loads((RADICE / "config.json").read_text("utf-8")), "destinazioni": [VVI]}
ADESSO = datetime(2026, 12, 27, 7, 17, tzinfo=voli.ROMA)


def volo(da, a, parte, arriva, prezzo, **t):
    return {"flights": [{"departure_airport": {"id": da, "time": parte}, "arrival_airport": {"id": a, "time": arriva},
                         "airline": "Air Europa", "flight_number": "UX 1"}], "total_duration": 1000, "price": prezzo, **t}


class Finta:
    """Imita SerpApi. cal: prezzo del calendario per aeroporto; reale: prezzo al venditore."""
    def __init__(self, cal=None, reale=None, opzioni=None, rotta=False, conto=None, partenza_lunga="15:00", sposta=None, rimaste=250, opz_corto=None, rientro="18:00"):
        self.opz_corto, self.rientro = opz_corto, rientro
        self.cal, self.reale = cal or {"MXP": 900, "MAD": 2000}, reale or {}
        self.opzioni, self.rotta, self.partenza_lunga, self.sposta = opzioni, rotta, partenza_lunga, sposta
        self.usate, self.rimaste, self.log = 0, rimaste, []

    def conto(self):
        return {"total_searches_left": self.rimaste, "searches_per_month": 250, "plan_renewal_date": None}

    def cerca(self, **p):
        self.usate += 1
        self.log.append(p)
        if self.rotta:
            raise voli.ErroreApi("giù")
        if p["engine"] == "google_flights_calendar":
            i = date.fromisoformat(p["date_range_start"])
            assert (date.fromisoformat(p["date_range_end"]) - i).days < 200
            return {"prices": [{"outbound_date": str(i + timedelta(days=k)), "return_date": str(i + timedelta(days=k + p["round_trip_days"])),
                                "price": self.cal["MXP" if p["departure_id"].startswith("/m/") else p["departure_id"]] + k} for k in range(30)]}
        da, a, o, r = p["departure_id"], p["arrival_id"], p["outbound_date"], p["return_date"]
        tipo = "corto" if a == "MAD" else "MAD" if da == "MAD" else "MXP"
        x = self.reale.get(tipo, {"corto": 90, "MAD": 500, "MXP": 900}[tipo])
        partenza = "MAD" if da == "MAD" else "MXP"
        dopo = str(date.fromisoformat(r) + timedelta(days=1))
        if "booking_token" in p:
            ops = (self.opz_corto if tipo == "corto" and self.opz_corto else self.opzioni) or [{"together": {"book_with": "Air Europa", "airline": True, "price": x, "baggage_prices": ["1 free carry-on", "1st checked bag: 60"]}}]
            return {"booking_options": copy.deepcopy(ops), "search_metadata": {"google_flights_url": "https://www.google.com/travel/flights/x"}}
        if "departure_token" in p:
            if tipo == "corto":
                return {"other_flights": [volo("MAD", "MXP", f"{r} 08:00", f"{r} 10:00", x - 30, booking_token="b"), volo("MAD", "MXP", f"{r} {self.rientro}", f"{r} 23:50", x, booking_token="b")]}
            return {"best_flights": [volo(a, partenza, f"{r} 03:30", f"{r} 13:00", x, booking_token="b")]}
        if tipo == "corto":
            return {"best_flights": [volo("MXP", "MAD", f"{o} 12:00", f"{o} 14:30", x - 20, departure_token="d"), volo("MXP", "MAD", f"{o} 07:00", f"{o} 09:15", x, departure_token="d")]}
        g = self.sposta or o
        return {"best_flights": [volo(partenza, a, f"{g} {self.partenza_lunga}", f"{g} 23:55", x, departure_token="d")]}


def gira(api, cfg=CFG, stato=None, adesso=ADESSO):
    stato = stato if stato is not None else voli.stato_vuoto()
    nuove, guasto = voli.esegui(api, cfg, stato, adesso)
    return stato, nuove, guasto


class Prove(unittest.TestCase):
    def test_soglie(self):
        s = CFG["destinazioni"][0]["soglie"]
        for p, l in ((400, "imperdibile"), (650, "imperdibile"), (651, "molto_interessante"), (799, "molto_interessante"),
                     (800, "interessante"), (999, "interessante"), (1000, None)):
            self.assertEqual(voli.livello(p, s), l, p)

    def test_giro_normale(self):
        api = Finta()
        s, n, g = gira(api)
        self.assertFalse(g)
        self.assertLessEqual(api.usate, 8)
        self.assertEqual(n[0][1]["totale"], 900)
        self.assertEqual(n[0][1]["totale_stiva"], 960)

    def test_scarto_solo_se_conviene(self):
        s = voli.stato_vuoto()
        def scan(g, p):
            s["scansioni"][f"vvi|MIL|{g}|{voli.firma(VVI)}"] = {"giorno": "2026-12-27", "dest": "vvi", "da": "MXP", "giorni": g, "separato": False, "mediana": 1000,
                                      "righe": [["2027-04-01", p]]}
        scan(15, 787), scan(13, 787)
        self.assertEqual((lambda c: (c["ritorno"] - c["andata"]).days)(voli.candidati(CFG, s, ADESSO)[0]), 13)
        scan(15, 700)
        self.assertEqual((lambda c: (c["ritorno"] - c["andata"]).days)(voli.candidati(CFG, s, ADESSO)[0]), 15)

    def test_bagaglio_agenzia_non_dichiarato(self):
        d = {"baggage_prices": ["1 free carry-on"], "booking_options": [{"together": {"book_with": "Trip.com", "price": 603}}, {"together": {"book_with": "Avianca", "airline": True, "price": 609}}]}
        self.assertEqual([(v[0], v[3]) for v in voli.leggi_venditori(d, ["Trip.com"])], [(603, None), (609, 0)])

    def test_trolley_con_costo_dichiarato(self):
        """Formato reale Ryanair: trolley 25-72, stiva 43-120 per l'intero viaggio."""
        ops = [{"together": {"book_with": "Ryanair", "airline": True, "price": 900, "baggage_prices": ["1 carry-on bag: 25-72", "1st checked bag: 43-120"]}}]
        o = gira(Finta(opzioni=ops))[1][0][1]
        self.assertEqual((o["totale"], o["totale_stiva"], o["completo"]), (972, 1092, True))
        cfg = {**CFG, "destinazioni": [{**VVI, "bagaglio": "zaino"}]}
        o = gira(Finta(opzioni=ops), cfg)[1][0][1]
        self.assertEqual((o["totale"], o["totale_stiva"], o["completo"]), (900, 1020, True))
        self.assertEqual((o["biglietti"][0]["trolley"], o["biglietti"][0]["costo_trolley"]), (False, 72))

    def test_soste(self):
        t = voli.tratta(volo("MXP", "VVI", "2027-04-06 11:15", "2027-04-07 03:55", 787, layovers=[{"id": "PTY", "duration": 485, "overnight": True}]))
        self.assertEqual(t["soste"], [{"id": "PTY", "minuti": 485, "notte": True}])

    def test_calendario_bugiardo(self):
        """Calendario a 600, venditore a 1150: niente imperdibile, niente email."""
        api = Finta(cal={"MXP": 600, "MAD": 2000}, reale={"MXP": 1150})
        s, n, _ = gira(api)
        self.assertEqual(n[0][1]["totale"], 1150)
        self.assertIsNone(voli.prepara_avviso(CFG, s, n))

    def test_venditore_sconosciuto(self):
        api = Finta(cal={"MXP": 600, "MAD": 2000}, opzioni=[{"together": {"book_with": "SuperVoliGratis", "price": 600}}])
        s, n, _ = gira(api)
        self.assertEqual((n, s["offerte"]), ([], {}))

    def test_sola_andata_non_passa_per_totale(self):
        mezza = [{"separate_tickets": True, "departing": {"book_with": "Iberia", "airline": True, "price": 450}}]
        self.assertEqual(voli.leggi_venditori({"booking_options": mezza}, []), [])
        intera = [{"departing": {"book_with": "Iberia", "airline": True, "price": 450}, "returning": {"book_with": "LATAM", "airline": True, "price": 400}}]
        self.assertEqual(voli.leggi_venditori({"booking_options": intera}, [])[0][0], 850)
        _, n, _ = gira(Finta(opzioni=[{"together": {"book_with": "Iberia", "airline": True, "price": 450}}]))
        self.assertEqual(n, [])

    def test_piano_grande_verifica_tutte_le_destinazioni(self):
        cfg = {**copy.deepcopy(CFG), "ricerche_max_al_giorno": 32}
        cfg["destinazioni"].append(BKK)
        api = Finta(rimaste=1000)
        _, n, _ = gira(api, cfg)
        self.assertLessEqual(api.usate, 32)
        self.assertEqual({o["dest"] for _, o in n}, {"vvi", "bkk"})

    def test_data_diversa_scartata(self):
        _, n, _ = gira(Finta(sposta="2027-01-01"))
        self.assertEqual(n, [])

    def test_avviso_una_volta_sola(self):
        api = Finta(cal={"MXP": 610, "MAD": 2000}, reale={"MXP": 620})
        s, n, _ = gira(api)
        a = voli.prepara_avviso(CFG, s, n)
        self.assertIn("620 €", a["titolo"])
        self.assertIsNone(voli.prepara_avviso(CFG, s, n))
        n[0][1]["totale"] = 590
        self.assertIsNotNone(voli.prepara_avviso(CFG, s, n))

    def scalo(self, **k):
        cfg = {**CFG, "ricerche_max_al_giorno": 40}
        return gira(Finta(cal={"MXP": 950, "MAD": 500}, rimaste=1000, **k), cfg)[1]

    def test_scalo_separato(self):
        n = [o for _, o in self.scalo() if o["separato"]]
        o = n[0]
        self.assertEqual(o["totale"], 590)               # 500 + 90, non l'opzione da 60/70 con orari impossibili
        self.assertEqual(o["totale_stiva"], 710)
        self.assertEqual(o["biglietti"][0]["andata"]["arriva"][11:], "09:15")
        self.assertEqual(o["biglietti"][0]["ritorno"]["parte"][11:], "18:00")

    def test_scalo_anche_con_poche_ricerche(self):
        s, visti = voli.stato_vuoto(), 0
        cfg = {**CFG, "ricerche_max_al_giorno": 6}
        for g in range(8):
            api = Finta(cal={"MXP": 950, "MAD": 500}, rimaste=200)
            _, n, _ = gira(api, cfg, s, ADESSO + timedelta(days=g))
            self.assertLessEqual(api.usate, 7)
            visti += any(o["separato"] for _, o in n)
        self.assertGreater(visti, 0)

    def test_scalo_attesa_troppo_lunga(self):
        self.assertEqual([o for _, o in self.scalo(rientro="23:05") if o["separato"]], [])

    def test_trolley_escluso(self):
        """Low cost senza trolley: prezzo incompleto, mai imperdibile, mai email, mai nello storico."""
        wizz = [{"together": {"book_with": "Wizz Air", "airline": True, "price": 90, "baggage_prices": ["1 carry-on bag available for a fee"]}}]
        n = self.scalo(opz_corto=wizz)
        o = next(o for _, o in n if o["separato"])
        self.assertFalse(o["completo"])
        s = voli.stato_vuoto()
        s["offerte"] = dict(n)
        self.assertIsNone(voli.prepara_avviso(CFG, s, [(k, x) for k, x in n if x["separato"]]))
        offerte = voli.pagina(CFG, s, ADESSO)["destinazioni"][0]["offerte"]
        self.assertTrue(offerte[0]["completo"])
        self.assertIsNone(offerte[-1]["livello"])

    def test_trolley_sommato_da_google(self):
        wizz = [{"together": {"book_with": "Wizz Air", "airline": True, "price": 30, "baggage_prices": []}}]
        o = next(o for _, o in self.scalo(opz_corto=wizz) if o["separato"])
        self.assertEqual((o["totale"], o["completo"]), (590, True))

    def test_scalo_con_notte_scartato(self):
        self.assertEqual([o for _, o in self.scalo(partenza_lunga="09:00") if o["separato"]], [])

    def test_servizio_giu(self):
        s, n, g = gira(Finta(rotta=True))
        self.assertTrue(g)
        self.assertTrue(s["ultimo"]["errori"])

    def test_ricerche_finite(self):
        with self.assertRaises(voli.RicercheFinite):
            gira(Finta(rimaste=0))

    def test_un_mese_dentro_il_piano(self):
        s, tot = voli.stato_vuoto(), 0
        cfg = copy.deepcopy(CFG)
        cfg["destinazioni"].append(BKK)
        for g in range(31):
            api = Finta(rimaste=250 - tot)
            gira(api, cfg, s, ADESSO + timedelta(days=g))
            tot += api.usate
        self.assertLessEqual(tot, 250)
        self.assertEqual(len(s["scansioni"]), len(voli.compiti(cfg, ADESSO.date())))
        self.assertEqual({o["dest"] for o in s["offerte"].values()}, {"vvi", "bkk"})

    def test_offerte_scadono(self):
        s, _, _ = gira(Finta())
        self.assertTrue(voli.pagina(CFG, s, ADESSO)["destinazioni"][0]["offerte"])
        self.assertFalse(voli.pagina(CFG, s, ADESSO + timedelta(hours=73))["destinazioni"][0]["offerte"])

    def test_dati_sporchi(self):
        i = date(2027, 1, 1)
        d = {"prices": [{"outbound_date": "2027-01-05", "return_date": "2027-01-15", "price": p} for p in (None, 0, -5, "600", True, 3)]
             + [{"outbound_date": "2027-01-05", "return_date": "2027-01-12", "price": 500}, {"price": 3}]}
        self.assertEqual(voli.leggi_calendario(d, 10, i, i + timedelta(days=99)), [])

    def test_bagaglio(self):
        self.assertEqual(voli.costo_bagaglio(["1st checked bag: 60-80"], "checked"), 80)
        self.assertEqual(voli.costo_bagaglio(["1 free carry-on", "1st checked bag up to 23 kg free"], "checked"), 0)
        self.assertIsNone(voli.costo_bagaglio(["1 carry-on bag available for a fee", "1st checked bag available for a fee"], "carry-on"))

    # ---- brevi viaggi, Paesi interi, periodi
    def ro(self, **k):
        return {**CFG, "destinazioni": [{**RO, **k}]}

    def test_periodo_e_giorni(self):
        cfg = self.ro()
        api = FintaRO()
        s, n, g = gira(api, cfg)
        self.assertFalse(g)
        cal = [p for p in api.log if p["engine"] == "google_flights_calendar"]
        self.assertEqual({p["round_trip_days"] for p in cal}, {1, 2})
        self.assertTrue(all(p["date_range_start"] >= "2027-01-01" and p["date_range_end"] == "2027-02-28" and p["arrival_id"] == "/m/06c1y" and p["stops"] == 1 for p in cal))
        ver = [p for p in api.log if p["engine"] == "google_flights"]
        self.assertTrue(ver and all(date.fromisoformat(p["outbound_date"]).weekday() in (4, 5) and "bags" not in p for p in ver))
        o = n[0][1]
        self.assertTrue(o["completo"])
        self.assertFalse(o["biglietti"][0]["trolley"])
        self.assertEqual(o["biglietti"][0]["ritorno"]["da"], o["biglietti"][0]["andata"]["a"])
        self.assertEqual(o["biglietti"][0]["altri"], {"CLJ": 48})

    def test_periodo_passato(self):
        api = FintaRO()
        s, n, g = gira(api, self.ro(), adesso=datetime(2027, 3, 1, 7, tzinfo=voli.ROMA))
        self.assertEqual((n, g, api.usate), ([], False, 0))
        self.assertTrue(voli.pagina(self.ro(), s, datetime(2027, 3, 1, 7, tzinfo=voli.ROMA))["destinazioni"][0]["conclusa"])

    def test_almeno_tre_risultati_anche_per_mese(self):
        s, _, _ = gira(FintaRO(), self.ro())
        d = voli.pagina(self.ro(), s, ADESSO)["destinazioni"][0]
        for m in ("2027-01", "2027-02"):
            self.assertGreaterEqual(len([x for x in d["stime"] if x[0].startswith(m) and date.fromisoformat(x[0]).weekday() in (4, 5)]), 3)
        s, _, _ = gira(Finta())
        self.assertGreaterEqual(len(voli.pagina(CFG, s, ADESSO)["destinazioni"][0]["stime"]), 3)

    def test_stime_escludono_smentite_e_scali_separati(self):
        s, _, _ = gira(Finta(cal={"MXP": 900, "MAD": 100}, rimaste=1000), {**CFG, "ricerche_max_al_giorno": 40})
        d = voli.pagina(CFG, s, ADESSO)["destinazioni"][0]
        self.assertTrue(all(x[2] >= 900 for x in d["stime"]))
        a, r = d["stime"][0][:2]
        s["verifiche"][f"vvi|MIL|{a}|{r}"] = {"quando": ADESSO.isoformat(), "ok": False}
        self.assertNotIn([a, r], [x[:2] for x in voli.pagina(CFG, s, ADESSO)["destinazioni"][0]["stime"]])

    def test_calendario_usa_il_prezzo_verificato(self):
        s, n, _ = gira(Finta(cal={"MXP": 600, "MAD": 2000}, reale={"MXP": 1150}))
        o = n[0][1]
        self.assertNotIn([o["andata"], o["ritorno"], 600], [x[:3] for x in voli.pagina(CFG, s, ADESSO)["destinazioni"][0]["stime"]])

    def test_modifica_nasconde_offerte_non_piu_valide(self):
        s, _, _ = gira(FintaRO(), self.ro())
        self.assertTrue(voli.pagina(self.ro(), s, ADESSO)["destinazioni"][0]["offerte"])
        for k in ({"giorni_partenza": [0]}, {"periodo": {"dal": "2027-02-20", "al": "2027-02-28"}}, {"giorni_min": 5, "giorni_max": 6}):
            self.assertFalse(voli.pagina(self.ro(**k), s, ADESSO)["destinazioni"][0]["offerte"], k)
        o = voli.pagina(self.ro(bagaglio="trolley"), s, ADESSO)["destinazioni"][0]["offerte"][0]
        self.assertEqual((o["completo"], o["livello"]), (False, None))

    def test_due_destinazioni_a_turno(self):
        cfg = {**CFG, "destinazioni": [VVI, RO]}
        s, viste, tot = voli.stato_vuoto(), {"vvi": 0, "romania": 0, "madrid": 0}, 0
        for g in range(31):
            api = FintaRO(rimaste=211 - tot, rinnovo=ADESSO.date() + timedelta(days=31), cal={"MXP": 900, "MAD": 500})
            _, n, guasto = gira(api, cfg, s, ADESSO + timedelta(days=g))
            self.assertFalse(guasto)
            tot += api.usate
            for _, o in n:
                viste[o["dest"]] += 1
                viste["madrid"] += o["separato"]
        self.assertLessEqual(tot, 211)
        self.assertTrue(viste["vvi"] >= 8 and viste["romania"] >= 8 and viste["madrid"] >= 3, viste)

    def test_ricerca_immediata(self):
        cfg = {**CFG, "destinazioni": [VVI, RO]}
        s, _, _ = gira(FintaRO(), cfg)
        prima = s["ultimo"]["quando"]
        api = FintaRO()
        n, g = voli.esegui(api, cfg, s, ADESSO + timedelta(hours=1), {"romania"})
        self.assertLessEqual(api.usate, 6)
        self.assertEqual({k.split("|")[0] for k in s["scansioni"]}, {"vvi", "romania"})
        self.assertEqual(s["ultimo"]["quando"], prima)      # non sostituisce il giro quotidiano

    def test_stato_vecchio_formato(self):
        s = voli.stato_vuoto()
        s["scansioni"] = {"vvi|MXP|10": {"giorno": "2026-12-27", "dest": "vvi", "da": "MXP", "giorni": 10, "separato": False, "mediana": 1000, "migliori": [["2027-04-01", "2027-04-11", 800]]}}
        gira(Finta(), stato=s)
        self.assertNotIn("vvi|MXP|10", s["scansioni"])

    # ---- richieste dalla pagina
    BASE = {"azione": "salva", "id": None, "nome": "Romania", "tipo": "paese", "codice": "RO", "giorni_min": 1, "giorni_max": 2, "tolleranza": 0,
            "periodo": {"dal": "2027-01-01", "al": "2027-02-28"}, "giorni_partenza": [5, 4], "max_scali": 0, "bagaglio": "zaino", "via_madrid": False,
            "soglie": {"imperdibile": 25, "molto_interessante": 45, "interessante": 80}, "richiesta": "abc123def4"}

    def issue(self, *r):
        return [{"number": i, "title": "Destinazione: x", "body": "Premi Create\n\n```json\n" + json.dumps(x) + "\n```"} for i, x in enumerate(r, 1)]

    def test_aggiungi_modifica_elimina(self):
        c = copy.deepcopy(CFG)
        e, cercare = destinazioni.elabora(c, LUOGHI, self.issue(self.BASE))
        self.assertEqual((e[0]["ok"], e[0]["richiesta"], cercare), (True, "abc123def4", ["romania"]))
        d = c["destinazioni"][1]
        self.assertEqual((d["cerca"], d["giorni_partenza"]), ("/m/06c1y", [4, 5]))
        self.assertTrue({"OTP", "CLJ", "TSR", "IAS"} <= set(d["aeroporti"]))
        self.assertEqual(c["destinazioni"][0], VVI)
        destinazioni.elabora(c, LUOGHI, self.issue({**self.BASE, "id": "romania", "giorni_max": 3}, {"azione": "sospendi", "id": "vvi"}))
        self.assertEqual((len(c["destinazioni"]), c["destinazioni"][1]["giorni_max"], c["destinazioni"][0]["attiva"]), (2, 3, False))
        destinazioni.elabora(c, LUOGHI, self.issue({**self.BASE, "id": "romania", "tipo": "aeroporto", "codice": "SOF", "nome": "Sofia"}))
        self.assertEqual([d["id"] for d in c["destinazioni"]], ["vvi", "sofia"])
        destinazioni.elabora(c, LUOGHI, self.issue({"azione": "elimina", "id": "sofia"}))
        self.assertEqual([d["id"] for d in c["destinazioni"]], ["vvi"])

    def test_controllo_manuale_dalla_pagina(self):
        c = copy.deepcopy(CFG)
        e, cercare = destinazioni.elabora(c, LUOGHI, self.issue({"azione": "controlla", "id": None, "richiesta": "abc123def4"}, {"azione": "controlla", "id": "vvi"}, {"azione": "controlla", "id": "boh"}))
        self.assertEqual(([x["ok"] for x in e], [x.get("ricontrolla") for x in e], cercare, c), ([True, True, False], ["", "vvi", None], [], CFG))
        self.assertEqual(e[0]["richiesta"], "abc123def4")

    def test_ricontrolla_riconferma_il_prezzo_mostrato(self):
        s, n, _ = gira(Finta())
        k = n[0][0]
        dopo = ADESSO + timedelta(hours=2)
        api = Finta(reale={"MXP": 990})
        n2, _ = voli.esegui(api, CFG, copy.deepcopy(s), dopo)
        self.assertNotIn(k, [x[0] for x in n2])                 # il giro normale passa a date nuove
        n2, g = voli.esegui(Finta(reale={"MXP": 990}), CFG, s, dopo, {"vvi"}, True)
        self.assertFalse(g)
        self.assertEqual(n2[0][0], k)                           # il manuale riconferma quella già vista
        self.assertEqual(s["offerte"][k]["totale"], 990)

    def test_niente_doppioni(self):
        s, n, _ = gira(Finta())
        k, o = n[0]
        s["offerte"]["vvi|MXP|vecchia"] = {**o, "totale": 1, "verificata": (ADESSO - timedelta(hours=5)).isoformat()}
        offerte = voli.pagina(CFG, s, ADESSO)["destinazioni"][0]["offerte"]
        self.assertEqual([x["totale"] for x in offerte if x["andata"] == o["andata"] and x["ritorno"] == o["ritorno"]], [900])

    def test_ricontrolla_tutte(self):
        cfg = {**CFG, "destinazioni": [VVI, RO]}
        s, _, _ = gira(FintaRO(cal={"MXP": 900, "MAD": 500}), cfg)
        for _ in range(2):
            api = FintaRO(cal={"MXP": 900, "MAD": 500})
            n, g = voli.esegui(api, cfg, s, ADESSO + timedelta(hours=3), None, True)
            self.assertEqual(({o["dest"] for _, o in n}, g, api.usate <= 8), ({"vvi", "romania"}, False, True))
            self.assertFalse(any(o["separato"] for _, o in n))
        # il giro automatico successivo non è cambiato
        api = FintaRO(cal={"MXP": 900, "MAD": 500})
        _, n, g = gira(api, cfg, s, ADESSO + timedelta(days=1))
        self.assertTrue(n and not g and api.usate <= 9)

    def test_richieste_sbagliate_non_rompono(self):
        cattive = [{"tipo": "paese", "codice": "XX"}, {"codice": 5}, {"giorni_min": 3}, {"giorni_max": "2"}, {"giorni_partenza": [9]}, {"max_scali": 7}, {"bagaglio": "x"},
                   {"periodo": {"dal": "2027-03-01", "al": "2027-01-01"}}, {"periodo": {"dal": "boh"}}, {"soglie": {"imperdibile": 90, "molto_interessante": 45, "interessante": 80}},
                   {"soglie": None}, {"nome": "<script>"}, {"nome": ""}, {"id": "non-esiste"}, {"azione": "altro"}, {"tipo": "aeroporto", "codice": "MXP"}]
        c = copy.deepcopy(CFG)
        e, cercare = destinazioni.elabora(c, LUOGHI, self.issue(*[{**self.BASE, **x} for x in cattive]) + [{"number": 99, "body": "ciao"}, {"number": 100, "body": None}])
        self.assertEqual([x for x in e if x["ok"]], [])
        self.assertEqual((c, cercare), (CFG, []))
        e, _ = destinazioni.elabora(c, LUOGHI, self.issue({**self.BASE, "codice": "XX"}, self.BASE))
        self.assertEqual([x["ok"] for x in e], [False, True])


class FintaRO(Finta):
    """Romania: il calendario non dice l'aeroporto, la verifica propone più città."""
    def __init__(self, rinnovo=None, **k):
        super().__init__(**k)
        self.rinnovo = rinnovo

    def conto(self):
        return {**super().conto(), "plan_renewal_date": str(self.rinnovo) if self.rinnovo else None}

    def cerca(self, **p):
        if p["arrival_id"] != "/m/06c1y":
            return super().cerca(**p)
        self.usate += 1
        self.log.append(p)
        if p["engine"] == "google_flights_calendar":
            i, f = date.fromisoformat(p["date_range_start"]), date.fromisoformat(p["date_range_end"])
            return {"prices": [{"outbound_date": str(i + timedelta(days=k)), "return_date": str(i + timedelta(days=k + p["round_trip_days"])), "price": 30 + (k * 7) % 90} for k in range((f - i).days + 1)]}
        o, r = p["outbound_date"], p["return_date"]
        if "booking_token" in p:
            return {"booking_options": [{"together": {"book_with": "Wizz Air", "airline": True, "price": 40, "baggage_prices": ["1 carry-on bag available for a fee"]}}]}
        if "departure_token" in p:
            return {"best_flights": [volo("CLJ", "BGY", f"{r} 10:00", f"{r} 11:00", 35, booking_token="b"), volo("OTP", "MXP", f"{r} 18:00", f"{r} 20:00", 40, booking_token="b")]}
        return {"best_flights": [volo("MXP", "OTP", f"{o} 12:00", f"{o} 15:00", 40, departure_token="d"), volo("BGY", "CLJ", f"{o} 12:00", f"{o} 15:00", 48, departure_token="d")]}


if __name__ == "__main__":
    unittest.main()
