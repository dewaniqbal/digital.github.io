---
name: flow-video
description: Turn a script into Google Flow prompts, then finish the clips.
version: 0.1.0
metadata:
  hermes:
    tags: [video, google-flow, veo, captions, bengali]
---

# Flow video

The user makes the talking clips in Google Flow. This skill does the work before and after:

1. script → one ready-to-paste Flow prompt per clip
2. downloaded clips → one finished video with captions, music, logo and even sound

It needs only Python and ffmpeg: no GPU, API key, model download or pip install.
It does not make the clips itself and cannot open Flow. Clips use the user's own Flow credits.

## When to use

- The user sends a script and wants a presenter video made with Flow or Veo.
- The user sends clips and wants them joined, or wants Bangla, Hindi or English captions.
- To make a photo speak without Flow, use the `free-lipsync` skill.

## Setup (once)

```bash
sudo apt install ffmpeg fonts-noto-core
python3 "${HERMES_SKILL_DIR}/scripts/flow_video.py" doctor
```

Below, `FV` means `python3 "${HERMES_SKILL_DIR}/scripts/flow_video.py"`. Use a new `--out` folder for each video.

## Part 1: script to prompts

1. Ask only for what is missing, in one message: who the presenter is, the place, and the shape
   (`16:9`, `9:16`, `1:1`, `4:5`).
2. If the presenter is a real person, ask whether it is the user (`self`) or someone who agreed (`consent`).
   Use `ai` for an invented person. Stop if a real person did not agree.
3. Save the user's exact words in `script.txt` and run:
   ```bash
   FV plan --script script.txt --rights self --setting "modern studio, warm lamp" \
     --aspect 16:9 --seconds 8 --language bn --out output/NAME
   ```
   Labels such as "Problem (0-4 seconds):" are removed. Set `--seconds` to the clip length Flow offers the user.
4. Read `output/NAME/plan.json` and improve it: check each `mood` and write one simple English `action` per clip.
   Moods: `concerned`, `empathetic`, `explaining`, `serious`, `excited`, `smiling`.
   Do not change the spoken words without asking. Then run:
   ```bash
   FV prompts --plan output/NAME/plan.json --out output/NAME
   ```
5. Send the user each prompt from `prompts.txt` as its own code block, with these instructions:
   - Add the same 1 to 3 reference pictures to every clip: a clear front face, and the clothes and place.
     Single pictures, not a sheet with many faces and labels.
   - Download each clip at the largest size and send them back in order.

Tell the user about health, sexual, income or "best" claims they may not be able to prove. Do not dress a presenter
as a doctor unless they are one, and do not present an AI person as a real customer.

## Part 2: clips to finished video

```bash
FV finish --plan output/NAME/plan.json --clips 1.mp4 2.mp4 --out output/NAME
```

- Optional: `--music song.mp3`, `--logo logo.png`, `--font "Noto Sans Bengali"`, `--no-captions`, `--keep-ends`.
- Clips made without a plan: use `--script words.txt` instead of `--plan`, with an empty line between clips.
- It writes `final.mp4`, `captions.srt` and `check.jpg`.

Then:

1. Pass on every line in `warnings`.
2. Look at `check.jpg`: captions readable, face the same in every clip.
3. Caption times are worked out from pauses in the voice, not from speech recognition. They are right only if the
   presenter says exactly the written words. If a clip says something else, correct `say` in the plan and run again.
4. Ask the user to watch with sound. Bad lips, hands or a changed face must be made again in Flow; this skill
   cannot repair them. If only the sound is late, use the `video-qc` skill.

## Files

- `scripts/flow_video.py`
