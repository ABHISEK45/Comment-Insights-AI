import json
from pathlib import Path

from src.normalize import normalize_all
from src.stats import find_spam

ACTOR = Path(__file__).parent.parent / ".actor"


def test_all_schemas_are_valid_json():
    for path in ACTOR.glob("*.json"):
        json.loads(path.read_text())


def test_demo_prefill_makes_one_report():
    prefill = json.loads((ACTOR / "input_schema.json").read_text())["properties"]["comments"]["prefill"]
    groups = normalize_all(prefill)
    assert len(groups) == 1
    comments = next(iter(groups.values()))
    assert len(comments) - len(find_spam(comments)) >= 10


def test_price_matches_plan():
    events = json.loads((ACTOR / "pay_per_event.json").read_text())
    assert events["post-report"]["eventPriceUsd"] == 0.15
