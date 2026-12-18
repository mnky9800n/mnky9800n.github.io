(() => {
  "use strict";

  const isPreview = new URLSearchParams(window.location.search).get("preview") === "1";
  if (isPreview) {
    document.body.classList.add("is-preview");
  }

  const US_CENTER = isPreview ? [37.2, -96.5] : [38.5, -99.0];
  const US_ZOOM = 4;

  const STATUS_COLORS = {
    Open: "#EC2D55",
    Closed: "#0096C7",
    Other: "#F59E0B",
  };

  const PRECISION_NOTES = {
    zip: "Mapped to ZIP code area",
    city: "Mapped to city center",
    county: "Mapped to county center",
    state: "Approximate state location only",
  };

  const SKULL_SVG =
    '<svg viewBox="0 0 24 24" aria-hidden="true">' +
    '<path d="M12 2.5C6.8 2.5 3.5 6 3.5 10.7c0 2.6 1.2 4.8 3.2 6.1v2.7c0 .8.6 1.5 1.5 1.5h7.6c.9 0 1.5-.7 1.5-1.5v-2.7c2-1.3 3.2-3.5 3.2-6.1C20.5 6 17.2 2.5 12 2.5z" fill="#FFFFFF"/>' +
    '<circle cx="8.9" cy="11.2" r="2.05" fill="#2E1065"/>' +
    '<circle cx="15.1" cy="11.2" r="2.05" fill="#2E1065"/>' +
    '<path d="M12 13.6l-1.15 2.2h2.3L12 13.6z" fill="#2E1065"/>' +
    '<path d="M9.4 18.2v2.8M12 18.2v2.8M14.6 18.2v2.8" stroke="#2E1065" stroke-width="1.4" stroke-linecap="round"/>' +
    "</svg>";

  const STATE_LABELS = {
    AL: "Alabama", AK: "Alaska", AZ: "Arizona", AR: "Arkansas", CA: "California",
    CO: "Colorado", CT: "Connecticut", DE: "Delaware", DC: "District of Columbia",
    FL: "Florida", GA: "Georgia", HI: "Hawaii", ID: "Idaho", IL: "Illinois",
    IN: "Indiana", IA: "Iowa", KS: "Kansas", KY: "Kentucky", LA: "Louisiana",
    ME: "Maine", MD: "Maryland", MA: "Massachusetts", MI: "Michigan", MN: "Minnesota",
    MS: "Mississippi", MO: "Missouri", MT: "Montana", NE: "Nebraska", NV: "Nevada",
    NH: "New Hampshire", NJ: "New Jersey", NM: "New Mexico", NY: "New York",
    NC: "North Carolina", ND: "North Dakota", OH: "Ohio", OK: "Oklahoma",
    OR: "Oregon", PA: "Pennsylvania", PR: "Puerto Rico", RI: "Rhode Island",
    SC: "South Carolina", SD: "South Dakota", TN: "Tennessee", TX: "Texas",
    UT: "Utah", VT: "Vermont", VA: "Virginia", VI: "US Virgin Islands",
    WA: "Washington", WV: "West Virginia", WI: "Wisconsin", WY: "Wyoming",
  };

  const map = L.map("map", {
    center: US_CENTER,
    zoom: US_ZOOM,
    minZoom: 3,
    maxZoom: 16,
    preferCanvas: true,
    zoomControl: false,
  });

  L.control.zoom({ position: "bottomright" }).addTo(map);

  L.tileLayer(
    "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
    {
      attribution: "Tiles &copy; Esri, DeLorme, NAVTEQ",
      maxZoom: 16,
    }
  ).addTo(map);

  L.tileLayer(
    "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
    {
      maxZoom: 16,
      zIndex: 2,
    }
  ).addTo(map);

  const canvasRenderer = L.canvas({ padding: 0.5 });
  const markerLayer = L.layerGroup().addTo(map);

  const dom = {
    panel: document.getElementById("controls"),
    panelToggle: document.getElementById("panel-toggle"),
    aboutBox: document.getElementById("about-box"),
    aboutBody: document.getElementById("about-body"),
    aboutCloseBtn: document.getElementById("about-close-btn"),
    aboutMobileToggle: document.getElementById("about-mobile-toggle"),
    aboutTotal: document.getElementById("about-total"),
    aboutDeaths: document.getElementById("about-deaths"),
    summary: document.getElementById("summary"),
    search: document.getElementById("search-input"),
    stateSelect: document.getElementById("state-select"),
    typeSelect: document.getElementById("type-select"),
    deathsOnly: document.getElementById("deaths-only"),
    hideStateOnly: document.getElementById("hide-state-only"),
    resetBtn: document.getElementById("reset-btn"),
    fitUsBtn: document.getElementById("fit-us-btn"),
    attribution: document.getElementById("attribution"),
    errorBanner: document.getElementById("error-banner"),
    countOpen: document.getElementById("count-open"),
    countClosed: document.getElementById("count-closed"),
    countOther: document.getElementById("count-other"),
    countDeaths: document.getElementById("count-deaths"),
    statusCheckboxes: Array.from(document.querySelectorAll(".status-pills input")),
  };

  let allFacilities = [];
  let datasetMeta = null;
  let visibleCircleMarkers = [];
  let visibleSkullMarkers = [];

  function statusBucket(status) {
    if (status === "Open") return "Open";
    if (status === "Closed") return "Closed";
    return "Other";
  }

  function markerRadiusForZoom(zoom) {
    if (zoom <= 4) return 3.6;
    if (zoom <= 6) return 4.6;
    if (zoom <= 8) return 5.6;
    if (zoom <= 11) return 6.6;
    return 7.8;
  }

  function skullSizeForZoom(zoom) {
    if (zoom <= 4) return 17;
    if (zoom <= 6) return 20;
    if (zoom <= 8) return 23;
    return 26;
  }

  function createSkullIcon(bucket, size) {
    const cls =
      bucket === "Open"
        ? "skull-badge-open"
        : bucket === "Closed"
          ? "skull-badge-closed"
          : "skull-badge-other";
    return L.divIcon({
      className: "skull-marker-wrap",
      html: `<div class="skull-badge ${cls}">${SKULL_SVG}</div>`,
      iconSize: [size, size],
      iconAnchor: [size / 2, size / 2],
      popupAnchor: [0, -size / 2],
    });
  }

  function escapeHtml(value) {
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatYears(f) {
    if (f.y1 && f.y2) return `${f.y1} to ${f.y2}`;
    if (f.y1) return f.s === "Open" ? `${f.y1} to present` : `Opened ${f.y1}`;
    if (f.y2) return `Closed ${f.y2}`;
    return "";
  }

  function buildPopupHtml(f) {
    const bucket = statusBucket(f.s);
    const badgeClass =
      bucket === "Open"
        ? "popup-badge-open"
        : bucket === "Closed"
          ? "popup-badge-closed"
          : "popup-badge-other";

    const rows = [];
    if (f.t) rows.push(["Type", f.t]);
    if (f.a) rows.push(["Location", f.a]);
    else if (f.st) rows.push(["State", STATE_LABELS[f.st] || f.st]);

    const years = formatYears(f);
    if (years) rows.push(["Years", years]);
    if (f.op && f.op.length) rows.push(["Operator", f.op.join(", ")]);
    if (f.fn && f.fn.length) rows.push(["Funding", f.fn.join(", ")]);

    const akaHtml =
      f.aka && f.aka.length
        ? `<p class="popup-aka">Also known as ${escapeHtml(f.aka.join(", "))}</p>`
        : "";

    const rowsHtml = rows
      .map(([k, v]) => `<dt>${escapeHtml(k)}</dt><dd>${escapeHtml(v)}</dd>`)
      .join("");

    const precNote = PRECISION_NOTES[f.p]
      ? `<p class="popup-precision">${escapeHtml(PRECISION_NOTES[f.p])}</p>`
      : "";

    let deathsHtml = "";
    if (f.d) {
      const heading =
        f.d > 1
          ? `${f.d} documented student deaths`
          : "Documented student death";
      const srcLine =
        f.ds && f.ds.length
          ? `<p class="popup-deaths-sources">Sources: ${escapeHtml(f.ds.join(", "))}</p>`
          : "";
      const notesList =
        f.dn && f.dn.length
          ? `<ul class="popup-deaths-list">${f.dn
              .map((note) => `<li>${escapeHtml(note)}</li>`)
              .join("")}</ul>`
          : "";
      deathsHtml = `
        <div class="popup-deaths">
          <p class="popup-deaths-head">
            <span class="skull-swatch" aria-hidden="true">${SKULL_SVG}</span>
            <span>${escapeHtml(heading)}</span>
          </p>
          ${srcLine}
          ${notesList}
        </div>
      `;
    }

    const links = [];
    if (f.u) {
      links.push(
        `<a class="popup-link" href="${escapeHtml(f.u)}" target="_blank" rel="noopener">Kids Over Profits record</a>`
      );
    }
    if (f.ds && f.ds.includes("Unsilenced")) {
      links.push(
        `<a class="popup-link" href="https://www.unsilenced.org/facility-deaths/" target="_blank" rel="noopener">Unsilenced memorial</a>`
      );
    }
    const linksHtml = links.length ? `<div class="popup-links">${links.join("")}</div>` : "";

    return `
      <div class="popup-head">
        <h2 class="popup-title">${escapeHtml(f.n)}</h2>
        <span class="popup-badge ${badgeClass}">${escapeHtml(f.s)}</span>
      </div>
      ${akaHtml}
      <dl class="popup-meta">${rowsHtml}</dl>
      ${deathsHtml}
      ${precNote}
      ${linksHtml}
    `;
  }

  function populateDropdowns(facilities) {
    const stateCounts = new Map();
    const typeCounts = new Map();

    for (const f of facilities) {
      if (f.st) stateCounts.set(f.st, (stateCounts.get(f.st) || 0) + 1);
      if (f.t) typeCounts.set(f.t, (typeCounts.get(f.t) || 0) + 1);
    }

    const sortedStates = Array.from(stateCounts.entries()).sort((a, b) =>
      (STATE_LABELS[a[0]] || a[0]).localeCompare(STATE_LABELS[b[0]] || b[0])
    );
    for (const [code, count] of sortedStates) {
      const opt = document.createElement("option");
      opt.value = code;
      opt.textContent = `${STATE_LABELS[code] || code} (${count.toLocaleString()})`;
      dom.stateSelect.appendChild(opt);
    }

    const sortedTypes = Array.from(typeCounts.entries()).sort((a, b) => b[1] - a[1]);
    for (const [type, count] of sortedTypes) {
      const opt = document.createElement("option");
      opt.value = type;
      opt.textContent = `${type} (${count.toLocaleString()})`;
      dom.typeSelect.appendChild(opt);
    }
    const untypedCount = facilities.filter((f) => !f.t).length;
    if (untypedCount > 0) {
      const opt = document.createElement("option");
      opt.value = "__untyped__";
      opt.textContent = `Unspecified (${untypedCount.toLocaleString()})`;
      dom.typeSelect.appendChild(opt);
    }
  }

  function getFilters() {
    const statuses = new Set(
      dom.statusCheckboxes.filter((cb) => cb.checked).map((cb) => cb.value)
    );
    return {
      query: dom.search.value.trim().toLowerCase(),
      statuses,
      state: dom.stateSelect.value,
      type: dom.typeSelect.value,
      deathsOnly: dom.deathsOnly.checked,
      hideStateOnly: dom.hideStateOnly.checked,
    };
  }

  function isFiltered(f) {
    return (
      f.query !== "" ||
      f.statuses.size < 3 ||
      f.state !== "" ||
      f.type !== "" ||
      f.deathsOnly ||
      f.hideStateOnly
    );
  }

  function matchesBaseFilters(item, filters) {
    if (filters.state && item.st !== filters.state) return false;
    if (filters.type === "__untyped__") {
      if (item.t) return false;
    } else if (filters.type && item.t !== filters.type) {
      return false;
    }
    if (filters.hideStateOnly && item.p === "state") return false;
    if (filters.query && !item._search.includes(filters.query)) return false;
    return true;
  }

  function render(fitToResults = false) {
    const filters = getFilters();
    markerLayer.clearLayers();
    visibleCircleMarkers = [];
    visibleSkullMarkers = [];

    const bucketTotals = { Open: 0, Closed: 0, Other: 0 };
    let deathTotal = 0;
    const zoom = map.getZoom();
    const radius = markerRadiusForZoom(zoom);
    const skullSize = skullSizeForZoom(zoom);
    const bounds = [];

    // Draw closed/other first so open facilities remain prominent on top
    const drawOrder = { Closed: 0, Other: 1, Open: 2 };
    const matched = [];

    for (const item of allFacilities) {
      if (!matchesBaseFilters(item, filters)) continue;
      const bucket = statusBucket(item.s);
      if (filters.deathsOnly && !item.d) continue;
      bucketTotals[bucket] += 1;
      if (filters.statuses.has(bucket)) {
        if (item.d) deathTotal += 1;
        matched.push(item);
      }
    }

    matched.sort((a, b) => drawOrder[statusBucket(a.s)] - drawOrder[statusBucket(b.s)]);

    for (const item of matched) {
      const bucket = statusBucket(item.s);
      if (item.d) {
        const marker = L.marker([item.lat, item.lng], {
          icon: createSkullIcon(bucket, skullSize),
          zIndexOffset: 500 + (item.d > 1 ? 50 : 0),
          title: `${item.n} (documented student death)`,
        });
        marker.bindPopup(() => buildPopupHtml(item), { maxWidth: 310 });
        marker.addTo(markerLayer);
        visibleSkullMarkers.push({ marker, bucket });
      } else {
        const color = STATUS_COLORS[bucket];
        const marker = L.circleMarker([item.lat, item.lng], {
          renderer: canvasRenderer,
          radius,
          fillColor: color,
          color: "#FFFFFF",
          weight: radius >= 5 ? 1 : 0.7,
          opacity: 0.9,
          fillOpacity: item.p === "state" ? 0.5 : 0.85,
        });
        marker.bindPopup(() => buildPopupHtml(item), { maxWidth: 310 });
        marker.addTo(markerLayer);
        visibleCircleMarkers.push(marker);
      }
      bounds.push([item.lat, item.lng]);
    }

    dom.countOpen.textContent = bucketTotals.Open.toLocaleString();
    dom.countClosed.textContent = bucketTotals.Closed.toLocaleString();
    dom.countOther.textContent = bucketTotals.Other.toLocaleString();
    dom.countDeaths.textContent = deathTotal.toLocaleString();

    const totalMapped = allFacilities.length;
    dom.summary.textContent =
      matched.length === totalMapped
        ? `${totalMapped.toLocaleString()} mapped US locations (${deathTotal.toLocaleString()} with student deaths)`
        : `Showing ${matched.length.toLocaleString()} of ${totalMapped.toLocaleString()} locations`;

    dom.resetBtn.hidden = !isFiltered(filters);

    if (fitToResults && bounds.length > 0) {
      if (bounds.length === 1) {
        map.setView(bounds[0], 11);
      } else {
        map.fitBounds(bounds, { padding: [48, 48], maxZoom: 11 });
      }
    }
  }

  function showError(msg) {
    dom.errorBanner.textContent = msg;
    dom.errorBanner.hidden = false;
    dom.summary.textContent = "Unable to load facility data";
  }

  let searchTimer = null;
  dom.search.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => render(false), 160);
  });

  for (const cb of dom.statusCheckboxes) {
    cb.addEventListener("change", () => render(false));
  }

  dom.stateSelect.addEventListener("change", () => {
    render(dom.stateSelect.value !== "");
  });

  dom.typeSelect.addEventListener("change", () => render(false));
  dom.deathsOnly.addEventListener("change", () => render(false));
  dom.hideStateOnly.addEventListener("change", () => render(false));

  dom.resetBtn.addEventListener("click", () => {
    dom.search.value = "";
    dom.stateSelect.value = "";
    dom.typeSelect.value = "";
    dom.deathsOnly.checked = false;
    dom.hideStateOnly.checked = false;
    for (const cb of dom.statusCheckboxes) cb.checked = true;
    render(false);
    map.setView(US_CENTER, US_ZOOM);
  });

  dom.fitUsBtn.addEventListener("click", () => {
    map.setView(US_CENTER, US_ZOOM);
  });

  map.on("zoomend", () => {
    const zoom = map.getZoom();
    const r = markerRadiusForZoom(zoom);
    const w = r >= 5 ? 1 : 0.6;
    for (const marker of visibleCircleMarkers) {
      marker.setStyle({ radius: r, weight: w });
    }
    const sz = skullSizeForZoom(zoom);
    for (const entry of visibleSkullMarkers) {
      entry.marker.setIcon(createSkullIcon(entry.bucket, sz));
    }
  });

  // Explanation box collapse toggle
  dom.aboutCloseBtn.addEventListener("click", () => {
    const isHidden = !dom.aboutBody.hidden;
    dom.aboutBody.hidden = isHidden;
    dom.aboutCloseBtn.textContent = isHidden ? "Show" : "Hide";
    dom.aboutCloseBtn.setAttribute("aria-expanded", String(!isHidden));
  });

  // Mobile collapse toggles
  if (window.matchMedia("(max-width: 820px)").matches) {
    dom.panel.classList.add("is-collapsed");
    dom.panelToggle.setAttribute("aria-expanded", "false");
    dom.aboutBox.classList.add("is-collapsed");
    dom.aboutMobileToggle.setAttribute("aria-expanded", "false");
  }
  dom.panelToggle.addEventListener("click", () => {
    const collapsed = dom.panel.classList.toggle("is-collapsed");
    dom.panelToggle.setAttribute("aria-expanded", String(!collapsed));
    if (!collapsed && window.matchMedia("(max-width: 820px)").matches) {
      dom.aboutBox.classList.add("is-collapsed");
      dom.aboutMobileToggle.setAttribute("aria-expanded", "false");
    }
  });
  dom.aboutMobileToggle.addEventListener("click", () => {
    const collapsed = dom.aboutBox.classList.toggle("is-collapsed");
    dom.aboutMobileToggle.setAttribute("aria-expanded", String(!collapsed));
    if (!collapsed && window.matchMedia("(max-width: 820px)").matches) {
      dom.panel.classList.add("is-collapsed");
      dom.panelToggle.setAttribute("aria-expanded", "false");
    }
  });

  async function init() {
    try {
      const resp = await fetch("data/facilities.json");
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }
      const payload = await resp.json();
      datasetMeta = payload.meta || null;
      allFacilities = (payload.facilities || []).map((item) => ({
        ...item,
        _search: [
          item.n,
          item.c || "",
          item.st || "",
          item.a || "",
          item.t || "",
          ...(item.op || []),
          ...(item.aka || []),
        ]
          .join(" ")
          .toLowerCase(),
      }));

      if (datasetMeta) {
        if (dom.aboutTotal && datasetMeta.mapped) {
          dom.aboutTotal.textContent = datasetMeta.mapped.toLocaleString();
        }
        if (dom.aboutDeaths && datasetMeta.mapped_with_deaths) {
          dom.aboutDeaths.textContent = datasetMeta.mapped_with_deaths.toLocaleString();
        }
        if (datasetMeta.generated_at) {
          const updated = datasetMeta.generated_at.slice(0, 10);
          dom.attribution.innerHTML =
            `Data from <a href="${escapeHtml(datasetMeta.source_url)}" target="_blank" rel="noopener">Kids Over Profits Open Data</a> ` +
            `(${escapeHtml(datasetMeta.license)}, updated ${escapeHtml(updated)}) and ` +
            `<a href="https://www.unsilenced.org/facility-deaths/" target="_blank" rel="noopener">Unsilenced Facility Deaths</a>. ` +
            `Street addresses are geocoded with the US Census Batch Geocoder, falling back to GeoNames ZIP, city, county, or state centers.`;
        }
      }

      populateDropdowns(allFacilities);
      render(false);
    } catch (err) {
      showError(
        `Could not load data/facilities.json (${err.message}). Run "uv run scripts/build_data.py" and serve this folder over HTTP.`
      );
    }
  }

  init();
})();
