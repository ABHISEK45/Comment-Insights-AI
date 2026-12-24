"""Runs the whole Actor locally with a fake LLM and checks what gets charged."""

import asyncio
import json

from src.main import make_llm, run, thin_post_note
from src.normalize import Comment

ANSWER = {
    "summary": "People want the recipe.",
    "sentiment": "positive",
    "positiveIds": ["c1"],
    "audienceQuestions": [{"question": "Recipe?", "contentIdea": "Recipe video", "commentIds": ["c1"]}],
    "replyDrafts": [],
}


class FakeLlm:
    def generate_json(self, prompt, *, timeout, deadline):
        return json.dumps(ANSWER)


def read_items(folder):
    return [json.loads(p.read_text()) for p in sorted(folder.glob("0*.json"))]


def comments_for(post, count, likes=1):
    return [{"postUrl": f"https://www.instagram.com/p/{post}/", "id": f"{post}{i}",
             "text": f"Recipe please? number {i}", "likesCount": likes, "ownerUsername": "secret_user"}
            for i in range(count)]


def test_actor_charges_only_real_reports(tmp_path, monkeypatch):
    class DownOnSecondPost(FakeLlm):
        calls = 0

        def generate_json(self, prompt, **limits):
            self.calls += 1
            if self.calls == 2:
                raise RuntimeError("down")
            return super().generate_json(prompt, **limits)

    kvs = tmp_path / "key_value_stores" / "default"
    kvs.mkdir(parents=True)
    # Largest post first: a full report (charged), AI down (free stats only), too few comments (skipped).
    (kvs / "INPUT.json").write_text(json.dumps(
        {"comments": comments_for("AAA", 12) + comments_for("CCC", 11) + comments_for("BBB", 5)}))
    monkeypatch.setenv("APIFY_LOCAL_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("ACTOR_TEST_PAY_PER_EVENT", "true")
    monkeypatch.setenv("ACTOR_USE_CHARGING_LOG_DATASET", "true")

    try:
        asyncio.run(run(llm=DownOnSecondPost()))
    except SystemExit as exit_:  # the SDK exits the process when the Actor finishes
        assert exit_.code in (0, None)

    items = read_items(tmp_path / "datasets" / "default")
    assert [(i["postUrl"], i["reportType"]) for i in items] == [
        ("https://www.instagram.com/p/AAA/", "full"), ("https://www.instagram.com/p/CCC/", "stats-only")]
    assert "secret_user" not in json.dumps(items)
    charges = [c for c in read_items(tmp_path / "datasets" / "charging-log") if c["event_name"] == "post-report"]
    assert sum(c["charged_count"] for c in charges) == 1
    markdown = (kvs / "REPORT").read_text()
    assert markdown.startswith("# Instagram post")
    assert "Stats only, AI analysis unavailable, not charged" in markdown


def test_maximum_charge_limits_what_is_scraped(monkeypatch):
    from types import SimpleNamespace

    from src.sources import InputError

    fetched, messages = [], []

    async def fake_scrape(platform, urls, per_post):
        fetched.extend(urls)
        raise InputError("stop here")

    class FakeActor:  # the real one can start only once per process
        log = SimpleNamespace(warning=messages.append)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *error):
            return False

        async def get_input(self):
            return {"postUrls": [f"https://www.instagram.com/p/POST{i}/" for i in range(5)]}

        def is_at_home(self):
            return False

        def get_charging_manager(self):
            return SimpleNamespace(calculate_max_event_charge_count_within_limit=lambda event: self.affordable)

        async def set_status_message(self, message):
            pass

        async def fail(self, status_message):
            pass

    monkeypatch.setattr("src.main.scrape_platform", fake_scrape)
    monkeypatch.setattr("src.main.Actor", FakeActor())
    for affordable, expected in ((2, 2), (0, 1), (5, 5), (None, 5)):
        fetched.clear()
        messages.clear()
        FakeActor.affordable = affordable
        asyncio.run(run(llm=FakeLlm()))
        assert len(fetched) == expected
        assert any("maximum charge" in m for m in messages) == (expected < 5)


def test_thin_post_note():
    def make(n, platform="instagram"):
        return [Comment(str(i), "k", "https://u", "", platform, "t", 0, 0, None, False, False) for i in range(n)]

    assert thin_post_note(make(20)) is None
    assert thin_post_note(make(15)) == (
        "Instagram returned 15 comments for https://u; free Apify plans are limited to 15 per post")
    assert thin_post_note(make(12, "tiktok")) == "TikTok returned 12 comments for https://u"


class SpyClient:
    def __init__(self, api_key=None, log=None):
        self.api_key = api_key


def test_own_gemini_key_is_used(monkeypatch):
    monkeypatch.setattr("src.main.GeminiClient", SpyClient)
    assert make_llm({"geminiApiKey": "  user-key  "}).api_key == "user-key"


def test_default_key_when_none_given(monkeypatch):
    monkeypatch.setattr("src.main.GeminiClient", SpyClient)
    assert make_llm({}).api_key is None
    assert make_llm({"geminiApiKey": "   "}).api_key is None


def test_free_plan_limit():
    from src.main import FREE_PLAN_MAX_REPORTS, free_plan_limit

    assert free_plan_limit({}, is_paying=False) == FREE_PLAN_MAX_REPORTS
    assert free_plan_limit({}, is_paying=True) is None
    assert free_plan_limit({"geminiApiKey": "k"}, is_paying=False) is None


def test_minimum_charge_from_scraper_error():
    from decimal import Decimal

    from src.main import minimum_charge

    error = RuntimeError("POST /v2/acts/x/runs: Maximum cost per run is less than the allowed minimum of $0.50")
    assert minimum_charge(error) == Decimal("0.50")
    assert minimum_charge(RuntimeError("other")) is None


def test_scraper_retries_with_its_minimum_cap(monkeypatch):
    from decimal import Decimal
    from types import SimpleNamespace

    import src.main as main

    caps = []

    async def fake_call(actor_id, run_input, max_total_charge_usd):
        caps.append(max_total_charge_usd)
        if max_total_charge_usd < Decimal("0.5"):
            raise RuntimeError("Maximum cost per run is less than the allowed minimum of $0.50")
        return SimpleNamespace(status="SUCCEEDED", default_dataset_id="d1")

    async def fake_read(dataset_id, records):
        records.append({"cid": "1", "comment": "hi", "videoId": "abc"})

    monkeypatch.setattr(main, "read_dataset", fake_read)
    monkeypatch.setattr(main, "Actor", SimpleNamespace(
        call=fake_call, log=SimpleNamespace(info=lambda m: None, warning=lambda m: None)))
    records = asyncio.run(main.scrape_platform("youtube", ["https://www.youtube.com/watch?v=abc"], 100))
    assert len(records) == 1
    assert caps == [Decimal("0.21"), Decimal("0.50")]
