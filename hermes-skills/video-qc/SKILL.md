---
name: video-qc
description: Measure lip-sync and quality of talking videos; fix late sound.
version: 0.1.0
metadata:
  hermes:
    tags: [video, lipsync, quality, avatar, benchmark]
---

# Video quality check

Runs on an ordinary CPU, needs no API key and costs nothing. About 10 to 30 seconds per 10-second clip.

## When to use

- After making or receiving any talking-head video.
- "Is the lip-sync good?", "the voice is late", "which of these videos is best?"

## Setup (once)

```bash
~/.hermes/avatar-video-venv/bin/pip install -r "${HERMES_SKILL_DIR}/scripts/requirements.txt"
~/.hermes/avatar-video-venv/bin/python "${HERMES_SKILL_DIR}/scripts/video_qc.py" setup
```

If that environment does not exist, create it with `python3 -m venv ~/.hermes/avatar-video-venv`.
On a Linux server also run `sudo apt install libegl1 libgles2 ffmpeg`.
Below, `QC` means `~/.hermes/avatar-video-venv/bin/python "${HERMES_SKILL_DIR}/scripts/video_qc.py"`.

## Commands

```bash
QC check video.mp4                              # full report
QC check a.mp4 b.mp4 c.mp4 --json report.json   # compare several
QC check video.mp4 --reference face.jpg         # is it still the same person?
QC check video.mp4 --min 85                     # exit code 1 if below the target
QC fix video.mp4 --out fixed.mp4                # line up late or early sound
```

It measures the first 30 seconds. Use `--seconds 120` for more.

## Reading the result

| Result | Meaning | What to do |
|---|---|---|
| `mouth_matches_voice: unclear` | Weak match; a wrong voice can occasionally score this | Watch it with sound; `fix` refuses to guess |
| `mouth_matches_voice: no` | The mouth is not saying these words, or the sound is over 320 ms out | Run a lip-sync model |
| `sound_late_ms` above 40 or below -40, similar in all sections | A constant delay | `QC fix` (free) |
| `sound_late_ms` changes between sections | It drifts | Split the scene and generate again |
| Low `identity` | The face changes | Generate again with a clearer reference photo |
| Low `sound` | Too quiet, too loud or crackling | Run `avatar.py finish`, which sets the loudness |
| Low `picture` | Small size, hidden face or frozen frames | Use a better source |

`overall` is the lowest of the four scores, so one weak part is never hidden.

## Always tell the user

- The scores are screening tests, not proof that a video looks natural. Expression, skin, teeth, hands, product
  labels and pronunciation need a person to watch the video.
- Timing is accurate to about one frame (40 ms). Do not report smaller differences as real.
- Clips under 5 seconds are less certain.
- More than one speaker: only the largest face is measured.
- Lip-sync scores were tested on the clips in `references/calibration.md`, not on a large set, and not separately for Bengali.

## Files

- `scripts/video_qc.py`
- `scripts/syncnet.py`
- `scripts/requirements.txt`
- `references/calibration.md`
