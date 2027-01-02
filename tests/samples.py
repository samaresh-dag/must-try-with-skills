"""An invented note and a claim about it, shared by the tests."""

import json

from musttry.load import BEFORE_LANDMARKS

LINK = "https://blog.example/tiffins"
OTHER_LINK = "https://food.example/dosas"
PIN = "12.9661,77.7169"
TEXT = "Asha Tiffins in Brookefield, pudi dosa ₹60, worth the walk"
VERSION = "claude-opus-5-6@skill-v1"
CLAIM = {
    "person": None,
    "place": "Asha Tiffins",
    "area": "Brookefield",
    "stance": "vouch",
    "strength": "strong",
    "dishes": ["Pudi dosa"],
    "price_inr": 60,
    "price_kind": "dish",
    "unsure": False,
    "unsure_reason": None,
    "evidence": "pudi dosa ₹60, worth the walk",
}


def claim(**changes):
    """The invented claim with any part changed."""
    return CLAIM | only_a_vouch_has_strength(changes)


def only_a_vouch_has_strength(changes):
    """Changing a Vouch to another stance takes its strength away too."""
    return changes if changes.get("stance", "vouch") == "vouch" else {"strength": None} | changes


def write_answer(folder, note_id, **changes):
    """Write an answer file for a saved note, with any part changed."""
    answer = {"raw_note_id": note_id, "extractor_version": VERSION, "items": [CLAIM]} | changes
    if answer["extractor_version"] not in BEFORE_LANDMARKS:
        answer["items"] = [{"landmark": None} | item for item in answer["items"]]
    path = folder / f"{note_id}.json"
    path.write_text(json.dumps(answer))
    return path


# An invented place in the shape Nominatim documents for format=jsonv2:
# https://nominatim.org/release-docs/latest/api/Search/
FOUND = {
    "place_id": 204751033,
    "licence": "Data © OpenStreetMap contributors, ODbL 1.0. http://osm.org/copyright",
    "osm_type": "node",
    "osm_id": 437595031,
    "lat": "12.9661000",
    "lon": "77.7169000",
    "category": "amenity",
    "type": "restaurant",
    "place_rank": 30,
    "importance": 9.99999999995449e-06,
    "addresstype": "amenity",
    "name": "Asha Tiffins",
    "display_name": "Asha Tiffins, Brookefield, Bengaluru, Karnataka, 560037, India",
    "boundingbox": ["12.9660500", "12.9661500", "77.7168500", "77.7169500"],
}
ELSEWHERE = FOUND | {
    "osm_id": 437595032,
    "lat": "12.9986000",
    "lon": "77.7610000",
    "display_name": "Asha Tiffins, Kadugodi, Bengaluru, Karnataka, 560067, India",
}
