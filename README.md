# Bot voli

Ogni giorno cerca voli andata e ritorno da Milano, verifica i prezzi presso il venditore e aggiorna una pagina web.
Per le offerte imperdibili apre una segnalazione (Issue) assegnata a te: GitHub te la manda per email.

## Accensione (una volta sola)

1. **Chiave prezzi:** crea un account gratuito su https://serpapi.com e copia la "API key".
2. Nel repository: **Settings → Secrets and variables → Actions → New repository secret**. Nome `SERPAPI_KEY`, valore la chiave.
3. **Settings → Pages → Source:** scegli **GitHub Actions**.
4. **Actions → Controllo voli → Run workflow → prova email.** Deve arrivarti un'email da GitHub.
5. **Actions → Controllo voli → Run workflow → controllo.** La pagina è all'indirizzo mostrato in Settings → Pages.

Non scrivere mai la chiave dentro un file: il repository è pubblico.

## Destinazioni

Dalla pagina: **Aggiungi destinazione** oppure **Modifica**. Si sceglie un Paese, una città o un aeroporto, poi durata, periodo, giorni di partenza, scali, bagaglio e soglie.
Alla fine si apre GitHub con la richiesta già scritta: basta premere **Create**. Il flusso "Gestisci destinazioni" la applica, la chiude e fa partire subito una prima ricerca.
Valgono solo le richieste aperte dal proprietario del repository.

## Quando gira

Un controllo completo al giorno. Ci sono sei orari di partenza perché GitHub a volte ritarda o salta quelli programmati: dopo il primo riuscito, gli altri non fanno nulla.

Dalla pagina, **Controlla ora** fa un controllo aggiuntivo (4 ricerche per destinazione, 6 se ne scegli una sola) e riconferma il prezzo migliore.

## Come decide

- Ogni destinazione ha le sue soglie. Valgono sul totale andata e ritorno con tasse, senza bagaglio da stiva.
- Il calendario di Google Flights serve solo a trovare le date. Un prezzo è "verificato" solo se è confermato per andata, ritorno e venditore. Gli altri compaiono come "da confermare" e non fanno mai partire email.
- Valgono le compagnie aeree e le agenzie elencate in `venditori_affidabili` in `config.json`.
- Milano–Madrid più Madrid–destinazione con biglietti separati: solo se fa risparmiare almeno 60 €, con attesa tra 4 e 10 ore.
- Se il trolley non è incluso e il suo costo non è indicato, il prezzo è segnato come incompleto: niente giudizio e niente email.
- `sito/luoghi.json` contiene gli aeroporti di linea (fonte: OurAirports, pubblico dominio).
- Con il piano gratuito (250 ricerche al mese) fa circa 8 ricerche al giorno, a rotazione. Con un piano più grande ne fa di più da solo.

## Prove

`python -m unittest discover -s test`
