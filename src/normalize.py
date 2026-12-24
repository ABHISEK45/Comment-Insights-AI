"""Turn comment records from different scrapers into one common shape.

Commenter names, handles, profile links and avatars are never read: only the comment
itself, its counts and the post it belongs to."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

TEXT_FIELDS = ["text", "comment", "commentText", "content", "body", "message", "textOriginal"]
ID_FIELDS = ["cid", "commentId", "id", "comment_id"]
LIKE_FIELDS = ["likesCount", "voteCount", "diggCount", "likeCount", "likes", "reactionsCount"]
REPLY_COUNT_FIELDS = ["repliesCount", "replyCount", "replyCommentTotal", "commentsCount", "replies_count"]
DATE_FIELDS = ["timestamp", "createTimeISO", "date", "publishedAt", "createdAt", "createTime", "publishedTimeText"]
POST_FIELDS = ["postUrl", "facebookUrl", "videoWebUrl", "pageUrl", "submittedVideoUrl", "inputUrl", "url", "videoId"]
POST_TITLE_FIELDS = ["title", "postTitle", "postDescription", "videoTitle"]
PARENT_FIELDS = ["parentCommentUrl", "replyToCid", "replyToCommentId", "repliesToId", "parentId"]
CREATOR_FIELDS = ["hasCreatorHeart", "likedByAuthor", "pinnedByAuthor"]

PLATFORMS = ("instagram", "youtube", "facebook", "tiktok")


@dataclass
class Comment:
    comment_id: str
    post_key: str
    post_url: str
    post_title: str
    platform: str
    text: str
    likes: int
    replies: int
    date: datetime | None
    is_reply: bool
    creator_signal: bool  # hearted, pinned or liked by the creator


_TAG = re.compile(r"<br\s*/?>|</?p>|</?b>|</?i>", re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+-]{0,64}\w@[\w-]+(?:\.[\w-]+)+")
_HANDLE = re.compile(r"@[\w.·-]{2,}")  # YouTube handles may contain - and ·


def clean_text(value: Any) -> str:
    """Tidy whitespace and HTML, and replace emails and @handles so no personal data reaches a report."""
    if not value or not isinstance(value, (str, int, float)):
        return ""
    text = _TAG.sub(" ", str(value))
    text = _EMAIL.sub("[email]", text)
    text = _HANDLE.sub("@user", text)
    return " ".join(text.split())


MAX_TITLE_CHARS = 100


def short_title(title: str) -> str:
    """Facebook gives the whole post text as its title; keep the start, cut at a word."""
    if len(title) <= MAX_TITLE_CHARS:
        return title
    cut = title[:MAX_TITLE_CHARS].rsplit(" ", 1)[0]
    return cut.rstrip(" ,.;:") + "…"


def _first(record: dict, fields: Iterable[str]) -> Any:
    for field in fields:
        value = record.get(field)
        if value not in (None, "", [], {}):
            return value
    return None


def parse_count(value: Any) -> int:
    """Likes and replies come as numbers, "12", "1,234" or "1.2K"."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    match = re.match(r"^\s*([\d.,]+)\s*([kKmM]?)\s*$", str(value))
    if not match:
        return 0
    number, suffix = match.groups()
    try:
        if suffix:
            amount = float(number.replace(",", "."))
            return int(amount * (1000 if suffix in "kK" else 1_000_000))
        return int(number.replace(",", "").replace(".", ""))
    except ValueError:
        return 0


_RELATIVE = re.compile(r"(\d+)\s*(second|minute|hour|day|week|month|year)s?\s+ago", re.IGNORECASE)
_UNIT_DAYS = {"second": 1 / 86400, "minute": 1 / 1440, "hour": 1 / 24, "day": 1, "week": 7, "month": 30, "year": 365}


def parse_date(value: Any, now: datetime | None = None) -> datetime | None:
    """ISO strings, Unix timestamps, and YouTube's "3 days ago" (relative to now)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)):
            seconds = value / 1000 if value > 10_000_000_000 else value
            return datetime.fromtimestamp(seconds, tz=timezone.utc)
        text = str(value).strip()
        relative = _RELATIVE.search(text)
        if relative:
            now = now or datetime.now(timezone.utc)
            return now - timedelta(days=int(relative.group(1)) * _UNIT_DAYS[relative.group(2).lower()])
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def platform_of_url(url: str) -> str | None:
    host = (re.match(r"^(?:https?://)?([^/?#]+)", url or "") or [None, ""])[1].lower()
    if host.endswith(("instagram.com", "instagr.am")):
        return "instagram"
    if host.endswith(("youtube.com", "youtu.be")):
        return "youtube"
    if host.endswith(("facebook.com", "fb.watch", "fb.com")):
        return "facebook"
    if host.endswith("tiktok.com"):
        return "tiktok"
    return None


def detect_platform(record: dict) -> str:
    """Recognise the scraper by its field names, then by the post link."""
    if "diggCount" in record or "videoWebUrl" in record or "createTimeISO" in record:
        return "tiktok"
    if "voteCount" in record or ("comment" in record and ("cid" in record or "videoId" in record)):
        return "youtube"
    if "facebookUrl" in record:
        return "facebook"
    if "postUrl" in record and "ownerUsername" in record:
        return "instagram"
    for field in POST_FIELDS:
        value = record.get(field)
        if isinstance(value, str) and platform_of_url(value):
            return platform_of_url(value)
    return "other"


def _post_url(record: dict, platform: str) -> str:
    if platform == "youtube" and record.get("videoId"):
        return f"https://www.youtube.com/watch?v={record['videoId']}"
    value = _first(record, POST_FIELDS)
    return str(value) if value else ""


def post_key_of(url: str) -> str:
    """The same post can come with or without tracking parameters or a trailing slash."""
    if not url:
        return "all"
    url = url.strip()
    youtube = re.search(r"[?&]v=([\w-]{6,})", url)
    if youtube:
        return f"youtube:{youtube.group(1)}"
    # Many Facebook links carry the post ID only in the query (permalink.php, photo, groups).
    facebook = re.search(r"[?&](?:story_fbid|fbid|multi_permalinks)=(\w+)", url)
    if facebook and platform_of_url(url) == "facebook":
        return f"facebook:{facebook.group(1)}"
    return url.split("?")[0].split("#")[0].rstrip("/").lower().replace("://www.", "://").replace("://m.", "://")


def normalize(record: dict, index: int, mapping: dict | None = None, now: datetime | None = None) -> Comment | None:
    """Convert one raw record. Returns None for error rows, empty comments and the creator's own comments."""
    mapping = mapping or {}
    if record.get("error") or record.get("errorDescription"):
        return None
    if record.get("authorIsChannelOwner"):
        return None

    def pick(key: str, defaults: list[str]) -> Any:
        if mapping.get(key):
            return record.get(mapping[key])
        return _first(record, defaults)

    text = clean_text(pick("textField", TEXT_FIELDS))
    if not text:
        return None
    platform = detect_platform(record)
    post_url = str(record.get(mapping["postField"])) if mapping.get("postField") else _post_url(record, platform)
    if platform == "other" and post_url:
        platform = platform_of_url(post_url) or "other"
    title = clean_text(_first(record, POST_TITLE_FIELDS)) if platform in ("youtube", "facebook") else ""

    comment_id = _first(record, ID_FIELDS)
    is_reply = bool(_first(record, PARENT_FIELDS)) or record.get("type") == "reply" or (
        int(record.get("threadingDepth") or 0) > 0
    )
    return Comment(
        comment_id=str(comment_id) if comment_id else f"c{index}",
        post_key=post_key_of(post_url),
        post_url=post_url,
        post_title=short_title(title),
        platform=platform,
        text=text,
        likes=parse_count(pick("likesField", LIKE_FIELDS)),
        replies=parse_count(_first(record, REPLY_COUNT_FIELDS)),
        date=parse_date(pick("dateField", DATE_FIELDS), now),
        is_reply=is_reply,
        creator_signal=any(bool(record.get(f)) for f in CREATOR_FIELDS),
    )


def normalize_all(
    records: Iterable[dict], mapping: dict | None = None, now: datetime | None = None
) -> dict[str, list[Comment]]:
    """Normalise records and group them by post. Duplicate comment IDs are dropped."""
    groups: dict[str, list[Comment]] = {}
    seen: set[tuple[str, str]] = set()
    now = now or datetime.now(timezone.utc)
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            continue
        comment = normalize(record, index, mapping, now)
        if comment is None:
            continue
        key = (comment.post_key, comment.comment_id)
        if key in seen:
            continue
        seen.add(key)
        groups.setdefault(comment.post_key, []).append(comment)
    return groups
