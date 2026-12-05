---
name: reel-qc
description: What each quality gate of Reel Studio measures and how to fix a failure. Read when reel-tool gate prints FAIL or a Reel looks wrong.
allowed-tools: Bash(reel-tool *), PowerShell(reel-tool *), Read, Write, Edit
---

# The gates

`reel-tool gate <job>` must end in GATE PASS. Fix the cause and run it again; never bypass it.

| Check | Means | Fix |
|---|---|---|
| format | 1080x1920, 30 fps, H.264 yuv420p, audio | re-render |
| motion | median frame change >= 1.5 in the graphics area (1.0 with `camera calm`) | more idle motion, camera moves, more elements arriving on words |
| animation keeps moving | median motion inside the animation segments >= 1.8 (1.2 with `camera calm`) | more beats per scene: drifting objects, draw-ons, rolling numbers, reactions on keywords |
| dead stretches | over 1 s with nothing moving | add motion or a change there |
| safe zones | content in the subtitle band (y 1240-1510), under Instagram's top strip (y < 120) or outside the frame for 0.5 s or more | move or shrink it; `final_qc.json` lists boxes and times |
| icons (render stops) | an icon name does not exist, it would draw an empty box | `reel-tool icon --find word`, use an existing name |
| circles | a round element off by more than 2 % on any frame | `flex:none`, equal width and height, `aspect-ratio:1`, uniform scale only; text must not stretch a badge |
| variety | bespoke share, repeats, ledger, frame similarity | new scene, new layout, new metaphor; read the failed lines. Never just rename a scene: the frames are compared too |
| only spoken words | on-screen words that are not in the speech | use the speaker's words or a visual without text; if a word is a real form of a spoken word, rephrase closer to it |
| title before animation | title still on when animation starts | `reel-tool subs <job> --title-end <t0>` |
| animation rhythm | 2.5-10.5 s segments, start and end on the face | move `t0`/`t1` to other sentence boundaries |
| title and subtitles inside the safe box | `textsafe` drew every title and subtitle line with libass and a pixel (fill, outline or shadow) is outside x 70-1010, above y 100, below y 1720, or right of x 950 in rows 1270-1800 (Instagram's buttons) | `reel-tool subs` again (it shrinks what does not fit); still failing: a shorter title or other line breaks (`--phrases`). `render` refuses such a subs.ass before it starts (exit 3) |
| no dropped stickers or pops | a beat found no room (face, subtitles, title, or the safe box) or would flash under 0.8 s | shorter label, smaller size, other moment, `"zone": "CH"` or `"TOP"`, or remove it. A render that stops with `STOP ... outside the safe box` (exit 3): the same fixes |
| no word lost in the cut | `wordcheck` re-heard the cut and a word is gone | give it back with `recut --in/--out`; a false alarm after listening: `reel-tool mark <job> words "..."` |
| no claims | health or income wording in visuals | remove the text, keep it in speech only |
| loudness | -14 LUFS +- 0.6 | the chain ran twice, or sound effects are too hot; re-render |
| voice chain | DeepFilterNet ran | a fallback ran: `/reel-doctor` |
| stutter | confirmed flags on the cut or the final | `recut --drop`, stutter again, subs, render |
| stutter flags to listen reviewed | a flag the words model hears in each part alone, but the whole-stretch vote smoothed away (the final pass checks the joins only) | `reel-tool vote <job> A-B` around it; cut a real repeat; then `reel-tool mark <job> stutter "what you decided"` |
| no repeated phrases | a 5-word run appears twice in the final speech | an extra take stayed: cut it |
| no hidden restarts (word by word) | `reel-tool repeats` split the final audio at every pause (0.15 s, then 0.08 s) and heard a word or phrase twice that the cut's words have once | `recut --drop` the extra words (times are final.mp4 seconds; `repeats.json`), stutter, subs, render |
| joins in room noise | a join's cut is louder than the clip's room noise, or has under 80 ms of it on either side | `reel-tool joins <job> --fix`: edges move into room noise; where none is in reach, to the quietest point outside the word with a short fade that does not touch the word. Then wordcheck, stutter, subs, render. One cut by hand: `recut --fade K in|out MS` |
| no mouth clicks in pauses | an isolated click or tick inside a pause | `reel-tool clicks <job> --mute`, render. Clicks right on a word onset are left (muting them eats the word) |
| look-aways covered | `reel-tool gaze` found the speaker looking away (head, eyes, lids, face gone) in a face part | cover it with an animation segment, use another take, or name the words for re-recording and `reel-tool mark <job> gaze "..."` |
| title off the eyes | the title box crosses the eye line while it shows | the fix line gives the `--title-margin` above the eyes, or on the chest under the chin |
| speech matches | final speech differs from the cut | compare `final_transcript.txt` with `transcript.txt` |
| eye / waiting-face / visual review | you must have looked | Read the sheets, then `reel-tool mark` with what you saw |
| no cuts through gestures (skit) | jump flags | `reel-tool jump`, `bestcut` |

After any change to the cut: `joins`, `stutter`, `subs` (it also moves pinned visuals onto the new words: read its `check:` lines), `render`, `gate`, in that order. Changing only a scene: `render`, `gate` (clips are cached).

## A stray sound: check the effects before the speech

When someone hears a pop, click, whoosh or "noise" somewhere, run `reel-tool sound <job> <seconds>` FIRST. It lists, in order: the sound effects the render added near that second (`sfx_events.json`), the animation transitions there (each scene change and each in/out of an animation has its own quiet whoosh or swell), then the joins, fades and clicks. Most "noises" are an effect or a transition. Only when none of these explains it, listen to the source piece (the speech itself) and only then change the cut. `--no-sfx` on render takes all effects out if the user wants none.

## Reading the contact sheet

`final_qc_sheet.jpg` shows a frame every 2 s. Check: nothing on the face, subtitles readable on every background, no text cut by the frame edge, nothing waiting empty, each animation clearly about its sentence. In animation segments the brand's soft shadow sits under the subtitle line.

## Reference numbers

Good hybrids: motion median 1.5-2.6, still frames under 5 %, 0 dead runs, 0 safe-zone issues, circles 0.00 %, -14.0 LUFS, bespoke 100 %.
