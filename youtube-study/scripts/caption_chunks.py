#!/usr/bin/env python3
"""Convert VTT/SRT to conservative, timestamped JSONL without editing originals."""

import argparse
import html
import json
import re
from pathlib import Path

TIME = r"(?:\d+:)?\d{2}:\d{2}[.,]\d{3}"
CUE = re.compile(rf"^[ \t]*({TIME})[ \t]+-->[ \t]+({TIME})[^\n]*\n", re.M)
TAG = re.compile(rf"</?(?:c(?:\.[\w.-]+)?|b|i|u|ruby|rt|v(?: [^>]+)?|lang(?: [^>]+)?)>|<{TIME}>", re.I)


def seconds(code):
    parts = code.replace(",", ".").split(":")
    return round(sum(float(part) * 60**i for i, part in enumerate(reversed(parts))), 3)


def parse(text, srt=False):
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not srt:
        # NOTE/STYLE/REGION blocks may contain timestamp-shaped text.
        text = re.sub(r"(?m)^(?:NOTE(?:[ \t]+[^\n]*)?|STYLE|REGION)[ \t]*\n(?:(?!\s*\n)[^\n]*\n?)*", "", text)
    matches = list(CUE.finditer(text))
    previous_tokens = []
    previous_end = -1.0
    for n, match in enumerate(matches):
        stop = matches[n+1].start() if n+1 < len(matches) else len(text)
        payload = text[match.end():stop]
        if srt and n+1 < len(matches):
            payload = re.sub(r"\n[ \t]*\n[ \t]*\d+[ \t]*\n\Z", "\n", payload)
        start, end = map(seconds, match.groups())
        if end <= start:
            continue
        # Keep visible speaker labels and avoid silently smoothing actual repeated speech.
        payload = re.sub(r"<v ([^>]+)>", r"[\1] ", payload, flags=re.I)
        words = html.unescape(TAG.sub("", payload)).split()
        if not words:
            continue
        kept = words
        # Deduplicate only exact, multi-token repeats in genuinely overlapping cues.
        if start < previous_end:
            for length in range(min(len(words), len(previous_tokens)), 1, -1):
                if previous_tokens[-length:] == words[:length]:
                    kept = words[length:]
                    break
        previous_tokens, previous_end = words, end
        if kept:
            yield {"start": start, "end": end, "text": " ".join(kept)}


def chunks(cues, max_words):
    buffer, count = [], 0
    for cue in cues:
        length = len(cue["text"].split())
        if buffer and count + length > max_words:
            yield {"start": buffer[0]["start"], "end": max(x["end"] for x in buffer), "cues": buffer}
            buffer, count = [], 0
        buffer.append(cue)
        count += length
    if buffer:
        yield {"start": buffer[0]["start"], "end": max(x["end"] for x in buffer), "cues": buffer}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("caption", type=Path)
    ap.add_argument("--max-words", type=int, default=800)
    args = ap.parse_args()
    if args.caption.suffix.lower() not in (".srt", ".vtt") or not 50 <= args.max_words <= 3000:
        ap.error("choose an SRT/VTT file and a chunk size between 50 and 3000")
    try:
        entries = list(chunks(parse(args.caption.read_text(encoding="utf-8-sig"), args.caption.suffix.lower()==".srt"), args.max_words))
    except (OSError, UnicodeError) as e:
        ap.error(str(e))
    if not entries:
        ap.error("no usable timestamped cues; record this as a coverage gap")
    for entry in entries:
        print(json.dumps(entry, ensure_ascii=False))


if __name__ == "__main__":
    main()
