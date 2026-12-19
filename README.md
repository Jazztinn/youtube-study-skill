# YouTube Study

An installable Codex skill for collecting available YouTube captions, authorized video files, or both, then studying the material for a goal like scriptwriting, storytelling, or editing. No samples, transcripts, creator archives, or media are included in this repository.

## Install in Codex

You need private-repository access and a signed-in GitHub account with Git credentials. In Codex, you can ask the skill installer to install the `youtube-study` folder from `Jazztinn/youtube-study-skill`. Or clone the repo and copy just that folder:

```sh
git clone https://github.com/Jazztinn/youtube-study-skill.git
cd youtube-study-skill
skills_dir="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$skills_dir"
test ! -e "$skills_dir/youtube-study" && cp -R youtube-study "$skills_dir/"
```

If upgrading, back up an existing installation before replacing it. Start a fresh Codex session if the skill list has not refreshed. The shell needs Python 3 and yt-dlp; video collection may also need FFmpeg/FFprobe, and newer YouTube extraction may need a supported JavaScript runtime. Set them up on the computer where Codex runs.

## Use

Paste a link and give it a job. For example:

- `$youtube-study Study scriptwriting in [YouTube link]. Transcript only. Show timestamped hooks and payoffs.`
- `$youtube-study Study pacing across [channel link]. Start with an inventory, then use available transcripts.`
- `$youtube-study Collect video and transcript for [link to my own upload]; study how cuts affect the joke.`

The skill can run a channel-wide pass with `--all`, logs gaps and resumes without repeating validated work. Use `--inventory-only` to size the job before a large batch. Downloads require platform access and permission and stay in a local output folder. A Codex session with an offline or network-restricted shell can still study files you already have; it cannot promise a live fetch.

## Test

```sh
python3 -m unittest discover -s tests -v
```

Offline tests use fake inputs. They do not download any real media. The reusable skill is under `youtube-study/`; the collector's `--help` shows its options and the manifest records what was actually saved.
