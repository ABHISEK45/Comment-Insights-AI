from datetime import datetime, timedelta, timezone

from src.normalize import Comment
from src.stats import compute_stats, find_spam, is_question, most_liked, pick_reply_targets, sample_comments

BASE = datetime(2026, 12, 1, tzinfo=timezone.utc)


def make(i, text="nice", likes=0, replies=0, is_reply=False, days=0):
    return Comment(f"c{i}", "post", "https://x", "", "instagram", text, likes, replies,
                   BASE + timedelta(days=days), is_reply, False)


def test_spam_signals():
    comments = [
        make(1, "Check my profile for free stuff"),
        make(2, "visit www.example.com now"),
        make(3, "Call +1 555 123 4567 today"),
        make(4, "Contact her on telegram, best investment manager"),
        make(5, "I love this so much, amazing"),
        make(6, "I love this so much, amazing!"),
        make(7, "i love this so much amazing"),
        make(8, "love it"), make(9, "love it"), make(10, "love it"),
        make(11, "Where can I buy this?"),
        make(12, "the crypto part of the video was useful"),
    ]
    assert find_spam(comments) == {"c1", "c2", "c3", "c4", "c5", "c6", "c7"}


def test_buyer_questions_are_not_spam():
    comments = [
        make(1, "Can you DM me the price?"), make(2, "Is the link in bio?"), make(3, "please whatsapp me the price"),
        make(4, "Where can I buy this?"), make(5, "where can i buy this"), make(6, "Where can I buy this??"),
        make(7, "DM me to earn daily"), make(8, "Free stuff, link in my bio"), make(9, "WhatsApp me for signals"),
    ]
    assert find_spam(comments) == {"c7", "c8", "c9"}


def test_questions():
    assert is_question("price?")
    assert is_question("How do you edit your videos")
    assert is_question("¿Dónde lo compraste")
    assert not is_question("showcase was great")


def test_stats():
    comments = [
        make(1, "How much is it?", likes=5), make(2, "Love it", likes=3, replies=1),
        make(3, "spam www.x.com", likes=9), make(4, "Is it waterproof?", replies=2),
        make(5, "where?", is_reply=True, days=3),
    ]
    stats = compute_stats(comments, {"c3"})
    assert stats["commentCount"] == 5 and stats["spamCount"] == 1 and stats["spamShare"] == 0.2
    assert stats["questionShare"] == 0.75
    assert stats["unansweredQuestions"] == 1
    assert stats["commentsWithReplies"] == 0.5
    assert stats["totalLikes"] == 17
    assert (stats["oldestCommentDate"], stats["newestCommentDate"]) == ("2026-12-01", "2026-12-04")


def test_empty_stats():
    assert compute_stats([], set())["spamShare"] == 0.0


def test_most_liked_skips_spam_and_zero_likes():
    comments = [make(1, likes=9), make(2, likes=0), make(3, likes=20), make(4, likes=5)]
    assert [c.comment_id for c in most_liked(comments, {"c3"})] == ["c1", "c4"]


def test_sampling_keeps_top_liked_then_newest():
    comments = [make(i, likes=1000 - i if i < 60 else 0, days=i) for i in range(400)]
    sample = sample_comments(comments, set(), limit=100)
    ids = {c.comment_id for c in sample}
    assert len(sample) == 100
    assert all(f"c{i}" in ids for i in range(50))  # 50 most liked
    assert all(f"c{i}" in ids for i in range(350, 400))  # then newest


def test_sampling_under_limit_keeps_all_but_spam():
    comments = [make(i) for i in range(10)]
    assert len(sample_comments(comments, {"c0"})) == 9


def test_reply_targets_are_most_liked_unanswered_questions():
    comments = [
        make(1, "How?", likes=3), make(2, "Why?", likes=10, replies=1), make(3, "What size?", likes=8),
        make(4, "Nice"), make(5, "Price?", likes=50, is_reply=True),
    ]
    assert [c.comment_id for c in pick_reply_targets(comments, 2)] == ["c3", "c1"]
    assert pick_reply_targets(comments, 0) == []
