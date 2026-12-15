# AccessAI — 3-Minute Competition Video Script & Elevator Pitches (`DEMO.md`)

> **Honesty & Offline Demo Notice**: This script was rehearsed directly against the local AccessAI offline interface (`app/web_server.py`) and synthetic downtown-Toronto-inspired SQLite fixtures (`data/accessai_ops.db`). All route calculations, disruption updates, replanning diffs, and developer traces run locally in deterministic Python with **`ACCESSAI_ENABLE_GEMINI=false`**. Never imply during recording that live Gemini inference or real-world navigation is active or verified.

---

## Pre-Recording Reset & Startup Checklist

Run these commands locally before every recording take to guarantee repeatable results:

```bash
cd /usr/local/google/home/benzaidfoued/work/AccessAI

# 1. Reset demo clock, operational SQLite fixtures, preferences & local logs
uv run --no-sync python -m app.db_cli reset

# 2. Launch the local offline web interface (separate from ADK Web on :8000)
uv run --no-sync python -m app.web_server --host 127.0.0.1 --port 8080
```

1. Open `http://127.0.0.1:8080` in your browser at 100% zoom (1280×720 or 1920×1080 capture).
2. Confirm the top-right badge displays **`Offline demonstration — simulated journey data`**.
3. Confirm the **Developer observability & simulated impact** disclosure at the bottom starts **collapsed**.
4. Click **Reset demo** once inside the UI if needed between takes so all disruption toggles are off and observability counters reset cleanly.

---

## 3-Minute Competition Video Script (Rehearsed Against Seed Data)

### Segment 1 — `00:00–00:25` · Open with a Relatable Mobility Barrier
- **Exact Narration**:
  > *"Imagine needing to collect medication from a pharmacy just a few hundred metres away. You’re recovering from leg surgery, and the front entrance has steps — while the back ramp is closed for resurfacing. The next pharmacy has an elevator, but it stopped working this morning. Wouldn’t you want to know that before leaving home? AccessAI checks the whole journey against your needs, right down to the distance between places where you can sit and rest."*
- **What to Display**: Full AccessAI home screen showing the title **AccessAI**, tagline **"Find a journey that works for you."**, and the **"Offline demonstration — simulated journey data"** badge.
- **Clicks / Inputs**: None (steady establishing frame).
- **Expected Behavior (Rehearsed)**: Default screen is cleanly loaded with high-contrast WCAG 2.2 AA layout, example mobility presets bar visible, and local simulated SVG schematic map rendered on the right.
- **Viewer Focus**: Header tagline *"Find a journey that works for you."* and the simulated schematic map showing origins, routes, benches, elevators, and stairs.

---

### Segment 2 — `00:25–00:45` · Introduce AccessAI and Its Purpose
- **Exact Narration**:
  > *"Built for the Agents for Good category with Google ADK v2, AccessAI answers one central question: can this person complete the entire journey given their mobility needs and today’s conditions? It asks only about functional needs — never medical diagnoses — and runs here as an offline demonstration over fictional downtown-Toronto-inspired data using real Python accessibility checks."*
- **What to Display**: Slow scroll across the **Example mobility requests** bar (Wheelchair-accessible pharmacy, Step-free grocery store, Bench every 200 m, Accessible restaurant washroom, Elevator-free route) and **Section 1: Your mobility needs & journey search**.
- **Clicks / Inputs**: Hover or focus across the preset chips; briefly show the **"Offline demonstration — simulated journey data"** pill and the natural-language box labelled *(prepared for future Gemini mode)*.
- **Expected Behavior (Rehearsed)**: Focus outlines appear crisply; offline disclaimer remains plainly visible.
- **Viewer Focus**: Functional-only inputs (total walk max, continuous walk max, mandatory constraints vs. preferences) and the offline disclosure.

---

### Segment 3 — `00:45–01:20` · Search for a Pharmacy After a Leg Injury
- **Exact Narration**:
  > *"Let’s test a person recovering from a leg injury who needs a pharmacy within two kilometres. Using the offline structured controls, we set Category to Pharmacy, require step-free access with no stairs, keep wheelchair clearance unchecked, and set a continuous walking limit of 300 metres so there must be a usable seat before 300 metres — even across consecutive street segments and after the final bench."*
- **What to Display**: Left column form (**1. Your mobility needs & journey search**) updating results immediately on the right without restarting the search.
- **Clicks / Inputs**:
  1. **Starting point**: `Union Commons Hub (Fictional)`
  2. **Destination category**: `Pharmacy`
  3. **Radius (m)**: `2000`
  4. **Total walk max (m)**: *(leave blank)*
  5. **Continuous walk max (m)**: `300`
  6. **Min doorway width (cm)** & **Max slope (%)**: *(clear both)*
  7. **Mandatory constraints**: Check **Step-free access (no stairs)**; uncheck **Wheelchair access** and **Accessible transit only**
  8. **Preferences**: Keep **Prefer extra seating** checked, **Prefer indoor routes** unchecked
- **Expected Behavior (Rehearsed)**: Summary strip updates live to **`3 Compatible`**, **`1 Unknown (verify)`**, **`2 Incompatible`**, **`3 Active disruptions`**. The SVG schematic highlights the solid teal recommended path to **Concourse Health Pharmacy (Fictional)**.
- **Viewer Focus**: Live recomputation in the summary counters and the highlighted path + bench (`■`) and elevator (`E`) symbols on the simulated schematic map.

---

### Segment 4 — `01:20–01:45` · Explain Why the Closest Pharmacy Fails and Another Fits
- **Exact Narration**:
  > *"Notice AccessAI did not pick the closest pharmacy. Expanding 'Why was a closer option ruled out?' shows King Corner Apothecary, 311 metres away, is incompatible both ways: two front steps and a blocked rear ramp. Instead, AccessAI recommends Concourse Health Pharmacy via a 515-metre step-free indoor route — 11.8 minutes, automatic doors, and benches at 190 metres and 140 metres so the longest uninterrupted walk is just 190 metres. Meanwhile, Queen West Pharmacy appears separately as Unknown because its curb cuts are unverified and its record is stale."*
- **What to Display**:
  1. Expanded **"Why was a closer option ruled out? (2)"** disclosure.
  2. **#1 Compatible route** card (`Concourse Health Pharmacy (Fictional)` — `Indoor PATH Concourse via Bay Elevator`) + step-by-step textual itinerary showing exact bench distances and `elev_bay_concourse` dependency.
  3. **Unknown options — verify before travelling** section showing `Queen West Community Pharmacy (Fictional)` with explicit `facts_to_verify`.
- **Clicks / Inputs**: Click **"Why was a closer option ruled out? (2)"** to expand, then scroll briefly past **#1 Compatible** and **Unknown options**.
- **Expected Behavior (Rehearsed)**:
  - `King Corner Apothecary (Fictional)` (~311 m) shows: *"Entrance 'King St Main Entrance (2 Steps)' is not step-free (2 steps)"* and *"Temperance Lane Rear Ramp Entrance is closed/blocked"*.
  - `Concourse Health Pharmacy (Fictional)` shows `515 m` total walk, `190 m` longest uninterrupted walk (`150 m` final stretch), `11.8 min`, `2 usable seat(s)`, dependency `elev_bay_concourse`.
  - `Queen West Community Pharmacy (Fictional)` appears strictly under **Unknown** (never mixed into Compatible).
- **Viewer Focus**: Contrast between the closer rejected option (`311 m`), the longer compatible seated route (`190 m` max stretch), and the separated `Unknown` card.

---

### Segment 5 — `01:45–02:15` · Simulate the Elevator Outage and Show Replanning
- **Exact Narration**:
  > *"Now suppose the Bay Concourse elevator breaks down before our traveller leaves home. We toggle 'Elevator outage (Bay Concourse Elevator)' in the local disruption simulator. Operational SQLite updates immediately, AccessAI re-evaluates every route, and shows Before and After side by side. The indoor concourse route turns incompatible because of the broken elevator, and AccessAI switches to an elevator-free alternative: low-floor accessible Bus 6B to the Bay Street level entrance — 290 metres of total walking, 150 metres longest stretch, and zero elevator dependencies."*
- **What to Display**: Left column **2. Simulate a disruption** toggle -> right column **Replanning comparison — Before vs. After** panel + updated SVG schematic showing the red crossed-out `E` elevator icon and the newly highlighted surface bus route.
- **Clicks / Inputs**: Click **`Elevator outage (Bay Concourse Elevator)`** toggle button (`aria-pressed` flips to `true`).
- **Expected Behavior (Rehearsed)**:
  - **Before** card: `Concourse Health Pharmacy` — `Indoor PATH Concourse via Bay Elevator` (`515 m` walk, `190 m` longest stretch, `11.8 min`, `elev_bay_concourse`).
  - **After** card: `Concourse Health Pharmacy` — `Surface Low-Floor Bus 6B to Bay Street Entrance` (`290 m` walk, `150 m` longest stretch, `12.2 min`, **No elevator dependencies**).
  - **Why the recommendation changed**: *"Previous recommendation `rt_concourse_pharma_indoor_elev` is now INCOMPATIBLE: Required elevator `elev_bay_concourse` is out of service: Bay Concourse Mezzanine Elevator Out of Service (Fictional)."*
  - Summary counters update to **`2 Compatible`**, **`1 Unknown`**, **`3 Incompatible`**, **`4 Active disruptions`**.
- **Viewer Focus**: Side-by-side Before vs. After cards, explicit change reason, and the updated elevator-free step-by-step directions.

---

### Segment 6 — `02:15–02:35` · Present Actual Results from the Synthetic Evaluation
- **Exact Narration**:
  > *"Across our 12 reproducible offline test scenarios over synthetic fixtures, selecting the nearest destination and shortest route caused mandatory accessibility violations in 9 out of 12 cases and recommended unverified routes twice. AccessAI matched all 12 expected outcomes, classified all 37 candidate routes accurately, labelled zero of 22 incompatible routes as compatible, and completed 4 out of 4 replans — while clearly separating simulated results from real-world impact."*
- **What to Display**: Expand the bottom **`Developer observability & simulated impact`** panel showing the **Simulated strategy comparison** table (counts and denominators + *"Simulated offline fixture outcomes only — NOT real-world impact"* notice) and/or a quick split view of [`EVALUATION.md`](EVALUATION.md) Section 3.
- **Clicks / Inputs**: Click **`Developer observability & simulated impact`** summary bar to expand it.
- **Expected Behavior (Rehearsed)**: Table displays exact session counts and denominators (e.g., Closest destination unsuitable `2 / 2`, AccessAI compatible alternative `2 / 2`, Nearest-First baseline violations `2 / 2` vs. AccessAI `0 / 2`, Successful replans `1 / 1`) alongside the prominent simulated-only disclaimer.
- **Viewer Focus**: Exact counts with denominators (`0 / 22` incompatible labelled compatible in benchmark; `0 / 2` AccessAI violations in live demo session) and the honest simulated-data disclaimer.

---

### Segment 7 — `02:35–02:50` · Explain the Single ADK Agent, Tools & Route Checks
- **Exact Narration**:
  > *"Under the hood, AccessAI stays intentionally simple: one Google ADK v2 agent, `access_ai_agent`, backed by six ordinary Python tools and pure deterministic route checks. Gemini is prepared for natural conversation and explanations when enabled in the future, but distances, bench intervals, freshness, and safety rules never rely on model guesswork. Every tool call, duration, and 7-stage trace is visible here, while model metrics are honestly marked unavailable offline."*
- **What to Display**: Inside the expanded developer panel, scroll cleanly through **Request telemetry, providers & model metrics** (showing `Model calls / latency / tokens: UNAVAILABLE (unavailable_offline)`), the **7-stage single-request trace walkthrough**, and the **Actual tool calls executed** table.
- **Clicks / Inputs**: Optionally toggle the **`Inspect recorded local request trace`** dropdown to show both the initial request and the `[replan]` request trace.
- **Expected Behavior (Rehearsed)**: Shows real Python tool timings (ms), pseudonymous session ID (`sess_...`), zero raw conversations/GPS/medical data, and local OpenTelemetry spans.
- **Viewer Focus**: The explicit `UNAVAILABLE (unavailable_offline)` model status, real tool durations, and the 7 deterministic trace stages.

---

### Segment 8 — `02:50–03:00` · Close with Greater Independence
- **Exact Narration**:
  > *"All data shown today is simulated, and real-world pilots will require trusted municipal, transit, and community verification — but the goal is clear. Choosing where to go starts with knowing you can get there and back."*
- **What to Display**: Scroll back smoothly to the top showing **AccessAI — Find a journey that works for you.** alongside the updated accessible route schematic and step-by-step itinerary.
- **Clicks / Inputs**: None (hold final frame for 2 seconds).
- **Expected Behavior (Rehearsed)**: Clean, calm closing frame with clear high-contrast visual hierarchy.
- **Viewer Focus**: Brand title, tagline, and closing message.

---

## Elevator Pitches

### 15-Second Pitch
> Standard maps optimize for shortest distance, not whether you can actually finish the trip. **AccessAI** checks entire journeys against your personal mobility needs — stairs, slopes, benches, entrances, and live elevator outages — and tells you honestly what fits, what fails, and what still needs checking before you leave home.

### 30-Second Pitch
> For wheelchair users, older adults, parents with strollers, or anyone recovering from an injury, a pharmacy 300 metres away is useless if the front door has steps or the only elevator is broken. **AccessAI** is an accessibility-first journey assistant built with Google ADK v2 that evaluates the whole trip — from walking limits between usable benches to step-free entrances and return schedules. When conditions change, it replans immediately and explains why, helping people travel with less uncertainty and greater everyday independence.

### 60-Second Pitch
> Every day, millions of people plan simple errands — picking up medication, buying groceries, visiting a clinic — using maps that assume shorter distance means an easier trip. Yet one unmentioned step, one missing bench along a 350-metre stretch, or one broken elevator can strand someone halfway there.
>
> **AccessAI**, built for the Agents for Good category with Google ADK v2, flips the question from *"What is closest?"* to *"Can I complete this whole journey given my mobility needs and today’s conditions?"* Users describe functional needs — never medical diagnoses — such as total versus continuous walking limits, step-free entrances, washrooms, or indoor routes. Deterministic Python route checks verify every segment, bench interval, entrance width, and simulated disruption, strictly separating routes that **fit**, routes that **fail**, and uncertain options that **need verification** before leaving. When an elevator fails or fatigue sets in, AccessAI replans side by side and explains what changed. Today’s offline prototype runs on fictional Toronto-inspired fixtures, laying a transparent foundation for real municipal, transit, and community partnerships — because choosing where to go starts with knowing you can get there and back.
