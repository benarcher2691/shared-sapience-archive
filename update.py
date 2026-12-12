#!/usr/bin/env python3
"""Incremental updater for the SharedSapience channel report.

Usage:
    python3 update.py [--yt-dlp /path/to/yt-dlp]
    python3 update.py --refetch VIDEO_ID [VIDEO_ID ...]
    python3 update.py --refetch reconstructed

What it does:
 1. Fetches the current video list for https://www.youtube.com/@SharedSapience/videos
 2. Diffs against the video IDs already written up in REPORT.md
 3. Downloads metadata for any NEW videos into data/meta/ (reusing the cache
    in data/meta/ for videos whose metadata was already fetched)
 4. Appends stub entries for the new videos to PENDING.md

The diff is against REPORT.md, not the metadata cache, so a video that was
fetched but never summarized still counts as new and gets re-stubbed. Diffing
against data/meta/ used to hide those: the cache said "known" while the report
was a video behind, and the script reported "up to date".

After running it, ask Claude (or write by hand) to turn the PENDING.md stubs
into summaries in REPORT.md, then delete PENDING.md. Nothing in REPORT.md is
ever touched by this script, so manual edits are safe.

--refetch re-downloads metadata for videos already in the cache, overwriting
their JSON. It skips the channel diff and never writes PENDING.md, so it is
safe to run against videos already summarized in REPORT.md. Use it when
yt-dlp was bot-blocked and a cache file was reconstructed by hand: pass the
literal word `reconstructed` to retry every such file at once.

Only stdlib is used; the single external tool is yt-dlp.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

CHANNEL_URL = "https://www.youtube.com/@SharedSapience/videos"
ROOT = Path(__file__).resolve().parent
META_DIR = ROOT / "data" / "meta"
PENDING = ROOT / "PENDING.md"
REPORT = ROOT / "REPORT.md"
VIDEO_ID_RE = re.compile(r"watch\?v=([A-Za-z0-9_-]+)")
FIELDS = ["id", "title", "upload_date", "duration", "description", "tags", "view_count"]
# YouTube blocks anonymous web-client metadata requests; the android client works.
EXTRACTOR_ARGS = "youtube:player_client=android"


def find_yt_dlp(explicit: str | None) -> str:
    candidates = [explicit] if explicit else []
    candidates += ["yt-dlp", str(ROOT / "venv" / "bin" / "yt-dlp")]
    for c in candidates:
        if c and shutil.which(c):
            return c
    sys.exit("yt-dlp not found. Install it (e.g. `brew install yt-dlp` or "
             "`python3 -m venv venv && venv/bin/pip install yt-dlp`) or pass --yt-dlp PATH.")


def list_channel_ids(yt_dlp: str) -> list[str]:
    out = subprocess.run(
        [yt_dlp, "--flat-playlist", "--print", "%(id)s", CHANNEL_URL],
        capture_output=True, text=True, check=True,
    ).stdout
    return [line.strip() for line in out.splitlines() if line.strip()]


def fetch_meta(yt_dlp: str, video_id: str) -> dict:
    out = subprocess.run(
        [yt_dlp, "--skip-download", "--no-warnings",
         # Metadata only: don't fail when YouTube offers this client no
         # downloadable format ("Requested format is not available").
         "--ignore-no-formats-error",
         "--extractor-args", EXTRACTOR_ARGS,
         "-J", f"https://www.youtube.com/watch?v={video_id}"],
        capture_output=True, text=True, check=True,
    ).stdout
    full = json.loads(out)
    return {k: full.get(k) for k in FIELDS}


def write_meta(meta: dict) -> None:
    (META_DIR / f"{meta['id']}.json").write_text(json.dumps(meta, indent=1))


# Hand-reconstructed cache files start their description with this marker.
RECONSTRUCTED_MARKER = "NOTE: metadata reconstructed"


def reconstructed_ids() -> list[str]:
    found = []
    for p in sorted(META_DIR.glob("*.json")):
        try:
            desc = json.loads(p.read_text()).get("description") or ""
        except (json.JSONDecodeError, OSError):
            continue
        if desc.lstrip().startswith(RECONSTRUCTED_MARKER):
            found.append(p.stem)
    return found


def refetch(yt_dlp: str, ids: list[str]) -> None:
    if ids == ["reconstructed"]:
        ids = reconstructed_ids()
        if not ids:
            print("No hand-reconstructed cache files found; nothing to refetch.")
            return
        print(f"Found {len(ids)} hand-reconstructed file(s): {', '.join(ids)}")

    ok = 0
    for vid in ids:
        path = META_DIR / f"{vid}.json"
        if not path.exists():
            print(f"  SKIP {vid}: not in the cache (use a plain run to add new videos)")
            continue
        print(f"  refetching {vid} ...")
        try:
            meta = fetch_meta(yt_dlp, vid)
        except subprocess.CalledProcessError as e:
            print(f"  FAILED {vid}: {e.stderr.strip().splitlines()[-1] if e.stderr else e}")
            continue
        # Never trade a usable cache file for an empty fetch.
        if not (meta.get("title") and meta.get("description")):
            print(f"  SKIP {vid}: fetch returned no title/description; kept existing file")
            continue
        write_meta(meta)
        ok += 1
        print(f"  wrote {path.relative_to(ROOT)} ({len(meta['description'])} chars)")

    print(f"\nRefetched {ok} of {len(ids)} video(s). REPORT.md was not touched.")
    if ok:
        print("If a summary was written from reconstructed metadata, re-check it "
              "against the real description.")


def reported_ids() -> set[str]:
    """Video IDs already written up as entries in REPORT.md."""
    if not REPORT.exists():
        return set()
    return set(VIDEO_ID_RE.findall(REPORT.read_text()))


def pending_ids() -> set[str]:
    """Video IDs that already have a stub waiting in PENDING.md."""
    if not PENDING.exists():
        return set()
    return set(VIDEO_ID_RE.findall(PENDING.read_text()))


def read_meta(video_id: str) -> dict | None:
    path = META_DIR / f"{video_id}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def stub(meta: dict) -> str:
    date = meta.get("upload_date") or "????????"
    date_fmt = f"{date[:4]}-{date[4:6]}-{date[6:]}" if len(date) == 8 else date
    mins = round((meta.get("duration") or 0) / 60)
    desc = (meta.get("description") or "").strip()
    return (
        f"### {meta['title']}\n"
        f"- **Video:** https://www.youtube.com/watch?v={meta['id']}\n"
        f"- **Uploaded:** {date_fmt} · {mins} min\n\n"
        f"**Description (raw, summarize me):**\n\n{desc}\n\n---\n\n"
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--yt-dlp", dest="yt_dlp", default=None)
    ap.add_argument("--refetch", nargs="+", metavar="VIDEO_ID",
                    help="re-download metadata for cached videos, overwriting their JSON; "
                         "pass the word 'reconstructed' to retry every hand-written file")
    args = ap.parse_args()
    yt_dlp = find_yt_dlp(args.yt_dlp)

    META_DIR.mkdir(parents=True, exist_ok=True)

    if args.refetch:
        refetch(yt_dlp, args.refetch)
        return

    summarized = reported_ids()
    current = list_channel_ids(yt_dlp)
    new_ids = [v for v in current if v not in summarized]

    print(f"Channel has {len(current)} videos; {len(summarized)} in REPORT.md; "
          f"{len(new_ids)} to summarize.")
    if not new_ids:
        print("Report is up to date.")
        return

    already_stubbed = pending_ids()
    stubs = []
    for vid in new_ids:
        # Metadata may already be cached from a run that fetched but never
        # finished the write-up; reuse it rather than re-fetching.
        meta = read_meta(vid)
        if meta:
            print(f"  reusing cached metadata for {vid}")
        else:
            print(f"  fetching {vid} ...")
            try:
                meta = fetch_meta(yt_dlp, vid)
            except subprocess.CalledProcessError as e:
                print(f"  FAILED {vid}: {e.stderr.strip().splitlines()[-1] if e.stderr else e}")
                continue
            write_meta(meta)
        if vid in already_stubbed:
            print(f"  SKIP {vid}: already stubbed in {PENDING.name}")
            continue
        stubs.append(stub(meta))

    if stubs:
        header = "" if PENDING.exists() else (
            "# Pending summaries\n\n"
            "New videos found by update.py. Summarize each into REPORT.md\n"
            "(newest first, matching the existing entry format and topic tags),\n"
            "update the topic index, then delete this file.\n\n---\n\n")
        with PENDING.open("a") as f:
            f.write(header + "".join(stubs))
        print(f"\nWrote {len(stubs)} stub(s) to {PENDING.name}.")
        print('Next: ask Claude to "summarize PENDING.md into REPORT.md".')


if __name__ == "__main__":
    main()
