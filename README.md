# travel-itinerary-planner

「行程规划」— a deterministic, offline, zero-key **day-by-day travel
itinerary builder**. Give it a trip length, one or more destination cities,
an optional pace and optional focus areas, and it returns which real
attractions to see each day plus a simple, disclosed in-city transport
suggestion between them.

```bash
python3 travel_itinerary_planner.py examples/plan_single_city_curated.json
echo '{"mode":"plan","destinations":["Paris, France"],"total_days":3,"pace":"balanced","focus":["art","food"]}' | python3 travel_itinerary_planner.py
```

Python 3.9+. No `pip install`. No API key. No network call. Nothing is
written to disk.

---

## What this is NOT

- **Not live transit/routing data.** `transport[].mode`/`.est_minutes`
  come from a small, fully documented heuristic — never a geocoded
  distance or a live transit API result.
- **Not a booking or pricing tool.** No prices, availability, or booking
  links.
- **Not exhaustive research.** 31 major world cities, hand-curated,
  famous, stable landmarks only — not every attraction everywhere.
- **Never invents an attraction.** An uncovered city (or a curated city
  once its unique stops run out) returns a clearly-flagged
  `data_coverage: "generic"` day of category-level suggestions instead of
  a fabricated landmark name.

## Input

| Field | Type | Meaning |
|---|---|---|
| `mode` | string | `"plan"` (the only mode). Required. |
| `destinations` | array[string] | 1-15 city names, `"City"` or `"City, Country"`. Required. |
| `total_days` | integer | 1-60, must be `>= len(destinations)`. Required. |
| `pace` | string | `relaxed` (3 stops/day) \| `balanced` (4, default) \| `packed` (6). |
| `focus` | array[string] | Subset of `food, culture_history, nature, art, shopping, nightlife, architecture, family`. Default `[]`. |
| `day_allocation` | array[integer] | Optional explicit per-destination day counts, same length as `destinations`, summing to `total_days`. |

## Output

```jsonc
{
  "ok": true, "skill": "travel-itinerary-planner", "version": "0.1.0", "mode": "plan",
  "data": {
    "trip": { "total_days", "destinations", "pace", "focus" },
    "days": [
      {
        "day": 1, "city": "Kyoto", "data_coverage": "curated",
        "stops": [ { "name", "category", "suggested_duration_minutes", "best_time", "notes"? } ],
        "transport": [ { "from", "to", "mode", "est_minutes" } ]
      }
    ],
    "notes": "…coverage & heuristic caveats…",
    "summary": { "cities_curated", "cities_generic", "curated_days", "generic_days", "day_allocation" }
  }
}
```

Errors print `{"ok": false, …, "error": {"code", "message"}}` and exit `1`.
Codes: `BAD_INPUT`, `UNKNOWN_MODE`, `INVALID_DAY_COUNT`, `INTERNAL`. A
traceback is never printed.

## Real example run

```bash
python3 travel_itinerary_planner.py examples/plan_single_city_curated.json
```

Input (`examples/plan_single_city_curated.json`):

```json
{
  "mode": "plan",
  "destinations": ["Kyoto, Japan"],
  "total_days": 3,
  "pace": "balanced",
  "focus": ["culture_history", "food"]
}
```

Real output (abbreviated to the first day; full run has 3 days, all
`data_coverage: "curated"` — Kyoto's 10 curated stops exactly cover 3
balanced-pace days with zero repeats and zero generic fallback):

```json
{
  "ok": true, "skill": "travel-itinerary-planner", "version": "0.1.0", "mode": "plan",
  "data": {
    "trip": { "total_days": 3, "destinations": ["Kyoto, Japan"], "pace": "balanced", "focus": ["culture_history", "food"] },
    "days": [
      {
        "day": 1, "city": "Kyoto", "data_coverage": "curated",
        "stops": [
          {"name": "Fushimi Inari Shrine", "category": "culture_history", "suggested_duration_minutes": 90, "best_time": "morning", "notes": "Thousands of vermilion torii gates climbing Mt. Inari; free entry, quietest early."},
          {"name": "Kinkaku-ji (Golden Pavilion)", "category": "culture_history", "suggested_duration_minutes": 45, "best_time": "morning", "notes": "Zen temple sheathed in gold leaf, mirrored in its pond."},
          {"name": "Kiyomizu-dera Temple", "category": "culture_history", "suggested_duration_minutes": 75, "best_time": "afternoon", "notes": "UNESCO World Heritage wooden temple on a hillside above the city."},
          {"name": "Gion District", "category": "culture_history", "suggested_duration_minutes": 60, "best_time": "evening", "notes": "Historic geisha district; atmosphere is best at dusk."}
        ],
        "transport": [
          {"from": "Hotel", "to": "Fushimi Inari Shrine", "mode": "taxi", "est_minutes": 20},
          {"from": "Fushimi Inari Shrine", "to": "Kinkaku-ji (Golden Pavilion)", "mode": "walk", "est_minutes": 15},
          {"from": "Kinkaku-ji (Golden Pavilion)", "to": "Kiyomizu-dera Temple", "mode": "walk", "est_minutes": 15},
          {"from": "Kiyomizu-dera Temple", "to": "Gion District", "mode": "walk", "est_minutes": 15}
        ]
      }
    ],
    "notes": "Itinerary covers 3 day(s) across 1 destination(s) (3 day(s) used real curated attraction data, 0 day(s) used the generic fallback template). ...",
    "summary": {"cities_curated": ["Kyoto"], "cities_generic": [], "curated_days": 3, "generic_days": 0, "day_allocation": [3]}
  }
}
```

## Day-splitting logic

`day_allocation`, if supplied, is used verbatim (must sum to `total_days`,
one entry per destination, each `>= 1`). Otherwise: `base, remainder =
divmod(total_days, len(destinations))` — the first `remainder`
destinations (in the order given) get `base + 1` days, the rest get
`base`. `total_days < len(destinations)` is `INVALID_DAY_COUNT`.

## Stop selection

Stops whose `category` is in `focus` are prioritized first (curated
database order preserved within each group), then all remaining
categories. Stops are consumed without repetition across the days of one
city visit; once a curated city's unique stops run out, the remaining
day(s) for that city fall back to `data_coverage: "generic"` rather than
repeating a stop or inventing a new one. The day's final stop order is
`morning < any < afternoon < sunset < evening`.

## Transport heuristic

| Situation | mode | est_minutes |
|---|---|---|
| First stop of the day (from `"Hotel"`) | `taxi` | `20` flat |
| Same category as the previous stop | `walk` | `15` |
| Any other transition | the city's documented `primary_transit` | subway=25, train=30, bus=35, taxi=20, walk=15 |

This is a **disclosed simplification**, not real routing: no geocoding, no
distance calculation, no live transit API. `walk`/`subway`/`taxi`/`train`/
`bus` is the complete fixed set of modes this skill ever emits.

## City coverage (31 cities)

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

Any other city name gracefully degrades to `data_coverage: "generic"` —
never a fabricated attraction. See `SKILL.md` for the full alias table and
per-city curated-stop counts.

## Examples

| File | What it demonstrates |
|---|---|
| `examples/plan_single_city_curated.json` | Kyoto, 3 days, `balanced`. All 3 days `curated` — Kyoto's 10 stops exactly cover the trip. |
| `examples/plan_multi_city.json` | Tokyo -> Bangkok -> Singapore, 6 days (2 each), `packed`, focus `food`/`nightlife`. All 6 days `curated`. |
| `examples/plan_uncovered_city_generic.json` | Kyoto (3 days, `curated`) + Reykjavik (2 days, `generic`) in the same run — a direct side-by-side of the graceful-degradation rule. |

## Focus / best_time / pace enums (fixed, published)

- **focus**: `food`, `culture_history`, `nature`, `art`, `shopping`, `nightlife`, `architecture`, `family`
- **best_time**: `morning`, `afternoon`, `evening`, `sunset`, `any`
- **pace**: `relaxed` (3/day), `balanced` (4/day, default), `packed` (6/day)

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 FinChip.
