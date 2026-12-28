---
name: free-lipsync
description: Free local lip-sync. Video or photo plus voice, no API key.
version: 0.1.0
metadata:
  hermes:
    tags: [lipsync, avatar, video, free, local, bengali]
---

# Free lip-sync

Makes a face speak a voice recording. Runs on this computer with the open MuseTalk 1.5 model. No API key, no
account, no price per video. The voice can come from any other skill or recording, in any language.

## When to use

- "Lip-sync this video", "make this avatar say this", "dub this clip", "use my voice file with this face".
- The user wants free. Use this **instead of** the paid `avatar-video` skill unless they ask for a paid model.

Only the mouth and jaw change. It cannot create new hand movement, pick up a product or invent a new scene.

## Setup (once, about 3.9 GB of models plus PyTorch)

```bash
python3 -m venv ~/.hermes/free-lipsync-venv
~/.hermes/free-lipsync-venv/bin/pip install -r "${HERMES_SKILL_DIR}/scripts/requirements.txt"
~/.hermes/free-lipsync-venv/bin/python "${HERMES_SKILL_DIR}/scripts/lipsync.py" setup
```

Works on a VPS: 4 or more cores, 12 GB of memory and 15 GB of free disk are recommended. On a VPS without a graphics
card, first run `~/.hermes/free-lipsync-venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu`,
which avoids several GB of unused graphics-card files.

Needs ffmpeg. On a Linux server also: `sudo apt install ffmpeg libegl1 libgles2`.
Below, `LS` means `~/.hermes/free-lipsync-venv/bin/python "${HERMES_SKILL_DIR}/scripts/lipsync.py"`.

## Steps

1. **Permission.** If the face or voice is a real person, ask whether it is the user or someone who agreed. If not, stop.
2. **Inputs.** A video (best) or photo with one clear face, and a finished voice file. If only a script is given, make
   the voice first with the user's usual voice skill.
3. **Quick test.** Do 2 seconds first and look at the mouth:
   ```bash
   LS run --source face.mp4 --audio voice.mp3 --out test.mp4 --seconds 2
   ```
4. **Tell the user the time.** The command prints the time left. Without a graphics card it is slow: on a 4-core
   server with a recent Intel or AMD processor allow about 35 seconds of work for each second of video; older
   processors about 2 minutes.
   An NVIDIA card is used automatically and is far faster. For long jobs run it in the background.
5. **Full video.**
   ```bash
   LS run --source face.mp4 --audio voice.mp3 --out final.mp4
   ```
6. **Check.** If the `video-qc` skill is installed, run it on the result and report the score. Run its `fix` command if
   the sound is early or late. Then ask the user to watch it with sound.

If the voice is longer than the video, the video plays forwards and then backwards to fill the time. This looks natural for a
seated presenter, but not when someone pours water or lifts something.

## Best results

- Face the camera, mouth clearly visible, nothing in front of it (hand, microphone, product).
- The video should have at least one moment with the mouth nearly closed. The skill finds it and copies the lips from
  there. A person who smiles widely or shouts the whole time gives a weaker result.
- The mouth is made at 256 pixels, so it looks soft in very tight close-ups. A chest-up shot hides this.
- Clean voice without music. Add music afterwards.
- A photo gives a still picture with a moving mouth. A 5 to 10 second video of the avatar looks much more alive.

## Problems

| Message or problem | Do this |
|---|---|
| Graphics card out of memory | `--batch 2`, then `--batch 1` |
| Too slow | `--max-side 1280` helps a little; a graphics card helps most |
| `no face found` | Use a closer or sharper picture |
| Wrong person speaks | The largest face is used; crop the video first |

## Files

- `scripts/lipsync.py`
- `scripts/requirements.txt`

## Licence

MuseTalk's authors allow any use, including commercial. They note that part of the training data (HDTF) has its own owner.
