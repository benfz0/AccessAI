/* AccessAI Local Offline Web Interface — Vanilla JavaScript (zero external assets)
 *
 * Talks strictly to the local Python stdlib server (/api/*) which invokes the
 * real AccessAI Python tools and deterministic evaluator. Never simulates or
 * fabricates Gemini/agent reasoning.
 */

(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const PREFS_USER_ID = "local_web_user";

  const state = {
    bootstrap: null,
    activePresetId: null,
    lastPlan: null,
    selectedRouteId: null,
    enduranceOverrideActive: false,
    priorContinuousLimit: "300",
    debounceTimer: null,
    requestSeq: 0,
  };

  function byId(id) {
    return document.getElementById(id);
  }

  function el(tag, attrs, text) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.entries(attrs).forEach(([k, v]) => {
        if (v === null || v === undefined || v === false) return;
        if (k === "className") {
          node.className = v;
        } else if (k === "dataset") {
          Object.entries(v).forEach(([dk, dv]) => {
            node.dataset[dk] = String(dv);
          });
        } else {
          node.setAttribute(k, String(v));
        }
      });
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function svgEl(tag, attrs, text) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.entries(attrs).forEach(([k, v]) => {
        if (v !== null && v !== undefined) {
          node.setAttribute(k, String(v));
        }
      });
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function announce(message) {
    const region = byId("sr-status");
    if (!region) return;
    region.textContent = "";
    window.setTimeout(() => {
      region.textContent = message;
    }, 30);
  }

  function showFormError(message) {
    const box = byId("form-error");
    if (!box) return;
    if (!message) {
      box.hidden = true;
      box.textContent = "";
      return;
    }
    box.textContent = message;
    box.hidden = false;
  }

  function statusSymbol(status) {
    if (status === "COMPATIBLE") return "\u2713";
    if (status === "UNKNOWN") return "?";
    return "\u2715";
  }

  function statusLabel(status) {
    if (status === "COMPATIBLE") return "\u2713 Compatible";
    if (status === "UNKNOWN") return "? Unknown — verify";
    return "\u2715 Incompatible";
  }

  function formatTimeShort(isoStr) {
    if (!isoStr) return "N/A";
    const match = String(isoStr).match(/T(\d{2}:\d{2})/);
    return match ? match[1] : String(isoStr);
  }

  function allRoutesFromPlan(plan) {
    if (!plan) return [];
    return []
      .concat(plan.compatible || [])
      .concat(plan.unknown || [])
      .concat(plan.incompatible || []);
  }

  function findRouteById(plan, routeId) {
    if (!plan || !routeId) return null;
    return allRoutesFromPlan(plan).find((r) => r.route_id === routeId) || null;
  }

  function slimRankedSnapshot(plan) {
    if (!plan || !plan.summary) return null;
    return {
      summary: plan.summary,
      compatible: plan.compatible || [],
      unknown: plan.unknown || [],
      incompatible: plan.incompatible || [],
      fallback_options_to_investigate: plan.fallback_options_to_investigate || [],
    };
  }

  async function apiGet(path) {
    const resp = await fetch(path, {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    const data = await resp.json();
    return { ok: resp.ok, status: resp.status, data };
  }

  async function apiPost(path, body) {
    const resp = await fetch(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(body || {}),
      cache: "no-store",
    });
    const data = await resp.json();
    return { ok: resp.ok, status: resp.status, data };
  }

  /* ------------------------------------------------------------------
   * Form serialization, client validation, and preset loading
   * ------------------------------------------------------------------ */

  function readOptionalNumber(inputId, isFloat) {
    const raw = (byId(inputId).value || "").trim();
    if (!raw) return null;
    const parsed = isFloat ? Number.parseFloat(raw) : Number.parseInt(raw, 10);
    return Number.isFinite(parsed) ? parsed : NaN;
  }

  function readFormPayload() {
    return {
      origin: byId("origin-select").value || "origin_union_commons",
      category: byId("category-select").value || "pharmacy",
      radius_m: readOptionalNumber("radius-input", false),
      max_total_walk_m: readOptionalNumber("total-walk-input", false),
      max_continuous_walk_m: readOptionalNumber("continuous-walk-input", false),
      min_doorway_width_cm: readOptionalNumber("doorway-input", false),
      max_slope_percent: readOptionalNumber("slope-input", true),
      step_free_required: byId("req-step-free").checked,
      wheelchair_required: byId("req-wheelchair").checked,
      elevator_required: byId("req-elevator").checked,
      accessible_washroom_required: byId("req-washroom").checked,
      accessible_transit_required: byId("req-transit").checked,
      avoid_severe_weather_barriers: byId("req-weather").checked,
      prefer_indoor: byId("pref-indoor").checked,
      prefer_weather_shelter: byId("pref-shelter").checked,
      prefer_extra_seating: byId("pref-seating").checked,
      prefer_avoid_single_elevator_dependency: byId("pref-no-elev").checked,
      evaluate_return: byId("eval-return").checked,
      departure_iso: (byId("departure-input").value || "").trim() || null,
      return_departure_iso: (byId("return-departure-input").value || "").trim() || null,
    };
  }

  function validatePayload(payload) {
    if (
      payload.radius_m === null ||
      Number.isNaN(payload.radius_m) ||
      payload.radius_m < 100 ||
      payload.radius_m > 10000
    ) {
      return "Search radius must be a number between 100 m and 10,000 m.";
    }
    if (
      payload.max_total_walk_m !== null &&
      (Number.isNaN(payload.max_total_walk_m) || payload.max_total_walk_m <= 0)
    ) {
      return "Total walking limit must be a positive number (or left blank).";
    }
    if (
      payload.max_continuous_walk_m !== null &&
      (Number.isNaN(payload.max_continuous_walk_m) || payload.max_continuous_walk_m <= 0)
    ) {
      return "Continuous walking limit must be a positive number (or left blank).";
    }
    if (
      payload.max_total_walk_m !== null &&
      payload.max_continuous_walk_m !== null &&
      payload.max_continuous_walk_m > payload.max_total_walk_m
    ) {
      return "Continuous walking limit cannot exceed total walking limit.";
    }
    if (
      payload.min_doorway_width_cm !== null &&
      (Number.isNaN(payload.min_doorway_width_cm) || payload.min_doorway_width_cm <= 0)
    ) {
      return "Minimum doorway width must be a positive number (or left blank).";
    }
    if (
      payload.max_slope_percent !== null &&
      (Number.isNaN(payload.max_slope_percent) || payload.max_slope_percent <= 0)
    ) {
      return "Maximum slope percentage must be greater than 0 (or left blank).";
    }
    return null;
  }

  function applyParamsToForm(params, promptText) {
    if (!params) return;
    if (promptText !== undefined) {
      byId("nl-input").value = promptText || "";
    }
    if (params.origin) byId("origin-select").value = params.origin;
    if (params.category) byId("category-select").value = params.category;
    if (params.radius_m !== undefined && params.radius_m !== null) {
      byId("radius-input").value = String(params.radius_m);
    }
    byId("total-walk-input").value =
      params.max_total_walk_m !== null && params.max_total_walk_m !== undefined
        ? String(params.max_total_walk_m)
        : "";
    byId("continuous-walk-input").value =
      params.max_continuous_walk_m !== null && params.max_continuous_walk_m !== undefined
        ? String(params.max_continuous_walk_m)
        : "";
    byId("doorway-input").value =
      params.min_doorway_width_cm !== null && params.min_doorway_width_cm !== undefined
        ? String(params.min_doorway_width_cm)
        : "";
    byId("slope-input").value =
      params.max_slope_percent !== null && params.max_slope_percent !== undefined
        ? String(params.max_slope_percent)
        : "";

    byId("req-step-free").checked = Boolean(params.step_free_required);
    byId("req-wheelchair").checked = Boolean(params.wheelchair_required);
    byId("req-elevator").checked = Boolean(params.elevator_required);
    byId("req-washroom").checked = Boolean(params.accessible_washroom_required);
    byId("req-transit").checked = Boolean(params.accessible_transit_required);
    byId("req-weather").checked = Boolean(params.avoid_severe_weather_barriers);

    byId("pref-indoor").checked = Boolean(params.prefer_indoor);
    byId("pref-shelter").checked = Boolean(params.prefer_weather_shelter);
    byId("pref-seating").checked =
      params.prefer_extra_seating !== undefined ? Boolean(params.prefer_extra_seating) : true;
    byId("pref-no-elev").checked = Boolean(params.prefer_avoid_single_elevator_dependency);
    byId("eval-return").checked = Boolean(params.evaluate_return);
  }

  function updatePresetButtonsState() {
    const buttons = byId("preset-buttons").querySelectorAll("button.btn-preset");
    buttons.forEach((btn) => {
      btn.setAttribute("aria-pressed", btn.dataset.presetId === state.activePresetId ? "true" : "false");
    });
  }

  function updateEnduranceButtonUI() {
    const btn = byId("sim-reduced-endurance-btn");
    if (!btn) return;
    btn.setAttribute("aria-pressed", state.enduranceOverrideActive ? "true" : "false");
    const indicator = btn.querySelector(".toggle-indicator");
    if (indicator) {
      indicator.textContent = state.enduranceOverrideActive ? "\u25CF" : "\u25CB";
    }
  }

  /* ------------------------------------------------------------------
   * Bootstrap rendering (origins, presets, disruption toggles)
   * ------------------------------------------------------------------ */

  function renderOrigins(origins) {
    const select = byId("origin-select");
    const prevValue = select.value;
    select.textContent = "";
    (origins || []).forEach((o) => {
      select.appendChild(el("option", { value: o.origin_id }, o.name));
    });
    if (prevValue && Array.from(select.options).some((opt) => opt.value === prevValue)) {
      select.value = prevValue;
    }
  }

  function renderPresets(presets) {
    const container = byId("preset-buttons");
    container.textContent = "";
    (presets || []).forEach((preset) => {
      const btn = el(
        "button",
        {
          type: "button",
          className: "btn-preset",
          "aria-pressed": state.activePresetId === preset.preset_id ? "true" : "false",
          dataset: { presetId: preset.preset_id },
        },
        preset.title
      );
      btn.addEventListener("click", () => {
        state.activePresetId = preset.preset_id;
        state.enduranceOverrideActive = false;
        updateEnduranceButtonUI();
        applyParamsToForm(preset.params, preset.prompt);
        updatePresetButtonsState();
        byId("replan-panel").hidden = true;
        runPlan({
          trigger: "preset",
          triggerLabel: `Loaded preset: ${preset.title}`,
          comparePrevious: false,
        });
      });
      container.appendChild(btn);
    });
  }

  function renderDisruptionControls(controls) {
    const container = byId("disruption-controls");
    container.textContent = "";
    (controls || []).forEach((ctrl) => {
      const active = Boolean(ctrl.active);
      const btn = el("button", {
        type: "button",
        className: "btn-toggle",
        "aria-pressed": active ? "true" : "false",
        dataset: {
          disruptionId: ctrl.disruption_id,
          controlId: ctrl.control_id,
        },
      });
      const indicator = el("span", { className: "toggle-indicator", "aria-hidden": "true" }, active ? "\u25CF" : "\u25CB");
      const copy = el("span", { className: "toggle-copy" });
      copy.appendChild(el("strong", null, ctrl.label));
      copy.appendChild(el("small", null, ctrl.description));
      btn.appendChild(indicator);
      btn.appendChild(copy);

      btn.addEventListener("click", async () => {
        const nextActive = !active;
        await toggleDisruption(ctrl, nextActive);
      });
      container.appendChild(btn);
    });
  }

  async function toggleDisruption(ctrl, nextActive) {
    const previousPlan = state.lastPlan;
    try {
      const res = await apiPost("/api/disrupt", {
        disruption_id: ctrl.disruption_id,
        active: nextActive,
      });
      if (!res.ok) {
        showFormError(res.data.message || "Could not toggle disruption.");
        return;
      }
      if (res.data.bootstrap) {
        state.bootstrap = res.data.bootstrap;
        renderDisruptionControls(res.data.bootstrap.disruption_controls);
      }
      const actionWord = nextActive ? "Enabled" : "Cleared";
      await runPlan({
        trigger: "disruption",
        triggerLabel: `${actionWord} simulated disruption: ${ctrl.label}`,
        comparePrevious: true,
        previousPlanOverride: previousPlan,
      });
    } catch (err) {
      showFormError(`Local server error toggling disruption: ${err.message}`);
    }
  }

  /* ------------------------------------------------------------------
   * Core Plan Execution (real Python tools via POST /api/plan)
   * ------------------------------------------------------------------ */

  async function runPlan(options) {
    const opts = options || {};
    const payload = readFormPayload();
    const validationError = validatePayload(payload);
    if (validationError) {
      showFormError(validationError);
      announce(`Form error: ${validationError}`);
      return;
    }
    showFormError("");

    const previousPlan = opts.previousPlanOverride || (opts.comparePrevious ? state.lastPlan : null);
    if (opts.comparePrevious && previousPlan) {
      payload.previous_ranked = slimRankedSnapshot(previousPlan);
    }
    if (opts.triggerLabel) {
      payload.trigger_label = opts.triggerLabel;
    }
    payload.session_id = "local_browser_session";

    const seq = ++state.requestSeq;
    try {
      const res = await apiPost("/api/plan", payload);
      if (seq !== state.requestSeq) return; // Ignore stale out-of-order response
      if (!res.ok || res.data.status === "invalid_input") {
        const msg = res.data.message || "Invalid search parameters.";
        showFormError(msg);
        announce(`Error: ${msg}`);
        return;
      }

      const plan = res.data;
      state.lastPlan = plan;

      // Choose default selected route for itinerary & schematic highlight
      const topId = plan.summary.top_recommendation_route_id;
      const allRoutes = allRoutesFromPlan(plan);
      if (topId) {
        state.selectedRouteId = topId;
      } else if (
        state.selectedRouteId &&
        allRoutes.some((r) => r.route_id === state.selectedRouteId)
      ) {
        // Keep user's current selection if still in results
      } else {
        state.selectedRouteId = allRoutes.length > 0 ? allRoutes[0].route_id : null;
      }

      renderSummaryStrip(plan);
      renderFallbackBox(plan);
      renderRecommendations(plan);
      renderSchematic(plan);
      renderSelectedItinerary(plan);
      renderDeveloperPanel(plan, plan.observability || null);

      if (opts.comparePrevious && previousPlan && plan.replan_diff) {
        renderReplanComparison(previousPlan, plan, opts.triggerLabel || "Condition changed");
      } else if (!opts.comparePrevious) {
        byId("replan-panel").hidden = true;
      }

      const s = plan.summary;
      const topDesc = s.top_recommendation_destination
        ? `Top compatible route: ${s.top_recommendation_destination}.`
        : "No route currently qualifies as compatible.";
      announce(
        `Results updated: ${s.compatible_count} compatible, ${s.unknown_count} unknown, ${s.incompatible_count} incompatible. ${topDesc}`
      );
    } catch (err) {
      showFormError(`Unable to contact local AccessAI server: ${err.message}`);
      announce("Unable to contact local AccessAI server.");
    }
  }

  /* ------------------------------------------------------------------
   * Summary Strip & Replan Before vs. After Panel
   * ------------------------------------------------------------------ */

  function renderSummaryStrip(plan) {
    const s = plan.summary || {};
    byId("count-compatible").textContent = String(s.compatible_count || 0);
    byId("count-unknown").textContent = String(s.unknown_count || 0);
    byId("count-incompatible").textContent = String(s.incompatible_count || 0);
    byId("count-disruptions").textContent = String((plan.active_disruptions || []).length);
  }

  function buildReplanSnapshotCard(headingText, plan) {
    const card = el("div", { className: "replan-card" });
    card.appendChild(el("h3", { className: "route-title" }, headingText));
    const topId = plan && plan.summary ? plan.summary.top_recommendation_route_id : null;
    const topRoute = findRouteById(plan, topId);
    if (!topRoute) {
      card.appendChild(
        el(
          "p",
          { className: "route-subtitle" },
          "No route qualified as COMPATIBLE under all mandatory constraints."
        )
      );
      const counts = plan && plan.summary ? plan.summary : { unknown_count: 0, incompatible_count: 0 };
      card.appendChild(
        el(
          "p",
          { className: "freshness-meta" },
          `Unknown to verify: ${counts.unknown_count || 0} · Incompatible: ${counts.incompatible_count || 0}`
        )
      );
      return card;
    }

    const m = topRoute.outbound.metrics;
    card.appendChild(
      el(
        "p",
        { className: "route-subtitle" },
        `${topRoute.destination_name} — ${topRoute.entrance_label}`
      )
    );
    const list = el("ul", { className: "detail-list" });
    list.appendChild(el("li", null, `Route: ${topRoute.outbound.route_label} (${topRoute.route_id})`));
    list.appendChild(
      el(
        "li",
        null,
        `Total walk: ${m.total_walk_m} m · Longest stretch: ${m.longest_uninterrupted_walk_m} m · Est. time: ${m.total_duration_min} min`
      )
    );
    const elevs = m.elevator_dependencies || [];
    list.appendChild(
      el(
        "li",
        null,
        elevs.length > 0
          ? `Elevator dependencies: ${elevs.join(", ")}`
          : "No elevator dependencies"
      )
    );
    card.appendChild(list);
    return card;
  }

  function renderReplanComparison(previousPlan, currentPlan, triggerLabel) {
    const panel = byId("replan-panel");
    const body = byId("replan-comparison-body");
    body.textContent = "";

    body.appendChild(buildReplanSnapshotCard("Before change (previous recommendation)", previousPlan));
    body.appendChild(buildReplanSnapshotCard("After replanning (updated conditions)", currentPlan));

    const reasonsBox = el("div", { className: "replan-reasons" });
    const diff = currentPlan.replan_diff || {};
    const statusHeadline = diff.recommendation_changed
      ? `Why the recommendation changed (${triggerLabel})`
      : `Replan check completed (${triggerLabel})`;
    reasonsBox.appendChild(el("h3", { className: "route-title" }, statusHeadline));

    const ul = el("ul");
    (diff.change_reasons || []).forEach((r) => {
      ul.appendChild(el("li", null, r));
    });
    if (ul.children.length === 0) {
      ul.appendChild(el("li", null, "All routes were re-evaluated against updated operational SQLite state."));
    }
    reasonsBox.appendChild(ul);
    body.appendChild(reasonsBox);

    panel.hidden = false;
  }

  /* ------------------------------------------------------------------
   * Local SVG Schematic Map (fictional downtown Toronto fixtures)
   * ------------------------------------------------------------------ */

  function computeProjection(schematic) {
    const lats = [];
    const lons = [];
    const pushPoint = (lat, lon) => {
      if (typeof lat === "number" && typeof lon === "number" && Number.isFinite(lat) && Number.isFinite(lon)) {
        lats.push(lat);
        lons.push(lon);
      }
    };

    if (schematic.origin) pushPoint(schematic.origin.lat, schematic.origin.lon);
    (schematic.destinations || []).forEach((d) => pushPoint(d.lat, d.lon));
    (schematic.routes || []).forEach((r) => {
      (r.segments || []).forEach((s) => {
        pushPoint(s.from_lat, s.from_lon);
        pushPoint(s.to_lat, s.to_lon);
      });
    });
    (schematic.benches || []).forEach((b) => pushPoint(b.lat, b.lon));
    (schematic.elevators || []).forEach((e) => pushPoint(e.lat, e.lon));
    (schematic.stairs || []).forEach((st) => pushPoint(st.lat, st.lon));
    (schematic.disruptions || []).forEach((di) => pushPoint(di.lat, di.lon));

    if (lats.length === 0) {
      return {
        project: () => ({ x: 380, y: 215 }),
      };
    }

    let minLat = Math.min(...lats);
    let maxLat = Math.max(...lats);
    let minLon = Math.min(...lons);
    let maxLon = Math.max(...lons);

    const latSpan = Math.max(maxLat - minLat, 0.004);
    const lonSpan = Math.max(maxLon - minLon, 0.006);
    const padLat = latSpan * 0.14;
    const padLon = lonSpan * 0.14;
    minLat -= padLat;
    maxLat += padLat;
    minLon -= padLon;
    maxLon += padLon;

    const left = 66;
    const right = 694;
    const top = 62;
    const bottom = 384;

    return {
      project(lat, lon) {
        const xRatio = (lon - minLon) / (maxLon - minLon);
        const yRatio = (maxLat - lat) / (maxLat - minLat);
        return {
          x: Math.round((left + xRatio * (right - left)) * 10) / 10,
          y: Math.round((top + yRatio * (bottom - top)) * 10) / 10,
        };
      },
    };
  }

  function shortLabel(name, maxLen) {
    if (!name) return "";
    const cleaned = String(name).replace(/\s*\(Fictional\)/i, "").trim();
    if (cleaned.length <= maxLen) return cleaned;
    return `${cleaned.slice(0, maxLen - 1)}\u2026`;
  }

  function renderSchematic(plan) {
    const svg = byId("schematic-svg");
    const schematic = plan.schematic;
    if (!svg || !schematic) return;

    // Preserve <title> and <desc> accessibility nodes
    const titleNode = byId("svg-title");
    const descNode = byId("svg-desc");
    svg.textContent = "";
    if (titleNode) svg.appendChild(titleNode);
    if (descNode) {
      const s = plan.summary || {};
      descNode.textContent =
        `Simulated downtown Toronto accessibility map from ${schematic.origin ? schematic.origin.name : "origin"} ` +
        `showing ${(schematic.destinations || []).length} destinations, ${s.compatible_count || 0} compatible routes, ` +
        `${s.unknown_count || 0} unknown options, and ${s.incompatible_count || 0} incompatible routes. ` +
        `Full textual directions appear immediately below.`;
      svg.appendChild(descNode);
    }

    if (byId("map-simulated-label") && schematic.label) {
      byId("map-simulated-label").textContent =
        `${schematic.label} — not for real-world navigation.`;
    }

    const { project } = computeProjection(schematic);

    // 1. Subtle schematic street grid & simulated watermark banner
    const bgGroup = svgEl("g", { "aria-hidden": "true" });
    bgGroup.appendChild(svgEl("rect", { x: 0, y: 0, width: 760, height: 430, fill: "#FFFFFF" }));
    for (let gx = 90; gx <= 670; gx += 96) {
      bgGroup.appendChild(
        svgEl("line", { x1: gx, y1: 42, x2: gx, y2: 416, stroke: "#EDF1F4", "stroke-width": 1 })
      );
    }
    for (let gy = 76; gy <= 388; gy += 62) {
      bgGroup.appendChild(
        svgEl("line", { x1: 18, y1: gy, x2: 742, y2: gy, stroke: "#EDF1F4", "stroke-width": 1 })
      );
    }

    // Top simulated badge inside the SVG itself
    bgGroup.appendChild(svgEl("rect", { x: 0, y: 0, width: 760, height: 34, fill: "#E6F4F6" }));
    bgGroup.appendChild(
      svgEl("line", { x1: 0, y1: 34, x2: 760, y2: 34, stroke: "#0B5D69", "stroke-width": 1.5 })
    );
    bgGroup.appendChild(
      svgEl(
        "text",
        {
          x: 14,
          y: 22,
          fill: "#102A43",
          "font-size": 12,
          "font-weight": 700,
          "font-family": "system-ui, sans-serif",
        },
        "SIMULATED SCHEMATIC — FICTIONAL DOWNTOWN TORONTO DATA"
      )
    );

    if (schematic.snow_active) {
      bgGroup.appendChild(
        svgEl("rect", { x: 505, y: 5, width: 196, height: 24, rx: 4, fill: "#7F1D1D" })
      );
      bgGroup.appendChild(
        svgEl(
          "text",
          {
            x: 603,
            y: 21,
            "text-anchor": "middle",
            fill: "#FFFFFF",
            "font-size": 11,
            "font-weight": 700,
            "font-family": "system-ui, sans-serif",
          },
          "SNOW BARRIER SIMULATION ON"
        )
      );
    }

    // Compass N arrow
    bgGroup.appendChild(
      svgEl(
        "text",
        {
          x: 734,
          y: 22,
          "text-anchor": "middle",
          fill: "#102A43",
          "font-size": 12,
          "font-weight": 800,
          "font-family": "system-ui, sans-serif",
        },
        "N \u2191"
      )
    );
    svg.appendChild(bgGroup);

    // 2. Route polylines (draw incompatible/unknown first, compatible next, selected/recommended last)
    const routesLayer = svgEl("g", { class: "svg-routes" });
    const priorityOrder = (r) => {
      if (r.route_id === state.selectedRouteId) return 4;
      if (r.is_recommended) return 3;
      if (r.status === "COMPATIBLE") return 2;
      if (r.status === "UNKNOWN") return 1;
      return 0;
    };
    const sortedRoutes = (schematic.routes || []).slice().sort((a, b) => priorityOrder(a) - priorityOrder(b));

    sortedRoutes.forEach((route) => {
      const isSelected = route.route_id === state.selectedRouteId;
      const isRec = Boolean(route.is_recommended);
      const pts = [];
      (route.segments || []).forEach((seg, idx) => {
        const p1 = project(seg.from_lat, seg.from_lon);
        const p2 = project(seg.to_lat, seg.to_lon);
        if (idx === 0) pts.push(p1);
        pts.push(p2);
      });
      if (pts.length < 2) return;
      const pointsAttr = pts.map((p) => `${p.x},${p.y}`).join(" ");

      let stroke = "#991B1B";
      let width = 2.4;
      let dash = "2 5";
      let opacity = 0.65;

      if (isRec) {
        stroke = "#0B5D69";
        width = 5.2;
        dash = "";
        opacity = 1;
      } else if (route.status === "COMPATIBLE") {
        stroke = "#166534";
        width = 3.5;
        dash = "9 5";
        opacity = 0.92;
      } else if (route.status === "UNKNOWN") {
        stroke = "#B45309";
        width = 2.6;
        dash = "5 4";
        opacity = 0.85;
      }

      if (isSelected) {
        routesLayer.appendChild(
          svgEl("polyline", {
            points: pointsAttr,
            fill: "none",
            stroke: "#B45309",
            "stroke-width": width + 4.5,
            "stroke-linecap": "round",
            "stroke-linejoin": "round",
            opacity: 0.45,
          })
        );
      }

      const line = svgEl("polyline", {
        points: pointsAttr,
        fill: "none",
        stroke,
        "stroke-width": width,
        "stroke-dasharray": dash || null,
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
        opacity,
      });
      line.appendChild(
        svgEl("title", null, `${route.label} — ${route.status}${isRec ? " (Recommended)" : ""}`)
      );
      routesLayer.appendChild(line);
    });
    svg.appendChild(routesLayer);

    // 3. Benches (rest spots)
    const benchLayer = svgEl("g", { class: "svg-benches" });
    (schematic.benches || []).forEach((b) => {
      const pt = project(b.lat, b.lon);
      const unavailable = b.disrupted || !b.usable;
      const g = svgEl("g");
      g.appendChild(
        svgEl("rect", {
          x: pt.x - 5,
          y: pt.y - 5,
          width: 10,
          height: 10,
          rx: 2,
          fill: unavailable ? "#FEF2F2" : "#14532D",
          stroke: unavailable ? "#991B1B" : "#FFFFFF",
          "stroke-width": 1.6,
        })
      );
      if (unavailable) {
        g.appendChild(
          svgEl("line", {
            x1: pt.x - 5,
            y1: pt.y - 5,
            x2: pt.x + 5,
            y2: pt.y + 5,
            stroke: "#991B1B",
            "stroke-width": 1.8,
          })
        );
      }
      g.appendChild(
        svgEl(
          "title",
          null,
          `Bench: ${b.name} (${unavailable ? "UNAVAILABLE" : b.indoor ? "usable indoor" : "usable outdoor"})`
        )
      );
      benchLayer.appendChild(g);
    });
    svg.appendChild(benchLayer);

    // 4. Elevators
    const elevLayer = svgEl("g", { class: "svg-elevators" });
    (schematic.elevators || []).forEach((e) => {
      const pt = project(e.lat, e.lon);
      const g = svgEl("g");
      g.appendChild(
        svgEl("circle", {
          cx: pt.x,
          cy: pt.y,
          r: 10,
          fill: e.out_of_service ? "#991B1B" : "#0B5D69",
          stroke: "#FFFFFF",
          "stroke-width": 2,
        })
      );
      g.appendChild(
        svgEl(
          "text",
          {
            x: pt.x,
            y: pt.y + 4,
            "text-anchor": "middle",
            fill: "#FFFFFF",
            "font-size": 11,
            "font-weight": 800,
            "font-family": "system-ui, sans-serif",
          },
          "E"
        )
      );
      if (e.out_of_service) {
        g.appendChild(
          svgEl("line", {
            x1: pt.x - 8,
            y1: pt.y - 8,
            x2: pt.x + 8,
            y2: pt.y + 8,
            stroke: "#FFFBEB",
            "stroke-width": 2,
          })
        );
      }
      g.appendChild(
        svgEl(
          "title",
          null,
          `Elevator ${e.elevator_id} (${e.label}) — ${e.out_of_service ? "OUT OF SERVICE" : "operating"}`
        )
      );
      elevLayer.appendChild(g);
    });
    svg.appendChild(elevLayer);

    // 5. Stairs markers
    const stairLayer = svgEl("g", { class: "svg-stairs" });
    (schematic.stairs || []).forEach((st) => {
      const pt = project(st.lat, st.lon);
      const g = svgEl("g");
      g.appendChild(
        svgEl("rect", {
          x: pt.x - 8,
          y: pt.y - 8,
          width: 16,
          height: 16,
          rx: 3,
          fill: "#7F1D1D",
          stroke: "#FFFFFF",
          "stroke-width": 1.6,
        })
      );
      g.appendChild(
        svgEl(
          "text",
          {
            x: pt.x,
            y: pt.y + 4,
            "text-anchor": "middle",
            fill: "#FFFFFF",
            "font-size": 10,
            "font-weight": 800,
            "font-family": "system-ui, sans-serif",
          },
          "S"
        )
      );
      g.appendChild(svgEl("title", null, st.label));
      stairLayer.appendChild(g);
    });
    svg.appendChild(stairLayer);

    // 6. Active Disruption markers (warning triangles)
    const disrLayer = svgEl("g", { class: "svg-disruptions" });
    (schematic.disruptions || []).forEach((d) => {
      const pt = project(d.lat, d.lon);
      const g = svgEl("g");
      g.appendChild(
        svgEl("polygon", {
          points: `${pt.x},${pt.y - 11} ${pt.x + 11},${pt.y + 9} ${pt.x - 11},${pt.y + 9}`,
          fill: "#B45309",
          stroke: "#FFFFFF",
          "stroke-width": 1.8,
        })
      );
      g.appendChild(
        svgEl(
          "text",
          {
            x: pt.x,
            y: pt.y + 6,
            "text-anchor": "middle",
            fill: "#FFFFFF",
            "font-size": 11,
            "font-weight": 800,
            "font-family": "system-ui, sans-serif",
          },
          "!"
        )
      );
      g.appendChild(svgEl("title", null, d.label));
      disrLayer.appendChild(g);
    });
    svg.appendChild(disrLayer);

    // 7. Origin diamond
    if (schematic.origin) {
      const oPt = project(schematic.origin.lat, schematic.origin.lon);
      const oGroup = svgEl("g", { class: "svg-origin" });
      oGroup.appendChild(
        svgEl("polygon", {
          points: `${oPt.x},${oPt.y - 12} ${oPt.x + 12},${oPt.y} ${oPt.x},${oPt.y + 12} ${oPt.x - 12},${oPt.y}`,
          fill: "#102A43",
          stroke: "#FFFFFF",
          "stroke-width": 2.4,
        })
      );
      oGroup.appendChild(
        svgEl(
          "text",
          {
            x: oPt.x,
            y: oPt.y + 25,
            "text-anchor": "middle",
            fill: "#102A43",
            stroke: "#FFFFFF",
            "stroke-width": 4,
            "paint-order": "stroke",
            "font-size": 12,
            "font-weight": 800,
            "font-family": "system-ui, sans-serif",
          },
          `Origin: ${shortLabel(schematic.origin.name, 22)}`
        )
      );
      oGroup.appendChild(svgEl("title", null, `Starting point: ${schematic.origin.name}`));
      svg.appendChild(oGroup);
    }

    // 8. Destination nodes (interactive keyboard-focusable SVG controls)
    const destLayer = svgEl("g", { class: "svg-destinations" });
    const placedLabels = [];
    const routesByDest = {};
    allRoutesFromPlan(plan).forEach((r) => {
      if (!routesByDest[r.destination_id]) {
        routesByDest[r.destination_id] = r;
      }
    });

    (schematic.destinations || []).forEach((dest) => {
      const pt = project(dest.lat, dest.lon);
      const st = dest.best_status || "UNKNOWN";
      const fill = st === "COMPATIBLE" ? "#14532D" : st === "UNKNOWN" ? "#78350F" : "#7F1D1D";
      const bestRoute = routesByDest[dest.destination_id];
      const isSelectedDest = bestRoute && bestRoute.route_id === state.selectedRouteId;

      const g = svgEl("g", {
        role: "button",
        tabindex: "0",
        style: "cursor: pointer;",
        "aria-label": `${dest.name}: ${st}${dest.has_accessible_entrance ? ", accessible entrance verified" : ""}`,
      });

      if (isSelectedDest) {
        g.appendChild(
          svgEl("circle", {
            cx: pt.x,
            cy: pt.y,
            r: 17,
            fill: "none",
            stroke: "#B45309",
            "stroke-width": 3,
          })
        );
      }

      g.appendChild(
        svgEl("circle", {
          cx: pt.x,
          cy: pt.y,
          r: 12,
          fill,
          stroke: "#FFFFFF",
          "stroke-width": 2.2,
        })
      );
      g.appendChild(
        svgEl(
          "text",
          {
            x: pt.x,
            y: pt.y + 4,
            "text-anchor": "middle",
            fill: "#FFFFFF",
            "font-size": 12,
            "font-weight": 800,
            "font-family": "system-ui, sans-serif",
          },
          statusSymbol(st)
        )
      );

      // Small accessible entrance indicator dot on upper-right rim
      if (dest.has_accessible_entrance) {
        g.appendChild(
          svgEl("circle", {
            cx: pt.x + 10,
            cy: pt.y - 10,
            r: 4.5,
            fill: "#ECFDF5",
            stroke: "#14532D",
            "stroke-width": 1.6,
          })
        );
      }

      // Avoid vertical label overlaps with nearby nodes
      let labelY = pt.y - 17;
      if (labelY < 54) labelY = pt.y + 24;
      placedLabels.forEach((other) => {
        if (Math.abs(other.x - pt.x) < 110 && Math.abs(other.y - labelY) < 16) {
          labelY = pt.y + 24;
        }
      });
      placedLabels.push({ x: pt.x, y: labelY });

      const anchor = pt.x > 610 ? "end" : pt.x < 150 ? "start" : "middle";
      g.appendChild(
        svgEl(
          "text",
          {
            x: pt.x,
            y: labelY,
            "text-anchor": anchor,
            fill: "#102A43",
            stroke: "#FFFFFF",
            "stroke-width": 4,
            "paint-order": "stroke",
            "font-size": 11.5,
            "font-weight": 700,
            "font-family": "system-ui, sans-serif",
          },
          shortLabel(dest.name, 22)
        )
      );
      g.appendChild(
        svgEl(
          "title",
          null,
          `${dest.name} (${st})${dest.has_accessible_entrance ? " — step-free entrance available" : ""}${dest.has_closed_entrance ? " — entrance closed" : ""}`
        )
      );

      const activate = () => {
        if (bestRoute) {
          selectRoute(bestRoute.route_id, true);
        }
      };
      g.addEventListener("click", activate);
      g.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          activate();
        }
      });

      destLayer.appendChild(g);
    });
    svg.appendChild(destLayer);
  }

  /* ------------------------------------------------------------------
   * Equivalent Textual Itinerary & Pre-Departure Critical Barriers
   * ------------------------------------------------------------------ */

  function selectRoute(routeId, shouldAnnounce) {
    state.selectedRouteId = routeId;
    if (!state.lastPlan) return;
    renderSchematic(state.lastPlan);
    renderSelectedItinerary(state.lastPlan);
    // Update selected border styling on cards
    document.querySelectorAll(".route-card[data-route-id]").forEach((card) => {
      card.classList.toggle("is-selected", card.dataset.routeId === routeId);
    });
    if (shouldAnnounce) {
      const route = findRouteById(state.lastPlan, routeId);
      if (route) {
        announce(
          `Showing step-by-step itinerary for ${route.destination_name}, ${route.entrance_label}, status ${route.status}.`
        );
      }
    }
  }

  function renderSelectedItinerary(plan) {
    const container = byId("itinerary-content");
    container.textContent = "";

    const route = findRouteById(plan, state.selectedRouteId);
    if (!route) {
      container.appendChild(
        el(
          "p",
          { className: "field-hint" },
          "No candidate routes found for the selected category and radius. Try widening the radius or changing the category."
        )
      );
      return;
    }

    const out = route.outbound;
    const m = out.metrics;
    const header = el("div", { className: "route-card-top" });
    const titleWrap = el("div");
    titleWrap.appendChild(
      el("h4", { className: "route-title" }, `${route.destination_name} — ${route.entrance_label}`)
    );
    titleWrap.appendChild(
      el(
        "p",
        { className: "route-subtitle" },
        `${out.route_label} · Total walk ${m.total_walk_m} m · Longest stretch ${m.longest_uninterrupted_walk_m} m · Est. ${m.total_duration_min} min (arrive ~${formatTimeShort(out.estimated_arrival_time)})`
      )
    );
    header.appendChild(titleWrap);
    header.appendChild(
      el("span", { className: `status-badge status-${route.status}` }, statusLabel(route.status))
    );
    container.appendChild(header);

    // Pre-departure critical barriers summary
    const itinerary = route.itinerary || { steps: [], critical_barriers_before_start: [] };
    const barriers = itinerary.critical_barriers_before_start || [];
    const barrierBox = el("div", {
      className: barriers.length === 0 ? "barrier-summary barrier-clear" : "barrier-summary",
    });
    if (barriers.length === 0) {
      barrierBox.appendChild(
        el(
          "strong",
          null,
          "\u2713 Before you start: No blocking barriers or missing verifications flagged on this simulated route."
        )
      );
      if ((m.elevator_dependencies || []).length > 0) {
        barrierBox.appendChild(
          el(
            "p",
            { className: "field-hint" },
            `Key dependency to note before departing: Elevator(s) ${m.elevator_dependencies.join(", ")}.`
          )
        );
      }
    } else {
      barrierBox.appendChild(
        el("strong", null, "\u26A0 Critical barriers & items to check before you start:")
      );
      const bList = el("ul", { className: "detail-list" });
      barriers.forEach((b) => bList.appendChild(el("li", null, b)));
      barrierBox.appendChild(bList);
    }
    container.appendChild(barrierBox);

    // Step-by-step directions ordered list
    const ol = el("ol", { className: "itinerary-steps" });
    (itinerary.steps || []).forEach((step) => {
      const li = el("li", { className: "itinerary-step" });
      const envTag = step.indoor ? "Indoor" : "Outdoor";
      li.appendChild(
        el(
          "strong",
          null,
          `${step.mode_label}: ${step.from_label} \u2192 ${step.to_label} (${step.distance_m} m, ~${step.duration_min} min, ${envTag})`
        )
      );

      if ((step.seating_notes || []).length > 0) {
        const sList = el("ul", { className: "detail-list" });
        step.seating_notes.forEach((note) => sList.appendChild(el("li", null, `Seating: ${note}`)));
        li.appendChild(sList);
      }
      if ((step.cautions || []).length > 0) {
        const cList = el("ul", { className: "detail-list" });
        step.cautions.forEach((c) => cList.appendChild(el("li", null, `Access detail: ${c}`)));
        li.appendChild(cList);
      }
      ol.appendChild(li);
    });
    container.appendChild(ol);

    // Separate return journey summary if requested
    if (route.return_journey) {
      const ret = route.return_journey;
      const retBox = el("div", {
        className: ret.status === "COMPATIBLE" ? "barrier-summary barrier-clear" : "barrier-summary",
        style: "margin-top: 0.85rem;",
      });
      retBox.appendChild(
        el("strong", null, `Return journey assessment: ${statusLabel(ret.status)}`)
      );
      if (ret.departure_time && ret.estimated_arrival_time) {
        retBox.appendChild(
          el(
            "p",
            { className: "field-hint" },
            `Return depart ${formatTimeShort(ret.departure_time)} \u2192 arrive ~${formatTimeShort(ret.estimated_arrival_time)}`
          )
        );
      }
      const rIssues = []
        .concat(ret.blocking_reasons || [])
        .concat(ret.unknown_reasons || [])
        .concat(ret.warnings || []);
      if (rIssues.length > 0) {
        const ul = el("ul", { className: "detail-list" });
        rIssues.forEach((issue) => ul.appendChild(el("li", null, issue)));
        retBox.appendChild(ul);
      }
      container.appendChild(retBox);
    }
  }

  /* ------------------------------------------------------------------
   * Recommendations (COMPATIBLE, UNKNOWN, Why Closer Ruled Out, INCOMPATIBLE)
   * ------------------------------------------------------------------ */

  function renderFallbackBox(plan) {
    const box = byId("fallback-box");
    const opts = plan.fallback_options_to_investigate || [];
    if ((plan.compatible || []).length > 0 || opts.length === 0) {
      box.hidden = true;
      box.textContent = "";
      return;
    }
    box.textContent = "";
    box.appendChild(
      el(
        "strong",
        null,
        "\u26A0 No compatible route meets every mandatory requirement right now. Options to investigate (availability not guaranteed):"
      )
    );
    const ul = el("ul");
    opts.forEach((item) => ul.appendChild(el("li", null, item)));
    box.appendChild(ul);
    box.hidden = false;
  }

  function buildStatPill(label, value) {
    const pill = el("div", { className: "stat-pill" });
    pill.appendChild(el("span", null, label));
    pill.appendChild(el("strong", null, value));
    return pill;
  }

  function buildRouteCard(ev) {
    const out = ev.outbound;
    const m = out.metrics;
    const fresh = ev.data_freshness || {};
    const card = el("article", {
      className: ev.route_id === state.selectedRouteId ? "route-card is-selected" : "route-card",
      dataset: { routeId: ev.route_id },
    });

    const top = el("div", { className: "route-card-top" });
    const titleGroup = el("div");
    const rankPrefix = ev.rank ? `#${ev.rank} ` : "";
    titleGroup.appendChild(el("h4", { className: "route-title" }, `${rankPrefix}${ev.destination_name}`));
    titleGroup.appendChild(
      el(
        "p",
        { className: "route-subtitle" },
        `${out.route_label} · Entrance: ${ev.entrance_label} · Hours: ${out.destination_hours}`
      )
    );
    top.appendChild(titleGroup);
    top.appendChild(
      el("span", { className: `status-badge status-${ev.status}` }, statusLabel(ev.status))
    );
    card.appendChild(top);

    // Core numeric metrics grid
    const stats = el("div", { className: "stats-grid" });
    stats.appendChild(
      buildStatPill(
        "Estimated time",
        `${m.total_duration_min} min (arr. ${formatTimeShort(out.estimated_arrival_time)})`
      )
    );
    stats.appendChild(buildStatPill("Total walking", `${m.total_walk_m} m`));
    stats.appendChild(
      buildStatPill(
        "Longest uninterrupted walk",
        `${m.longest_uninterrupted_walk_m} m (final ${m.final_stretch_after_last_bench_m} m)`
      )
    );
    const usableCount = (out.usable_rests || []).length;
    const unavailCount = (out.unavailable_rests || []).length;
    const restText =
      unavailCount > 0
        ? `${usableCount} usable (${unavailCount} unavailable)`
        : `${usableCount} usable seat(s)`;
    stats.appendChild(buildStatPill("Resting opportunities", restText));
    const elevs = m.elevator_dependencies || [];
    stats.appendChild(
      buildStatPill("Dependencies", elevs.length > 0 ? elevs.join(", ") : "None (elevator-free)")
    );
    stats.appendChild(
      buildStatPill("Indoor walking", `${Math.round((m.indoor_walk_ratio || 0) * 100)}%`)
    );
    card.appendChild(stats);

    // Reasons / Transparent Ranking / Missing Verification
    if (ev.status === "COMPATIBLE" && (out.ranking_explanation || []).length > 0) {
      const ul = el("ul", { className: "detail-list" });
      out.ranking_explanation.forEach((note) => ul.appendChild(el("li", null, note)));
      card.appendChild(ul);
    }

    if ((out.blocking_reasons || []).length > 0) {
      card.appendChild(el("strong", null, "Mandatory barriers:"));
      const ul = el("ul", { className: "detail-list" });
      out.blocking_reasons.forEach((r) => ul.appendChild(el("li", null, r)));
      card.appendChild(ul);
    }

    if ((out.unknown_reasons || []).length > 0 || (out.facts_to_verify || []).length > 0) {
      card.appendChild(el("strong", null, "Specific facts to verify before travelling:"));
      const ul = el("ul", { className: "detail-list" });
      const items = (out.facts_to_verify || []).length > 0 ? out.facts_to_verify : out.unknown_reasons;
      items.forEach((f) => ul.appendChild(el("li", null, f)));
      card.appendChild(ul);
    }

    if ((fresh.missing_information || []).length > 0) {
      card.appendChild(
        el(
          "p",
          { className: "freshness-meta" },
          `Missing fixture fields: ${fresh.missing_information.join("; ")}`
        )
      );
    }

    if (ev.return_journey) {
      card.appendChild(
        el(
          "p",
          { className: "freshness-meta" },
          `Return leg: ${statusLabel(ev.return_journey.status)}${
            (ev.return_journey.blocking_reasons || []).length > 0
              ? ` — ${ev.return_journey.blocking_reasons.join("; ")}`
              : ""
          }`
        )
      );
    }

    // Footer with freshness metadata + itinerary button
    const footer = el("div", { className: "card-footer-actions" });
    const ageTxt =
      fresh.data_age_days !== null && fresh.data_age_days !== undefined
        ? `${fresh.data_age_days} day(s) old${fresh.is_stale ? " (STALE)" : ""}`
        : "age unknown";
    footer.appendChild(
      el(
        "span",
        { className: "freshness-meta" },
        `Source: ${fresh.source || "fictional fixture"} · Verified: ${ageTxt}`
      )
    );

    const viewBtn = el(
      "button",
      { type: "button", className: "btn-secondary" },
      "Show directions & highlight on map"
    );
    viewBtn.addEventListener("click", () => {
      selectRoute(ev.route_id, true);
      byId("itinerary-container").scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
    footer.appendChild(viewBtn);
    card.appendChild(footer);

    return card;
  }

  function renderRecommendations(plan) {
    const compatList = byId("compatible-list");
    const unknownList = byId("unknown-list");
    const closerList = byId("closer-ruled-out-list");
    const incompatList = byId("incompatible-list");

    compatList.textContent = "";
    unknownList.textContent = "";
    closerList.textContent = "";
    incompatList.textContent = "";

    const compat = plan.compatible || [];
    if (compat.length === 0) {
      compatList.appendChild(
        el(
          "p",
          { className: "field-hint" },
          "No compatible journeys meet all mandatory constraints under current conditions."
        )
      );
    } else {
      compat.forEach((ev) => compatList.appendChild(buildRouteCard(ev)));
    }

    const unknown = plan.unknown || [];
    if (unknown.length === 0) {
      unknownList.appendChild(
        el("p", { className: "field-hint" }, "No routes are currently classified as UNKNOWN.")
      );
    } else {
      unknown.forEach((ev) => unknownList.appendChild(buildRouteCard(ev)));
    }

    const closer = plan.closer_ruled_out || [];
    byId("closer-ruled-out-count").textContent = String(closer.length);
    if (closer.length === 0) {
      closerList.appendChild(
        el("p", { className: "field-hint" }, "No closer destination or route was ruled out.")
      );
    } else {
      closer.forEach((item) => {
        const box = el("article", { className: "route-card" });
        const top = el("div", { className: "route-card-top" });
        const distTxt =
          item.straight_line_distance_m !== null && item.straight_line_distance_m !== undefined
            ? ` (~${item.straight_line_distance_m} m straight-line)`
            : "";
        top.appendChild(
          el("h4", { className: "route-title" }, `${item.destination_name}${distTxt}`)
        );
        top.appendChild(
          el("span", { className: `status-badge status-${item.status}` }, statusLabel(item.status))
        );
        box.appendChild(top);
        box.appendChild(el("p", { className: "route-subtitle" }, `Entrance: ${item.entrance_label}`));
        const ul = el("ul", { className: "detail-list" });
        (item.blocking_reasons || []).forEach((r) => ul.appendChild(el("li", null, r)));
        (item.unknown_reasons || []).forEach((r) => ul.appendChild(el("li", null, r)));
        (item.facts_to_verify || []).forEach((f) => ul.appendChild(el("li", null, `Verify: ${f}`)));
        box.appendChild(ul);
        closerList.appendChild(box);
      });
    }

    const incompat = plan.incompatible || [];
    byId("incompatible-disclosure-count").textContent = String(incompat.length);
    if (incompat.length === 0) {
      incompatList.appendChild(
        el("p", { className: "field-hint" }, "No incompatible routes for the current criteria.")
      );
    } else {
      incompat.forEach((ev) => incompatList.appendChild(buildRouteCard(ev)));
    }
  }

  /* ------------------------------------------------------------------
   * Collapsible Developer Observability & Simulated Impact Panel
   * ------------------------------------------------------------------ */

  function renderObservabilityTrace(trace, fallbackPlan) {
    const summaryEl = byId("dev-constraints-summary");
    const providerEl = byId("dev-provider-status");
    const modelEl = byId("dev-model-metrics");
    const stagesEl = byId("dev-stage-walkthrough");
    const traceBody = byId("dev-trace-body");
    const rawPre = byId("dev-raw-json");

    summaryEl.textContent = "";
    providerEl.textContent = "";
    modelEl.textContent = "";
    stagesEl.textContent = "";
    traceBody.textContent = "";

    if (!trace) {
      summaryEl.appendChild(
        el("p", { className: "field-hint" }, "No local request trace recorded yet.")
      );
      rawPre.textContent = "{}";
      return;
    }

    summaryEl.appendChild(
      el(
        "p",
        null,
        `Request ID: ${trace.request_id} · Pseudonymous Session: ${trace.session_id} · ` +
          `Execution time: ${trace.execution_time_ms} ms · Failures: ${trace.failures} · Retries: ${trace.retries}`
      )
    );

    Object.entries(trace.provider_availability || {}).forEach(([k, v]) => {
      providerEl.appendChild(buildStatPill(k.replace(/_/g, " "), String(v)));
    });

    const mm = trace.model_metrics || {};
    const modelLine =
      mm.status === "available"
        ? `Model calls: ${mm.model_calls} · Mean latency: ${mm.mean_latency_ms} ms · Tokens (in/out/total): ${mm.input_tokens}/${mm.output_tokens}/${mm.total_tokens}`
        : `Model calls / latency / tokens: UNAVAILABLE (${mm.status || "unavailable_offline"}) — ${mm.note || "Gemini disabled offline."}`;
    modelEl.appendChild(el("p", { className: "field-hint" }, modelLine));

    const stages = trace.stages || {};

    // Stage 1: Requirements
    const s1 = el("div", { className: "trace-stage-card" });
    s1.appendChild(el("h4", null, "1. Requirements applied (sanitized — no raw chat/medical/GPS)"));
    const mand = Object.entries((stages.requirements || {}).mandatory || {}).filter(
      ([, v]) => v !== false && v !== null && v !== undefined
    );
    const prefs = Object.entries((stages.requirements || {}).preferences || {}).filter(
      ([, v]) => v !== false && v !== null && v !== undefined
    );
    s1.appendChild(
      el(
        "p",
        null,
        `Mandatory: ${mand.length ? mand.map(([k, v]) => `${k}=${v}`).join(", ") : "none"}`
      )
    );
    s1.appendChild(
      el(
        "p",
        { className: "field-hint" },
        `Preferences: ${prefs.length ? prefs.map(([k, v]) => `${k}=${v}`).join(", ") : "none"}`
      )
    );
    stagesEl.appendChild(s1);

    // Stage 2: Tool Selection / Dispatch
    const ts = stages.tool_selection || {};
    const s2 = el("div", { className: "trace-stage-card" });
    s2.appendChild(el("h4", null, "2. Tool selection & local ADK/OpenTelemetry spans"));
    s2.appendChild(
      el(
        "p",
        null,
        `Dispatch mode: ${ts.dispatch_mode || "direct_local_python_dispatch"} · ` +
          `${(ts.tool_calls || []).length} tool call(s) · ${(trace.adk_otel_spans || []).length} local OTel span(s)`
      )
    );
    stagesEl.appendChild(s2);

    // Stage 3: Route Candidates
    const cands = stages.route_candidates || [];
    const s3 = el("div", { className: "trace-stage-card" });
    s3.appendChild(el("h4", null, `3. Route candidates evaluated (${cands.length})`));
    const cList = el("ul", { className: "detail-list" });
    cands.forEach((c) => {
      cList.appendChild(
        el(
          "li",
          null,
          `${c.route_id} (${c.destination_name}, ${c.entrance_label}): ${c.total_walk_m} m total, ${c.longest_uninterrupted_walk_m} m longest stretch, ${c.duration_min} min -> ${c.status}`
        )
      );
    });
    if (cands.length === 0) cList.appendChild(el("li", null, "No candidate routes matched."));
    s3.appendChild(cList);
    stagesEl.appendChild(s3);

    // Stage 4: Constraint Checks
    const checks = stages.constraint_checks || [];
    const s4 = el("div", { className: "trace-stage-card" });
    s4.appendChild(el("h4", null, "4. Deterministic constraint checks per candidate"));
    const ckList = el("ul", { className: "detail-list" });
    checks.forEach((item) => {
      const summaryPairs = Object.entries(item.checks || {})
        .filter(([, st]) => st !== "NOT_REQUIRED")
        .map(([k, st]) => `${k}:${st}`)
        .join(" · ");
      ckList.appendChild(el("li", null, `${item.route_id} [${item.status}]: ${summaryPairs}`));
    });
    s4.appendChild(ckList);
    stagesEl.appendChild(s4);

    // Stage 5: Rejections & Unknowns
    const rejs = stages.rejections_and_unknowns || [];
    const s5 = el("div", { className: "trace-stage-card" });
    s5.appendChild(el("h4", null, `5. Rejections & unknown verifications (${rejs.length})`));
    if (rejs.length === 0) {
      s5.appendChild(el("p", { className: "field-hint" }, "All evaluated candidates passed mandatory rules."));
    } else {
      const rList = el("ul", { className: "detail-list" });
      rejs.forEach((r) => {
        const why = []
          .concat(r.blocking_reasons || [])
          .concat(r.unknown_reasons || [])
          .join("; ");
        rList.appendChild(el("li", null, `${r.route_id} (${r.status}): ${why}`));
      });
      s5.appendChild(rList);
    }
    stagesEl.appendChild(s5);

    // Stage 6: Final Recommendation vs Nearest-First Baseline
    const fin = stages.final_recommendation || {};
    const cmp = fin.baseline_comparison || {};
    const s6 = el("div", { className: "trace-stage-card" });
    s6.appendChild(el("h4", null, "6. Final recommendation vs. Nearest-First baseline"));
    s6.appendChild(
      el(
        "p",
        null,
        fin.top_route_id
          ? `AccessAI: ${fin.top_destination_name} (${fin.top_route_id}, COMPATIBLE)`
          : "AccessAI: Abstained (no route met all mandatory requirements)"
      )
    );
    if (cmp.has_candidates) {
      s6.appendChild(
        el(
          "p",
          { className: "field-hint" },
          `Nearest-First baseline: ${cmp.nearest_destination_name} (${cmp.baseline_route_id}) -> ` +
            `${cmp.baseline_route_status}${cmp.baseline_mandatory_violation ? " (MANDATORY VIOLATION)" : ""}`
        )
      );
    }
    stagesEl.appendChild(s6);

    // Stage 7: Replanning
    const rp = stages.replanning;
    const s7 = el("div", { className: "trace-stage-card" });
    s7.appendChild(el("h4", null, "7. Replanning event"));
    if (!rp) {
      s7.appendChild(el("p", { className: "field-hint" }, "Initial search (no replanning diff on this request)."));
    } else {
      s7.appendChild(
        el(
          "p",
          null,
          `${rp.trigger_label}: ${rp.previous_top_route_id || "none"} \u2192 ${rp.new_top_route_id || "none"} ` +
            `(${rp.recommendation_changed ? "changed" : "unchanged"})`
        )
      );
      if ((rp.factual_reasons || []).length > 0) {
        const ul = el("ul", { className: "detail-list" });
        rp.factual_reasons.forEach((reason) => ul.appendChild(el("li", null, reason)));
        s7.appendChild(ul);
      }
    }
    stagesEl.appendChild(s7);

    // Actual tool-call table
    const calls = (ts.tool_calls || []).length > 0 ? ts.tool_calls : (fallbackPlan ? fallbackPlan.tool_trace || [] : []);
    calls.forEach((entry) => {
      const tr = el("tr");
      tr.appendChild(el("td", null, entry.tool));
      tr.appendChild(el("td", null, String(entry.elapsed_ms)));
      tr.appendChild(el("td", null, entry.result_summary));
      const argCell = el("td");
      argCell.appendChild(el("code", null, JSON.stringify(entry.args)));
      tr.appendChild(argCell);
      traceBody.appendChild(tr);
    });

    rawPre.textContent = JSON.stringify(trace, null, 2);
  }

  function renderDeveloperPanel(plan, obsSnapshot) {
    const impactBody = byId("dev-impact-body");
    const barriersEl = byId("dev-barriers-summary");
    const traceSelect = byId("dev-trace-select");

    impactBody.textContent = "";
    barriersEl.textContent = "";

    const snap = obsSnapshot || (plan ? plan.observability : null);
    if (!snap) {
      renderObservabilityTrace(null, plan);
      return;
    }

    const c = snap.counts || {};
    const cmp = snap.strategy_comparison || {};
    const fmtPct = (obj) =>
      obj && obj.percent !== null && obj.percent !== undefined ? `${obj.percent}%` : "N/A";

    const rows = [
      [
        "Closest destination / shortest route unsuitable",
        (cmp.closest_destination_unsuitable || {}).ratio_label || "0 / 0",
        `${fmtPct(cmp.closest_destination_unsuitable)} of simulated searches with candidates`,
      ],
      [
        "AccessAI found compatible alternative (when nearest unsuitable)",
        (cmp.accessai_found_alternative_when_nearest_unsuitable || {}).ratio_label || "0 / 0",
        `${fmtPct(cmp.accessai_found_alternative_when_nearest_unsuitable)} (overall ${(cmp.accessai_found_alternative_overall || {}).ratio_label || "0 / 0"})`,
      ],
      [
        "AccessAI reported uncertainty or no feasible journey",
        (cmp.uncertainty_or_no_feasible_reported || {}).ratio_label || "0 / 0",
        `${fmtPct(cmp.uncertainty_or_no_feasible_reported)} honest abstentions`,
      ],
      [
        "Mandatory constraint violations (Nearest-First baseline vs. AccessAI)",
        `Baseline ${(cmp.baseline_mandatory_violations || {}).ratio_label || "0 / 0"} vs. AccessAI ${(cmp.accessai_mandatory_violations || {}).ratio_label || "0 / 0"}`,
        `Baseline violation rate: ${fmtPct(cmp.baseline_mandatory_violations)}`,
      ],
      [
        "Successful replans",
        (cmp.successful_replans || {}).ratio_label || "0 / 0",
        `${c.elevator_disruptions || 0} search(es) encountered elevator disruptions`,
      ],
      [
        "Simulated journeys evaluated",
        `${c.journeys_evaluated || 0} total (${c.searches || 0} search(es))`,
        `Compatible: ${c.compatible_options || 0} · Unknown: ${c.unknown_options || 0} · Incompatible: ${c.incompatible_options || 0}`,
      ],
    ];

    rows.forEach(([metric, ratio, note]) => {
      const tr = el("tr");
      tr.appendChild(el("td", null, metric));
      tr.appendChild(el("td", null, ratio));
      tr.appendChild(el("td", null, note));
      impactBody.appendChild(tr);
    });

    const barrierEntries = Object.entries(c.barriers_by_type || {}).sort((a, b) => b[1] - a[1]);
    barriersEl.appendChild(
      el(
        "p",
        { className: "field-hint" },
        `Barriers detected (${c.barriers_detected_total || 0} total): ${
          barrierEntries.length > 0
            ? barrierEntries.map(([k, v]) => `${k.replace(/_/g, " ")} (${v})`).join(", ")
            : "none yet"
        }`
      )
    );

    // Populate recent request selector
    const selectedTrace = snap.selected_trace;
    traceSelect.textContent = "";
    (snap.recent_requests || []).forEach((item) => {
      const opt = el(
        "option",
        { value: item.request_id },
        `${item.request_id} — ${item.outcome}${item.replan_triggered ? " [replan]" : ""} (${item.execution_time_ms} ms)`
      );
      if (selectedTrace && item.request_id === selectedTrace.request_id) {
        opt.selected = true;
      }
      traceSelect.appendChild(opt);
    });

    renderObservabilityTrace(selectedTrace, plan);
  }

  function bindTraceSelector() {
    const select = byId("dev-trace-select");
    if (!select) return;
    select.addEventListener("change", async () => {
      const reqId = select.value;
      if (!reqId) return;
      try {
        const res = await apiGet(`/api/observability?request_id=${encodeURIComponent(reqId)}`);
        if (res.ok && res.data) {
          renderDeveloperPanel(state.lastPlan, res.data);
          announce(`Loaded developer trace ${reqId}.`);
        }
      } catch (err) {
        showFormError(`Could not load request trace: ${err.message}`);
      }
    });
  }

  /* ------------------------------------------------------------------
   * Text size, Map/Text view tabs, Preferences, Reduced Endurance & Reset
   * ------------------------------------------------------------------ */

  function bindTextSizeControls() {
    const buttons = [byId("font-size-100"), byId("font-size-115"), byId("font-size-130")];
    buttons.forEach((btn) => {
      if (!btn) return;
      btn.addEventListener("click", () => {
        const scale = btn.dataset.scale || "100";
        if (scale === "100") {
          document.documentElement.removeAttribute("data-text-scale");
        } else {
          document.documentElement.setAttribute("data-text-scale", scale);
        }
        buttons.forEach((other) => {
          if (other) other.setAttribute("aria-pressed", other === btn ? "true" : "false");
        });
        announce(`Text size set to ${scale} percent.`);
      });
    });
  }

  function bindViewTabs() {
    const tabBoth = byId("tab-both");
    const tabText = byId("tab-text-only");
    const mapBox = byId("schematic-container");

    function setMode(mode) {
      const textOnly = mode === "text";
      mapBox.hidden = textOnly;
      tabBoth.setAttribute("aria-selected", textOnly ? "false" : "true");
      tabText.setAttribute("aria-selected", textOnly ? "true" : "false");
      announce(textOnly ? "Switched to text itinerary only view." : "Switched to map and text view.");
    }

    tabBoth.addEventListener("click", () => setMode("both"));
    tabText.addEventListener("click", () => setMode("text"));

    [tabBoth, tabText].forEach((tab) => {
      tab.addEventListener("keydown", (ev) => {
        if (ev.key === "ArrowRight" || ev.key === "ArrowLeft") {
          ev.preventDefault();
          const target = ev.currentTarget === tabBoth ? tabText : tabBoth;
          target.focus();
          target.click();
        }
      });
    });
  }

  function bindFormLiveUpdates() {
    const form = byId("journey-form");
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      window.clearTimeout(state.debounceTimer);
      runPlan({ trigger: "submit", comparePrevious: false });
    });

    const immediateIds = [
      "origin-select",
      "category-select",
      "req-step-free",
      "req-wheelchair",
      "req-elevator",
      "req-washroom",
      "req-transit",
      "req-weather",
      "pref-indoor",
      "pref-shelter",
      "pref-seating",
      "pref-no-elev",
      "eval-return",
    ];
    immediateIds.forEach((id) => {
      const node = byId(id);
      if (!node) return;
      node.addEventListener("change", () => {
        state.activePresetId = null;
        updatePresetButtonsState();
        runPlan({ trigger: "profile_edit", comparePrevious: false });
      });
    });

    const debouncedIds = [
      "radius-input",
      "total-walk-input",
      "continuous-walk-input",
      "doorway-input",
      "slope-input",
      "departure-input",
      "return-departure-input",
    ];
    debouncedIds.forEach((id) => {
      const node = byId(id);
      if (!node) return;
      node.addEventListener("input", () => {
        state.activePresetId = null;
        updatePresetButtonsState();
        if (id === "continuous-walk-input" && node.value.trim() !== "150") {
          state.enduranceOverrideActive = false;
          updateEnduranceButtonUI();
        }
        window.clearTimeout(state.debounceTimer);
        state.debounceTimer = window.setTimeout(() => {
          runPlan({ trigger: "profile_edit", comparePrevious: false });
        }, 300);
      });
    });
  }

  function bindReducedEnduranceAndReset() {
    byId("sim-reduced-endurance-btn").addEventListener("click", async () => {
      const previousPlan = state.lastPlan;
      const input = byId("continuous-walk-input");
      if (!state.enduranceOverrideActive) {
        state.priorContinuousLimit = (input.value || "").trim() || "300";
        input.value = "150";
        state.enduranceOverrideActive = true;
        updateEnduranceButtonUI();
        await runPlan({
          trigger: "endurance",
          triggerLabel: `Reduced continuous walking limit (${state.priorContinuousLimit} m \u2192 150 m)`,
          comparePrevious: true,
          previousPlanOverride: previousPlan,
        });
      } else {
        input.value = state.priorContinuousLimit || "300";
        state.enduranceOverrideActive = false;
        updateEnduranceButtonUI();
        await runPlan({
          trigger: "endurance",
          triggerLabel: `Restored continuous walking limit (150 m \u2192 ${input.value} m)`,
          comparePrevious: true,
          previousPlanOverride: previousPlan,
        });
      }
    });

    byId("dismiss-replan-btn").addEventListener("click", () => {
      byId("replan-panel").hidden = true;
      announce("Cleared replanning comparison panel.");
    });

    byId("reset-demo-btn").addEventListener("click", async () => {
      try {
        const res = await apiPost("/api/reset", {});
        if (!res.ok) {
          showFormError("Failed to reset local demo state.");
          return;
        }
        state.bootstrap = res.data.bootstrap;
        state.enduranceOverrideActive = false;
        updateEnduranceButtonUI();
        renderDisruptionControls(state.bootstrap.disruption_controls);
        byId("replan-panel").hidden = true;
        byId("prefs-feedback").textContent = "Local demo clock, operational SQLite fixtures, and saved preferences were reset.";
        byId("prefs-consent").checked = false;

        const firstPreset = (state.bootstrap.presets || [])[0];
        if (firstPreset) {
          state.activePresetId = firstPreset.preset_id;
          applyParamsToForm(firstPreset.params, firstPreset.prompt);
          updatePresetButtonsState();
        }
        await runPlan({ trigger: "reset", comparePrevious: false });
        announce("Demo reset to clean initial simulated conditions.");
      } catch (err) {
        showFormError(`Error resetting demo: ${err.message}`);
      }
    });
  }

  function bindPreferenceControls() {
    const feedback = byId("prefs-feedback");
    const consent = byId("prefs-consent");

    byId("prefs-save-btn").addEventListener("click", async () => {
      const payload = readFormPayload();
      const validationError = validatePayload(payload);
      if (validationError) {
        feedback.textContent = validationError;
        return;
      }
      try {
        const res = await apiPost("/api/preferences", {
          action: "save",
          user_id: PREFS_USER_ID,
          consent_granted: consent.checked,
          step_free_required: payload.step_free_required,
          wheelchair_required: payload.wheelchair_required,
          min_doorway_width_cm: payload.min_doorway_width_cm,
          elevator_required: payload.elevator_required,
          max_total_walk_m: payload.max_total_walk_m,
          max_continuous_walk_m: payload.max_continuous_walk_m,
          max_slope_percent: payload.max_slope_percent,
          accessible_washroom_required: payload.accessible_washroom_required,
          accessible_transit_required: payload.accessible_transit_required,
          avoid_severe_weather_barriers: payload.avoid_severe_weather_barriers,
          prefer_indoor: payload.prefer_indoor,
          prefer_weather_shelter: payload.prefer_weather_shelter,
          prefer_avoid_single_elevator_dependency: payload.prefer_avoid_single_elevator_dependency,
        });
        if (res.data.status !== "saved" && res.data.status !== "updated") {
          feedback.textContent =
            res.data.message || "Explicit permission checkbox is required before saving locally.";
        } else {
          feedback.textContent = `Saved locally in SQLite (${res.data.elapsed_ms} ms).`;
        }
        announce(feedback.textContent);
      } catch (err) {
        feedback.textContent = `Error saving preferences: ${err.message}`;
      }
    });

    byId("prefs-load-btn").addEventListener("click", async () => {
      try {
        const res = await apiPost("/api/preferences", {
          action: "get",
          user_id: PREFS_USER_ID,
        });
        const prefs = res.data.preferences || {};
        if (Object.keys(prefs).length === 0) {
          feedback.textContent = "No saved local preferences found.";
          announce(feedback.textContent);
          return;
        }
        applyParamsToForm(prefs);
        state.activePresetId = null;
        updatePresetButtonsState();
        feedback.textContent = `Loaded ${Object.keys(prefs).length} saved preference field(s) from SQLite.`;
        await runPlan({ trigger: "load_prefs", comparePrevious: false });
      } catch (err) {
        feedback.textContent = `Error loading preferences: ${err.message}`;
      }
    });

    byId("prefs-delete-btn").addEventListener("click", async () => {
      try {
        const res = await apiPost("/api/preferences", {
          action: "delete",
          user_id: PREFS_USER_ID,
        });
        feedback.textContent =
          res.data.message || "Saved local preferences were deleted from SQLite.";
        announce(feedback.textContent);
      } catch (err) {
        feedback.textContent = `Error deleting preferences: ${err.message}`;
      }
    });
  }

  /* ------------------------------------------------------------------
   * Initialization
   * ------------------------------------------------------------------ */

  async function init() {
    bindTextSizeControls();
    bindViewTabs();
    bindFormLiveUpdates();
    bindReducedEnduranceAndReset();
    bindPreferenceControls();
    bindTraceSelector();

    try {
      const res = await apiGet("/api/bootstrap");
      if (!res.ok) {
        showFormError("Failed to load AccessAI local bootstrap data.");
        return;
      }
      state.bootstrap = res.data;
      if (byId("mode-label-text") && res.data.mode_label) {
        byId("mode-label-text").textContent = res.data.mode_label;
      }
      if (byId("departure-input") && res.data.demo_now) {
        byId("departure-input").value = res.data.demo_now;
      }
      renderOrigins(res.data.origins);
      renderPresets(res.data.presets);
      renderDisruptionControls(res.data.disruption_controls);

      const defaultPreset = (res.data.presets || [])[0];
      if (defaultPreset) {
        state.activePresetId = defaultPreset.preset_id;
        applyParamsToForm(defaultPreset.params, defaultPreset.prompt);
        updatePresetButtonsState();
      }
      await runPlan({ trigger: "init", comparePrevious: false });
    } catch (err) {
      showFormError(`Failed to initialize AccessAI local UI: ${err.message}`);
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
