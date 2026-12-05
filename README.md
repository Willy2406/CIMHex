# CIMHex — Carte Interactive Météo de l'Hexagone
# WIP !! Do not install !!

A Home Assistant weather map for France using **Météo-France AROME** (forecast)
and **Météo-France radar mosaics** (past rain).

- Map of France (Leaflet, `EPSG:4326`)
- Rain, snow and wind — AROME forecast layers
- Two-segment timeline: past rain (radar) + forecast (AROME) with a "now" divider
- Play/pause animation + layer switcher
- API keys stay server-side in a local proxy add-on — never in the browser

> Weather data © **Météo-France** — attribution required.

## Architecture

```
Lovelelace card (cimhex-card)
   │  /wms/AROME-001/GetMap   ·  /arome/manifest
   │  /radar/{z}/{x}/{y}.png  ·  /radar/manifest
   ▼
CIMHex proxy add-on  ──►  portail-api.meteofrance.fr   (apikey injected, cached)
   │  radar: HDF5 → EPSG:4326 PNG tiles, self-archived for past-24h
```

Two pieces:

1. `addon/` — Python (aiohttp) proxy add-on: AROME WMS passthrough + radar
   decode/render + rolling 24h archive. Keeps the `apikey` server-side.
2. `card/` — Lovelace custom card (`cimhex-card`) built with Rollup + Leaflet.

## Install

### 1. Proxy add-on

Add this repository as a **local add-on repository** in Home Assistant
(Settings → Add-ons → Add-on store → ⋮ → Repositories → `repository.yaml` URL),
then install **CIMHex Weather Map Proxy** and set:

- `token_arome` — Météo-France AROME API key
- `token_radar` — Météo-France radar API key

The proxy listens on port `8099`.

### 2. Card

**Manual:** copy `card/dist/cimhex-card.js` to
`config/www/community/cimhex-card/cimhex-card.js` and add a resource:

```yaml
resources:
  - url: /local/community/cimhex-card/cimhex-card.js
    type: module
```

**HACS:** add this repo as a custom repository (type *Dashboard*) and install
*CIMHex Weather Map*.

### 3. Dashboard card

```yaml
type: custom:cimhex-card
proxy_base: http://homeassistant.local:8099
layer: TOTAL_PRECIPITATION__GROUND_OR_WATER_SURFACE
height: 500
center: [46.6, 2.4]
zoom: 6
opacity: 0.8
play_ms: 700
```

## Options

### Add-on (`addon/config.yaml`)

| Option | Default | Description |
| ------ | ------- | ----------- |
| `token_arome` | — | AROME API key |
| `token_radar` | — | Radar API key |
| `upstream_base` | `https://portail-api.meteofrance.fr` | API gateway |
| `arome_dataset` | `MF-NWP-HIGHRES-AROME-001-FRANCE-WMS` | AROME WMS dataset |
| `radar_zone` | `METROPOLE` | Radar mosaic zone |
| `radar_maille` | `500` | Radar grid (m) |
| `radar_archive_dir` | `/data/cimhex_radar` | Raw mosaic archive |
| `radar_poll_seconds` | `300` | Radar poll interval |
| `radar_retention_hours` | `24` | Rolling past window |
| `cache_dir` | `/data/cimhex_cache` | Tile cache |
| `cache_ttl_seconds` | `3600` | Cache lifetime |
| `port` | `8099` | Listen port |

### Card (`card/src/cimhex-card.js`)

| Option | Default | Description |
| ------ | ------- | ----------- |
| `proxy_base` | `/api/hassio_ingress/cimhex_proxy` | Proxy base URL (ingress default; override for LAN) |
| `layer` | rain | Initial WMS layer |
| `height` | `400` | Map height (px) |
| `center` | `[46.6, 2.4]` | Map center |
| `zoom` | `6` | Initial zoom |
| `home` | — | `[lat, lon]` home marker |
| `opacity` | `0.8` | Overlay opacity |
| `play_ms` | `700` | Animation frame delay |

## Data sources & attribution

- Forecast: Météo-France **AROME** (WMS 1.3.0, `EPSG:4326`).
- Past rain: Météo-France **radar mosaic** `LAME_D_EAU` (5-min, 500 m).
- Base map: © OpenStreetMap, © CARTO.
- **Weather data © Météo-France** — keep the attribution visible.

## Development

### Proxy

```bash
cd addon
pip install -r requirements.txt
CIMHEX_TOKEN_AROME=... CIMHEX_TOKEN_RADAR=... \
CIMHEX_RADAR_ARCHIVE_DIR=./cimhex_radar python server.py
```

### Card

```bash
cd card
npm install
npm run build     # -> dist/cimhex-card.js
```

## Security

- **Never commit `secrets.yaml`** (git-ignored).
- Rotate any Météo-France API key that has been shared in plain text.

## License

MIT — see [LICENSE](LICENSE). Weather data © Météo-France.