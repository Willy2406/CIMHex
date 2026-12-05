import L from "leaflet";
import leafletCss from "leaflet/dist/leaflet.css";

/**
 * CIMHex weather map card (M5).
 *
 * Two-segment timeline: radar past-24h (rain) + AROME forecast (rain/snow/wind),
 * joined at a "now" divider, with play/pause and a layer selector.
 */

const RAIN = "TOTAL_PRECIPITATION__GROUND_OR_WATER_SURFACE";
const SNOW = "TOTAL_SNOW_PRECIPITATION__GROUND_OR_WATER_SURFACE";
const WIND = "WIND__SPECIFIC_HEIGHT_LEVEL_ABOVE_GROUND";
const LAYER_PRESETS = [
  { value: RAIN, label: "Rain" },
  { value: SNOW, label: "Snow" },
  { value: WIND, label: "Wind" },
];

class CimhexCard extends HTMLElement {
  constructor() {
    super();
    this._map = null;
    this._radarLayer = null;
    this._aromeLayer = null;
    this._frames = [];
    this._nowIndex = 0;
    this._idx = 0;
    this._layer = RAIN;
    this._timer = null;
    this._config = {};
  }

  setConfig(config) {
    if (!config) {
      throw new Error("Invalid configuration");
    }
    this._config = {
      height: 400,
      center: [46.6, 2.4],
      zoom: 6,
      layer: RAIN,
      opacity: 0.8,
      play_ms: 700,
      proxy_base: "/api/hassio_ingress/cimhex_proxy",
      ...config,
    };
    this._layer = this._config.layer;
    this._render();
  }

  getCardSize() {
    return 4;
  }

  _render() {
    if (!this.shadowRoot) {
      this.attachShadow({ mode: "open" });
    }
    const height = this._config.height;
    this.shadowRoot.innerHTML = `
      <style>${leafletCss}</style>
      <style>
        :host { display: block; font-family: sans-serif; }
        #cimhex-controls { display: flex; gap: 8px; align-items: center; padding: 6px; }
        #cimhex-controls select { flex: 0 0 auto; }
        #cimhex-slider-wrap { position: relative; flex: 1; display: flex; }
        #cimhex-slider { width: 100%; }
        #cimhex-now { position: absolute; top: -2px; width: 2px; height: 14px;
          background: #1976d2; pointer-events: none; }
        #cimhex-time { white-space: nowrap; font-size: 12px; opacity: 0.8; min-width: 130px; }
        #cimhex-play { cursor: pointer; border: 1px solid #ccc; background: #fff;
          border-radius: 4px; padding: 2px 8px; }
        #cimhex-map { height: ${height}px; width: 100%; }
        #cimhex-stage { position: relative; }
        #cimhex-msg { position: absolute; top: 8px; left: 50%; transform: translateX(-50%);
          background: rgba(255,255,255,.92); padding: 4px 10px; border-radius: 4px;
          font-size: 12px; box-shadow: 0 1px 4px rgba(0,0,0,.2); }
      </style>
      <div id="cimhex-controls" hidden>
        <select id="cimhex-layer"></select>
        <button id="cimhex-play">▶</button>
        <div id="cimhex-slider-wrap">
          <input id="cimhex-slider" type="range" min="0" value="0" />
          <div id="cimhex-now" hidden></div>
        </div>
        <span id="cimhex-time"></span>
      </div>
      <div id="cimhex-stage">
        <div id="cimhex-map"></div>
        <div id="cimhex-msg" hidden></div>
      </div>`;

    const el = this.shadowRoot.getElementById("cimhex-map");
    const map = L.map(el, {
      crs: L.CRS.EPSG4326,
      center: this._config.center,
      zoom: this._config.zoom,
    });
    this._map = map;
    // Leaflet often needs a nudge after the card is inserted into the DOM.
    requestAnimationFrame(() => map.invalidateSize());
    if (typeof ResizeObserver !== "undefined") {
      this._ro = new ResizeObserver(() => map.invalidateSize());
      this._ro.observe(el);
    }

    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution:
        "&copy; OpenStreetMap contributors &middot; Weather &copy; M&eacute;t&eacute;o-France",
    }).addTo(map);

    if (this._config.home) {
      L.circleMarker(this._config.home, {
        radius: 6,
        color: "#1976d2",
        fillOpacity: 0.9,
      }).addTo(map);
    }

    if (this._config.proxy_base) {
      this._loadManifests(this._config.proxy_base);
    }
  }

  async _loadManifests(proxy) {
    const get = async (u) => {
      const r = await fetch(u);
      if (!r.ok) throw new Error(u);
      return r.json();
    };
    let radarTimes = [];
    let aromeTimes = [];
    let available = [this._config.layer];
    try {
      const [r, a] = await Promise.all([
        get(`${proxy}/radar/manifest`).catch(() => ({ times: [] })),
        get(`${proxy}/arome/manifest`).catch(() => ({ layers: [], times: [] })),
      ]);
      radarTimes = r.times || [];
      aromeTimes = a.times || [];
      if (a.layers && a.layers.length) available = a.layers;
    } catch (err) {
      // eslint-disable-next-line no-console
      console.error("CIMHex: manifest load failed", err);
      this._setMsg("Cannot reach CIMHex proxy");
    }
    this._buildControls(proxy, available, radarTimes, aromeTimes);
  }

  _buildControls(proxy, available, radarTimes, aromeTimes) {
    const controls = this.shadowRoot.getElementById("cimhex-controls");
    const select = this.shadowRoot.getElementById("cimhex-layer");
    const slider = this.shadowRoot.getElementById("cimhex-slider");
    const nowMark = this.shadowRoot.getElementById("cimhex-now");
    const playBtn = this.shadowRoot.getElementById("cimhex-play");

    const presets = LAYER_PRESETS.filter((p) => available.includes(p.value));
    const choices = presets.length
      ? presets
      : [{ value: this._layer, label: this._layer }];
    select.innerHTML = choices
      .map((c) => `<option value="${c.value}">${c.label}</option>`)
      .join("");
    if (!choices.some((c) => c.value === this._layer)) {
      this._layer = choices[0].value;
    }
    select.value = this._layer;

    // Combined timeline: past radar frames, then forecast frames.
    this._frames = [...radarTimes, ...aromeTimes];
    this._nowIndex = radarTimes.length;
    controls.hidden = false;
    if (this._frames.length === 0) {
      this._setMsg("No weather data available");
      return;
    }
    this._setMsg(null);

    this._idx = Math.min(Math.max(this._idx, 0), this._frames.length - 1);
    slider.max = String(this._frames.length - 1);
    slider.value = String(this._idx);

    if (this._nowIndex > 0 && this._nowIndex < this._frames.length) {
      nowMark.hidden = false;
      const pct = (this._nowIndex / (this._frames.length - 1)) * 100;
      nowMark.style.left = `calc(${pct}% - 1px)`;
    } else {
      nowMark.hidden = true;
    }

    select.addEventListener("change", () => {
      this._layer = select.value;
      this._apply();
    });
    slider.addEventListener("input", () => {
      this._stop();
      this._idx = Number(slider.value);
      this._apply();
    });
    playBtn.addEventListener("click", () => {
      if (this._timer) this._stop();
      else this._start();
    });

    this._apply();
  }

  _apply() {
    if (!this._map || !this._config.proxy_base || !this._frames.length) return;
    const proxy = this._config.proxy_base;
    if (this._radarLayer) {
      this._map.removeLayer(this._radarLayer);
      this._radarLayer = null;
    }
    if (this._aromeLayer) {
      this._map.removeLayer(this._aromeLayer);
      this._aromeLayer = null;
    }

    const frame = this._frames[this._idx];
    const isPast = this._idx < this._nowIndex;
    if (isPast) {
      if (this._layer === RAIN) {
        this._radarLayer = L.tileLayer(
          `${proxy}/radar/{z}/{x}/{y}.png?time=${encodeURIComponent(frame)}`,
          { opacity: this._config.opacity }
        ).addTo(this._map);
      }
    } else {
      this._aromeLayer = L.tileLayer.wms(`${proxy}/wms/AROME-001/GetMap`, {
        layers: this._layer,
        crs: L.CRS.EPSG4326,
        transparent: true,
        format: "image/png",
        version: "1.3.0",
        opacity: this._config.opacity,
        time: frame,
      }).addTo(this._map);
    }

    const slider = this.shadowRoot.getElementById("cimhex-slider");
    const label = this.shadowRoot.getElementById("cimhex-time");
    if (slider) slider.value = String(this._idx);
    if (label) {
      const tag = isPast ? "past " : "+";
      label.textContent = `${tag}${frame.replace("T", " ").replace("Z", "")}`;
    }
  }

  _setMsg(text) {
    const m = this.shadowRoot.getElementById("cimhex-msg");
    if (!m) return;
    if (text) {
      m.textContent = text;
      m.hidden = false;
    } else {
      m.hidden = true;
    }
  }

  _start() {
    const btn = this.shadowRoot.getElementById("cimhex-play");
    if (btn) btn.textContent = "⏸";
    this._timer = setInterval(() => {
      if (!this._frames.length) return;
      this._idx = (this._idx + 1) % this._frames.length;
      this._apply();
    }, this._config.play_ms);
  }

  _stop() {
    if (this._timer) {
      clearInterval(this._timer);
      this._timer = null;
    }
    const btn = this.shadowRoot.getElementById("cimhex-play");
    if (btn) btn.textContent = "▶";
  }

  connectedCallback() {
    if (this._map) {
      this._map.invalidateSize();
    }
  }

  set hass(hass) {
    this._hass = hass;
  }
}

customElements.define("cimhex-card", CimhexCard);

window.customCards = window.customCards || [];
window.customCards.push({
  type: "cimhex-card",
  name: "CIMHex Weather Map",
  description: "AROME forecast + past rain map for France (Météo-France).",
});