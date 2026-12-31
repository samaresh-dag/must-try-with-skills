"""An invented note and a claim about it, shared by the tests."""

LINK = "https://blog.example/tiffins"
TEXT = "Asha Tiffins in Brookefield, pudi dosa ₹60, worth the walk"
VERSION = "claude-opus-5-6@skill-v1"
CLAIM = {
    "person": None,
    "place": "Asha Tiffins",
    "area": "Brookefield",
    "stance": "vouch",
    "dishes": ["Pudi dosa"],
    "price_inr": 60,
    "price_kind": "dish",
    "unsure": False,
    "unsure_reason": None,
    "evidence": "pudi dosa ₹60, worth the walk",
}
