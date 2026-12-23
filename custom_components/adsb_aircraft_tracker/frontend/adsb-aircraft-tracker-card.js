/*
 * ADSB Aircraft Tracker dashboard cards.
 *
 * Served and auto-loaded by the integration (see __init__.py), so every card
 * here shows up in the dashboard "Add card" picker with no resource setup:
 *
 *   custom:adsb-aircraft-tracker-card   nearest aircraft list with routes
 *   custom:adsb-closest-aircraft-card   the single closest aircraft, in detail
 *   custom:adsb-military-card           all-clear / military aircraft alert
 *   custom:adsb-stats-card              tracked count, closest, military, DB
 *   custom:adsb-logbook-card            what the receiver has seen (logbook on)
 *   custom:adsb-logbook-browser-card  search the logbook (logbook on)
 *
 * Tapping an aircraft on any card opens the aircraft details dialog
 * (<adsb-aircraft-dialog>), unless the card is set to `tap: more-info`.
 *
 *   custom:adsb-radar-card              aircraft around home by bearing and distance
 *
 * Aircraft the integration has put in a category (military, or with the
 * notable-aircraft option on: air ambulance, police, government, firefighting,
 * coast guard) get that category's icon next to their callsign.
 *
 * No card hardcodes entity ids. Each finds its tracker's entities through the
 * entity registry by platform + device + translation_key, so they work on old
 * installs (whatever ids they registered), new installs, renamed entities and
 * multiple feeders alike.
 */

const DOMAIN = "adsb_aircraft_tracker";

// translation_key -> role, plus an entity_id suffix fallback for registries
// that haven't picked up translation keys yet (pre-1.6.1 entities get them on
// their first load with 1.6.1, so this only matters very briefly).
const ROLES = {
  closest_aircraft: /_closest_aircraft$/,
  top_aircraft: /_nearest_\d+_aircraft$/,
  all_aircraft: /_all_aircraft$/,
  military_aircraft: /_military_aircraft_present$/,
  military_details: /_military_aircraft_details$/,
  military_database_status: /_military_database_status$/,
  notable_aircraft: /_notable_aircraft$/,
  // Only there while the logbook option is on
  logbook_unique_today: /_unique_aircraft_today$/,
  logbook_types_seen: /_types_seen$/,
  logbook_new_types_today: /_new_types_today$/,
  logbook_record_furthest: /_record_furthest$/,
  logbook_record_lowest_overhead: /_record_lowest_overhead$/,
};

// alert_category -> [icon, name, color]
const CATEGORIES = {
  military: ["mdi:shield-airplane", "Military", "var(--error-color)"],
  ems: ["mdi:ambulance", "Air ambulance", "#e53935"],
  police: ["mdi:police-badge", "Police", "#1e88e5"],
  government: ["mdi:bank", "Government", "#8e6bbf"],
  fire: ["mdi:fire", "Firefighting", "#fb8c00"],
  coastguard: ["mdi:anchor", "Coast guard", "#00897b"],
};

const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);

const COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
const compass = (deg) => COMPASS[Math.round((((deg % 360) + 360) % 360) / 45) % 8];

// Best spoken/visible identity: callsign, then a real tail, then hex
const identOf = (a) =>
  a.flight || (a.tail && a.tail !== "Unknown" ? a.tail : null) || (a.hex ? a.hex.toUpperCase() : "Unknown");

// Altitude and speed in the units chosen in the integration options. The
// backend formats them (altitude_display / speed_display); the feet and
// knots fallback covers a backend older than this card.
const altitudeText = (a, alt) => a.altitude_display || `${alt.toLocaleString()} ft`;
const speedText = (a) => a.speed_display || `${Math.round(a.speed_kts)} kts`;

function trackerEntities(hass, deviceId) {
  const found = {};
  for (const entry of Object.values(hass.entities || {})) {
    if (entry.platform !== DOMAIN) continue;
    if (deviceId && entry.device_id !== deviceId) continue;
    for (const [role, suffix] of Object.entries(ROLES)) {
      if (found[role]) continue;
      if (entry.translation_key === role || (!entry.translation_key && suffix.test(entry.entity_id))) {
        found[role] = entry.entity_id;
      }
    }
  }
  return found;
}

function firstTrackerDevice(hass) {
  const entry = Object.values(hass.entities || {}).find(
    (e) => e.platform === DOMAIN && e.device_id
  );
  return entry ? entry.device_id : undefined;
}

const BASE_STYLE = `
  ha-card { overflow: hidden; }
  [data-entity], [data-plane] { cursor: pointer; }
  .header { display: flex; justify-content: space-between; align-items: baseline; padding: 16px 16px 8px; gap: 8px; }
  .title { font-size: 1.25em; font-weight: 500; }
  .muted { color: var(--secondary-text-color); }
  .empty { padding: 16px; color: var(--secondary-text-color); }
  ha-icon.plane { color: var(--primary-color); }
  .route { font-weight: 600; color: var(--primary-color); white-space: nowrap; }
  /* Small photo in place of the airplane icon */
  .thumb { flex: none; width: 48px; height: 32px; object-fit: cover; border-radius: 6px; background: var(--secondary-background-color); }
  /* The icon standing in for a missing photo takes the photo's width, so rows line up */
  ha-icon.nophoto { display: inline-flex; justify-content: center; width: 48px; }
  .credit { font-size: 0.75em; color: var(--secondary-text-color); }
  .credit a { color: inherit; text-decoration: none; }
  .credit a:hover { text-decoration: underline; }
  /* "Data from adsb.fi", at the foot of a card; the negative margin takes up
     the bottom padding of the block above it */
  .credit.source { padding: 0 16px 10px; text-align: right; }
  .stats + .source, .grid + .source, .state + .source { margin-top: -8px; }
  .receiver { padding: 0 16px 12px; margin-top: -6px; font-size: 0.8em; color: var(--secondary-text-color); }
  .receiver + .source { margin-top: -8px; }
  /* .row prefix: must outrank each card's own ".row ha-icon" size */
  ha-icon.cat, .row ha-icon.cat { --mdc-icon-size: 18px; flex: none; align-self: center; }
`;

// Photo options shared by the cards' visual editors
const PHOTO_SCHEMA = (options) => ({
  name: "photos",
  selector: { select: { mode: "dropdown", options } },
});
const PHOTO_THUMB_OPTIONS = [
  { value: "thumbnail", label: "Small photo next to each aircraft" },
  { value: "none", label: "No photos" },
];
const PHOTO_BANNER_OPTIONS = [
  { value: "banner", label: "Large photo above the details" },
  { value: "thumbnail", label: "Small photo next to the callsign" },
  { value: "none", label: "No photo" },
];
const photoMode = (config, fallback) => (config.photos === undefined ? fallback : String(config.photos));

// Small photo in place of the airplane icon, or the icon when there is none
const thumbOrIcon = (a) => a.photo_thumbnail
  ? `<img class="thumb" src="${esc(a.photo_thumbnail)}" alt="" loading="lazy" title="${esc(a.photo_photographer ? `Photo © ${a.photo_photographer} · planespotters.net` : "planespotters.net")}">`
  : `<ha-icon class="plane nophoto" icon="mdi:airplane"></ha-icon>`;

// Icon of the aircraft's category next to its callsign; nothing for most aircraft
const categoryIcon = (a) => {
  const cat = CATEGORIES[a.alert_category];
  return cat
    ? `<ha-icon class="cat" icon="${cat[0]}" title="${esc(cat[1])}" style="color: ${cat[2]}"></ha-icon>`
    : "";
};

// planespotters.net asks for photographer credit and a link to the photo page
const photoCredit = (a) => a.photo_link
  ? `<div class="credit"><a href="${esc(a.photo_link)}" target="_blank" rel="noopener">Photo${a.photo_photographer ? ` © ${esc(a.photo_photographer)}` : ""} · planespotters.net</a></div>`
  : "";

// adsb.fi asks for a credit with a link wherever its data is shown. The
// live sensors carry Home Assistant's attribution attribute (and the
// all-aircraft sensor data_source "adsbfi" or "merged") only while adsb.fi
// data is in the aircraft list, so nothing is added on a local feeder.
const ADSBFI_ATTRIBUTION = "Data from adsb.fi";
// The feeder's own figures (stats.json) as one quiet line under the stats
// tiles; only the ones it reports. Strong signals over 5% mean too much gain.
const receiverLine = (r) => {
  if (!r || typeof r !== "object") return "";
  const num = (v, unit) => `${esc(v)}${unit}`;
  const parts = [];
  if (r.message_rate != null) parts.push(num(r.message_rate, " msg/s"));
  if (r.signal != null) parts.push(`signal ${num(r.signal, " dBFS")}`);
  if (r.noise != null) parts.push(`noise ${num(r.noise, " dBFS")}`);
  if (r.strong_signals != null) {
    const text = `strong ${num(r.strong_signals, "%")}`;
    parts.push(r.strong_signals > 5 ? `<span class="warn">${text}</span>` : text);
  }
  if (r.gain != null) parts.push(`gain ${num(r.gain, " dB")}`);
  if (r.samples_dropped) parts.push(`<span class="warn">${num(r.samples_dropped, " samples dropped")}</span>`);
  return parts.length ? `<div class="receiver">Receiver: ${parts.join(" · ")}</div>` : "";
};

const sourceCredit = (...states) => states.some((st) =>
  ["adsbfi", "merged"].includes(st?.attributes?.data_source)
  || st?.attributes?.attribution === ADSBFI_ATTRIBUTION)
  ? `<div class="credit source"><a href="https://adsb.fi" target="_blank" rel="noopener">${ADSBFI_ATTRIBUTION}</a></div>`
  : "";

// Merged mode: true when the list holds both aircraft the user's receiver
// hears and aircraft only adsb.fi sees. Only then are the latter marked, so
// a list that is all local or all adsb.fi looks as it always did.
const isMixed = (aircraft) => aircraft.some((a) => a?.source === "adsbfi")
  && aircraft.some((a) => a?.source && a.source !== "adsbfi");
const sourceTag = (a, mixed) => (mixed && a.source === "adsbfi"
  ? `<span class="sub" title="From adsb.fi; not heard by your receiver">adsb.fi</span>`
  : "") + (a.uat ? `<span class="sub" title="Heard on 978 MHz (UAT)">UAT</span>` : "");

/** Shared plumbing: config, entity discovery, change detection, more-info. */
class AdsbBaseCard extends HTMLElement {
  // Roles whose state changes should re-render this card
  static watch = [];
  static defaultTitle = "Aircraft";
  static extraSchema = [];
  static extraLabels = {};
  static extraHelpers = {};
  // True on cards that list aircraft: adds the "tap" option to the editor
  static planeTap = false;
  // Shown when none of the watched entities exist
  static missing = "No ADSB Aircraft Tracker entities found";

  setConfig(config) {
    this._config = { ...config };
    this._lastKey = undefined;
    this._registry = undefined;
    if (this._hass) this.hass = this._hass;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._config) return;
    // hass is set on every state change; only rescan the entity registry
    // when HA hands us a new registry object
    if (hass.entities !== this._registry) {
      this._registry = hass.entities;
      this._ids = trackerEntities(hass, this._config.device_id);
      this._lastKey = undefined;
    }
    // Re-render only when one of the entities this card shows changed
    const key = this.constructor.watch
      .map((role) => hass.states[this._ids[role]]?.last_updated).join("|");
    if (key === this._lastKey) return;
    this._lastKey = key;
    this._render();
  }

  getCardSize() {
    return 3;
  }

  _state(role) {
    return this._hass.states[this._ids[role]];
  }

  _render() {
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    const title = this._config.title ?? this.constructor.defaultTitle;
    const found = this.constructor.watch.some((role) => this._ids[role]);
    const body = found
      ? this.renderBody(title)
      : `<ha-card header="${esc(title)}"><div class="empty">${this.constructor.missing}${this._config.device_id ? " for the selected tracker" : ""}.</div></ha-card>`;
    this.shadowRoot.innerHTML = `${body}<style>${BASE_STYLE}${this.constructor.style || ""}</style>`;
    // Links (photo credits) open themselves, not the entity's more-info
    this.shadowRoot.querySelectorAll("a").forEach((el) => {
      el.addEventListener("click", (ev) => ev.stopPropagation());
    });
    this.shadowRoot.querySelectorAll("[data-entity], [data-plane]").forEach((el) => {
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
        // An aircraft opens its details, unless the card is set to the entity
        if (el.dataset.plane && this._config.tap !== "more-info") {
          showAircraft(this, el.dataset.plane, el.dataset.entity);
          return;
        }
        if (!el.dataset.entity) return;
        this.dispatchEvent(new CustomEvent("hass-more-info", {
          detail: { entityId: el.dataset.entity }, bubbles: true, composed: true,
        }));
      });
    });
  }

  // Visual editor: which tracker, a title, plus any card-specific options
  static getConfigForm() {
    return {
      schema: [
        { name: "device_id", selector: { device: { integration: DOMAIN } } },
        ...this.extraSchema,
        ...(this.planeTap ? [{ name: "tap", default: "details", selector: { select: { mode: "dropdown", options: [
          { value: "details", label: "Aircraft details" },
          { value: "more-info", label: "The sensor (raw attributes)" },
        ] } } }] : []),
        { name: "title", selector: { text: {} } },
      ],
      computeLabel: (s) => ({ device_id: "Tracker", title: "Title", tap: "Tapping an aircraft opens", ...this.extraLabels })[s.name],
      computeHelper: (s) => (s.name === "device_id"
        ? "Leave empty to use the first ADSB tracker found." : this.extraHelpers[s.name]),
    };
  }

  static getStubConfig(hass) {
    return { device_id: firstTrackerDevice(hass) };
  }
}

/* ----- Nearest aircraft list ------------------------------------------ */

// One aircraft as a row: photo or icon, who it is, route, and the figures.
// Also the detail panel of the radar card.
const ROW_STYLE = `
    .row { display: flex; gap: 12px; align-items: center; padding: 8px 16px; }
    .row:hover { background: var(--secondary-background-color); }
    .row ha-icon { flex: none; --mdc-icon-size: 22px; }
    .main { min-width: 0; flex: 1; }
    .line1 { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
    .ident { font-weight: 600; }
    .sub { color: var(--secondary-text-color); font-size: 0.85em; }
    .line1 .route { margin-left: auto; font-size: 0.85em; }
    .line2 { color: var(--secondary-text-color); font-size: 0.85em; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
`;
const aircraftRow = (a, entity, photos, mixed, showOperator = true) => {
  const ident = identOf(a);
  const sub = a.tail && a.tail !== "Unknown" && a.tail !== ident ? a.tail : "";
  const alt = Number(a.altitude_ft) || 0;
  const route = a.route_origin && a.route_destination
    ? `<span class="route" title="${esc(a.route_origin_name)} → ${esc(a.route_destination_name)}">${esc(a.route_origin)} → ${esc(a.route_destination)}</span>`
    : "";
  const facts = [
    // A military or notable aircraft can lead the list with no position yet
    a.distance_display !== "Unknown" ? a.distance_display : null,
    alt ? altitudeText(a, alt) : null,
    a.speed_kts ? speedText(a) : null,
  ].filter(Boolean).map(esc).join(" · ");
  const desc = a.description && a.description !== "Unknown aircraft" ? a.description : "";
  // The registered operator or owner, on its own line so the type keeps its room
  const operator = showOperator && a.operator && a.operator !== "Unknown" ? a.operator : "";
  return `
        <div class="row" data-entity="${esc(entity)}" data-plane="${esc(a.hex || "")}">
          ${photos ? thumbOrIcon(a) : `<ha-icon class="plane" icon="mdi:airplane"></ha-icon>`}
          <div class="main">
            <div class="line1"><span class="ident">${esc(ident)}</span>${categoryIcon(a)}${sub ? `<span class="sub">${esc(sub)}</span>` : ""}${sourceTag(a, mixed)}${route}</div>
            <div class="line2">${facts}${desc ? ` · ${esc(desc)}` : ""}</div>
            ${operator ? `<div class="line2 operator">${esc(operator)}</div>` : ""}
          </div>
        </div>`;
};

class AdsbAircraftTrackerCard extends AdsbBaseCard {
  static planeTap = true;
  static watch = ["top_aircraft", "all_aircraft", "military_aircraft"];
  static extraSchema = [
    { name: "count", default: 5, selector: { number: { min: 1, max: 5, mode: "slider" } } },
    { name: "notable_first", default: true, selector: { boolean: {} } },
    { name: "operator", default: true, selector: { boolean: {} } },
    PHOTO_SCHEMA(PHOTO_THUMB_OPTIONS),
  ];
  static extraLabels = { count: "Aircraft to show", notable_first: "Military and notable aircraft first", operator: "Show the operator", photos: "Photos" };
  static style = `
    .summary { display: flex; gap: 10px; align-items: center; color: var(--secondary-text-color); font-size: 0.9em; }
    .mil { display: inline-flex; align-items: center; gap: 4px; color: var(--error-color); font-weight: 600; }
    .mil ha-icon { --mdc-icon-size: 18px; }
    ${ROW_STYLE}
    .row:last-child { padding-bottom: 14px; }
  `;

  static getStubConfig(hass) {
    return { ...super.getStubConfig(hass), count: 5, notable_first: true, operator: true, photos: "thumbnail" };
  }

  getCardSize() {
    return 2 + Math.min(this._config?.count ?? 5, 5);
  }

  renderBody(title) {
    const top = this._state("top_aircraft");
    const all = this._state("all_aircraft");
    const count = Math.max(1, Math.min(Number(this._config.count) || 5, 5));
    const photos = photoMode(this._config, "thumbnail") === "thumbnail";
    const nearest = [];
    for (let i = 1; i <= 5; i++) {
      const a = top?.attributes?.[`aircraft_${i}`];
      if (!a) break;
      nearest.push(a);
    }
    // Military and notable aircraft lead the list (nearest of them first),
    // even when they are further out than the nearest five; the rest of the
    // rows are the nearest other aircraft. Off with notable_first: false.
    let flagged = [];
    if (this._config.notable_first !== false) {
      const attrs = all?.attributes || {};
      const far = (a) => (typeof a.distance_mi === "number" ? a.distance_mi : Infinity);
      flagged = Object.keys(attrs)
        .filter((k) => /^aircraft_\d+$/.test(k) && attrs[k]?.alert_category)
        .map((k) => attrs[k])
        .sort((a, b) => far(a) - far(b));
    }
    const lead = new Set(flagged.map((a) => a.hex));
    const shown = [...flagged, ...nearest.filter((a) => !lead.has(a.hex))].slice(0, count);
    const allAttrs = all?.attributes || {};
    const mixed = isMixed([...nearest,
      ...Object.keys(allAttrs).filter((k) => /^aircraft_\d+$/.test(k)).map((k) => allAttrs[k])]);
    const rows = shown.map((a) => aircraftRow(a, this._ids.top_aircraft, photos, mixed, this._config.operator !== false));
    const total = all?.attributes?.total_aircraft;
    const milOn = this._state("military_aircraft")?.state === "on";
    return `
      <ha-card>
        <div class="header" data-entity="${esc(this._ids.all_aircraft || "")}">
          <div class="title">${esc(title)}</div>
          <div class="summary">
            ${total !== undefined ? `<span>${esc(total)} tracked</span>` : ""}
            ${milOn ? `<span class="mil"><ha-icon icon="mdi:shield-airplane"></ha-icon>Military</span>` : ""}
          </div>
        </div>
        ${rows.length ? rows.join("") : `<div class="empty">No aircraft with a known position right now.</div>`}
        ${sourceCredit(top, all)}
      </ha-card>`;
  }
}

/* ----- Closest aircraft, in detail ------------------------------------- */

class AdsbClosestAircraftCard extends AdsbBaseCard {
  static planeTap = true;
  static watch = ["closest_aircraft"];
  static defaultTitle = "Closest aircraft";
  static extraSchema = [PHOTO_SCHEMA(PHOTO_BANNER_OPTIONS)];
  static extraLabels = { photos: "Photo" };

  static getStubConfig(hass) {
    return { ...super.getStubConfig(hass), photos: "banner" };
  }
  static style = `
    .hero .thumb { width: 96px; height: 64px; }
    .hero ha-icon.nophoto { width: 96px; }
    .photo { margin: 0 16px 10px; border-radius: 12px; overflow: hidden; background: var(--secondary-background-color); }
    .photo img { display: block; width: 100%; max-height: 220px; object-fit: cover; }
    .photo .credit { padding: 4px 10px; }
    .hero { display: flex; gap: 14px; align-items: center; padding: 0 16px 8px; }
    .hero ha-icon { --mdc-icon-size: 44px; flex: none; }
    .ident { font-size: 1.6em; font-weight: 600; line-height: 1.2; display: flex; align-items: center; gap: 8px; }
    .hero .ident ha-icon.cat { --mdc-icon-size: 24px; }
    .sub { color: var(--secondary-text-color); }
    .routebox { margin: 4px 16px 8px; padding: 10px 12px; border-radius: 10px; background: var(--secondary-background-color); display: flex; align-items: center; gap: 10px; }
    .stop { flex: 1; min-width: 0; }
    .stop:last-child { text-align: right; }
    .code { font-size: 1.3em; font-weight: 700; color: var(--primary-color); }
    .city { font-size: 0.85em; color: var(--secondary-text-color); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    /* mdi:airplane points north-east; turn it to face the destination */
    .routebox > ha-icon { color: var(--secondary-text-color); transform: rotate(45deg); }
    .stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(72px, 1fr)); gap: 8px; padding: 8px 16px 16px; }
    .stat { padding: 8px 10px; border-radius: 10px; background: var(--secondary-background-color); }
    .label { font-size: 0.75em; text-transform: uppercase; letter-spacing: 0.04em; color: var(--secondary-text-color); }
    .stat { min-width: 0; }
    .value { font-size: 1em; font-weight: 600; display: flex; align-items: center; gap: 2px; white-space: nowrap; }
    .value ha-icon { --mdc-icon-size: 16px; flex: none; }
    .emergency { margin: 0 16px 8px; padding: 8px 12px; border-radius: 10px; background: var(--error-color); color: var(--text-primary-color, #fff); font-weight: 600; }
  `;

  getCardSize() {
    return 5;
  }

  renderBody(title) {
    const st = this._state("closest_aircraft");
    const a = st?.attributes || {};
    if (!st || !a.hex) {
      return `<ha-card header="${esc(title)}"><div class="empty">No aircraft with a known position right now.</div></ha-card>`;
    }
    const ident = identOf(a);
    const subParts = [a.tail && a.tail !== "Unknown" && a.tail !== ident ? a.tail : null,
      a.description && a.description !== "Unknown aircraft" ? a.description : null];
    const year = /^(19|20)\d\d$/.test(String(a.year ?? "")) ? `built ${a.year}` : "";
    const operator = a.operator || year
      ? `<div class="sub">${esc([a.operator, year].filter(Boolean).join(" · "))}</div>` : "";
    const alt = Number(a.altitude_ft) || 0;
    const vr = Number(a.vertical_rate_fpm) || 0;
    const trend = vr > 300 ? "mdi:arrow-top-right" : vr < -300 ? "mdi:arrow-bottom-right" : null;
    const heading = typeof a.heading === "number" ? a.heading : null;
    const route = a.route_origin && a.route_destination ? `
      <div class="routebox">
        <div class="stop"><div class="code">${esc(a.route_origin)}</div><div class="city">${esc(a.route_origin_name)}</div></div>
        <ha-icon icon="mdi:airplane"></ha-icon>
        <div class="stop"><div class="code">${esc(a.route_destination)}</div><div class="city">${esc(a.route_destination_name)}</div></div>
      </div>` : "";
    const emergency = a.emergency && a.emergency !== "none"
      ? `<div class="emergency">Emergency: ${esc(a.emergency)}${a.squawk ? ` (squawk ${esc(a.squawk)})` : ""}</div>` : "";
    const stat = (label, value) => `<div class="stat"><div class="label">${label}</div><div class="value">${value}</div></div>`;
    const mode = photoMode(this._config, "banner");
    const photo = mode === "banner" && a.photo_large
      ? `<div class="photo"><img src="${esc(a.photo_large)}" alt="${esc(ident)}" loading="lazy">${photoCredit(a)}</div>` : "";
    const heroIcon = mode === "thumbnail" ? thumbOrIcon(a) : `<ha-icon class="plane" icon="mdi:airplane"></ha-icon>`;
    const heroCredit = mode === "thumbnail" && a.photo_thumbnail ? photoCredit(a) : "";
    return `
      <ha-card data-entity="${esc(this._ids.closest_aircraft)}" data-plane="${esc(a.hex || "")}">
        <div class="header"><div class="title">${esc(title)}</div></div>
        ${photo}
        <div class="hero">
          ${heroIcon}
          <div>
            <div class="ident">${esc(ident)}${categoryIcon(a)}</div>
            <div class="sub">${esc([CATEGORIES[a.alert_category]?.[1], ...subParts].filter(Boolean).join(" · "))}</div>
            ${operator}${heroCredit}
          </div>
        </div>
        ${emergency}${route}
        <div class="stats">
          ${stat("Distance", esc(a.distance_display || "?"))}
          ${stat("Altitude", `${a.on_ground ? "Ground" : alt ? esc(altitudeText(a, alt)) : "?"}${trend ? `<ha-icon icon="${trend}"></ha-icon>` : ""}`)}
          ${stat("Speed", a.speed_kts ? esc(speedText(a)) : "?")}
          ${stat("Heading", heading !== null
            ? `<ha-icon icon="mdi:arrow-up" style="transform: rotate(${heading}deg)"></ha-icon>${compass(heading)}` : "?")}
        </div>
        ${sourceCredit(st)}
      </ha-card>`;
  }
}

/* ----- Military alert --------------------------------------------------- */

class AdsbMilitaryCard extends AdsbBaseCard {
  static planeTap = true;
  static watch = ["military_aircraft", "military_details"];
  static defaultTitle = "Military aircraft";
  static extraSchema = [PHOTO_SCHEMA(PHOTO_THUMB_OPTIONS)];
  static extraLabels = { photos: "Photos" };

  static getStubConfig(hass) {
    return { ...super.getStubConfig(hass), photos: "thumbnail" };
  }

  static style = `
    .row .thumb { align-self: center; }
    .state { display: flex; gap: 14px; align-items: center; padding: 16px; }
    .badge { flex: none; width: 48px; height: 48px; border-radius: 50%; display: flex; align-items: center; justify-content: center; }
    .badge ha-icon { --mdc-icon-size: 28px; }
    .clear .badge { background: rgba(var(--rgb-success-color, 76, 175, 80), 0.2); color: var(--success-color, #4caf50); }
    .alert .badge { background: rgba(var(--rgb-error-color, 244, 67, 54), 0.2); color: var(--error-color); }
    .headline { font-size: 1.15em; font-weight: 600; }
    .alert .headline { color: var(--error-color); }
    .row { display: flex; gap: 10px; align-items: baseline; padding: 6px 16px; border-top: 1px solid var(--divider-color); }
    .row ha-icon { flex: none; --mdc-icon-size: 20px; align-self: center; }
    .row:last-child { padding-bottom: 12px; }
    .ident { font-weight: 600; }
    .facts { color: var(--secondary-text-color); font-size: 0.85em; }
  `;

  renderBody(title) {
    const present = this._state("military_aircraft")?.state === "on";
    const details = this._state("military_details")?.attributes || {};
    const credit = sourceCredit(this._state("military_details"), this._state("military_aircraft"));
    const total = details.total_aircraft;
    if (!present) {
      return `
        <ha-card class="clear" data-entity="${esc(this._ids.military_details || this._ids.military_aircraft)}">
          <div class="state clear">
            <div class="badge"><ha-icon icon="mdi:shield-check"></ha-icon></div>
            <div>
              <div class="headline">${esc(title)}: all clear</div>
              <div class="muted">${total !== undefined ? `None among ${esc(total)} tracked aircraft` : "None detected"}</div>
            </div>
          </div>
          ${credit}
        </ha-card>`;
    }
    const photos = photoMode(this._config, "thumbnail") === "thumbnail";
    const rows = [];
    for (let i = 1; details[`military_${i}`]; i++) {
      const m = details[`military_${i}`];
      const alt = Number(m.altitude_ft) || 0;
      const facts = [m.description && m.description !== "Unknown aircraft" ? m.description : null,
        m.distance_display && m.distance_display !== "Unknown" ? m.distance_display : null,
        alt ? altitudeText(m, alt) : null].filter(Boolean).map(esc).join(" · ");
      rows.push(`<div class="row" data-entity="${esc(this._ids.military_details || this._ids.military_aircraft)}" data-plane="${esc(m.hex || "")}">${photos ? thumbOrIcon(m) : ""}<span class="ident">${esc(identOf(m))}</span>${m.alert_category !== "military" ? categoryIcon(m) : ""}<span class="facts">${facts}</span></div>`);
    }
    const count = details.military_count ?? rows.length;
    return `
      <ha-card data-entity="${esc(this._ids.military_details || this._ids.military_aircraft)}">
        <div class="state alert">
          <div class="badge"><ha-icon icon="mdi:shield-airplane"></ha-icon></div>
          <div>
            <div class="headline">${esc(count)} military aircraft detected</div>
            ${total !== undefined ? `<div class="muted">Among ${esc(total)} tracked aircraft</div>` : ""}
          </div>
        </div>
        ${rows.join("")}
        ${credit}
      </ha-card>`;
  }
}

/* ----- Stats tile ------------------------------------------------------- */

class AdsbStatsCard extends AdsbBaseCard {
  static watch = ["all_aircraft", "military_details", "military_database_status", "closest_aircraft", "notable_aircraft"];
  static defaultTitle = "ADS-B receiver";
  static style = `
    .grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; padding: 0 16px 16px; }
    .tile { padding: 10px 12px; border-radius: 10px; background: var(--secondary-background-color); min-width: 0; }
    .num { font-size: 1.5em; font-weight: 700; line-height: 1.2; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .label { font-size: 0.75em; text-transform: uppercase; letter-spacing: 0.04em; color: var(--secondary-text-color); }
    .warn { color: var(--error-color); }
    /* An odd tile at the end takes the whole row */
    .tile:last-child:nth-child(odd) { grid-column: span 2; }
  `;

  renderBody(title) {
    const all = this._state("all_aircraft")?.attributes || {};
    const credit = sourceCredit(this._state("all_aircraft"), this._state("closest_aircraft"));
    const mil = this._state("military_details")?.attributes || {};
    const db = this._state("military_database_status")?.attributes || {};
    const closest = this._state("closest_aircraft")?.attributes || {};
    const updated = typeof all.last_update === "number"
      ? Math.max(0, Math.round(Date.now() / 1000 - all.last_update)) : null;
    const age = updated === null ? "" : updated < 60 ? `updated ${updated}s ago` : `updated ${Math.round(updated / 60)} min ago`;
    const milCount = mil.military_count ?? 0;
    // Only there when the notable-aircraft option is on
    const notable = this._state("notable_aircraft");
    const notableCount = Number(notable?.state) || 0;
    const notableDb = notable?.attributes || {};
    // A database tile only shows when that database failed to load: a
    // healthy one is not news. (No state yet counts as healthy.)
    const dbLoaded = (attrs) => attrs.database_loaded !== false;
    const tile = (entity, num, label, cls = "") =>
      `<div class="tile" data-entity="${esc(entity || "")}"><div class="num ${cls}">${num}</div><div class="label">${label}</div></div>`;
    return `
      <ha-card>
        <div class="header"><div class="title">${esc(title)}</div><div class="muted">${esc(age)}</div></div>
        <div class="grid">
          ${tile(this._ids.all_aircraft, esc(all.total_aircraft ?? "?"), "Tracked")}
          ${tile(this._ids.closest_aircraft, esc(closest.distance_display || "—"), "Closest")}
          ${tile(this._ids.military_details, esc(milCount), "Military", milCount ? "warn" : "")}
          ${all.uat_count != null ? tile(this._ids.all_aircraft, esc(all.uat_count), "UAT") : ""}
          ${dbLoaded(db) ? "" : tile(this._ids.military_database_status, `<span class="warn">✗</span>`, "Military DB")}
          ${notable ? tile(this._ids.notable_aircraft, esc(notableCount), "Notable", notableCount ? "warn" : "") : ""}
          ${notable && !dbLoaded(notableDb) ? tile(this._ids.notable_aircraft, `<span class="warn">✗</span>`, "Notable DB") : ""}
        </div>
        ${receiverLine(all.receiver)}
        ${credit}
      </ha-card>`;
  }
}

/* ----- Logbook ---------------------------------------------------------- */

// "2026-12-18" is a local day; new Date("2026-12-18") would read it as UTC
const localDay = (iso) => {
  const [y, m, d] = String(iso).split("-").map(Number);
  return new Date(y, m - 1, d);
};

class AdsbLogbookCard extends AdsbBaseCard {
  static watch = ["logbook_unique_today", "logbook_types_seen", "logbook_new_types_today",
    "logbook_record_furthest", "logbook_record_lowest_overhead"];
  static defaultTitle = "Logbook";
  static missing = "No logbook found: turn on Logbook in the integration's CONFIGURE menu";
  static extraSchema = [
    { name: "top_types", default: 5, selector: { number: { min: 0, max: 5, mode: "slider" } } },
    { name: "latest_types", default: 5, selector: { number: { min: 0, max: 10, mode: "slider" } } },
    { name: "records", default: true, selector: { boolean: {} } },
  ];
  static extraLabels = {
    top_types: "Most common types today (0 hides them)",
    latest_types: "Newest types to list (0 hides them)",
    records: "Show the records",
  };
  static style = `
    .today { display: flex; align-items: baseline; gap: 8px; padding: 0 16px; }
    .big { font-size: 2.4em; font-weight: 700; line-height: 1.1; }
    /* Hourly bars: one per local hour, the current hour in full color */
    .bars { display: flex; align-items: flex-end; gap: 2px; height: 56px; padding: 8px 16px 0; }
    .bar { flex: 1; min-width: 0; height: 100%; display: flex; align-items: flex-end; }
    .bar i { display: block; width: 100%; border-radius: 2px 2px 0 0; background: var(--primary-color); opacity: 0.45; }
    .bar.now i { opacity: 1; }
    .bar.none i { background: var(--divider-color); opacity: 1; }
    .axis { display: flex; justify-content: space-between; padding: 2px 16px 8px; font-size: 0.75em; color: var(--secondary-text-color); }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(84px, 1fr)); gap: 8px; padding: 4px 16px 8px; }
    .tile { padding: 8px 10px; border-radius: 10px; background: var(--secondary-background-color); min-width: 0; }
    .num { font-size: 1.25em; font-weight: 700; line-height: 1.2; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .label { font-size: 0.75em; text-transform: uppercase; letter-spacing: 0.04em; color: var(--secondary-text-color); }
    .section { padding: 10px 16px 4px; font-size: 0.75em; text-transform: uppercase; letter-spacing: 0.04em; color: var(--secondary-text-color); }
    .row { display: flex; gap: 10px; align-items: baseline; padding: 4px 16px; }
    .code { flex: none; width: 3.4em; font-weight: 600; }
    .desc { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .side { flex: none; color: var(--secondary-text-color); font-size: 0.85em; white-space: nowrap; }
    .share { position: relative; }
    /* How common the type is today, behind its row */
    .share::before { content: ""; position: absolute; left: 16px; bottom: 0; height: 2px; width: calc((100% - 32px) * var(--share)); background: var(--primary-color); opacity: 0.45; border-radius: 1px; }
    .new { flex: none; padding: 0 6px; border-radius: 8px; font-size: 0.75em; font-weight: 600; background: var(--primary-color); color: var(--text-primary-color, #fff); }
    .note { padding: 4px 16px; color: var(--secondary-text-color); font-size: 0.85em; }
    .end { height: 12px; }
  `;

  static getStubConfig(hass) {
    return { ...super.getStubConfig(hass), top_types: 5, latest_types: 5, records: true };
  }

  getCardSize() {
    return 7;
  }

  _count(name, fallback, max) {
    const n = Number(this._config[name] ?? fallback);
    return Number.isFinite(n) ? Math.max(0, Math.min(Math.round(n), max)) : fallback;
  }

  // The time for today, the day for anything older
  _time(iso) {
    const when = new Date(iso);
    if (!iso || Number.isNaN(when.getTime())) return "";
    const lang = this._hass.locale?.language;
    if (new Date().toDateString() === when.toDateString()) {
      return when.toLocaleTimeString(lang, { hour: "numeric", minute: "2-digit" });
    }
    return when.toLocaleDateString(lang, { month: "short", day: "numeric", year: when.getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
  }

  _record(role, label) {
    const st = this._state(role);
    if (!st) return "";
    const known = st.state !== "unknown" && st.state !== "unavailable";
    const a = st.attributes || {};
    const who = [a.callsign || a.registration || (a.hex ? a.hex.toUpperCase() : null), a.aircraft_type]
      .filter(Boolean).join(" · ");
    const value = known
      ? `<b>${esc(Number(st.state).toLocaleString(this._hass.locale?.language))} ${esc(a.unit_of_measurement || "")}</b>`
      : `<span class="muted">none yet</span>`;
    return `<div class="row" data-entity="${esc(st.entity_id)}">
      <span class="desc">${label}: ${value}${known && who ? ` <span class="muted">${esc(who)}</span>` : ""}</span>
      <span class="side">${known ? esc(this._time(a.when)) : ""}</span></div>`;
  }

  renderBody(title) {
    const today = this._state("logbook_unique_today");
    const types = this._state("logbook_types_seen");
    if (!today || today.state === "unavailable") {
      return `<ha-card header="${esc(title)}"><div class="empty">The logbook is not ready yet.</div></ha-card>`;
    }
    const a = today.attributes || {};
    const lang = this._hass.locale?.language;
    const num = (n) => (n === null || n === undefined ? "—" : Number(n).toLocaleString(lang));

    // Hourly bars up to the current hour; the hours still to come stay empty
    const perHour = Array.isArray(a.per_hour) ? a.per_hour : [];
    const peak = Math.max(1, ...perHour);
    const hourNow = new Date().getHours();
    const hourLabel = (h) => new Date(2000, 0, 1, h).toLocaleTimeString(lang, { hour: "numeric" });
    const bars = Array.from({ length: 24 }, (_, h) => {
      const n = Number(perHour[h]) || 0;
      const cls = n ? (h === hourNow ? "bar now" : "bar") : "bar none";
      const height = n ? Math.max(6, Math.round((n / peak) * 100)) : 2;
      return `<div class="${cls}" title="${esc(hourLabel(h))}: ${esc(num(n))} aircraft"><i style="height: ${height}%"></i></div>`;
    }).join("");

    const tile = (value, label, entity) =>
      `<div class="tile" data-entity="${esc(entity || "")}"><div class="num">${value}</div><div class="label">${label}</div></div>`;
    // The day goes in the label: next to the number it is cut off on a phone
    const busiestDay = a.busiest_day
      ? ` · ${esc(localDay(a.busiest_day).toLocaleDateString(lang, { month: "short", day: "numeric" }))}` : "";
    // A type the database has no name for comes with its code as description
    const named = (t) => (t.description && t.description !== "Unknown aircraft" && t.description !== t.aircraft_type
      ? t.description : "");

    // Most common types today
    const topCount = this._count("top_types", 5, 5);
    const top = (Array.isArray(a.top_types) ? a.top_types : []).slice(0, topCount);
    const topMax = Math.max(1, ...top.map((t) => Number(t.count) || 0));
    const topRows = top.map((t) => `
      <div class="row share" style="--share: ${(Number(t.count) || 0) / topMax}">
        <span class="code">${esc(t.aircraft_type)}</span>
        <span class="desc muted">${esc(named(t))}</span>
        <span class="side">${esc(num(t.count))}</span>
      </div>`).join("");

    // Newest types, the ones announced today marked "new"
    const latestCount = this._count("latest_types", 5, 10);
    const newToday = new Set(
      (this._state("logbook_new_types_today")?.attributes?.types || []).map((t) => t.aircraft_type));
    const latest = (types?.attributes?.latest || []).slice(0, latestCount);
    const latestRows = latest.map((t) => `
      <div class="row" data-entity="${esc(types.entity_id)}">
        <span class="code">${esc(t.aircraft_type)}</span>
        <span class="desc muted">${esc(named(t) || t.registration || t.callsign || "")}</span>
        ${newToday.has(t.aircraft_type) ? `<span class="new">new</span>` : ""}
        <span class="side">${esc(this._time(t.first_seen))}</span>
      </div>`).join("");
    const baseline = types && types.attributes?.baseline_over === false
      ? `<div class="note">Still getting to know your sky: new types are announced after the first three days.</div>` : "";

    const records = this._config.records !== false
      ? this._record("logbook_record_furthest", "Furthest") + this._record("logbook_record_lowest_overhead", "Lowest overhead")
      : "";

    return `
      <ha-card>
        <div class="header">
          <div class="title">${esc(title)}</div>
          <div class="muted">${a.logging_since ? `since ${esc(localDay(a.logging_since).toLocaleDateString(lang, { month: "short", day: "numeric", year: "numeric" }))}` : ""}</div>
        </div>
        <div class="today" data-entity="${esc(today.entity_id)}">
          <span class="big">${esc(num(today.state))}</span><span class="muted">aircraft today${Number(a.uat_today) > 0 ? ` · ${esc(num(a.uat_today))} on UAT` : ""}</span>
        </div>
        <div class="bars" data-entity="${esc(today.entity_id)}">${bars}</div>
        <div class="axis"><span>${esc(hourLabel(0))}</span><span>${esc(hourLabel(6))}</span><span>${esc(hourLabel(12))}</span><span>${esc(hourLabel(18))}</span><span>${esc(hourLabel(23))}</span></div>
        <div class="grid">
          ${tile(esc(num(a.yesterday)), "Yesterday", today.entity_id)}
          ${tile(esc(num(a.last_7_days)), "7 days", today.entity_id)}
          ${tile(esc(num(a.busiest_day_count)), `Busiest${busiestDay}`, today.entity_id)}
          ${types ? tile(esc(num(types.state)), "Types seen", types.entity_id) : ""}
        </div>
        ${topRows ? `<div class="section">Most common today</div>${topRows}` : ""}
        ${latestRows ? `<div class="section">Newest types</div>${latestRows}` : ""}
        ${baseline}
        ${records ? `<div class="section">Records</div>${records}` : ""}
        <div class="end"></div>
      </ha-card>`;
  }
}

/* ----- Logbook browser -------------------------------------------------- */

// Search the logbook file through the integration's websocket command. The
// frame (search box, day, filter) is built once and only the results are
// redrawn, so typing is never interrupted by a state change.
const LOGBOOK_SEARCH = `${DOMAIN}/logbook/search`;
const BROWSER_FILTERS = [["", "All"], ["flagged", "Military & notable"], ["uat", "UAT"]];

class AdsbLogbookBrowserCard extends AdsbBaseCard {
  static watch = ["logbook_unique_today"];
  static defaultTitle = "Logbook Browser";
  static missing = "No logbook found: turn on Logbook in the integration's CONFIGURE menu";
  static extraSchema = [
    { name: "page_size", default: 10, selector: { number: { min: 5, max: 50, mode: "slider" } } },
  ];
  static extraLabels = { page_size: "Sightings per page" };
  static style = `
    .controls { display: flex; flex-wrap: wrap; gap: 8px; padding: 0 16px 8px; }
    .controls input { font: inherit; color: var(--primary-text-color); background: var(--secondary-background-color);
      border: 1px solid var(--divider-color); border-radius: 8px; padding: 6px 10px; min-width: 0; color-scheme: light dark; }
    .controls input:focus { outline: none; border-color: var(--primary-color); }
    .q { flex: 1 1 160px; }
    .day { flex: 0 1 150px; }
    .chips { display: flex; flex-wrap: wrap; gap: 6px; padding: 0 16px 8px; }
    .chip { font: inherit; font-size: 0.85em; cursor: pointer; padding: 3px 10px; border-radius: 12px;
      border: 1px solid var(--divider-color); background: none; color: var(--secondary-text-color); }
    .chip.on { background: var(--primary-color); border-color: var(--primary-color); color: var(--text-primary-color, #fff); }
    .sighting { display: flex; gap: 10px; align-items: center; padding: 6px 16px; cursor: pointer; }
    .sighting:hover { background: var(--secondary-background-color); }
    .who { flex: 1; min-width: 0; }
    .who > div { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .ident { font-weight: 600; }
    .small { font-size: 0.85em; color: var(--secondary-text-color); }
    .when { flex: none; text-align: right; font-size: 0.85em; color: var(--secondary-text-color); white-space: nowrap; }
    .tag { font-size: 0.75em; padding: 0 5px; border-radius: 6px; border: 1px solid var(--divider-color); color: var(--secondary-text-color); }
    .pager { display: flex; justify-content: space-between; align-items: center; padding: 8px 16px 14px; font-size: 0.85em; color: var(--secondary-text-color); }
    .pager button { font: inherit; cursor: pointer; padding: 3px 12px; border-radius: 8px; border: 1px solid var(--divider-color); background: none; color: var(--primary-text-color); }
    .pager button[disabled] { opacity: 0.35; cursor: default; }
    .one { padding: 0 16px 8px; font-size: 0.85em; }
    .one a { color: var(--primary-color); cursor: pointer; }
  `;

  static getStubConfig(hass) {
    return { ...super.getStubConfig(hass), page_size: 5 };
  }

  getCardSize() {
    return 8;
  }

  setConfig(config) {
    this._built = false;
    super.setConfig(config);
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._config) return;
    if (hass.entities !== this._registry) {
      this._registry = hass.entities;
      this._ids = trackerEntities(hass, this._config.device_id);
    }
    const today = hass.states[this._ids.logbook_unique_today];
    if (!today) {
      // Logbook off: the base card's "not found" message
      this._built = false;
      this._render();
      return;
    }
    if (!this._built) {
      this._build();
      this._seen = today.state;
      this._search();
    } else if (today.state !== this._seen) {
      // A new aircraft today: refresh the first page, quietly
      this._seen = today.state;
      if (!this._offset) this._search();
    }
  }

  get _pageSize() {
    const n = Number(this._config.page_size ?? 10);
    return Number.isFinite(n) ? Math.max(1, Math.min(Math.round(n), 100)) : 10;
  }

  _build() {
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._built = true;
    this._query = this._query || "";
    this._day = this._day || "";
    this._only = this._only || "";
    this._offset = 0;
    const title = this._config.title ?? this.constructor.defaultTitle;
    this.shadowRoot.innerHTML = `
      <ha-card>
        <div class="header"><div class="title">${esc(title)}</div><div class="muted count"></div></div>
        <div class="controls">
          <input class="q" type="search" placeholder="Callsign, tail, hex or type" aria-label="Search the logbook" value="${esc(this._query)}">
          <input class="day" type="date" aria-label="Day" value="${esc(this._day)}">
        </div>
        <div class="chips">${BROWSER_FILTERS.map(([value, label]) =>
          `<button class="chip${value === this._only ? " on" : ""}" data-only="${value}">${label}</button>`).join("")}</div>
        <div class="results"><div class="empty">Searching…</div></div>
      </ha-card><style>${BASE_STYLE}${this.constructor.style}</style>`;
    const root = this.shadowRoot;
    const again = () => { this._offset = 0; this._search(); };
    root.querySelector(".q").addEventListener("input", (ev) => {
      this._query = ev.target.value;
      clearTimeout(this._typing);
      this._typing = setTimeout(again, 300);
    });
    root.querySelector(".day").addEventListener("change", (ev) => { this._day = ev.target.value; again(); });
    root.querySelectorAll(".chip").forEach((chip) => chip.addEventListener("click", () => {
      this._only = chip.dataset.only;
      root.querySelectorAll(".chip").forEach((c) => c.classList.toggle("on", c === chip));
      again();
    }));
    root.querySelector(".results").addEventListener("click", (ev) => {
      const el = ev.target.closest("[data-act]");
      if (!el || el.disabled) return;
      const act = el.dataset.act;
      if (act === "prev") this._offset = Math.max(0, this._offset - this._pageSize);
      else if (act === "next") this._offset += this._pageSize;
      else if (act === "plane") {
        showAircraft(this, el.dataset.hex);
        return;
      } else {
        // Back from one airframe to everything
        this._query = "";
        this._day = "";
        this._offset = 0;
        root.querySelector(".q").value = this._query;
        root.querySelector(".day").value = "";
      }
      this._search();
    });
  }

  async _search() {
    const asked = (this._asked = (this._asked || 0) + 1);
    const msg = { type: LOGBOOK_SEARCH, query: this._query.trim().slice(0, 40), limit: this._pageSize, offset: this._offset };
    if (this._config.device_id) msg.device_id = this._config.device_id;
    if (this._day) { msg.day_from = this._day; msg.day_to = this._day; }
    if (this._only) msg.only = this._only;
    let found, error;
    try {
      found = await this._hass.callWS(msg);
    } catch (err) {
      error = err?.message || "The logbook could not be searched";
    }
    // A slower, older answer must not replace a newer one
    if (asked !== this._asked || !this._built) return;
    this._draw(found, error);
  }

  _clock(ts) {
    return new Date(ts * 1000).toLocaleTimeString(this._hass.locale?.language, { hour: "numeric", minute: "2-digit" });
  }

  _when(row) {
    const first = this._clock(row.first_seen), last = this._clock(row.last_seen);
    const times = first === last ? first : `${first} – ${last}`;
    const day = localDay(row.day);
    const today = new Date().toDateString() === day.toDateString();
    const label = today ? "Today" : day.toLocaleDateString(this._hass.locale?.language, {
      month: "short", day: "numeric", year: day.getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
    return `<div>${esc(label)}</div><div>${esc(times)}</div>`;
  }

  _row(row) {
    const tail = row.registration && row.registration !== "Unknown" ? row.registration : null;
    const ident = row.callsign || tail || row.hex.toUpperCase();
    const about = [row.callsign ? tail : null, row.type_description || row.aircraft_type].filter(Boolean).join(" · ");
    const figures = [
      row.distance_display ? `closest ${row.distance_display}` : null,
      row.altitude_display ? `lowest ${row.altitude_display}` : null,
      row.days_seen > 1 ? `seen on ${row.days_seen} days` : null,
    ].filter(Boolean).join(" · ");
    const tags = row.uat ? ' <span class="tag">UAT</span>' : "";
    return `<div class="sighting" data-act="plane" data-hex="${esc(row.hex)}">
      <div class="who">
        <div><span class="ident">${esc(ident)}</span> ${categoryIcon({ alert_category: row.category })}${tags} <span class="small">${esc(about)}</span></div>
        <div class="small">${esc(figures || row.hex.toUpperCase())}</div>
      </div>
      <div class="when">${this._when(row)}</div>
    </div>`;
  }

  _draw(found, error) {
    const root = this.shadowRoot;
    const results = root.querySelector(".results");
    const count = root.querySelector(".count");
    if (error) {
      count.textContent = "";
      results.innerHTML = `<div class="empty">${esc(error)}</div>`;
      return;
    }
    const { total, airframes, rows, offset } = found;
    const lang = this._hass.locale?.language;
    const n = (value) => Number(value).toLocaleString(lang);
    count.textContent = total ? `${n(total)} sighting${total === 1 ? "" : "s"} · ${n(airframes)} aircraft` : "";
    const filtered = this._query || this._day || this._only;
    if (!rows.length) {
      const since = found.logging_since
        ? ` Logging since ${esc(localDay(found.logging_since).toLocaleDateString(lang, { month: "short", day: "numeric", year: "numeric" }))}.` : "";
      results.innerHTML = `<div class="empty">${filtered ? "Nothing in the logbook matches." : "The logbook is empty so far."}${since}</div>`;
      return;
    }
    const one = /^~?[0-9a-f]{6}$/i.test(this._query.trim())
      ? `<div class="one"><a data-act="all">← All aircraft</a></div>` : "";
    const last = offset + rows.length;
    results.innerHTML = `${one}${rows.map((row) => this._row(row)).join("")}
      <div class="pager">
        <button data-act="prev"${offset ? "" : " disabled"}>‹ Newer</button>
        <span>${n(offset + 1)}–${n(last)} of ${n(total)}</span>
        <button data-act="next"${last < total ? "" : " disabled"}>Older ›</button>
      </div>`;
  }
}

/* ----- Polar "radar" ---------------------------------------------------- */

// Label of the display unit of distance -> units per statute mile. All the
// geometry is in statute miles (as distance_mi is); only labels use the unit.
const DISTANCE_FACTORS = { mi: 1, km: 1.60934, nm: 1 / 1.15078 };
const EARTH_RADIUS_MI = 3958.8;
const toRad = (deg) => (deg * Math.PI) / 180;
const isNum = (value) => typeof value === "number" && Number.isFinite(value);

// Great-circle distance (statute miles) and initial bearing (degrees from
// north, 0 to 360) from one point to another
const distanceBearing = (lat1, lon1, lat2, lon2) => {
  const p1 = toRad(lat1), p2 = toRad(lat2), dl = toRad(lon2 - lon1);
  const h = Math.sin((p2 - p1) / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
  const dist = 2 * EARTH_RADIUS_MI * Math.asin(Math.min(1, Math.sqrt(h)));
  const y = Math.sin(dl) * Math.cos(p2);
  const x = Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dl);
  return [dist, ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360];
};

// Distance and bearing -> x, y from the centre of the scope; north is up
const polarXY = (dist, bearing, range, radius) => {
  const r = range > 0 ? (dist / range) * radius : 0;
  const t = toRad(bearing);
  return [r * Math.sin(t), -r * Math.cos(t)];
};

// The first round number at or above a distance, for the automatic range
const RADAR_MIN_RANGE = 10;
const niceRange = (value) => {
  const wanted = Math.max(isNum(value) ? value : 0, RADAR_MIN_RANGE);
  const base = 10 ** Math.floor(Math.log10(wanted));
  for (const m of [1, 1.5, 2, 3, 4, 5, 6, 8, 10]) {
    if (m * base >= wanted - 1e-9) return m * base;
  }
  return 10 * base;
};

// Range rings: a round step that gives three or four circles, the outer one
// being the range itself. ringDistances(50) is [20, 40, 50].
const ringStep = (range) => {
  const base = 10 ** Math.floor(Math.log10(range / 4));
  for (const m of [1, 2, 2.5, 5, 10]) {
    if (range / (m * base) <= 4 + 1e-9) return m * base;
  }
  return 10 * base;
};
const ringDistances = (range) => {
  if (!(range > 0)) return [];
  const step = ringStep(range);
  const rings = [];
  // A ring too close to the edge would run into it
  for (let k = 1; k * step < range - step * 0.3; k++) rings.push(k * step);
  rings.push(range);
  return rings;
};
const shortNumber = (value) => String(Math.round(value * 10) / 10);

// Each aircraft's last positions, kept in memory only: [time (s), lat, lon].
// Aircraft that left the list are forgotten.
const TRAIL_MAX_POINTS = 40;
const TRAIL_MAX_AGE = 600;
const updateTrails = (trails, aircraft, now, maxPoints = TRAIL_MAX_POINTS, maxAge = TRAIL_MAX_AGE) => {
  const seen = new Set();
  for (const p of aircraft) {
    seen.add(p.hex);
    let points = trails.get(p.hex);
    if (!points) trails.set(p.hex, (points = []));
    const last = points[points.length - 1];
    if (!last || last[1] !== p.lat || last[2] !== p.lon) points.push([now, p.lat, p.lon]);
    // The newest point always stays, however long the aircraft has stood still
    while (points.length > 1 && (points.length > maxPoints || now - points[0][0] > maxAge)) points.shift();
  }
  for (const hex of [...trails.keys()]) {
    if (!seen.has(hex)) trails.delete(hex);
  }
  return trails;
};

// Airport outlines, from OurAirports (public domain), built by
// scripts/update-airports.sh and served by Home Assistant itself. Fetched
// once per page, by the first radar card that shows them; a failed fetch
// just means no outlines.
// Each: [ident, iata, name, lat, lon, size (2 large, 1 medium, 0 other),
//        [[lat1, lon1, lat2, lon2] per runway]]
const AIRPORTS_URL = `/${DOMAIN}/airports.json`;
let airportsPromise;
// The "?v=..." this file was loaded with, so the outlines are refreshed with it
const cardVersionQuery = () => {
  try {
    const entry = performance.getEntriesByType("resource")
      .find((e) => e.name.includes("/adsb-aircraft-tracker-card.js"));
    return entry ? new URL(entry.name).search : "";
  } catch (_err) {
    return "";
  }
};
const loadAirports = () => {
  airportsPromise ??= fetch(`${AIRPORTS_URL}${cardVersionQuery()}`)
    .then((response) => (response.ok ? response.json() : null))
    .then((data) => (Array.isArray(data?.airports) ? data.airports : null))
    .catch(() => null);
  return airportsPromise;
};

// The airports within range of home, with everything as distance and
// bearing from home, nearest first
const nearbyAirports = (airports, lat, lon, rangeMi) => {
  const band = rangeMi / 69 + 0.2; // degrees of latitude
  const near = [];
  for (const [ident, iata, name, alat, alon, size, runways] of airports) {
    if (Math.abs(alat - lat) > band) continue;
    const [dist, bearing] = distanceBearing(lat, lon, alat, alon);
    if (dist > rangeMi) continue;
    near.push({
      ident, iata, name, size, dist, bearing,
      runways: (runways || []).map((r) => [
        ...distanceBearing(lat, lon, r[0], r[1]), ...distanceBearing(lat, lon, r[2], r[3])]),
    });
  }
  return near.sort((a, b) => a.dist - b.dist);
};

// The smallest airport `size` shown when there are this many in range. An
// airport is only drawn with its label, so there are no anonymous marks.
const airportMinSize = (count) => (count <= 12 ? 0 : count <= 30 ? 1 : 2);

// The range never goes beyond 150 statute miles; these are the three zoom
// steps (near, mid, the most) in each display unit
const ZOOM_STEPS = { mi: [15, 50, 150], km: [25, 80, 240], nm: [15, 50, 130] };
// Range in the display unit: the zoom step picked on the card, else the
// card's own `range`, else the distance limit, else `auto` (far enough for
// the furthest aircraft)
const radarRange = (unit, zoom, configured, limitMi, auto) => {
  const steps = ZOOM_STEPS[unit] || ZOOM_STEPS.mi;
  const factor = DISTANCE_FACTORS[unit] || 1;
  const wanted = steps[zoom]
    || (configured > 0 ? configured : limitMi > 0 ? Math.round(limitMi * factor * 10) / 10 : auto);
  return Math.min(wanted > 0 ? wanted : steps[2], steps[2]);
};

const overlaps = (a, b) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];

// Where an aircraft's two-line label goes. Every place keeps a few pixels
// clear of the aircraft itself: right of it, left, under, over, then the
// four corners. null when every place is taken or off the scope.
const LABEL_HEIGHT = 24;
const placeLabel = (x, y, width, half, taken, force = false) => {
  const places = [
    ["start", x + 13, y - 11], ["end", x - 13, y - 11],
    ["middle", x, y + 11], ["middle", x, y - 11 - LABEL_HEIGHT],
    ["start", x + 11, y + 5], ["end", x - 11, y + 5],
    ["start", x + 11, y - 5 - LABEL_HEIGHT], ["end", x - 11, y - 5 - LABEL_HEIGHT],
  ].map(([anchor, tx, top]) => {
    const x1 = anchor === "start" ? tx : anchor === "end" ? tx - width : tx - width / 2;
    return { anchor, x: tx, y: top + 10, box: [x1, top, x1 + width, top + LABEL_HEIGHT] };
  });
  const inside = places.filter(({ box }) =>
    box[0] >= -half && box[2] <= half && box[1] >= -half && box[3] <= half);
  return inside.find(({ box }) => !taken.some((other) => overlaps(box, other)))
    || (force ? inside[0] || places[0] : null);
};

class AdsbRadarCard extends AdsbBaseCard {
  static planeTap = true;
  static watch = ["all_aircraft"];
  static defaultTitle = "Radar";
  static extraSchema = [
    { name: "range", selector: { number: { min: 0, max: 500, step: 1, mode: "box" } } },
    { name: "labels", default: 6, selector: { number: { min: 0, max: 20, mode: "slider" } } },
    { name: "trails", default: true, selector: { boolean: {} } },
    { name: "airports", default: true, selector: { boolean: {} } },
    PHOTO_SCHEMA(PHOTO_THUMB_OPTIONS),
  ];
  static extraLabels = {
    range: "Range", labels: "Aircraft to label", trails: "Trails",
    airports: "Airports and runways", photos: "Photos",
  };
  static extraHelpers = {
    range: "In your distance unit, 150 miles at most. Empty or 0: your distance limit, or far enough for the furthest aircraft.",
    labels: "The nearest aircraft get their callsign and altitude next to them.",
  };
  static style = `
    ${ROW_STYLE}
    /* Measured by the ResizeObserver, so it must be a box of the column's width */
    :host { display: block; }
    .summary { color: var(--secondary-text-color); font-size: 0.9em; }
    .scope { display: block; margin: 0 auto; -webkit-tap-highlight-color: transparent; user-select: none; }
    .disc { fill: var(--secondary-background-color); fill-opacity: 0.35; stroke: none; }
    .ring, .axis { fill: none; stroke: var(--divider-color); stroke-width: 1; }
    .axis { stroke-opacity: 0.6; }
    .ringlabel, .cardinal, .beyond { fill: var(--secondary-text-color); font-size: 9.5px; }
    /* The range, top right: tap to zoom */
    .zoom { cursor: pointer; outline: none; }
    .zoom .hit { fill: transparent; }
    .zoom .pill { fill: none; stroke: var(--divider-color); stroke-width: 1; }
    .zoom text { fill: var(--secondary-text-color); font-size: 10.5px; text-anchor: middle; dominant-baseline: central; }
    .zoom.manual .pill { stroke: var(--secondary-text-color); }
    .zoom.manual text { fill: var(--primary-text-color); }
    .zoom:focus-visible .pill { stroke: var(--primary-color); stroke-width: 1.5; }
    .cardinal { font-size: 10.5px; font-weight: 600; text-anchor: middle; dominant-baseline: central; }
    .home { fill: var(--primary-text-color); stroke: var(--card-background-color, #fff); stroke-width: 1.5; }
    .apt { fill: none; stroke: var(--secondary-text-color); stroke-opacity: 0.6; stroke-width: 1; }
    .apt line { stroke-width: 1.8; stroke-linecap: round; }
    .aptlabel { fill: var(--secondary-text-color); fill-opacity: 0.75; font-size: 9px; }
    .ac { color: var(--primary-color); cursor: pointer; outline: none; }
    .ac .hit { fill: transparent; stroke: none; }
    .ac .shape { fill: currentColor; stroke: var(--card-background-color, #fff); stroke-width: 0.8; stroke-linejoin: round; }
    .ac.hollow .shape { fill: var(--card-background-color, #fff); stroke: currentColor; stroke-width: 1.4; }
    .ac.sel .hit, .ac:focus-visible .hit { stroke: currentColor; stroke-width: 1.5; }
    .trail { fill: none; stroke: currentColor; stroke-width: 1.3; stroke-linejoin: round; stroke-linecap: round; }
    .lbl { font-size: 11px; font-weight: 600; fill: var(--primary-text-color); pointer-events: none;
      paint-order: stroke; stroke: var(--card-background-color, #fff); stroke-width: 3px; stroke-linejoin: round; }
    .lbl .alt { font-size: 9.5px; font-weight: 400; fill: var(--secondary-text-color); }
    .detail { border-top: 1px solid var(--divider-color); }
    .detail .credit { padding: 0 16px 8px; }
    .scope + .empty { padding-top: 4px; text-align: center; }
  `;

  static getStubConfig(hass) {
    return { ...super.getStubConfig(hass), labels: 6, trails: true, airports: true, photos: "thumbnail" };
  }

  getCardSize() {
    return 8;
  }

  connectedCallback() {
    if (this._resize || typeof ResizeObserver === "undefined") return;
    // The scope is drawn in real pixels, so text stays readable at any width
    this._resize = new ResizeObserver((entries) => {
      const width = Math.round(entries[0].contentRect.width);
      if (!width || Math.abs(width - (this._width || 0)) < 2) return;
      this._width = width;
      if (this._hass && this._config) this._render();
    });
    this._resize.observe(this);
  }

  disconnectedCallback() {
    this._resize?.disconnect();
    this._resize = undefined;
  }

  _render() {
    // Keyboard users keep their place when the list updates
    const focused = this.shadowRoot?.activeElement?.dataset?.hex;
    const zoomFocused = this.shadowRoot?.activeElement?.classList?.contains("zoom");
    super._render();
    const svg = this.shadowRoot.querySelector("svg.scope");
    if (!svg) return;
    const select = (hex) => {
      if (hex === this._selected) return;
      this._selected = hex;
      this._focusHex = hex;
      this._render();
    };
    // near, mid, the most, then back to the automatic (or configured) range
    const zoom = () => {
      this._zoom = this._zoom === undefined ? 0 : this._zoom >= 2 ? undefined : this._zoom + 1;
      this._render();
    };
    svg.addEventListener("click", (ev) => {
      if (ev.target.closest?.(".zoom")) {
        zoom();
        return;
      }
      select(ev.target.closest?.(".ac")?.dataset.hex);
    });
    svg.addEventListener("keydown", (ev) => {
      const hex = ev.target.closest?.(".ac")?.dataset.hex;
      if (ev.target.closest?.(".zoom")) {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          zoom();
        }
      } else if (ev.key === "Escape") {
        select(undefined);
      } else if (hex && (ev.key === "Enter" || ev.key === " ")) {
        ev.preventDefault();
        select(hex);
      }
    });
    const refocus = this._focusHex || focused;
    this._focusHex = undefined;
    if (zoomFocused) {
      svg.querySelector(".zoom")?.focus();
    } else if (refocus) {
      [...svg.querySelectorAll(".ac")].find((el) => el.dataset.hex === refocus)?.focus();
    }
  }

  // Aircraft with a position, as distance and bearing from home, nearest first
  _plotted(attrs, lat, lon) {
    const plotted = [];
    for (const key of Object.keys(attrs)) {
      if (!/^aircraft_\d+$/.test(key)) continue;
      const a = attrs[key];
      if (!a || !a.hex || !isNum(a.latitude) || !isNum(a.longitude)) continue;
      const [dist, bearing] = distanceBearing(lat, lon, a.latitude, a.longitude);
      plotted.push({ a, hex: a.hex, lat: a.latitude, lon: a.longitude, dist, bearing });
    }
    return plotted.sort((p, q) => p.dist - q.dist);
  }

  // Range in the display unit (see radarRange). The automatic one only
  // shrinks with some room to spare, so one aircraft at the edge doesn't
  // make the scale jump about; aircraft beyond the most the card shows
  // don't count.
  _range(attrs, plotted, unit, factor) {
    const most = (ZOOM_STEPS[unit] || ZOOM_STEPS.mi)[2];
    const furthest = Math.max(0, ...plotted.map((p) => p.dist * factor).filter((d) => d <= most));
    const wanted = Math.min(niceRange(furthest), most);
    if (!this._autoRange || wanted > this._autoRange || niceRange(furthest * 1.3) < this._autoRange) {
      this._autoRange = wanted;
    }
    return radarRange(unit, this._zoom, Number(this._config.range), attrs.distance_limit_mi, this._autoRange);
  }

  // Airports and runways. `labelBoxes` is where text already is (aircraft
  // labels, ring labels, N/E/S/W): an airport there is left out. Its own
  // label also keeps off the aircraft (`glyphBoxes`), and an airport whose
  // label finds no room is not drawn at all.
  _airportLayer(lat, lon, rangeMi, radius, labelBoxes, glyphBoxes) {
    if (this._config.airports === false) return "";
    if (!this._airportsAsked) {
      this._airportsAsked = true;
      loadAirports().then((airports) => {
        if (!airports) return;
        this._airports = airports;
        if (this._hass && this._config) this._render();
      });
    }
    if (!this._airports) return "";
    const key = `${lat}|${lon}|${rangeMi}`;
    if (this._nearKey !== key) {
      this._nearKey = key;
      // The larger airports get the room first, then the nearer ones
      this._near = nearbyAirports(this._airports, lat, lon, rangeMi)
        .sort((a, b) => b.size - a.size || a.dist - b.dist);
    }
    const minSize = airportMinSize(this._near.length);
    const placed = [];
    const marks = [];
    const labels = [];
    const blocked = (box, ...lists) => lists.some((list) => list.some((other) => overlaps(box, other)));
    for (const apt of this._near) {
      if (apt.size < minSize) continue;
      const [x, y] = polarXY(apt.dist, apt.bearing, rangeMi, radius);
      const lines = apt.runways.map((r) => [
        ...polarXY(r[0], r[1], rangeMi, radius), ...polarXY(r[2], r[3], rangeMi, radius)]);
      const longest = Math.max(0, ...lines.map((l) => Math.hypot(l[2] - l[0], l[3] - l[1])));
      // Runways at their true place and length once that is a few pixels
      const drawn = longest >= 5;
      const xs = drawn ? lines.flatMap((l) => [l[0], l[2]]) : [x];
      const ys = drawn ? lines.flatMap((l) => [l[1], l[3]]) : [y];
      const mark = [Math.min(...xs) - 4, Math.min(...ys) - 4, Math.max(...xs) + 4, Math.max(...ys) + 4];
      if (blocked(mark, labelBoxes, placed)) continue;
      const code = apt.iata || apt.ident;
      const width = code.length * 5.8 + 2;
      const box = [[mark[2], y + 1], [mark[0] - width, y + 1], [mark[2], y - 12], [mark[0] - width, y - 12]]
        .map(([bx, by]) => [bx, by, bx + width, by + 11])
        .find((b) => Math.max(Math.hypot(b[0], b[1]), Math.hypot(b[2], b[1]), Math.hypot(b[0], b[3]), Math.hypot(b[2], b[3])) <= radius - 2
          && !blocked(b, labelBoxes, glyphBoxes, placed));
      if (!box) continue;
      placed.push(mark, box);
      const shape = drawn
        ? lines.map((l) => `<line x1="${l[0].toFixed(1)}" y1="${l[1].toFixed(1)}" x2="${l[2].toFixed(1)}" y2="${l[3].toFixed(1)}"/>`).join("")
        : `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${apt.size ? 2.5 : 1.8}"/>`;
      marks.push(`<g><title>${esc(apt.name)} (${esc(code)})</title>${shape}</g>`);
      labels.push(`<text class="aptlabel" x="${(box[0] + 1).toFixed(1)}" y="${(box[1] + 9).toFixed(1)}">${esc(code)}</text>`);
    }
    return `<g class="apt" clip-path="url(#scope-clip)">${marks.join("")}</g>${labels.join("")}`;
  }

  renderBody(title) {
    const st = this._state("all_aircraft");
    const attrs = st?.attributes || {};
    const lat = this._hass.config?.latitude;
    const lon = this._hass.config?.longitude;
    if (!isNum(lat) || !isNum(lon)) {
      return `<ha-card header="${esc(title)}"><div class="empty">Home Assistant has no home location to draw around.</div></ha-card>`;
    }
    const plotted = this._plotted(attrs, lat, lon);
    // The unit the integration shows distances in
    const unit = attrs.distance_unit
      || (plotted.map((p) => /([a-z]+)\s*$/i.exec(p.a.distance_display || "")?.[1]).find((u) => DISTANCE_FACTORS[u]))
      || "mi";
    const factor = DISTANCE_FACTORS[unit] || 1;
    const range = this._range(attrs, plotted, unit, factor);
    const rangeMi = range / factor;
    const size = Math.max(200, Math.min(this._width || 400, 520));
    const half = size / 2;
    const radius = half - 16;
    const mixed = isMixed(plotted.map((p) => p.a));
    const inRange = plotted.filter((p) => p.dist <= rangeMi);
    for (const p of inRange) [p.x, p.y] = polarXY(p.dist, p.bearing, rangeMi, radius);
    if (this._selected && !inRange.some((p) => p.hex === this._selected)) this._selected = undefined;

    // Trails: one more point per update of the sensor
    this._trails ??= new Map();
    if (this._config.trails === false) {
      this._trails.clear();
    } else if (st && st.last_updated !== this._trailStamp) {
      this._trailStamp = st.last_updated;
      updateTrails(this._trails, plotted, Date.now() / 1000);
    }

    const colorOf = (a) => CATEGORIES[a.alert_category]?.[2];
    const style = (a) => (colorOf(a) ? ` style="color: ${colorOf(a)}"` : "");

    // Grid. The inner rings carry their distance; the range itself is the
    // button in the corner.
    const rings = ringDistances(range);
    const inner = rings.slice(0, -1);
    const cardinals = [["N", 0, -1], ["E", 1, 0], ["S", 0, 1], ["W", -1, 0]];
    const grid = [
      `<circle class="disc" r="${radius}"/>`,
      `<path class="axis" d="M0,${-radius}V${radius}M${-radius},0H${radius}"/>`,
      ...rings.map((d) => `<circle class="ring" r="${((d / range) * radius).toFixed(1)}"/>`),
      ...cardinals.map(([name, dx, dy]) =>
        `<text class="cardinal" x="${dx * (radius + 8)}" y="${dy * (radius + 8)}">${name}</text>`),
    ].join("");
    const ringLabels = inner.map((d) =>
      `<text class="ringlabel" x="4" y="${(-(d / range) * radius + 11).toFixed(1)}">${esc(shortNumber(d))}</text>`).join("");
    const rangeText = `${shortNumber(range)} ${unit}`;
    const pillWidth = rangeText.length * 6 + 14;
    const manual = this._zoom !== undefined;
    const zoomLabel = `Range ${rangeText}${manual ? "" : ", automatic"}. Change zoom`;
    const zoomButton = `<g class="zoom${manual ? " manual" : ""}" role="button" tabindex="0" aria-label="${esc(zoomLabel)}"><title>${esc(zoomLabel)}</title>`
      + `<rect class="hit" x="${half - Math.max(pillWidth + 12, 56)}" y="${-half}" width="${Math.max(pillWidth + 12, 56)}" height="36"/>`
      + `<rect class="pill" x="${half - 14 - pillWidth}" y="${-half + 4}" width="${pillWidth}" height="20" rx="10"/>`
      + `<text x="${half - 14 - pillWidth / 2}" y="${-half + 14.5}">${esc(rangeText)}</text></g>`;
    const beyond = plotted.length - inRange.length;

    // Where text and aircraft already are. Aircraft labels go first, for
    // the nearest ones and the selected one; airports take what is left.
    const glyphBoxes = [
      ...inRange.map((p) => [p.x - 9, p.y - 9, p.x + 9, p.y + 9]),
      [-6, -6, 6, 6], // home
    ];
    const labelBoxes = [
      // The ring labels, just right of the north axis
      ...inner.map((d) => {
        const y = -(d / range) * radius;
        return [0, y + 1, 8 + shortNumber(d).length * 5.6, y + 14];
      }),
      ...cardinals.map(([, dx, dy]) => [dx * (radius + 8) - 8, dy * (radius + 8) - 8, dx * (radius + 8) + 8, dy * (radius + 8) + 8]),
      [half - 16 - pillWidth, -half, half, -half + 26],
      ...(beyond > 0 ? [[-half, half - 18, -half + 120, half]] : []),
    ];
    const labelCount = Math.max(0, Math.min(Number(this._config.labels ?? 6) || 0, 20));
    const wanted = inRange.slice(0, labelCount);
    const selected = inRange.find((p) => p.hex === this._selected);
    if (selected && !wanted.includes(selected)) wanted.unshift(selected);
    const labels = [];
    for (const p of wanted) {
      const ident = identOf(p.a);
      const alt = Number(p.a.altitude_ft) || 0;
      const altText = alt ? altitudeText(p.a, alt) : "";
      const width = Math.max(ident.length * 7, altText.length * 5.4) + 4;
      const place = placeLabel(p.x, p.y, width, half, [...glyphBoxes, ...labelBoxes], p === selected);
      if (!place) continue;
      labelBoxes.push(place.box);
      labels.push(`<text class="lbl" text-anchor="${place.anchor}" x="${place.x.toFixed(1)}" y="${place.y.toFixed(1)}">${esc(ident)}${altText
        ? `<tspan class="alt" x="${place.x.toFixed(1)}" dy="11">${esc(altText)}</tspan>` : ""}</text>`);
    }

    const airports = this._airportLayer(lat, lon, rangeMi, radius, labelBoxes, glyphBoxes);

    // Trails: older parts fainter
    const trails = [];
    if (this._config.trails !== false) {
      for (const p of inRange) {
        const points = this._trails.get(p.hex);
        if (!points || points.length < 2) continue;
        const xy = points.map(([, plat, plon]) => {
          const [d, b] = distanceBearing(lat, lon, plat, plon);
          return polarXY(d, b, rangeMi, radius).map((v) => v.toFixed(1)).join(",");
        });
        // Up to three parts, the newest the strongest
        const third = Math.ceil((xy.length - 1) / 3);
        const count = Math.ceil((xy.length - 1) / third);
        const parts = [];
        for (let c = 0; c < count; c++) {
          parts.push(`<polyline class="trail" stroke-opacity="${[0.15, 0.3, 0.5][3 - count + c]}" points="${xy.slice(c * third, (c + 1) * third + 1).join(" ")}"/>`);
        }
        trails.push(`<g${style(p.a) || ` style="color: var(--primary-color)"`}>${parts.join("")}</g>`);
      }
    }

    // Aircraft, furthest first so the nearest are on top
    const glyphs = [];
    for (let i = inRange.length - 1; i >= 0; i--) {
      const p = inRange[i];
      const a = p.a;
      const ident = identOf(a);
      const alt = Number(a.altitude_ft) || 0;
      const about = [ident,
        CATEGORIES[a.alert_category]?.[1],
        a.distance_display && a.distance_display !== "Unknown" ? `${a.distance_display} ${compass(p.bearing)}` : compass(p.bearing),
        alt ? altitudeText(a, alt) : null,
        mixed && a.source === "adsbfi" ? "from adsb.fi" : null].filter(Boolean).join(", ");
      const cls = ["ac", mixed && a.source === "adsbfi" ? "hollow" : "", p.hex === this._selected ? "sel" : ""].filter(Boolean).join(" ");
      const shape = isNum(a.heading)
        ? `<path class="shape" transform="rotate(${(((a.heading % 360) + 360) % 360).toFixed(0)})" d="M0,-7L5,5.5L0,2.5L-5,5.5Z"/>`
        : `<circle class="shape" r="3.5"/>`;
      glyphs.push(`<g class="${cls}" data-hex="${esc(p.hex)}" tabindex="0" role="button" aria-label="${esc(about)}" aria-pressed="${p.hex === this._selected}" transform="translate(${p.x.toFixed(1)},${p.y.toFixed(1)})"${style(a)}><title>${esc(about)}</title><circle class="hit" r="11"/>${shape}</g>`);
    }

    const photos = photoMode(this._config, "thumbnail") === "thumbnail";
    const detail = selected ? `
        <div class="detail">
          ${aircraftRow(selected.a, this._ids.all_aircraft, photos, mixed)}
          ${photos && selected.a.photo_thumbnail ? photoCredit(selected.a) : ""}
        </div>` : "";
    const total = attrs.total_aircraft;
    return `
      <ha-card>
        <div class="header">
          <div class="title">${esc(title)}</div>
          <div class="summary">${total !== undefined ? `${esc(total)} tracked` : ""}</div>
        </div>
        <svg class="scope" width="${size}" height="${size}" viewBox="${-half} ${-half} ${size} ${size}" role="group" aria-label="${esc(`Aircraft around home, out to ${rangeText}`)}">
          <defs><clipPath id="scope-clip"><circle r="${radius}"/></clipPath></defs>
          ${grid}
          ${airports}
          ${ringLabels}
          <g clip-path="url(#scope-clip)">${trails.join("")}</g>
          <circle class="home" r="3.5"><title>Home</title></circle>
          ${glyphs.join("")}
          ${labels.join("")}
          ${zoomButton}
          ${beyond > 0 ? `<text class="beyond" x="${-half + 6}" y="${half - 6}">+${beyond} beyond ${esc(rangeText)}</text>` : ""}
        </svg>
        ${inRange.length ? "" : `<div class="empty">No aircraft with a known position right now.</div>`}
        ${detail}
        ${sourceCredit(st)}
      </ha-card>`;
  }
}

/* ----- Aircraft details dialog ------------------------------------------ */

// One aircraft in full, opened by tapping it on any card: as tracked now, or
// put together from the aircraft database and the logbook when it is not in
// range. Lives on the page (not in a card) so it can cover the dashboard.
const AIRCRAFT_DETAILS = `${DOMAIN}/aircraft/details`;
const SOURCE_NAMES = { local: "Your receiver", adsbfi: "adsb.fi" };

class AdsbAircraftDialog extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._onKey = (ev) => { if (ev.key === "Escape") this.close(); };
  }

  open({ hass, hex, deviceId, entity }) {
    this._hass = hass;
    this._entity = entity;
    this._returnFocus = document.activeElement;
    this._asked = (this._asked || 0) + 1;
    const asked = this._asked;
    this._draw(null, hex);
    document.addEventListener("keydown", this._onKey);
    const msg = { type: AIRCRAFT_DETAILS, hex };
    if (deviceId) msg.device_id = deviceId;
    hass.callWS(msg).then(
      (found) => { if (asked === this._asked && this.isConnected) this._draw(found, hex); },
      (err) => { if (asked === this._asked && this.isConnected) this._draw(null, hex, err?.message || "Could not load this aircraft"); },
    );
  }

  close() {
    document.removeEventListener("keydown", this._onKey);
    this._asked = (this._asked || 0) + 1;
    this.remove();
    this._returnFocus?.focus?.();
  }

  _date(value, withYear = false) {
    const day = typeof value === "number" ? new Date(value * 1000) : localDay(value);
    const lang = this._hass.locale?.language;
    if (new Date().toDateString() === day.toDateString()) return "today";
    return day.toLocaleDateString(lang, { month: "short", day: "numeric",
      year: withYear || day.getFullYear() !== new Date().getFullYear() ? "numeric" : undefined });
  }

  _clock(ts) {
    return new Date(ts * 1000).toLocaleTimeString(this._hass.locale?.language, { hour: "numeric", minute: "2-digit" });
  }

  _body(found) {
    const a = found.aircraft;
    const ident = identOf(a);
    const hexText = String(a.hex || "").toUpperCase();
    const tail = a.tail && a.tail !== "Unknown" ? a.tail : null;
    const cat = CATEGORIES[a.alert_category];
    const year = /^(19|20)\d\d$/.test(String(a.year ?? "")) ? `built ${a.year}` : null;
    const type = [a.description && a.description !== "Unknown aircraft" ? a.description : null,
      a.aircraft_type && !(a.description || "").includes(a.aircraft_type) ? a.aircraft_type : null, year]
      .filter(Boolean).join(" · ");
    const known = (value) => value && value !== "Unknown";
    const fact = (label, value) => (value ? `<div class="fact"><span class="label">${label}</span><span>${value}</span></div>` : "");
    const who = [
      fact("Operator", known(a.operator) ? esc(a.operator) : ""),
      fact("Registered owner", known(a.owner) && a.owner !== a.operator ? esc(a.owner) : ""),
      fact("Category", cat ? `<ha-icon icon="${cat[0]}" style="color: ${cat[2]}"></ha-icon> ${esc(cat[1])}` : ""),
    ].join("");
    const route = a.route_origin && a.route_destination ? `
      <div class="routebox">
        <div class="stop"><div class="code">${esc(a.route_origin)}</div><div class="city">${esc(a.route_origin_name)}</div></div>
        <ha-icon icon="mdi:airplane"></ha-icon>
        <div class="stop"><div class="code">${esc(a.route_destination)}</div><div class="city">${esc(a.route_destination_name)}</div></div>
      </div>` : "";

    let now;
    if (found.tracked) {
      const alt = Number(a.altitude_ft) || 0;
      const vr = Number(a.vertical_rate_fpm) || 0;
      const trend = vr > 300 ? ` <ha-icon icon="mdi:arrow-top-right"></ha-icon>` : vr < -300 ? ` <ha-icon icon="mdi:arrow-bottom-right"></ha-icon>` : "";
      const heading = typeof a.heading === "number" ? `${Math.round(a.heading)}° ${compass(a.heading)}` : "";
      const stat = (label, value) => (value ? `<div class="stat"><div class="label">${label}</div><div class="value">${value}</div></div>` : "");
      const heard = [a.uat ? "UAT (978 MHz)" : null, SOURCE_NAMES[a.source] || null,
        a.position_derived ? "position from MLAT or TIS-B" : null].filter(Boolean).join(" · ");
      const emergency = a.emergency && a.emergency !== "none"
        ? `<div class="emergency">Emergency: ${esc(a.emergency)}</div>` : "";
      now = `${emergency}<div class="stats">
          ${stat("Distance", a.distance_display !== "Unknown" ? `${esc(a.distance_display)}${typeof a.direction === "number" ? ` ${compass(a.direction)}` : ""}` : "")}
          ${stat("Altitude", a.on_ground ? "Ground" : alt ? `${esc(altitudeText(a, alt))}${trend}` : "")}
          ${stat("Speed", a.speed_kts ? esc(speedText(a)) : "")}
          ${stat("Heading", heading)}
          ${stat("Squawk", a.squawk ? esc(a.squawk) : "")}
        </div>${heard ? `<div class="small pad">Heard by: ${esc(heard)}</div>` : ""}`;
    } else {
      now = `<div class="note">Not in range right now.</div>`;
    }

    let history = "";
    const h = found.history;
    if (h) {
      const totals = [
        `Seen on <b>${esc(h.days_seen)}</b> day${h.days_seen === 1 ? "" : "s"}`,
        `first ${esc(this._date(h.first_seen, true))}`,
        h.distance_display && h.distance_display !== "Unknown" ? `closest ${esc(h.distance_display)}` : null,
        h.altitude_display && h.altitude_display !== "Unknown" ? `lowest ${esc(h.altitude_display)}` : null,
      ].filter(Boolean).join(" · ");
      const days = h.days.map((d) => {
        const first = this._clock(d.first_seen), last = this._clock(d.last_seen);
        return `<div class="day"><span class="when">${esc(this._date(d.day))}</span><span class="call">${esc(d.callsign || "")}</span><span class="small">${esc(first === last ? first : `${first} – ${last}`)}</span></div>`;
      }).join("");
      const more = h.days_seen > h.days.length ? `<div class="small pad">and ${esc(h.days_seen - h.days.length)} earlier day${h.days_seen - h.days.length === 1 ? "" : "s"}</div>` : "";
      history = `<div class="section">In your logbook</div><div class="pad">${totals}</div>${days}${more}`;
    } else if (found.logbook) {
      history = `<div class="section">In your logbook</div><div class="small pad">Not logged yet.</div>`;
    }

    const links = [
      found.link ? `<a href="${esc(found.link)}" target="_blank" rel="noopener noreferrer">Open on the map</a>` : null,
      this._entity ? `<a class="entity" href="#">Sensor attributes</a>` : null,
    ].filter(Boolean).join("");
    const credit = a.source === "adsbfi" || a.position_source === "adsbfi"
      ? `<div class="small pad"><a href="https://adsb.fi" target="_blank" rel="noopener noreferrer">${ADSBFI_ATTRIBUTION}</a></div>` : "";
    return `
      ${a.photo_large ? `<div class="photo"><img src="${esc(a.photo_large)}" alt="${esc(ident)}">${photoCredit(a)}</div>` : ""}
      <div class="head">
        <div>
          <div class="ident" id="adsb-dialog-title">${esc(ident)}</div>
          <div class="small">${esc([tail && tail !== ident ? tail : null, hexText !== ident ? hexText : null].filter(Boolean).join(" · "))}</div>
        </div>
      </div>
      ${type ? `<div class="pad">${esc(type)}</div>` : ""}
      ${who}${route}${now}${history}${credit}
      ${links ? `<div class="links">${links}</div>` : ""}`;
  }

  _draw(found, hex, error) {
    const body = found ? this._body(found)
      : `<div class="head"><div class="ident" id="adsb-dialog-title">${esc(String(hex).toUpperCase())}</div></div>
         <div class="note">${error ? esc(error) : "Loading…"}</div>`;
    this.shadowRoot.innerHTML = `
      <div class="backdrop">
        <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="adsb-dialog-title">
          <button class="close" aria-label="Close"><ha-icon icon="mdi:close"></ha-icon></button>
          ${body}
        </div>
      </div><style>${BASE_STYLE}${AdsbAircraftDialog.style}</style>`;
    const root = this.shadowRoot;
    root.querySelector(".backdrop").addEventListener("click", (ev) => {
      if (ev.target.classList.contains("backdrop")) this.close();
    });
    root.querySelector(".close").addEventListener("click", () => this.close());
    root.querySelector("a.entity")?.addEventListener("click", (ev) => {
      ev.preventDefault();
      const entityId = this._entity;
      this.close();
      document.querySelector("home-assistant")?.dispatchEvent(new CustomEvent("hass-more-info", {
        detail: { entityId }, bubbles: true, composed: true,
      }));
    });
    root.querySelector(".close").focus();
  }
}

AdsbAircraftDialog.style = `
  :host { position: fixed; inset: 0; z-index: 120; color: var(--primary-text-color); font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif); font-size: 14px; line-height: 1.4; }
  .backdrop { position: absolute; inset: 0; background: rgba(0, 0, 0, 0.6); display: flex; align-items: center; justify-content: center; padding: 16px; box-sizing: border-box; }
  .sheet { position: relative; width: 100%; max-width: 440px; max-height: 100%; overflow-y: auto; background: var(--card-background-color, var(--primary-background-color)); border-radius: var(--ha-card-border-radius, 12px); box-shadow: 0 8px 32px rgba(0, 0, 0, 0.5); padding-bottom: 12px; }
  .close { position: absolute; top: 8px; right: 8px; z-index: 1; width: 36px; height: 36px; border: none; border-radius: 50%; cursor: pointer; background: rgba(0, 0, 0, 0.45); color: #fff; display: flex; align-items: center; justify-content: center; }
  .close:focus-visible { outline: 2px solid var(--primary-color); }
  .photo img { display: block; width: 100%; max-height: 260px; object-fit: cover; }
  .photo .credit { padding: 4px 16px 0; }
  .head { padding: 14px 56px 2px 16px; }
  .ident { font-size: 1.7em; font-weight: 700; line-height: 1.2; }
  .small { font-size: 0.85em; color: var(--secondary-text-color); }
  .pad { padding: 2px 16px; }
  .note { padding: 12px 16px; color: var(--secondary-text-color); }
  .fact { display: flex; justify-content: space-between; gap: 16px; padding: 3px 16px; }
  .fact .label, .stat .label { color: var(--secondary-text-color); }
  .fact span:last-child { text-align: right; }
  .fact ha-icon { --mdc-icon-size: 18px; }
  .routebox { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin: 10px 16px 4px; padding: 10px 14px; border-radius: 10px; background: var(--secondary-background-color); }
  .routebox ha-icon { color: var(--primary-color); transform: rotate(90deg); }
  .stop { min-width: 0; }
  .stop:last-child { text-align: right; }
  .code { font-size: 1.3em; font-weight: 700; }
  .city { font-size: 0.85em; color: var(--secondary-text-color); }
  .stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(110px, 1fr)); gap: 8px; padding: 10px 16px 6px; }
  .stat { padding: 8px 10px; border-radius: 10px; background: var(--secondary-background-color); }
  .stat .label { font-size: 0.75em; text-transform: uppercase; letter-spacing: 0.04em; }
  .stat .value { font-size: 1.15em; font-weight: 600; }
  .stat ha-icon { --mdc-icon-size: 16px; }
  .emergency { margin: 8px 16px 0; padding: 8px 12px; border-radius: 10px; background: var(--error-color); color: #fff; font-weight: 600; }
  .section { padding: 12px 16px 2px; font-size: 0.75em; text-transform: uppercase; letter-spacing: 0.04em; color: var(--secondary-text-color); }
  .day { display: flex; gap: 10px; align-items: baseline; padding: 2px 16px; }
  .day .when { flex: none; width: 5.5em; }
  .day .call { flex: 1; min-width: 0; font-weight: 600; }
  .links { display: flex; flex-wrap: wrap; gap: 16px; padding: 12px 16px 4px; }
  .links a, .pad a { color: var(--primary-color); text-decoration: none; }
  .links a:hover { text-decoration: underline; }
`;

// Open the details of one aircraft from a card
const showAircraft = (card, hex, entity) => {
  document.querySelector("adsb-aircraft-dialog")?.remove();
  const dialog = document.createElement("adsb-aircraft-dialog");
  document.body.appendChild(dialog);
  dialog.open({ hass: card._hass, hex, deviceId: card._config?.device_id, entity });
};

/* ----- Registration ----------------------------------------------------- */

const CARDS = [
  ["adsb-aircraft-tracker-card", AdsbAircraftTrackerCard, "ADSB Aircraft Tracker",
    "Nearest aircraft with photo thumbnails, routes, altitude and speed, plus military and notable-aircraft icons."],
  ["adsb-closest-aircraft-card", AdsbClosestAircraftCard, "ADSB Closest Aircraft",
    "The closest aircraft in detail: photo, type, operator, route, altitude trend and heading."],
  ["adsb-military-card", AdsbMilitaryCard, "ADSB Military Alert",
    "All-clear when quiet; lists military aircraft, with photos, when any are detected."],
  ["adsb-stats-card", AdsbStatsCard, "ADSB Stats",
    "Tracked aircraft, closest distance, military count and database health."],
  ["adsb-logbook-card", AdsbLogbookCard, "ADSB Logbook",
    "What your receiver has seen: unique aircraft today by the hour, most common and newest types, and your records. Needs the logbook turned on."],
  ["adsb-logbook-browser-card", AdsbLogbookBrowserCard, "ADSB Logbook Browser",
    "Search everything your receiver has logged by callsign, tail, hex or type, day by day. Tap an aircraft for every day it was seen. Needs the logbook turned on."],
  ["adsb-radar-card", AdsbRadarCard, "ADSB Radar",
    "Aircraft around your home by bearing and distance, with range rings, trails and nearby airports. Tap one for details."],
];

const registerCards = () => {
  window.customCards = window.customCards || [];
  if (!window.customElements.get("adsb-aircraft-dialog")) {
    window.customElements.define("adsb-aircraft-dialog", AdsbAircraftDialog);
  }
  for (const [type, cls, name, description] of CARDS) {
    if (window.customElements.get(type)) continue;
    window.customElements.define(type, cls);
    window.customCards.push({
      type, name, description, preview: true,
      documentationURL: "https://github.com/hook-365/adsb-aircraft-tracker",
    });
  }
};

// HA's app bundle swaps window.customElements for a scoped-registry polyfill.
// Anything defined before the swap is invisible to HA ("Custom element not
// found"), and extra modules load in parallel with the app, so wait for HA to
// define <home-assistant> — the swap has happened by then.
if (window.customElements.get("home-assistant")) {
  registerCards();
} else {
  window.customElements.whenDefined("home-assistant").then(registerCards);
}
