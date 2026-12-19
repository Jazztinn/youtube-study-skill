#!/usr/bin/env python3
"""Inventory public YouTube items and collect only specifically authorized files."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import parse_qsl, quote, unquote, urlsplit

ID = re.compile(r"[A-Za-z0-9_-]{11}\Z")
CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}\Z")
LANG = re.compile(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8}){0,3}\Z")
HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
TABS = ("videos", "shorts", "streams")
BASE_URL = "https://www.youtube.com"
MAX_LIMIT = 200
SECONDS = 55
VIDEO_SECONDS = 1800
FULL_TAB_SECONDS = 900
RATE = re.compile(r"(?:HTTP(?: Error| status)?[ :]+429\b|too many requests|response code[ :]+429\b)", re.I)
VIDEO_EXT = {"mp4", "webm", "mkv"}
CAP_RE = re.compile(r"item\.([A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8}){0,3})\.(vtt|srt)\Z")
TERMINAL_LIVE = {"is_live", "is_upcoming", "post_live"}
SAFE_YTDLP = (
    "--ignore-config", "--no-plugin-dirs", "--no-cache-dir", "--no-cookies",
    "--no-cookies-from-browser", "--no-progress", "--color", "never", "--socket-timeout", "15",
    "--retries", "0", "--extractor-retries", "0", "--fragment-retries", "0",
    "--abort-on-unavailable-fragments", "--concurrent-fragments", "1",
    "--use-extractors", "youtube,youtube:tab", "--extractor-args", "youtube:skip=translated_subs",
)

class AcquisitionError(Exception):
    pass

class RateLimited(AcquisitionError):
    pass

def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

def watch_url(video_id):
    if not isinstance(video_id, str) or not ID.fullmatch(video_id):
        raise ValueError("Invalid YouTube video ID.")
    return BASE_URL + "/watch?v=" + video_id

def parse_url(raw):
    """Return (kind, canonical URL, video ID or selected tab). Reject non-YouTube URLs."""
    if not isinstance(raw, str) or len(raw) > 700 or any(ord(c) <= 32 or ord(c) == 127 for c in raw):
        raise ValueError("Provide one HTTPS YouTube video or channel URL.")
    try:
        u = urlsplit(raw)
        port = u.port
    except ValueError as exc:
        raise ValueError("Invalid YouTube URL.") from exc
    if (u.scheme != "https" or u.hostname not in HOSTS | {"youtu.be"} or u.username is not None
            or u.password is not None or port is not None or u.netloc.lower() != u.hostname):
        raise ValueError("Only exact HTTPS YouTube hosts without credentials or ports are allowed.")
    if "\\" in u.path or "//" in u.path or re.search(r"%(?![a-fA-F0-9]{2})", u.path):
        raise ValueError("Invalid YouTube path.")
    try:
        parts = [unquote(p, errors="strict") for p in u.path.removeprefix("/").removesuffix("/").split("/") if p]
        qs = parse_qsl(u.query, max_num_fields=32, keep_blank_values=True)
    except ValueError as exc:
        raise ValueError("Invalid URL path or query.") from exc
    if any(not p or p in {".", ".."} or any(ord(c) <= 32 or c in "/\\?#" for c in p) for p in parts):
        raise ValueError("Invalid YouTube path component.")
    if u.hostname == "youtu.be":
        if len(parts) != 1:
            raise ValueError("A youtu.be URL must point to one video.")
        return "video", watch_url(parts[0]), parts[0]
    if parts == ["watch"]:
        ids = [v for k,v in qs if k == "v"]
        if len(ids) != 1:
            raise ValueError("A watch link needs exactly one video ID; playlists are not supported.")
        return "video", watch_url(ids[0]), ids[0]
    if len(parts) == 2 and parts[0] in {"shorts", "live"}:
        return "video", watch_url(parts[1]), parts[1]
    def handle(value):
        return 1 <= len(value) <= 100 and any(c.isalnum() for c in value) and all(c.isalnum() or c in "._-" for c in value)
    reserved = None
    if parts and parts[0].startswith("@") and handle(parts[0][1:]):
        ident, rem = [parts[0]], parts[1:]
    elif len(parts) >= 2 and parts[0] == "channel" and CHANNEL_ID.fullmatch(parts[1]):
        ident, rem = parts[:2], parts[2:]
    elif len(parts) >= 2 and parts[0] in {"c", "user"} and handle(parts[1]):
        ident, rem = parts[:2], parts[2:]
    else:
        raise ValueError("Provide a watch, Shorts, live, @handle, channel, c, or user URL.")
    if rem:
        if len(rem) != 1 or rem[0] not in TABS:
            raise ValueError("Supported channel tabs are Videos, Shorts and Streams.")
        reserved = rem[0]
    return "channel", BASE_URL + "/" + "/".join(quote(p, safe="@._-") for p in ident), reserved

def languages(csv):
    parts = csv.split(",")
    if not 1 <= len(parts) <= 16 or any(not LANG.fullmatch(x.strip()) for x in parts):
        raise ValueError("Use up to 16 exact caption locales, e.g. en,en-US,fil,pt-BR.")
    # YouTube locale names are normally case-sensitive canonical tags. Normalize primary/region/script.
    def canonical(x):
        tokens = x.strip().split("-")
        return "-".join([tokens[0].lower()] + [
            t.lower() if t.lower() == 'orig' else t.upper() if len(t) == 2 and t.isalpha() else t.title() if len(t) == 4 and t.isalpha() else t.lower()
            for t in tokens[1:]
        ])
    return sorted(set(map(canonical, parts)))

def find_yt_dlp():
    for v in [shutil.which("yt-dlp"), "/opt/homebrew/bin/yt-dlp", "/usr/local/bin/yt-dlp"]:
        if v and Path(v).is_file() and os.access(v, os.X_OK):
            return v
    raise AcquisitionError("yt-dlp not found. Install a normal local yt-dlp first.")

def failure_reason(stdout, stderr):
    merged = (stderr + "\n" + stdout).strip()
    if RATE.search(merged):
        raise RateLimited("YouTube returned HTTP 429; stopped without retrying.")
    text = (stderr.strip().splitlines() or stdout.strip().splitlines() or ["yt-dlp returned no explanation"])[-1]
    return re.sub(r"https?://[^\s]+", "[URL]", text[:450]).strip()

def run_yt_dlp(executable, params, url, cwd, *, seconds=SECONDS, runner=subprocess.run):
    # All URL inputs have already been exact-host validated or reconstructed from a validated YouTube ID.
    args = [executable, *SAFE_YTDLP, *params, "--", url]
    try:
        p = runner(args, cwd=str(cwd), text=True, encoding="utf-8", errors="replace",
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=seconds, check=False,
                   stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        partial = "".join(v.decode("utf-8","replace") if isinstance(v,bytes) else v or "" for v in (exc.stdout,exc.stderr))
        if RATE.search(partial): raise RateLimited("YouTube returned HTTP 429; stopped without retrying.") from exc
        raise AcquisitionError(f"yt-dlp did not finish within {seconds} seconds; no automatic retry.") from exc
    except OSError as exc:
        raise AcquisitionError("Could not launch the local yt-dlp executable.") from exc
    if RATE.search(p.stderr or "") or (p.returncode and RATE.search(p.stdout or "")):
        raise RateLimited("YouTube returned HTTP 429; stopped without retrying.")
    if p.returncode:
        raise AcquisitionError(failure_reason(p.stdout or "",p.stderr or ""))
    return p.stdout or ""

def as_json(text):
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            return value
    except (TypeError, ValueError):
        pass
    raise AcquisitionError("yt-dlp did not return the expected JSON metadata.")

def info_fields(d):
    keys=("title","channel","channel_id","duration","upload_date","timestamp","availability","live_status")
    return {k:v for k in keys if (v:=d.get(k)) is not None and (
        isinstance(v,str) and len(v)<=600 or isinstance(v,(int,float)) and math.isfinite(v)
    )}

def ranked_round_robin(tab_entries, limit):
    seen = set()
    out = []
    for row in range(max((len(values) for values in tab_entries.values()), default=0)):
        for tab, entries in tab_entries.items():
            if row >= len(entries):
                continue
            e = entries[row]
            vid = e.get("id")
            if vid in seen:
                continue
            seen.add(vid)
            out.append((vid, tab, info_fields(e)))
            if limit is not None and len(out) == limit:
                return out
    return out

def inventory_channel(base, tab, limit, invoke, store_tab=None, cached=None):
    listings, errors = {}, {}
    cached=cached or {}
    for t in (tab,) if tab else TABS:
        try:
            if t in cached and isinstance(cached[t],list):
                listings[t]=[e for e in cached[t] if isinstance(e,dict) and ID.fullmatch(str(e.get("id","")))]
                continue
            flags=["--flat-playlist", "--skip-download", "--dump-single-json"]
            if limit is not None: flags.extend(["--playlist-end", str(limit)])
            data=as_json(invoke(flags,base+"/"+t,seconds=FULL_TAB_SECONDS if limit is None else SECONDS))
            entries=data.get("entries")
            if not isinstance(entries,list):
                raise AcquisitionError("Channel tab did not expose a public list.")
            listings[t]=[{"id":e["id"],**info_fields(e)} for e in entries if isinstance(e,dict) and ID.fullmatch(str(e.get("id","")))
                           and e.get("availability") in {None,"public"}]
            if store_tab is not None: store_tab(t,listings[t])
        except RateLimited:
            raise
        except AcquisitionError as exc:
            reason=str(exc)
            if re.search(r"does not have an? (?:videos?|shorts?|streams?) tab|no (?:videos?|shorts?|streams?) tab",reason,re.I):
                listings[t]=[]
                if store_tab is not None: store_tab(t,[])
            else:
                errors[t]=reason
    return ranked_round_robin(listings,limit),errors

def exact_info(d, vid):
    if d.get("id") != vid or d.get("_type","video") not in {"video"}:
        raise AcquisitionError("Resolved metadata did not match the exact public video ID.")
    if d.get("availability") != "public":
        raise AcquisitionError("Video is not verified public; unlisted, private, restricted, or unknown availability is not copied.")
    if d.get("live_status") in TERMINAL_LIVE or d.get("is_live") is True:
        raise AcquisitionError("Live or upcoming content is not copied; use a complete public archive.")
    if isinstance(d.get("age_limit"),(float,int)) and d["age_limit"] > 0:
        raise AcquisitionError("Age-restricted playback is not copied.")

def ensure_subdir(root, relative):
    d = root
    for part in relative.parts:
        if part in {"", ".", "..", "/"}:
            raise ValueError("Unsafe output directory.")
        d = d / part
        if d.is_symlink(): raise AcquisitionError("Output paths must not contain symbolic links.")
        d.mkdir(exist_ok=True)
        if not d.is_dir() or d.resolve() != d: raise AcquisitionError("Output is not an unaliased directory.")
    return d

def file_record(root, file):
    if file.is_symlink() or not file.is_file() or file.resolve() != file:
        raise AcquisitionError("Output file was aliased or missing.")
    h = hashlib.sha256()
    size = 0
    with file.open("rb") as f:
        for block in iter(lambda:f.read(1024*1024), b""):
            h.update(block)
            size += len(block)
    if size <= 0: raise AcquisitionError("Output file was empty.")
    return {"path":file.relative_to(root).as_posix(),"bytes":size,"sha256":h.hexdigest()}

def verified(root, folder, files):
    if not isinstance(files, list) or not files:
        return False
    try:
        for record in files:
            p = root / record["path"]
            if p.parent != folder or p.name in {"",".",".."} or file_record(root,p) != record:
                return False
        return True
    except (AcquisitionError, OSError, KeyError, TypeError, ValueError):
        return False

def atomic_write(root, manifest):
    file = root/"manifest.json"
    if file.is_symlink():
        raise ValueError("Manifest path must not be a symlink.")
    fd, tmp = tempfile.mkstemp(prefix=".manifest-",dir=root)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(manifest,f,ensure_ascii=False,indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,file)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def load_manifest(root):
    p = root/"manifest.json"
    if p.is_symlink(): raise ValueError("Manifest path must not be a symlink.")
    if not p.exists(): return {"schema":1,"collections":{},"videos":{}}
    if p.stat().st_size > 25_000_000: raise ValueError("Unexpected oversized manifest.")
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
        if v["schema"] == 1 and isinstance(v["collections"],dict) and isinstance(v["videos"],dict):
            return v
    except (OSError, UnicodeError, KeyError, TypeError, ValueError):
        pass
    raise ValueError("Existing manifest.json is incompatible or corrupt; no files were overwritten.")

@contextmanager
def lock_root(root):
    p=root/".collect.lock"
    try: fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    except FileExistsError as exc:
        raise AcquisitionError("This output is in use. After verifying there is no live collector, remove a stale .collect.lock manually.") from exc
    try:
        with os.fdopen(fd,"w") as f:
            f.write(str(os.getpid())+"\n")
        yield
    finally:
        p.unlink()

def validate_caption(file):
    with file.open("rb") as f: head=f.read(8192).decode("utf-8-sig","replace")
    if file.suffix==".vtt":
        return head.lstrip().startswith("WEBVTT") and "-->" in head
    return bool(re.search(r"\d\d:\d\d:\d\d[,\.]\d{3}\s+-->\s+",head))

def collect_one(root, mode, folder, vid, langs, invoke, max_video_mib):
    d=watch_url(vid)
    with tempfile.TemporaryDirectory(prefix=".stage-",dir=folder) as name:
        stage=Path(name)
        prefix=["--no-playlist","--no-overwrites","--restrict-filenames","--output",str(stage/"item.%(ext)s")]
        if mode=="transcript":
            pattern=",".join("^"+re.escape(l)+"$" for l in langs)
            invoke([*prefix,"--skip-download","--write-subs","--write-auto-subs","--sub-langs",pattern,
                    "--sub-format","vtt/srt"],d)
            candidates=[]
            for p in sorted(stage.iterdir()):
                m=CAP_RE.fullmatch(p.name)
                if m and m[1].lower() in {l.lower() for l in langs} and p.is_file() and not p.is_symlink() and validate_caption(p):
                    candidates.append((p,folder/("caption."+m[1]+"."+m[2])))
            if not candidates:
                raise AcquisitionError("No usable VTT or SRT captions in the exact requested locales.")
        else:
            invoke([*prefix,"--max-filesize",str(max_video_mib*1024**2),"--format","bv*[height<=1080]+ba/b[height<=1080]",
                    "--merge-output-format","mp4","--remux-video","mp4"],d,seconds=VIDEO_SECONDS)
            found=[p for p in stage.iterdir() if p.stem=="item" and p.suffix.removeprefix(".") in VIDEO_EXT
                   and p.is_file() and not p.is_symlink() and p.stat().st_size>32]
            if len(found)!=1:
                raise AcquisitionError("yt-dlp did not create exactly one completed video file; partial media were discarded.")
            src=found[0]
            if src.stat().st_size>max_video_mib*1024**2: raise AcquisitionError(f"Completed video exceeded the local {max_video_mib} MiB limit.")
            with src.open("rb") as f: head=f.read(64)
            valid=(src.suffix==".mp4" and b"ftyp" in head[:32]) or (src.suffix in {".webm",".mkv"} and head.startswith(b"\x1aE\xdf\xa3"))
            if not valid: raise AcquisitionError("Downloaded output did not have a recognized video-container header.")
            candidates=[(src,folder/("video"+src.suffix))]
        for src,dest in candidates:
            if dest.exists() or dest.is_symlink():
                existing=file_record(root,dest)
                proposed=file_record(root,src)
                if existing["sha256"]!=proposed["sha256"]:
                    raise AcquisitionError("A different output already exists at the expected filename; use a new output folder or reconcile it manually.")
        for src,dest in candidates:
            # Linking a same-filesystem stage file is atomic and refuses to overwrite.
            if not dest.exists():
                os.link(src,dest,follow_symlinks=False)
        return [file_record(root,dest) for _,dest in candidates]

def run(args, *, runner=subprocess.run, executable=None):
    kind,canonical,selector=parse_url(args.url)
    langs=languages(args.langs)
    limit=None if args.all else (30 if args.limit is None else args.limit)
    if args.limit is not None and not 1<=args.limit<=MAX_LIMIT: raise ValueError(f"--limit must be from 1 to {MAX_LIMIT}.")
    if args.all and kind!="channel": raise ValueError("--all applies to channel inventories, not one video.")
    if args.refresh_inventory and not args.all: raise ValueError("--refresh-inventory is only for an explicit --all channel run.")
    if not 1<=args.max_video_mib<=4096: raise ValueError("--max-video-mib must be 1–4096.")
    modes=("transcript","video") if args.mode=="both" else (args.mode,)
    allowed={"transcript":args.allow_transcript_download,"video":args.allow_video_download}
    if not args.inventory_only and any(not allowed[m] for m in modes):
        raise ValueError("No files copied: use --inventory-only for discovery or pass the required explicit authorization flag(s) for the requested mode.")
    root=Path(args.out).expanduser().resolve()
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    executable=executable or find_yt_dlp()
    def invoke(params,url,seconds=SECONDS):
        return run_yt_dlp(executable,params,url,root,seconds=seconds,runner=runner)
    summary={"selected":0,"completed":0,"resumed":0,"failed":0,"status":"ok"}
    with lock_root(root):
        manifest=load_manifest(root)
        colkey=canonical if kind=="video" or not selector else canonical+"/"+selector
        coll=manifest["collections"].setdefault(colkey,{})
        coll.update({"kind":kind,"requested":args.url,"limit":1 if kind=="video" else limit,"all":bool(args.all),"checked_at":timestamp(),"status":"checking"})
        if args.refresh_inventory: coll.pop("inventory_tabs",None)
        atomic_write(root,manifest)
        current=None
        try:
            if kind=="channel":
                def save_tab(t,records):
                    coll.setdefault("inventory_tabs",{})[t]=records
                    # Persist each full tab before the next network call; 429 never loses a completed one.
                    atomic_write(root,manifest)
                rows, errors=inventory_channel(canonical,selector,limit,invoke,
                    store_tab=save_tab if args.all else None,cached=coll.get("inventory_tabs") if args.all else None)
            else:
                rows, errors=[(selector,"direct",{})],{}
            coll.update({"ids":[row[0] for row in rows],"tab_errors":errors,
                         "status":"partial" if errors and rows else "failed" if errors else "listed" if rows else "empty"})
            atomic_write(root,manifest)
            summary["selected"]=len(rows)
            if errors: summary["failed"]+=len(errors)
            for vid,tab,meta in rows:
                row=manifest["videos"].setdefault(vid,{"id":vid,"url":watch_url(vid),"modes":{}})
                row["metadata"]={**row.get("metadata",{}),**meta}
                row.setdefault("seen_in",{})[colkey]=tab
                if args.inventory_only:
                    if kind=="video":
                        try:
                            d=as_json(invoke(["--no-playlist","--skip-download","--dump-single-json"],watch_url(vid)))
                            exact_info(d,vid)
                            row["metadata"]=info_fields(d)
                            row["inventory_status"]="public"
                        except RateLimited: raise
                        except AcquisitionError as exc:
                            row.update({"inventory_status":"not_verified","inventory_reason":str(exc)})
                            summary["failed"]+=1
                    atomic_write(root,manifest)
                    continue
                folders={}
                pending=[]
                for mode in modes:
                    rel=Path("items")/vid/(mode+"-"+hashlib.sha256(",".join(langs).encode()).hexdigest()[:10] if mode=="transcript" else mode)
                    folder=root/rel
                    folders[mode]=rel
                    m=row["modes"].get(mode,{})
                    if m.get("status")=="complete" and (mode!="transcript" or m.get("languages")==langs) and verified(root,folder,m.get("files")):
                        summary["resumed"]+=1
                    else:
                        pending.append(mode)
                if not pending:
                    atomic_write(root,manifest)
                    continue
                for mode in pending:
                    row["modes"][mode]={"status":"pending","files":[],"updated_at":timestamp(),**({"languages":langs} if mode=="transcript" else {})}
                current=(row,pending)
                atomic_write(root,manifest)
                try:
                    d=as_json(invoke(["--no-playlist","--skip-download","--dump-single-json"],watch_url(vid)))
                    exact_info(d,vid)
                    row["metadata"]=info_fields(d)
                except RateLimited: raise
                except AcquisitionError as exc:
                    for mode in pending:
                        row["modes"][mode].update(status="failed",reason=str(exc),updated_at=timestamp())
                        summary["failed"]+=1
                    atomic_write(root,manifest)
                    current=None
                    continue
                for mode in pending:
                    m=row["modes"][mode]
                    try:
                        folder=ensure_subdir(root,folders[mode])
                        files=collect_one(root,mode,folder,vid,langs,invoke,args.max_video_mib)
                        m.update(status="complete",files=files,updated_at=timestamp())
                        summary["completed"]+=1
                    except RateLimited: raise
                    except (AcquisitionError,OSError) as exc:
                        m.update(status="failed",reason=str(exc),updated_at=timestamp())
                        summary["failed"]+=1
                    atomic_write(root,manifest)
                current=None
            if summary["failed"]:
                summary["status"]="partial" if summary["completed"] or summary["resumed"] or (args.inventory_only and kind=="channel" and rows) else "failed"
            if not rows and not errors: summary["status"]="empty"
            coll["last_run"]={**summary,"at":timestamp()}
            atomic_write(root,manifest)
        except RateLimited as exc:
            if current:
                row,pending=current
                for mode in pending:
                    m=row["modes"][mode]
                    if m["status"]=="pending":
                        m.update(status="rate_limited",reason=str(exc),updated_at=timestamp())
            summary.update(status="rate_limited",reason=str(exc))
            coll.update(status="rate_limited",last_run={**summary,"at":timestamp()})
            atomic_write(root,manifest)
            return 75,summary
    return (1 if summary["failed"] else 0),summary

def parser():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("url",help="Public YouTube watch, Shorts, live archive, or channel URL")
    ap.add_argument("--mode",choices=("transcript","video","both"),required=True)
    ap.add_argument("--out",required=True,help="Local private output directory")
    quant=ap.add_mutually_exclusive_group()
    quant.add_argument("--limit",type=int,help="Total unique channel results across tabs (1–200; default 30)")
    quant.add_argument("--all",action="store_true",help="Explicitly enumerate all available public items; caches completed tabs for resume")
    ap.add_argument("--refresh-inventory",action="store_true",help="With --all, intentionally refresh saved channel tabs")
    ap.add_argument("--langs",default="en,en-orig,en-US,en-GB",help="Comma-separated exact caption locale tags")
    ap.add_argument("--max-video-mib",type=int,default=1024,help="Maximum one-video payload of 1–4096 MiB (default 1024)")
    ap.add_argument("--inventory-only",action="store_true",help="Public metadata only; never copies caption/video bytes")
    ap.add_argument("--allow-transcript-download",action="store_true",help="Confirm you are authorized to make requested caption copies")
    ap.add_argument("--allow-video-download",action="store_true",help="Confirm you are authorized to make requested video copies")
    return ap

def main(argv=None):
    try:
        code,summary=run(parser().parse_args(argv))
        print(json.dumps(summary,ensure_ascii=False))
        return code
    except (ValueError,AcquisitionError,OSError) as exc:
        print(str(exc),file=sys.stderr)
        return 2
if __name__=="__main__":
    sys.exit(main())
