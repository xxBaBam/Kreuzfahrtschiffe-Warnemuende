# Kreuzfahrtschiffe Warnemünde

Ein Kalender-Abo (ICS) mit allen angekündigten Kreuzfahrt-Anläufen in Rostock-Warnemünde: Datum, Liegezeit,
**Liegeplatz** (P7, P8, P1–4, LP41 …), Reederei, Route, Passagierwechsel, **Länge**, **Passagiere**, **Crew** und
Gesamtzahl. Aktualisiert sich täglich von selbst – auch die nächste Saison, sobald der Hafen sie veröffentlicht.

**Seite zum Abonnieren (iPhone, Android, PC):** https://xxbabam.github.io/Kreuzfahrtschiffe-Warnemuende/

Abo-Adresse: `https://xxbabam.github.io/Kreuzfahrtschiffe-Warnemuende/kreuzfahrt.ics`

## Einmalig: GitHub Pages einschalten

Settings → Pages → „Deploy from a branch“ → Branch `main`, Ordner `/docs` → Save.

## Wie es funktioniert

- **Anläufe:** täglich von ROSTOCK PORT, https://www.rostock-port.de/schiffsverkehr/kreuzschifffahrt/anlaeufe
  (Datum, Liegezeit, Liegeplatz, Reederei, Route, Passagierwechsel, Länge, IMO-Nummer).
- Alle Anläufe werden in `daten/anlaeufe.json` gesammelt. **Vergangene Anläufe werden nie gelöscht.** Verschwindet ein
  künftiger Anlauf von der Hafenseite, wird er als abgesagt entfernt; Zeit- oder Liegeplatzänderungen werden übernommen.
- **Passagiere und Crew** (der Hafen liefert sie nicht) werden automatisch gesucht, gespeichert in `daten/schiffe.json`:
  1. Wikidata und Wikipedia über die IMO-Nummer (auch Volltextsuche nach der IMO-Nummer),
  2. wenn dort nichts steht: Schiffsdatenbanken vacationstogo.com, cruisemapper.com, jetsetterguide.com sowie
     vesselfinder.com (amtliche Länge per IMO).
  Jede Seite wird über die Länge als „Fingerabdruck“ geprüft (passt sie nicht zur Länge laut Hafen bzw. vesselfinder,
  wird sie verworfen), und bei mehreren Quellen gewinnt der Wert, den die meisten bestätigen. Die Herkunft steht im
  Kalendereintrag. „Gesamt“ = Passagiere + Crew.
- **Eigene Korrekturen** in `daten/schiffe-manuell.json` haben immer Vorrang (Schlüssel = IMO-Nummer oder Schiffsname;
  Felder `passagiere`, `crew`, `laenge`, `quelle`).
- Nur wenn **alle** Quellen scheitern, legt der Workflow ein GitHub-Issue „Schiffsdaten fehlen“ an (kommt per E-Mail);
  es schließt sich von selbst, sobald die Daten da sind.
- Einmal im Monat ändert sich `daten/letzte-pruefung.txt`, damit GitHub den Zeitplan nicht nach 60 Tagen ohne
  Aktivität abschaltet (z. B. im Winter ohne Anläufe).
- Scheitert der Abruf, bleibt der alte Kalender erhalten und der Workflow schlägt fehl (GitHub schickt eine E-Mail).

## Kosten

Keine: Für öffentliche Repos sind GitHub Actions (Standard-Runner) und GitHub Pages kostenlos und zählen nicht gegen
das Freikontingent. Ein Lauf dauert ca. 30–60 Sekunden.

`scripts/explore_kreuzfahrt.py` und der Workflow „Erkundung (manuell)“ dienen nur der Fehlersuche.
