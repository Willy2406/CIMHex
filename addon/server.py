#!/usr/bin/env python3
"""CIMHex proxy add-on.

A small aiohttp service that keeps the Météo-France API keys server-side.

M1 scope: transparent AROME WMS proxy (``GetMap`` + ``GetCapabilities``) with
an on-disk cache and EPSG:4326 axis-order correction for WMS 1.3.0.

Radar (HDF5 -> PNG) support is added in a later milestone.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from aiohttp import ClientSession, web

import radar

LOG = logging.getLogger("cimhex")

UPSTREAM_DEFAULT = "https://portail-api.meteofrance.fr"
AROME_DATASET_DEFAULT = "MF-NWP-HIGHRES-AROME-001-FRANCE-WMS"
CACHE_DIR_DEFAULT = "/data/cimhex_cache"
RADAR_ARCHIVE_DEFAULT = "/data/cimhex_radar"
PORT_DEFAULT = 8099
TTL_DEFAULT = 3600
OPTIONS_PATH = Path("/data/options.json")


def load_options() -> dict:
    """Read add-on options from /data/options.json, overridden by env vars."""
    opts: dict = {}
    if OPTIONS_PATH.exists():
        try:
            opts = json.loads(OPTIONS_PATH.read_text())
        except Exception as err:  # noqa: BLE001
            LOG.warning("cannot read %s: %s", OPTIONS_PATH, err)
    for env_key, opt_key in (
        ("CIMHEX_TOKEN_AROME", "token_arome"),
        ("CIMHEX_TOKEN_RADAR", "token_radar"),
        ("CIMHEX_UPSTREAM", "upstream_base"),
        ("CIMHEX_PORT", "port"),
        ("CIMHEX_CACHE_DIR", "cache_dir"),
        ("CIMHEX_CACHE_TTL", "cache_ttl_seconds"),
        ("CIMHEX_RADAR_ZONE", "radar_zone"),
        ("CIMHEX_RADAR_MAILLE", "radar_maille"),
        ("CIMHEX_RADAR_ARCHIVE_DIR", "radar_archive_dir"),
        ("CIMHEX_RADAR_POLL", "radar_poll_seconds"),
        ("CIMHEX_RADAR_RETENTION", "radar_retention_hours"),
    ):
        val = os.environ.get(env_key)
        if val:
            opts[opt_key] = val
    return opts


class Proxy:
    def __init__(self, opts: dict) -> None:
        self.upstream = str(opts.get("upstream_base", UPSTREAM_DEFAULT)).rstrip("/")
        self.arome_dataset = str(opts.get("arome_dataset", AROME_DATASET_DEFAULT))
        self.token_arome = opts.get("token_arome") or ""
        self.cache_dir = Path(opts.get("cache_dir", CACHE_DIR_DEFAULT))
        self.ttl = int(opts.get("cache_ttl_seconds", TTL_DEFAULT))
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.session: ClientSession | None = None

        # radar / past-24h archive
        self.token_radar = opts.get("token_radar") or ""
        self.radar_zone = str(opts.get("radar_zone", "METROPOLE"))
        self.radar_maille = int(opts.get("radar_maille", 500))
        self.radar_archive_dir = Path(
            opts.get("radar_archive_dir", RADAR_ARCHIVE_DEFAULT)
        )
        self.radar_poll_seconds = int(opts.get("radar_poll_seconds", 300))
        self.radar_retention = int(opts.get("radar_retention_hours", 24)) * 3600
        self._radar_latest: tuple | None = None  # (data, georef, iso)
        self._radar_task: asyncio.Task | None = None
        if self.token_radar:
            self.radar_archive_dir.mkdir(parents=True, exist_ok=True)

    async def start(self) -> None:
        self.session = ClientSession()
        if self.token_radar:
            self._radar_task = asyncio.create_task(self._radar_loop())

    async def stop(self) -> None:
        if self._radar_task is not None:
            self._radar_task.cancel()
        if self.session is not None:
            await self.session.close()

    # -- cache helpers ---------------------------------------------------
    def _cache_path(self, key: str) -> Path:
        return self.cache_dir / (hashlib.sha256(key.encode()).hexdigest() + ".cache")

    def _cache_get(self, key: str) -> bytes | None:
        path = self._cache_path(key)
        if path.exists() and (time.time() - path.stat().st_mtime) <= self.ttl:
            return path.read_bytes()
        return None

    def _cache_put(self, key: str, data: bytes) -> None:
        self._cache_path(key).write_bytes(data)

    # -- request helpers -------------------------------------------------
    @staticmethod
    def _fix_bbox(query: dict) -> dict:
        """WMS 1.3.0 + EPSG:4326 uses lat/lon axis order; swap if needed.

        Leaflet emits ``minx,miny,maxx,maxy`` (lon/lat) but the Météo-France
        WMS 1.3.0 expects ``minlat,minlon,maxlat,maxlon`` for EPSG:4326.
        """
        if query.get("version") != "1.3.0":
            return query
        if str(query.get("crs", "")).upper() != "EPSG:4326":
            return query
        parts = query.get("bbox", "").split(",")
        if len(parts) == 4:
            query = dict(query)
            query["bbox"] = f"{parts[1]},{parts[0]},{parts[3]},{parts[2]}"
        return query

    async def _forward(
        self, url: str, token: str, query: dict, cache_prefix: str
    ) -> web.Response:
        if not token:
            return web.json_response({"error": "no API token configured"}, status=503)
        key = cache_prefix + "&".join(f"{k}={query[k]}" for k in sorted(query))
        cached = self._cache_get(key)
        if cached is not None:
            return web.Response(body=cached, headers={"Content-Type": "image/png"})
        assert self.session is not None
        async with self.session.get(
            url, params=query, headers={"apikey": token}
        ) as up:
            body = await up.read()
            ctype = up.headers.get("Content-Type", "application/octet-stream")
            if up.status == 200 and "image" in ctype:
                self._cache_put(key, body)
            return web.Response(
                body=body, status=up.status, headers={"Content-Type": ctype}
            )

    async def get_map(self, request: web.Request) -> web.Response:
        query = self._fix_bbox(dict(request.query))
        url = f"{self.upstream}/public/arome/1.0/wms/{self.arome_dataset}/GetMap"
        return await self._forward(
            url, self.token_arome, query, "wms:" + self.arome_dataset + ":"
        )

    async def _capabilities_bytes(self) -> bytes:
        key = "cap:" + self.arome_dataset
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        if not self.token_arome:
            raise web.HTTPException(status=503, reason="no API token configured")
        url = (
            f"{self.upstream}/public/arome/1.0/wms/"
            f"{self.arome_dataset}/GetCapabilities"
        )
        assert self.session is not None
        async with self.session.get(
            url,
            params={"service": "WMS", "version": "1.3.0"},
            headers={"apikey": self.token_arome},
        ) as up:
            body = await up.read()
            if up.status != 200:
                raise web.HTTPException(status=up.status, reason="upstream error")
            self._cache_put(key, body)
            return body

    async def get_capabilities(self, request: web.Request) -> web.Response:
        body = await self._capabilities_bytes()
        return web.Response(body=body, headers={"Content-Type": "text/xml"})

    async def get_manifest(self, request: web.Request) -> web.Response:
        body = await self._capabilities_bytes()
        return web.json_response(parse_manifest(body, self.arome_dataset))


    # -- radar / past-24h archive ---------------------------------------
    def _radar_file(self, iso: str) -> Path:
        return self.radar_archive_dir / f"{iso}.hdf"

    def _radar_times(self) -> list[str]:
        return sorted(p.stem for p in self.radar_archive_dir.glob("*.hdf"))

    async def _radar_fetch_latest(self) -> bytes:
        assert self.session is not None
        url = (
            f"{self.upstream}/public/DPRadar/v1/mosaiques/"
            f"{self.radar_zone}/observations/LAME_D_EAU/produit"
        )
        async with self.session.get(
            url,
            params={"maille": self.radar_maille},
            headers={"apikey": self.token_radar},
        ) as up:
            body = await up.read()
            if up.status != 200:
                raise web.HTTPException(status=up.status, reason="radar upstream error")
            return body

    async def _radar_poll_once(self) -> None:
        raw = await self._radar_fetch_latest()
        data, georef, iso = radar.load_hdf5(raw)
        if not iso:
            return
        self._radar_latest = (data, georef, iso)
        path = self._radar_file(iso)
        if not path.exists():
            path.write_bytes(raw)
        self._radar_prune()

    def _radar_prune(self) -> None:
        cutoff = time.time() - self.radar_retention
        for p in self.radar_archive_dir.glob("*.hdf"):
            if p.stat().st_mtime < cutoff:
                p.unlink()

    async def _radar_loop(self) -> None:
        while True:
            try:
                await self._radar_poll_once()
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                LOG.warning("radar poll failed: %s", err)
            await asyncio.sleep(self.radar_poll_seconds)

    async def get_radar_manifest(self, request: web.Request) -> web.Response:
        times = self._radar_times()
        if self._radar_latest is not None:
            latest = self._radar_latest[2]
        else:
            latest = times[-1] if times else None
        return web.json_response(
            {"zone": self.radar_zone, "times": times, "latest": latest}
        )

    async def get_radar_tile(self, request: web.Request) -> web.Response:
        z = int(request.match_info["z"])
        x = int(request.match_info["x"])
        y = int(request.match_info["y"])
        iso = request.query.get("time")
        data = georef = None
        if iso:
            path = self._radar_file(iso)
            if path.exists():
                data, georef, _ = radar.load_hdf5(path.read_bytes())
        if data is None:
            if self._radar_latest is None:
                await self._radar_poll_once()
            data, georef, iso = self._radar_latest
        key = f"radar:{iso}:{z}:{x}:{y}"
        cached = self._cache_get(key)
        if cached is not None:
            return web.Response(body=cached, headers={"Content-Type": "image/png"})
        png = radar.render_tile(data, georef, z, x, y)
        self._cache_put(key, png)
        return web.Response(body=png, headers={"Content-Type": "image/png"})


def parse_manifest(xml_bytes: bytes, dataset: str) -> dict:
    """Parse a WMS 1.3.0 GetCapabilities document into layers + time frames."""
    root = ET.fromstring(xml_bytes)

    def local(tag: str) -> str:
        return tag.split("}")[-1]

    layers: list[str] = []
    times: list[str] = []
    ref_times: list[str] = []
    for el in root.iter():
        lt = local(el.tag)
        if lt == "Layer":
            name_el = el.find("{*}Name")
            if name_el is not None and name_el.text:
                txt = name_el.text.strip()
                if txt and txt not in layers:
                    layers.append(txt)
        elif lt == "Dimension":
            name = el.get("name")
            vals = [v.strip() for v in (el.text or "").split(",") if v.strip()]
            if name == "time":
                times = vals
            elif name == "reference_time":
                ref_times = vals
    return {
        "dataset": dataset,
        "layers": layers,
        "times": times,
        "reference_times": ref_times,
    }


async def _health(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


@web.middleware
async def cors_middleware(request: web.Request, handler):
    """Allow the browser card (different origin) to read proxy responses."""
    if request.method == "OPTIONS":
        resp = web.Response()
    else:
        resp = await handler(request)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "*"
    return resp


def make_app(opts: dict) -> web.Application:
    proxy = Proxy(opts)
    app = web.Application(middlewares=[cors_middleware])
    app.router.add_get("/health", _health)
    app.router.add_get("/wms/AROME-001/GetMap", proxy.get_map)
    app.router.add_get("/wms/AROME-001/GetCapabilities", proxy.get_capabilities)
    app.router.add_get("/arome/manifest", proxy.get_manifest)
    app.router.add_get("/radar/manifest", proxy.get_radar_manifest)
    app.router.add_get("/radar/{z}/{x}/{y}.png", proxy.get_radar_tile)
    app.on_startup.append(lambda _app: proxy.start())
    app.on_cleanup.append(lambda _app: proxy.stop())
    return app


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    _opts = load_options()
    _port = int(_opts.get("port", PORT_DEFAULT))
    LOG.info(
        "CIMHex proxy starting on 0.0.0.0:%s (upstream=%s, dataset=%s)",
        _port,
        _opts.get("upstream_base", UPSTREAM_DEFAULT),
        _opts.get("arome_dataset", AROME_DATASET_DEFAULT),
    )
    web.run_app(make_app(_opts), host="0.0.0.0", port=_port)