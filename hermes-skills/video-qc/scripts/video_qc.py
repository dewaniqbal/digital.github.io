#!/usr/bin/env python3
"""Measure a talking-head video: lip-sync, face identity, picture and sound."""
import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

import numpy as np

CACHE = Path(os.environ.get("VIDEO_QC_CACHE", Path.home() / ".cache" / "video-qc"))
MODELS = {
    "face_landmarker.task": (
        "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
        "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"),
    "sface.onnx": (
        "https://huggingface.co/opencv/face_recognition_sface/resolve/main/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
    "syncnet_v2.model": (
        "https://huggingface.co/ByteDance/LatentSync-1.6/resolve/main/auxiliary/syncnet_v2.model",
        "961e8696f888fce4f3f3a6c3d5b3267cf5b343100b238e79b2659bff2c605442"),
}
FPS = 25
# Mouth and voice match when confidence is at least MATCH and the delay is believable.
# Tested on about 3,000 wrong pairings: see references/calibration.md.
MATCH = 3.0
CLEAR = 4.0       # between MATCH and CLEAR the answer is "unclear"
MAX_LAG = 8       # frames (320 ms); wrong voices tend to "match" only at impossible delays
WINDOW = 75       # 3-second sections


def die(message):
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def run(cmd):
    p = subprocess.run([str(c) for c in cmd], capture_output=True)
    if p.returncode:
        die(f"{cmd[0]} failed: {p.stderr.decode(errors='replace')[-800:]}")
    return p


def setup():
    CACHE.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in MODELS.items():
        path = CACHE / name
        if not path.exists():
            print(f"downloading {name}", flush=True)
            part = path.with_suffix(".part")
            with urllib.request.urlopen(url, timeout=300) as r, open(part, "wb") as f:
                shutil.copyfileobj(r, f)
            if hashlib.sha256(part.read_bytes()).hexdigest() != digest:
                part.unlink()
                die(f"{name} is not the expected file; it was not kept")
            part.replace(path)
    print(f"models ready in {CACHE}")


def model(name):
    path = CACHE / name
    if not path.exists():
        die(f"{name} is missing. Run: video_qc.py setup")
    return str(path)


def probe(path):
    if not Path(path).is_file():
        die(f"file not found: {path}")
    info = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path]).stdout)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    audio = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    if not video:
        die(f"{path} has no picture")
    return video, audio, float(info["format"]["duration"])


def frames(path, w, h, seconds):
    """Yield BGR frames at 25 fps."""
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(path), "-t", str(seconds), "-vf",
                          f"fps={FPS}:start_time=0,scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                         stdout=subprocess.PIPE)
    size = w * h * 3
    try:
        while len(raw := p.stdout.read(size)) == size:
            yield np.frombuffer(raw, np.uint8).reshape(h, w, 3)
    finally:
        p.stdout.close()
        p.wait()


def pcm(path, seconds):
    # async/first_pts keep the file's real audio start time.
    raw = run(["ffmpeg", "-v", "error", "-i", path, "-t", seconds, "-vn", "-af", "aresample=async=1:first_pts=0",
               "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]).stdout
    return np.frombuffer(raw, np.int16)


# ---------- faces ----------

def track(path, w, h, seconds):
    """Follow the largest face. Returns boxes, eye-closed values, face embeddings and frame changes."""
    import cv2
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions, vision
    options = vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=model("face_landmarker.task")),
        running_mode=vision.RunningMode.VIDEO, output_face_blendshapes=True, num_faces=3)
    recogniser = cv2.FaceRecognizerSF.create(model("sface.onnx"), "")
    boxes, eyes, prints, change, previous = [], [], [], [], None
    try:
        landmarker = vision.FaceLandmarker.create_from_options(options)
    except OSError as e:
        die(f"face tracking needs system graphics libraries ({e}). On Ubuntu: apt install libegl1 libgles2")
    with landmarker:
        for i, image in enumerate(frames(path, w, h, seconds)):
            small = cv2.resize(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), (160, 90)).astype("float32")
            if previous is not None:
                change.append(float(np.abs(small - previous).mean()))
            previous = small
            found = landmarker.detect_for_video(
                mp.Image(image_format=mp.ImageFormat.SRGB, data=image[:, :, ::-1].copy()), i * 1000 // FPS)
            if not found.face_landmarks:
                boxes.append(None)
                eyes.append(None)
                continue
            points = [np.array([[p.x * w, p.y * h] for p in face]) for face in found.face_landmarks]
            k = int(np.argmax([np.ptp(p, axis=0).prod() for p in points]))
            p = points[k]
            low, high = p.min(0), p.max(0)
            boxes.append([*(low + high) / 2, max(high - low) / 2])
            shape = {b.category_name: b.score for b in found.face_blendshapes[k]}
            eyes.append((shape["eyeBlinkLeft"] + shape["eyeBlinkRight"]) / 2)
            if i % 5 == 0:
                row = np.array([*low, *(high - low), *p[[33, 133]].mean(0), *p[[362, 263]].mean(0),
                                *p[1], *p[61], *p[291], 1], dtype="float32")
                prints.append(recogniser.feature(recogniser.alignCrop(image, row)).flatten().copy())
    return boxes, eyes, prints, change


def smooth_boxes(boxes):
    from scipy.signal import medfilt
    known = [i for i, b in enumerate(boxes) if b]
    values = np.array([boxes[i] for i in known])
    full = np.stack([np.interp(range(len(boxes)), known, values[:, k]) for k in range(3)], 1)
    edge = 6
    padded = np.pad(full, ((edge, edge), (0, 0)), mode="edge")
    return np.stack([medfilt(padded[:, k], 13) for k in range(3)], 1)[edge:-edge]


def mouth_crops(path, w, h, seconds, boxes):
    import cv2
    crops = []
    for image, (x, y, r) in zip(frames(path, w, h, seconds), boxes):
        pad = int(r * 1.8) + 2
        image = cv2.copyMakeBorder(image, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(110, 110, 110))
        x, y = x + pad, y + pad
        crop = image[int(y - r):int(y + r * 1.8), int(x - r * 1.4):int(x + r * 1.4)]
        crops.append(cv2.resize(crop, (224, 224)))
    return np.array(crops)


# ---------- scoring ----------

def scale(value, xs, ys):
    return round(float(np.interp(value, xs, ys)))


def score_delay(sound_late_ms):
    """ITU-R BT.1359: noticeable beyond 45 ms early / 125 ms late, unacceptable beyond 90 / 185 ms.

    One frame (40 ms) is the measurement step, so up to one frame either way gets full marks.
    """
    if sound_late_ms >= 0:
        return scale(sound_late_ms, [40, 125, 185, 320], [100, 80, 50, 0])
    return scale(-sound_late_ms, [40, 45, 90, 200], [100, 80, 50, 0])


def is_match(lag, confidence):
    return confidence >= MATCH and abs(lag) <= MAX_LAG


def score_match(confidence):
    # Real filmed speech measured 4.8-6.5, wrong voices 0.3-2.4.
    return scale(confidence, [2.4, MATCH, 4.5, 6], [0, 40, 90, 100])


def measure_sync(path, w, h, seconds, boxes):
    import syncnet
    net = syncnet.load(model("syncnet_v2.model"))
    sound = pcm(path, seconds)
    if len(sound) < 16000 or not sound.any():
        return {"score": 0, "note": "no usable sound"}
    crops = mouth_crops(path, w, h, seconds, smooth_boxes(boxes))
    lips = syncnet.lip_features(net, crops)
    voice = syncnet.audio_features(net, sound, len(lips))
    n = min(len(lips), len(voice))
    lag, confidence, _ = syncnet.compare(lips, voice)
    late = -lag * 1000 // FPS
    sections = []
    if n >= WINDOW * 2:
        for s in range(0, n - WINDOW + 1, WINDOW):
            section_lag, c, _ = syncnet.compare(lips[s:s + WINDOW], voice[s:s + WINDOW])
            sections.append({"from": s / FPS, "to": (s + WINDOW) / FPS, "confidence": round(c, 1),
                             "sound_late_ms": -section_lag * 1000 // FPS if is_match(section_lag, c) else None})
    matches = is_match(lag, confidence)
    result = {"score": min(score_match(confidence), score_delay(late) if matches else 0),
            "mouth_matches_voice": "no" if not matches else "yes" if confidence >= CLEAR else "unclear", "confidence": round(confidence, 1),
            "sound_late_ms": late if matches else None, "sections": sections}
    if not matches:
        result["note"] = f"wrong words, or sound more than {MAX_LAG * 1000 // FPS} ms out"
    elif confidence < CLEAR:
        result["note"] = "weak match, could be the wrong voice: watch it with sound"
    elif n < 5 * FPS - 10:
        result["note"] = "under 5 seconds: less certain"
    return result


def measure_sound(path):
    text = run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-vn", "-af", "ebur128=peak=true", "-f", "null",
                "-"]).stderr.decode(errors="replace")
    summary = text[text.rindex("Summary:"):] if "Summary:" in text else ""
    find = lambda pattern: next(iter(re.findall(pattern, summary)), None)
    loud, peak = find(r"I:\s+(-?[\d.]+|-inf) LUFS"), find(r"Peak:\s+(-?[\d.]+|-inf) dBFS")
    if loud is None or not math.isfinite(float(loud)) or float(loud) <= -69:
        return {"score": 0, "note": "silent"}
    loud, peak = float(loud), float(peak)
    problems = []
    if peak > -0.1:
        problems.append("peaks at the limit and may crackle")
    if not -17 <= loud <= -12:
        problems.append("loudness is outside the usual -17 to -12 LUFS for social video")
    return {"score": min(scale(loud, [-35, -20, -17, -12, -9, -5], [0, 70, 100, 100, 70, 30]),
                         scale(peak, [-0.5, 0, 1], [100, 85, 40])),
            "loudness_lufs": loud, "peak_db": peak, "problems": problems}


def analyse(path, reference=None, seconds=30):
    video, audio, length = probe(path)
    seconds = min(seconds, length)
    k = min(1, 960 / max(video["width"], video["height"]))
    # Rotated phone video: let ffmpeg's rotation decide the shape.
    turned = any(abs(int(float(s.get("rotation", 0)))) % 180 == 90 for s in video.get("side_data_list", []))
    w, h = (video["height"], video["width"]) if turned else (video["width"], video["height"])
    size = f"{w}x{h}"
    short_side = min(w, h)
    w, h = int(w * k) // 2 * 2, int(h * k) // 2 * 2
    boxes, eyes, prints, change = track(path, w, h, seconds)
    seen = sum(b is not None for b in boxes) / max(1, len(boxes))
    if seen < 0.5 or len(boxes) < 25:
        die(f"a face is visible in only {seen:.0%} of {len(boxes)} frames; nothing useful to measure")

    report = {"file": str(path), "seconds": round(length, 2), "measured_seconds": round(len(boxes) / FPS, 2)}
    report["lip_sync"] = measure_sync(path, w, h, seconds, boxes) if audio else {"score": 0, "note": "no sound"}

    prints = np.array([p / np.linalg.norm(p) for p in prints])
    if reference:
        import cv2
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision
        photo = cv2.imread(str(reference))
        if photo is None:
            die(f"cannot read the reference photo {reference}")
        with vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=model("face_landmarker.task")))) as landmarker:
            found = landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=photo[:, :, ::-1].copy()))
        if not found.face_landmarks:
            die("no face found in the reference photo")
        p = np.array([[q.x * photo.shape[1], q.y * photo.shape[0]] for q in found.face_landmarks[0]])
        row = np.array([*p.min(0), *np.ptp(p, axis=0), *p[[33, 133]].mean(0), *p[[362, 263]].mean(0), *p[1], *p[61],
                        *p[291], 1], dtype="float32")
        recogniser = cv2.FaceRecognizerSF.create(model("sface.onnx"), "")
        base = recogniser.feature(recogniser.alignCrop(photo, row)).flatten()
    else:
        base = prints[:5].mean(0)
    same = prints @ (base / np.linalg.norm(base))
    lowest = float(np.percentile(same, 5))
    # SFace's published same-person threshold is 0.363.
    report["identity"] = {"score": scale(lowest, [0.2, 0.363, 0.6, 0.75], [0, 50, 90, 100]),
                          "lowest_similarity": round(lowest, 2),
                          "compared_with": "reference photo" if reference else "start of the video"}

    blinks, shut = 0, False
    for value in (e for e in eyes if e is not None):
        if value > 0.5 and not shut:
            blinks, shut = blinks + 1, True
        elif value < 0.25:
            shut = False
    change = np.array(change)
    cuts = [round((i + 1) / FPS, 2) for i, c in enumerate(change) if c > 25]
    still = float((change < 0.02).mean())
    # 24 fps video read at 25 fps repeats one frame in 25, so a few percent is normal.
    report["picture"] = {"score": min(scale(short_side, [240, 480, 720, 1080], [20, 60, 90, 100]),
                                      scale(seen, [0.6, 0.98], [0, 100]), scale(still, [0.1, 0.5], [100, 0])),
                         "size": size, "face_visible": round(seen, 3), "repeated_frames": round(still, 3),
                         "cuts_at": cuts}
    report["blinks"] = {"count": blinks, "per_minute": round(blinks * 60 / (len(boxes) / FPS)),
                        "note": "rough count, not scored"}
    report["sound"] = measure_sound(path) if audio else {"score": 0, "note": "no sound"}
    # The weakest part decides: good sound must not hide bad lip-sync.
    report["overall"] = min(report[x]["score"] for x in ("lip_sync", "identity", "picture", "sound"))
    report["needs_a_person"] = "natural expression, skin, teeth, hands, product label, pronunciation"
    return report


def fix(path, out, seconds=30):
    """Line the sound up with the mouth. Faces are not changed."""
    before = analyse(path, seconds=seconds)["lip_sync"]
    late = before.get("sound_late_ms")
    if late is None:
        die("the mouth does not match this voice, so moving the sound cannot help. Run a lip-sync model.")
    if before["mouth_matches_voice"] != "yes":
        die("the match is too weak to trust the measured delay. Watch the video with sound first.")
    delays = [s["sound_late_ms"] for s in before["sections"] if s["sound_late_ms"] is not None]
    if delays and max(delays) - min(delays) > 80:
        die(f"the delay changes during the video ({min(delays)} to {max(delays)} ms); one shift cannot fix it")
    if abs(late) <= 40:
        print(f"sound is already within one frame ({late:+} ms); nothing to fix")
        return None
    video, _, _ = probe(path)
    length = float(video["duration"])
    picture = ["-c:v", "copy"]
    if late < 0:
        move = f"adelay={-late}:all=1,apad"
    else:
        start = pcm(path, late / 1000).astype("float32") / 32768
        if np.sqrt((start ** 2).mean()) < 0.01:
            move = f"atrim=start={late / 1000},asetpts=PTS-STARTPTS,apad"
        else:
            # Speech starts at once, so hold the first picture instead of cutting the first sound.
            move = "apad"
            length += late / 1000
            picture = ["-vf", f"tpad=start_duration={late / 1000}:start_mode=clone", "-c:v", "libx264", "-crf", "16",
                       "-pix_fmt", "yuv420p"]
    run(["ffmpeg", "-y", "-v", "error", "-i", path, "-map", "0:v:0", "-map", "0:a:0", *picture, "-af", move,
         "-c:a", "aac", "-b:a", "192k", "-t", length, "-movflags", "+faststart", out])
    after = analyse(out, seconds=seconds)["lip_sync"]
    print(f"sound delay: {late:+} ms -> {after['sound_late_ms']:+} ms | lip-sync score: "
          f"{before['score']} -> {after['score']} | saved {out}")
    return after


def table(reports):
    lines = ["| File | Overall | Lip-sync | Match | Sound late | Identity | Picture | Sound |",
             "|---|---|---|---|---|---|---|---|"]
    for r in sorted(reports, key=lambda r: -r["lip_sync"]["score"]):
        s = r["lip_sync"]
        late = s.get("sound_late_ms")
        lines.append(f"| {Path(r['file']).name} | {r['overall']} | {s['score']} | {s.get('confidence', '-')} | "
                     f"{'-' if late is None else f'{late:+} ms'} | {r['identity']['score']} | "
                     f"{r['picture']['score']} | {r['sound']['score']} |")
    return "\n".join(lines)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup", help="download the three measuring models (about 97 MB)")
    c = sub.add_parser("check", help="measure one or more videos")
    c.add_argument("videos", nargs="+")
    c.add_argument("--reference", help="photo of the intended face")
    c.add_argument("--min", type=int, default=0, help="exit 1 if any overall score is below this")
    c.add_argument("--json", help="save full reports here")
    f = sub.add_parser("fix", help="correct a constant sound delay (free, no AI)")
    f.add_argument("video")
    f.add_argument("--out", required=True)
    for x in (c, f):
        x.add_argument("--seconds", type=float, default=30, help="how much of the video to measure")
    a = p.parse_args(argv)
    if a.cmd == "setup":
        setup()
        return 0
    if a.cmd == "fix":
        if Path(a.out).resolve() == Path(a.video).resolve():
            die("--out must be a different file")
        fix(a.video, a.out, a.seconds)
        return 0
    reports = [analyse(v, a.reference, a.seconds) for v in a.videos]
    if a.json:
        Path(a.json).write_text(json.dumps(reports, indent=1), encoding="utf-8")
    print(table(reports) if len(reports) > 1 else json.dumps(reports[0], indent=1))
    return 1 if any(r["overall"] < a.min for r in reports) else 0


if __name__ == "__main__":
    sys.exit(main())
