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
    def generate_json(self, prompt):
        return json.dumps(ANSWER)


def read_items(folder):
    return [json.loads(p.read_text()) for p in sorted(folder.glob("0*.json"))]


def comments_for(post, count, likes=1):
    return [{"postUrl": f"https://www.instagram.com/p/{post}/", "id": f"{post}{i}",
             "text": f"Recipe please? number {i}", "likesCount": likes, "ownerUsername": "secret_user"}
            for i in range(count)]


def test_actor_charges_only_real_reports(tmp_path, monkeypatch):
    kvs = tmp_path / "key_value_stores" / "default"
    kvs.mkdir(parents=True)
    # One post with enough comments, one thin post with 5: only the first is reported and charged.
    (kvs / "INPUT.json").write_text(json.dumps({"comments": comments_for("AAA", 12) + comments_for("BBB", 5)}))
    monkeypatch.setenv("APIFY_LOCAL_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("ACTOR_TEST_PAY_PER_EVENT", "true")
    monkeypatch.setenv("ACTOR_USE_CHARGING_LOG_DATASET", "true")

    try:
        asyncio.run(run(llm=FakeLlm()))
    except SystemExit as exit_:  # the SDK exits the process when the Actor finishes
        assert exit_.code in (0, None)

    items = read_items(tmp_path / "datasets" / "default")
    assert [i["postUrl"] for i in items] == ["https://www.instagram.com/p/AAA/"]
    assert "secret_user" not in json.dumps(items)
    charges = [c for c in read_items(tmp_path / "datasets" / "charging-log") if c["event_name"] == "post-report"]
    assert sum(c["charged_count"] for c in charges) == 1
    assert (kvs / "REPORT").read_text().startswith("# Instagram post")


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
