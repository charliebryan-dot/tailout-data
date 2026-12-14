#!/usr/bin/env python3
"""TempEst-NEXT (HydroShare b8852529788a437a8d697e9b0435b99a, CC BY 4.0) -> tempest-latest.json for the Tailout app.
Finds the newest YYYYMMDD.csv in the public resource, keeps only the HUC-12s listed in hucs.json (the HUC-12s that
Tailout waters sit in, from the app's bundled NHDPlus backbone) and writes {run, src, h: {huc12: [[date, °C], ...]}}.
Keyless; no secrets. If the source is unreachable the previous tempest-latest.json is left in place (exit 0, warning)."""
import csv, io, json, os, re, sys, urllib.request
RES = "b8852529788a437a8d697e9b0435b99a"
API = "https://www.hydroshare.org/hsapi/resource/%s/files/" % RES
UA = {"User-Agent": "tailout-data-action/1.0 (+https://github.com/charliebryan-dot/tailout-data)"}
def get(u, t=120):
    return urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=t).read()
def main(out):
    want = set(json.load(open("hucs.json")))
    names, url = [], API + "?page=1"
    try:
        while url:
            j = json.loads(get(url)); url = j.get("next")
            for r in j.get("results", []):
                n = r.get("file_name") or r.get("url", "").rsplit("/", 1)[-1]
                if re.fullmatch(r"\d{8}\.csv", n): names.append((n, r.get("url")))
        if not names: raise RuntimeError("no daily CSVs listed")
        name, furl = max(names)
        raw = get(furl or "https://www.hydroshare.org/resource/%s/data/contents/%s" % (RES, name), t=600).decode()
    except Exception as e:
        print("::warning::TempEst-NEXT unreachable (%s); keeping the previous tempest-latest.json" % e); return 0
    run = "%s-%s-%s" % (name[:4], name[4:6], name[6:8])
    h = {}
    for r in csv.DictReader(io.StringIO(raw)):
        if r["id"] in want:
            try: h.setdefault(r["id"], []).append([r["date"], round(float(r["prediction"]), 2)])
            except ValueError: pass
    if not h: print("::warning::no Tailout HUC-12s in %s" % name); return 0
    json.dump({"run": run, "src": name, "h": h}, open(out, "w"), separators=(",", ":"))
    print("tempest", run, "hucs", len(h))
    return 0
if __name__ == "__main__": sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "tempest-latest.json"))
