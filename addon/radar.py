"""Radar mosaic (LAME_D_EAU) decode + EPSG:4326 tile rendering.

The Météo-France radar mosaic is a polar-stereographic 500 m grid stored as
HDF5 (H5rad). This module decodes it and renders Web-Mercator/Plate-Carrée
(EPSG:4326) PNG tiles on demand.
"""
from __future__ import annotations

import io

import h5py
import numpy as np
from PIL import Image
from pyproj import Transformer

RENDER_SIZE = 256
NODATA = 65535

# Polar stereographic projection used by the METROPOLE mosaic.
_PROJ = (
    "+proj=stere +lat_0=90 +lon_0=0 +lat_ts=45 +ellps=WGS84 "
    "+x_0=619652.07 +y_0=5262818.34 +datum=WGS84 +units=m +no_defs"
)
_TO_XY = Transformer.from_crs("EPSG:4326", _PROJ, always_xy=True)

# Colour ramp: (lame d'eau in mm, RGBA). 0/nodata are transparent.
_STOPS = [
    (0.0, (0, 0, 0, 0)),
    (0.5, (0, 128, 255, 120)),
    (1.0, (0, 200, 120, 170)),
    (2.0, (0, 220, 0, 200)),
    (5.0, (255, 230, 0, 215)),
    (10.0, (255, 140, 0, 230)),
    (20.0, (255, 0, 0, 240)),
    (50.0, (160, 0, 200, 248)),
    (100.0, (255, 255, 255, 255)),
]


def load_hdf5(raw: bytes):
    """Return (data ndarray, georef dict, validity-time ISO string)."""
    f = h5py.File(io.BytesIO(raw), "r")
    data = f["dataset1/data1/data"][()]
    wa = f["where"].attrs
    wta = f["what"].attrs
    georef = {
        "xsize": int(wa["xsize"]),
        "ysize": int(wa["ysize"]),
        "xscale": float(wa["xscale"]),
        "yscale": float(wa["yscale"]),
    }
    date = wta["date"].decode() if "date" in wta else ""
    tm = wta["time"].decode() if "time" in wta else ""
    f.close()
    iso = ""
    if len(date) == 8 and len(tm) == 6:
        iso = f"{date[:4]}-{date[4:6]}-{date[6:8]}T{tm[:2]}:{tm[2:4]}:{tm[4:6]}Z"
    return data, georef, iso


def _ramp(vals: np.ndarray) -> np.ndarray:
    """Map mm values to an RGBA uint8 image array."""
    out = np.zeros(vals.shape + (4,), dtype=np.uint8)
    v = np.clip(vals, 0.0, _STOPS[-1][0])
    last = len(_STOPS) - 2
    for i in range(len(_STOPS) - 1):
        v0, c0 = _STOPS[i]
        v1, c1 = _STOPS[i + 1]
        m = (v >= v0) & (v < v1) if i != last else (v >= v0) & (v <= v1)
        if not m.any():
            continue
        t = (v[m] - v0) / (v1 - v0)
        for k in range(4):
            out[..., k][m] = (c0[k] + (c1[k] - c0[k]) * t).astype(np.uint8)
    return out


def render_tile(data, georef, z: int, x: int, y: int, size: int = RENDER_SIZE) -> bytes:
    """Render one EPSG:4326 tile (z/x/y) to PNG bytes."""
    n = 2 ** z
    lon0 = x / n * 360.0 - 180.0
    lon1 = (x + 1) / n * 360.0 - 180.0
    lat0 = 90.0 - y / n * 180.0          # top edge
    lat1 = 90.0 - (y + 1) / n * 180.0    # bottom edge

    lon, lat = np.meshgrid(
        np.linspace(lon0, lon1, size), np.linspace(lat0, lat1, size)
    )
    px, py = _TO_XY.transform(lon, lat)
    col = (px / georef["xscale"]).astype(int)
    row = georef["ysize"] - 1 - (py / georef["yscale"]).astype(int)

    valid = (
        (col >= 0) & (col < georef["xsize"]) & (row >= 0) & (row < georef["ysize"])
    )
    rr = np.clip(row, 0, georef["ysize"] - 1)
    cc = np.clip(col, 0, georef["xsize"] - 1)
    sampled = data[rr, cc]
    good = valid & (sampled != NODATA) & (sampled > 0)

    vals = np.zeros((size, size), dtype=float)
    vals[good] = sampled[good].astype(float)
    rgba = _ramp(vals)
    rgba[~good] = (0, 0, 0, 0)

    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, format="PNG")
    return buf.getvalue()