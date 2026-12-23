#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Build the LinkedIn trending-topics dashboard.

Pull the latest run straight from Apify and write a dated dashboard:

    export APIFY_TOKEN=apify_api_xxxxxxxx
    python build_dashboard.py --task my-linkedin-task --client "Client name"

Or rebuild from an export you already have on disk:

    python build_dashboard.py --file dataset_linkedin-posts-scraper-pro.json

For the "Algorithm watch" tab, add a second source with --algo-task (or
--algo-dataset / --algo-file) and its own --algo-history file. Leave it out and
the dashboard builds with just the one tab, as before.

Add --history data/history.json to merge each pull into an accumulating archive
before building, and --media data/media to keep a thumbnail of each post's
image, video still or carousel cover (LinkedIn's own links expire in 1-3 weeks). The scraper caps posts per profile, so a single run gives very
uneven history per voice; merging run after run fixes that over time.

The token is read from the environment and never written into the output, so
the HTML you send a client contains post data and nothing else.

To run the actor itself rather than read its last run, use --run-actor with the
actor id and pass the input JSON with --actor-input.
"""
import argparse
import json
import os
import pathlib
import shutil
import sys
from datetime import date, timedelta

import algo
import media
import sources
from prepare import post_key, prepare

HERE = pathlib.Path(__file__).resolve().parent
API = "https://api.apify.com/v2"


def fetch(path, params):
    """GET from the Apify API, turning HTTP errors into readable messages."""
    import urllib.error
    import urllib.parse
    import urllib.request

    url = API + path + "?" + urllib.parse.urlencode(params)
    shown = url.replace(params.get("token") or "\x00", "<token>")
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:400]
        hint = {
            401: "The token is wrong, or it has been revoked.",
            403: "The token is valid but lacks permission for this resource.",
            404: "Apify has nothing at that id. Check whether it is a task or an "
                 "actor, and that it has at least one SUCCEEDED run.\n"
                 "Run with --list-tasks to print the ids on this account.",
        }.get(e.code, "")
        sys.exit("\nApify returned %s for:\n  %s\n\n%s\n\n%s" % (e.code, shown, body, hint))
    except urllib.error.URLError as e:
        sys.exit("Could not reach the Apify API: %s" % e.reason)


def token():
    t = os.environ.get("APIFY_TOKEN")
    if not t:
        sys.exit("APIFY_TOKEN is not set. Export it first, or pass --file to build from a local export.")
    return t


def list_tasks():
    """Print the tasks and recent actor runs on this account, with their ids."""
    tok = token()
    tasks = fetch("/actor-tasks", {"token": tok, "limit": 100}).get("data", {}).get("items", [])
    print("\nTASKS  (use the id with --task)")
    if not tasks:
        print("  none on this account")
    for t in tasks:
        print("  %-20s %s" % (t.get("id"), t.get("name") or "?"))

    runs = fetch("/actor-runs", {"token": tok, "limit": 10, "desc": "true"}).get("data", {}).get("items", [])
    print("\nRECENT ACTOR RUNS  (use the dataset id with --dataset)")
    for r in runs:
        print("  %-10s started %s   dataset %s" % (
            r.get("status"), (r.get("startedAt") or "")[:16], r.get("defaultDatasetId")))
    print()


def from_task(task_id):
    """Items from the last successful run of a saved task."""
    return fetch(
        "/actor-tasks/%s/runs/last/dataset/items" % task_id,
        {"token": token(), "status": "SUCCEEDED", "clean": "true", "format": "json"},
    )


def from_dataset(dataset_id):
    return fetch(
        "/datasets/%s/items" % dataset_id,
        {"token": token(), "clean": "true", "format": "json"},
    )


def run_actor(actor_id, input_path):
    """Run the actor now and wait for it, then read its dataset."""
    import urllib.parse
    import urllib.request

    payload = json.load(open(input_path)) if input_path else {}
    url = "%s/acts/%s/run-sync-get-dataset-items?%s" % (
        API,
        actor_id.replace("/", "~"),
        urllib.parse.urlencode({"token": token(), "clean": "true", "format": "json"}),
    )
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
    )
    # run-sync has a five minute ceiling; for longer scrapes use a schedule
    # plus --task instead of running the actor inline.
    with urllib.request.urlopen(req, timeout=330) as r:
        return json.loads(r.read().decode("utf-8"))


def merge_history(raw, path, max_age_days=None):
    """Fold this pull into an accumulating archive, keyed on post id.

    Where a post is already held, the newer copy wins: engagement counts keep
    climbing after publication, so the later collection is the better figure.
    """
    store = {}
    p = pathlib.Path(path)
    if p.exists():
        for rec in json.loads(p.read_text(encoding="utf-8")):
            k = post_key(rec)
            if k:
                store[k] = rec

    before = len(store)
    added = updated = 0
    for rec in raw:
        k = post_key(rec)
        if not k:
            continue
        old = store.get(k)
        if old is None:
            store[k] = rec
            added += 1
        else:
            new_at = ((rec.get("_metadata") or {}).get("extracted_at")) or ""
            old_at = ((old.get("_metadata") or {}).get("extracted_at")) or ""
            if new_at >= old_at:
                store[k] = rec
                updated += 1

    records = sorted(store.values(), key=lambda r: r.get("posted_at") or "", reverse=True)

    if max_age_days:
        from datetime import datetime, timedelta, timezone

        cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).strftime("%Y-%m-%d")
        kept = [r for r in records if (r.get("posted_at") or "")[:10] >= cutoff]
        dropped = len(records) - len(kept)
        records = kept
        if dropped:
            print("history: dropped %s posts older than %s days" % (dropped, max_age_days))

    parent = p.parent
    if parent.exists() and not parent.is_dir():
        sys.exit(
            "Cannot write the history: '%s' already exists as a file, not a folder.\n"
            "Delete it from the repository and let the build create the folder, or "
            "point --history somewhere else." % parent
        )
    parent.mkdir(parents=True, exist_ok=True)
    if p.exists() and p.is_dir():
        sys.exit("--history points at a folder, not a file: %s" % p)
    p.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    print("history (%s): %s held (%s new, %s refreshed, was %s)" % (p.name, len(records), added, updated, before))
    return records


def build(raw, client, title, out_dir, media_dir=None, algo_src=None):
    # The Algorithm watch tab shows no pictures, so only the main posts need them.
    thumbs = media.update(raw, media_dir, post_key) if media_dir else {}
    data = prepare(raw, thumbs)
    if not data["posts"]:
        sys.exit("No usable posts in that dataset. Check the export has content and _metadata.source_url.")

    algo_data = None
    if algo_src and algo_src["raw"]:
        algo_data = algo.analyse(algo_src["raw"], algo_src["items"], algo_src["guides"], algo_src["asof"])
        algo_data["next"] = algo_src["next"]
        if not algo_data["posts"]:
            print("algorithm tab: no usable posts in that dataset, so the tab is left out")
            algo_data = None

    template = (HERE / "template.html").read_text(encoding="utf-8")
    blob = json.dumps(data, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")

    algo_blob = (json.dumps(algo_data, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
                 if algo_data else "null")
    html = (
        template.replace("__ALGO__", algo_blob)
        .replace("__DATA__", blob)
        .replace("__CLIENT__", client)
        .replace("__TITLE__", title)
        .replace("__W_COMMENTS__", str(data["weights"]["comments"]))
        .replace("__W_SHARES__", str(data["weights"]["shares"]))
    )

    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Thumbnails ship alongside the page; only the ones this build references.
    if thumbs:
        site_media = out_dir / "media"
        if site_media.exists():
            shutil.rmtree(site_media)
        site_media.mkdir()
        for name in set(thumbs.values()):
            src = pathlib.Path(media_dir) / name
            if src.is_file():
                shutil.copy2(src, site_media / name)

    slug = "".join(c if c.isalnum() else "-" for c in client.lower()).strip("-") or "dashboard"
    out = out_dir / ("%s-linkedin-signal-%s.html" % (slug, date.today().isoformat()))
    out.write_text(html, encoding="utf-8")
    # index.html so the same file serves as a hosted site root
    (out_dir / "index.html").write_text(html, encoding="utf-8")

    print("%s posts, %s tracked voices" % (len(data["posts"]), len(data["authors"])))
    if algo_data:
        rel = sum(1 for p in algo_data["posts"] if p["relevant"])
        print("algorithm tab: %s posts and stories from %s sources plus %s guides, %s about the algorithm"
              % (len(algo_data["posts"]), len(algo_data["experts"]), len(algo_data["guides"]), rel))
    print("written: %s (%.0f KB)" % (out, out.stat().st_size / 1024))
    return out


def read_json(path, default):
    p = pathlib.Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else default


def algo_sources(a, today=None):
    """Everything the Algorithm watch tab is built from, or None for no tab.

    The tab refreshes once a week, on the first build of the week (Monday, or
    the next build if Monday's fails). Between refreshes nothing on it moves:
    Apify isn't asked for anything, and newly collected stories wait. Deleting
    data/algo-state.json forces a refresh on the next build.
    """
    today = today or date.today()
    day = today.isoformat()
    monday = today - timedelta(days=today.weekday())
    due_next = (monday + timedelta(days=7)).isoformat()

    given = [x for x in (a.algo_file, a.algo_task, a.algo_dataset) if x is not None]
    if not given and not a.algo_history:
        return None

    folder = pathlib.Path(a.algo_history).parent if a.algo_history else None
    state_path = folder / "algo-state.json" if folder else None
    state = read_json(state_path, {}) if folder else {}
    due = bool(a.algo_refresh_now or a.algo_file or not state.get("refreshed")
               or state["refreshed"] < monday.isoformat())

    # Feeds are read on every build: some only hold two days of stories.
    items = sources.collect_feeds(folder / "algo-feeds.json", day, topic_pages=due,
                                  max_age_days=a.max_age_days) if folder else []
    held = read_json(a.algo_history, []) if a.algo_history else []

    if not due:
        print("algorithm tab: refreshed %s, next due %s, so Apify not called" % (state["refreshed"], due_next))
        return {"raw": held, "items": items, "guides": state.get("guides"),
                "asof": state["refreshed"], "next": due_next}

    pulled = None
    try:
        if a.algo_file:
            pulled = read_json(a.algo_file, None)
        elif a.algo_task and a.algo_task.strip():
            pulled = from_task(a.algo_task.strip())
        elif a.algo_dataset and a.algo_dataset.strip():
            pulled = from_dataset(a.algo_dataset.strip())
        elif given:
            print("algorithm tab: no task id given (is APIFY_TASK_ID_ALGO set?)")
    except (SystemExit, Exception) as e:      # never take the main tab down with it
        print("algorithm tab: could not read its Apify task. %s" % str(e).strip())
    if isinstance(pulled, dict):
        pulled = pulled.get("items", [])

    if not pulled:
        if held and state.get("refreshed"):
            print("algorithm tab: keeping the version from %s, will try again next build" % state["refreshed"])
            return {"raw": held, "items": items, "guides": state.get("guides"),
                    "asof": state["refreshed"], "next": day}
        print("algorithm tab: nothing to show yet, so building without it")
        return None

    print("algorithm tab: weekly refresh, pulled %s records" % len(pulled))
    newest = max(((r.get("_metadata") or {}).get("extracted_at") or "")[:10] for r in pulled)
    if newest and newest < (today - timedelta(days=7)).isoformat():
        print("algorithm tab: WARNING, the last Apify run was %s. Check the task's schedule is still on." % newest)
    raw = merge_history(pulled, a.algo_history, a.max_age_days) if a.algo_history else pulled
    guides = sources.check_guides(state.get("guides"), day) if folder else {}
    if state_path:
        state_path.write_text(json.dumps({"refreshed": day, "guides": guides}, ensure_ascii=False, indent=1),
                              encoding="utf-8")
    return {"raw": raw, "items": items, "guides": guides, "asof": day, "next": due_next}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--task", help="Apify task id — reads its last successful run")
    src.add_argument("--dataset", help="Apify dataset id")
    src.add_argument("--run-actor", help="actor id to run now, e.g. user~linkedin-posts-scraper-pro")
    src.add_argument("--file", help="local Apify export (JSON array)")
    src.add_argument("--list-tasks", action="store_true",
                     help="print the task and dataset ids on this account, then exit")
    src.add_argument("--check-sources", action="store_true",
                     help="test that the news feeds and guides can be read, then exit")
    ap.add_argument("--actor-input", help="JSON file of actor input, used with --run-actor")
    ap.add_argument("--history", help="JSON archive to merge this pull into, then build from")
    ap.add_argument("--max-age-days", type=int, help="drop archived posts older than this")
    ap.add_argument("--media", help="folder to keep post thumbnails in, e.g. data/media (needs ffmpeg)")
    ap.add_argument("--algo-task", help="Apify task id for the Algorithm watch tab")
    ap.add_argument("--algo-dataset", help="Apify dataset id for the Algorithm watch tab")
    ap.add_argument("--algo-file", help="local export for the Algorithm watch tab")
    ap.add_argument("--algo-history", help="JSON archive for the Algorithm watch tab, e.g. data/algo-history.json")
    ap.add_argument("--algo-refresh-now", action="store_true",
                    help="refresh the Algorithm watch tab today instead of waiting for Monday")
    ap.add_argument("--client", default="Client", help="name shown above the title")
    ap.add_argument("--title", default="LinkedIn signal board", help="dashboard title")
    ap.add_argument("--out", default="out", help="output directory")
    a = ap.parse_args()

    if a.list_tasks:
        list_tasks()
        return
    if a.check_sources:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            sources.collect_feeds(pathlib.Path(tmp) / "feeds.json", date.today().isoformat(), topic_pages=True)
        sources.check_guides({}, date.today().isoformat())
        return

    for name, value in (("--task", a.task), ("--dataset", a.dataset), ("--run-actor", a.run_actor)):
        if value is not None and not value.strip():
            sys.exit("%s was passed but empty. In GitHub Actions that means the matching "
                     "repository variable is missing or misspelled \u2014 check the Variables "
                     "tab, not Secrets." % name)

    if a.file:
        raw = json.load(open(a.file, encoding="utf-8"))
    elif a.task:
        raw = from_task(a.task.strip())
    elif a.dataset:
        raw = from_dataset(a.dataset.strip())
    else:
        raw = run_actor(a.run_actor, a.actor_input)

    if isinstance(raw, dict):
        raw = raw.get("items", [])
    print("pulled %s records" % len(raw))

    if a.history:
        raw = merge_history(raw, a.history, a.max_age_days)

    build(raw, a.client, a.title, a.out, a.media, algo_sources(a))


if __name__ == "__main__":
    main()
