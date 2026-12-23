# -*- coding: utf-8 -*-
"""
Analysis for the "Algorithm watch" tab.

Reads posts from a watchlist of LinkedIn algorithm experts, plus the extra
sources in sources.py, and works out:

  * which posts are actually about the algorithm (many aren't: holidays,
    dogs, AI model news), so the rest can be set aside
  * which tactics each post discusses, and whether the author says that
    tactic HELPS reach, HURTS it, MATTERS LESS than people claim, or is MIXED
  * the sentences that carry numbers ("5+ images reach 1.44x"), as evidence
  * what people are noticing on the platform (falling reach, shadow bans,
    new features), with who spotted it first

Everything is keyword and sentence based: no AI model, no API key, no cost.
It is good at finding claims and the direction they point. It can misread
sarcasm or a quoted myth, which is why the dashboard always shows the
sentence it based a call on.

Edit FACTORS and CHANGES to tune it. Terms are case-insensitive regex
fragments matched on word boundaries.
"""
import collections
import re
import unicodedata

from prepare import tracked_authors

# --------------------------------------------------------------------------
# What to look for
# --------------------------------------------------------------------------

# kind "lever": something you choose to do; posts take a side on it.
# kind "watch": something people are noticing; no side, just who reports it.
FACTORS = {
    # ---- levers -----------------------------------------------------------
    "ai_writing": ("AI-written posts", "lever", [
        r"ai[- ]written", r"written (?:by|with) ai", r"ai[- ]generated posts?", r"ai posts?",
        r"ai content", r"ai slop", r"slopaganda", r"ai[- ]assisted", r"copied (?:straight )?from an? ai",
        r"ai detector", r"pangram", r"em dash(?:es)?", r"seems like ai",
        r"(?:fully|completely|mostly) ai", r"use ai to write"]),
    "ai_comments": ("AI comments and comment bots", "lever", [
        r"comment bots?", r"ai[- ]generated comments?", r"ai comments?", r"comment slop",
        r"engagement pods?", r"automated comments?", r"(?:came|come) from the same machine"]),
    "frequency": ("How often you post", "lever", [
        r"posting frequency", r"(?:once|twice) a day", r"\d+(?:-\d+)?x a day", r"times a (?:day|week)",
        r"posts? a week", r"posts? per (?:day|week)", r"one-post weeks?", r"\d+ hours apart",
        r"post(?:ing)? (?:daily|every day)", r"\d+ or more posts", r"\d+ to \d+ posts"]),
    "links": ("Links in posts", "lever", [
        r"links? in (?:your|the|a) post", r"links? in posts", r"external links?", r"in-body links?",
        r"outbound links?", r"add(?:ing)? (?:a )?links?", r"includ(?:e|es|ing) a link", r"link preview", r"links? in (?:the )?(?:first )?comments?",
        r"posts with links", r"posts without links"]),
    "hooks": ("Hooks and opening lines", "lever", [
        r"hooks?", r"first line", r"opening (?:line|sentence)", r"see[- ]more", r"first two lines"]),
    "images": ("Images and photos", "lever", [
        r"\d+ or more (?:images|photos)", r"(?:single|one|horizontal|vertical|square) image",
        r"images? posts?", r"photo posts?", r"multi-image", r"skip the square", r"images? as a set"]),
    "video": ("Video", "lever", [
        r"video posts?", r"(?:horizontal|vertical) video", r"videos? reach", r"watch time",
        r"watched longer", r"video (?:reach|performance)", r"post(?:ing)? videos?"]),
    "documents": ("Documents and carousels", "lever", [
        r"carousels?", r"documents? (?:posts?|of \d)", r"pdf posts?", r"\d+ to \d+ pages", r"\d+-page (?:documents?|carousels?)"]),
    "polls": ("Polls", "lever", [r"polls?"]),
    "reposts": ("Reposts and reshares", "lever", [r"reposts?", r"reshares?", r"resharing", r"reposting"]),
    "saves_sends": ("Saves and sends", "lever", [
        r"saves", r"sends", r"one save", r"one send", r"\d+\+? saves", r"saved posts?"]),
    "commenting": ("Commenting on others' posts", "lever", [
        r"commenting", r"comment on (?:others|other people|a prospect|their|someone)", r"left a comment", r"leave a comment", r"comment frameworks?",
        ]),
    "replying": ("Replying to your own comments", "lever", [
        r"reply(?:ing)? to (?:every |all |your |the )?comments?", r"repl(?:y|ies|ying) to (?:every|each) comment"]),
    "questions": ("Asking a question", "lever", [
        r"ask(?:ing|s)? a question", r"includ(?:e|es|ed|ing) a question", r"question-led", r"end(?:ing|s)? with a question"]),
    "own_words": ("Posting in your own words", "lever", [
        r"company-curated", r"employee-generated", r"ready-made (?:company )?content", r"edit(?:ing)? the caption"]),
    "personal": ("Personal stories vs expert content", "lever", [
        r"personal (?:stories|story|posts?|content)", r"reflections?", r"lived experience",
        r"expert posts?", r"conversion posts?", r"authority (?:posts?|content)", r"content pillars?"]),
    "timing": ("Timing and holidays", "lever", [
        r"time of day", r"best time to post", r"christmas week", r"new year week", r"over the holidays",
        r"holiday (?:weeks?|period|posting|schedule)", r"summer weeks",
        r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)s?(?:[- ]morning)? (?:reached|posts?)",
        r"(?:morning|evening) posts?", r"post(?:ing)? at \d"]),
    "deleting": ("Deleting and editing posts", "lever", [
        r"delet(?:e|es|ed|ing) (?:a |the |your |my )?posts?", r"hit delete", r"delete button",
        r"edit(?:ing)? (?:a |your )?post", r"edits? after"]),
    "pages_people": ("Company Pages vs people", "lever", [
        r"company pages?", r"pages \+ people", r"employee advocacy", r"activate (?:your )?employees",
        r"employees? (?:posting|on linkedin)", r"power of two"]),
    "newsletters": ("Newsletters and articles", "lever", [
        r"linkedin newsletters?", r"newsletter editions?", r"pulse articles?", r"linkedin \(pulse\) articles?",
        r"linkedin articles?", r"write an article"]),
    "ads": ("Ads and boosting", "lever", [
        r"boost button", r"boost(?:ing|ed)? (?:a |your |the |company )?posts?", r"thought leader ads?", r"linkedin ads", r"donation button"]),
    "profile": ("Profile and headline", "lever", [
        r"(?:your|linkedin|profile) headlines?", r"headline formula", r"in the headline",
        r"profile optimi[sz]ation", r"about section"]),
    # ---- watch ------------------------------------------------------------
    "reach_decline": ("Falling reach", "watch", [
        r"reach (?:fell|falls|fallen|falling|dropped|drops|declin\w*|down)", r"lost [\d.,]+% of (?:their|your|my) reach",
        r"fewer people see", r"low reach", r"reach down the drain", r"impressions (?:down|dropped|fell)",
        r"lower reach", r"reach (?:is|was) (?:down|lower)", r"reach (?:per post )?(?:is )?down",
        r"lost [\d.,]+% (?:of (?:their|your|my) )?reach"]),
    "shadow": ("Shadow bans and reach caps", "watch", [
        r"shadow[- ]?ban\w*", r"not eligible for broader distribution", r"capped at", r"throttl\w*",
        r"suppressed (?:reach|posts?|content)", r"(?:content|post|account|reach) is restricted",
        r"post is down", r"died (?:just )?below", r"same number"]),
    "relevance": ("How the feed ranks posts", "watch", [
        r"relevance", r"professional context", r"topic authority", r"credibility scores?",
        r"inferred credibility", r"expertise", r"ranking (?:posts|changes?)", r"ranks? posts",
        r"who sees your content", r"decides? who sees", r"360 ?brew", r"how the feed works"]),
    "aeo": ("Showing up in AI search", "watch", [
        r"aeo", r"answer engines?", r"ai search", r"ai overviews?", r"ai visibility", r"\bgeo\b",
        r"ai to cite", r"cited by ai", r"ai mode", r"llm visibility"]),
}

# New or changed platform features people report. A post counts as reporting
# one if it names the feature and talks about it changing.
CHANGES = {
    "data_export": ("Connections data export trimmed", [
        r"data (?:exports?|download|archive)", r"connections? exports?", r"connections\.csv",
        r"download your data", r"complete (?:linkedin )?(?:data )?archive", r"export (?:my|your) connections", r"personal data access"]),
    "influences": ("Influences profile section", [r"influences"]),
    "comment_filter": ("\u201cIn network\u201d comment filter", [r"comment filter", r"in network"]),
    "feed_controls": ("Hide and unfollow controls", [r"hide posts by", r"hide (?:someone'?s )?posts", r"unfollow"]),
    "composer": ("Composer: bold text and previews", [r"bold text", r"feed previews?", r"composer"]),
    "business_card": ("Digital business card", [r"business card"]),
    "voice_notes": ("Voice notes", [r"voice notes?"]),
    "slop_button": ("\u201cSeems like AI slop\u201d button", [r"seems like ai slop"]),
    "comment_crackdown": ("Crackdown on AI comments", [
        r"cracks? down on ai", r"crackdown on ai", r"cracking down on ai"]),
    "premium_pages": ("Premium Company Page plans", [r"premium company pages?"]),
    "feed_model": ("New content recommendation model", [
        r"content recommendation system", r"profile relevance", r"llm-based feed"]),
    "monetisation": ("Creator monetisation tools", [r"moneti[sz]ation tab"]),
    "events": ("Event recordings and forms", [r"registration forms?", r"live recording", r"event (?:hosts?|viewers|management tools)"]),
}
CHANGE_WORDS = re.compile(
    r"\b(?:new|now|rolling out|rolled out|launch\w*|removed|removing|no longer|introduc\w*|arrived|"
    r"disappeared|going away|changing|changed|update[ds]?|available|coming|stripp\w*|exclud\w*|losing)\b", re.I)

# Posts must clear this before their claims count: it keeps holiday snaps and
# AI model news out of the analysis.
CONTEXT = re.compile(
    r"\b(?:algorithm|algo|reach|impressions?|feed|engagement|distribution|visibility|views|"
    r"followers|creators?|ranking|ranked|shadow\w*|posts? (?:get|got|reach)|reactions|"
    r"viral|aeo|answer engines?|ai search)\b", re.I)
ON_PLATFORM = re.compile(r"\b(?:linkedin|feed|algorithm|posts?|posting|creators?)\b", re.I)

# --------------------------------------------------------------------------
# Reading direction
# --------------------------------------------------------------------------
HURTS = re.compile(
    r"\bpenal\w*|\bpunish\w*|\bkill\w*|\bhurts?\b|\bharm\w*|\bdrops?\b|\bdropped\b|\blower\b|(?<!or )\bfewer\b|"
    r"\bless (?:reach|engagement|than)\b|\bloses?\b|\blost\b|\bdeclin\w*|\btank\w*|\bsuppress\w*|"
    r"\bthrottl\w*|\blimit(?:s|ed|ing)? (?:your )?reach\b|\bcrack(?:s|ed|ing)? down\b|\bcrackdown\b|\bcosts? (?:you|more)\b|\bworse\b|\breduc\w*|\bfalls?\b|\bdown \d|"
    r"[\u2212-]\s?\d+(?:\.\d+)?\s?%|\b0\.\d+x\b|\bdonation\b|\bdon'?t press\b|\bwaste\w*", re.I)
HELPS = re.compile(
    r"\bboost(?:s|ed)?\b|\bfurther\b|\bmore (?:reach|engagement|impressions|people|views)\b|\bhigher\b|"
    r"\bmore (?:reactions|comments|clicks)\b|\bincreas\w*|\boutperform\w*|\breward\w*|\bfavou?r\w*|\blifts?\b|\bgains?\b|\bbeats?\b|"
    r"\bgrow\w*|\+\s?\d+(?:\.\d+)?\s?%|(?<![\d.])(?:[1-9]\d*(?:\.\d+)?)x\b(?!\s*fewer)|\btwice as many\b|\badds? \d|"
    r"\bconvert\w*|\bpipeline\b|\bpays off\b|\bworks? (?:well|better)\b|\bbetter (?:approach|way)\b", re.I)
MILD = re.compile(
    r"\bmyth\w*|\boverblown\b|\boverrated\b|\bnot as bad\b|\bfar from\b|\bisn'?t a rule\b|\bnot a rule\b|"
    r"\b(?:doesn'?t|does not|didn'?t|did not) (?:matter|do worse|hurt|make (?:a|any) difference)\b|"
    r"\b(?:won'?t|doesn'?t|does not|isn'?t|not) penali[sz]\w*|"
    r"\bno (?:real )?difference\b|\b1\.00x\b|\bpanic\w*|\bexaggerat\w*|\bpeople claim\b|\bnot zero\b|"
    r"\b(?:wasn'?t|weren'?t) punished\b|\bcatastrophic\b|\bnot the problem\b", re.I)
NUMBER = re.compile(r"[\u2212+-]?\d+(?:[.,]\d+)?\s?(?:%|x\b)|\b\d+(?:\.\d+)? times\b", re.I)

STANCE_ORDER = ["hurts", "helps", "mild", "mixed", "mention"]


def _norm(text):
    # LinkedIn "bold" is Unicode maths letters; NFKC turns it back into ASCII.
    text = unicodedata.normalize("NFKC", text or "")
    return text.replace("\u2019", "'").replace("\u2018", "'")


def _compile(terms):
    return re.compile(r"(?<![\w-])(?:" + "|".join(terms) + r")(?![\w])", re.I)


# How each verdict reads as an action point on the leaderboard. Anything
# missing falls back to a generic line built from the tactic's label.
SAY = {
    "ai_writing":  {"hurts": "Avoid AI-written posts", "helps": "AI-written posts can hold their own",
                    "mild": "Don't panic about using AI to help you write", "mixed": "Use AI for polish, not whole posts"},
    "ai_comments": {"hurts": "Avoid AI and bot comments", "mild": "AI comments matter less than people think",
                    "mixed": "Use AI on comments sparingly"},
    "frequency":   {"helps": "Post more than once a week", "hurts": "Don't post too often",
                    "mild": "Don't worry too much about how often you post",
                    "mixed": "Posting more grows total reach, but each post reaches fewer people"},
    "links":       {"hurts": "Keep links out of the post", "helps": "Links in posts can work",
                    "mild": "Links cost less reach than people think",
                    "mixed": "Use links when the click matters more than the reach"},
    "images":      {"helps": "Post several images together, not one", "hurts": "Image posts are losing reach",
                    "mixed": "Match the image format to the goal"},
    "video":       {"helps": "Use video to lift reach", "hurts": "Video is underperforming",
                    "mixed": "Video can work, depending on format"},
    "documents":   {"helps": "Use document and carousel posts", "hurts": "Go easy on carousels",
                    "mixed": "Carousels can work, depending on length and format"},
    "polls":       {"helps": "Polls boost reach", "hurts": "Skip polls"},
    "reposts":     {"helps": "Reposts help you reach new people", "hurts": "Don't rely on reposts for reach",
                    "mixed": "Reposts reach new people, but less than your own posts"},
    "saves_sends": {"helps": "Write posts people want to save and send"},
    "commenting":  {"helps": "Comment on other people's posts", "hurts": "Commenting on others isn't paying off"},
    "replying":    {"helps": "Reply to the comments on your posts"},
    "questions":   {"helps": "Ask a question to get people commenting"},
    "own_words":   {"helps": "Get people posting in their own words, not sharing ready-made content"},
    "personal":    {"helps": "Personal stories boost reach", "hurts": "Expert content beats personal stories",
                    "mixed": "Mix personal stories with expert posts"},
    "deleting":    {"hurts": "Don't delete and repost a post that's flopping", "helps": "Reposting a flop can rescue it"},
    "newsletters": {"helps": "Use a LinkedIn newsletter, not one-off articles", "hurts": "Newsletters aren't worth it for reach"},
    "ads":         {"helps": "Paid boosts can pay off", "hurts": "Don't use the Boost button",
                    "mixed": "Thought Leader Ads beat boosting"},
}


# Topics where "does it help or hurt?" isn't the question: people say hooks or
# timing MATTER, not that using them hurts. These show who's discussing them.
FIXED_OUTCOME = {"ads": "value for money"}
NO_STANCE = {"hooks", "timing", "profile", "pages_people"}

FACTOR_RX = {k: _compile(v[2]) for k, v in FACTORS.items()}
CHANGE_RX = {k: _compile(v[1]) for k, v in CHANGES.items()}

_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\u201c])|\n+|\s*[\u2022\u00b7\u25aa\u25cf\u2192]\s*")


def sentences(text):
    out = []
    for s in _SPLIT.split(text):
        s = re.sub(r"\s+", " ", s).strip(" -\u2013\u2014")
        if len(s) > 2:
            out.append(s)
    return out


def _window(sents, i, budget=160, max_extra=4, own_rx=None):
    """The sentence plus the short ones straight after it, up to a length budget.
    Claims often run "I post 5x a day. Few comments. But hundreds convert."
    Stops at a long sentence or one that names a different tactic."""
    parts = [sents[i]]
    if len(sents[i]) > 140:
        return parts
    j = i + 1
    while j < len(sents) and j - i <= max_extra and sum(len(p) for p in parts) < budget:
        nxt = sents[j]
        if len(nxt) > 110 or any(rx.search(nxt) for k, rx in FACTOR_RX.items() if rx is not own_rx):
            parts.append(nxt) if len(nxt) <= 160 and not any(
                rx.search(nxt) for rx in FACTOR_RX.values() if rx is not own_rx) else None
            break
        parts.append(nxt)
        j += 1
    return parts


NEGATED = re.compile(r"\b(?:without|no|lack(?:ing)? of|missing)\b[^.]{0,40}$", re.I)


def stance_of(text, rx=None):
    flip = False
    if rx is not None:
        m0 = rx.search(text)
        if m0 and NEGATED.search(text[:m0.start()]):
            flip = True
        text = rx.sub(" ", text)
    h, g, m = bool(HURTS.search(text)), bool(HELPS.search(text)), bool(MILD.search(text))
    if flip:
        h, g = g, h
    if m:
        return "mild"
    if h and g:
        return "mixed"
    if h:
        return "hurts"
    if g:
        return "helps"
    return None


def _combine(stances):
    """A post's overall line on a tactic: the call most of its sentences make."""
    c = collections.Counter(x for x in stances if x)
    if not c:
        return "mention"
    # Myth-busting is usually the point of the post, so it carries extra weight.
    c["mild"] *= 2
    if c["hurts"] and c["helps"] and abs(c["hurts"] - c["helps"]) <= 1:
        c["mixed"] += min(c["hurts"], c["helps"])
    top = max(c.values())
    for st in ("mild", "mixed", "hurts", "helps"):   # tie-break order
        if c[st] == top:
            return st


def read_post(text):
    """Returns (relevant, {factor: (stance, [claim sentences])}, [changes])."""
    text = _norm(text)
    sents = sentences(text)
    context_hits = {m.group(0).lower() for m in CONTEXT.finditer(text)}
    any_factor = any(rx.search(text) for rx in FACTOR_RX.values())
    # About the algorithm if it talks in reach/feed terms, or names a tactic and
    # says anything at all about how it performs.
    relevant = bool(ON_PLATFORM.search(text)) and bool(len(context_hits) >= 2 or "algorithm" in context_hits
                    or (any_factor and (context_hits or HURTS.search(text) or HELPS.search(text)
                                        or MILD.search(text))))

    found = {}
    if relevant:
        for k, rx in FACTOR_RX.items():
            stances, claims, first = [], [], None
            for i, s in enumerate(sents):
                if not rx.search(s):
                    continue
                win = _window(sents, i, own_rx=rx)
                # Direction from the sentence itself if it has one, else the
                # window; a "less than people claim" anywhere nearby wins.
                joined = " ".join(win)
                st = ("mild" if MILD.search(rx.sub(" ", joined)) else None) or stance_of(s, rx) or stance_of(joined, rx)
                stances.append(st)
                for wi, c in enumerate(win):
                    if NUMBER.search(c) or (MILD.search(c) and wi == 0):
                        # Carry on into short follow-ups ("Not zero. But far from
                        # catastrophic."), which is often where the point is.
                        text = c
                        # "They reach 27% further..." needs the sentence before it.
                        before = sents[i + wi - 1] if i + wi > 0 else ""
                        if before and re.match(r"(?:they|it|this|these|those)\b", c, re.I) and len(before) + len(c) < 280:
                            text = before + " " + c
                        for nxt in win[wi + 1:]:
                            continues = (len(nxt) <= 25 or re.match(
                                r"(?:not|but|and|so|yet|still|even|only|though|which|that)\b", nxt, re.I))
                            if (len(nxt) > 70 or len(text) + len(nxt) > 260 or NUMBER.search(nxt)
                                    or not continues or not re.search(r"[.!?\"\u201d]$", nxt)):
                                break
                            text += " " + nxt
                        text = text[:300]
                        longer = [ci for ci, x in enumerate(claims) if x in text]
                        if longer:
                            claims[longer[0]] = text          # same claim, now with its follow-up
                        elif not any(text in x for x in claims) and len(claims) < 4:
                            claims.append(text)
                if first is None:
                    first = s[:280]
            if stances:
                if not claims and first:
                    claims = [first]
                # Myth-busting lines first, then lines that carry a direction.
                claims.sort(key=lambda c: (not MILD.search(c), not (HURTS.search(c) or HELPS.search(c))))
                claims = claims[:3]
                st = "mention" if (FACTORS[k][1] == "watch" or k in NO_STANCE) else _combine(stances)
                found[k] = (st, claims)

    changes = []
    if CHANGE_WORDS.search(text) and re.search(r"linkedin", text, re.I):
        changes = [k for k, rx in CHANGE_RX.items() if any(rx.search(s) for s in sents)]
    return relevant, found, changes


def _lead(text, rx=None):
    """First sentence that names the thing, for the 'spotted' list."""
    for s in sentences(_norm(text)):
        if rx is None or rx.search(s):
            return s[:240]
    return ""


# What a claim is measured in. A tactic that gets more DM replies hasn't been
# shown to boost reach, so the leaderboard says which one it is.
OUTCOMES = [
    ("reach", re.compile(r"\breach\w*|\bimpressions?\b|\bviews\b", re.I)),
    ("DM replies", re.compile(r"\bDMs?\b|\breply rates?\b", re.I)),
    ("AI citations", re.compile(r"\bcitations?\b|\bcited\b", re.I)),
    ("clicks", re.compile(r"\bclicks?\b|\bconver(?:t|sion)\w*", re.I)),
    ("engagement", re.compile(r"\bengag\w*|\breactions?\b|\binteractions?\b|\bcomments?\b", re.I)),
]


def outcome_of(claims):
    """What the claim is measured in, or None if its sentences don't say."""
    for text in claims:
        for name, rx in OUTCOMES:
            if rx.search(text):
                return name
    return None


def _voice(text, names):
    """Whose finding a news story is reporting, if it's a source already
    followed. Stops "Buffer" and "a story about Buffer" counting as two."""
    for n in names:
        if re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", text):
            return n
    return None


def _entry(author, day, url, full, relevant, found, changes):
    return {
        "author": author, "date": day, "url": url, "relevant": relevant,
        "f": [[fk, st, cl, FIXED_OUTCOME.get(fk) or outcome_of(cl)] for fk, (st, cl) in found.items()],
        "ch": changes,
        "ch_lead": {c: _lead(full, CHANGE_RX[c]) for c in changes},
    }


def analyse(raw, items=None, guides=None, asof=None):
    """raw: experts' LinkedIn posts. items: stories and blog posts from
    sources.collect_feeds. guides: result of sources.check_guides. asof: date
    of the last weekly refresh; anything newer waits for the next one."""
    if asof:
        raw = [p for p in raw if (p.get("posted_at") or "")[:10] <= asof]
        items = [x for x in items or [] if x.get("first_seen", x["date"]) <= asof]
    profiles = tracked_authors(raw)
    experts, posts = {}, []

    for p in raw:
        url = (p.get("_metadata") or {}).get("source_url") or ""
        author = profiles.get(url) or p.get("author_name")
        if not author:
            continue
        official = bool(re.search(r"linkedin\.com/(?:company|showcase)/linkedin", url, re.I))
        content = (p.get("content") or "").strip()
        art = p.get("article") or {}
        doc = p.get("doc") or {}
        full = " ".join(x for x in [content, art.get("title"), art.get("description"), doc.get("title")] if x)
        if not full.strip():
            continue

        relevant, found, changes = read_post(full)
        posts.append(_entry(author, (p.get("posted_at") or "")[:10], p.get("post_url"),
                            full, relevant, found, changes))
        ex = experts.setdefault(author, {"name": author, "kind": "expert", "official": official, "dates": []})
        ex["dates"].append(posts[-1]["date"])

    known = [g for g in (guides or {})] + list(experts)
    for x in items or []:
        # A full stop after the headline keeps it a sentence of its own.
        title = x["title"].rstrip()
        full = title + ("" if title[-1:] in ".!?" else ".") + "\n" + (x.get("text") or "")
        relevant, found, changes = read_post(full)
        post = _entry(x["source"], x["date"], x["url"], full, relevant, found, changes)
        post["feed"] = 1
        if x["kind"] == "publication":
            voice = _voice(full, known)
            if voice:
                post["voice"] = voice
        posts.append(post)
        ex = experts.setdefault(x["source"], {"name": x["source"], "kind": x["kind"], "official": False, "dates": []})
        ex["dates"].append(x["date"])

    posts.sort(key=lambda x: x["date"], reverse=True)
    exp_list = []
    for name in sorted(experts, key=lambda n: (experts[n]["kind"] != "expert", experts[n]["official"],
                                               -len(experts[n]["dates"]), n)):
        ex = experts[name]
        ds = sorted(ex.pop("dates"))
        ex.update({"posts": len(ds), "from": ds[0], "to": ds[-1]})
        exp_list.append(ex)

    return {
        "experts": exp_list,
        "factors": [{"key": k, "label": v[0], "kind": v[1], "stance": k not in NO_STANCE,
                     "say": SAY.get(k, {})} for k, v in FACTORS.items()],
        "changes": [{"key": k, "label": v[0]} for k, v in CHANGES.items()],
        "posts": posts,
        "guides": [dict(g, name=n) for n, g in (guides or {}).items()],
        "asof": asof or (posts[0]["date"] if posts else ""),
    }
