---
name: avatar-video
description: Turn a script into an avatar, lip-sync or product ad video.
version: 0.3.0
metadata:
  hermes:
    tags: [video, avatar, lipsync, voice, captions]
required_environment_variables:
  - name: FAL_KEY
    prompt: fal.ai API key
    help: Create one in the fal.ai dashboard. Generation is paid.
    required_for: Creating the talking video
  - name: ELEVENLABS_API_KEY
    prompt: ElevenLabs API key
    help: Create one in your ElevenLabs account. Not needed if you bring your own recording.
    required_for: Creating the voice
---

# Avatar video

Turn a script into a finished video. Three modes:

- **Product ad** (script sent, presenter handles a product): follow "Product ad from a script".
- **Talking avatar** (photo, no product handling): follow "Avatar or lip-sync".
- **Lip-sync** (existing video, new words): follow "Avatar or lip-sync".

## When to use

- The user sends a script and wants a video, or asks for a product or UGC-style ad.
- "Make an avatar video", "make this photo talk", "lip-sync this video", "dub this clip".
- Not for ordinary editing with no talking face.

## Setup (once)

```bash
python3 -m venv ~/.hermes/avatar-video-venv
~/.hermes/avatar-video-venv/bin/pip install -r "${HERMES_SKILL_DIR}/scripts/requirements.txt"
```

In every command below, `AV` means:
`~/.hermes/avatar-video-venv/bin/python "${HERMES_SKILL_DIR}/scripts/avatar.py"`

Run `AV doctor` and fix anything marked MISSING. ffmpeg comes from the system package manager.

## Before you start

1. **Face and voice.** If it is a real person, ask whether it is the user or someone who agreed to this.
   Stop if not. Never make a real person appear to say something without their agreement.
2. **Upload.** Tell the user the photo or video and the voice are uploaded to fal.ai, and the script to ElevenLabs.
3. **Inputs.** You need a source (photo or video), a script or recording, a voice ID (only if creating a
   voice; the user copies it from ElevenLabs, never invent one), and the shape: `9:16`, `16:9`, `1:1` or `4:5`.

## Product ad from a script

The user sends a script; you do the rest. Ask only for what is missing, in one message: product photo,
voice ID, who the presenter is, and the shape (`16:9` or `9:16`). Remember the answers for the next script.

1. **Plan.** Copy `${HERMES_SKILL_DIR}/templates/ad.json` to `output/NAME/ad.json` and fill it in.
   Paths in it are relative to that file.
   - Split the script into scenes at sentence ends. Keep the user's words. At most about 18 words per scene
     with `veo` (8 s limit), or 35 with `kling` (15 s limit, the default and cheaper).
   - Give each scene ONE simple action: talks with one hand; lifts the pack beside their face; looks at the
     pack, then back to camera and smiles. The pack must never cover the mouth.
   - Show the pack clearly in the last scene.
   - `"continue": true` starts a scene from the last picture of the scene before, for example when the pack
     is already in the hand. Without it, the scene is a clean cut back to the first frame.
   - `presenter_rights`: `"ai"` for an invented character, `"consent"` only if the user confirmed that the
     real person agreed. Use `presenter_photo` for a real person or a fixed AI character. Use `first_frame`
     instead if the user already has the complete picture.
   - Bengali script: read `references/bengali.md` and set `language` and `font`.
   - Point out health, income or "best" claims that the user may not be able to prove. Do not write lines
     that present the AI presenter as a real customer.
2. **Price.** `AV ad --plan output/NAME/ad.json --out output/NAME` prints the estimate and spends nothing.
   Show the user the scenes and the price, and ask for one approval covering both.
3. **First frame.** Add `--approve AMOUNT --frame-only`. Compare the pack with the real photo and show it
   to the user. If it is wrong, edit `setting` or `presenter` and run again. This is the cheap place to fix things.
4. **Make the video.** Run again with `--approve AMOUNT`, without `--frame-only`. AMOUNT is a limit for the
   whole folder: the script stops before going over it. Never raise it without asking.
   If it is interrupted, run the same command again. Finished steps are not charged again.
5. **Check.** If the `video-qc` skill is set up, each scene is measured automatically: a constant sound delay is
   corrected for free, and if the score is below `min_lipsync` the next model in `lipsync_models` is tried
   (inside the approved limit) and the best result is kept. Report the scores and any WARNING.
   Then open `final.mp4`. Look at the label in every scene, the hands and the mouth. Tell the user what
   looks wrong. To redo one scene, change its `action` and run again; only that scene (and scenes that
   continue from it) is charged.

## Avatar or lip-sync: choose the model

| Source | Model | Use it for | About |
|---|---|---|---|
| Photo | `kling-pro` (default) | Final avatar video | $0.115/s |
| Photo | `kling-standard` | Cheap test | $0.056/s |
| Photo | `omnihuman` | More body movement; under 30 s at 1080p, under 60 s at 720p | $0.16/s |
| Video | `sync-pro` (default) | Final lip-sync or dubbing | $0.083/s |
| Video | `sync` | Cheap test | $0.05/s |
| Video | `latentsync` | Second try, cheap for long clips | $0.20 up to 40 s |

Prices change. Check the model page on fal.ai before a large job.

## Avatar or lip-sync: steps

Use a new `--out` folder for each video.

1. **Script.** Write it for speaking: short sentences, numbers as words. About 2.5 words per second.
   Get the user's approval of the text.
2. **Voice.** Skip this if the user has a recording.
   ```bash
   AV voice --script script.txt --voice-id VOICE_ID --out output/my-video
   ```
   Let the user listen. Fix pronunciation NOW: a new voice later means paying for the video again.
3. **Cost.** Run without `--yes`. It prints the estimate and generates nothing (exit code 2 is normal).
   ```bash
   AV generate --source face.jpg --audio output/my-video/voice.mp3 --model kling-pro --out output/my-video
   ```
4. **Generate.** Only after the user approves that cost, run the same command with `--yes`.
   If it is interrupted, run the same command again: it resumes the paid job.
   Do not use `--new-job` without new approval, because it charges again.
5. **Finish.** Use the `raw-….mp4` path printed by step 4. Omit `--words` for no captions, or if the user
   brought their own recording.
   ```bash
   AV finish --video output/my-video/raw-ID.mp4 --audio output/my-video/voice.mp3 \
     --words output/my-video/words.json --aspect 9:16 --out output/my-video
   ```
   Optional: `--music song.mp3` (lowered while the voice speaks), `--font "Noto Sans"`.
6. **Check.**
   ```bash
   AV check --video output/my-video/final.mp4 --audio output/my-video/voice.mp3 --out output/my-video
   ```
   Then run `video-qc` on `final.mp4` if it is set up.
   Look at `check.jpg` for a warped mouth or teeth. Whatever the scores say, ask the
   user to watch with sound before calling the video finished.

For Bengali, read `references/bengali.md` first.

For the first video, do a 5 to 10 second test before the full script.

## If the lip-sync looks wrong

Read `references/lipsync-quality.md`. Change one thing at a time; each retry costs money.

## Files

- `scripts/avatar.py`
- `scripts/requirements.txt`
- `templates/ad.json`
- `references/bengali.md`
- `references/lipsync-quality.md`
