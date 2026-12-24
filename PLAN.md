# Comment Insights AI: plan

## Problem
Apify's comment scrapers are some of its most used tools (Instagram comments ~11k monthly
users, TikTok ~7.7k, Facebook ~6.2k, YouTube ~4.4k). They all return a raw list of
comments. Creators, brands and agencies still have to read hundreds of comments to find
out what their audience is asking for. This Actor turns them into one report per post.

Second tool after Review Insights AI. Same structure, same rules, most of the code reused
(Gemini client with fallbacks, quote checking, sampling, free-plan limit, own key).

## What the tool does
For each post or video, one report:

- **Stats computed in code**: comments analysed, total comments found, replies share,
  most-liked comments, spam/bot share, question share, date range of comments
- **Summary and overall sentiment**, plus a positive / neutral / negative breakdown
  (the model labels comment IDs, the shares are counted in code)
- **What the audience is asking**: recurring questions, turned into content ideas
- **What they want**: product or feature requests and purchase intent ("where can I buy",
  "link?", "price?"), each with how many comments mention it
- **Top complaints and top praise**, each with mention counts and real quotes
- **Most-liked comments** (text and like count only)
- **Draft replies** to the most-liked questions that have no replies yet
- A readable Markdown report of all posts in the key-value store (`REPORT`)

## Inputs
| Field | Type | Notes |
|---|---|---|
| `postUrls` | string list | Instagram, YouTube, Facebook or TikTok post/video links, mixed platforms allowed. Short links expanded. |
| `commentsPerPost` | integer, default 100, 20-1000 | How many comments the scraper fetches per post. The only comment-count field in the form. |
| `datasetId` | resourcePicker, dataset, `READ` | Dataset of an earlier run of any comments scraper. |
| `comments` | JSON array | Pasted comments. Used only when no link and no dataset are given (demo prefill lives here). |
| `brandContext` | text, optional | One sentence about the creator/brand, improves reply drafts and content ideas. |
| `geminiApiKey` | secret text, optional | User's own Gemini key. Removes the free-plan limit. |
| `reportLanguage` | text, default English | |
| `replyDrafts` | integer, default 3, 0-10 | |
| `maxPosts` | integer, default 20, 1-200 | Posts with the most comments go first. |
| `fieldMapping` | object, advanced | Override text / likes / date / post fields for unusual datasets. |

## Scrapers per platform and their fields
Each is called with `Actor.call(..., max_total_charge_usd=cap)` where the cap is
`price per comment x commentsPerPost x posts + start fee`, so the scraper can never cost
more than the user asked for. Some scrapers refuse a limit under their own minimum (YouTube: $0.50);
then the run is retried with that minimum, which is still only a ceiling. Prices below are the FREE-tier prices (paid tiers are lower).

| Platform | Scraper | Input we send | Price per comment |
|---|---|---|---|
| Instagram | `apify/instagram-comment-scraper` | `directUrls`, `resultsLimit`, `includeNestedComments: false` | $0.0026 |
| YouTube | `streamers/youtube-comments-scraper` | `startUrls: [{url}]`, `maxComments`, `sortCommentsBy: TOP_COMMENTS` | $0.0020 |
| Facebook | `apify/facebook-comments-scraper` | `startUrls: [{url}]`, `resultsLimit`, `viewOption: RANKED_UNFILTERED` | $0.0025 + $0.001 start |
| TikTok | `clockworks/tiktok-comments-scraper` (official Apify, 4.8★) | `postURLs`, `commentsPerPost`, `maxRepliesPerComment: 0` | $0.00125 |

Field names we read (output of each scraper):

| Meaning | Instagram | YouTube | Facebook | TikTok |
|---|---|---|---|---|
| Comment ID | `id` | `cid` | `commentId` / `id` | `cid` |
| Text | `text` | `comment` | `text` | `text` |
| Likes | `likesCount` | `voteCount` | `likesCount` (string!) | `diggCount` |
| Replies count | `repliesCount` | `replyCount` | `commentsCount` | `replyCommentTotal` |
| Date | `timestamp` (ISO) | `publishedTimeText` ("3 days ago", parsed relative to run time) | `date` (ISO) | `createTimeISO` |
| Post key | `postUrl` | `videoId` / `pageUrl` | `facebookUrl` | `videoWebUrl` / `submittedVideoUrl` |
| Post title | none | `title` | `postTitle` / `postDescription` | none |
| Is a reply | `parentCommentUrl` | `replyToCid` / `type == "reply"` | `replyToCommentId` / `threadingDepth > 0` | `repliesToId` |
| Creator signal | none | `authorIsChannelOwner`, `hasCreatorHeart` | none | `likedByAuthor`, `pinnedByAuthor` |
| Error rows | `error`, `requestErrorMessages` | | | |

Personal data we never read or output: `ownerUsername`, `owner`, `author`, `name`,
`profileName`, `profileUrl`, `profileId`, `uniqueId`, `uid`, avatars, `mentions`.
@handles and emails inside comment text are replaced with `@user` and `[email]` before the text is sent to the
model or quoted. The scrapers do still fetch usernames (they always do); we drop them as
soon as we read the dataset.

Short links expanded before calling the scraper: `youtu.be/ID` and `youtube.com/shorts/ID`
(rewritten without a request), `vm.tiktok.com`, `vt.tiktok.com`, `tiktok.com/t/`,
`fb.watch`, `facebook.com/share/...`, `instagr.am` (followed by redirect, no page fetched).
Links from other sites fail with a clear message.

Limited permissions: the Actor runs with limited permissions. `Actor.call` of public
Store Actors works there, and the dataset picker declares `READ`.

## Rules (same as Review Insights)
- Every number comes from code: counts, shares, likes, mention counts, sentiment shares.
- Quotes are copied from real comments, matched by comment ID. IDs the model invents are
  dropped, and a theme with no real comment behind it is dropped.
- Spam/bot share is computed in code with simple signals: links, "check my profile / DM
  me / follow back", crypto or WhatsApp promos, phone numbers, the same text posted 3+
  times (questions excepted). Spam comments are excluded from the analysis but counted.
- Large posts are sampled in code (no form field): all comments up to 300 go to the model;
  above that the 50 most-liked always go in, then the newest, up to 300. Stats use every comment.
- Thin posts: under 20 comments the log and status say so ("Instagram returned 15 comments;
  free Apify plans are limited to 15 per post"). Under 10 usable comments the post is
  skipped and not charged.
- Unanswered question = a comment with a question in it (`?` or a question word) and zero
  replies. Reply drafts go to the most-liked of those.
- A report is charged only when it is produced. When no model answers, the post gets a free
  stats-only report (`reportType: "stats-only"`), logged and not charged.
- Free-plan Apify users: up to 3 reports per run unless they add their own Gemini key.

## Gemini
`google-genai`, JSON output with a Pydantic schema, low thinking, temperature 0.2,
40-second request timeout (90 above 100 comments), 150 seconds in total per post. Model chain:
`gemini-3.5-flash-lite` -> `gemini-3.1-flash-lite` -> `gemini-3.8-flash` -> `gemini-3.6-flash`. A model whose daily quota is used up
is skipped for the rest of the run; a timeout moves straight to the next model; busy
(429/5xx) gets one short retry. All of this is the Review Insights client, reused.

## Output
- Dataset: one item per post (`platform`, `postUrl`, `postTitle`, stats, `summary`,
  `sentiment`, `sentimentBreakdown`, `audienceQuestions`, `contentIdeas`,
  `productRequests`, `purchaseIntent`, `topComplaints`, `topPraise`, `mostLikedComments`,
  `spamShare`, `replyDrafts`)
- Dataset view "Overview": post, platform, comments, sentiment, summary, top questions,
  spam share
- Key-value store `REPORT`: Markdown version of all reports
- Output schema linking both

## Pricing (pay per event)
- `post-report`: **$0.15** per post analysed (up to 1,000 comments)
- `apify-actor-start`: $0.00005 per run (the small start fee)

Cost per report, our side (300 comments of ~40 tokens each, prompt ~1.5k tokens,
answer ~3k tokens including thinking):

| Model | Input ~14k tokens | Output ~3k tokens | Total |
|---|---|---|---|
| Gemini 3.6 Flash ($1.50 / $7.50 per 1M) | $0.021 | $0.023 | **~$0.044** |
| Gemini 3.5 Flash Lite ($0.30 / $2.50 per 1M) | $0.004 | $0.008 | **~$0.012** |

So margin is about $0.10 per report on the main model, more on the free Gemini tier or
the Lite fallbacks. Apify keeps 20% of the $0.15, leaving ~$0.12 before Gemini cost.

Scraper cost is billed to the user's own Apify account, on top of our $0.15, when they
paste links. At the default 100 comments per post (free tier), total per post:
Instagram ~$0.41, Facebook ~$0.40, YouTube ~$0.35, TikTok ~$0.28, of which $0.15 is this
tool. The README puts these totals at the top of the pricing section. The dataset route
(already scraped) costs only the $0.15.

## Stack and layout
Python 3.12, Apify SDK 4.3, google-genai 3.9, Pydantic 2, pytest. Same layout as Review
Insights: `src/main.py` (input, scraping, charging), `src/sources.py` (platform detection,
link expansion, scraper inputs), `src/normalize.py` (fields above), `src/stats.py`
(numbers, spam, sampling, reply targets), `src/analyzer.py` (Gemini client, prompt,
quote checks, report), `tests/`.

## Build steps
1. Skeleton copied from Review Insights, normalizer for the 4 scrapers + tests
2. Stats, spam detection, sampling, unanswered questions + tests
3. Prompt, LLM schema, quote checks, report assembly, Markdown + tests
4. Links: platform detection, short links, scraper calls with cost caps + tests
5. Input/output/dataset schemas, pay-per-event, README as the store page
6. Live test on Apify with one real post per platform and one dataset, then publish
   (after your OK)

## Decisions (Abhishek, 2026-12-18)
- Default 100 comments per post, maximum 1,000.
- 2026-12-19: Gemini 3.8 Flash first, 3.6 Flash second (3.6 timed out on every live test call).
- 2026-12-24: Flash Lite first, time limits per request and per post, and a free stats-only
  report when AI is down, so small runs pass Apify's daily 5-minute test.
- TikTok: clockworks (official). apidojo only as a backup later if cost is a complaint.
- Instagram free plan (15 comments): said in the README and handled in the tool (thin-post
  warning under 20, skip without charge under 10).
- One comment-count field only (`commentsPerPost`); the AI limit is set in code.
- README pricing leads with the total cost per post for link users.
