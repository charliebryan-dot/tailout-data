#!/usr/bin/env python3
"""Pre-made contour tiles for the Tailout app (USGS The National Map contours, public domain).

Renders the same image the app asks the live USGS export for (512 px, dpi 192, png32, layers show:0,9,14,19), one export
per tile, around every Tailout trout pin (the pin's tile plus a one-tile ring at each zoom), z11-13. One export per tile
matters: the service places the elevation labels per image, and big multi-tile exports get far fewer labels than the
single-tile exports the live layer draws (labels v2, Dec 2026). The live layer's labels are in the "show:0,9,14,19" groups. Tiles are stored lossless WebP in PMTiles v3 archives, one per z6 shard, uploaded as
assets of the GitHub release "contours-v1" with a manifest.json the app reads. z14+ stays live (USGS answers those in
~0.4-0.6 s). Missing tiles or shards = the app uses the live USGS export, so a failed or partial run never breaks the map.

Resumable: shards already published with the same source version and target hash are skipped; a run stops at its
deadline and the next run continues. Uses only public endpoints; no keys.
"""
import argparse, concurrent.futures as cf, hashlib, io, json, math, os, struct, subprocess, sys, time, urllib.request, zlib

R = 20037508.342789244
LAYERS = {
    "contours": {
        "service": "https://carto.nationalmap.gov/arcgis/rest/services/contours/MapServer",
        "query": {"layers": "show:0,9,14,19"},
        "minZ": 11, "maxZ": 13, "ring": 1,
        "credit": "Contours: USGS National Geospatial Program, The National Map (3DEP)",
        "assetTag": "l2",   # labelled tiles (v2); archives are named contours-l2-<shard>.pmtiles so the v1 files stay valid until the swap
    },
}
BLOCK = 1          # tiles per side per export: 1 = exactly what the live layer asks for, so the elevation labels match it
SHARD_Z = 6
UA = "tailout-data contour publisher (+https://github.com/charliebryan-dot/tailout-data)"

def lonlat_tile(lat, lon, z):
    n = 1 << z
    la = math.radians(max(-85.0, min(85.0, lat)))
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.log(math.tan(la) + 1.0 / math.cos(la)) / math.pi) / 2.0 * n)
    return min(n - 1, max(0, x)), min(n - 1, max(0, y))

def tile_bbox(z, x, y, n=1):
    s = 2 * R / (1 << z)
    return (-R + x * s, R - (y + n) * s, -R + (x + n) * s, R - y * s)

def export_url(layer, z, x, y, n):
    b = tile_bbox(z, x, y, n)
    px = 512 * n
    q = {"bbox": ",".join(repr(v) for v in b), "bboxSR": "3857", "imageSR": "3857", "size": "%d,%d" % (px, px),
         "f": "image", "format": "png32", "transparent": "true", "dpi": "192"}
    q.update(layer["query"])
    return layer["service"] + "/export?" + urllib.parse.urlencode(sorted(q.items()))

# ---------- PMTiles v3 (uncompressed directories) ----------
def _rotate(n, xy, rx, ry):
    if ry == 0:
        if rx == 1:
            xy[0] = n - 1 - xy[0]; xy[1] = n - 1 - xy[1]
        xy[0], xy[1] = xy[1], xy[0]

def zxy_to_tileid(z, x, y):
    acc = ((1 << (2 * z)) - 1) // 3
    xy = [x, y]; d = 0; s = (1 << z) // 2
    while s > 0:
        rx = 1 if xy[0] & s else 0
        ry = 1 if xy[1] & s else 0
        d += s * s * ((3 * rx) ^ ry)
        _rotate(s, xy, rx, ry)
        s //= 2
    return acc + d

def _varint(v, out):
    while v >= 0x80:
        out.append((v & 0x7F) | 0x80); v >>= 7
    out.append(v)

def serialize_dir(entries):
    b = bytearray(); _varint(len(entries), b)
    last = 0
    for e in entries: _varint(e[0] - last, b); last = e[0]
    for e in entries: _varint(e[3], b)          # run length
    for e in entries: _varint(e[2], b)          # length
    for i, e in enumerate(entries):
        if i > 0 and e[1] == entries[i - 1][1] + entries[i - 1][2]: _varint(0, b)
        else: _varint(e[1] + 1, b)
    return bytes(b)

def write_pmtiles(path, tiles, bounds, minz, maxz, tile_type=4, metadata=None):
    """tiles: {tileid: bytes}. entries = (tileid, offset, length, run_length)."""
    data = bytearray(); by_hash = {}; entries = []
    for tid in sorted(tiles):
        blob = tiles[tid]; h = hashlib.sha256(blob).digest()
        if entries and entries[-1][0] + entries[-1][3] == tid and by_hash.get(h) == entries[-1][1] and entries[-1][2] == len(blob):
            e = entries[-1]; entries[-1] = (e[0], e[1], e[2], e[3] + 1); continue
        if h in by_hash: off = by_hash[h]
        else:
            off = len(data); by_hash[h] = off; data += blob
        entries.append((tid, off, len(blob), 1))
    root = serialize_dir(entries); leaves = b""
    if 127 + len(root) > 16384:
        size = 4096
        while True:
            leaf_bytes = bytearray(); root_entries = []
            for i in range(0, len(entries), size):
                chunk = entries[i:i + size]; ser = serialize_dir(chunk)
                root_entries.append((chunk[0][0], len(leaf_bytes), len(ser), 0)); leaf_bytes += ser
            root = serialize_dir(root_entries)
            if 127 + len(root) <= 16384: leaves = bytes(leaf_bytes); break
            size *= 2
    meta = json.dumps(metadata or {}, separators=(",", ":")).encode()
    root_off = 127; meta_off = root_off + len(root); leaf_off = meta_off + len(meta); data_off = leaf_off + len(leaves)
    e7 = lambda v: int(round(v * 1e7))
    hdr = b"PMTiles" + bytes([3]) + struct.pack("<11Q", root_off, len(root), meta_off, len(meta), leaf_off, len(leaves),
        data_off, len(data), len(tiles), len(entries), len(by_hash))
    hdr += struct.pack("<BBBBBB", 1, 1, 1, tile_type, minz, maxz)   # clustered, internal none, tile compression none
    hdr += struct.pack("<iiii", e7(bounds[0]), e7(bounds[1]), e7(bounds[2]), e7(bounds[3]))
    hdr += struct.pack("<Bii", minz, e7((bounds[0] + bounds[2]) / 2), e7((bounds[1] + bounds[3]) / 2))
    assert len(hdr) == 127, len(hdr)
    with open(path, "wb") as f:
        f.write(hdr); f.write(root); f.write(meta); f.write(leaves); f.write(data)

# ---------- targets ----------
def load_targets(paths, extra_feeds):
    pts = set()
    for p in paths:
        if os.path.exists(p):
            for a, b in json.load(open(p))["points"]: pts.add((round(a, 4), round(b, 4)))
    for f in extra_feeds:   # published feeds whose ids are "lat,lon" (new waters get coverage on the next run)
        try:
            raw = open(f, "rb").read(); d = json.loads(zlib.decompress(raw, -15))
            for i in d.get("ids", []):
                try:
                    a, b = (float(v) for v in str(i).split(",")[:2]); pts.add((round(a, 4), round(b, 4)))
                except ValueError: pass
        except Exception as e: print("::warning::extra feed %s unreadable: %s" % (f, e))
    return sorted(p for p in pts if 18 <= p[0] <= 72 and -180 <= p[1] <= -60)   # US only

def plan(layer, pts):
    """{shard: sorted blocks [(z,bx,by)]} plus per-shard target hash."""
    shards = {}
    for z in range(layer["minZ"], layer["maxZ"] + 1):
        n = 1 << z; want = set()
        for a, b in pts:
            x, y = lonlat_tile(a, b, z); r = layer["ring"]
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    if 0 <= x + dx < n and 0 <= y + dy < n: want.add((x + dx, y + dy))
        blocks = {(x - x % BLOCK, y - y % BLOCK) for x, y in want}
        for bx, by in blocks:
            sk = (bx >> (z - SHARD_Z), by >> (z - SHARD_Z))
            shards.setdefault(sk, set()).add((z, bx, by))
    out = {}
    for sk, bl in shards.items():
        bl = sorted(bl); h = hashlib.sha256(json.dumps(bl).encode()).hexdigest()[:16]
        out["%d/%d/%d" % (SHARD_Z, sk[0], sk[1])] = (bl, h)
    return out

# ---------- rendering ----------
def fetch(url, tries=4):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r:
                body = r.read()
                if r.status == 200 and body[:8] == b"\x89PNG\r\n\x1a\n": return body
                last = "status %s type %s" % (r.status, r.headers.get("Content-Type"))
        except Exception as e: last = str(e)
        time.sleep(3 * (i + 1) ** 2)
    raise RuntimeError(last)

EMPTY = None
def empty_tile():
    global EMPTY
    if EMPTY is None:
        from PIL import Image
        b = io.BytesIO(); Image.new("RGBA", (512, 512), (0, 0, 0, 0)).save(b, "WEBP", lossless=True); EMPTY = b.getvalue()
    return EMPTY

def render_block(layer, z, bx, by):
    from PIL import Image
    n = 1 << z; k = min(BLOCK, n - bx, n - by)
    png = fetch(export_url(layer, z, bx, by, k))
    im = Image.open(io.BytesIO(png)).convert("RGBA")
    out = {}
    for i in range(k):
        for j in range(k):
            t = im.crop((i * 512, j * 512, (i + 1) * 512, (j + 1) * 512))
            if t.getchannel("A").getbbox() is None: out[(z, bx + i, by + j)] = empty_tile(); continue
            b = io.BytesIO(); t.save(b, "WEBP", lossless=True, method=4); out[(z, bx + i, by + j)] = b.getvalue()
    return out

def shard_bounds(key):
    z, x, y = (int(v) for v in key.split("/")); n = 1 << z
    lon = lambda xx: xx / n * 360 - 180
    lat = lambda yy: math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yy / n))))
    return (lon(x), lat(y + 1), lon(x + 1), lat(y))

# ---------- release ----------
def gh(*args, check=True):
    return subprocess.run(["gh", *args], check=check, capture_output=True, text=True)

def source_version(layer):
    with urllib.request.urlopen(urllib.request.Request(layer["service"] + "?f=json", headers={"User-Agent": UA}), timeout=60) as r:
        d = json.load(r)
    key = json.dumps([layer["service"], layer["query"], d.get("copyrightText", ""), 512, 192, BLOCK, "webp-ll", "labels-v2"], sort_keys=True)
    return hashlib.sha256(key.encode()).hexdigest()[:12], d.get("copyrightText", "")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--layer", default="contours")
    ap.add_argument("--targets", nargs="*", default=["contours/targets.json"])
    ap.add_argument("--feeds", nargs="*", default=["tailout-pins-v1.json.deflate", "tailout-daily-v1.json.deflate"])
    ap.add_argument("--out", default="out-tiles")
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "charliebryan-dot/tailout-data"))
    ap.add_argument("--tag", default="contours-v1")
    ap.add_argument("--deadline-min", type=float, default=330)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--plan-only", action="store_true")
    ap.add_argument("--only", nargs="*", help="shard keys to (re)build, e.g. 6/11/22")
    ap.add_argument("--no-upload", action="store_true")
    a = ap.parse_args()
    t0 = time.time(); layer = LAYERS[a.layer]
    pts = load_targets(a.targets, a.feeds)
    shards = plan(layer, pts)
    nblocks = sum(len(b) for b, _ in shards.values())
    print("targets %d points, %d shards, %d blocks (%d tiles max)" % (len(pts), len(shards), nblocks, nblocks * BLOCK * BLOCK))
    if a.plan_only:
        for z in range(layer["minZ"], layer["maxZ"] + 1):
            print(" z%d blocks %d" % (z, sum(1 for b, _ in shards.values() for bb in b if bb[0] == z)))
        return
    ver, refreshed = source_version(layer)
    os.makedirs(a.out, exist_ok=True)
    manifest = {"schema": "tailout-tiles", "v": 1, "layer": a.layer, "shards": {}}
    if not a.no_upload:
        if gh("release", "view", a.tag, "-R", a.repo, check=False).returncode != 0:
            gh("release", "create", a.tag, "-R", a.repo, "--title", "Pre-made %s tiles" % a.layer, "--notes",
               "Static map tiles for the Tailout app (" + layer["credit"] + "; U.S. public domain). Built by the contour-tiles workflow. Do not edit by hand.")
        for nm in ("manifest.json", "manifest-next.json"):
            gh("release", "download", a.tag, "-R", a.repo, "-p", nm, "-D", a.out, "--clobber", check=False)
    def load_json(nm):
        try: return json.load(open(os.path.join(a.out, nm)))
        except Exception: return {}
    # The app reads manifest.json. A new build (new source version) is staged as manifest-next.json with its own archive
    # names and only becomes manifest.json once every shard is built, so the app never sees a half-built or replaced archive.
    live, nxt = load_json("manifest.json"), load_json("manifest-next.json")
    if live.get("sourceVersion") == ver: manifest = live
    elif nxt.get("sourceVersion") == ver: manifest = nxt
    if live.get("sourceVersion") not in (None, ver): print("source changed (%s -> %s): building a new set of archives; the app keeps using the current one until it is complete" % (live.get("sourceVersion"), ver))
    old = manifest.get("shards", {}) if manifest.get("sourceVersion") == ver else {}
    manifest.update({"schema": "tailout-tiles", "v": 1, "layer": a.layer, "sourceVersion": ver, "sourceRefreshed": refreshed,
                     "minZ": layer["minZ"], "maxZ": layer["maxZ"], "shardZ": SHARD_Z, "tileSize": 512, "format": "webp",
                     "credit": layer["credit"], "base": "https://github.com/%s/releases/download/%s/" % (a.repo, a.tag)})
    keep = {k: v for k, v in old.items() if k in shards}
    todo = [k for k in shards if a.only and k in a.only or not a.only and not (k in keep and keep[k].get("targets") == shards[k][1] and keep[k].get("complete"))]
    todo.sort(key=lambda k: -len(shards[k][0]))          # biggest (most pins) first
    print("%d shards to build, %d current" % (len(todo), len(shards) - len(todo)))
    manifest["shards"] = keep
    done = 0; fails_total = 0
    for key in todo:
        left = a.deadline_min * 60 - (time.time() - t0)
        est = len(shards[key][0]) * 2.0 / a.workers
        if left < est + 120 and done > 0: print("deadline: stopping before", key); break
        blocks, h = shards[key]; tiles = {}; fails = 0; ts = time.time()
        with cf.ThreadPoolExecutor(a.workers) as ex:
            futs = {ex.submit(render_block, layer, *b): b for b in blocks}
            for f in cf.as_completed(futs):
                try:
                    for (z, x, y), blob in f.result().items(): tiles[zxy_to_tileid(z, x, y)] = blob
                except Exception as e:
                    fails += 1; print("::warning::block %s failed: %s" % (futs[f], e))
        name = "%s-%s-%s.pmtiles" % (a.layer, layer["assetTag"], key.replace("/", "-"))
        path = os.path.join(a.out, name)
        write_pmtiles(path, tiles, shard_bounds(key), layer["minZ"], layer["maxZ"],
                      metadata={"layer": a.layer, "attribution": layer["credit"], "sourceVersion": ver, "shard": key})
        size = os.path.getsize(path)
        if not a.no_upload:
            gh("release", "upload", a.tag, path, "-R", a.repo, "--clobber")
        manifest["shards"][key] = {"name": name, "bytes": size, "tiles": len(tiles), "targets": h, "complete": fails == 0,
                                   "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        mpath = os.path.join(a.out, "manifest-next.json")
        manifest["generated"] = manifest["shards"][key]["generated"]
        manifest["totalBytes"] = sum(s["bytes"] for s in manifest["shards"].values())
        manifest["totalTiles"] = sum(s["tiles"] for s in manifest["shards"].values())
        json.dump(manifest, open(mpath, "w"), indent=1, sort_keys=True)
        if not a.no_upload:
            gh("release", "upload", a.tag, mpath, "-R", a.repo, "--clobber")
            os.remove(path)
        done += 1; fails_total += fails
        print("shard %s: %d blocks, %d tiles, %.1f MB, %d failed, %.0fs" % (key, len(blocks), len(tiles), size / 1e6, fails, time.time() - ts), flush=True)
    remaining = len(todo) - done
    print("built %d shards, %d remaining, %d block failures; published %d shards, %.2f GB, %d tiles" % (
        done, remaining, fails_total, len(manifest["shards"]), manifest.get("totalBytes", 0) / 1e9, manifest.get("totalTiles", 0)))
    if fails_total: print("::warning::%d blocks failed; those tiles stay live in the app and the shard is rebuilt next run" % fails_total)
    complete = remaining == 0 and fails_total == 0 and set(manifest["shards"]) == set(shards) and all(v.get("complete") for v in manifest["shards"].values())
    if complete and not a.no_upload:
        # Swap: every shard of the new build exists, so publish it as the manifest the app reads, then drop the old archives.
        live_path = os.path.join(a.out, "manifest.json")
        json.dump(manifest, open(live_path, "w"), indent=1, sort_keys=True)
        gh("release", "upload", a.tag, live_path, "-R", a.repo, "--clobber")
        names = gh("release", "view", a.tag, "-R", a.repo, "--json", "assets", "-q", ".assets[].name").stdout.split()
        keep_names = {v["name"] for v in manifest["shards"].values()} | {"manifest.json"}
        for nm in names:
            if nm not in keep_names:
                gh("release", "delete-asset", a.tag, nm, "-R", a.repo, "-y", check=False); print("removed old asset", nm)
        print("PUBLISHED: manifest.json now points at the new archives (%d shards)" % len(manifest["shards"]))
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f: f.write("remaining=%d\ncomplete=%s\n" % (remaining, "true" if complete else "false"))

if __name__ == "__main__":
    import urllib.parse
    main()
