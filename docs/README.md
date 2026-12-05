# CIMHex documentation

## M1 — AROME WMS proxy

The proxy add-on exposes a transparent Météo-France AROME WMS endpoint:

- `GET /wms/AROME-001/GetMap` — forwards to the AROME `GetMap`, injects the
  `apikey` header server-side, caches the PNG on disk.
- `GET /wms/AROME-001/GetCapabilities` — capabilities (layers + `time` frames).
- `GET /health` — liveness probe.

### AROME layers used

| Variable | WMS layer name |
| -------- | -------------- |
| Rain     | `TOTAL_PRECIPITATION__GROUND_OR_WATER_SURFACE` |
| Snow     | `TOTAL_SNOW_PRECIPITATION__GROUND_OR_WATER_SURFACE` |
| Wind     | `WIND__SPECIFIC_HEIGHT_LEVEL_ABOVE_GROUND` |

### Notes

- The Météo-France WMS only accepts `EPSG:4326` and WMS `1.3.0`. The proxy
  swaps the `bbox` to lat/lon order for `EPSG:4326` so Leaflet (lon/lat) works.
- Rate limit: AROME 50 requests/minute — the on-disk cache keeps us well under.
- Never commit `secrets.yaml`.

## M3 — radar past rain (LAME_D_EAU)

The radar API serves **only the latest** 5-min mosaic, so the proxy self-archives
each poll to build a rolling past-24h window.

- `GET /radar/manifest` → `{ zone, times[], latest }` (archived times).
- `GET /radar/{z}/{x}/{y}.png?time=<ISO>` → rendered EPSG:4326 PNG tile
  (defaults to latest if `time` omitted).

### Pipeline

1. Poll `…/DPRadar/v1/mosaiques/METROPOLE/observations/LAME_D_EAU/produit?maille=500`
   every `radar_poll_seconds` (default 300).
2. Decode HDF5 (`dataset1/data1/data`, 3472² uint16, nodata 65535, mm).
3. Archive raw file as `<validity_time>.hdf`; prune older than
   `radar_retention_hours` (default 24).
4. Render tiles: inverse-project each pixel from polar-stereographic to
   EPSG:4326, sample, colour-ramp (mm), PNG.

### Radar options

| Option | Default | Description |
| ------ | ------- | ----------- |
| `token_radar` | — | Météo-France radar API key |
| `radar_zone` | `METROPOLE` | Mosaic zone |
| `radar_maille` | `500` | Grid resolution (m) |
| `radar_archive_dir` | `/data/cimhex_radar` | Raw mosaic archive |
| `radar_poll_seconds` | `300` | Poll interval |
| `radar_retention_hours` | `24` | Rolling window |

## M5 — two-segment timeline (card)

The card builds one timeline from both sources:

- **Past** frames = `/radar/manifest` times (rain only).
- **Forecast** frames = `/arome/manifest` times (rain/snow/wind).
- A blue **"now" divider** marks the past→forecast boundary.
- Controls: layer selector (Rain/Snow/Wind), play/pause, scrub slider.
- Rain shows radar in the past segment and AROME in the forecast segment;
  snow/wind show AROME only (radar has no snow/wind).

Card options: `proxy_base`, `layer`, `height`, `center`, `zoom`, `home`,
`opacity`, `play_ms`.