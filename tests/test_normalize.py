"""Records shaped like the output of each supported comments scraper."""

from datetime import datetime, timezone

from src.normalize import clean_text, normalize, normalize_all, parse_count, parse_date, post_key_of

NOW = datetime(2026, 12, 18, tzinfo=timezone.utc)

INSTAGRAM = {
    "postUrl": "https://www.instagram.com/p/ABC123/", "id": "179", "text": "Where did you buy that jacket? @friend",
    "ownerUsername": "someone", "timestamp": "2026-12-01T10:00:00.000Z", "likesCount": 42, "repliesCount": 0,
}
YOUTUBE = {
    "cid": "Ugx1", "comment": "Great video, please do one on budgeting", "author": "@person", "voteCount": 7,
    "replyCount": 2, "publishedTimeText": "3 days ago", "videoId": "dQw4w9WgXcQ", "title": "My video",
    "type": "comment", "hasCreatorHeart": True, "authorIsChannelOwner": False,
}
FACEBOOK = {
    "facebookUrl": "https://www.facebook.com/page/posts/123", "commentId": "fb1", "text": "Too expensive",
    "name": "Some Person", "date": "2026-12-10T12:00:00.000Z", "likesCount": "1.2K", "commentsCount": 3,
    "postTitle": "New product launch", "threadingDepth": 0,
}
TIKTOK = {
    "cid": "72345", "text": "need part 2", "diggCount": 15, "replyCommentTotal": 0, "uniqueId": "handle",
    "createTimeISO": "2026-12-15T08:00:00.000Z", "videoWebUrl": "https://www.tiktok.com/@creator/video/7332",
    "submittedVideoUrl": "https://vm.tiktok.com/abc/", "repliesToId": None, "likedByAuthor": True,
}


def test_instagram():
    c = normalize(INSTAGRAM, 0, now=NOW)
    assert (c.platform, c.comment_id, c.likes, c.replies) == ("instagram", "179", 42, 0)
    assert c.text == "Where did you buy that jacket? @user"
    assert c.post_key == "https://instagram.com/p/abc123"
    assert c.post_title == ""


def test_youtube_relative_date_and_title():
    c = normalize(YOUTUBE, 0, now=NOW)
    assert (c.platform, c.likes, c.replies, c.post_title) == ("youtube", 7, 2, "My video")
    assert c.date.date().isoformat() == "2026-12-15"
    assert c.post_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert c.creator_signal


def test_youtube_channel_owner_comment_is_dropped():
    assert normalize({**YOUTUBE, "authorIsChannelOwner": True}, 0) is None


def test_facebook_string_likes():
    c = normalize(FACEBOOK, 0, now=NOW)
    assert (c.platform, c.comment_id, c.likes, c.replies, c.post_title) == (
        "facebook", "fb1", 1200, 3, "New product launch")


def test_tiktok_uses_canonical_video_link():
    c = normalize(TIKTOK, 0, now=NOW)
    assert c.platform == "tiktok" and c.likes == 15 and c.creator_signal
    assert c.post_key == "https://tiktok.com/@creator/video/7332"


def test_error_rows_and_empty_text_are_skipped():
    assert normalize({"error": "not found", "postUrl": "x"}, 0) is None
    assert normalize({**INSTAGRAM, "text": "  "}, 0) is None


def test_no_personal_fields_leak():
    for record in (INSTAGRAM, YOUTUBE, FACEBOOK, TIKTOK):
        values = " ".join(str(v) for v in vars(normalize(record, 0, now=NOW)).values())
        for secret in ("someone", "@person", "Some Person", "handle", "@friend"):
            assert secret not in values


def test_replies_are_flagged():
    assert normalize({**INSTAGRAM, "parentCommentUrl": "https://instagram.com/p/x/c/1"}, 0).is_reply
    assert normalize({**YOUTUBE, "type": "reply"}, 0).is_reply
    assert normalize({**FACEBOOK, "threadingDepth": 1}, 0).is_reply


def test_group_by_post_and_drop_duplicates():
    other = {**INSTAGRAM, "postUrl": "https://instagram.com/p/OTHER", "id": "2"}
    same_post = {**INSTAGRAM, "postUrl": "https://www.instagram.com/p/ABC123/?igsh=xyz", "id": "3"}
    groups = normalize_all([INSTAGRAM, INSTAGRAM, other, same_post, "junk"], now=NOW)
    assert sorted(len(g) for g in groups.values()) == [1, 2]


def test_facebook_posts_with_the_id_in_the_query_stay_apart():
    page = "https://www.facebook.com/"
    links = ["permalink.php?story_fbid=1&id=2", "permalink.php?story_fbid=9&id=2", "photo/?fbid=5&set=a", "photo/?fbid=6"]
    groups = normalize_all([{**FACEBOOK, "facebookUrl": page + link} for link in links], now=NOW)
    assert len(groups) == 4
    assert post_key_of(page + "permalink.php?story_fbid=1&id=2") == post_key_of(
        "https://m.facebook.com/story.php?id=2&story_fbid=1&ref=share")


def test_field_mapping():
    record = {"msg": "hello there", "hearts": 4, "thread": "https://example.com/post/1"}
    c = normalize(record, 5, {"textField": "msg", "likesField": "hearts", "postField": "thread"})
    assert (c.text, c.likes, c.comment_id, c.platform) == ("hello there", 4, "c5", "other")


def test_parsers():
    assert [parse_count(v) for v in (None, 5, "12", "1,234", "1.2K", "3M", "n/a", True)] == [
        0, 5, 12, 1234, 1200, 3000000, 0, 0]
    assert parse_date("2 weeks ago", NOW).date().isoformat() == "2026-12-04"
    assert parse_date("1 year ago (edited)", NOW).year == 2025
    assert parse_date(1672531200).year == 2023
    assert parse_date("garbage") is None
    assert clean_text("a<br>b  @some.one!") == "a b @user!"
    assert clean_text("@john-smith hi, wow...@jane_d and @a·b") == "@user hi, wow...@user and @user"
    assert clean_text("mail me at jane.doe+x@mail.example.com!") == "mail me at [email]!"
    assert clean_text("meet @ 5pm") == "meet @ 5pm"
    assert post_key_of("https://youtu.be/x?v=abcdefg") == "youtube:abcdefg"


def test_long_facebook_title_is_cut_at_a_word():
    from src.normalize import short_title

    title = "word " * 40
    assert short_title(title).endswith("word…") and len(short_title(title)) <= 101
    assert short_title("Short one") == "Short one"
