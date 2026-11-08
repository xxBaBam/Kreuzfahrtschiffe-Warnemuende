"""Erkundung Kreuzfahrt Runde 4: weitere Fachseiten fuer Schiffsdaten testen."""
import re, urllib.parse, urllib.request, urllib.error, gzip
from pathlib import Path

OUT = Path("debug"); OUT.mkdir(parents=True, exist_ok=True)
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
rep = []
def log(m): print(m); rep.append(str(m))
def get(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en,de;q=0.8"})
        with urllib.request.urlopen(req, timeout=40) as r:
            b = r.read()
            if b[:2] == b"\x1f\x8b": b = gzip.decompress(b)
            return r.status, b.decode("utf-8", "replace"), r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, "", url
    except Exception as e:
        return None, str(e)[:100], url
def text(h): return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>|<style.*?</style>", " ", h, flags=re.S)))
def around(t, words, n=60):
    out = []
    for w in words:
        for m in list(re.finditer(w, t, re.I))[:3]:
            out.append(t[max(0, m.start()-10):m.end()+n].strip())
    return out

SHIPS = [("Viking Vela", "9852432"), ("Vista", "9876957"), ("Marina", "9309497"), ("Le Champlain", "9814038"),
         ("Scenic Eclipse II", "9850460"), ("Evrima", "9823687")]

# CruiseMapper-Sitemap: enthaelt sie alle Schiffs-URLs?
for sm in ["https://www.cruisemapper.com/sitemap.xml", "https://www.cruisemapper.com/sitemap-ships.xml"]:
    st, h, _ = get(sm)
    locs = re.findall(r"<loc>([^<]+)</loc>", h)
    log(f"SITEMAP {sm} {st} {len(locs)} locs, Beispiele: {locs[:5]}")
    ships = [l for l in locs if "/ships/" in l]
    log(f"   davon Schiffe: {len(ships)} {ships[:5]}")

for name, imo in SHIPS:
    log(f"\n##### {name} {imo}")
    u_name = name.replace(" ", "_"); d_name = name.replace(" ", "-")
    cands = {
        "vacationstogo": f"https://www.vacationstogo.com/cruise_ship/{u_name}.cfm",
        "jetsetter": f"https://jetsetterguide.com/cruise-ship/{d_name.lower()}",
        "vesselfinder": f"https://www.vesselfinder.com/vessels/details/{imo}",
        "balticshipping": f"https://www.balticshipping.com/vessel/imo/{imo}",
        "ddg": "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(f"{name} cruise ship IMO {imo} passengers crew"),
        "bing": "https://www.bing.com/search?q=" + urllib.parse.quote(f"\"{imo}\" {name} cruise ship passengers crew"),
        "cruisecritic": f"https://www.cruisecritic.com/cruise/search?q={urllib.parse.quote(name)}",
        "shipspotting": f"https://www.shipspotting.com/photos/gallery?imo={imo}",
    }
    for src, url in cands.items():
        st, h, final = get(url)
        t = text(h)
        info = around(t, ["passenger", "guests", "crew", "length", "LOA"], 50)[:6]
        links = []
        if src in ("ddg", "bing"):
            links = re.findall(r'href="(https?://[^"]+)"', h)
            links = [urllib.parse.unquote(re.sub(r".*uddg=", "", l)).split("&rut=")[0] for l in links if "duckduckgo" not in l and "bing.com" not in l and "microsoft" not in l][:10]
        log(f"{src:14} {st} {len(h)}B IMO={imo in t} {final[:90]}\n      {info}\n      {links}")
        if st == 200: (OUT / f"r4_{src}_{imo}.html").write_text(h, encoding="utf-8")

(OUT / "report4.txt").write_text("\n".join(rep), encoding="utf-8")
