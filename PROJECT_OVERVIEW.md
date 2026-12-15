# AccessAI — Project Overview

> **Tagline**: *Find a journey that works for you.*  
> **Category**: Agents for Good  
> **Prototype Notice**: All places, routes, benches, and disruptions in this local prototype are **fictional examples inspired by downtown Toronto**. Real-world conditions change constantly, and AccessAI never guarantees physical safety.

---

## An Everyday Story

Maya is recovering from knee surgery and needs to pick up a prescription before dinner. She opens a standard map on her phone and sees a pharmacy just down the block — about 311 metres away. It looks like an easy five-minute walk.

What the map does not tell her is that the pharmacy's front door has two concrete steps, and its rear ramp is closed today for alley resurfacing. Even if she chose a different pharmacy half a kilometre away, could she make it without sitting down? Are there benches along the way? And if the route relies on a concourse elevator, is that elevator actually working right now?

For millions of people, one unmentioned step, one missing bench, or one out-of-service elevator turns a routine errand into an exhausting, stressful dead end.

---

## What Is AccessAI?

*(Designed to read aloud in under 30 seconds)*

AccessAI is an accessibility-focused journey assistant that answers one practical question before you leave home: **“Can I complete this whole trip given my mobility needs and today’s conditions?”** Instead of recommending the closest place on a map, AccessAI checks the entire journey — entrances, stairs, resting spots, slopes, transit, opening hours, and current disruptions — and clearly separates routes that fit from those that fail or still need checking.

---

## Why Do We Need It?

An accessible doorway does not make an accessible trip. In daily life, mobility barriers rarely announce themselves in advance:

- **One missing or blocked bench** can turn a manageable walk into a painful stretch that exceeds someone's comfortable walking limit.
- **One closed side entrance** can leave a wheelchair user or parent with a stroller stranded outside a building that looked "accessible" online.
- **One broken elevator** can block an entire indoor corridor — or, worse, close before a person tries to come back home.

When those details are discovered only after arriving on site, the result is wasted energy, lost time, missed appointments, or having to turn around empty-handed.

---

## What Problem Does It Solve?

Conventional nearby search assumes that **shorter distance equals easier trip**. For anyone with mobility constraints, proximity alone cannot answer whether a journey is actually completable.

A pharmacy 311 metres away with two front steps and a blocked back ramp is not easier than a pharmacy 515 metres away with a flat indoor walkway, automatic doors, and benches every 190 metres. AccessAI shifts the question from *"What is closest?"* to *"Which whole journey — from departure to destination entrance and back — fits my needs today?"*

---

## Who Benefits?

AccessAI asks about **functional needs** — never medical diagnoses, age, or disability labels — so it adapts naturally to many everyday situations:

- **Wheelchair and mobility-device users** who require step-free paths, accessible curb cuts, wide doorways, gentle slopes, working elevators, and accessible washrooms.
- **Older adults** who prefer shorter uninterrupted walks, reliable seating intervals, sheltered corridors, and fewer transit transfers.
- **People recovering from injuries or surgery** whose walking endurance or stair tolerance changes week to week — or even hour to hour.
- **People with limited walking endurance or chronic fatigue** who may manage 1 km across an outing, but only 150–200 metres before needing a place to sit.
- **Parents and caregivers using strollers** who need step-free entrances, manageable doorway widths, and routes that do not depend on a single broken elevator.

---

## How Does It Work?

Using AccessAI takes three straightforward steps:

1. **You share what works for you.** You tell AccessAI where you want to go and what you need — for example, no stairs, a place to sit every 300 metres, an accessible washroom, or a preference for indoor walkways. You decide which needs are strict requirements and which are simple preferences.
2. **AccessAI checks the full journey.** Rather than guessing, AccessAI checks every part of each route against your limits: the distance you walk continuously between usable benches (including the walk after the last bench to the door), stairs, slopes, doorway widths, opening hours, transit access, weather, and current outages. It never silently bends a strict requirement just to show an answer.
3. **You get a clear, honest recommendation.** Every option is placed in one of three plain categories:
   - **Fits your needs**: Available up-to-date details meet every strict requirement, with clear step-by-step directions pointing out exact benches and entrances.
   - **Needs checking**: Nothing is known to fail, but important facts are missing, outdated, or conflicting — AccessAI lists exactly what to verify before leaving.
   - **Does not fit**: At least one strict requirement fails — and you can expand *"Why was a closer option ruled out?"* to see the exact reason.

If conditions change — an elevator breaks, fatigue sets in, or snow starts falling — AccessAI rechecks live conditions and shows the old and new options side by side.

---

## What Does It Look Like in Everyday Life?

Returning to **Maya** (a fictional resident recovering from a leg injury in our simulated downtown Toronto dataset):

1. **Her need**: Maya wants a pharmacy within 2 km. She cannot climb stairs and needs a seat before walking more than 300 metres continuously.
2. **Why the closest pharmacy is ruled out**: The nearest pharmacy — *King Corner Apothecary (Fictional)*, 311 metres away — fails both ways: its main door has 2 steps, and its rear ramp is blocked by alley resurfacing. AccessAI rejects it instead of sending Maya into a dead end.
3. **A longer route that fits**: AccessAI recommends *Concourse Health Pharmacy (Fictional)* via an indoor step-free concourse route (515 metres total walk, about 12 minutes). Even though it is farther on paper, it has zero stairs, automatic 102 cm doors, and indoor seating after 190 metres and again 140 metres past the concourse elevator — so her longest uninterrupted walk is 190 metres, comfortably under her 300-metre limit.
4. **A third pharmacy marked "Needs checking"**: *Queen West Community Pharmacy (Fictional)* has outdated accessibility records and unverified street curb cuts. AccessAI lists it separately with the exact items to check rather than pretending it is safe.
5. **Then the elevator fails**: Before Maya puts on her coat, a simulated outage disables the Bay Concourse elevator. When AccessAI checks current conditions again, the indoor concourse route immediately turns incompatible and explains why. AccessAI switches Maya to an elevator-free alternative to the same pharmacy: a low-floor accessible bus (`Bus 6B`) with sheltered seating at the bus stop, priority seating on board, and a short 110-metre level walk to the Bay Street entrance — cutting her longest uninterrupted walk to 150 metres and taking roughly 12.2 minutes.
6. **How knowing early changes her plan**: Learning about the broken elevator *before leaving home* lets Maya choose calmly — take the accessible surface bus, bring a jacket for the outdoor stop, ask for delivery if snow also hits, or wait until repairs finish — instead of discovering a locked elevator halfway through an indoor concourse.

---

## What Changes for the User?

| Everyday Moment | Conventional Nearby Search | Personalized Journey Check (AccessAI) |
|---|---|---|
| **Choosing a destination** | Ranks by shortest distance; often picks a 311 m pharmacy with front steps. | Checks the entire route first; skips the stepped door and explains why. |
| **Managing walking fatigue** | Shows total distance only; hides a 350 m stretch with no benches. | Tracks total walk and longest stretch between usable seats separately, including after the last bench. |
| **Handling missing or old info** | Leaves gaps silent or assumes an unlabelled path is fine. | Separates uncertain options and lists the exact facts to verify before travelling. |
| **Facing an elevator outage** | Rarely warns you until you arrive at the elevator doors. | Rechecks conditions, removes affected routes, and presents an elevator-free alternative side by side. |
| **Planning the trip home** | Checks only outbound arrival. | Can check the return leg separately for closing elevators, evening hours, and transit schedules. |
| **When nothing qualifies** | Still suggests an unsuitable option. | Honestly reports that no route meets all requirements and suggests practical alternatives to explore (such as delivery or a later trip). |

---

## What Value Could It Deliver?

In future real-world deployments backed by reliable local data, journey-level accessibility checking could support:

- **Greater everyday independence**: Planning errands without calling ahead to five places or risking getting stuck mid-trip.
- **Less uncertainty and anxiety**: Seeing step-by-step bench locations, exact accessible entrances, and elevator dependencies before stepping outside.
- **Fewer wasted journeys**: Ruling out stepped entrances, closed ramps, and out-of-service elevators before departure.
- **Reduced reliance on family or caregivers**: Giving individuals clear, personalized choices so routine errands stay self-directed.
- **Confidence when conditions shift**: Rapidly replanning when an elevator fails, fatigue increases, or winter weather arrives.
- **Fairer access to essential services**: Connecting people reliably to pharmacies, groceries, clinics, transit hubs, and public spaces.

*(These are qualitative potential benefits linked directly to AccessAI's decision logic; this offline prototype does not claim measured real-world health, safety, or time-saved outcomes.)*

---

## Why Use AI?

People do not naturally speak in database filters. Someone might say, *"I can walk about a kilometre altogether, just not more than 200 metres without sitting down, and I’d rather stay indoors if it’s snowing."*

When Gemini is enabled in the future, AI is uniquely suited for the **human conversation**:
- Understanding everyday language and separating strict limits from gentle preferences.
- Asking brief, respectful follow-up questions only when a missing detail would change the recommendation.
- Explaining trade-offs clearly in plain words when an elevator breaks or a closer store is skipped.
- Adapting gracefully when a user's energy, weather, or return deadline changes mid-conversation.

At the same time, **AI never guesses distances or safety rules**. Dedicated deterministic route checks verify every metre walked, every bench interval, every slope, and every outage — so language understanding and strict mathematical reliability each do what they do best.

---

## What Can Users Trust?

Honesty about limits is essential in accessibility technology:

- **Simulated prototype data**: Today's offline demonstration runs entirely on fictional downtown-Toronto-inspired records so every scenario can be tested safely and reproducibly without cloud dependencies.
- **Visible uncertainty**: Missing doorway widths, stale inspections, and conflicting outage reports are surfaced explicitly as **Unknown — verify before travelling**, never hidden inside a confident recommendation.
- **No false safety guarantees**: Real streets change by the hour — a delivery truck can block a curb cut, or snow can cover a bench minutes after a report. AccessAI is a planning aid and can never guarantee real-world safety.
- **Respect for privacy**: Preferences are stored locally only with explicit permission, never require medical diagnoses, and can be edited or deleted at any time.
- **No invented statistics or testimonials**: All quantitative metrics reported in [`EVALUATION.md`](EVALUATION.md) come strictly from reproducible offline tests over synthetic fixtures and are clearly labelled as simulated.

---

## What Comes Next?

Turning AccessAI from a verified local prototype into a real-world Toronto pilot depends as much on partnerships and trustworthy data as on cloud engineering (detailed in [`CLOUD_MIGRATION.md`](CLOUD_MIGRATION.md)):

- **Municipal open data teams**: Pairing AccessAI with City of Toronto road restrictions, park washrooms, street furniture, and public accessibility records.
- **Transit agencies**: Connecting live TTC and Metrolinx/GO Transit elevator, escalator, and accessible boarding feeds.
- **Local businesses & property managers**: Encouraging transparent reporting of alternative step-free entrances, doorway widths, automatic doors, and indoor concourse hours.
- **Disability and accessibility communities**: Co-designing verification standards, testing with assistive-technology users (screen readers, voice, switches), and establishing moderated community auditing so the "last 10 metres" of every trip stays trustworthy.
