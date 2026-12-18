import urllib.error
from decimal import Decimal
from email.message import Message

import pytest

from src.sources import InputError, clean_link, cost_cap, expand_short_link, group_links, scraper_input


class FakeOpener:
    """Answers each URL with a redirect to the next one in the map, or a 200."""

    def __init__(self, redirects):
        self.redirects = redirects
        self.opened = []

    def open(self, request, timeout=None):
        url = request.full_url
        self.opened.append(url)
        if url in self.redirects:
            headers = Message()
            headers["Location"] = self.redirects[url]
            raise urllib.error.HTTPError(url, 301, "moved", headers, None)
        return object()


@pytest.mark.parametrize("raw,expected", [
    ("https://youtu.be/dQw4w9WgXcQ?si=abc", ("youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")),
    ("youtube.com/shorts/abc123XYZ", ("youtube", "https://www.youtube.com/watch?v=abc123XYZ")),
    ("https://m.youtube.com/watch?v=abc&t=10", ("youtube", "https://www.youtube.com/watch?v=abc")),
    ("https://www.instagram.com/reel/DDIJAfeyemG/?igsh=xyz", ("instagram", "https://www.instagram.com/reel/DDIJAfeyemG/")),
    ("https://www.instagram.com/someone/p/DN8-GjPkgjS", ("instagram", "https://www.instagram.com/someone/p/DN8-GjPkgjS")),
    ("https://www.tiktok.com/@a/video/7332342275151760642?lang=en",
     ("tiktok", "https://www.tiktok.com/@a/video/7332342275151760642")),
    ("https://www.facebook.com/permalink.php?story_fbid=1&id=2",
     ("facebook", "https://www.facebook.com/permalink.php?story_fbid=1&id=2")),
])
def test_clean_link(raw, expected):
    assert clean_link(raw, FakeOpener({})) == expected


@pytest.mark.parametrize("raw", [
    "https://example.com/post", "https://www.instagram.com/someprofile/", "https://www.youtube.com/@channel",
    "https://www.tiktok.com/@creator",
])
def test_bad_links(raw):
    with pytest.raises(InputError):
        clean_link(raw, FakeOpener({}))


def test_tiktok_short_link_is_expanded():
    opener = FakeOpener({"https://vm.tiktok.com/ZMabc/": "https://www.tiktok.com/@a/video/123?_r=1"})
    assert clean_link("https://vm.tiktok.com/ZMabc/", opener) == ("tiktok", "https://www.tiktok.com/@a/video/123")


def test_facebook_short_link_through_two_hops():
    opener = FakeOpener({
        "https://fb.watch/abc/": "https://www.facebook.com/share/v/xyz/",
        "https://www.facebook.com/share/v/xyz/": "https://www.facebook.com/page/videos/987/",
    })
    assert expand_short_link("https://fb.watch/abc/", opener) == "https://www.facebook.com/page/videos/987/"


def test_facebook_share_to_login_keeps_the_share_link():
    opener = FakeOpener({"https://www.facebook.com/share/p/abc/": "https://www.facebook.com/login/?next=x"})
    assert clean_link("https://www.facebook.com/share/p/abc/", opener)[1] == "https://www.facebook.com/share/p/abc/"


def test_short_link_that_does_not_redirect_fails():
    with pytest.raises(InputError, match="short link"):
        expand_short_link("https://vm.tiktok.com/dead/", FakeOpener({}))


def test_group_links_sorts_by_platform_and_reports_problems():
    links = ["https://youtu.be/aaa", "https://www.youtube.com/watch?v=aaa", "https://x.com/post", "",
             "https://www.tiktok.com/@a/video/1"]
    by_platform, problems = group_links(links, FakeOpener({}))
    assert by_platform == {"youtube": ["https://www.youtube.com/watch?v=aaa"],
                           "tiktok": ["https://www.tiktok.com/@a/video/1"]}
    assert len(problems) == 1 and "x.com" in problems[0]


def test_scraper_inputs():
    assert scraper_input("instagram", ["u"], 100) == {"directUrls": ["u"], "resultsLimit": 100, "includeNestedComments": False}
    assert scraper_input("youtube", ["u"], 100)["startUrls"] == [{"url": "u"}]
    assert scraper_input("facebook", ["u"], 50)["resultsLimit"] == 50
    assert scraper_input("tiktok", ["u"], 100) == {"postURLs": ["u"], "commentsPerPost": 100, "maxRepliesPerComment": 0}


def test_cost_caps():
    assert cost_cap("instagram", 2, 100) == Decimal("0.53")
    assert cost_cap("facebook", 1, 100) == Decimal("0.261")
    assert cost_cap("tiktok", 1, 100) == Decimal("0.135")
