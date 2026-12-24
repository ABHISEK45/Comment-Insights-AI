import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from src.analyzer import AiUnavailableError, AnalysisError, analyze_post, build_prompt, stats_report, to_markdown
from src.normalize import Comment

BASE = datetime(2026, 12, 1, tzinfo=timezone.utc)
TEXTS = [
    ("Where can I buy this jacket? Need it", 50, 0),      # c1 most liked
    ("The sound quality was really bad in this one", 30, 2),
    ("Love the editing style, so clean", 20, 1),
    ("Please do a part 2 about the winter collection", 15, 0),
    ("Does it come in black?", 10, 0),
    ("Too expensive for what it is honestly", 8, 0),
    ("Amazing content as always", 5, 0),
    ("What camera do you use?", 4, 0),
    ("first", 0, 0),
    ("This is great", 0, 0),
    ("Check my profile for giveaways", 100, 0),            # spam, never analysed
]


def make_comments():
    return [
        Comment(f"id{i}", "post", "https://instagram.com/p/X", "", "instagram", text, likes, replies,
                BASE + timedelta(days=i), False, False)
        for i, (text, likes, replies) in enumerate(TEXTS)
    ]


ANSWER = {
    "summary": "People love the style but want buying info.",
    "sentiment": "mixed",
    "positiveIds": ["c3", "c7", "c10"],
    "negativeIds": ["c2", "c6"],
    "audienceQuestions": [
        {"question": "Where to buy", "contentIdea": "Shopping links video", "commentIds": ["c1", "c5", "c99"],
         "exampleIds": ["c1"], "phrases": [{"commentId": "c1", "phrase": "Where can I buy this jacket"}]},
        {"question": "Invented", "contentIdea": "x", "commentIds": ["c404"], "exampleIds": [], "phrases": []},
    ],
    "productRequests": [{"theme": "Part 2", "description": "Winter collection follow-up", "commentIds": ["c4"]}],
    "purchaseIntentIds": ["c1", "c5", "zzz"],
    "topComplaints": [
        {"theme": "Sound", "description": "Bad audio", "commentIds": ["c2", "c3"], "exampleIds": ["c3", "c2"]},
    ],
    "topPraise": [{"theme": "Editing", "description": "Clean edits", "commentIds": ["c3", "c7"]}],
    "replyDrafts": [
        {"commentId": "c1", "reply": "Link is in the description!"},
        {"commentId": "c3", "reply": "Not a target"},
        {"commentId": "[c5]", "reply": "Yes, black is coming soon."},
    ],
}


class FakeLlm:
    def __init__(self, answers):
        self.answers = list(answers)
        self.prompts = []
        self.timeouts = []

    def generate_json(self, prompt, *, timeout, deadline):
        self.prompts.append(prompt)
        self.timeouts.append(timeout)
        return self.answers.pop(0)


def test_report_uses_only_real_comments():
    llm = FakeLlm([json.dumps(ANSWER)])
    report = analyze_post(make_comments(), llm, reply_drafts=3)
    assert report["commentCount"] == 11 and report["spamCount"] == 1 and report["commentsAnalysed"] == 10
    assert "giveaways" not in llm.prompts[0]

    questions = report["audienceQuestions"]
    assert [q["question"] for q in questions] == ["Where to buy"]  # invented theme dropped
    assert questions[0]["mentions"] == 2  # c99 does not exist
    assert questions[0]["examples"][0] == {"commentId": "id0", "likes": 50, "quote": TEXTS[0][0]}

    # A comment the model called positive is not used as a complaint example.
    assert [e["commentId"] for e in report["topComplaints"][0]["examples"]] == ["id1"]
    assert report["purchaseIntent"]["mentions"] == 2
    assert report["sentimentBreakdown"] == {"positive": 0.3, "neutral": 0.5, "negative": 0.2}
    assert [c["commentId"] for c in report["mostLikedComments"]] == ["id0", "id1", "id2", "id3", "id4"]
    assert [(d["commentId"], d["draftReply"]) for d in report["replyDrafts"]] == [
        ("id0", "Link is in the description!"), ("id4", "Yes, black is coming soon.")]
    assert report["productRequests"][0]["request"] == "Part 2"

    markdown = to_markdown(report)
    assert markdown.startswith("# Instagram post\n\nhttps://instagram.com/p/X")
    assert "(2 comments). Content idea" in markdown and "(1 comment)" in markdown
    assert "Shopping links video" in markdown


def test_retries_once_on_bad_json_then_fails():
    llm = FakeLlm(["nope", "still nope"])
    with pytest.raises(AiUnavailableError):
        analyze_post(make_comments(), llm)
    assert len(llm.prompts) == 2


def test_empty_answer_is_not_a_report():
    llm = FakeLlm(['{"summary": " ", "sentiment": "neutral"}'] * 2)
    with pytest.raises(AiUnavailableError, match="empty"):
        analyze_post(make_comments(), llm)


def test_thin_post_is_not_analysed():
    llm = FakeLlm([])
    with pytest.raises(AnalysisError, match="usable comments") as caught:
        analyze_post(make_comments()[:5], llm)
    assert not isinstance(caught.value, AiUnavailableError)  # skipped, no stats-only report
    assert llm.prompts == []


def test_llm_failure_becomes_analysis_error():
    class Broken:
        def generate_json(self, prompt, *, timeout, deadline):
            raise RuntimeError("down")

    with pytest.raises(AiUnavailableError, match="down"):
        analyze_post(make_comments(), Broken())


def test_prompt_lists_reply_targets_and_language():
    prompt = build_prompt({"platform": "youtube", "title": "T"}, {"commentCount": 1}, ["[c1] 3 likes: hi?"],
                          ["c1"], "German", "")
    assert "YouTube" in prompt and "German" in prompt and "look like questions: c1" in prompt and "Pick up to 3" in prompt


def test_reply_drafts_capped_at_requested_count():
    answer = {**ANSWER, "replyDrafts": [
        {"commentId": "c1", "reply": "a"}, {"commentId": "c5", "reply": "b"}, {"commentId": "c8", "reply": "c"}]}
    llm = FakeLlm([json.dumps(answer)])
    report = analyze_post(make_comments(), llm, reply_drafts=1)
    assert [d["draftReply"] for d in report["replyDrafts"]] == ["a"]
    assert "c1, c5, c8" in llm.prompts[0]  # three candidates for one draft


def test_small_posts_get_a_shorter_timeout():
    small, large = FakeLlm([json.dumps(ANSWER)]), FakeLlm([json.dumps(ANSWER)])
    analyze_post(make_comments(), small)
    analyze_post([replace(make_comments()[0], comment_id=str(i), text=f"Nice one {i}") for i in range(101)], large)
    assert small.timeouts == [40] and large.timeouts == [90]


def test_stats_report_is_labelled_and_claims_nothing_from_ai():
    full = analyze_post(make_comments(), FakeLlm([json.dumps(ANSWER)]))
    report = stats_report(make_comments())
    assert list(report) == list(full)  # same fields, so exports keep their columns
    assert (full["reportType"], report["reportType"]) == ("full", "stats-only")
    assert report["summary"] == "Stats only, AI analysis unavailable, not charged"
    assert report["commentCount"] == 11 and report["spamCount"] == 1 and report["commentsAnalysed"] == 0
    assert report["sentiment"] is None and report["topComplaints"] is None and report["replyDrafts"] is None
    assert report["mostLikedComments"] == full["mostLikedComments"]

    markdown = to_markdown(report)
    assert "Stats only, AI analysis unavailable, not charged" in markdown and "## Most-liked comments" in markdown
    assert "sentiment" not in markdown
