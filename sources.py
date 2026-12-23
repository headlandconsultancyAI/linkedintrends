# -*- coding: utf-8 -*-
"""
Extra sources for the "Algorithm watch" tab, on top of the experts' LinkedIn
posts. None of these use Apify, so they add nothing to the bill.

  FEEDS   read on every build and kept in an archive, because some feeds only
          hold a couple of days of stories. The tab itself picks new stories
          up at its weekly refresh.
  GUIDES  long-standing guides, re-read at each weekly refresh.

Run  python build_dashboard.py --check-sources  to see whether each one is
reachable. A one-off failure is retried twice. A source that still fails is
skipped and logged; it never stops a build.
"""
import html
import http.client
import json
import pathlib
import re
import time
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

# --------------------------------------------------------------------------
# What to read
# --------------------------------------------------------------------------
FEEDS = [
    {
        "name": "Social Media Today",
        "kind": "publication",
        "feed": "https://www.socialmediatoday.com/feeds/news/",
        # The feed covers about two days, so stories are missed only if builds
        # stop for longer than that. The site's LinkedIn topic page goes back
        # further but refuses GitHub's servers (403), so it isn't requested.
        "must_mention": r"\blinkedin\b",
    },
    {
        # Same person as the LinkedIn profile, so it's filed under her name and
        # never counts as a second voice.
        "name": "Michelle J Raymond",
        "kind": "expert",
        "feed": "https://b2bgrowthco.com/feed/",
        "must_mention": r"\blinkedin\b",
    },
]

# Guides change rarely and mix hard findings with general advice, so these are
# hand-picked findings, in our words. Each has a `check`: a pattern that must
# still be on the page. If it goes, the finding is dropped and the log says so.
# `factor` and `stance` match FACTORS in algo.py.
GUIDES = [
    {
        "name": "Buffer",
        "url": "https://buffer.com/resources/linkedin-algorithm/",
        "findings": [
            {"factor": "documents", "stance": "helps", "outcome": "engagement",
             "text": "Carousels get nearly 3x the engagement of videos, across more than 1 million posts.",
             "check": r"(?:3x|three times)[^.]{0,80}\bvideo"},
            {"factor": "frequency", "stance": "helps", "outcome": "reach",
             "text": "Two to five posts a week lifts both impressions and engagement, across more than 2 million posts.",
             "check": r"\b2\s?(?:to|-|\u2013)\s?5\b"},
            {"factor": "replying", "stance": "helps", "outcome": "engagement",
             "text": "Replying to the comments you get can lift engagement by 30%, across 72,000 posts.",
             "check": r"\b30\s?%"},
        ],
    },
    {
        "name": "Metricool",
        "url": "https://metricool.com/linkedin-algorithm/",
        "findings": [
            {"factor": "documents", "stance": "helps", "outcome": "engagement",
             "text": "Carousels get 17x more interactions than images, in a study of over 600,000 posts.",
             "check": r"\b17x more"},
            {"factor": "questions", "stance": "helps", "outcome": "engagement",
             "text": "Posts that ask a question get 77% more comments, in a study of over 600,000 posts.",
             "check": r"\b77\s?% more comments"},
        ],
    },
    {
        "name": "DSMN8",
        "note": "sells employee advocacy software",
        "url": "https://dsmn8.com/blog/the-social-media-managers-guide-to-the-linkedin-algorithm-in-2026/",
        "findings": [
            {"factor": "own_words", "stance": "helps", "outcome": "engagement",
             "text": "Employees' own posts average 62.74 engagements, against 6.94 for ready-made company content they share.",
             "check": r"62\.74"},
            {"factor": "own_words", "stance": "helps", "outcome": "engagement",
             "text": "Employees who edit the supplied caption get 3.6x the engagement of those who share it word for word.",
             "check": r"\b3\.6x"},
        ],
    },
]

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130 Safari/537.36")
TIMEOUT = 30
MAX_BYTES = 8 << 20
RETRY_WAITS = (5, 15)      # seconds before the second and third attempts


# --------------------------------------------------------------------------
# Fetching and cleaning
# --------------------------------------------------------------------------
def fetch(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/rss+xml,*/*;q=0.8",
        "Accept-Language": "en-GB,en;q=0.9",
    })
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        data = r.read(MAX_BYTES + 1)
        charset = r.headers.get_content_charset() or "utf-8"
    if len(data) > MAX_BYTES:
        raise ValueError("page is over %s MB" % (MAX_BYTES >> 20))
    return data, charset


def fetch_and_parse(url, parse):
    """fetch(url), then parse(data, charset), retrying failures that may pass.

    Dropped connections, failed address lookups, busy servers and garbled
    replies are retried. A refusal or missing page (403, 404) is taken as final.
    """
    for wait in RETRY_WAITS + (None,):
        try:
            return parse(*fetch(url))
        except urllib.error.HTTPError as e:
            if wait is None or not (e.code == 429 or e.code >= 500):
                raise
        except (OSError, http.client.HTTPException, NotAFeed):   # OSError covers URLError and timeouts
            if wait is None:
                raise
        time.sleep(wait)


BLOCK = {"p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "br", "tr", "td", "th",
         "table", "section", "article", "blockquote", "figure", "figcaption", "header", "footer"}
SKIP = {"script", "style", "noscript", "svg", "template"}


class _Text(HTMLParser):
    """HTML to plain text, a line per block, so sentences don't run together."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in SKIP:
            self.skip += 1
        elif tag in BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def to_text(markup):
    p = _Text()
    p.feed(markup or "")
    p.close()
    text = unicodedata.normalize("NFKC", "".join(p.out))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\s*\n\s*", "\n", text).strip()


# --------------------------------------------------------------------------
# Feeds
# --------------------------------------------------------------------------
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"


class NotAFeed(ValueError):
    """The site answered, but with something other than its feed."""


def parse_feed(data):
    items = []
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        # Usually a web page sent in the feed's place. Its title says which.
        m = re.search(rb"<title[^>]*>\s*([^<]{1,80})", data[:200000], re.I)
        raise NotAFeed("the reply wasn't a valid feed (%s)" % (
            'page titled "%s"' % " ".join(m.group(1).decode("utf-8", "replace").split()) if m else e))
    for it in root.iter("item"):
        def get(tag):
            el = it.find(tag)
            return (el.text or "").strip() if el is not None else ""
        try:
            # The date as the publisher shows it, not converted to UTC.
            day = parsedate_to_datetime(get("pubDate")).date().isoformat()
        except (TypeError, ValueError):
            continue
        title, link = html.unescape(get("title")), get("link")
        if title and link:
            items.append({"title": title, "url": link, "date": day,
                          "text": to_text(get(CONTENT) or get("description"))})
    return items


class _Links(HTMLParser):
    """Flattens a page to a stream of ("link", href, text) and ("text", text)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stream, self.href, self.buf, self.skip = [], None, [], 0

    def handle_starttag(self, tag, attrs):
        if tag in SKIP:
            self.skip += 1
        elif tag == "a":
            self.href, self.buf = dict(attrs).get("href") or "", []

    def handle_endtag(self, tag):
        if tag in SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "a" and self.href is not None:
            self.stream.append(("link", self.href, " ".join("".join(self.buf).split())))
            self.href = None

    def handle_data(self, data):
        if self.skip:
            return
        if self.href is not None:
            self.buf.append(data)
        elif data.strip():
            self.stream.append(("text", " ".join(data.split())))


BYLINE = re.compile(r"\u2022\s*(?:Updated\s+)?([A-Z][a-z]{2,8})\.?\s+(\d{1,2}),\s+(\d{4})")


def parse_topic_page(markup, base="https://www.socialmediatoday.com"):
    """Headline, standfirst and date for each story on a topic page.

    Works on the order things appear (headline, standfirst, "By X \u2022 Dec. 21,
    2026") rather than on class names, so a restyle shouldn't break it.
    """
    p = _Links()
    p.feed(markup)
    p.close()
    items, cur, tail = [], None, []

    def close():
        if not cur:
            return
        joined = " ".join(tail)
        m = BYLINE.search(joined)
        if not m:
            return
        try:
            day = datetime.strptime("%s %s %s" % (m.group(1)[:3], m.group(2), m.group(3)), "%b %d %Y")
        except ValueError:
            return
        before = re.split(r"\bBy\s+(?=[A-Z])", joined[:m.start()])[0].strip()
        items.append(dict(cur, text=before, date=day.date().isoformat()))

    for tok in p.stream:
        if tok[0] == "link" and re.search(r"/news/[^/]+/\d+/?", tok[1]) and len(tok[2]) > 15:
            close()
            url = tok[1] if tok[1].startswith("http") else base + tok[1]
            cur, tail = {"title": tok[2], "url": url.split("?")[0]}, []
        else:
            tail.append(tok[-1])       # author names are links too; keep their text
    close()
    return items


def _load(path):
    p = pathlib.Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []


def collect_feeds(archive_path, today, topic_pages=False, max_age_days=None):
    """Read every feed, add anything new to the archive, return the archive."""
    held = {x["url"]: x for x in _load(archive_path)}
    for src in FEEDS:
        want = re.compile(src["must_mention"], re.I)
        found, notes = {}, []
        jobs = [("feed", src["feed"])]
        if topic_pages and src.get("topic_page"):
            jobs.append(("topic page", src["topic_page"]))
        for label, url in jobs:
            try:
                got = fetch_and_parse(url, lambda data, charset: parse_feed(data) if label == "feed"
                                      else parse_topic_page(data.decode(charset, "replace")))
                for x in got:
                    found.setdefault(x["url"], x)
                notes.append("%s: %s stories" % (label, len(got)))
            except Exception as e:          # one bad source must never stop the build
                notes.append("%s: FAILED, %s" % (label, str(e)[:120]))
        new = 0
        for url, x in found.items():
            if url in held or not want.search(x["title"] + " " + x["text"]):
                continue
            held[url] = dict(x, source=src["name"], kind=src["kind"], first_seen=today)
            new += 1
        print("source %s: %s, %s new about LinkedIn" % (src["name"], "; ".join(notes), new))

    items = sorted(held.values(), key=lambda x: x["date"], reverse=True)
    if max_age_days:
        from datetime import date, timedelta
        cutoff = (date.fromisoformat(today) - timedelta(days=max_age_days)).isoformat()
        items = [x for x in items if x["date"] >= cutoff]
    p = pathlib.Path(archive_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(items, ensure_ascii=False, indent=0), encoding="utf-8")
    return items


# --------------------------------------------------------------------------
# Guides
# --------------------------------------------------------------------------
def _modified(markup):
    for pat in (r'article:modified_time"[^>]*content="(\d{4}-\d\d-\d\d)',
                r'content="(\d{4}-\d\d-\d\d)[^"]*"[^>]*article:modified_time',
                r'"dateModified"\s*:\s*"(\d{4}-\d\d-\d\d)'):
        m = re.search(pat, markup)
        if m:
            return m.group(1)
    return None


def check_guides(previous, today):
    """Re-read each guide and confirm its findings are still on the page.

    `previous` is last week's result. If a page can't be reached, last week's
    confirmed findings are kept, with the date they were last confirmed.
    """
    previous = previous or {}
    out = {}
    for g in GUIDES:
        old = previous.get(g["name"])
        try:
            markup = fetch_and_parse(g["url"], lambda data, charset: data.decode(charset, "replace"))
            text = to_text(markup)
            keep = [f for f in g["findings"] if re.search(f["check"], text, re.I)]
            gone = [f for f in g["findings"] if f not in keep]
            mod = _modified(markup)
            out[g["name"]] = {"checked": today, "modified": mod, "url": g["url"], "note": g.get("note"),
                              "findings": [{k: f[k] for k in ("factor", "stance", "outcome", "text")} for f in keep]}
            print("guide %s: %s of %s findings confirmed%s" % (
                g["name"], len(keep), len(g["findings"]), ", page updated %s" % mod if mod else ""))
            for f in gone:
                print("guide %s:   no longer on the page, so dropped: %s" % (g["name"], f["text"]))
            if old and old.get("modified") and mod and mod != old["modified"]:
                print("guide %s:   page has changed since last week, worth a re-read: %s" % (g["name"], g["url"]))
        except Exception as e:
            if old:
                out[g["name"]] = old
            print("guide %s: FAILED, %s%s" % (g["name"], str(e)[:120],
                  "; keeping what was confirmed on %s" % old["checked"] if old else "; left out until it can be read"))
    return out
