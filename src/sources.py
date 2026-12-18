"""Post links: which platform, short links, and the input and cost cap for each scraper."""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from decimal import Decimal

from src.normalize import platform_of_url


class InputError(Exception):
    """The input cannot be used; the message is shown to the user."""


@dataclass(frozen=True)
class Scraper:
    actor_id: str
    price_per_comment: Decimal  # free-tier price, the highest a user can pay
    start_fee: Decimal


SCRAPERS = {
    "instagram": Scraper("apify/instagram-comment-scraper", Decimal("0.0026"), Decimal("0")),
    "youtube": Scraper("streamers/youtube-comments-scraper", Decimal("0.002"), Decimal("0")),
    "facebook": Scraper("apify/facebook-comments-scraper", Decimal("0.0025"), Decimal("0.001")),
    "tiktok": Scraper("clockworks/tiktok-comments-scraper", Decimal("0.00125"), Decimal("0")),
}
COST_MARGIN = Decimal("0.01")

SHORT_HOSTS = ("vm.tiktok.com", "vt.tiktok.com", "fb.watch", "instagr.am", "www.instagr.am")
MAX_REDIRECTS = 5


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _is_short(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    host = parts.netloc.lower()
    return (
        host in SHORT_HOSTS
        or (host.endswith("tiktok.com") and parts.path.startswith("/t/"))
        or (host.endswith("facebook.com") and parts.path.startswith("/share/"))
    )


def expand_short_link(url: str, opener=None) -> str:
    """Follow the redirects of a share link (vm.tiktok.com, fb.watch...) without loading the page."""
    opener = opener or urllib.request.build_opener(_NoRedirect)
    current = url
    for _ in range(MAX_REDIRECTS):
        if not _is_short(current):
            return current
        request = urllib.request.Request(current, headers={"User-Agent": "Mozilla/5.0"})
        try:
            opener.open(request, timeout=20)
            break  # a 200 means the short link did not redirect
        except urllib.error.HTTPError as error:
            location = error.headers.get("Location")
            if error.code not in (301, 302, 303, 307, 308) or not location:
                break
            current = urllib.parse.urljoin(current, location)
        except OSError:
            break
    else:
        return current
    if current != url and not _is_short(current):
        return current
    raise InputError(f"Could not open the short link {url}. Open it in a browser and paste the full link instead.")


def _strip_query(url: str) -> str:
    return url.split("?")[0].split("#")[0]


def clean_link(raw: str, opener=None) -> tuple[str, str]:
    """Return (platform, link the scraper understands), or raise InputError with a clear message."""
    url = (raw or "").strip()
    if not url:
        raise InputError("Empty link")
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = "https://" + url
    platform = platform_of_url(url)
    if not platform:
        raise InputError(f"Not an Instagram, YouTube, Facebook or TikTok link: {raw}")

    if _is_short(url):
        url = expand_short_link(url, opener)
        if platform == "facebook" and "/login" in url:
            url = raw.strip()  # Facebook wants a login to show where it goes; the scraper can still try

    if platform == "youtube":
        parts = urllib.parse.urlsplit(url)
        video = urllib.parse.parse_qs(parts.query).get("v", [None])[0]
        if parts.netloc.lower().endswith("youtu.be"):
            video = parts.path.strip("/").split("/")[0]
        match = re.match(r"^/(?:shorts|live|embed)/([\w-]+)", parts.path)
        if match:
            video = match.group(1)
        if not video:
            raise InputError(f"Not a YouTube video link: {raw}")
        return platform, f"https://www.youtube.com/watch?v={video}"
    if platform == "instagram":
        url = _strip_query(url)
        if not re.search(r"instagram\.com/(?:[^/]+/)?(?:p|reel|reels|tv)/[\w-]+", url):
            raise InputError(f"Not an Instagram post or reel link: {raw}")
        return platform, url
    if platform == "tiktok":
        url = _strip_query(url)
        if not re.search(r"/(?:video|photo)/\d+", url):
            raise InputError(f"Not a TikTok video link: {raw}")
        return platform, url
    return platform, url  # Facebook keeps its query: many post links carry the post ID there


def scraper_input(platform: str, urls: list[str], per_post: int) -> dict:
    if platform == "instagram":
        return {"directUrls": urls, "resultsLimit": per_post, "includeNestedComments": False}
    if platform == "youtube":
        return {"startUrls": [{"url": u} for u in urls], "maxComments": per_post, "sortCommentsBy": "TOP_COMMENTS"}
    if platform == "facebook":
        return {"startUrls": [{"url": u} for u in urls], "resultsLimit": per_post,
                "includeNestedComments": False, "viewOption": "RANKED_UNFILTERED"}
    if platform == "tiktok":
        return {"postURLs": urls, "commentsPerPost": per_post, "maxRepliesPerComment": 0}
    raise ValueError(platform)


def cost_cap(platform: str, posts: int, per_post: int) -> Decimal:
    """The most the scraper may charge: the comments asked for, its start fee and a cent of slack."""
    scraper = SCRAPERS[platform]
    return scraper.price_per_comment * per_post * posts + scraper.start_fee + COST_MARGIN


def group_links(links: list[str], opener=None) -> tuple[dict[str, list[str]], list[str]]:
    """Sort links by platform. Bad links are reported, not fatal, unless none is left."""
    by_platform: dict[str, list[str]] = {}
    problems: list[str] = []
    for raw in links:
        if not (raw or "").strip():
            continue
        try:
            platform, url = clean_link(raw, opener)
        except InputError as error:
            problems.append(str(error))
            continue
        if url not in by_platform.setdefault(platform, []):
            by_platform[platform].append(url)
    return by_platform, problems
