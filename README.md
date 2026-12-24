**Comment Insights AI is an AI comment analyzer for YouTube, Instagram, TikTok and Facebook.** Paste a link to a post or video and get one clear report built from its comments: overall sentiment, what people keep asking (with content ideas that answer them), what they want to buy, what they love and complain about, how much of the thread is spam, and draft replies for the top questions nobody has answered yet.

It works for creators, brands, social media managers and agencies who don't have time to read 500 comments under every post. No code and no social media login needed.

## What does the comment analyzer report?

- **What the audience is asking**: the questions that come up most, each with a **content idea** that answers it
- **What they want**: product, feature, size or colour requests and requests for follow-up content
- **Purchase intent**: how many comments ask about price, links, where to buy or shipping
- **Top complaints and top praise**, each with how many comments mention it and real quotes
- **Overall sentiment** and the positive / neutral / negative split
- **Most-liked comments**
- **Spam and bot share**: links, self-promotion, scam messages and copy-pasted comments
- **Draft replies** for the most-liked questions that have no replies yet
- A readable **Markdown report** in the key-value store (`REPORT`)

All numbers are calculated from the comments, not guessed by AI. Every quote is copied from a real comment. Commenter names, @handles and email addresses are left out of the report.

## How much does comment analysis cost?

What one post costs in total when you paste a link, at the default 100 comments per post:

| Platform | Total per post | This tool | Comments scraper |
|---|---|---|---|
| Instagram | **about $0.41** | $0.15 | about $0.26 |
| Facebook | **about $0.40** | $0.15 | about $0.25 |
| YouTube | **about $0.35** | $0.15 | about $0.20 |
| TikTok | **about $0.28** | $0.15 | about $0.13 |

**This tool charges $0.15 per post report**, plus a tiny $0.00005 start fee per run. You pay only for reports that are produced: if a post can't be analysed, it isn't charged.

The comments are fetched by Apify's own comments scraper for each platform, which bills **your** Apify account separately: [Instagram Comments Scraper](https://apify.com/apify/instagram-comment-scraper), [YouTube Comments Scraper](https://apify.com/streamers/youtube-comments-scraper), [Facebook Comments Scraper](https://apify.com/apify/facebook-comments-scraper) and [TikTok Comments Scraper](https://apify.com/clockworks/tiktok-comments-scraper). The prices above are for the Apify free plan; paid plans pay less per comment. The Actor asks each scraper for exactly the number of comments you chose and sets a spending limit on its run, so it can't run away. You pay only for the comments actually fetched. If you set a maximum charge for the run, only as many posts are fetched as it covers reports for.

**Already scraped the comments?** Pick that dataset instead and you pay only the $0.15 per post.

## How to analyze YouTube, Instagram, TikTok or Facebook comments

1. Copy the link of the post or video.
2. Paste it into **Post or video links**. Add more links if you like.
3. Click **Start**. The report appears in the **Output** tab when the run finishes.

Platforms can be mixed in one run. Share links work too (`youtu.be`, `youtube.com/shorts`, `vm.tiktok.com`, `fb.watch`, `facebook.com/share`).

**Already have comments?** Run any comments scraper, then pick that run's dataset in **Comments dataset** and click **Start**. Comments are grouped by post automatically, so one dataset with 10 posts gives 10 reports.

You can also paste comments as a JSON array in **Comments**. Pasted comments are used only when no links and no dataset are given (the demo comments are there so you can see a report right away).

**Comments to fetch per post** is 100 by default. That's enough to see the main questions and complaints on almost any post. You can go up to 1,000. When a post has more than 300 comments, the AI reads the 50 most-liked plus the newest ones, up to 300; the counts always use every comment.

### Supported platforms and datasets

| Platform | Links | Datasets from |
|---|---|---|
| Instagram | posts and reels | Instagram Comments Scraper, Instagram Scraper (comments) |
| YouTube | videos, Shorts, live replays | YouTube Comments Scraper |
| Facebook | posts, videos, reels, share links | Facebook Comments Scraper |
| TikTok | videos | TikTok Comments Scraper |

Most other comment datasets work too if they have a text field. Use **Field mapping** for unusual field names.

## Example output (shortened)

```json
{
  "reportType": "full",
  "platform": "instagram",
  "postUrl": "https://www.instagram.com/p/DEMO123/",
  "commentCount": 100,
  "spamShare": 0.06,
  "questionShare": 0.41,
  "sentiment": "positive",
  "sentimentBreakdown": { "positive": 0.52, "neutral": 0.4, "negative": 0.08 },
  "summary": "Viewers love how quick the recipe is and many want to know which blender you use.",
  "audienceQuestions": [
    { "question": "Which blender is that?", "contentIdea": "A 30-second kitchen gear video with links",
      "mentions": 14, "examples": [{ "commentId": "179...", "likes": 214, "quote": "Where can I buy this exact blender? Link please!" }] }
  ],
  "productRequests": [{ "request": "Protein-free version", "mentions": 6, "description": "..." }],
  "purchaseIntent": { "mentions": 17, "share": 0.18 },
  "topComplaints": [{ "theme": "Music too loud", "mentions": 5, "examples": ["..."] }],
  "mostLikedComments": [{ "likes": 214, "quote": "Where can I buy this exact blender? Link please!" }],
  "replyDrafts": [{ "quote": "How many calories is one glass?", "draftReply": "Great question! I'll add the full nutrition info in the caption. ..." }]
}
```

## FAQ

### Can I analyze YouTube comments with AI?

Yes. Paste a YouTube video or Shorts link and the YouTube comment analyzer fetches the comments and writes the report. Live replays work too.

### Does it do Instagram comment sentiment analysis?

Yes, for posts and reels. You get the overall sentiment and the positive, neutral and negative split, plus the complaints and praise behind it. TikTok and Facebook comments get the same sentiment analysis.

### Can I analyze comments I already scraped?

Yes. Pick the dataset of an earlier comments scraper run and you pay only for the reports.

### Can I use it through an API or on a schedule?

Yes. Like every Apify Actor, it can be started through the Apify API, on a schedule, or from tools such as Make, Zapier and n8n. Results can be downloaded as JSON, CSV or Excel.

### Can I analyze customer reviews too?

For Google Maps, Trustpilot, Amazon and app store reviews, use [Review Insights AI](https://apify.com/abhisek-thakur/review-insights-ai), a review analyzer that works the same way.

## Good to know

- **Instagram on the Apify free plan**: Instagram Comments Scraper returns only 15 comments per post on the free plan. The run tells you when that happens. A post with fewer than 10 usable comments is skipped and not charged.
- On the Apify free plan, one run makes up to 3 reports. With a paid Apify plan, or your own Gemini key, there is no such limit.
- Draft replies are suggestions. Read them before posting; the AI only knows what's in the post and its comments.
- Comment text is sent to Google Gemini to find themes. Without your own key, the tool may use Gemini's free tier, where Google may use the submitted text to improve its products. Comments are public, but if that matters to you, add your own paid Gemini key.
- If the AI service is unavailable, you get a free report with only the calculated stats and the most-liked comments. It has `"reportType": "stats-only"`, its AI fields are empty (`null`), and you are not charged for it. Run it again later for the full report.
- The spam share comes from simple, transparent rules: links, "check my profile" style self-promotion, scam phrases, phone numbers, and the same text posted three or more times (repeated questions are kept). Spam is counted but left out of the analysis.

## Use your own Gemini key (optional)

Paste your own Gemini API key from Google AI Studio into **Your own Gemini API key**. Your runs then use your Google account and plan, which is faster and more reliable at busy times. The price per report stays the same. The key is stored encrypted and is never written to logs or results.

---

## For developers

```bash
pip install -r requirements.txt pytest
pytest
```

The Actor needs `GEMINI_API_KEY`, set as a secret environment variable in the Apify Console. Optional: `GEMINI_MODEL` (default `gemini-3.5-flash-lite`) and `GEMINI_FALLBACK_MODELS` (comma separated, default `gemini-3.1-flash-lite,gemini-3.8-flash,gemini-3.6-flash`), tried in order when a model is busy, timed out or out of daily quota. One request may take 40 seconds (90 for posts with more than 100 comments), and all AI requests for one post together 150 seconds.

Code layout: `src/sources.py` checks links and builds each scraper's input and cost cap, `src/normalize.py` maps scraper fields to one comment shape, `src/stats.py` computes the numbers, spam and sample, `src/analyzer.py` builds the prompt, checks the AI answer and assembles the report, `src/main.py` is the Actor entry point. See `PLAN.md` for the design.
