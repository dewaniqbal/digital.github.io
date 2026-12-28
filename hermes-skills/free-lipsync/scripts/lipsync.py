#!/usr/bin/env python3
"""Free lip-sync on your own computer: video (or photo) + voice -> talking video. No API key.

Uses the MuseTalk 1.5 model (MIT; Lyra Lab, Tencent Music Entertainment). The face finding, blending and
looping here are our own, so the hard-to-install parts of the original project are not needed.
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import numpy as np

CACHE = Path(os.environ.get("FREE_LIPSYNC_MODELS", Path.home() / ".cache" / "free-lipsync"))
HF = "https://huggingface.co"
MODELS = {
    "unet.pth": (f"{HF}/TMElyralab/MuseTalk/resolve/main/musetalkV15/unet.pth", "7ebf6c98c181e20838e4c0054e96e944ac60d5d692cc01db42839fe11b787007"),
    "unet.json": (f"{HF}/TMElyralab/MuseTalk/resolve/main/musetalkV15/musetalk.json", "5b6923aee04d71692e0e9846c471e0a4ea07a4f686d39545e472bd4ba17e1b47"),
    "vae.safetensors": (f"{HF}/stabilityai/sd-vae-ft-mse/resolve/main/diffusion_pytorch_model.safetensors",
                        "a1d993488569e928462932c8c38a0760b874d166399b14414135bd9c42df5815"),
    "vae.json": (f"{HF}/stabilityai/sd-vae-ft-mse/resolve/main/config.json", "92d3dfb746fca211a2c9e019e285f8597412211728dce3c5bcf4eda0f2d62e7e"),
    "whisper.safetensors": (f"{HF}/openai/whisper-tiny/resolve/main/model.safetensors", "7ebd0e69e78190ffe1438491fa05cc1f5c1aa3a4c4db3bc1723adbb551ea2395"),
    "whisper.json": (f"{HF}/openai/whisper-tiny/resolve/main/config.json", "ffdccec4f3211f4c63310f2b7098f309fe70f3952cedc5e4d11e43f5b2379b98"),
    "face_landmarker.task": (
        "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
        "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"),
}
FPS = 25
SIZE = 256
LEAD = 2  # frames: without this the mouth measured 80 ms ahead of the sound in both test videos
# MediaPipe points around the face, from the right ear down past the chin to the left ear.
JAW = [234, 93, 132, 58, 172, 136, 150, 149, 176, 148, 152, 377, 400, 378, 379, 365, 397, 288, 361, 323, 454]
LIPS = [61, 146, 91, 181, 84, 17, 314, 405, 321, 375, 291, 409, 270, 269, 267, 0, 37, 39, 40, 185]
NOSE_MIDDLE, NOSE_BASE = 5, 2
LIP_TOP, LIP_BOTTOM = 13, 14


def die(message):
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def run(cmd):
    p = subprocess.run([str(c) for c in cmd], capture_output=True)
    if p.returncode:
        die(f"{cmd[0]} failed: {p.stderr.decode(errors='replace')[-800:]}")
    return p.stdout


def setup():
    CACHE.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(CACHE).free < 5e9 and not (CACHE / "unet.pth").exists():
        die("about 5 GB of free disk space is needed")
    for name, (url, digest) in MODELS.items():
        path = CACHE / name
        if path.exists():
            continue
        print(f"downloading {name}", flush=True)
        part, sha = path.with_suffix(".part"), hashlib.sha256()
        with urllib.request.urlopen(url, timeout=300) as r, open(part, "wb") as f:
            while block := r.read(1 << 20):
                f.write(block)
                sha.update(block)
        if sha.hexdigest() != digest:
            part.unlink()
            die(f"{name} is not the expected file; it was not kept")
        part.replace(path)
    print(f"models ready in {CACHE}")


# ---------- input ----------

def read_voice(path):
    raw = run(["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"])
    voice = np.frombuffer(raw, np.int16).astype("float32") / 32768
    if len(voice) < 1600 or not voice.any():
        die("the voice file is empty or silent")
    return voice


def read_source(path, folder, seconds, max_side):
    """Decode the source once into a file on disk, so long videos do not fill the memory."""
    info = json.loads(run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-show_format",
                           "-of", "json", path]))
    if not info["streams"]:
        die(f"{path} has no picture")
    s = info["streams"][0]
    still = "duration" not in info["format"] or s["codec_name"] in ("mjpeg", "png", "webp") and s.get("nb_frames", "1") in ("1", "N/A")
    w, h = s["width"], s["height"]
    if any(abs(int(float(d.get("rotation", 0)))) % 180 == 90 for d in s.get("side_data_list", [])):
        w, h = h, w
    k = min(1, max_side / max(w, h))
    w, h = round(w * k) // 2 * 2, round(h * k) // 2 * 2
    raw = folder / "source.raw"
    keep = ["-frames:v", "1"] if still else ["-t", seconds]
    rate = "" if still else f"fps={FPS}:start_time=0,"
    run(["ffmpeg", "-y", "-v", "error", "-i", path, *keep, "-vf", f"{rate}scale={w}:{h}", "-f", "rawvideo",
         "-pix_fmt", "bgr24", raw])
    frames = np.memmap(raw, np.uint8, "r").reshape(-1, h, w, 3)
    return frames


def order(count, needed):
    """Play forwards then backwards when the voice is longer than the video, so there is no jump."""
    if count == 1:
        return [0] * needed
    loop = list(range(count)) + list(range(count - 2, 0, -1))
    return [loop[i % len(loop)] for i in range(needed)]


# ---------- faces ----------

def find_faces(frames):
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions, vision
    options = vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(CACHE / "face_landmarker.task")),
        running_mode=vision.RunningMode.VIDEO, num_faces=3)
    try:
        landmarker = vision.FaceLandmarker.create_from_options(options)
    except OSError as e:
        die(f"face finding needs system graphics libraries ({e}). On Ubuntu: apt install libegl1 libgles2")
    h, w = frames.shape[1:3]
    points = []
    with landmarker:
        for i, frame in enumerate(frames):
            found = landmarker.detect_for_video(
                mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(frame[:, :, ::-1])),
                i * 1000 // FPS).face_landmarks
            faces = [np.array([[p.x * w, p.y * h] for p in face]) for face in found]
            points.append(max(faces, key=lambda p: np.ptp(p, axis=0).prod()) if faces else None)
    seen = sum(p is not None for p in points)
    if not seen:
        die("no face found")
    if seen < len(points):
        print(f"note: no face in {len(points) - seen} of {len(points)} frames; those stay unchanged")
    return points


def steady(points):
    """Smooth the face position over time, so the new mouth does not shake. Never smooths across a cut."""
    points, run = list(points), []
    def flush():
        if len(run) > 1:
            p = np.array([points[i] for i in run])
            k = np.exp(-np.arange(-5, 6) ** 2 / (2 * 1.5 ** 2))
            padded = np.pad(p, ((5, 5), (0, 0), (0, 0)), mode="edge")
            for n, i in enumerate(run):
                points[i] = np.tensordot(k / k.sum(), padded[n:n + 11], 1)
        run.clear()
    last = None
    for i, p in enumerate(points[:]):
        if p is None or last is not None and np.abs(p - last).mean() > 0.15 * np.ptp(p[:, 1]):
            flush()
        if p is not None:
            run.append(i)
        last = p
    flush()
    return points


def crop_matrix(p):
    """Map the picture to the 256 pixel face square MuseTalk was trained on: middle of the nose in the
    centre, chin near the bottom. A matrix keeps parts of a pixel, which whole-number boxes would lose."""
    bottom, middle = p[:, 1].max(), p[NOSE_MIDDLE, 1]
    top = middle - (bottom - middle)
    bottom += 10 * (bottom - top) / SIZE
    left, right = p[:, 0].min(), p[:, 0].max()
    kx, ky = SIZE / (right - left), SIZE / (bottom - top)
    return np.array([[kx, 0, -left * kx], [0, ky, -top * ky]])


def calm_frames(points, usable):
    """For each frame, choose the frame whose lips are copied: nearly closed mouth, similar head position.

    Copying lips from a frame with a big smile or open mouth makes the model repeat that expression.
    """
    p = np.array([points[i] for i in usable])
    height = np.ptp(p[:, :, 1], 1)
    opening = (p[:, LIP_BOTTOM, 1] - p[:, LIP_TOP, 1]) / height
    calm = np.flatnonzero(opening <= np.quantile(opening, 0.15))
    fixed = [i for i in range(p.shape[1]) if i not in LIPS][::5]
    pose = (p[:, fixed] - p[:, fixed].mean(1, keepdims=True)) / height[:, None, None]
    chosen, now = {}, None
    for n, i in enumerate(usable):
        far = ((pose[calm] - pose[n]) ** 2).sum((1, 2))
        best = far.argmin()
        if now is None or far[best] < 0.5 * far[now]:   # change only when clearly better: avoids flicker
            now = best
        chosen[i] = usable[calm[now]]
    return chosen


def paste(frame, mouth, p, matrix):
    """Put the new mouth into the frame in place."""
    import cv2
    h, w = frame.shape[:2]
    mask = blend_mask(p @ matrix[:, :2].T + matrix[:, 2], [0, 0, SIZE, SIZE])
    back = cv2.invertAffineTransform(matrix)
    x1, y1 = np.maximum(np.floor(back[:, 2]).astype(int), 0)
    x2, y2 = np.minimum(np.ceil(back[:, :2] @ [SIZE, SIZE] + back[:, 2]).astype(int), [w, h])
    back[:, 2] -= [x1, y1]
    size = (int(x2 - x1), int(y2 - y1))
    new = cv2.warpAffine(mouth[:, :, ::-1], back, size, flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    mask = cv2.warpAffine(mask, back, size)[..., None]
    old = frame[y1:y2, x1:x2]
    frame[y1:y2, x1:x2] = (new * mask + old * (1 - mask)).round().astype(np.uint8)


def blend_mask(p, box):
    """Soft mask over the mouth and jaw only. Eyes, hair and background keep their original pixels."""
    import cv2
    x1, y1, x2, y2 = box
    mask = np.zeros((y2 - y1, x2 - x1), np.uint8)
    line = p[NOSE_BASE, 1]
    jaw = p[JAW]
    jaw = jaw[jaw[:, 1] > line]
    left, right = jaw[:, 0].min(), jaw[:, 0].max()
    shape = np.vstack([[left, line], jaw[np.argsort(np.arctan2(jaw[:, 0] - p[NOSE_BASE, 0], jaw[:, 1] - line))],
                       [right, line]])
    cv2.fillPoly(mask, [cv2.convexHull((shape - [x1, y1]).astype(np.int32))], 255)
    soft = max(3, (x2 - x1) // 14) | 1
    mask = cv2.erode(mask, np.ones((soft, soft), np.uint8))
    # Always replace the whole original mouth, or an old smile shows beside the new lips on turned faces.
    lips = np.zeros_like(mask)
    cv2.fillPoly(lips, [cv2.convexHull((p[LIPS] - [x1, y1]).astype(np.int32))], 255)
    mask = np.maximum(mask, cv2.dilate(lips, np.ones((soft * 2 + 1, soft * 2 + 1), np.uint8)))
    blur = cv2.GaussianBlur(mask, (soft | 1, soft | 1), 0).astype("float32")
    # Fade to nothing at the edge of the box, so no square outline can appear.
    edge = np.minimum.outer(*(np.minimum(np.arange(n), np.arange(n)[::-1]) for n in mask.shape))
    return (blur * np.clip(edge / 6, 0, 1))[..., None] / 255


# ---------- models ----------

class Models:
    def __init__(self, device):
        import torch
        from diffusers import AutoencoderKL, UNet2DConditionModel
        from safetensors.torch import load_file
        from transformers import WhisperConfig, WhisperFeatureExtractor, WhisperModel
        missing = [n for n in MODELS if not (CACHE / n).exists()]
        if missing:
            die(f"missing {', '.join(missing)}. Run: lipsync.py setup")
        self.torch, self.device = torch, device
        self.dtype = torch.float16 if device == "cuda" else torch.float32
        try:   # newer server processors: about 3 times faster, same picture
            if device == "cpu" and "avx512_bf16" in Path("/proc/cpuinfo").read_text():
                self.dtype = torch.bfloat16
        except OSError:
            pass
        config = lambda n: json.loads((CACHE / n).read_text())
        self.unet = UNet2DConditionModel.from_config(config("unet.json"))
        self.unet.load_state_dict(torch.load(CACHE / "unet.pth", map_location="cpu", weights_only=True, mmap=True))
        self.vae = AutoencoderKL.from_config(config("vae.json"))
        state = load_file(CACHE / "vae.safetensors")
        for old, new in (("query", "to_q"), ("key", "to_k"), ("value", "to_v"), ("proj_attn", "to_out.0")):
            state = {k.replace(f".attentions.0.{old}.", f".attentions.0.{new}."): v for k, v in state.items()}
        self.vae.load_state_dict(state)
        self.whisper = WhisperModel(WhisperConfig.from_dict(config("whisper.json")))
        state = {k.removeprefix("model."): v for k, v in load_file(CACHE / "whisper.safetensors").items()}
        self.whisper.load_state_dict({k: v for k, v in state.items() if not k.startswith("proj_out")})
        self.listen = WhisperFeatureExtractor()
        for m in (self.unet, self.vae, self.whisper):
            m.to(device, self.dtype).eval().requires_grad_(False)

    def hear(self, voice, count):
        """One block of speech features per video frame, including a little before and after it."""
        torch, features = self.torch, []
        for s in range(0, len(voice), 30 * 16000):
            mel = self.listen(voice[s:s + 30 * 16000], sampling_rate=16000, return_tensors="pt").input_features
            states = self.whisper.encoder(mel.to(self.device, self.dtype), output_hidden_states=True).hidden_states
            features.append(torch.stack(states, dim=2)[0])
        x = torch.cat(features)[:math.ceil(len(voice) / 16000 * 50)]
        empty = lambda n: x.new_zeros(n, *x.shape[1:])
        x = torch.cat([empty(4), x, empty(24)])
        x = torch.stack([x[i * 2:i * 2 + 10] for i in range(count)]).flatten(1, 2)
        place = torch.arange(x.shape[1])[:, None].float()
        wave = torch.exp(torch.arange(0, 384, 2).float() * (-math.log(10000) / 384))
        code = torch.zeros(x.shape[1], 384)
        code[:, 0::2], code[:, 1::2] = torch.sin(place * wave), torch.cos(place * wave)
        return x + code.to(x)

    def look(self, faces):
        """faces: uint8 RGB (n, 256, 256, 3). Returns the hidden-mouth and full-face codes together."""
        torch = self.torch
        x = torch.from_numpy(faces).to(self.device, self.dtype).permute(0, 3, 1, 2) / 127.5 - 1
        hidden = x.clone()
        hidden[:, :, SIZE // 2:] = -1
        encode = lambda v: self.vae.encode(v).latent_dist.mode() * self.vae.config.scaling_factor
        return torch.cat([encode(hidden), encode(x)], 1)

    def speak(self, codes, sound):
        torch = self.torch
        step = torch.zeros(1, device=self.device, dtype=torch.long)
        out = self.unet(codes, step, encoder_hidden_states=sound).sample
        x = self.vae.decode(out / self.vae.config.scaling_factor).sample
        return ((x.float() / 2 + 0.5).clamp(0, 1) * 255).round().byte().permute(0, 2, 3, 1).cpu().numpy()


def pick_device(name):
    import torch
    if name != "auto":
        return name
    return "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"


def lipsync(source, voice_path, out, device="auto", batch=None, max_side=1920, seconds=None):
    import cv2
    import torch
    out = Path(out)
    for p in (source, voice_path):
        if not Path(p).is_file():
            die(f"file not found: {p}")
    if out.resolve() in (Path(source).resolve(), Path(voice_path).resolve()):
        die("--out must be a new file")
    out.parent.mkdir(parents=True, exist_ok=True)
    voice = read_voice(voice_path)
    if seconds:
        voice = voice[:int(seconds * 16000)]
    needed = max(1, round(len(voice) / 16000 * FPS))
    device = pick_device(device)
    batch = batch or (8 if device == "cuda" else 4)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".lipsync-") as tmp:
        frames = read_source(source, Path(tmp), needed / FPS, max_side)
        h, w = frames.shape[1:3]
        plan = order(len(frames), needed)
        print(f"{needed} frames ({needed / FPS:.1f}s) at {w}x{h} on {device}", flush=True)
        points = steady(find_faces(frames))
        matrices = [None if p is None else crop_matrix(p) for p in points]
        started = time.time()
        with torch.inference_mode():
            models = Models(device)
            sound = models.hear(voice, needed)
            sound = sound[[max(0, t - LEAD) for t in range(needed)]]
            codes = {}
            usable = [i for i in range(len(frames)) if points[i] is not None]
            for s in range(0, len(usable), batch):
                part = usable[s:s + batch]
                faces = []
                for i in part:
                    faces.append(cv2.warpAffine(np.array(frames[i]), matrices[i], (SIZE, SIZE), flags=cv2.INTER_CUBIC,
                                                borderMode=cv2.BORDER_REPLICATE)[:, :, ::-1])
                for i, c in zip(part, models.look(np.stack(faces))):
                    codes[i] = c
            calm = calm_frames(points, usable)
            codes = {i: torch.cat([codes[i][:4], codes[calm[i]][4:]]) for i in usable}
            writer = subprocess.Popen(
                ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(FPS),
                 "-i", "-", "-i", str(voice_path), "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-crf", "16",
                 "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-t", str(needed / FPS), "-movflags", "+faststart",
                 str(out)], stdin=subprocess.PIPE)
            for s in range(0, needed, batch):
                part = list(range(s, min(needed, s + batch)))
                active = [t for t in part if points[plan[t]] is not None]
                mouths = {}
                if active:
                    made = models.speak(torch.stack([codes[plan[t]] for t in active]), sound[active])
                    mouths = dict(zip(active, made))
                for t in part:
                    frame = np.array(frames[plan[t]])
                    if t in mouths:
                        paste(frame, mouths[t], points[plan[t]], matrices[plan[t]])
                    writer.stdin.write(frame.tobytes())
                done = part[-1] + 1
                if s == 0 or done == needed or (s // batch) % 10 == 0:
                    spent = time.time() - started
                    print(f"{done}/{needed} frames, about {spent / done * (needed - done):.0f}s left", flush=True)
            writer.stdin.close()
            if writer.wait():
                die("ffmpeg could not write the video")
    print(f"saved {out} in {time.time() - started:.0f}s")
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup", help="download the models once (about 3.9 GB)")
    r = sub.add_parser("run", help="make the talking video")
    r.add_argument("--source", required=True, help="video or photo with one clear face")
    r.add_argument("--audio", required=True, help="voice file, any language")
    r.add_argument("--out", required=True)
    r.add_argument("--device", choices=["auto", "cuda", "mps", "cpu"], default="auto")
    r.add_argument("--batch", type=int, help="lower this if the graphics card runs out of memory")
    r.add_argument("--max-side", type=int, default=1920, help="longest side of the result in pixels")
    r.add_argument("--seconds", type=float, help="only do the start, as a quick test")
    a = p.parse_args(argv)
    if a.cmd == "setup":
        setup()
    else:
        lipsync(a.source, a.audio, a.out, a.device, a.batch, a.max_side, a.seconds)
    return 0


if __name__ == "__main__":
    sys.exit(main())
