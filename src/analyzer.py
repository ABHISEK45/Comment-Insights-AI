"""LLM analysis: build the prompt, validate the answer, and assemble the report."""

from __future__ import annotations

import json
import os
import time
from typing import Literal, Protocol

from pydantic import BaseModel, Field, ValidationError

from src.normalize import Comment
from src.stats import compute_stats, find_spam, most_liked, pick_reply_targets, sample_comments

MAX_CHARS_PER_COMMENT = 400
MAX_QUOTE_CHARS = 220
QUOTE_LEAD_CHARS = 60
MAX_EXAMPLES = 3
MIN_USABLE_COMMENTS = 10
# Limits are applied in code: length limits in the response schema make Gemini's
# constrained decoding too complex (400 "too many states") or very slow.
MAX_QUESTIONS = 8
MAX_THEMES = 6
# Time limits in seconds. A small run must finish well inside the 5 minutes of Apify's daily test.
AI_SECONDS_PER_POST = 150  # all models and retries together
SMALL_POST = 100  # comments
SMALL_POST_TIMEOUT = 40  # one request
LARGE_POST_TIMEOUT = 90
MIN_REQUEST_SECONDS = 10  # Gemini refuses shorter deadlines
STATS_ONLY_NOTE = "Stats only, AI analysis unavailable, not charged"


class ExamplePhrase(BaseModel):
    commentId: str
    phrase: str


class Theme(BaseModel):
    theme: str
    description: str
    commentIds: list[str] = Field(default_factory=list)
    exampleIds: list[str] = Field(default_factory=list)
    phrases: list[ExamplePhrase] = Field(default_factory=list)


class AudienceQuestion(BaseModel):
    question: str
    contentIdea: str
    commentIds: list[str] = Field(default_factory=list)
    exampleIds: list[str] = Field(default_factory=list)
    phrases: list[ExamplePhrase] = Field(default_factory=list)


class ReplyDraft(BaseModel):
    commentId: str
    reply: str


class LlmAnalysis(BaseModel):
    summary: str
    sentiment: Literal["positive", "mixed", "negative", "neutral"]
    positiveIds: list[str] = Field(default_factory=list)
    negativeIds: list[str] = Field(default_factory=list)
    audienceQuestions: list[AudienceQuestion] = Field(default_factory=list)
    productRequests: list[Theme] = Field(default_factory=list)
    purchaseIntentIds: list[str] = Field(default_factory=list)
    topComplaints: list[Theme] = Field(default_factory=list)
    topPraise: list[Theme] = Field(default_factory=list)
    replyDrafts: list[ReplyDraft] = Field(default_factory=list)


class LlmClient(Protocol):
    def generate_json(self, prompt: str, *, timeout: float, deadline: float) -> str: ...


RETRYABLE_CODES = (429, 500, 502, 503, 504)
# Free tier per day: the Flash models allow about 20 requests each, the Flash Lite models about 500.
# Flash Lite goes first: it answered in seconds, while 3.8 and 3.6 Flash were often busy or timed out.
DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_FALLBACK_MODELS = "gemini-3.1-flash-lite,gemini-3.8-flash,gemini-3.6-flash"
# Errors where the request is fine but this model can't serve it; the next model may.
MODEL_UNAVAILABLE_CODES = (400, 404)


def _daily_quota_used_up(error: Exception) -> bool:
    text = str(error).lower()
    return "per day" in text or "perday" in text


class GeminiClient:
    """Calls Gemini and asks for JSON that matches LlmAnalysis.

    If the main model is overloaded (429/5xx), it retries briefly and then tries the
    fallback models in GEMINI_FALLBACK_MODELS (comma separated). A model whose daily
    free quota is used up is skipped for the rest of the run."""

    def __init__(self, api_key: str | None = None, model: str | None = None, log=None):
        from google import genai  # imported here so tests don't need the package

        api_key = api_key or os.getenv("GEMINI_API_KEY")
        main_model = model or os.getenv("GEMINI_MODEL") or DEFAULT_MODEL
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not set")
        fallbacks = os.getenv("GEMINI_FALLBACK_MODELS", DEFAULT_FALLBACK_MODELS)
        self.models = [main_model] + [m.strip() for m in fallbacks.split(",") if m.strip() and m.strip() != main_model]
        self.client = genai.Client(api_key=api_key)
        # Low thinking keeps cost down; set GEMINI_THINKING=medium for harder datasets.
        self.thinking = (os.getenv("GEMINI_THINKING") or "low").upper()
        self.log = log or (lambda message: None)
        self.delays = [5]  # one retry per model, then the next model
        self.used_up: set[str] = set()
        self.no_thinking: set[str] = set()  # models that rejected the thinking setting

    def _call(self, model: str, prompt: str, timeout: float) -> str:
        config = {
            "http_options": {"timeout": int(timeout * 1000)},
            "response_mime_type": "application/json",
            "response_schema": LlmAnalysis,
            "temperature": 0.2,
        }
        if model not in self.no_thinking:
            config["thinking_config"] = {"thinking_level": self.thinking}
        response = self.client.models.generate_content(model=model, contents=prompt, config=config)
        return response.text or ""

    def generate_json(self, prompt: str, *, timeout: float, deadline: float) -> str:
        """Try the models in order until one answers. No request runs longer than `timeout`
        seconds or past `deadline` (a time.monotonic() value)."""
        from google.genai import errors

        last_error: Exception | None = None
        for model in self.models:
            if model in self.used_up:
                continue
            busy = 0
            while True:
                left = deadline - time.monotonic()
                if left < MIN_REQUEST_SECONDS:
                    raise last_error or TimeoutError("the time limit for this post was reached")
                try:
                    return self._call(model, prompt, min(timeout, left))
                except errors.APIError as error:
                    last_error = error
                    code = getattr(error, "code", None)
                except Exception as error:  # noqa: BLE001 - no answer at all: timed out on our side, or a network error
                    last_error = error
                    code = 504 if "Timeout" in type(error).__name__ else 503

                if code == 429 and _daily_quota_used_up(last_error):
                    self.used_up.add(model)
                    self.log(f"{model} daily quota used up, trying the next model")
                    break
                if code == 400 and model not in self.no_thinking and "thinking" in str(last_error).lower():
                    self.no_thinking.add(model)
                    self.log(f"{model} rejected the thinking setting, retrying without it")
                    continue
                if code in MODEL_UNAVAILABLE_CODES and model != self.models[-1]:
                    self.log(f"{model} can't take this request ({code}), trying the next model")
                    break
                if code not in RETRYABLE_CODES:
                    raise last_error
                if code == 504:
                    if left >= timeout:  # it had its full time: don't wait for it again in this run
                        self.used_up.add(model)
                    self.log(f"{model} timed out, trying the next model")
                    break
                busy += 1
                self.log(f"{model} busy ({code}), attempt {busy}")
                if busy > len(self.delays):
                    self.log(f"{model} still busy, trying the next model")
                    break
                time.sleep(self.delays[busy - 1])
        raise last_error or RuntimeError("No Gemini model available")


PLATFORM_NAMES = {"instagram": "Instagram", "youtube": "YouTube", "facebook": "Facebook", "tiktok": "TikTok"}


def _comment_line(alias: str, comment: Comment) -> str:
    text = comment.text[:MAX_CHARS_PER_COMMENT]
    extra = f", {comment.replies} replies" if comment.replies else ""
    return f"[{alias}] {comment.likes} likes{extra}: {text}"


def build_prompt(
    post: dict,
    stats: dict,
    lines: list[str],
    reply_aliases: list[str],
    language: str,
    brand_context: str,
    reply_count: int = 3,
) -> str:
    targets = ", ".join(reply_aliases) or "none"
    context = brand_context.strip() or "not given"
    title = post.get("title") or "not given"
    return f"""You analyse the comments on one social media post for its creator or brand. Be specific and practical.

Platform: {PLATFORM_NAMES.get(post['platform'], 'social media')}
Post title or text: {title}
About the creator or brand: {context}
Stats (computed from all {stats['commentCount']} comments; do not recalculate): {json.dumps(stats)}

Rules:
- Base every point only on the comments below. Do not invent facts.
- Comment IDs are in square brackets. Keep them exactly as given.
- For every theme, list in commentIds the IDs of ALL comments below that mention it, and in
  exampleIds the 1-3 comments where it is the MAIN point, clearest first. In phrases, give for
  each example ID the exact words (3-15 words, copied character for character) that show it.
- audienceQuestions: what people ask, at most 8, most asked first. Merge questions that mean the
  same. contentIdea: a concrete post or video idea that answers it.
- productRequests: products, features, sizes, colours, collaborations or follow-up content people
  ask for or say they want. At most 6.
- purchaseIntentIds: IDs of comments that show they want to buy or try something (price, where to
  buy, link, availability, shipping, "need this").
- topComplaints and topPraise: at most 6 each, most frequent first. Merge near-duplicates.
- positiveIds and negativeIds: go through every comment and list each one that expresses a positive
  feeling (praise, love, thanks, excitement, positive emojis) or a negative one (criticism, anger,
  disappointment, mockery). Leave out only neutral comments and plain questions. The shares shown to the
  user are counted from these lists, so they must agree with the overall sentiment you give.
- sentiment: the overall mood of the comments.
- summary: 2-3 sentences on what the audience thinks and wants.
- replyDrafts: these unanswered comments are the most liked that look like questions: {targets}.
  Pick up to {reply_count} that are real questions the creator can usefully answer (skip rhetorical
  questions, "anyone here in 2025?" check-ins and jokes) and write one reply each. Replies are friendly, short
  (1-3 sentences), answer only what the post or the comments make clear, never make up facts,
  prices or dates, and never name the commenter.
- Write all text in {language}.

Comments ({len(lines)} shown, most liked first):
{chr(10).join(lines)}
"""


def _clean_ids(ids: list[str], known: dict[str, Comment]) -> list[str]:
    seen: list[str] = []
    for alias in ids:
        alias = alias.strip().strip("[]")
        if alias in known and alias not in seen:
            seen.append(alias)
    return seen


def _excerpt(text: str, phrase: str | None) -> str:
    """Up to MAX_QUOTE_CHARS of the comment, centred on the phrase if it really is in the comment."""
    if len(text) <= MAX_QUOTE_CHARS:
        return text
    start = 0
    if phrase:
        found = text.lower().find(" ".join(phrase.split()).lower())
        if found > 0:
            start = max(0, found - QUOTE_LEAD_CHARS)
            space = text.find(" ", start)
            if start > 0 and 0 <= space < found:
                start = space + 1
    end = start + MAX_QUOTE_CHARS
    excerpt = text[start:end].rstrip()
    if end < len(text):
        cut = excerpt.rfind(" ")
        excerpt = (excerpt[:cut] if cut > MAX_QUOTE_CHARS // 2 else excerpt) + "…"
    return ("…" if start > 0 else "") + excerpt


def _quote(comment: Comment, phrase: str | None = None) -> dict:
    return {"commentId": comment.comment_id, "likes": comment.likes, "quote": _excerpt(comment.text, phrase)}


def _phrase_in(comment: Comment, phrase: str) -> bool:
    words = " ".join(phrase.split()).lower()
    return bool(words) and words in comment.text.lower()


class AnalysisError(Exception):
    pass


class AiUnavailableError(AnalysisError):
    """The comments are fine but no model gave a usable answer; stats_report() still works."""


class _Picker:
    """Turns the model's comment IDs into real quotes; anything it made up is dropped."""

    def __init__(self, known: dict[str, Comment], positive: set[str], negative: set[str]):
        self.known, self.positive, self.negative = known, positive, negative

    def examples(self, item: Theme | AudienceQuestion, side: str | None = None) -> list[dict]:
        phrases = {p.commentId.strip().strip("[]"): p.phrase for p in item.phrases}
        verified = [a for a, phrase in phrases.items() if a in self.known and _phrase_in(self.known[a], phrase)]
        ordered = _clean_ids(verified + item.exampleIds + list(phrases) + item.commentIds, self.known)
        # A complaint example should not be a comment the model called positive, and the other way round.
        wrong_side = self.positive if side == "negative" else self.negative if side == "positive" else set()
        good = [a for a in ordered if a not in wrong_side]
        return [_quote(self.known[a], phrases.get(a)) for a in good[:MAX_EXAMPLES]]

    def themes(self, items: list, label: str, extra: str, side: str | None = None) -> list[dict]:
        result = []
        for item in items:
            ids = _clean_ids(item.commentIds + item.exampleIds, self.known)
            examples = self.examples(item, side)
            if not ids or not examples:  # nothing real behind it: drop
                continue
            is_question = isinstance(item, AudienceQuestion)
            result.append({
                label: (item.question if is_question else item.theme).strip(),
                extra: (item.contentIdea if is_question else item.description).strip(),
                "mentions": len(ids),
                "examples": examples,
            })
        return sorted(result, key=lambda t: t["mentions"], reverse=True)


def parse_analysis(raw: str) -> LlmAnalysis:
    try:
        analysis = LlmAnalysis.model_validate_json(raw)
    except ValidationError as error:
        raise AnalysisError(f"LLM returned invalid JSON: {error.error_count()} errors") from error
    if not analysis.summary.strip():  # valid JSON but nothing in it: must not be charged
        raise AnalysisError("LLM returned an empty analysis")
    return analysis


def _post_info(comments: list[Comment]) -> dict:
    return {
        "platform": comments[0].platform,
        "url": next((c.post_url for c in comments if c.post_url), ""),
        "title": next((c.post_title for c in comments if c.post_title), ""),
    }


def _report_header(comments: list[Comment], post: dict) -> dict:
    return {
        "postKey": comments[0].post_key,
        "platform": post["platform"],
        "postUrl": post["url"],
        "postTitle": post["title"] or None,
    }


def stats_report(comments: list[Comment]) -> dict:
    """The part of the report that needs no AI, clearly labelled. Never charged."""
    spam = find_spam(comments)
    return {
        "reportType": "stats-only",
        **_report_header(comments, _post_info(comments)),
        **compute_stats(comments, spam),
        "commentsAnalysed": 0,
        "summary": STATS_ONLY_NOTE,
        # Unknown, not zero: the AI never read the comments.
        "sentiment": None,
        "sentimentBreakdown": None,
        "audienceQuestions": None,
        "productRequests": None,
        "purchaseIntent": None,
        "topComplaints": None,
        "topPraise": None,
        "mostLikedComments": [_quote(c) for c in most_liked(comments, spam)],
        "replyDrafts": None,
    }


def analyze_post(
    comments: list[Comment],
    llm: LlmClient,
    *,
    language: str = "English",
    reply_drafts: int = 3,
    brand_context: str = "",
) -> dict:
    """Build the full report for one post. Raises AnalysisError when it can't (never charged)."""
    spam = find_spam(comments)
    stats = compute_stats(comments, spam)
    sample = sample_comments(comments, spam)
    if len(sample) < MIN_USABLE_COMMENTS:
        raise AnalysisError(f"only {len(sample)} usable comments (at least {MIN_USABLE_COMMENTS} needed)")

    # Short IDs (c1, c2...) in the prompt: cheaper than 19-digit platform IDs and hard to mistype.
    known = {f"c{n}": c for n, c in enumerate(sample, 1)}
    alias_of = {id(c): a for a, c in known.items()}
    # Up to three times as many candidates as drafts: the model drops rhetorical questions and check-ins.
    targets = pick_reply_targets(sample, reply_drafts * 3)
    post = _post_info(comments)
    prompt = build_prompt(
        post, stats, [_comment_line(a, c) for a, c in known.items()],
        [alias_of[id(c)] for c in targets], language, brand_context, reply_drafts,
    )

    timeout = SMALL_POST_TIMEOUT if len(sample) <= SMALL_POST else LARGE_POST_TIMEOUT
    deadline = time.monotonic() + AI_SECONDS_PER_POST
    last_error: Exception | None = None
    for _ in range(2):
        try:
            raw = llm.generate_json(prompt, timeout=timeout, deadline=deadline)
        except Exception as error:  # API or network failure: don't crash the run
            raise AiUnavailableError(f"LLM request failed: {error}") from error
        try:
            analysis = parse_analysis(raw)
            break
        except AnalysisError as error:
            last_error = error
    else:
        raise AiUnavailableError(str(last_error))

    negative = set(_clean_ids(analysis.negativeIds, known))
    positive = set(_clean_ids(analysis.positiveIds, known)) - negative
    picker = _Picker(known, positive, negative)
    analysed = len(sample)

    def share(count: int) -> float:
        return round(count / analysed, 3)

    intent_ids = _clean_ids(analysis.purchaseIntentIds, known)
    target_aliases = {alias_of[id(c)] for c in targets}
    replies: list[dict] = []
    for draft in analysis.replyDrafts:
        alias = draft.commentId.strip().strip("[]")
        if alias in target_aliases and draft.reply.strip() and alias not in {r["_alias"] for r in replies}:
            replies.append({"_alias": alias, **_quote(known[alias]), "draftReply": draft.reply.strip()})
    replies = replies[:reply_drafts]
    for reply in replies:
        del reply["_alias"]

    return {
        "reportType": "full",
        **_report_header(comments, post),
        **stats,
        "commentsAnalysed": analysed,
        "summary": analysis.summary.strip(),
        "sentiment": analysis.sentiment,
        "sentimentBreakdown": {
            "positive": share(len(positive)),
            "neutral": share(analysed - len(positive) - len(negative)),
            "negative": share(len(negative)),
        },
        "audienceQuestions": picker.themes(analysis.audienceQuestions, "question", "contentIdea")[:MAX_QUESTIONS],
        "productRequests": picker.themes(analysis.productRequests, "request", "description")[:MAX_THEMES],
        "purchaseIntent": {
            "mentions": len(intent_ids),
            "share": share(len(intent_ids)),
            "examples": [_quote(known[a]) for a in intent_ids[:MAX_EXAMPLES]],
        },
        "topComplaints": picker.themes(analysis.topComplaints, "theme", "description", "negative")[:MAX_THEMES],
        "topPraise": picker.themes(analysis.topPraise, "theme", "description", "positive")[:MAX_THEMES],
        "mostLikedComments": [_quote(c) for c in most_liked(comments, spam)],
        "replyDrafts": replies,
    }


def _count(number: int, word: str = "comment") -> str:
    return f"{number} {word}" + ("" if number == 1 else "s")


def _pct(value: float) -> str:
    return f"{round(value * 100)}%"


def to_markdown(report: dict) -> str:
    """A readable version of one report for the key-value store."""
    name = PLATFORM_NAMES.get(report["platform"], "Post")
    title = report.get("postTitle")
    lines = [f"# {name}: {title}" if title else f"# {name} post", ""]
    if report.get("postUrl"):
        lines += [report["postUrl"], ""]
    facts = [f"**{_count(report['commentCount'])}** ({report['commentsAnalysed']} analysed)"]
    if sentiment := report["sentimentBreakdown"]:
        facts.append(f"sentiment: {report['sentiment']} ({_pct(sentiment['positive'])} positive, "
                     f"{_pct(sentiment['negative'])} negative)")
    facts += [f"spam/bots: {_pct(report['spamShare'])}", f"questions: {_pct(report['questionShare'])}"]
    lines.append(" · ".join(facts))
    lines += ["", report["summary"], ""]
    if report["audienceQuestions"]:
        lines.append("## What the audience is asking")
        for q in report["audienceQuestions"]:
            lines.append(f"- **{q['question']}** ({_count(q['mentions'])}). Content idea: {q['contentIdea']}")
        lines.append("")
    if report["productRequests"]:
        lines.append("## What they want")
        lines += [f"- **{r['request']}** ({_count(r['mentions'])}): {r['description']}" for r in report["productRequests"]]
        lines.append("")
    if report["purchaseIntent"] and report["purchaseIntent"]["mentions"]:
        lines.append(f"**Purchase intent:** {_count(report['purchaseIntent']['mentions'])} "
                     f"({_pct(report['purchaseIntent']['share'])} of analysed)")
        lines.append("")
    for heading, key in (("Top complaints", "topComplaints"), ("What they love", "topPraise")):
        if report[key]:
            lines.append(f"## {heading}")
            for t in report[key]:
                lines.append(f"- **{t['theme']}** ({_count(t['mentions'])}): {t['description']}")
                lines.append(f"  > {t['examples'][0]['quote']}")
            lines.append("")
    if report["mostLikedComments"]:
        lines.append("## Most-liked comments")
        lines += [f"- ({_count(c['likes'], 'like')}) {c['quote']}" for c in report["mostLikedComments"]]
        lines.append("")
    if report["replyDrafts"]:
        lines.append("## Draft replies to unanswered questions")
        for draft in report["replyDrafts"]:
            lines += [f"> {draft['quote']}", "", draft["draftReply"], ""]
    return "\n".join(lines).rstrip() + "\n"
