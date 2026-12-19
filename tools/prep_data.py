"""Builds data/geo.json (compact country shapes) from Natural Earth GeoJSON (public domain).
Run only when you want to refresh map data:  python tools/prep_data.py"""
import json, sys
from pathlib import Path
D = Path(__file__).resolve().parents[1] / "data"

def rings_of(geom):
    t = geom["type"]
    polys = geom["coordinates"] if t == "MultiPolygon" else [geom["coordinates"]]
    out = []
    for poly in polys:
        out.append([[[round(x, 3), round(y, 3)] for x, y in ring] for ring in poly])
    return out

feats = []
c = json.load(open(D / "countries_raw.json", encoding="utf8"))
for f in c["features"]:
    p = f["properties"]
    iso2 = p.get("ISO_A2_EH") or p.get("ISO_A2")
    if iso2 in (None, "-99"): iso2 = ""
    feats.append(dict(name=p["NAME"], long=p.get("NAME_LONG") or p["NAME"], admin=p["ADMIN"],
                      iso2=iso2.lower(), iso3=p.get("ADM0_A3", ""), cont=p.get("CONTINENT", ""),
                      unit=False, polys=rings_of(f["geometry"])))
u = json.load(open(D / "units_raw.json", encoding="utf8"))
rename = {"N. Ireland": "Northern Ireland"}
for f in u["features"]:
    p = f["properties"]
    if p["NAME"] in ("England", "Scotland", "Wales", "N. Ireland"):
        feats.append(dict(name=rename.get(p["NAME"], p["NAME"]), long=rename.get(p["NAME"], p["NAME"]),
                          admin="United Kingdom", iso2={"England": "gb-eng", "Scotland": "gb-sct", "Wales": "gb-wls", "N. Ireland": "gb-nir"}[p["NAME"]],
                          iso3="GBR", cont="Europe", unit=True, polys=rings_of(f["geometry"])))
json.dump(feats, open(D / "geo.json", "w", encoding="utf8"), separators=(",", ":"))
print("features", len(feats), "size KB", (D / "geo.json").stat().st_size // 1024)
