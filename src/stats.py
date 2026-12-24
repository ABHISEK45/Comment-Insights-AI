"""Numbers computed in code (never by the LLM): spam, questions, likes, sampling."""

from __future__ import annotations

import re
from collections import Counter

from src.normalize import Comment

MAX_ANALYSED = 300  # all comments up to this go to the model; above it we sample
TOP_LIKED_ALWAYS = 50
MOST_LIKED_SHOWN = 5
MIN_DUPLICATES = 3
MIN_DUPLICATE_CHARS = 15

_LINK = re.compile(r"https?://|www\.|\b[\w-]+\.(?:com|net|org|io|ly|me|xyz|link|shop|store)/", re.IGNORECASE)
_PHONE = re.compile(r"\+?\d[\d\s().-]{8,}\d")
_SPAM_PHRASES = re.compile(
    r"check (?:out )?my (?:profile|bio|page|channel|account)|link in my bio|"
    r"\bdm me (?:to (?:earn|learn|join|start)|for (?:promo|collab|shout ?out))|"
    r"message me on (?:whats ?app|telegram)|follow (?:me|back)|\bf4f\b|\bsub4sub\b|\bl4l\b|subscribe to my|visit my (?:page|channel)|"
    r"(?:whats ?app|telegram)\s*(?:me\b(?! (?:the|your|price|link|details)\b)|[:+@])|contact (?:him|her|them|me) (?:on|via)|binary option|"
    r"investment (?:manager|platform|expert)|earn \$|make money (?:online|from home)|onlyfans|promote it on",
    re.IGNORECASE,
)
_QUESTION_START = re.compile(
    r"^(?:how|what|where|when|why|which|who|whose|can|could|do|does|did|is|are|will|would|should|"
    r"any(?:one|body)?|pls|please tell|tell me)\b",
    re.IGNORECASE,
)


def _dup_key(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", "", text.lower()).split())


def find_spam(comments: list[Comment]) -> set[str]:
    """IDs of comments that look like spam or bots: links, self-promotion, scam phrases,
    phone numbers, or the same longer text posted three or more times. A repeated question is
    not spam: it is what many people want to know."""
    counts = Counter(_dup_key(c.text) for c in comments if len(_dup_key(c.text)) >= MIN_DUPLICATE_CHARS)
    spam = set()
    for c in comments:
        key = _dup_key(c.text)
        if (
            _LINK.search(c.text)
            or _PHONE.search(c.text)
            or _SPAM_PHRASES.search(c.text)
            or (len(key) >= MIN_DUPLICATE_CHARS and counts[key] >= MIN_DUPLICATES and not is_question(c.text))
        ):
            spam.add(c.comment_id)
    return spam


def is_question(text: str) -> bool:
    return "?" in text or "¿" in text or "？" in text or bool(_QUESTION_START.match(text))


def _recency(comment: Comment) -> float:
    return comment.date.timestamp() if comment.date else float("-inf")


def compute_stats(comments: list[Comment], spam: set[str]) -> dict:
    real = [c for c in comments if c.comment_id not in spam]
    questions = [c for c in real if is_question(c.text)]
    unanswered = [c for c in questions if not c.is_reply and c.replies == 0]
    top_level = [c for c in comments if not c.is_reply]
    dated = [c.date for c in comments if c.date]
    return {
        "commentCount": len(comments),
        "spamCount": len(comments) - len(real),
        "spamShare": round((len(comments) - len(real)) / len(comments), 3) if comments else 0.0,
        "questionShare": round(len(questions) / len(real), 3) if real else 0.0,
        "unansweredQuestions": len(unanswered),
        "commentsWithReplies": round(sum(c.replies > 0 for c in top_level) / len(top_level), 3) if top_level else 0.0,
        "totalLikes": sum(c.likes for c in comments),
        "creatorEngaged": sum(c.creator_signal for c in comments),
        "oldestCommentDate": min(dated).date().isoformat() if dated else None,
        "newestCommentDate": max(dated).date().isoformat() if dated else None,
    }


def most_liked(comments: list[Comment], spam: set[str], count: int = MOST_LIKED_SHOWN) -> list[Comment]:
    liked = [c for c in comments if c.likes > 0 and c.comment_id not in spam]
    return sorted(liked, key=lambda c: (c.likes, _recency(c)), reverse=True)[:count]


def sample_comments(comments: list[Comment], spam: set[str], limit: int = MAX_ANALYSED) -> list[Comment]:
    """Every non-spam comment if under the limit. Otherwise the most-liked always go in,
    then the newest. Returned most-liked first, so the model sees what matters most early."""
    real = [c for c in comments if c.comment_id not in spam]
    if len(real) > limit:
        top = sorted(real, key=lambda c: c.likes, reverse=True)[:TOP_LIKED_ALWAYS]
        chosen = {id(c) for c in top}
        rest = sorted((c for c in real if id(c) not in chosen), key=_recency, reverse=True)
        real = top + rest[: limit - len(top)]
    return sorted(real, key=lambda c: (c.likes, _recency(c)), reverse=True)


def pick_reply_targets(sample: list[Comment], count: int) -> list[Comment]:
    """The most-liked questions that nobody has replied to yet."""
    if count <= 0:
        return []
    candidates = [c for c in sample if not c.is_reply and c.replies == 0 and is_question(c.text)]
    return sorted(candidates, key=lambda c: (c.likes, _recency(c)), reverse=True)[:count]
