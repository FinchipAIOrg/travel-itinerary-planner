#!/usr/bin/env python3
"""
FinChip Studio Skill: travel-itinerary-planner

Given a trip length, one or more destination cities, a pace preference and
optional focus areas, builds a deterministic day-by-day itinerary: which
real, well-known attractions to see each day (grouped by a curated
attractions database for 31 major world cities) plus a simple, DISCLOSED
in-city transport heuristic between consecutive stops.

THIS SKILL IS FULLY OFFLINE AND ZERO-KEY (skill.json: permissions.network =
false, permissions.filesystem_write = false). It never touches the network
and never writes to disk.

Two things this skill is explicitly NOT, stated up front:

1. NOT live transit / routing data. `transport[].mode` and `est_minutes`
   come from a small, fully documented heuristic (same-category stops ->
   walk; the first leg of the day -> taxi from an unspecified "Hotel"; any
   other transition -> the city's documented dominant local transit mode at
   a fixed estimated duration). There is no geocoding, no real distance
   calculation, and no live transit API involved. See TRANSIT_MINUTES /
   build_transport() below and SKILL.md "Transport heuristic".

2. NOT a source of fabricated attractions. Every attraction named on a
   `data_coverage: "curated"` day comes verbatim from CITY_DB, a hand-built
   database of real, stable, famous landmarks for 31 major tourist cities
   (see SKILL.md "City coverage"). A city that is NOT in CITY_DB never gets
   an invented attraction name: its days are marked `data_coverage:
   "generic"` and use only category-level generic suggestions (e.g.
   "Historic center / old town"), each carrying a `notes` field that
   discloses it is a generic fallback, not real per-city research.

Output envelope:
  success -> {"ok": true,  "skill": ..., "version": ..., "mode": "plan", "data": {...}}
  error   -> {"ok": false, "skill": ..., "version": ..., "error": {"code", "message"}}
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

SKILL_NAME = "travel-itinerary-planner"
SKILL_VERSION = "0.1.0"

VALID_MODES = ("plan",)

# ---------------------------------------------------------------------------
# Fixed enums (published — sibling skills and callers rely on these exact
# string values; never add/remove a value without a version bump).
# ---------------------------------------------------------------------------

FOCUS_ENUM = (
    "food",
    "culture_history",
    "nature",
    "art",
    "shopping",
    "nightlife",
    "architecture",
    "family",
)

BEST_TIME_ENUM = ("morning", "afternoon", "evening", "sunset", "any")

# Chronological flow used to order a day's stops once they are chosen:
# morning first, "any" (flexible) stops next, then afternoon, sunset,
# evening last. Python's sort is stable, so ties keep the focus-prioritized
# selection order from `prioritize()`.
_TIME_RANK = {"morning": 0, "any": 1, "afternoon": 2, "sunset": 3, "evening": 4}

PACE_ENUM = ("relaxed", "balanced", "packed")

# Stops offered per day, before any prioritization by `focus`. "relaxed"
# means fewer stops with more implicit buffer/rest time between them;
# "packed" means as many curated sights as reasonably fit in a day.
STOPS_PER_DAY = {"relaxed": 3, "balanced": 4, "packed": 6}

DEFAULT_PACE = "balanced"
MAX_DESTINATIONS = 15
MAX_TOTAL_DAYS = 60

# Transport modes this skill will ever emit. Fixed, documented heuristic —
# never a live routing/geocoding result. See build_transport().
TRANSIT_MINUTES = {"walk": 15, "subway": 25, "train": 30, "bus": 35, "taxi": 20}
HOTEL_LEG_MODE = "taxi"
HOTEL_LEG_MINUTES = 20
SAME_CATEGORY_MODE = "walk"
SAME_CATEGORY_MINUTES = 15


class ItineraryError(Exception):
    """Raised for user-facing errors. `code` becomes the error envelope code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# Curated attractions database.
#
# Each city entry: {"aliases": [...], "primary_transit": "<mode>", "stops": [...]}
#   - "primary_transit" is the single documented dominant local-transit mode
#     used by build_transport() whenever two consecutive stops are in
#     DIFFERENT categories (same-category transitions always use "walk").
#     It is a simplifying, disclosed choice — not a claim about which mode
#     is fastest for any specific pair of stops. See SKILL.md.
#   - Each stop tuple is (name, category, suggested_duration_minutes,
#     best_time, notes_or_None). `name` is always a real, well-known,
#     stable landmark — never invented. `notes` (when present) is a short,
#     factual, stable caveat (e.g. "day trip", "advance tickets advised"),
#     never a time-sensitive claim (prices, hours, "currently trending").
# ---------------------------------------------------------------------------

CITY_DB_RAW: Dict[str, Dict[str, Any]] = {
    "Kyoto": {
        "aliases": [],
        "primary_transit": "train",
        "stops": [
            ("Fushimi Inari Shrine", "culture_history", 90, "morning",
             "Thousands of vermilion torii gates climbing Mt. Inari; free entry, quietest early."),
            ("Kinkaku-ji (Golden Pavilion)", "culture_history", 45, "morning",
             "Zen temple sheathed in gold leaf, mirrored in its pond."),
            ("Arashiyama Bamboo Grove", "nature", 40, "morning", None),
            ("Gion District", "culture_history", 60, "evening",
             "Historic geisha district; atmosphere is best at dusk."),
            ("Kiyomizu-dera Temple", "culture_history", 75, "afternoon",
             "UNESCO World Heritage wooden temple on a hillside above the city."),
            ("Nishiki Market", "food", 60, "afternoon", "Kyoto's covered 'kitchen' — narrow lane of food stalls."),
            ("Philosopher's Path", "nature", 45, "afternoon", None),
            ("Kyoto Imperial Palace", "architecture", 60, "morning", None),
            ("Pontocho Alley", "food", 75, "evening", "Narrow riverside dining alley."),
            ("Ryoan-ji Rock Garden", "culture_history", 30, "afternoon", None),
        ],
    },
    "Tokyo": {
        "aliases": [],
        "primary_transit": "subway",
        "stops": [
            ("Senso-ji Temple (Asakusa)", "culture_history", 60, "morning", None),
            ("Meiji Shrine", "culture_history", 60, "morning", None),
            ("Shibuya Crossing", "architecture", 20, "evening", "The world's busiest pedestrian scramble crossing."),
            ("Tsukiji Outer Market", "food", 75, "morning",
             "Historic outer-market food stalls (the wholesale inner market moved to Toyosu)."),
            ("Tokyo Skytree", "architecture", 60, "sunset", "Observation decks over the Kanto plain."),
            ("Shinjuku Golden Gai", "nightlife", 90, "evening", "Cluster of tiny alleyway bars."),
            ("Akihabara", "shopping", 90, "afternoon", "Electronics and anime/manga retail district."),
            ("Ueno Park & Museums", "art", 90, "afternoon", None),
            ("Harajuku Takeshita Street", "shopping", 60, "afternoon", None),
            ("Tokyo Tower", "architecture", 45, "sunset", None),
        ],
    },
    "Paris": {
        "aliases": [],
        "primary_transit": "subway",
        "stops": [
            ("Eiffel Tower", "architecture", 90, "sunset", None),
            ("Louvre Museum", "art", 120, "morning", None),
            ("Notre-Dame Cathedral", "culture_history", 45, "morning",
             "Interior access has varied during post-fire restoration; exterior and Ile de la Cite always viewable."),
            ("Montmartre & Sacre-Coeur", "culture_history", 90, "afternoon", None),
            ("Musee d'Orsay", "art", 90, "morning", None),
            ("Champs-Elysees & Arc de Triomphe", "architecture", 60, "afternoon", None),
            ("Le Marais", "shopping", 75, "afternoon", None),
            ("Seine River banks", "nature", 45, "evening", None),
            ("Latin Quarter", "food", 75, "evening", None),
            ("Palace of Versailles", "culture_history", 180, "morning", "Just outside central Paris; a half-day trip."),
        ],
    },
    "Rome": {
        "aliases": [],
        "primary_transit": "subway",
        "stops": [
            ("Colosseum", "culture_history", 90, "morning", None),
            ("Roman Forum & Palatine Hill", "culture_history", 90, "morning", None),
            ("Vatican Museums & Sistine Chapel", "art", 150, "morning", None),
            ("St. Peter's Basilica", "architecture", 60, "morning", None),
            ("Trevi Fountain", "culture_history", 20, "evening", None),
            ("Pantheon", "architecture", 30, "afternoon", None),
            ("Piazza Navona", "culture_history", 30, "evening", None),
            ("Trastevere", "food", 90, "evening", None),
            ("Spanish Steps", "architecture", 20, "afternoon", None),
            ("Borghese Gallery & Gardens", "art", 90, "afternoon", None),
        ],
    },
    "Barcelona": {
        "aliases": [],
        "primary_transit": "subway",
        "stops": [
            ("Sagrada Familia", "architecture", 90, "morning", None),
            ("Park Guell", "art", 75, "morning", None),
            ("Gothic Quarter (Barri Gotic)", "culture_history", 90, "afternoon", None),
            ("La Rambla", "shopping", 45, "afternoon", None),
            ("La Boqueria Market", "food", 45, "afternoon", None),
            ("Casa Batllo", "architecture", 45, "morning", None),
            ("Barceloneta Beach", "nature", 90, "afternoon", None),
            ("Montjuic & Magic Fountain", "nature", 90, "evening", None),
            ("Picasso Museum", "art", 75, "afternoon", None),
            ("El Born nightlife district", "nightlife", 90, "evening", None),
        ],
    },
    "London": {
        "aliases": [],
        "primary_transit": "subway",
        "stops": [
            ("Tower of London", "culture_history", 90, "morning", None),
            ("British Museum", "art", 120, "any", None),
            ("Buckingham Palace", "culture_history", 45, "morning", "Changing of the Guard runs on a published schedule."),
            ("Westminster Abbey", "architecture", 60, "morning", None),
            ("London Eye", "architecture", 30, "sunset", None),
            ("Camden Market", "shopping", 75, "afternoon", None),
            ("Borough Market", "food", 60, "afternoon", None),
            ("Covent Garden", "shopping", 60, "afternoon", None),
            ("Tate Modern", "art", 90, "afternoon", None),
            ("Soho nightlife district", "nightlife", 90, "evening", None),
        ],
    },
    "New York City": {
        "aliases": ["new york", "nyc", "ny"],
        "primary_transit": "subway",
        "stops": [
            ("Statue of Liberty & Ellis Island", "culture_history", 150, "morning", None),
            ("Central Park", "nature", 90, "afternoon", None),
            ("Metropolitan Museum of Art", "art", 120, "any", None),
            ("Times Square", "architecture", 30, "evening", None),
            ("Empire State Building", "architecture", 45, "sunset", None),
            ("Brooklyn Bridge", "architecture", 45, "afternoon", None),
            ("High Line", "nature", 60, "afternoon", None),
            ("Chelsea Market", "food", 60, "afternoon", None),
            ("9/11 Memorial & Museum", "culture_history", 90, "morning", None),
            ("Broadway show district", "nightlife", 150, "evening", None),
        ],
    },
    "Bangkok": {
        "aliases": [],
        "primary_transit": "subway",
        "stops": [
            ("Grand Palace & Wat Phra Kaew", "culture_history", 120, "morning", None),
            ("Wat Arun (Temple of Dawn)", "culture_history", 60, "sunset", None),
            ("Wat Pho (Reclining Buddha)", "culture_history", 60, "morning", None),
            ("Chatuchak Weekend Market", "shopping", 120, "afternoon", "Only open Friday-Sunday."),
            ("Khao San Road", "nightlife", 90, "evening", None),
            ("Chinatown (Yaowarat) food street", "food", 90, "evening", None),
            ("Jim Thompson House", "culture_history", 45, "afternoon", None),
            ("Chao Phraya River boat ride", "nature", 60, "afternoon", None),
            ("Lumphini Park", "nature", 45, "morning", None),
            ("Silom/Sathorn rooftop bars", "nightlife", 90, "evening", "General area — several rooftop bars cluster here."),
        ],
    },
    "Istanbul": {
        "aliases": [],
        "primary_transit": "subway",
        "stops": [
            ("Hagia Sophia", "culture_history", 60, "morning", None),
            ("Blue Mosque", "architecture", 45, "morning", None),
            ("Topkapi Palace", "culture_history", 120, "morning", None),
            ("Grand Bazaar", "shopping", 90, "afternoon", None),
            ("Spice Bazaar", "shopping", 45, "afternoon", None),
            ("Bosphorus cruise", "nature", 90, "sunset", None),
            ("Basilica Cistern", "culture_history", 30, "afternoon", None),
            ("Galata Tower", "architecture", 30, "sunset", None),
            ("Istiklal Street", "nightlife", 90, "evening", None),
            ("Chora Church (Kariye)", "art", 45, "afternoon", None),
        ],
    },
    "Singapore": {
        "aliases": [],
        "primary_transit": "subway",
        "stops": [
            ("Gardens by the Bay", "nature", 120, "evening", None),
            ("Marina Bay Sands SkyPark", "architecture", 45, "sunset", None),
            ("Merlion Park", "culture_history", 20, "morning", None),
            ("Chinatown Singapore", "culture_history", 75, "afternoon", None),
            ("Little India", "culture_history", 60, "afternoon", None),
            ("Maxwell Food Centre", "food", 75, "evening", "A well-known hawker centre; representative of Singapore's hawker-centre food culture."),
            ("Singapore Botanic Gardens", "nature", 90, "morning", None),
            ("Sentosa Island", "family", 180, "afternoon", None),
            ("Clarke Quay nightlife", "nightlife", 90, "evening", None),
            ("Orchard Road", "shopping", 75, "afternoon", None),
        ],
    },
    "Seoul": {
        "aliases": [],
        "primary_transit": "subway",
        "stops": [
            ("Gyeongbokgung Palace", "culture_history", 90, "morning", None),
            ("Bukchon Hanok Village", "culture_history", 60, "morning", None),
            ("Myeong-dong shopping street", "shopping", 75, "afternoon", None),
            ("Namsan Seoul Tower", "architecture", 45, "sunset", None),
            ("Insadong", "shopping", 60, "afternoon", None),
            ("Gwangjang Market", "food", 60, "evening", None),
            ("Hongdae nightlife district", "nightlife", 90, "evening", None),
            ("Dongdaemun Design Plaza", "architecture", 45, "evening", None),
            ("Changdeokgung Palace & Secret Garden", "culture_history", 90, "morning", None),
            ("Han River Park", "nature", 60, "afternoon", None),
        ],
    },
    "Hong Kong": {
        "aliases": ["hongkong", "hk"],
        "primary_transit": "subway",
        "stops": [
            ("Victoria Peak", "nature", 90, "sunset", None),
            ("Star Ferry (Victoria Harbour)", "nature", 30, "evening", None),
            ("Temple Street Night Market", "shopping", 90, "evening", None),
            ("Man Mo Temple", "culture_history", 30, "afternoon", None),
            ("Tian Tan Buddha & Po Lin Monastery", "culture_history", 150, "morning", "On Lantau Island; a half-day trip via cable car or bus."),
            ("Mong Kok markets", "shopping", 75, "afternoon", None),
            ("Hong Kong Museum of History", "culture_history", 75, "any", None),
            ("Dim sum breakfast in Central", "food", 60, "morning", None),
            ("Avenue of Stars", "culture_history", 30, "evening", None),
            ("Lan Kwai Fong nightlife", "nightlife", 90, "evening", None),
        ],
    },
    "Beijing": {
        "aliases": ["peking"],
        "primary_transit": "subway",
        "stops": [
            ("Forbidden City", "culture_history", 150, "morning", None),
            ("Great Wall (Mutianyu or Badaling section)", "nature", 240, "morning", "Day trip outside central Beijing."),
            ("Temple of Heaven", "culture_history", 75, "morning", None),
            ("Summer Palace", "nature", 120, "afternoon", None),
            ("Tiananmen Square", "culture_history", 30, "morning", None),
            ("Nanluoguxiang hutong alleys", "culture_history", 75, "afternoon", None),
            ("Wangfujing Street", "food", 60, "evening", None),
            ("798 Art District", "art", 90, "afternoon", None),
            ("Houhai Lake nightlife", "nightlife", 90, "evening", None),
        ],
    },
    "Dubai": {
        "aliases": [],
        "primary_transit": "subway",
        "stops": [
            ("Burj Khalifa", "architecture", 60, "sunset", None),
            ("Dubai Mall & Dubai Fountain", "shopping", 120, "evening", None),
            ("Jumeirah Beach & Burj Al Arab view", "architecture", 30, "afternoon", None),
            ("Dubai Marina & JBR Walk", "architecture", 60, "evening", None),
            ("Gold & Spice Souks (Deira)", "shopping", 75, "afternoon", None),
            ("Desert dune safari", "nature", 240, "sunset", "Typically a half-day/evening excursion outside the city."),
            ("Al Fahidi Historical District", "culture_history", 60, "morning", None),
            ("Palm Jumeirah", "architecture", 60, "afternoon", None),
        ],
    },
    "Prague": {
        "aliases": [],
        "primary_transit": "subway",
        "stops": [
            ("Prague Castle", "culture_history", 120, "morning", None),
            ("Charles Bridge", "architecture", 45, "sunset", None),
            ("Old Town Square & Astronomical Clock", "culture_history", 60, "afternoon", None),
            ("Jewish Quarter (Josefov)", "culture_history", 75, "afternoon", None),
            ("Petrin Hill & Lookout Tower", "nature", 90, "sunset", None),
            ("Wenceslas Square", "shopping", 45, "afternoon", None),
            ("Vltava River cruise", "nature", 60, "evening", None),
            ("Traditional beer hall", "food", 90, "evening", None),
        ],
    },
    "Amsterdam": {
        "aliases": [],
        "primary_transit": "train",
        "stops": [
            ("Rijksmuseum", "art", 120, "morning", None),
            ("Van Gogh Museum", "art", 90, "morning", None),
            ("Anne Frank House", "culture_history", 60, "morning", "Advance timed tickets are strongly recommended."),
            ("Canal ring boat tour", "nature", 75, "afternoon", None),
            ("Jordaan district", "shopping", 75, "afternoon", None),
            ("Vondelpark", "nature", 60, "afternoon", None),
            ("Red Light District", "nightlife", 60, "evening", None),
            ("Albert Cuyp Market", "food", 60, "afternoon", None),
        ],
    },
    "Athens": {
        "aliases": [],
        "primary_transit": "subway",
        "stops": [
            ("Acropolis & Parthenon", "culture_history", 120, "morning", None),
            ("Acropolis Museum", "art", 90, "afternoon", None),
            ("Plaka district", "shopping", 75, "afternoon", None),
            ("Ancient Agora", "culture_history", 60, "morning", None),
            ("Syntagma Square", "culture_history", 30, "morning", "Changing of the Guard runs on a published schedule."),
            ("Monastiraki Flea Market", "shopping", 60, "afternoon", None),
            ("Lycabettus Hill", "nature", 60, "sunset", None),
            ("Psiri nightlife district", "nightlife", 90, "evening", None),
        ],
    },
    "Florence": {
        "aliases": ["firenze"],
        "primary_transit": "walk",
        "stops": [
            ("Florence Cathedral (Duomo)", "architecture", 60, "morning", None),
            ("Uffizi Gallery", "art", 120, "morning", None),
            ("Ponte Vecchio", "architecture", 30, "sunset", None),
            ("Piazzale Michelangelo", "nature", 45, "sunset", None),
            ("Accademia Gallery", "art", 60, "morning", "Home of Michelangelo's David."),
            ("Palazzo Pitti & Boboli Gardens", "art", 90, "afternoon", None),
            ("San Lorenzo Market", "shopping", 60, "afternoon", None),
            ("Oltrarno food & wine district", "food", 90, "evening", None),
        ],
    },
    "Venice": {
        "aliases": ["venezia"],
        "primary_transit": "walk",
        "stops": [
            ("St. Mark's Square & Basilica", "culture_history", 75, "morning", None),
            ("Doge's Palace", "culture_history", 90, "morning", None),
            ("Rialto Bridge & Market", "shopping", 60, "afternoon", None),
            ("Grand Canal", "nature", 60, "afternoon",
             "Best experienced by vaporetto (water bus) or gondola — this skill's 5 in-city transport modes do not include a boat mode; treat this as a walk-adjacent viewpoint stop."),
            ("Murano & Burano islands", "art", 180, "afternoon", "Separate islands reached by vaporetto, not modeled in this skill's transport heuristic."),
            ("Bridge of Sighs", "architecture", 20, "afternoon", None),
            ("Cicchetti bar-hopping", "food", 90, "evening", "Venetian small-plates bar crawl."),
        ],
    },
    "Vienna": {
        "aliases": ["wien"],
        "primary_transit": "subway",
        "stops": [
            ("Schonbrunn Palace", "culture_history", 120, "morning", None),
            ("St. Stephen's Cathedral", "architecture", 45, "morning", None),
            ("Vienna State Opera", "art", 60, "evening", None),
            ("Belvedere Palace", "art", 90, "any", None),
            ("Naschmarkt", "food", 60, "afternoon", None),
            ("Hofburg Palace", "culture_history", 75, "morning", None),
            ("Prater Park & Giant Ferris Wheel", "family", 90, "afternoon", None),
            ("Cafe Central (Viennese coffeehouse culture)", "food", 45, "afternoon", None),
        ],
    },
    "Lisbon": {
        "aliases": ["lisboa"],
        "primary_transit": "train",
        "stops": [
            ("Belem Tower", "architecture", 45, "morning", None),
            ("Jeronimos Monastery", "culture_history", 75, "morning", None),
            ("Alfama district & Tram 28", "culture_history", 90, "afternoon", None),
            ("Sao Jorge Castle", "culture_history", 75, "sunset", None),
            ("Time Out Market", "food", 60, "evening", None),
            ("Bairro Alto nightlife", "nightlife", 90, "evening", None),
            ("Praca do Comercio", "architecture", 30, "afternoon", None),
            ("LX Factory", "shopping", 60, "afternoon", None),
        ],
    },
    "Cairo": {
        "aliases": [],
        "primary_transit": "taxi",
        "stops": [
            ("Pyramids of Giza & Sphinx", "culture_history", 150, "morning", None),
            ("Egyptian Museum", "art", 120, "any", None),
            ("Khan el-Khalili Bazaar", "shopping", 90, "afternoon", None),
            ("Islamic Cairo (Sultan Hassan Mosque area)", "architecture", 90, "afternoon", None),
            ("Nile River felucca ride", "nature", 60, "sunset", None),
            ("Coptic Cairo", "culture_history", 60, "afternoon", None),
        ],
    },
    "Cape Town": {
        "aliases": ["capetown"],
        "primary_transit": "taxi",
        "stops": [
            ("Table Mountain", "nature", 150, "morning", None),
            ("Cape of Good Hope & Cape Point", "nature", 180, "afternoon", "Roughly an hour outside central Cape Town."),
            ("Robben Island", "culture_history", 210, "morning", "Ferry tour to the former prison island; advance booking advised."),
            ("V&A Waterfront", "shopping", 90, "afternoon", None),
            ("Bo-Kaap district", "culture_history", 60, "afternoon", None),
            ("Boulders Beach penguin colony", "nature", 90, "afternoon", None),
            ("Kirstenbosch Botanical Garden", "nature", 90, "afternoon", None),
        ],
    },
    "Marrakech": {
        "aliases": ["marrakesh"],
        "primary_transit": "taxi",
        "stops": [
            ("Jemaa el-Fnaa square", "culture_history", 90, "evening", None),
            ("Majorelle Garden", "nature", 60, "morning", None),
            ("Bahia Palace", "architecture", 60, "morning", None),
            ("Medina souks", "shopping", 120, "afternoon", None),
            ("Koutoubia Mosque (exterior)", "architecture", 20, "afternoon", None),
            ("Saadian Tombs", "culture_history", 45, "afternoon", None),
            ("Traditional hammam & spa", "family", 90, "afternoon", None),
        ],
    },
    "Sydney": {
        "aliases": [],
        "primary_transit": "train",
        "stops": [
            ("Sydney Opera House", "architecture", 60, "morning", None),
            ("Sydney Harbour Bridge", "architecture", 60, "afternoon", None),
            ("Bondi Beach", "nature", 120, "afternoon", None),
            ("The Rocks district", "culture_history", 75, "morning", None),
            ("Darling Harbour", "family", 90, "evening", None),
            ("Royal Botanic Garden", "nature", 60, "morning", None),
            ("Bondi to Coogee coastal walk", "nature", 120, "afternoon", None),
        ],
    },
    "Mexico City": {
        "aliases": ["cdmx", "ciudad de mexico", "mexico d.f."],
        "primary_transit": "subway",
        "stops": [
            ("Zocalo & Metropolitan Cathedral", "culture_history", 60, "morning", None),
            ("Templo Mayor", "culture_history", 60, "morning", None),
            ("Frida Kahlo Museum (Casa Azul)", "art", 90, "afternoon", None),
            ("Chapultepec Park & Castle", "nature", 120, "afternoon", None),
            ("National Museum of Anthropology", "art", 120, "any", None),
            ("Xochimilco canals", "nature", 120, "afternoon", None),
            ("Teotihuacan pyramids", "culture_history", 180, "morning", "Day trip outside the city."),
            ("Coyoacan district", "food", 90, "evening", None),
        ],
    },
    "Rio de Janeiro": {
        "aliases": ["rio"],
        "primary_transit": "taxi",
        "stops": [
            ("Christ the Redeemer (Corcovado)", "culture_history", 120, "morning", "Reached by cog train or van up Corcovado mountain."),
            ("Sugarloaf Mountain", "nature", 120, "sunset", None),
            ("Copacabana Beach", "nature", 90, "afternoon", None),
            ("Ipanema Beach", "nature", 90, "afternoon", None),
            ("Santa Teresa district", "art", 75, "afternoon", None),
            ("Selaron Steps", "art", 20, "afternoon", None),
            ("Tijuca Forest", "nature", 90, "morning", None),
        ],
    },
    "Cusco": {
        "aliases": ["cuzco"],
        "primary_transit": "taxi",
        "stops": [
            ("Plaza de Armas, Cusco", "culture_history", 45, "morning", None),
            ("Qorikancha (Temple of the Sun)", "culture_history", 60, "morning", None),
            ("Sacsayhuaman", "culture_history", 75, "afternoon", None),
            ("San Pedro Market", "food", 45, "afternoon", None),
            ("Cusco Cathedral", "architecture", 45, "morning", None),
            ("San Blas artisan district", "art", 60, "afternoon", None),
            ("Machu Picchu", "culture_history", 240, "morning", "A separate full-day trip via train from Cusco, not a same-day city stop."),
        ],
    },
    "Ubud": {
        "aliases": ["bali", "bali (ubud)"],
        "primary_transit": "taxi",
        "stops": [
            ("Tegallalang Rice Terraces", "nature", 60, "morning", None),
            ("Sacred Monkey Forest Sanctuary", "nature", 60, "morning", None),
            ("Ubud Palace", "culture_history", 30, "afternoon", None),
            ("Ubud Art Market", "shopping", 60, "afternoon", None),
            ("Campuhan Ridge Walk", "nature", 60, "morning", None),
            ("Goa Gajah (Elephant Cave)", "culture_history", 45, "afternoon", None),
            ("Tirta Empul Water Temple", "culture_history", 60, "morning", None),
        ],
    },
    "Hanoi": {
        "aliases": [],
        "primary_transit": "taxi",
        "stops": [
            ("Hoan Kiem Lake & Ngoc Son Temple", "culture_history", 45, "morning", None),
            ("Old Quarter food streets", "food", 90, "evening", None),
            ("Ho Chi Minh Mausoleum complex", "culture_history", 90, "morning", None),
            ("Temple of Literature", "culture_history", 60, "morning", None),
            ("Train Street", "architecture", 20, "afternoon", None),
            ("Water Puppet Theatre", "art", 60, "evening", None),
            ("Dong Xuan Market", "shopping", 60, "afternoon", None),
        ],
    },
    "Jerusalem": {
        "aliases": [],
        "primary_transit": "train",
        "stops": [
            ("Western Wall", "culture_history", 45, "morning", None),
            ("Old City quarters walk", "culture_history", 120, "morning", None),
            ("Church of the Holy Sepulchre", "culture_history", 45, "morning", None),
            ("Dome of the Rock exterior view", "architecture", 30, "morning", "Access rules for the Temple Mount vary; exterior viewpoints are always available."),
            ("Mahane Yehuda Market", "food", 75, "afternoon", None),
            ("Yad Vashem", "culture_history", 120, "afternoon", None),
            ("Mount of Olives viewpoint", "nature", 45, "sunset", None),
        ],
    },
}

# Generic fallback template used whenever a city is not in CITY_DB_RAW, or
# once a curated city's unique stops are fully used up by earlier days of
# the same visit. NEVER a specific, named, invented attraction — always a
# category-level suggestion, and every entry discloses this in `notes`.
GENERIC_STOPS_RAW: List[Tuple[str, str, int, str, Optional[str]]] = [
    ("Historic center / old town", "culture_history", 90, "morning",
     "Generic suggestion: no curated attraction data for this city yet — explore the main historic or old-town district."),
    ("Leading local museum or landmark", "art", 75, "afternoon",
     "Generic suggestion: pick a well-reviewed local museum, gallery, or landmark."),
    ("Central market or shopping street", "shopping", 60, "afternoon",
     "Generic suggestion: explore a well-known market or shopping street."),
    ("City park or green space", "nature", 60, "morning",
     "Generic suggestion: a central park or scenic natural area."),
    ("Notable architecture or skyline viewpoint", "architecture", 45, "sunset",
     "Generic suggestion: a well-known building, bridge, or viewpoint."),
    ("Well-reviewed local restaurant", "food", 75, "evening",
     "Generic suggestion: no specific restaurant recommended — check current local reviews."),
    ("Evening entertainment district", "nightlife", 90, "evening",
     "Generic suggestion: a central nightlife or entertainment area."),
    ("Family-friendly local attraction", "family", 90, "afternoon",
     "Generic suggestion: a zoo, aquarium, or family-oriented attraction, if available."),
]


def _make_stop(t: Tuple[str, str, int, str, Optional[str]]) -> Dict[str, Any]:
    name, category, duration, best_time, notes = t
    assert category in FOCUS_ENUM, f"bad category in DB: {category!r}"
    assert best_time in BEST_TIME_ENUM, f"bad best_time in DB: {best_time!r}"
    stop: Dict[str, Any] = {
        "name": name,
        "category": category,
        "suggested_duration_minutes": duration,
        "best_time": best_time,
    }
    if notes:
        stop["notes"] = notes
    return stop


def _build_city_db() -> Dict[str, Dict[str, Any]]:
    db: Dict[str, Dict[str, Any]] = {}
    for canonical, entry in CITY_DB_RAW.items():
        db[canonical] = {
            "aliases": entry["aliases"],
            "primary_transit": entry["primary_transit"],
            "stops": [_make_stop(t) for t in entry["stops"]],
        }
    return db


def _normalize_key(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower())


CITY_DB: Dict[str, Dict[str, Any]] = _build_city_db()
GENERIC_STOPS: List[Dict[str, Any]] = [_make_stop(t) for t in GENERIC_STOPS_RAW]

CITY_LOOKUP: Dict[str, str] = {}
for _canonical, _entry in CITY_DB.items():
    CITY_LOOKUP[_normalize_key(_canonical)] = _canonical
    for _alias in _entry["aliases"]:
        CITY_LOOKUP[_normalize_key(_alias)] = _canonical


# ---------------------------------------------------------------------------
# Input readers
# ---------------------------------------------------------------------------

def read_destinations(obj: Dict[str, Any]) -> List[str]:
    value = obj.get("destinations")
    if value is None:
        raise ItineraryError("BAD_INPUT", "Missing required field 'destinations'.")
    if not isinstance(value, list) or len(value) == 0:
        raise ItineraryError("BAD_INPUT", "'destinations' must be a non-empty list of city name strings.")
    if len(value) > MAX_DESTINATIONS:
        raise ItineraryError(
            "BAD_INPUT", f"'destinations' must have at most {MAX_DESTINATIONS} entries, got {len(value)}."
        )
    cleaned: List[str] = []
    for i, item in enumerate(value):
        if not isinstance(item, str) or item.strip() == "":
            raise ItineraryError("BAD_INPUT", f"destinations[{i}] must be a non-empty string.")
        cleaned.append(item.strip())
    return cleaned


def read_total_days(obj: Dict[str, Any], num_destinations: int) -> int:
    value = obj.get("total_days")
    if value is None:
        raise ItineraryError("BAD_INPUT", "Missing required field 'total_days'.")
    if isinstance(value, bool) or not isinstance(value, int):
        raise ItineraryError("BAD_INPUT", f"'total_days' must be an integer, got {type(value).__name__}.")
    if value < 1:
        raise ItineraryError("INVALID_DAY_COUNT", f"'total_days' must be >= 1, got {value}.")
    if value > MAX_TOTAL_DAYS:
        raise ItineraryError("INVALID_DAY_COUNT", f"'total_days' must be <= {MAX_TOTAL_DAYS}, got {value}.")
    if value < num_destinations:
        raise ItineraryError(
            "INVALID_DAY_COUNT",
            f"'total_days' ({value}) is less than the number of destinations ({num_destinations}); "
            "every destination needs at least 1 day.",
        )
    return value


def read_pace(obj: Dict[str, Any]) -> str:
    value = obj.get("pace", DEFAULT_PACE)
    if value is None:
        return DEFAULT_PACE
    if not isinstance(value, str) or value not in STOPS_PER_DAY:
        raise ItineraryError(
            "BAD_INPUT", f"'pace' must be one of {list(PACE_ENUM)}, got {value!r}."
        )
    return value


def read_focus(obj: Dict[str, Any]) -> List[str]:
    value = obj.get("focus", [])
    if value is None:
        return []
    if not isinstance(value, list):
        raise ItineraryError("BAD_INPUT", "'focus' must be a list of category strings.")
    out: List[str] = []
    for item in value:
        if not isinstance(item, str) or item not in FOCUS_ENUM:
            raise ItineraryError(
                "BAD_INPUT", f"'focus' entries must be one of {list(FOCUS_ENUM)}, got {item!r}."
            )
        if item not in out:
            out.append(item)
    return out


def read_day_allocation(obj: Dict[str, Any], destinations: List[str], total_days: int) -> List[int]:
    """Returns the per-destination day count, in the same order as
    `destinations`. If 'day_allocation' is supplied it must be a list of
    positive integers, one per destination, summing to total_days. Otherwise
    total_days is split as evenly as possible, with the remainder going to
    the first-listed destinations (in the order given)."""
    n = len(destinations)
    raw = obj.get("day_allocation")
    if raw is not None:
        if not isinstance(raw, list) or not all(
            isinstance(x, int) and not isinstance(x, bool) for x in raw
        ):
            raise ItineraryError(
                "BAD_INPUT",
                "'day_allocation' must be a list of integers, one per destination.",
            )
        if len(raw) != n:
            raise ItineraryError(
                "INVALID_DAY_COUNT",
                f"'day_allocation' has {len(raw)} entries but there are {n} destination(s).",
            )
        if any(x < 1 for x in raw):
            raise ItineraryError("INVALID_DAY_COUNT", "Every 'day_allocation' entry must be >= 1.")
        if sum(raw) != total_days:
            raise ItineraryError(
                "INVALID_DAY_COUNT",
                f"'day_allocation' sums to {sum(raw)} but 'total_days' is {total_days}.",
            )
        return raw
    base, remainder = divmod(total_days, n)
    return [base + 1 if i < remainder else base for i in range(n)]


def read_bool(obj: Dict[str, Any], field: str, default: bool) -> bool:
    value = obj.get(field, default)
    if isinstance(value, bool):
        return value
    raise ItineraryError("BAD_INPUT", f"'{field}' must be a boolean, got {type(value).__name__}.")


# ---------------------------------------------------------------------------
# Core planning logic
# ---------------------------------------------------------------------------

def parse_destination(raw: str) -> Tuple[str, Optional[str]]:
    """Accepts 'City' or 'City, Country'. Returns (city_query, country_hint)."""
    parts = raw.split(",", 1)
    city_query = parts[0].strip()
    country_hint = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None
    return city_query, country_hint


def lookup_city(city_query: str) -> Optional[str]:
    return CITY_LOOKUP.get(_normalize_key(city_query))


def prioritize(stops: List[Dict[str, Any]], focus: List[str]) -> List[Dict[str, Any]]:
    """Stable-partitions `stops` so focus-matching categories come first,
    preserving the curated database order within each group. With an empty
    `focus`, the database order is used unchanged."""
    if not focus:
        return list(stops)
    focus_set = set(focus)
    primary = [s for s in stops if s["category"] in focus_set]
    secondary = [s for s in stops if s["category"] not in focus_set]
    return primary + secondary


def sort_stops_by_time(stops: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(stops, key=lambda s: _TIME_RANK[s["best_time"]])


def build_transport(stops: List[Dict[str, Any]], primary_transit: str) -> List[Dict[str, Any]]:
    """A documented, deterministic PLANNING HEURISTIC — NOT live routing,
    geocoding, or transit-API data:
      - The first leg of the day (an unspecified "Hotel" to the first stop)
        always defaults to mode="taxi", 20 minutes flat, because the
        traveler's actual lodging location is unknown.
      - Two consecutive stops in the SAME category default to mode="walk",
        15 minutes (thematically clustered sights tend to be geographically
        close — e.g. temple-hopping districts, museum quarters).
      - Any other transition uses the city's single documented dominant
        local-transit mode (`primary_transit`) at a fixed estimated
        duration (see TRANSIT_MINUTES)."""
    transport: List[Dict[str, Any]] = []
    prev_label = "Hotel"
    prev_category: Optional[str] = None
    for idx, stop in enumerate(stops):
        if idx == 0:
            mode, minutes = HOTEL_LEG_MODE, HOTEL_LEG_MINUTES
        elif stop["category"] == prev_category:
            mode, minutes = SAME_CATEGORY_MODE, SAME_CATEGORY_MINUTES
        else:
            mode = primary_transit
            minutes = TRANSIT_MINUTES[primary_transit]
        transport.append({"from": prev_label, "to": stop["name"], "mode": mode, "est_minutes": minutes})
        prev_label = stop["name"]
        prev_category = stop["category"]
    return transport


def build_day(
    day_number: int,
    city_display: str,
    coverage: str,
    chosen_stops: List[Dict[str, Any]],
    primary_transit: str,
) -> Dict[str, Any]:
    ordered = sort_stops_by_time(chosen_stops)
    return {
        "day": day_number,
        "city": city_display,
        "data_coverage": coverage,
        "stops": ordered,
        "transport": build_transport(ordered, primary_transit),
    }


def mode_plan(obj: Dict[str, Any]) -> Dict[str, Any]:
    destinations = read_destinations(obj)
    total_days = read_total_days(obj, len(destinations))
    pace = read_pace(obj)
    focus = read_focus(obj)
    day_allocation = read_day_allocation(obj, destinations, total_days)
    stops_per_day = STOPS_PER_DAY[pace]

    days_output: List[Dict[str, Any]] = []
    day_counter = 0
    curated_days = 0
    generic_days = 0
    cities_curated: List[str] = []
    cities_generic: List[str] = []

    for dest_index, dest_raw in enumerate(destinations):
        city_query, _country_hint = parse_destination(dest_raw)
        canonical = lookup_city(city_query)
        city_days = day_allocation[dest_index]

        if canonical is not None:
            db_entry = CITY_DB[canonical]
            ordered_stops = prioritize(db_entry["stops"], focus)
            primary_transit = db_entry["primary_transit"]
            if canonical not in cities_curated:
                cities_curated.append(canonical)
            pointer = 0
        else:
            db_entry = None
            ordered_stops = []
            primary_transit = "taxi"
            if city_query not in cities_generic:
                cities_generic.append(city_query)
            pointer = 0

        for _ in range(city_days):
            day_counter += 1
            if db_entry is not None:
                remaining = ordered_stops[pointer:]
                if remaining:
                    take = remaining[:stops_per_day]
                    pointer += len(take)
                    day = build_day(day_counter, canonical, "curated", take, primary_transit)
                    curated_days += 1
                else:
                    # Curated city, but every unique curated stop has already
                    # been used on an earlier day of this same visit. Falls
                    # back to the generic template rather than repeating a
                    # stop or inventing a new one.
                    take = prioritize(GENERIC_STOPS, focus)[:stops_per_day]
                    day = build_day(day_counter, canonical, "generic", take, "taxi")
                    generic_days += 1
            else:
                take = prioritize(GENERIC_STOPS, focus)[:stops_per_day]
                day = build_day(day_counter, city_query, "generic", take, primary_transit)
                generic_days += 1
            days_output.append(day)

    notes = (
        f"Itinerary covers {total_days} day(s) across {len(destinations)} destination(s) "
        f"({curated_days} day(s) used real curated attraction data, {generic_days} day(s) used the "
        "generic fallback template). Days per destination are split as evenly as possible, with any "
        "remainder day(s) going to the first-listed destination(s), unless 'day_allocation' was given "
        "explicitly. In-city transport (mode, est_minutes) is a simple documented planning heuristic "
        "only — there is no geocoding, no distance calculation, and no live transit/routing API behind "
        "it. A generic-fallback day never names a specific attraction; it only offers category-level "
        "suggestions, each disclosed as such in its 'notes' field."
    )

    return {
        "trip": {
            "total_days": total_days,
            "destinations": destinations,
            "pace": pace,
            "focus": focus,
        },
        "days": days_output,
        "notes": notes,
        "summary": {
            "cities_curated": sorted(cities_curated),
            "cities_generic": cities_generic,
            "curated_days": curated_days,
            "generic_days": generic_days,
            "day_allocation": day_allocation,
        },
    }


# ---------------------------------------------------------------------------
# Dispatch / envelope
# ---------------------------------------------------------------------------

DISPATCH = {
    "plan": mode_plan,
}


def run(obj: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(obj, dict):
        raise ItineraryError("BAD_INPUT", "Input must be a single JSON object.")
    mode = obj.get("mode")
    if mode is None:
        raise ItineraryError("BAD_INPUT", "Missing required field 'mode'.")
    if mode not in VALID_MODES:
        raise ItineraryError(
            "UNKNOWN_MODE", f"Unknown mode '{mode}'. Expected one of: {', '.join(VALID_MODES)}."
        )
    data = DISPATCH[mode](obj)
    return {
        "ok": True,
        "skill": SKILL_NAME,
        "version": SKILL_VERSION,
        "mode": mode,
        "data": data,
    }


def read_input(path: Optional[str]) -> Dict[str, Any]:
    if path:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                raw = handle.read()
        except OSError as exc:
            raise ItineraryError("BAD_INPUT", f"Could not read input file: {exc}")
    else:
        raw = sys.stdin.read()
    if raw.strip() == "":
        raise ItineraryError("BAD_INPUT", "No input provided (empty stdin/file).")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ItineraryError("BAD_INPUT", f"Input is not valid JSON: {exc}")


def emit_error(code: str, message: str) -> None:
    envelope = {
        "ok": False,
        "skill": SKILL_NAME,
        "version": SKILL_VERSION,
        "error": {"code": code, "message": message},
    }
    print(json.dumps(envelope, ensure_ascii=False))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="travel_itinerary_planner.py",
        description=(
            "FinChip Studio travel-itinerary-planner: a deterministic, offline, zero-key "
            "day-by-day trip itinerary builder with in-city transport heuristics."
        ),
    )
    parser.add_argument(
        "input",
        nargs="?",
        default=None,
        help="Path to a JSON input file. If omitted, the JSON object is read from stdin.",
    )
    try:
        args = parser.parse_args(argv)
        obj = read_input(args.input)
        result = run(obj)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except ItineraryError as exc:
        emit_error(exc.code, exc.message)
        return 1
    except Exception as exc:  # noqa: BLE001 - never leak a traceback
        emit_error("INTERNAL", f"Unexpected error: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
