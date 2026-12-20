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
  [data-entity] { cursor: pointer; }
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

/** Shared plumbing: config, entity discovery, change detection, more-info. */
class AdsbBaseCard extends HTMLElement {
  // Roles whose state changes should re-render this card
  static watch = [];
  static defaultTitle = "Aircraft";
  static extraSchema = [];
  static extraLabels = {};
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
    this.shadowRoot.querySelectorAll("[data-entity]").forEach((el) => {
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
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
        { name: "title", selector: { text: {} } },
      ],
      computeLabel: (s) => ({ device_id: "Tracker", title: "Title", ...this.extraLabels })[s.name],
      computeHelper: (s) => (s.name === "device_id"
        ? "Leave empty to use the first ADSB tracker found." : undefined),
    };
  }

  static getStubConfig(hass) {
    return { device_id: firstTrackerDevice(hass) };
  }
}

/* ----- Nearest aircraft list ------------------------------------------ */

class AdsbAircraftTrackerCard extends AdsbBaseCard {
  static watch = ["top_aircraft", "all_aircraft", "military_aircraft"];
  static extraSchema = [
    { name: "count", default: 5, selector: { number: { min: 1, max: 5, mode: "slider" } } },
    { name: "notable_first", default: true, selector: { boolean: {} } },
    PHOTO_SCHEMA(PHOTO_THUMB_OPTIONS),
  ];
  static extraLabels = { count: "Aircraft to show", notable_first: "Military and notable aircraft first", photos: "Photos" };
  static style = `
    .summary { display: flex; gap: 10px; align-items: center; color: var(--secondary-text-color); font-size: 0.9em; }
    .mil { display: inline-flex; align-items: center; gap: 4px; color: var(--error-color); font-weight: 600; }
    .mil ha-icon { --mdc-icon-size: 18px; }
    .row { display: flex; gap: 12px; align-items: center; padding: 8px 16px; }
    .row:hover { background: var(--secondary-background-color); }
    .row:last-child { padding-bottom: 14px; }
    .row ha-icon { flex: none; --mdc-icon-size: 22px; }
    .main { min-width: 0; flex: 1; }
    .line1 { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
    .ident { font-weight: 600; }
    .sub { color: var(--secondary-text-color); font-size: 0.85em; }
    .line1 .route { margin-left: auto; font-size: 0.85em; }
    .line2 { color: var(--secondary-text-color); font-size: 0.85em; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  `;

  static getStubConfig(hass) {
    return { ...super.getStubConfig(hass), count: 5, notable_first: true, photos: "thumbnail" };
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
    const rows = [];
    for (const a of shown) {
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
      rows.push(`
        <div class="row" data-entity="${esc(this._ids.top_aircraft)}">
          ${photos ? thumbOrIcon(a) : `<ha-icon class="plane" icon="mdi:airplane"></ha-icon>`}
          <div class="main">
            <div class="line1"><span class="ident">${esc(ident)}</span>${categoryIcon(a)}${sub ? `<span class="sub">${esc(sub)}</span>` : ""}${route}</div>
            <div class="line2">${facts}${desc ? ` · ${esc(desc)}` : ""}</div>
          </div>
        </div>`);
    }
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
      </ha-card>`;
  }
}

/* ----- Closest aircraft, in detail ------------------------------------- */

class AdsbClosestAircraftCard extends AdsbBaseCard {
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
    const operator = a.operator ? `<div class="sub">${esc(a.operator)}</div>` : "";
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
      <ha-card data-entity="${esc(this._ids.closest_aircraft)}">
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
      </ha-card>`;
  }
}

/* ----- Military alert --------------------------------------------------- */

class AdsbMilitaryCard extends AdsbBaseCard {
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
      rows.push(`<div class="row">${photos ? thumbOrIcon(m) : ""}<span class="ident">${esc(identOf(m))}</span>${m.alert_category !== "military" ? categoryIcon(m) : ""}<span class="facts">${facts}</span></div>`);
    }
    const count = details.military_count ?? rows.length;
    return `
      <ha-card data-entity="${esc(this._ids.military_details || this._ids.military_aircraft)}">
        <div class="state alert">
          <div class="badge"><ha-icon icon="mdi:shield-airplane"></ha-icon></div>
          <div>
            <div class="headline">${esc(count)} military aircraft detected</div>
            <div class="muted">Matched against the verified military database</div>
          </div>
        </div>
        ${rows.join("")}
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
    .ok { color: var(--success-color, #4caf50); }
  `;

  renderBody(title) {
    const all = this._state("all_aircraft")?.attributes || {};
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
    const tile = (entity, num, label, cls = "") =>
      `<div class="tile" data-entity="${esc(entity || "")}"><div class="num ${cls}">${num}</div><div class="label">${label}</div></div>`;
    return `
      <ha-card>
        <div class="header"><div class="title">${esc(title)}</div><div class="muted">${esc(age)}</div></div>
        <div class="grid">
          ${tile(this._ids.all_aircraft, esc(all.total_aircraft ?? "?"), "Tracked")}
          ${tile(this._ids.closest_aircraft, esc(closest.distance_display || "—"), "Closest")}
          ${tile(this._ids.military_details, esc(milCount), "Military", milCount ? "warn" : "")}
          ${tile(this._ids.military_database_status,
            db.database_loaded ? `<span class="ok">✓</span> ${esc(Number(db.database_size || 0).toLocaleString())}` : `<span class="warn">✗</span>`,
            "Military DB")}
          ${notable ? tile(this._ids.notable_aircraft, esc(notableCount), "Notable", notableCount ? "warn" : "") : ""}
          ${notable ? tile(this._ids.notable_aircraft,
            notableDb.database_loaded ? `<span class="ok">✓</span> ${esc(Number(notableDb.database_size || 0).toLocaleString())}` : `<span class="warn">✗</span>`,
            "Notable DB") : ""}
        </div>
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
          <span class="big">${esc(num(today.state))}</span><span class="muted">aircraft today</span>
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
];

const registerCards = () => {
  window.customCards = window.customCards || [];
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
