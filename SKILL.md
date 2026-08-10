---
name: travel-itinerary-planner
description: Use when the user wants a day-by-day travel itinerary ("行程规划") for one or more cities — a trip length, destination city/cities, an optional pace (relaxed/balanced/packed) and optional focus areas (food, culture_history, nature, art, shopping, nightlife, architecture, family) in, a per-day list of real attraction stops plus in-city transport suggestions between them out. Draws from a hand-built database of real, stable landmarks for 31 major world cities (see "City coverage" below); a requested city NOT in that database gracefully degrades to a clearly-flagged generic day template instead of inventing an attraction. Fully offline, zero API keys (skill.json permissions.network=false). What it is NOT: no live transit/routing API, no geocoding, no real-time pricing, and no booking capability — in-city transport figures are a documented planning heuristic only.
---

# Travel Itinerary Planner

「行程规划」— given a trip length, one or more destination cities, a pace
preference and optional focus areas, this Skill returns a deterministic
day-by-day itinerary: which real attractions to see each day, in what order,
plus a simple in-city transport suggestion between consecutive stops.

## What this Skill is NOT (read this first)

- **Not live transit / routing data.** `data.days[].transport[].mode` and
  `.est_minutes` come from a small, fully documented heuristic (see
  "Transport heuristic" below) — never a geocoded distance, never a live
  transit API call. Treat every `est_minutes` value as a rough planning
  estimate, not a promise.
- **Not a booking or pricing tool.** No hotel, ticket, flight, or
  reservation prices, availability, or booking links are returned.
- **Not exhaustive research.** The curated database covers 31 major world
  cities with a hand-picked set of famous, stable landmarks — not every
  attraction in every city, and not day-trip logistics beyond a one-line
  note where relevant (e.g. "day trip outside the city").
- **Never invents a specific attraction.** A city not in the curated
  database — or a curated city whose unique curated stops have all already
  been used earlier in the same trip — returns `data_coverage: "generic"`
  days with only category-level suggestions (e.g. "Historic center / old
  town"), never a fabricated landmark name.

## Fixed Flow

1. Validate `destinations` (required, 1-15 city name strings, each `"City"`
   or `"City, Country"`) and `total_days` (required integer, 1-60, and
   `>= len(destinations)` so every destination gets at least one day).
2. Resolve `pace` (default `balanced`) to a stops-per-day budget and `focus`
   (default `[]`, a subset of the fixed focus enum) to a stop-priority
   order.
3. Split `total_days` across `destinations` — either explicitly via
   `day_allocation`, or evenly with the remainder going to the
   first-listed destinations (see "Day-splitting logic" below).
4. For each destination, in order, and for each day allocated to it:
   look the city up in the curated database (matching only the part of the
   destination string before the first comma, case-/whitespace-insensitive,
   with a small alias table for common alternate spellings). If found,
   take the next unused, focus-prioritized curated stops (up to the pace's
   stop budget) — `data_coverage: "curated"`. If the city is not found, OR
   the curated city's unique stops are already fully used by an earlier day
   of the same visit, fall back to the fixed generic template —
   `data_coverage: "generic"`.
5. Order the day's chosen stops by a fixed chronological rank
   (`morning < any < afternoon < sunset < evening`, stable on ties) and
   build the `transport` array between them.
6. Print one JSON envelope to stdout and exit `0`. Any input problem prints
   a structured error envelope and exits `1` — never a traceback.

## Day-splitting logic (exact)

- **Explicit** — pass `day_allocation`: a list of positive integers, same
  length as `destinations`, summing to `total_days`. Used verbatim, in
  order.
- **Default (even split)** — `base, remainder = divmod(total_days,
  len(destinations))`; the first `remainder` destinations (in the order
  given) get `base + 1` days, the rest get `base` days. Example:
  `total_days=7`, 3 destinations -> `[3, 2, 2]`.
- If `total_days < len(destinations)`, this is `INVALID_DAY_COUNT` — every
  destination must get at least one day. There is no silent truncation of
  the destination list.
- Listing the same city twice in `destinations` is allowed and treated as
  two independent legs; curated-stop selection restarts for the second
  occurrence (it does not "remember" stops already used by the first).

## Stop selection & focus prioritization

- `pace` sets the stop budget per day, before prioritization:
  `relaxed = 3` (fewer stops, more implicit buffer/rest time between them),
  `balanced = 4` (default), `packed = 6` (as many curated sights as
  reasonably fit).
- Within a city's curated stop list (or the generic template), stops whose
  `category` is in the caller's `focus` list are moved ahead of all other
  stops, **preserving the curated database's own internal order** within
  each group. An empty/omitted `focus` leaves the database order unchanged.
- Stops are consumed **without repetition** across the days of the same
  city visit: each curated stop is used at most once per trip to that
  city. If a city's curated list runs out before its allocated days do,
  the remaining day(s) for that city fall back to the generic template
  (`data_coverage` flips to `"generic"` for those specific days only —
  the earlier, real days for that city stay `"curated"`).
- The chosen stops for a day are then re-ordered by `best_time`
  (`morning < any < afternoon < sunset < evening`) so the day reads as a
  sensible walk-through, independent of focus-priority order.

## Transport heuristic (documented, not real routing)

For each day, `transport[i]` connects the point **before** `stops[i]` to
`stops[i]` — so `len(transport) == len(stops)`, and `transport[0].from` is
always the literal string `"Hotel"` (the traveler's actual lodging is
unknown to this Skill).

| Situation | mode | est_minutes |
|---|---|---|
| First stop of the day (from `"Hotel"`) | `taxi` | `20` (flat) |
| Consecutive stops share the same `category` | `walk` | `15` |
| Any other consecutive-stop transition | the city's single documented **primary_transit** mode | `subway`=25, `train`=30, `bus`=35, `taxi`=20, `walk`=15 |

`primary_transit` is one fixed value per curated city (documented in the
source, e.g. Tokyo/Paris/Rome/London/NYC = `subway`, Kyoto = `train`,
Florence/Venice = `walk` because their historic centers are compact and
pedestrian, Cairo/Cape Town/Marrakech/Rio/Cusco/Ubud/Hanoi = `taxi`). An
uncovered (generic) city always uses `taxi` as its fallback primary
transit. **This is a simplifying, disclosed heuristic** — it is not a
claim about the fastest or correct mode between any two specific real
addresses, there is no geocoding or distance calculation involved, and
`walk`/`subway`/`taxi`/`train`/`bus` is the complete, fixed set of modes
this Skill will ever emit (e.g. Venice's vaporetto/gondola is out of
scope — the Grand Canal stop's `notes` field says so explicitly).

## Input

```jsonc
{
  "mode": "plan",
  "destinations": ["Kyoto, Japan"],   // required, 1-15 strings, "City" or "City, Country"
  "total_days": 5,                     // required, 1-60, >= len(destinations)
  "pace": "balanced",                  // optional: relaxed | balanced | packed (default balanced)
  "focus": ["culture_history", "food"],// optional: subset of the fixed focus enum (default [])
  "day_allocation": [5]                // optional explicit per-destination day counts, sums to total_days
}
```

| Field | Type | Meaning |
|---|---|---|
| `mode` | string | `"plan"` (the only mode). Required. |
| `destinations` | array[string] | 1-15 city names, `"City"` or `"City, Country"`. Required. |
| `total_days` | integer | 1-60, must be `>= len(destinations)`. Required. |
| `pace` | string | `relaxed` \| `balanced` \| `packed`. Default `balanced`. |
| `focus` | array[string] | Subset of the focus enum (see below). Default `[]`. |
| `day_allocation` | array[integer] | Explicit per-destination day counts, same length as `destinations`, must sum to `total_days`. Optional. |

## Output — exact shape (consumed verbatim by sibling Skills)

```jsonc
{
  "ok": true,
  "skill": "travel-itinerary-planner",
  "version": "0.1.0",
  "mode": "plan",
  "data": {
    "trip": {
      "total_days": 5,
      "destinations": ["Kyoto, Japan"],
      "pace": "balanced",
      "focus": ["culture_history", "food"]
    },
    "days": [
      {
        "day": 1,
        "city": "Kyoto",
        "data_coverage": "curated",
        "stops": [
          {
            "name": "Fushimi Inari Shrine",
            "category": "culture_history",
            "suggested_duration_minutes": 90,
            "best_time": "morning",
            "notes": "free-text, optional"
          }
        ],
        "transport": [
          {"from": "Hotel", "to": "Fushimi Inari Shrine", "mode": "taxi", "est_minutes": 20}
        ]
      }
    ],
    "notes": "…free-text summary of coverage & heuristic caveats…",
    "summary": {
      "cities_curated": ["Kyoto"],
      "cities_generic": [],
      "curated_days": 5,
      "generic_days": 0,
      "day_allocation": [5]
    }
  }
}
```

Field names are exact and stable: `data.days[].city` / `.data_coverage` /
`.stops[].name` / `.category` / `.suggested_duration_minutes` /
`.best_time` / `.notes` (optional) / `.transport[].from` / `.to` / `.mode`
/ `.est_minutes`. `category` is always one of the published focus enum;
`best_time` is always one of `morning|afternoon|evening|sunset|any`.
`data.summary` is additional, non-required convenience data — sibling
Skills should only rely on `data.trip`, `data.days` and `data.notes`.

On any input failure:

```json
{
  "ok": false,
  "skill": "travel-itinerary-planner",
  "version": "0.1.0",
  "error": {"code": "INVALID_DAY_COUNT", "message": "'total_days' (2) is less than the number of destinations (3); every destination needs at least 1 day."}
}
```

## Modes

| mode | what it does |
|---|---|
| `plan` | The only mode. Validates input, splits days across destinations, selects curated (or generic-fallback) stops per day, builds transport, returns the full itinerary. |

Any other value of `mode` is `UNKNOWN_MODE`, exit `1`.

## Success

```text
result.ok == true
result.skill == "travel-itinerary-planner"
result.version == "0.1.0"
result.mode == "plan"
len(result.data.days) == result.data.trip.total_days
result.data.days[i].day == i + 1 for every i (1-indexed, no gaps)
every stop's category in the published focus enum
every stop's best_time in {morning, afternoon, evening, sunset, any}
every transport mode in {walk, subway, taxi, train, bus}
len(data.days[i].transport) == len(data.days[i].stops)
Identical input -> byte-for-byte identical stdout (fully deterministic)
```

## Error handling

The whole program is wrapped so a Python traceback is never printed. On any
input failure the Skill prints a structured envelope and exits `1`.

Error codes:

- `BAD_INPUT` — input is not valid JSON / not an object, missing `mode` /
  `destinations` / `total_days`, a `destinations` entry that is empty or
  not a string, more than 15 destinations, `total_days` not an integer, an
  unrecognized `pace` or `focus` value, or `day_allocation` not a list of
  integers matching `destinations`' length.
- `INVALID_DAY_COUNT` — `total_days` is `< 1`, `> 60`, or less than
  `len(destinations)`; or `day_allocation`'s length, per-entry minimum
  (`>= 1`), or sum doesn't match `total_days`.
- `UNKNOWN_MODE` — `mode` is not `plan`.
- `INTERNAL` — any unexpected failure (still returned as a clean envelope).

## City coverage (31 curated cities)

Any destination whose city name (the part before the first comma) matches
one of these — case-/whitespace-insensitive, with the listed aliases — gets
real curated stops. Everything else gracefully degrades to the generic
template.

| Region | Cities |
|---|---|
| East Asia | Kyoto, Tokyo, Seoul, Hong Kong, Beijing |
| Southeast Asia | Bangkok, Singapore, Hanoi, Ubud (Bali) |
| Middle East | Dubai, Istanbul, Jerusalem |
| Western & Southern Europe | Paris, London, Barcelona, Rome, Florence, Venice, Amsterdam, Lisbon |
| Central & Eastern Europe | Prague, Vienna, Athens |
| Africa | Cairo, Cape Town, Marrakech |
| North America | New York City, Mexico City |
| South America | Rio de Janeiro, Cusco |
| Oceania | Sydney |

Common aliases (non-exhaustive; see source for the full table): `New York
City` <- "New York" / "NYC" / "NY"; `Hong Kong` <- "HK"; `Beijing` <-
"Peking"; `Ubud` <- "Bali" / "Bali (Ubud)"; `Mexico City` <- "CDMX";
`Cusco` <- "Cuzco"; `Florence` <- "Firenze"; `Venice` <- "Venezia";
`Vienna` <- "Wien"; `Lisbon` <- "Lisboa"; `Cape Town` <- "Capetown".

Each curated city carries 6-10 real, stable, famous landmarks (262 stops
total across the database) — enough to fill several days at any pace
before the generic-fallback rule kicks in.

## Focus enum (fixed, published)

`food` · `culture_history` · `nature` · `art` · `shopping` · `nightlife` ·
`architecture` · `family`

## best_time enum (fixed, published)

`morning` · `afternoon` · `evening` · `sunset` · `any`

## pace enum (fixed, published)

`relaxed` (3 stops/day) · `balanced` (4 stops/day, default) · `packed`
(6 stops/day)

## Examples

- `examples/plan_single_city_curated.json` — Kyoto, 3 days, `balanced`,
  focus on `culture_history`/`food`. Kyoto's 10 curated stops exactly cover
  3 balanced-pace days (4+4+2) — all 3 days `data_coverage: "curated"`,
  zero generic fallback.
- `examples/plan_multi_city.json` — Tokyo -> Bangkok -> Singapore, 6 days
  total (even split, 2 days each), `packed` pace, focus on `food`/
  `nightlife`. Demonstrates multi-city day-splitting; all 6 days
  `data_coverage: "curated"`.
- `examples/plan_uncovered_city_generic.json` — Kyoto (3 days) + Reykjavik
  (2 days), `relaxed` pace, focus on `nature`/`food`. Reykjavik is not in
  the curated database, so its 2 days come back `data_coverage: "generic"`
  with only category-level suggestions, side-by-side with Kyoto's 3 real
  curated days — a direct illustration of the graceful-degradation rule.

## Grounding rules (what this Skill will never do)

- Never invent a specific attraction name for a `data_coverage: "curated"`
  day — every name comes verbatim from the Skill's own curated database.
- Never invent a specific attraction name for a `data_coverage: "generic"`
  day either — those days only ever contain the fixed, disclosed
  category-level templates (e.g. "Historic center / old town"), each
  carrying a `notes` field that says so.
- Never repeat an already-used curated stop within the same city visit
  while unused curated stops for that city still remain.
- Never present `transport[].mode` / `.est_minutes` as real geocoded
  distance, live traffic, or a transit-API result — it is always the fixed
  heuristic documented above.
- Never require an API key, token, or credential, make a network call, or
  write to the filesystem (`skill.json`: `network: false`,
  `filesystem_write: false`).
- Never silently fall back to a default `pace`/`category`/`mode` on an
  unrecognized value — always a structured `BAD_INPUT`/`UNKNOWN_MODE`
  error instead.

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 FinChip.
