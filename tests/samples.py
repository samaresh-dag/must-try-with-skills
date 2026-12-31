"""An invented note and a claim about it, shared by the tests."""

import json

LINK = "https://blog.example/tiffins"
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
    answer = {"raw_note_id": note_id, "extractor_version": VERSION, "items": [CLAIM]}
    path = folder / f"{note_id}.json"
    path.write_text(json.dumps(answer | changes))
    return path
