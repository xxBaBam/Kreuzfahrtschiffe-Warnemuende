"""Kreuzfahrt-Kalender Warnemuende (ICS-Abo).

Quelle der Anlaeufe: ROSTOCK PORT, https://www.rostock-port.de/schiffsverkehr/kreuzschifffahrt/anlaeufe
  Pro Anlauf: Datum, Uhrzeit, Liegeplatz (P7, P8, P1-4, LP41 ...), Schiff, Reederei, Laenge, IMO,
  vorheriger/naechster Hafen, Passagierwechsel.
Schiffsdaten (Passagiere, Crew): Wikidata + Wikipedia (per IMO-Nummer), eigene Korrekturen in
  daten/schiffe-manuell.json haben immer Vorrang.

Ablauf:
- Anlaeufe werden in daten/anlaeufe.json gesammelt (Historie bleibt erhalten).
- Verschwindet ein kuenftiger Anlauf aus der Liste des Hafens, gilt er als abgesagt und wird entfernt
  (aber nur, wenn die Liste den Zeitraum noch abdeckt – faellt z. B. im Dezember die alte Saison
  aus der Liste, bleiben deren Termine stehen).
- Ausgabe: docs/kreuzfahrt.ics und docs/index.html (mit Tabelle der naechsten Anlaeufe).

Nur Python-Standardbibliothek.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

import icsversion

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "daten"
OUT = ROOT / "docs"
CALLS_FILE = DATA / "anlaeufe.json"
SHIPS_FILE = DATA / "schiffe.json"
MANUAL_FILE = DATA / "schiffe-manuell.json"

URL = "https://www.rostock-port.de/schiffsverkehr/kreuzschifffahrt/anlaeufe"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
BOT_UA = "kreuzfahrtkalender-warnemuende/1.0 (https://github.com/xxBaBam/Kreuzfahrtschiffe-Warnemuende)"
TZ = ZoneInfo("Europe/Berlin")
MISSING_FILE = DATA / "fehlende-schiffsdaten.md"
KEEPALIVE_FILE = DATA / "letzte-pruefung.txt"

BERTHS = {
    "P7": "Passagierkai Warnemünde, Liegeplatz P7",
    "P8": "Passagierkai Warnemünde, Liegeplatz P8",
    "P1-4": "Passagierkai Warnemünde, Liegeplätze P1–P4",
    "LP41": "Überseehafen Rostock, Liegeplatz 41",
}


class FetchError(Exception):
    pass


def http_get(url: str, ua: str = UA) -> str:
    last = None
    for _ in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": ua}), timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 404:
                break
        except Exception as e:  # noqa: BLE001
            last = e
    raise FetchError(f"{url}: {last}")


def load(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


# ------------------------------------------------------------------ Anlaeufe vom Hafen

def fetch_calls() -> list[dict]:
    page = http_get(URL)
    calls = {}
    for href in re.findall(r'href="(/schiffsverkehr/kreuzschifffahrt/anlaeufe\?tx_rpschiffe_cruiseshipslist[^"]+)"', page):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(html.unescape(href)).query)
        d = {k.split("[ship][", 1)[1][:-1]: v[0].strip() for k, v in q.items() if "[ship][" in k}
        # Alles auf dieser Seite sind Kreuzfahrtanlaeufe (manche Schiffe fuehrt der Hafen als Typ "unknown")
        if not d.get("date"):
            continue
        day = dt.datetime.fromtimestamp(int(d["date"]), dt.timezone.utc).astimezone(TZ).date()
        imo = d.get("imo") or "0"
        key = f"{day:%Y%m%d}-{imo if imo != '0' else re.sub(r'[^a-z0-9]', '', d['name'].lower())}"
        calls[key] = {
            "datum": day.isoformat(),
            "zeit": " ".join(d.get("time", "").split()),
            "liegeplatz": d.get("berth", ""),
            "schiff": d.get("name", ""),
            "reederei": d.get("reeder", ""),
            "imo": imo,
            "laenge": d.get("length", ""),
            "von": d.get("previous_port", ""),
            "nach": d.get("next_port", ""),
            "passagierwechsel": d.get("pw") == "1",
            "flagge": d.get("country", ""),
        }
    if len(calls) < 5:
        raise FetchError(f"Nur {len(calls)} Anlaeufe auf {URL} gefunden – hat sich die Seite geaendert?")
    return [dict(v, key=k) for k, v in calls.items()]


def merge_calls(old: dict, new: list[dict], today: dt.date) -> tuple[dict, list[str]]:
    notes = []
    new_by_key = {c["key"]: {k: v for k, v in c.items() if k != "key"} for c in new}
    first = min(c["datum"] for c in new_by_key.values())
    last = max(c["datum"] for c in new_by_key.values())
    merged = {}
    for key, c in old.items():
        d = dt.date.fromisoformat(c["datum"])
        if key in new_by_key:
            continue
        if d >= today and first <= c["datum"] <= last:
            notes.append(f"abgesagt/verschoben: {c['datum']} {c['schiff']}")
            continue
        merged[key] = c  # Vergangenheit (wird nie geloescht) oder ausserhalb des aktuellen Listenzeitraums
    for key, c in new_by_key.items():
        if key not in old:
            notes.append(f"neu: {c['datum']} {c['schiff']} ({c['liegeplatz']})")
        elif old[key] != c:
            notes.append(f"geaendert: {c['datum']} {c['schiff']}")
        merged[key] = c
    return dict(sorted(merged.items())), notes


# ------------------------------------------------------------------ Schiffsdaten

def _num(s: str | None) -> int | None:
    if not s:
        return None
    s = re.sub(r"<ref.*?(</ref>|/>)|\{\{.*?\}\}|\(.*?\)", " ", s)
    m = re.search(r"\d{1,3}(?:[.,\u202f\u00a0 ]\d{3})+|\d+", s)
    if not m:
        return None
    return int(re.sub(r"\D", "", m.group(0)))


def wiki_infobox(lang: str, title: str) -> dict:
    raw = http_get(f"https://{lang}.wikipedia.org/w/index.php?title={urllib.parse.quote(title)}&action=raw", BOT_UA)
    out = {}
    for key, val in re.findall(r"^\s*\|\s*([^=|\n]+?)\s*=\s*(.*)$", raw, re.M):
        k = key.lower()
        if "besatz" in k or k in ("ship crew", "crew"):
            out.setdefault("crew", _num(val))
        elif "passag" in k or k in ("ship capacity", "capacity"):
            out.setdefault("passagiere", _num(val))
    return {k: v for k, v in out.items() if v}


def wiki_search_by_imo(lang: str, imo: str) -> str | None:
    """Sucht einen Wikipedia-Artikel, in dem die IMO-Nummer vorkommt (steht in der Schiffs-Infobox)."""
    api = (f"https://{lang}.wikipedia.org/w/api.php?action=query&list=search&format=json&srlimit=3&srsearch="
           + urllib.parse.quote(f'"{imo}"'))
    try:
        hits = json.loads(http_get(api, BOT_UA)).get("query", {}).get("search", [])
    except (FetchError, ValueError):
        return None
    for h in hits:
        try:
            raw = http_get(f"https://{lang}.wikipedia.org/w/index.php?title={urllib.parse.quote(h['title'])}&action=raw", BOT_UA)
        except FetchError:
            continue
        if re.search(r"IMO[^\n]{0,40}" + imo, raw):  # nur wenn die IMO-Nummer wirklich zum Schiff gehoert
            return f"https://{lang}.wikipedia.org/wiki/{urllib.parse.quote(h['title'].replace(' ', '_'))}"
    return None


# ------------------------------------------------------------------ Fachseiten (wenn Wikipedia nichts hat)
#
# Jede Seite wird ueber die Laenge als "Fingerabdruck" geprueft: Werte werden nur uebernommen, wenn die auf der
# Seite angegebene Laenge zur amtlichen Laenge passt (Hafen bzw. vesselfinder per IMO). So kann kein anderes
# Schiff gleichen Namens hineinrutschen. Danach entscheidet ein Abgleich: was mehrere Quellen bestaetigen, gewinnt.

def _text(h: str) -> str:
    h = re.sub(r"<script.*?</script>|<style.*?</style>", " ", h, flags=re.S)
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h)))


def _slug(name: str, sep: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", sep, name).strip(sep)


def _length_ok(found_m: float | None, ref_m: float | None) -> bool:
    if not ref_m:
        return True  # keine Referenz: nur ueber Mehrheits-Abgleich absichern
    return bool(found_m) and abs(found_m - ref_m) <= max(5.0, 0.05 * ref_m)


def src_vesselfinder(name: str, imo: str) -> dict:
    if imo in ("", "0"):
        return {}
    t = _text(http_get(f"https://www.vesselfinder.com/vessels/details/{imo}"))
    m = re.search(r"Length Overall \(m\)\s*([\d.]+)", t)
    return {"laenge": round(float(m.group(1)))} if m and imo in t else {}


def src_vacationstogo(name: str, imo: str) -> dict:
    t = _text(http_get(f"https://www.vacationstogo.com/cruise_ship/{_slug(name, '_')}.cfm"))
    out = {}
    if m := re.search(r"Ship Statistics.*?Length ([\d,.]+) feet", t):
        out["_laenge_m"] = float(m.group(1).replace(",", "")) * 0.3048
    if m := re.search(r"Passenger Capacity ([\d,.]+)", t):
        out["passagiere"] = _num(m.group(1))
    if m := re.search(r"Crew Size ([\d,.]+)", t):
        out["crew"] = _num(m.group(1))
    return out


def src_jetsetter(name: str, imo: str) -> dict:
    t = _text(http_get(f"https://jetsetterguide.com/cruise-ship/{_slug(name, '-').lower()}"))
    out = {}
    if m := re.search(r"Length ([\d.]+) m\b", t):
        out["_laenge_m"] = float(m.group(1))
    if m := re.search(r"Passenger Capacity ([\d,.]+)", t):
        out["passagiere"] = _num(m.group(1))
    if m := re.search(r"Crew Members ([\d,.]+)", t):
        out["crew"] = _num(m.group(1))
    return out


_CM_SHIPS: list[str] | None = None


def src_cruisemapper(name: str, imo: str) -> dict:
    global _CM_SHIPS
    if _CM_SHIPS is None:
        _CM_SHIPS = re.findall(r"<loc>(https://www\.cruisemapper\.com/ships/[^<]+)</loc>",
                               http_get("https://www.cruisemapper.com/sitemap-ships.xml"))
    want = _slug(name, "-").lower().replace("-iii", "-3").replace("-ii", "-2")
    urls = [u for u in _CM_SHIPS
            if (lambda sl: sl == want or sl.endswith("-" + want))(re.sub(r"-\d+$", "", u.rsplit("/", 1)[1]).lower())]
    for u in urls[:3]:
        t = _text(http_get(u))
        if re.search(r"IMO number (\d{7})", t) and imo not in t:
            continue  # Seite nennt eine andere IMO-Nummer
        out = {}
        if m := re.search(r"Length \(LOA\) ([\d.]+) m", t):
            out["_laenge_m"] = float(m.group(1))
        if m := re.search(r"Passengers ([\d,.]+)", t):
            out["passagiere"] = _num(m.group(1))
        if m := re.search(r"Crew ([\d,.]+)", t):
            out["crew"] = _num(m.group(1))
        if out:
            return out
    return {}


FACHSEITEN = [("vacationstogo.com", src_vacationstogo), ("cruisemapper.com", src_cruisemapper),
              ("jetsetterguide.com", src_jetsetter)]


def _consensus(cands: list[tuple[int, str]]) -> tuple[int, list[str]] | None:
    """Wert waehlen, den die meisten Quellen bestaetigen (Toleranz 3 %); bei Gleichstand gewinnt die erste Quelle."""
    best = None
    for v, _ in cands:
        agree = [src for w, src in cands if abs(w - v) <= max(2, 0.03 * v)]
        if best is None or len(agree) > len(best[1]):
            best = (v, agree)
    return best


def lookup_fachseiten(name: str, imo: str, port_len: int | None, known: dict) -> dict:
    """Fehlende Passagier-/Crew-/Laengenangaben aus mehreren Fachseiten ermitteln."""
    ref = port_len or None
    sources = []
    try:
        vf = src_vesselfinder(name, imo)
        if vf:
            ref = ref or vf["laenge"]
            sources.append("vesselfinder.com")
    except FetchError:
        vf = {}
    cands = {"passagiere": [], "crew": []}
    for k in cands:
        if known.get(k):
            cands[k].append((known[k], "Wikidata/Wikipedia"))
    for label, fn in FACHSEITEN:
        try:
            r = fn(name, imo)
        except FetchError:
            continue
        if not r or not _length_ok(r.get("_laenge_m"), ref):
            if r:
                print(f"   {name}: {label} verworfen (Länge {r.get('_laenge_m')} passt nicht zu {ref})")
            continue
        for k in cands:
            if r.get(k):
                cands[k].append((r[k], label))
    out = {}
    if not port_len and vf.get("laenge"):
        out["laenge"] = vf["laenge"]
    for k, lst in cands.items():
        if known.get(k) or not lst:
            continue  # vorhandene Werte nicht ueberschreiben
        v, agree = _consensus(lst)
        out[k] = v
        sources += [s for s in agree if s not in sources]
        if len(agree) < 2:
            print(f"   {name}: {k} = {v} nur von {agree[0]} (keine zweite Bestätigung)")
    if out:
        out["quelle_auto"] = ", ".join(sources)
    return out


def update_ships(ships: dict, calls: dict) -> None:
    imos = sorted({c["imo"] for c in calls.values() if c["imo"] not in ("", "0")})
    if not imos:
        return
    meta = {}
    for c in calls.values():
        if c["imo"] in imos:
            meta[c["imo"]] = (c["schiff"], int(c["laenge"]) if str(c["laenge"]).isdigit() and int(c["laenge"]) else None)
    q = """SELECT ?imo ?pax ?crew ?de ?en WHERE {
      VALUES ?imo { %s }
      ?ship wdt:P458 ?imo .
      OPTIONAL { ?ship wdt:P1083 ?pax }
      OPTIONAL { ?ship wdt:P1029 ?crew }
      OPTIONAL { ?de schema:about ?ship ; schema:isPartOf <https://de.wikipedia.org/> }
      OPTIONAL { ?en schema:about ?ship ; schema:isPartOf <https://en.wikipedia.org/> }
    }""" % " ".join(f'"{i}"' for i in imos)
    try:
        res = json.loads(http_get("https://query.wikidata.org/sparql?format=json&query=" + urllib.parse.quote(q), BOT_UA))
    except (FetchError, ValueError) as e:
        print(f"::warning::Wikidata nicht erreichbar ({e}) – nehme gespeicherte Schiffsdaten")
        return
    wd = {}
    for b in res["results"]["bindings"]:
        r = wd.setdefault(b["imo"]["value"], {})
        for k in ("pax", "crew", "de", "en"):
            if k in b:
                r.setdefault(k, b[k]["value"])
    for imo in imos:
        r = wd.get(imo, {})
        info = {"passagiere": _num(r.get("pax")), "crew": _num(r.get("crew"))}
        # Kein Wikipedia-Artikel bei Wikidata verknuepft? Dann per IMO-Nummer in Wikipedia suchen.
        if not (info["passagiere"] and info["crew"]):
            for lang in ("de", "en"):
                if not r.get(lang):
                    found = wiki_search_by_imo(lang, imo)
                    if found:
                        r[lang] = found
        for lang in ("de", "en"):
            if r.get(lang) and (not info["passagiere"] or not info["crew"]):
                try:
                    box = wiki_infobox(lang, urllib.parse.unquote(r[lang].rsplit("/", 1)[1]))
                except FetchError:
                    continue
                for k in ("passagiere", "crew"):
                    info[k] = info[k] or box.get(k)
        new = {k: v for k, v in info.items() if v}
        if r.get("de") or r.get("en"):
            new["wikipedia"] = r.get("de") or r.get("en")
        old = ships.get(imo, {})
        name, port_len = meta[imo]
        if not (new.get("passagiere") and new.get("crew")) or not port_len:
            # Bereits frueher auf Fachseiten gefunden? Dann nicht jeden Tag neu abfragen.
            if old.get("quelle_auto") and all(old.get(k) or new.get(k) for k in ("passagiere", "crew")):
                for k in ("passagiere", "crew", "laenge", "quelle_auto"):
                    if old.get(k) and not new.get(k):
                        new[k] = old[k]
            else:
                print(f"Suche Schiffsdaten auf Fachseiten: {name} ({imo})")
                new.update(lookup_fachseiten(name, imo, port_len, new))
        if new:
            ships[imo] = new  # nur ueberschreiben, wenn etwas gefunden wurde


# ------------------------------------------------------------------ Ausgabe

def parse_times(day: dt.date, zeit: str) -> tuple[dt.datetime, dt.datetime] | None:
    """'08:00-17:00' oder '06:00-18. 22:00' (Abfahrt am 18. um 22 Uhr)."""
    m = re.match(r"^\s*(\d{1,2})[:.](\d{2})\s*-\s*(?:(\d{1,2})\.\s*)?(\d{1,2})[:.](\d{2})\s*$", zeit)
    if not m:
        return None
    h1, m1, dep_day, h2, m2 = m.groups()
    start = dt.datetime(day.year, day.month, day.day, int(h1), int(m1), tzinfo=TZ)
    end_day = day
    if dep_day:
        end_day = day
        for _ in range(40):
            if end_day.day == int(dep_day) and end_day >= day:
                break
            end_day += dt.timedelta(days=1)
    end = dt.datetime(end_day.year, end_day.month, end_day.day, int(h2), int(m2), tzinfo=TZ)
    if end <= start:
        end += dt.timedelta(days=1)
    return start, end


def fmt(n: int | None) -> str:
    return f"{n:,}".replace(",", ".") if n else "unbekannt"


def ship_facts(c: dict, ships: dict, manual: dict) -> dict:
    s = dict(ships.get(c["imo"], {}))
    s.update({k: v for k, v in manual.get(c["imo"], manual.get(c["schiff"], {})).items() if v not in (None, "")})
    port_len = int(c["laenge"]) if str(c["laenge"]).isdigit() else 0
    laenge = s.get("laenge") or port_len or None  # der Hafen meldet manchmal "0"
    pax, crew = s.get("passagiere"), s.get("crew")
    return {"laenge": laenge, "passagiere": pax, "crew": crew,
            "gesamt": (pax + crew) if pax and crew else None, "wikipedia": s.get("wikipedia"),
            "quelle": s.get("quelle") or (f"automatisch von {s['quelle_auto']}" if s.get("quelle_auto") else None)}


def esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")


def fold(line: str) -> str:
    out, b = [], line.encode("utf-8")
    while len(b) > 74:
        cut = 74
        while (b[cut] & 0xC0) == 0x80:
            cut -= 1
        out.append(b[:cut].decode())
        b = b[cut:]
    out.append(b.decode())
    return "\r\n ".join(out)


def utc(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def render_ics(calls: dict, ships: dict, manual: dict) -> str:
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//kreuzfahrt-warnemuende//DE", "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH", "X-WR-CALNAME:Kreuzfahrtschiffe Warnemünde", "X-WR-TIMEZONE:Europe/Berlin",
        "REFRESH-INTERVAL;VALUE=DURATION:PT6H", "X-PUBLISHED-TTL:PT6H",
    ]
    for key, c in calls.items():
        day = dt.date.fromisoformat(c["datum"])
        f = ship_facts(c, ships, manual)
        lp = c["liegeplatz"] or "?"
        desc = [
            f"Schiff: {c['schiff']} ({c['reederei']})",
            f"Liegeplatz: {lp}",
            f"Liegezeit: {c['zeit'] or 'unbekannt'}",
            f"Route: {c['von'] or '?'} → Warnemünde → {c['nach'] or '?'}",
            f"Passagierwechsel: {'ja' if c['passagierwechsel'] else 'nein'}",
            "",
            f"Länge: {f['laenge']} m" if f["laenge"] else "Länge: unbekannt",
            f"Passagiere: {fmt(f['passagiere'])}",
            f"Crew: {fmt(f['crew'])}",
            f"Gesamt: {fmt(f['gesamt'])}",
            "",
            "Angaben ohne Gewähr. Anläufe: ROSTOCK PORT (rostock-port.de)."
            " Passagiere/Crew: Wikidata/Wikipedia bzw. Schiffsdatenbanken.",
        ]
        if f["quelle"]:
            desc.append(f"Schiffsdaten: {f['quelle']}")
        if f["wikipedia"]:
            desc.append(f["wikipedia"])
        ev = [
            "BEGIN:VEVENT",
            f"UID:{key}@kreuzfahrt-warnemuende",
            "DTSTAMP:20260101T000000Z",
        ]
        t = parse_times(day, c["zeit"])
        if t:
            ev += [f"DTSTART:{utc(t[0])}", f"DTEND:{utc(t[1])}"]
        else:
            ev += [f"DTSTART;VALUE=DATE:{day:%Y%m%d}", f"DTEND;VALUE=DATE:{day + dt.timedelta(days=1):%Y%m%d}"]
        ev += [
            f"SUMMARY:{esc('🚢 ' + c['schiff'] + ' – ' + lp)}",
            f"LOCATION:{esc(BERTHS.get(lp, 'Rostock-Warnemünde, Liegeplatz ' + lp))}",
            f"DESCRIPTION:{esc(chr(10).join(desc))}",
            "TRANSP:TRANSPARENT",
            "END:VEVENT",
        ]
        lines += ev
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(x) for x in lines) + "\r\n"


PAGE = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kreuzfahrtschiffe Warnemünde</title>
<style>
  :root {{ --bg:#fff; --fg:#1d1d1f; --muted:#666; --box:#f3f4f6; --line:#e3e5e8; --btn:#0b5cad; --btn2:#3a3a3c; --g:#1a73e8; }}
  @media (prefers-color-scheme: dark) {{ :root {{ --bg:#111; --fg:#eee; --muted:#aaa; --box:#222; --line:#333; --btn:#3b82d6; --btn2:#555; --g:#4c8df6; }} }}
  body {{ background:var(--bg); color:var(--fg); font:17px/1.5 system-ui,-apple-system,sans-serif; max-width:46rem; margin:1.5rem auto; padding:0 16px; }}
  h1 {{ font-size:1.6rem; margin-bottom:.25rem; }}
  .btn {{ display:block; text-align:center; text-decoration:none; color:#fff; background:var(--btn); padding:1rem; border-radius:12px; font-weight:600; margin:.75rem 0; }}
  .btn.g {{ background:var(--g); }}
  .box {{ background:var(--box); padding:.75rem 1rem; border-radius:12px; margin:1rem 0; }}
  code {{ word-break:break-all; font-size:.9rem; }}
  small, .muted {{ color:var(--muted); }}
  ol {{ padding-left:1.25rem; }} li {{ margin:.3rem 0; }}
  .calls {{ list-style:none; padding:0; }}
  .calls li {{ border-bottom:1px solid var(--line); padding:.6rem 0; }}
  .calls .top {{ display:flex; justify-content:space-between; gap:.5rem; font-weight:600; }}
  .lp {{ background:var(--box); border-radius:6px; padding:0 .4rem; white-space:nowrap; }}
  .calls .sub {{ font-size:.9rem; color:var(--muted); }}
</style>
</head>
<body>
<h1>Kreuzfahrtschiffe in Warnemünde</h1>
<p>Alle angekündigten Kreuzfahrt-Anläufe in Rostock-Warnemünde als Kalender: Datum, Liegezeit, Liegeplatz (P7, P8 …),
Route, Länge, Passagiere und Crew. Aktualisiert sich täglich von selbst – auch die nächste Saison, sobald der Hafen sie veröffentlicht.</p>

<h2>Abonnieren</h2>
<a class="btn" id="ios" href="kreuzfahrt.ics">iPhone / iPad / Mac: Abonnieren</a>
<a class="btn g" id="google" href="https://calendar.google.com/">Android / Google Kalender: Abonnieren</a>
<div class="box">
<small><strong>iPhone:</strong> „Abonnieren“ → „Hinzufügen“. Für iPhone <em>und</em> iPad: Kalender-App → „Kalender“ → „Kalender hinzufügen“ → „Kalenderabo hinzufügen“ → Adresse unten eingeben → bei „Account“ iCloud wählen.<br>
<strong>Google / Android:</strong> Knopf antippen – Google Kalender öffnet sich im Browser (Chrome). Mit dem Google-Konto anmelden, das auch dein Handy nutzt, und „Hinzufügen“ tippen. Die Termine erscheinen danach auch in der Kalender-App auf dem Handy. Am PC geht es auch über calendar.google.com → „Weitere Kalender“ → „+“ → „Per URL“.</small>
</div>
<p>Abo-Adresse:</p>
<div class="box"><code id="url"></code></div>

<h2>Die nächsten Anläufe</h2>
<ul class="calls">
{rows}
</ul>
<p><small>Angaben ohne Gewähr. Anläufe und Liegeplätze: ROSTOCK PORT
(<a href="https://www.rostock-port.de/schiffsverkehr/kreuzschifffahrt/anlaeufe">rostock-port.de</a>),
Passagiere/Crew: Wikidata/Wikipedia. Maßgeblich sind die Angaben von Hafen und Reedereien.</small></p>
<script>
  var url = location.href.replace(/[?#].*$/, "").replace(/[^/]*$/, "") + "kreuzfahrt.ics";
  var webcal = url.replace(/^https?:/, "webcal:");
  document.getElementById("url").textContent = url;
  document.getElementById("ios").href = webcal;
  // Android: Link ausdruecklich im Chrome-Browser oeffnen. Sonst faengt die Google-Kalender-App ihn ab,
  // und die App kann Kalender nicht per Adresse abonnieren (nach dem Zustimmen passiert dort nichts).
  var gweb = "https://calendar.google.com/calendar/render?cid=" + encodeURIComponent(webcal);
  if (/Android/i.test(navigator.userAgent)) {{
    gweb = "intent://calendar.google.com/calendar/render?cid=" + encodeURIComponent(webcal) +
      "#Intent;scheme=https;package=com.android.chrome;S.browser_fallback_url=" + encodeURIComponent(gweb) + ";end";
  }}
  document.getElementById("google").href = gweb;
</script>
</body>
</html>
"""

WD = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def render_page(calls: dict, ships: dict, manual: dict, today: dt.date) -> str:
    rows = []
    for c in calls.values():
        day = dt.date.fromisoformat(c["datum"])
        if day < today:
            continue
        f = ship_facts(c, ships, manual)
        people = f"{fmt(f['passagiere'])} Passagiere · {fmt(f['crew'])} Crew"
        if f["gesamt"]:
            people += f" · {fmt(f['gesamt'])} gesamt"
        rows.append(
            f'<li><div class="top"><span>{WD[day.weekday()]} {day:%d.%m.%Y} · {html.escape(c["schiff"])}</span>'
            f'<span class="lp">{html.escape(c["liegeplatz"])}</span></div>'
            f'<div class="sub">{html.escape(c["zeit"])} Uhr · {html.escape(c["reederei"])} · '
            f'{html.escape(c["von"])} → {html.escape(c["nach"])}<br>'
            f'{f["laenge"] or "?"} m · {people}</div></li>'
        )
        if len(rows) >= 25:
            break
    if not rows:
        rows.append('<li class="muted">Derzeit sind keine weiteren Anläufe angekündigt. '
                    'Die nächste Saison erscheint automatisch, sobald der Hafen sie veröffentlicht.</li>')
    return PAGE.format(rows="\n".join(rows))


def main() -> int:
    today = dt.date.fromisoformat(os.environ["TODAY"]) if os.environ.get("TODAY") else dt.datetime.now(TZ).date()
    calls = load(CALLS_FILE, {})
    ships = load(SHIPS_FILE, {})
    manual = load(MANUAL_FILE, {})
    rc = 0
    try:
        new = fetch_calls()
        calls, notes = merge_calls(calls, new, today)
        for n in notes:
            print(n)
        print(f"{len(new)} Anlaeufe auf der Hafenseite, {len(calls)} im Kalender")
    except FetchError as e:
        print(f"::error::Anlaeufe nicht abrufbar: {e} – bisheriger Kalender bleibt erhalten")
        if not calls:
            return 1
        rc = 1
    update_ships(ships, calls)
    missing = {}
    for c in calls.values():
        if dt.date.fromisoformat(c["datum"]) < today:
            continue  # nur Schiffe, die noch kommen
        f = ship_facts(c, ships, manual)
        gaps = [n for n, k in (("Passagiere", "passagiere"), ("Crew", "crew"), ("Länge", "laenge")) if not f[k]]
        if gaps:
            missing[c["imo"] if c["imo"] != "0" else c["schiff"]] = (c["schiff"], gaps, c["datum"])
    if missing:
        print(f"Unvollstaendige Schiffsdaten ({len(missing)}): " + ", ".join(v[0] for v in missing.values()))
        lines = ["Für diese Schiffe, die demnächst Warnemünde anlaufen, fehlen Angaben:", "",
                 "| Schiff | IMO | fehlt | erster Anlauf |", "|---|---|---|---|"]
        for key, (name, gaps, first) in sorted(missing.items(), key=lambda x: x[1][2]):
            lines.append(f"| {name} | {key} | {', '.join(gaps)} | {first} |")
        lines += ["", "Bitte in `daten/schiffe-manuell.json` ergänzen (Schlüssel = IMO-Nummer), z. B.:", "",
                  "```json", '"1234567": {"schiff": "Name", "passagiere": 1000, "crew": 500, "laenge": 200, "quelle": "..."}', "```"]
        MISSING_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    elif MISSING_FILE.exists():
        MISSING_FILE.unlink()
    if rc == 0:
        # Einmal pro Monat aendert sich diese Datei -> monatlicher Commit. Sonst schaltet GitHub den taeglichen
        # Zeitplan nach 60 Tagen ohne Aktivitaet ab (z. B. im Winter, wenn keine Schiffe kommen).
        KEEPALIVE_FILE.write_text(f"{today:%Y-%m}\n", encoding="utf-8")
    save(CALLS_FILE, calls)
    save(SHIPS_FILE, ships)
    if not MANUAL_FILE.exists():
        save(MANUAL_FILE, {})
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "kreuzfahrt.ics").write_text(render_ics(calls, ships, manual), encoding="utf-8", newline="")
    n = icsversion.stamp(OUT / "kreuzfahrt.ics", DATA / "ics-versionen.json")
    print(f"{n} Anlaeufe mit neuer Version (damit Kalender-Apps Aenderungen uebernehmen)")
    (OUT / "index.html").write_text(render_page(calls, ships, manual, today), encoding="utf-8")
    return rc


if __name__ == "__main__":
    sys.exit(main())
