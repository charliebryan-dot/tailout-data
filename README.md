# tailout-data

Daily river-conditions snapshot used by the DriftPin app, rebuilt every morning at 5 AM Central.

- `tailout-daily-v1.json.deflate`: compact (raw DEFLATE) JSON with each water's conditions rating, flow, water temperature, data source and quality tier.
- `tailout-daily-v1.meta.json`: when it was generated, how many waters it covers.

Served by GitHub Pages at https://charliebryan-dot.github.io/tailout-data/tailout-daily-v1.json.deflate

## Data credit

Streamflow and water-temperature readings come from the U.S. Geological Survey (USGS) Water Data for the Nation,
https://waterdata.usgs.gov/ (USGS Water Data API). USGS data are public domain; provisional data are subject to revision.
This project is not affiliated with or endorsed by USGS.

## Pre-made contour tiles (contours-v1 release)

`.github/workflows/contour-tiles.yml` pre-renders the USGS The National Map contour layer (carto.nationalmap.gov
`contours/MapServer`, `layers=show:0,9,14,19`, the same image the app requests live: 512 px, dpi 192) at zoom 11-13
around every DriftPin trout pin (the pin's tile plus a one-tile ring at each zoom; targets in `contours/targets.json`
plus any new `lat,lon` ids in the published pins/daily feeds). Tiles are lossless WebP in PMTiles v3 archives (one per
zoom-6 shard, uncompressed directories) published as assets of the `contours-v1` release with `manifest.json`.
Zoom 14+ stays live from USGS. The app falls back to the live USGS export for any missing tile or shard.

Contours: USGS National Geospatial Program, The National Map (3DEP). U.S. public domain.

**Contour labels (Dec 13, 2026):** the pre-made contour tiles are now rendered one USGS export per tile (the same request the live layer makes), so they carry the same elevation labels as the live layer. A new build is staged as `manifest-next.json` with archives named `contours-l2-<shard>.pmtiles` and only becomes `manifest.json` (what the app reads) once every shard is built; the old archives are then deleted. Still manual-only (workflow_dispatch; it re-dispatches itself a few times while shards remain), public repo, no cost.

## DriftPin file names

The same daily files are also published under driftpin-* names, with identical content and the existing schema names:

- driftpin-daily-v1.json.deflate
- driftpin-daily-v1.meta.json
- driftpin-snotel-v1.json.deflate
- driftpin-pins-v1.json.deflate
- driftpin-history-v1.json.deflate
- driftpin-weather-v1.json.deflate
- driftpin-manifest-v1.json (lists the driftpin-* file names)

The original tailout-* files stay published and keep updating, so installed apps that still load those names continue to work.
tempest-latest.json keeps its existing name.
