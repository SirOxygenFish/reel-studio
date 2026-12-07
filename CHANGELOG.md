# Changelog

## 1.6.0 (2026-12-07)

Faster checks, fewer false alarms, more real stutters found, the same look on every OS, and hardware profiles.

### Speed
- **Check passes on Whisper small, every flag judged by the words model:** the stutter bursts and the word-by-word repeat pass are heard by a small, fast model (`check_model`, per profile); a flag counts only after the words model (`whisper_model`, large-v3) hears it too. Measured on a 60 s hybrid Reel on an M4: stutter on the cut 282 -> 80 s, repeats 52 -> 14 s; the bundled sample replays in 59 s (was 156 s)
- **The final stutter pass checks only the joins** (+-1.5 s): the rest of the final is the checked cut. `stutter --final --whole` for all of it
- Burst transcriptions shared by both stutter passes; no temperature fallback on 0.2 s fragments; a Whisper hallucination loop (more than 5 words a second) is dropped before the repeat search
- **`reel-tool cutchecks <job> [--fix]`:** wordcheck, stutter, joins, clicks and gaze side by side, as many at once as the profile allows
- **1080p intermediate on the low profile** (`reel-tool config intermediate 4k|1080`); mid and high keep the 4K lossless base
- **The stutter check keeps within a time budget on the low profile** (`check_budget`, 25 s per second of audio, at least 10 min; `reel-tool config check_budget N`, 0 = none): it measures its own speed as it goes, runs the coarse pass first, then the fine pass, then the judging, and whatever it had no time for becomes "listen" (UNCHECKED stretches, flags not judged), a review in the gate instead of a check that never finishes. Healthy low computers never reach it; a starved one (the 1.6.0 lab: Windows on 4 cores capped at 40 % while Defender and Windows Update ran) needed over an hour. `reel-tool replay` gives a low-profile stutter pass twice its budget plus 10 min, and caps it at 30 min only when a large model judges its flags on a computer without a GPU
- Tried and dropped: packing many bursts into one Whisper window (10x faster, but Whisper then "corrects" the very fragments that show a restart)

### Stutter judgement (recall)
- The old vote re-heard the whole stretch and voted a flag down whenever Whisper smoothed the repeat away, which it does to real repeats: 0 of 6 test stutters spliced from a real voice were confirmed. Now: a repeat the approved words also have twice is the script ("Kto... / Kto..."), not a stutter; a flag the words model does not hear in its two parts alone is dismissed; heard alone and confirmed by the vote -> CONFIRMED; heard alone but not by the vote -> **listen**, and the gate's new row "stutter flags to listen reviewed" asks for `reel-tool mark <job> stutter "..."` after a `vote`. Test stutters surfaced: 3 of 6 with the small check model, 5 of 6 with `check_model large-v3`; no false alarms on clean speech
- The repeats pass: a REPEAT from the small model is re-heard by the words model before it counts (the "ej ej" false alarm that failed a low-end Windows gate)

### Hardware profiles
- **`reel-tool profile`:** cores, RAM, every GPU with its VRAM (Apple Metal, NVIDIA CUDA, AMD and Intel via the registry on Windows and /sys on Linux, ROCm noted), the profile low | mid | high and a time estimate from the replay lab. Doctor prints it. Override: `reel-tool config profile low|mid|high|auto`
- The profile sets render workers, the intermediate size, the checks at a time, the check model, the judging model (medium on low: it judges every flag, re-hears the cut and the final; large-v3 on mid and high) and the browsers per scene (low 2, mid 3, high 4). The judging model is loaded only when a flag needs it, after the check model is gone, so a low computer holds one model at a time. AMD and Intel GPUs are detected and reported; speech runs on the CPU there until the Vulkan backend (1.7). Nothing assumes CUDA

### Setup
- **Setup checks its own work:** it ends with `reel-tool doctor --full` (imports, binaries, the browser, a Whisper load, the voice chain, an engine render) and says "finished" only if all pass; otherwise it stops with each failure and its fix and marks those stages to redo
- **Setup fetches the profile's check and judging models** with the words model (low: large-v3, small, medium; mid/high: large-v3, small), so no check downloads one in the middle of an edit; an install that lacks one fetches it on the next `reel-tool setup`

### Fixes
- **The voice chain never stops a render:** every denoiser try (DeepFilterNet, then RNNoise, then afftdn, then none) writes its own file and is checked (length, finite, not silent) before it is used, so a timed-out DeepFilterNet's half-written file can no longer pass as the fallback's output; DeepFilterNet waits 8x the voice's length (4 to 15 min) instead of always 15 min; a de-esser with no 5 kHz band to measure leaves the voice as is (it crashed a render on a starved low-end Windows)

### Look
- **Inter (subtitles, title, stickers) and Noto Sans Symbols 2 ship with the plugin** and are used on every OS: a Reel looks the same on Windows, Linux and macOS (Windows used Segoe UI Black). A brand that names a Segoe UI weight keeps it on Windows. The recipe records the font files' sha256
- **Title after the hook:** `reel-tool subs --title-start S` (the title fades in after a clean hook line); stickers, anchors and the safe box follow
- **Subtitles moved for a stretch:** `--subs-at "a-b:top,c-d:chest"` (above the head, on the chest) for gestures that fill the lower frame; the safe-box fit measures every moved line

## 1.5.1 (2026-12-05)

Replay: every Reel can be rebuilt from its recipe with no Claude step, so the engine can be tested on any computer. The first replays on clean Ubuntu 24.04 and Windows 11 machines (CPU only, three hardware sizes) found three bugs that stopped a newcomer's install or first render; all three are fixed here, with two README gaps. Results: the sample and a real 60 s hybrid Reel replay to PASS on Ubuntu and Windows at every size (one low-end Windows run: two gate rows flagged by Whisper small's false alarms).

- **Recipe:** `reel-tool deliver` writes `recipe.json` in the job folder (`reel-tool recipe <job>` any time): the source clips by name, size and sha256; the cut in source seconds with joins, fades, mutes and the approved words; the brief, title, subtitles settings, stickers, hybrid segments with scene text and word anchors; the job's bespoke scenes, library scenes it uses, photos and the brand folder (embedded); the reviews; the render settings and the hardware it was made on; the result (length, sha256, loudness, gate rows, final transcript)
- **Replay:** `reel-tool replay <recipe.json> [--source FILE] [--profile low|mid|high] [--out DIR]` writes the job from the recipe into a folder of its own and runs every machine step (pieces, wordcheck, stutter, joins, clicks, gaze, subs, render, repeats, gate) in plain Python on Windows, Linux and macOS. `timings.json`: seconds and peak RAM of the whole process tree per stage. Nothing of the user's config, brands, ledgers or library is touched (`RS_BRANDS` keeps the replay's brand, theme and variety ledger apart)
- **Golden compare:** `--compare golden.mp4` (or `--save-golden` to make one): length within 0.1 s, the same cut count, SSIM of 12 frames, loudness within 0.5 LU, no new clicks at the joins, every gate row that passed for the golden, and the final transcript (a smaller Whisper model may mishear more; the check allows for it). Exit 0 PASS, 2 FAIL
- **Sample:** `reel-tool replay --sample` runs the bundled 11 s synthetic clip against its golden file as an engine self-test
- psutil joins the Python packages (peak RAM of a replay)
- **Fixed (Windows):** on a new Windows without the Microsoft Visual C++ runtime, torch and faster-whisper could not load ("Could not find module ... ctranslate2.dll"): every speech step and the voice chain failed, although setup said it was done. Setup's new `vcruntime` stage puts a private copy of the runtime DLLs (the msvc-runtime wheel) next to its own Python, with no administrator rights; doctor points to `reel-tool setup --only vcruntime`. Found by the first replay on a clean Windows 11
- **Fixed (Windows):** setup stopped at once with `unzip: command not found` when Git for Windows came without unzip (Git 2.56 from git-scm.com): the uv download is now unpacked with Windows' own tar.exe, or PowerShell
- README (Windows): `claude` not recognized after the CLI installer (its folder not on PATH): how to add it
- README (Windows): what to do when winget answers `0x8a15000f` on a brand-new Windows (download Git from git-scm.com)
- **Fixed (Linux):** on Ubuntu 23.10+ (AppArmor blocks the user namespaces Chrome's sandbox needs) the animation engine's browser never started and every hybrid render failed with "visuals failed". The engine now checks once and runs the browser with `--no-sandbox` there (it opens only its own local pages); `reel-tool doctor` has a "browser starts" row. Found by the first replay on a clean Ubuntu 24.04

## 1.5.0 (2026-12-04)

Text that stays where Instagram leaves it visible, visuals that stay on their words through recuts, and a photo behind the speaker.

### Safe box
- **Title and subtitles in real pixels:** `reel-tool textsafe <job>` draws every title and subtitle line with libass (the same renderer as the burn-in), in its final animation state, and measures fill, outline and shadow against the safe box: x 70-1010 (tall iPhones crop ~16 px per side), y 100-1720 (top bar, caption), and nothing right of x 950 in rows 1270-1800 (the right-side buttons). `reel-tool subs` fits what does not fit by making that line or the title smaller; `render` refuses a subs.ass that still fails (exit 3, `--no-safe-check` skips); the gate checks it again. Subtitle lines now centre on x 510, clear of the buttons
- **Stickers in the same box:** every combo, pop and arrow is placed only where it stays inside the safe box at rest, tilt included; anything that still ends up outside stops the render (exit 3). New chest zone `CH`; the lower strip `LO` now ends above the caption. `RS_VISUALS_PLAN_ONLY=1` checks a plan without rendering
- The box is one setting: `safe_box` in the config

### Timing
- **Subtitles on the rendered timeline:** every tool that turns piece times into Reel times (subtitles, `words.json`, sheets, stutter, wordcheck, gaze, recut, the cut blends) now uses the length the render really makes (whole frames), so text never drifts from the picture, even after hand edits to `cut.json`
- **Anchors:** `reel-tool anchors <job> --pin` holds every time in visuals.json (segments, beats, cutaways, title end, numeric scene times, bgswap) as "word N + offset". After a recut, `reel-tool subs` moves them onto the new words and renumbers `"@N"` word refs inside scenes (old and new words matched by text), and lists any time whose word was cut out
- The sticker planner now uses the title's real end from `reel-tool subs` (it assumed 7 s when visuals.json gave none, and dropped stickers above the head for nothing)

### Photo behind the speaker (macOS)
- `"bgswap": {"t0", "t1", "image", "fade"}` in visuals.json: the speaker is cut out of every real frame of that stretch with Apple Vision person segmentation and the photo goes behind them, with a soft fade back to the room. The small Swift tool is built on first use with the Command Line Tools (nothing is downloaded) and cached; mattes are cached per cut. On Windows and Linux the render stops before any work with a clear message (show the photo as a card instead); `reel-tool doctor` says whether the cut-out is available
- `reel-tool bgphoto <job> <photo> [--clean X0,Y0,X1,Y1 ...] [--text-only]` prepares the photo: cover 1080x1920, light blur, a little darker, and paints out someone else's burned-in title, subtitle or player icon

### Guards and speed
- **Duplicate-title guard:** `reel-tool subs` refuses a title that another job or a delivered Reel already has (a copied job or an old command line carries the previous Reel's title); `--same-title` when it is meant, and a correction keeps its own Reel's title. Delivered titles are now kept in the jobs ledger
- **Pieces in parallel:** cut pieces are built `render_workers` at a time (auto: up to 4), each cut straight out of its source with an input seek, so a long prompted shoot never gets decoded whole
- **Background waits** (skill): wait for the task's notice, or on its process id or a DONE line; never on `pgrep -f "<command>"`, which also matches the waiting loop and never ends

### Checks
- Gate: new row "title and subtitles inside the safe box"
- Selftest: subtitles on the rendered timeline, the text safe box with an over-long title, the duplicate-title guard, anchors through a recut, the sticker safe box, the person cut-out (macOS) or its message (Windows, Linux); pieces built in parallel
- Skills: the safe box, anchors, the photo behind the speaker, a false start hidden inside a take's first word (heard as a stray sound), background waits
- README: speech on Apple Silicon runs on the Apple GPU (the Requirements line still said CPU); Install now starts with how to get the `claude` command when only the desktop app is installed

## 1.4.0 (2026-11-23)

Editing checks that catch what viewers hear and see, a calm camera setting, and Apple Silicon as a first-class platform.

### Cutting and sound
- **Join gate:** `reel-tool joins <job>` measures every join on the source audio: the cut must sit in the clip's own room noise (the 90th percentile of its long pauses), with at least 80 ms of it on both sides. `--fix` moves failing edges into room noise (up to 0.6 s, never across sound, never into a neighbouring piece); where none is in reach, the edge goes to the quietest point outside the word and gets its own short fade that ends before the word (or starts after it). The gate runs it on every Reel
- **Per-cut fades:** a piece can carry its own `fade_in` / `fade_out`; `reel-tool recut <job> --fade K in|out MS` sets one by hand (3-60 ms; the defaults stay 20 / 30 ms)
- **Mouth clicks:** `reel-tool clicks <job> [--mute]` finds isolated clicks and ticks in pauses and silences them at render; clicks on a word onset are listed and left alone. The gate fails on unmuted isolated clicks
- **Word-by-word repeat pass:** `reel-tool repeats <job>` splits the finished audio at every pause (0.15 s, then 0.08 s) and transcribes each part alone, so a restart Whisper would merge ("we we can") is heard; every double is compared with the cut's own words. The gate runs it on the final file
- **A stray sound:** `reel-tool sound <job> <s>` lists the sound effects and animation transitions at that moment first, then the joins, fades and clicks, and only then points at the speech. The render keeps `sfx_events.json` for this

### Eyes
- **Eye-contact tracker:** `reel-tool gaze <job>` measures every frame of the cut (head turn, eyes off the lens, lids down, face gone, against the speaker's own baseline) and lists the look-away runs. The gate requires each one under an animation segment, or reviewed (`reel-tool mark <job> gaze "..."`)
- **Title off the eyes:** the gate compares the title box with the eye line while the title shows, and prints the `--title-margin` that puts it above the eyes or on the chest

### Camera
- **Calm camera, a setting:** `reel-tool config camera calm` (default `normal`): no shake, jitter or fast wobble anywhere in the engine, a soft nod instead of head jitter for talking figures, no kick on hard cuts, at most 2 punch zooms per segment, each a slow ease in and out. The motion gates go down to match (1.0, animation 1.2)

### Apple Silicon, Windows, Linux
- **MLX Whisper:** on Apple Silicon speech runs on the Apple GPU (mlx-whisper 0.4.3, the same large-v3 model in MLX form) behind the same interface, for analyze, vote, wordcheck, stutter and the gate. `whisper_backend` (`auto`, `mlx`, `faster`) picks it; Windows and Linux keep faster-whisper (CUDA or CPU). Setup installs it on Apple Silicon, also for existing installs (`reel-tool setup --only whisper`)
- **Inter for Segoe UI:** on macOS and Linux, subtitles, stickers and text pops use Inter (OFL, 4.1, pinned by SHA-256) where Windows uses Segoe UI, weight for weight; existing installs fetch it at the next setup
- **One paths config:** `paths.ffmpeg`, `ffprobe`, `node`, `chrome`, `yunet`, `fonts_dir`, `font_modules`, `subtitle_font` in the config point Reel Studio at tools you already have; `reel-tool doctor` prints every path in use and checks each one
- **Trash:** anything Reel Studio removes goes to the Recycle Bin on Windows, the Finder Trash (`~/.Trash`) on macOS and the freedesktop Trash on Linux, never a permanent delete
- `reel-tool selftest [clip]`: the checks above end to end on 10 s of a clip, in a temp folder

### Fixed
- PyAV is pinned below 17: PyAV 17+ breaks faster-whisper 1.2.1's audio decoding (fresh installs failed at the first analyze); setup repairs existing installs
- `reel-tool sheets` (the eye and mouth sheets) looked for pieces under the 1.0 cache name since quality v2; render, `pieces` and the checks now share one cache key (which also covers a piece's fades and mutes)

## 1.3.4 (2026-11-17)

Phone uploads go up as one streaming request per file again, the way they did before resumable uploads (iPhone Safari always got the answer to that). Only if that request breaks does the page go on in 16 MB pieces from the byte the computer already has; the .part file, the duplicate check and the upload log stay. Pieces are sent straight from the file again (1.3.3 read each one into memory first, which did not help on the iPhone). The upload log now says for every file whether it went up in one request or in pieces, with the speed, and which page version the phone runs; the page itself is never cached, and a tab left open on an older page reloads itself.

## 1.3.3 (2026-11-17)

Phone uploads from iPhone Safari get each piece's answer at once again: every 16 MB piece is read into memory and sent as plain bytes instead of as a slice of the picked file (iPhone Safari did not finish a request whose body is a slice that ends before the end of the file, so every piece waited for the 8 s check). The 8 s check stays as a safety net.

## 1.3.2 (2026-11-17)

Phone uploads no longer stall between pieces: the computer closes the connection after every piece, so iPhone Safari opens a fresh one instead of sitting about 45 s on a reused one; a piece that went out but got no answer is checked after 8 s and the upload goes on at once, and a hung connection is noticed after 15 s (longer on slow lines) instead of 45 s.

## 1.3.1 (2026-11-14)

Phone uploads survive interruptions and are never sent twice: the page sends 16 MB pieces and continues from the last byte that arrived after a dropped connection, a page reload or a computer restart (a half file is a hidden .part until complete; stale ones move to `_deleted` after 24 h); a file that already arrived (same name and size) is answered "already received" instead of being uploaded again; each file shows uploading %, received, already received or error, retrying; the page says when the iPhone is still preparing long videos; every upload start, finish, abort and duplicate is logged in `_deleted/uploads-log.txt` in the output folder.

## 1.3.0 (2026-11-09)

Finished videos on the phone page: watch them inline in full quality as poster cards, with a "New" badge until first played; the delete button moves a video to `_deleted` in the output folder with Undo and "Recently deleted" to restore it, and after 30 days it goes to the Recycle Bin / Trash (never a permanent delete). Delete, restore and played are POST only, from the page itself. English, Russian and Polish.

## 1.2.0 (2026-11-05)

Setup that shows every click, in one chat from start to finish.

- Tutorial 1 rebuilt (about 80 s, English, Russian, Polish): the </> Code tab, the two Remote Control switches, a new chat on This computer in a folder you create (it becomes the videos folder), Opus 5.5 with Effort High, Auto permissions, pasting the install prompt, then /reload-plugins
- The install prompt installs the plugin first (seconds), then runs the long setup, and uses the chat's own folder as the videos folder
- No more "close this session and start a new one": the install chat stays the everyday chat; /reload-plugins turns Reel Studio on in it (fallback: quit and reopen the app, then open the same chat)
- Start here guides follow the video step by step; after setup Effort can go down to Medium; questions later, Tailscale included, go to the same chat
- Tutorial gate allows up to 90 s for Tutorial 1

## 1.1.0 (2026-11-03)

For people who only use their phone.

### Getting started
- "Start here" guides in English, Russian and Polish: every step in order, from the desktop app to the daily routine
- An install prompt (three languages) to paste into Claude Code: it checks the computer, shows (never runs) any step that needs administrator rights, installs the plugin and its tools, turns on the upload page autostart and ends with the phone link as a QR code
- Two tutorials made with the motion engine, in three languages: the computer settings (16:9) and the iPhone routine (9:16, played offline by the upload page)

### Phone
- Upload page in English, Russian and Polish, picked from the phone's language, with a How to button and a Home Screen icon
- SaveReel from the page: it serves a signed SaveReel shortcut (Install SaveReel, Open in Shortcuts, Add Shortcut); without it, a share-sheet Save to Photos over HTTPS or a plain download with four steps. `reel-tool savereel build|sign|check` rebuilds and re-signs it on a Mac
- `reel-tool autostart on|off|status`: the page starts at every login without a session (Task Scheduler or the Startup folder on Windows, a LaunchAgent on macOS, systemd --user or desktop autostart on Linux), user level only
- `reel-tool shortcut on|off`: a desktop icon that starts the page and shows the phone link as a QR code
- `reel-tool phone-link`: the link plus a QR code in the terminal and as a page
- The page never shares a port with another program and says how to pick another one; a second start only prints the link

### Video quality
- Explicit BT.709 on every RGB/YUV conversion and on the output. Before, the sticker layer encoded with the BT.601 matrix and no tags (skin a little redder, up to 20 levels off on reds and greens) and the engine's files missed two of the colour tags
- One lossless 4K intermediate (2160x3840): the push-in is done on the 4K frame, then one Lanczos downscale to 1080x1920
- Final encode: x264 slow, CRF 16, maxrate 20M, faststart, BT.709 tags (Reels and the engine's faceless renders)
- HDR clips (iPhone HLG / Dolby Vision, PQ) are tone-mapped once, at the start: libplacebo when the ffmpeg has it and a Vulkan device works, else zscale + tonemap on the CPU
- More disk: about 1.3 GB of render cache per 30 s Reel (2.3 GB from HDR originals) plus the same again while rendering, and files roughly 2x bigger; `--old-quality` or `reel-tool config quality v1` gives the 1.0 settings back; doctor shows which HDR path this computer uses

### Engine
- Storyboards without words (tutorials), explicit sound cues, a fixed sound reference when there is no voice
- A plain `fade` transition and a still camera (`camera.still`) for screens with text to read
- Fixed: a frame landing exactly on the start of a transition showed the next scene for one frame (A-B-A flash)
- `qc.py` reports stray A-B-A frames on every run; `qc.py --flash <videos>` checks any video read-only
- `qc.py --tutorial`: the Instagram-only zones are skipped; frame sheets keep the video's shape

## 1.0.0 (2026-11-02)

First public release.

### Editing
- `reel-tool`: one command for every machine step of a Reel, called by the skills
- Automatic take selection; pause tightening that trims only true silence measured from the audio, never soft words
- Stutter passes (0.12 s and 0.04 s) and a body-jump check, run again on the final cut after tightening
- Word check: the kept audio is heard again and every word of the transcript must still be there
- Smooth camera: a slow push-in only, soft 4-frame blends on face cuts, no zoom jumps or shakes
- Optional stabilisation, used only when the measured shake drops by 30 % or more
- Voice chain with DeepFilterNet, plus `phone` and `outdoor` presets for weak recordings
- Corrections keep the finished cut and swap only the re-said lines
- Skit pauses shortened at calm frames

### Look
- Motion engine with stock scenes and a seed library of bespoke scenes; a per-brand variety ledger
- Hybrid, face-only, faceless and skit formats
- Brand wizard with WCAG contrast checks and a palette sheet; several profiles; two example brands (`reel-tool brand example`)
- Word-timed subtitles with backgrounds that stay readable on light themes

### Quality gates
- Format, motion, animation that keeps moving, dead stretches, safe zones, round circles, scene variety, dropped stickers,
  minimum text hold, only spoken words on screen, no health or income claims, -14 LUFS, stutter, lost words, eye contact,
  idle mouth, and a visual review

### Setup
- Windows x64, Linux x86-64 (Ubuntu 22.04/24.04 and derivatives) and macOS on Apple Silicon
- Everything goes into the plugin's data folder, pinned by SHA-256; nothing system-wide, no sudo
- `/reel-doctor` prints the exact command that fixes each missing piece; `--clear-cache` frees render caches
- Render caches of jobs delivered more than 14 days ago are cleaned automatically; the newest 5 always keep theirs (both settable)
