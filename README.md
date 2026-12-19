<h1 align="center">YouTube Study</h1>

<p align="center"><strong>Give Codex a YouTube link and a question. Get findings you can trace to the video.</strong></p>

<p align="center">
  <img alt="Codex skill" src="https://img.shields.io/badge/Codex-Skill-222222?style=flat-square">
  <img alt="Python 3" src="https://img.shields.io/badge/Python-3-3776AB?style=flat-square">
  <img alt="yt-dlp" src="https://img.shields.io/badge/Collector-yt--dlp-CC0000?style=flat-square">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> · <a href="#choose-what-to-collect">Modes</a> · <a href="#how-it-works">Workflow</a> · <a href="#verify">Tests</a>
</p>

An installable Codex skill for studying scriptwriting, storytelling, pacing, or editing from one video or a channel. It separates collecting files from studying them: a report shows what was actually reviewed, with timestamped examples and any gaps.

## Quick start

You need a Codex environment with Python 3 and `yt-dlp`. No GitHub sign-in is needed to clone this repo. Video collection may also need FFmpeg/FFprobe, and YouTube extraction may require a supported JavaScript runtime.

Have Codex install the `youtube-study` folder from `Jazztinn/youtube-study-skill`, or install it yourself:

```sh
git clone https://github.com/Jazztinn/youtube-study-skill.git
cd youtube-study-skill
skills_dir="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$skills_dir"
test ! -e "$skills_dir/youtube-study" && cp -R youtube-study "$skills_dir/"
```

If the skill is already installed, back it up before replacing it. Start a fresh Codex session if it doesn't appear, then try:

`$youtube-study <YouTube video or channel URL> Study the scriptwriting. Transcripts only. Show timestamped hooks, setups, and payoffs.`

## Choose what to collect

| Ask for | What the skill uses | Best for |
| --- | --- | --- |
| **Inventory only** | Public titles and video IDs; no video or caption files | Scoping a channel before a large run |
| **Transcripts** | Available caption tracks, with the original files and timestamps preserved | Hooks, structure, word choice, and storytelling |
| **Video** | Permitted, downloadable video files | Cuts, framing, motion, performances, and sound |
| **Both** | Available captions plus permitted video files | Comparing the narration with what viewers see and hear |

For a whole-channel study, say **all available public uploads**. The collector's `--all` option checks the channel's Videos, Shorts, and Streams tabs where available and deduplicates video IDs. A specific tab link limits the scope to that tab.

> [!NOTE]
> Public visibility isn't download permission. Only copy material you're allowed to save. Files stay in the local output folder, not in this repository. Missing captions, unavailable items, and network restrictions are reported as gaps.

## How it works

1. **Collect.** [`collect.py`](youtube-study/scripts/collect.py) inventories the requested scope and saves the explicitly authorized files. `manifest.json` records what was saved, its file hash, and any failures. Rerun with the same output folder to resume, and pause when YouTube rate-limits requests.
2. **Study.** [`caption_chunks.py`](youtube-study/scripts/caption_chunks.py) turns long SRT or VTT files into timestamped working chunks without changing the originals. For visual analysis, review the actual video and audio rather than inferring edits from a transcript.
3. **Report.** The [study guide](youtube-study/references/study.md) ties examples to timestamps, separates observations from guesses, and counts discovered, captured, reviewed, and blocked items.

To check the collector on one link without copying media:

```sh
python3 youtube-study/scripts/collect.py 'https://www.youtube.com/watch?v=HiO2wnWfLhA' \
  --mode transcript --inventory-only --out ./youtube-study-output/check
```

## Verify

```sh
python3 -m unittest discover -s tests -v
```

The offline suite covers collection and resume behavior, rate limits, input validation, and caption parsing. It uses fixtures, not live downloads.

| Path | Role |
| --- | --- |
| [`youtube-study/SKILL.md`](youtube-study/SKILL.md) | Installable skill entry point and mode selection |
| [`youtube-study/scripts/`](youtube-study/scripts/) | Collector and timestamped caption parser |
| [`youtube-study/references/study.md`](youtube-study/references/study.md) | Evidence and reporting workflow |
| [`tests/`](tests/) | Offline regression tests |
