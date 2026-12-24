"""Apify Actor entry point."""

from __future__ import annotations

import asyncio
import re
from decimal import Decimal

from apify import Actor

from src.analyzer import (
    PLATFORM_NAMES,
    AiUnavailableError,
    AnalysisError,
    GeminiClient,
    LlmClient,
    analyze_post,
    stats_report,
    to_markdown,
)
from src.normalize import Comment, normalize_all
from src.sources import SCRAPERS, InputError, cost_cap, group_links, scraper_input

REPORT_EVENT = "post-report"
MAX_INPUT_RECORDS = 200_000
DEFAULT_COMMENTS_PER_POST = 100
MAX_COMMENTS_PER_POST = 1000
DEFAULT_MAX_POSTS = 20
FREE_PLAN_MAX_REPORTS = 3
THIN_POST = 20  # fewer comments than this: say so in the log and status


async def read_dataset(dataset_id: str, records: list[dict]) -> None:
    dataset = await Actor.open_dataset(id=dataset_id, force_cloud=Actor.is_at_home())
    async for item in dataset.iterate_items(limit=MAX_INPUT_RECORDS, clean=True):
        records.append(dict(item))


def minimum_charge(error: Exception) -> Decimal | None:
    """Some scrapers refuse a cost cap below their own minimum and say which: use that one."""
    match = re.search(r"allowed minimum of \$([\d.]+)", str(error))
    return Decimal(match.group(1)) if match else None


async def scrape_platform(platform: str, urls: list[str], per_post: int) -> list[dict]:
    scraper = SCRAPERS[platform]
    run_input = scraper_input(platform, urls, per_post)
    cap = cost_cap(platform, len(urls), per_post)
    try:
        try:
            run = await Actor.call(scraper.actor_id, run_input, max_total_charge_usd=cap)
        except Exception as error:  # noqa: BLE001
            minimum = minimum_charge(error)
            if minimum is None or minimum <= cap:
                raise
            # The scraper still stops at the comments asked for; the cap is only a safety limit.
            run = await Actor.call(scraper.actor_id, run_input, max_total_charge_usd=minimum)
    except Exception as error:  # noqa: BLE001 - shown to the user
        raise InputError(f"Could not fetch {PLATFORM_NAMES[platform]} comments: {error}") from error
    if run is None:
        raise InputError(f"Could not start the {PLATFORM_NAMES[platform]} comments scraper.")
    status = getattr(run.status, "value", run.status)
    records: list[dict] = []
    await read_dataset(run.default_dataset_id, records)
    if status != "SUCCEEDED" and not records:
        raise InputError(f"Fetching {PLATFORM_NAMES[platform]} comments ended with status {status}.")
    Actor.log.info(f"Fetched {len(records)} {PLATFORM_NAMES[platform]} comment(s) from {len(urls)} post(s)")
    return records


async def scrape_links(actor_input: dict, max_posts: int, notes: list[str]) -> list[dict]:
    links = list(actor_input.get("postUrls") or [])
    by_platform, problems = await asyncio.to_thread(group_links, links)
    for problem in problems:
        Actor.log.warning(problem)
    notes.extend(problems)
    # Only fetch as many posts as we will analyse, so nobody pays the scraper for posts we skip.
    kept: dict[str, list[str]] = {}
    budget = max_posts
    for platform, urls in by_platform.items():
        if budget <= 0:
            break
        kept[platform] = urls[:budget]
        budget -= len(kept[platform])
    if not kept:
        if problems:
            raise InputError(problems[0])
        return []
    per_post = max(20, min(int(actor_input.get("commentsPerPost") or DEFAULT_COMMENTS_PER_POST), MAX_COMMENTS_PER_POST))
    total = sum(len(u) for u in kept.values())
    await Actor.set_status_message(f"Fetching up to {per_post} comments for {total} post(s)")
    results = await asyncio.gather(
        *(scrape_platform(p, urls, per_post) for p, urls in kept.items()), return_exceptions=True
    )
    records: list[dict] = []
    errors: list[str] = []
    for result in results:
        if isinstance(result, BaseException):
            errors.append(str(result))
            Actor.log.warning(str(result))
        else:
            records.extend(result)
    notes.extend(errors)
    if not records and errors:
        raise InputError(" ".join(errors))
    return records


async def load_records(actor_input: dict, max_posts: int, notes: list[str]) -> tuple[list[dict], int]:
    """All records, and how many of them (at the start) came from post links."""
    dataset_id = (actor_input.get("datasetId") or "").strip()
    try:
        records = await scrape_links(actor_input, max_posts, notes)
    except InputError as error:
        if not dataset_id:
            raise
        records = []  # the dataset can still be analysed; the problem is in the notes
        notes.append(str(error))
    scraped = len(records)
    if dataset_id:
        await read_dataset(dataset_id, records)
    # Pasted comments (the demo prefill included) are used only when no other source was given.
    if not actor_input.get("postUrls") and not dataset_id:
        records.extend(actor_input.get("comments") or [])
    return records, scraped


def thin_post_note(comments: list[Comment]) -> str | None:
    if len(comments) >= THIN_POST:
        return None
    first = comments[0]
    name = PLATFORM_NAMES.get(first.platform, "The source")
    note = f"{name} returned {len(comments)} comments for {first.post_url or 'a post'}"
    if first.platform == "instagram" and len(comments) <= 15:
        note += "; free Apify plans are limited to 15 per post"
    return note


def make_llm(actor_input: dict) -> LlmClient:
    """Use the customer's own Gemini key if they gave one, otherwise ours."""
    own_key = (actor_input.get("geminiApiKey") or "").strip()
    if own_key:
        Actor.log.info("Using the Gemini API key from the input")
    return GeminiClient(api_key=own_key or None, log=Actor.log.warning)


def free_plan_limit(actor_input: dict, is_paying: bool) -> int | None:
    """Users on Apify's free plan bring no revenue, so without their own key they get a few reports per run."""
    if is_paying or (actor_input.get("geminiApiKey") or "").strip():
        return None
    return FREE_PLAN_MAX_REPORTS


async def run(llm: LlmClient | None = None) -> None:
    async with Actor:
        actor_input = await Actor.get_input() or {}
        max_posts = max(1, int(actor_input.get("maxPosts") or DEFAULT_MAX_POSTS))
        limit = free_plan_limit(actor_input, Actor.configuration.user_is_paying) if Actor.is_at_home() else None
        if limit is not None:
            max_posts = min(max_posts, limit)

        notes: list[str] = []
        # Don't let the user pay the scraper for posts their maximum charge leaves no report for.
        affordable = Actor.get_charging_manager().calculate_max_event_charge_count_within_limit(REPORT_EVENT)
        fetch_limit = max_posts if affordable is None else min(max_posts, max(1, affordable))
        links = [u for u in actor_input.get("postUrls") or [] if (u or "").strip()]
        if fetch_limit < min(max_posts, len(links)):
            note = f"The maximum charge for this run covers {fetch_limit} report(s), so only {fetch_limit} post(s) are fetched"
            Actor.log.warning(note)
            notes.append(note)
        try:
            records, scraped = await load_records(actor_input, fetch_limit, notes)
        except InputError as error:
            await Actor.fail(status_message=str(error))
            return
        if not records:
            await Actor.fail(status_message="No comments found. Add post links, pick a dataset or paste comments.")
            return

        groups = normalize_all(records, actor_input.get("fieldMapping") or {})
        if not groups:
            await Actor.fail(status_message="Could not find comment text in the input records.")
            return
        ordered = sorted(groups.values(), key=len, reverse=True)[:max_posts]
        requested = max(len(groups), len(links))
        if limit is not None and requested > limit:
            Actor.log.warning(
                f"Apify free plan: up to {limit} reports per run. Upgrade your Apify plan "
                "or add your own Gemini API key to analyse more posts in one run."
            )
        # Only posts we fetched ourselves get the "scraper returned few comments" note.
        from_links = set(normalize_all(records[:scraped]).keys()) if scraped else set()
        Actor.log.info(f"Loaded {len(records)} records in {len(groups)} post(s)")
        llm = llm or make_llm(actor_input)

        store = await Actor.open_key_value_store()
        markdown_parts: list[str] = []
        done = skipped = stats_only = 0
        for number, comments in enumerate(ordered, 1):
            note = thin_post_note(comments) if comments[0].post_key in from_links else None
            if note:
                Actor.log.warning(note)
                notes.append(note)
            await Actor.set_status_message(f"Analysing post {number}/{len(ordered)} ({len(comments)} comments)")
            try:
                report = await asyncio.to_thread(
                    analyze_post,
                    comments,
                    llm,
                    language=actor_input.get("reportLanguage") or "English",
                    reply_drafts=int(actor_input.get("replyDrafts", 3)),
                    brand_context=actor_input.get("brandContext") or "",
                )
            except AiUnavailableError as error:
                stats_only += 1
                Actor.log.warning(f"AI analysis unavailable for {comments[0].post_url or 'a post'}: {error}. "
                                  "Saving a free stats-only report (not charged)")
                report = stats_report(comments)
                await Actor.push_data(report)
                markdown_parts.append(to_markdown(report))
                continue
            except AnalysisError as error:
                skipped += 1
                Actor.log.warning(f"Skipped {comments[0].post_url or 'a post'}: {error} (not charged)")
                continue

            result = await Actor.push_data(report, charged_event_name=REPORT_EVENT)
            markdown_parts.append(to_markdown(report))
            done += 1
            if result is not None and result.event_charge_limit_reached:
                Actor.log.info("Maximum charge for this run reached, stopping.")
                break

        if markdown_parts:
            await store.set_value("REPORT", "\n---\n\n".join(markdown_parts), content_type="text/markdown")
        message = f"Done: {done} report(s), {skipped} skipped"
        if stats_only:
            message += f", {stats_only} stats only (AI analysis unavailable, not charged)"
        if limit is not None and requested > limit:
            message += f" (free plan limit: {limit} posts per run)"
        if skipped:
            message += ". Skipped posts were not charged"
        if notes:
            message += ". " + ". ".join(notes[:3])
        await Actor.set_status_message(message, is_terminal=True)
