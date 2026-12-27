import copy, json, sys, unittest
from datetime import date, datetime, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bot"))
import destinazioni, voli

CFG = json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text("utf-8"))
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
                                "price": self.cal[p["departure_id"]] + k} for k in range(30)]}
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
        self.assertEqual(n[0][1]["totale_stiva"], 1020)

    def test_scarto_solo_se_conviene(self):
        s = voli.stato_vuoto()
        def scan(g, p):
            s["scansioni"][str(g)] = {"giorno": "2026-12-27", "dest": "vvi", "da": "MXP", "giorni": g, "separato": False, "mediana": 1000,
                                      "migliori": [["2027-04-01", str(date(2027, 4, 1) + timedelta(days=g)), p]]}
        scan(15, 787), scan(13, 787)
        self.assertEqual((lambda c: (c["ritorno"] - c["andata"]).days)(voli.candidati(CFG, s, ADESSO)[0]), 13)
        scan(15, 700)
        self.assertEqual((lambda c: (c["ritorno"] - c["andata"]).days)(voli.candidati(CFG, s, ADESSO)[0]), 15)

    def test_bagaglio_agenzia_non_dichiarato(self):
        d = {"baggage_prices": ["1 free carry-on"], "booking_options": [{"together": {"book_with": "Trip.com", "price": 603}}, {"together": {"book_with": "Avianca", "airline": True, "price": 609}}]}
        self.assertEqual([(v[0], v[3]) for v in voli.leggi_venditori(d, ["Trip.com"])], [(603, False), (609, True)])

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
        cfg["destinazioni"].append({**cfg["destinazioni"][0], "id": "bkk", "aeroporto": "BKK"})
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
        self.assertEqual(o["totale_stiva"], 830)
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
        with self.assertRaises(voli.ErroreApi):
            gira(Finta(rimaste=0))

    def test_un_mese_dentro_il_piano(self):
        s, tot = voli.stato_vuoto(), 0
        cfg = copy.deepcopy(CFG)
        cfg["destinazioni"].append({**cfg["destinazioni"][0], "id": "bkk", "aeroporto": "BKK", "nome": "Bangkok"})
        for g in range(31):
            api = Finta(rimaste=250 - tot)
            gira(api, cfg, s, ADESSO + timedelta(days=g))
            tot += api.usate
        self.assertLessEqual(tot, 250)
        self.assertEqual(len(s["scansioni"]), len(voli.compiti(cfg)))
        self.assertEqual({o["dest"] for o in s["offerte"].values()}, {"vvi", "bkk"})

    def test_offerte_scadono(self):
        s, _, _ = gira(Finta())
        self.assertTrue(voli.pagina(CFG, s, ADESSO)["destinazioni"][0]["offerte"])
        self.assertFalse(voli.pagina(CFG, s, ADESSO + timedelta(hours=49))["destinazioni"][0]["offerte"])

    def test_dati_sporchi(self):
        i = date(2027, 1, 1)
        d = {"prices": [{"outbound_date": "2027-01-05", "return_date": "2027-01-15", "price": p} for p in (None, 0, -5, "600", True)]
             + [{"outbound_date": "2027-01-05", "return_date": "2027-01-12", "price": 500}, {"price": 3}]}
        self.assertEqual(voli.leggi_calendario(d, 10, i, i + timedelta(days=99)), [])

    def test_bagaglio(self):
        self.assertEqual(voli.costo_stiva(["1st checked bag: 60–80"], 2), 160)
        self.assertEqual(voli.costo_stiva(["1 free carry-on", "1 free checked bag"], 2), 0)
        self.assertIsNone(voli.costo_stiva(["1 free carry-on"], 2))

    def test_destinazioni(self):
        base = {"azione": "aggiungi o modifica", "aeroporto": "bkk", "nome": "Bangkok", "giorni_min": "12", "giorni_max": "16",
                "imperdibile": "450", "molto_interessante": "550", "interessante": "700"}
        c = destinazioni.applica(copy.deepcopy(CFG), base)
        self.assertEqual(c["destinazioni"][1]["giorni_max"], 16)
        self.assertFalse(destinazioni.applica(c, {"azione": "sospendi", "aeroporto": "BKK"})["destinazioni"][1]["attiva"])
        self.assertEqual(len(destinazioni.applica(c, {"azione": "elimina", "aeroporto": "BKK"})["destinazioni"]), 1)
        for k, v in (("aeroporto", "Bangkok"), ("giorni_max", "3"), ("interessante", "100"), ("nome", " "), ("giorni_min", "x")):
            with self.assertRaises(ValueError):
                destinazioni.applica(copy.deepcopy(CFG), {**base, k: v})


if __name__ == "__main__":
    unittest.main()
