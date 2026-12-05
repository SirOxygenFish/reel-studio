# Reel Studio

A Claude Code plugin that turns raw talking-head clips into finished 1080x1920 Instagram Reels from a short request. Say "edit this", "монтируй" or "zrób z tego rolkę" and you get: retakes, false starts and pauses cut; a cleaned voice at -14 LUFS; word-timed subtitles; stickers and a calm camera; full-screen motion graphics drawn new for your script; and hard quality gates that a Reel must pass before it is delivered.

**Not technical? Start here.** One page with every step, then one text you paste into Claude and it installs everything:

| | Start here | Install prompt (paste into Claude Code) | Tutorial 1 (computer, 40 s) |
|---|---|---|---|
| English | [START_HERE.md](docs/START_HERE.md) | [INSTALL_PROMPT.md](docs/INSTALL_PROMPT.md) | [video](https://github.com/SirOxygenFish/reel-studio/raw/main/docs/tutorials/tutorial1-pc.en.mp4) |
| Русский | [START_HERE.ru.md](docs/START_HERE.ru.md) | [INSTALL_PROMPT.ru.md](docs/INSTALL_PROMPT.ru.md) | [видео](https://github.com/SirOxygenFish/reel-studio/raw/main/docs/tutorials/tutorial1-pc.ru.mp4) |
| Polski | [START_HERE.pl.md](docs/START_HERE.pl.md) | [INSTALL_PROMPT.pl.md](docs/INSTALL_PROMPT.pl.md) | [film](https://github.com/SirOxygenFish/reel-studio/raw/main/docs/tutorials/tutorial1-pc.pl.mp4) |

Tutorial 2 (the iPhone part) is built into the phone upload page: tap **How to** there.

## Requirements

- A Claude plan that includes Claude Code (Pro or Max), and the Claude Code CLI
- One of:
  - **Windows 10/11, x64**, with [Git for Windows](https://git-scm.com/download/win)
  - **Linux, x86-64**: Ubuntu 22.04 or 24.04, or a distribution built on them (Zorin OS, Linux Mint, Pop!_OS)
  - **macOS on Apple Silicon** (M1 or newer). Intel Macs are not supported
- `git`, `curl` and `tar` (see your system below)
- About 10 GB of free disk: 5-8 GB for the tools and models (more with an NVIDIA GPU), the rest for work
- Internet for the one-time setup

An NVIDIA GPU is optional (Windows and Linux). It makes the speech steps about 10 times faster; the result is the same. On an Apple Silicon Mac, speech runs on the Apple GPU (MLX Whisper).

Your clips stay on your computer. Claude reads what it needs to do the job (transcripts and sample frames), as in any Claude Code session.

## Install

The `/plugin` command works only in the **terminal CLI** (`claude` in a terminal), not in the desktop app. The desktop app uses the plugin once it is installed.

If `claude --version` says the command is not found (the desktop app alone does not put `claude` in your terminal), install the CLI first, then open a new terminal and run `claude` once to sign in:

- macOS or Linux:

  ```bash
  curl -fsSL https://claude.ai/install.sh | bash
  ```

- Windows, in PowerShell:

  ```powershell
  irm https://claude.ai/install.ps1 | iex
  ```

On Windows, if a new PowerShell window still says `claude` is not recognized, the installer could not add its folder to your PATH. It names that folder under "Setup notes": add it to your user PATH (Start, type "environment variables", edit the user `Path`, New, paste the folder), then open a new PowerShell window.

Then run these two lines in a terminal:

```bash
claude plugin marketplace add SirOxygenFish/reel-studio
```

```bash
claude plugin install reel-studio@siroxygenfish
```

The same inside an interactive `claude` session: `/plugin marketplace add SirOxygenFish/reel-studio`, then `/plugin install reel-studio@siroxygenfish`. Add `--scope project` to the install to enable it in one project only.

Then start Claude Code (CLI or desktop app) and run:

```
/reel-setup
```

It installs private copies of Python, ffmpeg, Node, a headless browser, the voice model, the face detector, the fonts and the speech model into the plugin's data folder. It changes nothing system-wide, never asks for an administrator password, is safe to re-run, and takes 10-30 minutes the first time. When the first command asks for permission, "always allow `reel-tool`" saves many prompts.

Finally:

```
/reel-doctor
```

It checks every piece and, for anything missing, prints the exact command that fixes it.

### Windows

1. Install Git for Windows if you do not have it. In PowerShell:

   ```powershell
   winget install --id Git.Git -e
   ```

   On a brand-new Windows, winget can answer `0x8a15000f : Data required by the source is missing` or `No packages were found` (its package list is not set up yet). Then download Git from [git-scm.com/download/win](https://git-scm.com/download/win) and install it with the default options instead.

2. Restart the terminal, then run the two install lines and `/reel-setup` as above.

Paths with spaces and non-Latin letters (for example `C:\Users\Анна\Видео`) are fine.

### Linux (Ubuntu, Zorin OS, Mint)

1. Make sure `git`, `curl` and `tar` are there:

   ```bash
   sudo apt install -y git curl tar
   ```

2. Run the two install lines and `/reel-setup` as above.
3. Setup ends by checking everything it installed. The headless browser needs a few system libraries that a desktop usually has already; a server or a minimal install may not. If any are missing, setup stops with "SETUP IS NOT COMPLETE" and one line to copy, for example:

   ```bash
   sudo apt install -y libnspr4 libnss3 libasound2t64
   ```

   Run it, then `/reel-setup` once more: it only checks again. These are the only steps that use `sudo`, and you run them yourself.

With an NVIDIA card, install the normal NVIDIA driver from your distribution; setup brings its own CUDA libraries.

### macOS (Apple Silicon)

1. If `git` is missing, macOS offers to install the Command Line Tools the first time you type `git` in Terminal. Accept, or run:

   ```bash
   xcode-select --install
   ```

2. Run the two install lines and `/reel-setup` as above.

Everything goes into the plugin's data folder in your home folder; nothing needs `sudo`. On Apple Silicon, speech recognition runs on the Apple GPU (MLX Whisper, the same large-v3 model); subtitles and stickers use the bundled Inter font, as on every OS; anything deleted goes to the Finder Trash (`~/.Trash`).

Tools you already have can be used instead of setup's copies, all from one place: `reel-tool config paths.ffmpeg /opt/homebrew/bin/ffmpeg` (keys: `ffmpeg`, `ffprobe`, `node`, `chrome`, `yunet`, `fonts_dir`, `font_modules`, `subtitle_font`). `reel-tool doctor` prints every path in use. This works on Windows and Linux too.

## Quickstart

1. Optional: `/reel-brand` creates a brand profile (colours, fonts, wordmark, subtitle style) with contrast checks and a palette sheet. Without one, a neutral look is used. To try the looks first: `reel-tool brand example northwind` (light) or `reel-tool brand example sunrise` (dark). Several profiles are fine, one per account.
2. Put your clips in the project folder.
3. Say `/reel`, or simply "edit this", in any language.
4. The finished Reel lands in `reels-done/`. The work folder is `reels-work/<job>/`.

You do not need to write a brief. Reel Studio inspects the clips, finds the newest unused batch, skips duplicates and finished Reels, detects the language, the brand (by camera and language) and whether it is a skit or a correction of an earlier Reel, writes the full brief itself, and asks at most one or two questions, only when the answer changes the result.

Ask for something specific when you want it: "only my face, no animation", "no face, only animation", "use the Sunrise brand", "title: Stop discounting", "this was recorded over the phone" (a voice preset for weak audio).

## What you can say

| You say | You get |
|---|---|
| edit this / монтируй / zmontuj / make it nice / add anims | Hybrid: face plus full-screen animation |
| only face, no animation | Face edit with subtitles, stickers and a slow push-in |
| no face, only animation | Your voice over motion graphics |
| a clip with two roles | Skit: timing kept, emoji accents only, each voice its own subtitle colour |
| a new clip plus "this is a fix for the last Reel" | Correction: the finished cut stays, only the re-said lines change |

## Commands

| Command | What it does |
|---|---|
| `/reel` | The main entry point |
| `/reel-setup` | Installs everything; safe to repeat |
| `/reel-brand` | Brand wizard |
| `/reel-doctor` | Checks everything; `--full` also runs a test render; `--clear-cache` frees the render caches |
| `/reel-upload-page` | Phone upload page, local network and Tailscale only |

`reel-tool selftest [clip]` runs the newer checks end to end on 10 s of a clip (or a generated one) in a temp folder: tool paths, Whisper on this computer's backend, the join gate and its fix, the click scan, the eye track, the repeat pass, subtitles on the rendered timeline, the text safe box, the duplicate-title guard, anchors through a recut, the sticker safe box, the person cut-out (macOS), a calm engine scene and the Trash helper. It ends with `SELFTEST PASS` or names what failed.

`reel-tool profile` shows what this computer has (cores, RAM, every GPU with its VRAM: Apple, NVIDIA, AMD, Intel) and the profile it gets: low, mid or high. The profile sets how many render pieces and checks run at once, the intermediate size (1080p on low, 4K otherwise) and the Whisper model of the check passes; every flag those raise is judged by the large model. Speech uses the GPU on Apple Silicon and NVIDIA; AMD and Intel GPUs are detected, and speech runs on the CPU there until the Vulkan backend. `reel-tool config profile low|mid|high|auto` overrides it.

`reel-tool replay --sample` rebuilds the bundled 11 s synthetic sample (`samples/replay`) from its recipe with no Claude step, through every machine stage (cut pieces, Whisper checks, joins, clicks, eye track, subtitles, voice chain, render, repeats, gate), and compares the result with its golden file: length, cut count, picture (SSIM), loudness, clicks at the joins, the gate rows and the transcript. It ends with `COMPARE PASS` or names what differs, and writes `replay-sample/timings.json` (seconds and peak RAM of every stage). `--profile low` uses one render worker and Whisper small (downloads about 0.5 GB once), `mid` two workers and Whisper medium. The first run takes a few minutes on a Mac with Apple Silicon, longer on a computer without an NVIDIA GPU.

Every delivered Reel also gets a `recipe.json` in its job folder: every decision (takes and cut points in source seconds, fades, mutes, words, title, stickers, scenes and their anchors, brand, render settings). `reel-tool replay <recipe.json> [--source clip] [--compare golden.mp4] [--save-golden file.mp4]` rebuilds that Reel the same way, for example on another computer or after an update.

## Quality gates

A Reel is delivered only if it passes all of these: format; title, subtitles and stickers inside the part of the screen Instagram leaves free (measured in real pixels); motion, and animation that keeps moving; no dead stretches; safe zones (nothing under the subtitles or Instagram's buttons); every circle really round on every frame; scene variety across your last Reels; no dropped stickers and a minimum hold for every text; only your own words on screen; no health or income claims in visuals; -14 LUFS; stutter passes on the cut and on the final; no word lost in the cut; no repeated phrases, and no hidden restart in a word-by-word pass over the finished audio; every join cut in room noise; no mouth clicks in pauses; every look-away covered by animation (or named for re-recording) and the title off the eyes; eye contact and idle-mouth reviews; and a visual review.

A stray sound in a finished Reel is checked in a fixed order: the sound effects and transitions at that moment first, then joins and clicks, the speech last (`reel-tool sound <job> <seconds>`).

## Phone uploads

`/reel-upload-page` starts a small page: open the printed link on your phone, on the same Wi-Fi or over [Tailscale](https://tailscale.com). Clips land in the input folder with an optional note; finished Reels can be downloaded from the same page, and on an iPhone the **To gallery** button hands them to the SaveReel shortcut, which saves them to Photos. The page installs SaveReel itself: **Install SaveReel**, **Open** (in Shortcuts), **Add Shortcut** (a signed file served by your computer, see `upload-page/shortcut/`). The page speaks English, Russian and Polish (from the phone's language) and its **How to** button plays the iPhone tutorial from your computer. It refuses any address outside private networks and your tailnet, and the link carries a private key. Do not forward the port to the internet.

Keep it running without a session (user level, no administrator rights):

| | |
|---|---|
| `reel-tool autostart on --folder "<videos folder>"` | Starts the page at every login: a Task Scheduler task on Windows (Startup folder if that is not allowed), a LaunchAgent on macOS, a `systemd --user` service on Linux (desktop autostart if there is no user systemd) |
| `reel-tool autostart off` / `status` | Stops starting it / shows what is set up; the files it made go to the Recycle Bin or Trash |
| `reel-tool shortcut on` / `off` | A desktop icon that starts the page and shows the phone link as a QR code |
| `reel-tool phone-link --start --open` | The same from the command line: prints the link and a QR code |
| `reel-tool config upload_page.port 5081` | Another port, if 5080 is taken (the page never shares a port with another program) |

## Configuration

`reel-tool config` shows the settings; `reel-tool config output_folder "D:/Reels"` changes one. Keys: `default_format` (hybrid, face, faceless), `default_brand`, `input_folder`, `output_folder`, `work_folder`, `language`, `whisper_model`, `whisper_backend` (`auto` = MLX on Apple Silicon, else faster-whisper; `mlx`, `faster`), `cache_days`, `cache_keep`, `quality` (`v2` default, `v1` = the 1.0 settings), `camera` (`normal` default; `calm` = no shake, jitter or wobble anywhere and at most 1-2 gentle punch zooms, with the motion gates lowered to match), `render_workers` (`auto` = up to 4 cut pieces built at once; `1` for a slow or busy computer), `safe_box` (the free part of the screen, default `{"x": [70, 1010], "top": 100, "bottom": 1720, "buttons": [1270, 1800, 950]}`; change it only if Instagram's layout changes), `profile` (auto, low, mid, high: see `reel-tool profile`), `intermediate` (auto, 4k, 1080), `check_model` (auto = the profile's, small; `large-v3` finds more stutters, about 3x slower), `paths.*` (see macOS above; `paths.personseg` points at your own person cut-out tool). A `reel-studio.json` in a project overrides them for that project. Subtitle style lives in the brand profile.

Your data (brands, the variety ledger, your bespoke scenes, the list of clips already edited) and the installed tools live in the plugin's data folder (`~/.claude/plugins/data/reel-studio-siroxygenfish`) and survive updates. Uninstalling removes it unless you use `claude plugin uninstall --keep-data`.

## Good to know

- Text and stickers stay inside the part of the screen Instagram leaves free on a phone: not under its buttons on the right, its caption at the bottom, its top bar, or the side margins tall iPhones crop. Subtitles and the title are measured in real pixels and made smaller where needed.
- "Put me in front of this photo": on a Mac, the speaker is cut out of every frame (Apple's built-in person detection, nothing downloaded; the Command Line Tools from step 1 of the macOS install build the small tool on first use) and the photo goes behind them. Windows and Linux have no such cut-out: the photo is shown as a card instead.
- After a recut, the animations, stickers and title end follow their words (`reel-tool anchors`), so a shorter pause does not shift the visuals off what is being said.
- Your original files are never changed or deleted. A new version of a Reel moves the older one to `reels-done/_old/`.
- Each Reel takes about 15-40 minutes of Claude's work, because the animations are designed for your script. On a Pro plan, a long Reel can use a good part of a usage window.
- Render caches (often 1-2 GB a job) are removed automatically for jobs delivered more than 14 days ago; the newest 5 keep theirs.
- Video quality: every Reel is built from one lossless 4K intermediate with BT.709 colour throughout (HDR iPhone clips are tone-mapped once, on the GPU when ffmpeg can, else on the CPU) and encoded at x264 slow CRF 16. That needs more disk: about 1.3 GB of render cache per 30 s Reel (about 2.3 GB from HDR iPhone originals), plus the same again for a moment while it renders; the cache cleaner removes it like the other caches. The finished files are roughly 2x bigger than in 1.0. `reel-tool render <job> --old-quality` (or `reel-tool config quality v1`) gives the 1.0 settings back. In Instagram, turn on **Upload at highest quality** (settings search: quality).

## Licence

MIT, see [LICENSE](LICENSE). Third-party parts and their licences: [THIRD_PARTY.md](THIRD_PARTY.md). Heavy third-party tools are downloaded during setup, never bundled.
