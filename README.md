# LinkedIn signal board

Turns an Apify LinkedIn-posts export into a single self-contained HTML dashboard
you can email to a client. No server, no token in the output, no dependencies
beyond the Python standard library.

## Files

| File | What it does |
|---|---|
| `entities.py` | Named-subject extraction and its filter lists. |
| `topics.py` | The broad-theme keyword model. **Edit this per client.** |
| `prepare.py` | Normalises the Apify records, tags topics, scores engagement. |
| `template.html` | The dashboard itself. Edit for layout, palette, copy. |
| `build_dashboard.py` | Pulls the data and writes the dated output file. |
| `algo.py` | The Algorithm watch tab: tactics, verdicts, changes spotted. |
| `sources.py` | News feeds and guides that feed the Algorithm watch tab. |
| `media.py` | Saves a thumbnail of each post's image, video still or carousel cover. |

## Running it

Rebuild from an export already on disk:

```bash
python build_dashboard.py --file dataset_linkedin-posts-scraper-pro.json \
  --client "Client name" --title "LinkedIn signal board"
```

Pull the last successful run of a saved Apify task instead:

```bash
export APIFY_TOKEN=apify_api_xxxxxxxx
python build_dashboard.py --task my-linkedin-task --client "Client name"
```

Other sources: `--dataset <id>` for a specific dataset, `--run-actor <actor-id>
--actor-input input.json` to run the scrape inline (five-minute ceiling — use a
schedule plus `--task` for anything longer).

Output lands in `out/` as `<client>-linkedin-signal-<date>.html`.

## The two board modes

**Named subjects** (default) works at the level of specific things — Dolly Parton,
System1, Cannes, Monzo. Pulled from LinkedIn's @-mentions, hashtags, and runs of
capitalised words in the post body and article titles. This is the mode that
generates content ideas.

**Broad themes** uses the keyword model in `topics.py`. Useful for the shape of
the conversation, too general to brief a post against.

`EXCLUDE` and `EXCLUDE_CONTAINS` in `entities.py` drop subjects that are
self-referential rather than informative. LinkedIn is in there by default. Worth
adding the client's own brand for most jobs, so the board shows the conversation
around them rather than every mention of their name.

Extraction noise lives in `entities.py`: `FUNCTION`, `GENERIC`, `ROLE`,
`FIRST_NAMES`, `PLACES` and `HASHTAG_BLOCK` are the lists to add to when
something junky keeps appearing on the board. `MAX_TOKENS` caps candidate
length — raise it only if real subjects are being truncated.

## Editing the theme model

`topics.py` is a dict of `label: [match terms]`. Terms match whole words, so
`ai` catches "AI" but not "said". Use a space for a phrase (`"brand building"`)
and `|` for alternatives (`"burnout|burn out"`).

Keep terms specific. Anything as broad as `team`, `content` or `insight` will
match a third of the corpus and flatten the signal. After editing, rebuild and
check the voices column — a topic sitting on every voice in every period is
usually a term that's too loose.

## Accumulating history

The scraper caps posts per profile, so one run gives very uneven history per
voice — see the methodology note in the dashboard. Fix it by merging each pull
into an archive:

```bash
python build_dashboard.py --task my-task \
  --history data/history.json --max-age-days 365 --client "Client name"
```

Posts are keyed on their LinkedIn post id. A post already held is refreshed from
the newer pull, since engagement keeps climbing after publication. Run it daily
for a month and every voice has a month of history.

## Algorithm watch tab

A second tab built from a separate Apify task of algorithm experts. It sets aside
posts that aren't about how LinkedIn distributes content, then for each tactic
(links, posting frequency, AI-written posts, video and so on) works out whether
each expert says it **helps** reach, **hurts** it, **matters less than people
claim**, or is a **trade-off**, and turns that into a ranked leaderboard of
action points ("Avoid AI-written posts", "Post several images together") with
the best data point and the experts behind each. Where experts disagree, the
side with more posts and evidence wins and the row notes the dissent. Below it
sit what people are noticing (falling reach, shadow bans) and platform changes
with who spotted them first.

The wording of each action point lives in `SAY` in `algo.py`.

### Weekly refresh

The tab refreshes on the first build of each week (Monday, or the next build if
Monday's fails). In between, Apify isn't called for it and nothing on it moves.
Schedule its Apify task weekly too, on Sunday evening, so it's done in time. Set
the posts-per-profile limit high enough to cover a week of the busiest expert.

To refresh it straight away, delete `data/algo-state.json` from the repo and run
the workflow, or pass `--algo-refresh-now` locally.

### Extra sources

These are read directly by the build, not through Apify, so they cost nothing.

- **Social Media Today** (LinkedIn stories only) and **Michelle J Raymond's
  blog**. Collected on every build into `data/algo-feeds.json`, because the news
  feed only holds about two days of stories. The tab picks them up on Monday.
- **Guides** from Buffer, Metricool and DSMN8, re-read weekly. Their findings are
  hand-picked in `GUIDES` in `sources.py`. If a number disappears from a page the
  finding is dropped, and the build log says when a page has changed.

A story about someone else's study counts as that source's finding, so the same
research never counts twice. Any source that can't be read is skipped and logged.
Check them all, without a token or a build:

```bash
python build_dashboard.py --check-sources
```

Add it with a second source and its own history file:

```bash
python build_dashboard.py --task MAIN_TASK --history data/history.json \
  --algo-task ALGO_TASK --algo-history data/algo-history.json --media data/media
```

In GitHub Actions the task id comes from the `APIFY_TASK_ID_ALGO` repository
variable. If it isn't set, the build carries on with just the first tab.

It's keyword-based, no AI model or API key. Tune it in `algo.py`:

- `FACTORS`: each tactic's label, and the phrases that mean a post is about it
- `NO_STANCE`: topics where "helps or hurts" isn't the question (hooks, timing)
- `CHANGES`: platform features to watch for
- `HURTS`, `HELPS`, `MILD`: the language that signals a direction

If a verdict looks wrong, open the row: it shows the sentences the call came
from, which usually points at the phrase to adjust.

## Thumbnails

LinkedIn's media links expire (images after about 20 days, video and carousel
slides after about 7), so the dashboard can't just point at them. `--media
data/media` saves a small copy of each post's visual the first time it's seen:

- **images:** the first image, 520px wide, roughly 20 to 50KB
- **video:** one still frame with a play badge (the video itself isn't kept)
- **carousels:** the cover slide
- **link shares:** no image exists, so the page shows a title card instead

Each thumbnail is fetched once. Links that have already expired are skipped and
re-checked when a newer scrape refreshes the post. Genuine failures are retried
on the next two builds, then left alone. Thumbnails for posts that age out of
the history are deleted with them.

Needs ffmpeg. GitHub's runners have it; on Windows the build skips thumbnails
and carries on, unless you install ffmpeg (`winget install ffmpeg`).

## Hosting it live

`workflow-build.yml` goes in `.github/workflows/`. It runs on a schedule, pulls
from Apify, merges the history, commits it back and publishes to GitHub Pages.

Repository setup:

1. Settings → Secrets and variables → Actions → **New repository secret**:
   `APIFY_TOKEN`.
2. Same page, **Variables** tab: `APIFY_TASK_ID`, `CLIENT_NAME`, and
   `APIFY_TASK_ID_ALGO` for the Algorithm watch tab. Run each Apify task once by
   hand before the first build, so there's a successful run to read.
3. Settings → Pages → Source: **GitHub Actions**.
4. Commit an empty `data/` directory (or let the first run create it).
5. Actions tab → Build signal board → **Run workflow** to test it.

Set the cron to sit after your Apify schedule, not before it. The build also
writes `out/index.html` so the dashboard serves as the site root.

**GitHub Pages on a public repo is world-readable.** Private-repo Pages needs
Enterprise Cloud. If the URL can't be public, deploy the same `out/` directory
to Cloudflare Pages and put Cloudflare Access in front of it — that gives you
email-based login on the free tier.
