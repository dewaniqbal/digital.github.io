#!/usr/bin/env python3
"""Make talking-avatar and lip-sync videos: voice -> avatar -> finish -> check."""
import argparse
import base64
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

# usd = approximate price per second of output. Check the model page before big jobs.
MODELS = {
    "kling-pro": {"app": "fal-ai/kling-video/ai-avatar/v2/pro", "source": "image", "usd": 0.115},
    "kling-standard": {"app": "fal-ai/kling-video/ai-avatar/v2/standard", "source": "image", "usd": 0.0562},
    "omnihuman": {"app": "fal-ai/bytedance/omnihuman/v1.5", "source": "image", "usd": 0.16},
    "sync-pro": {"app": "fal-ai/sync-lipsync/v2/pro", "source": "video", "usd": 5 / 60},
    "sync": {"app": "fal-ai/sync-lipsync/v2", "source": "video", "usd": 3 / 60},
    # Flat price up to 40 seconds, then per second.
    "latentsync": {"app": "fal-ai/latentsync", "source": "video", "usd": 0.005, "minimum": 0.20},
}
# Models that animate a first frame. lengths = seconds the model accepts.
ACTION_MODELS = {
    "veo": {"app": "fal-ai/veo3.1/image-to-video", "image": "image_url", "usd": 0.20,
            "lengths": [4, 6, 8], "format": "{}s"},
    "kling": {"app": "fal-ai/kling-video/v3/pro/image-to-video", "image": "start_image_url", "usd": 0.112,
              "lengths": list(range(3, 16)), "format": "{}"},
}
FRAME_APP, FRAME_USD = "fal-ai/nano-banana-pro/edit", 0.15
WORDS_PER_SECOND = 2.5
OMNIHUMAN_MAX_SECONDS = {"1080p": 30, "720p": 60}
SIZES = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "4:5": (1080, 1350)}
RATE = 16000


def die(message, code=1):
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(code)


def run(cmd, cwd=None):
    p = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True)
    if p.returncode:
        die(f"{cmd[0]} failed:\n{p.stderr.decode(errors='replace')[-1500:]}")
    return p.stdout


def probe(path):
    if not Path(path).is_file():
        die(f"file not found: {path}")
    return json.loads(run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path]))


def duration(path):
    return float(probe(path)["format"]["duration"])


def stream(info, kind):
    return next((s for s in info["streams"] if s["codec_type"] == kind), None)


def need_key(name):
    value = os.environ.get(name, "").strip()
    if not value:
        die(f"{name} is not set. Add it to ~/.hermes/.env")
    return value


# ---------- voice ----------

def words_from_alignment(a):
    """Turn ElevenLabs character timings into word timings."""
    words, text, start, end = [], "", 0.0, 0.0
    for ch, s, e in zip(a["characters"], a["character_start_times_seconds"], a["character_end_times_seconds"]):
        if ch.isspace():
            if text:
                words.append({"text": text, "start": start, "end": end})
            text = ""
            continue
        if not text:
            start = s
        text += ch
        end = e
    if text:
        words.append({"text": text, "start": start, "end": end})
    return words


def make_voice(text, voice_id, out, model="eleven_v3", language=None):
    text = text.strip()
    if not text:
        die("the script is empty")
    request = urllib.request.Request(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps?output_format=mp3_44100_128",
        data=json.dumps({"text": text, "model_id": model,
                         **({"language_code": language} if language else {})}).encode(),
        headers={"xi-api-key": need_key("ELEVENLABS_API_KEY"), "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=300) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        die(f"ElevenLabs returned {e.code}: {e.read().decode(errors='replace')[:500]}")
    except urllib.error.URLError as e:
        die(f"could not reach ElevenLabs: {e.reason}")
    audio = out / "voice.mp3"
    audio.write_bytes(base64.b64decode(data["audio_base64"]))
    if data.get("alignment"):
        (out / "words.json").write_text(
            json.dumps(words_from_alignment(data["alignment"]), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"voice: {audio} ({duration(audio):.1f}s)")
    return audio


# ---------- talking video ----------

def estimate(model, seconds):
    return max(math.ceil(seconds) * MODELS[model]["usd"], MODELS[model].get("minimum", 0))


def as_list(value):
    return value if isinstance(value, list) else [value]


def run_job(app, files, fields, out, name, ext, approve, new_job=False):
    """Run one paid fal.ai job. The same inputs are never charged twice.

    files maps API fields to a path or list of paths. approve() is called just before a new charge
    and must raise to stop it.
    """
    digest = hashlib.sha256(json.dumps([app, fields], sort_keys=True).encode())
    for field in sorted(files):
        for path in as_list(files[field]):
            digest.update(field.encode() + hashlib.sha256(Path(path).read_bytes()).digest())
    key = digest.hexdigest()[:16]
    record, result = out / f"job-{key}.json", out / f"{name}-{key}{ext}"
    if new_job:
        record.unlink(missing_ok=True)
        result.unlink(missing_ok=True)
    if result.exists():
        print(f"reusing finished result (no new charge): {result}")
        return result
    resuming = record.exists()
    need_key("FAL_KEY")
    try:
        import fal_client
    except ImportError:
        die("fal-client is missing. Run: pip install -r requirements.txt")
    if resuming:
        request_id = json.loads(record.read_text())["request_id"]
        print(f"resuming paid job {request_id} (no new charge)", flush=True)
    else:
        approve()
        arguments = dict(fields)
        for field, value in files.items():
            urls = [fal_client.upload_file(path) for path in as_list(value)]
            arguments[field] = urls if isinstance(value, list) else urls[0]
        request_id = fal_client.submit(app, arguments=arguments).request_id
        # Saved before waiting, so an interrupted run never pays twice.
        record.write_text(json.dumps({"app": app, "request_id": request_id}))
        print(f"submitted {name} job {request_id}; this can take several minutes", flush=True)
    try:
        response = fal_client.result(app, request_id)
        url = (response["video"] if "video" in response else response["images"][0])["url"]
    except Exception as e:
        status = getattr(getattr(e, "response", None), "status_code", None) or getattr(e, "status_code", None)
        if status in (400, 422):
            record.unlink(missing_ok=True)
            die(f"the model rejected this job: {e}")
        die(f"lost contact with the job: {e}\nRun the same command again to resume without paying twice. "
            f"If it keeps failing, delete {record} to start over (this is charged again).")
    part = result.with_suffix(".part")
    try:
        with urllib.request.urlopen(url, timeout=300) as r, open(part, "wb") as f:
            shutil.copyfileobj(r, f)
    except OSError as e:
        die(f"download failed: {e}\nRun the same command again to resume without paying twice.")
    part.replace(result)
    print(f"{name}: {result}")
    return result


def generate(model, source, audio, out, prompt="", resolution="1080p", yes=False, new_job=False):
    spec = MODELS[model]
    seconds = duration(audio)
    info = probe(source)
    if model == "omnihuman" and seconds >= OMNIHUMAN_MAX_SECONDS[resolution]:
        die(f"audio is {seconds:.1f}s; omnihuman needs under {OMNIHUMAN_MAX_SECONDS[resolution]}s at {resolution}. "
            "Use kling-pro or split the script.")
    if spec["source"] == "video":
        if not stream(info, "video") or "duration" not in info["format"]:
            die(f"{model} needs a video, not a photo")
        if float(info["format"]["duration"]) < seconds - 0.1:
            die(f"the source video is shorter than the {seconds:.1f}s voice, so speech would be cut off. "
                "Use a longer clip or a shorter script.")

    fields = {}
    if spec["source"] == "video":
        files = {"video_url": source, "audio_url": audio}
        if model != "latentsync":
            fields["sync_mode"] = "cut_off"
    else:
        files = {"image_url": source, "audio_url": audio}
        if prompt:
            fields["prompt"] = prompt
        if model == "omnihuman":
            fields["resolution"] = resolution

    def approve():
        print(f"model: {model} | voice: {seconds:.1f}s | estimated cost: ${estimate(model, seconds):.2f}", flush=True)
        if not yes:
            print("Nothing was generated. Get the user's approval, then run again with --yes.")
            raise SystemExit(2)

    return run_job(spec["app"], files, fields, out, "raw", ".mp4", approve, new_job)


# ---------- sync measurement ----------

def pcm(path):
    import numpy as np
    return np.frombuffer(run(["ffmpeg", "-v", "error", "-i", path, "-vn", "-af",
                              "aresample=async=1:first_pts=0", "-ac", "1", "-ar", RATE, "-f", "s16le", "-"]), dtype=np.int16).astype("float32")


def audio_offset(video, voice, limit=2.0):
    """Seconds the video's own speech lags the voice file, and match confidence (0-1).

    None when the video has no audio. This compares sound with sound; it does not look at the mouth.
    """
    import numpy as np
    if not stream(probe(video), "audio"):
        return None
    a, b = pcm(video), pcm(voice)
    if not len(a) or not len(b) or not a.any() or not b.any():
        return None
    n = 1 << (len(a) + len(b)).bit_length()
    corr = np.fft.irfft(np.fft.rfft(a, n) * np.conj(np.fft.rfft(b, n)), n)
    k = int(limit * RATE)
    window = np.concatenate([corr[-k:], corr[:k + 1]])
    i = int(np.argmax(window))
    return (i - k) / RATE, float(window[i] / (np.linalg.norm(a) * np.linalg.norm(b)))


# ---------- finishing ----------

def ass_time(t):
    cs = max(0, round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def caption_lines(words, max_words=4, max_chars=24):
    lines, cur = [], []
    for w in words:
        if cur and (len(cur) >= max_words or len(" ".join(x["text"] for x in cur + [w])) > max_chars
                    or w["start"] - cur[-1]["end"] > 0.6 or cur[-1]["text"][-1] in ".!?।"):
            lines.append(cur)
            cur = []
        cur.append(w)
    if cur:
        lines.append(cur)
    return lines


def write_captions(words, path, w, h, font):
    size, margin = round(min(w, h) * 0.075), round(h * (0.2 if h > w else 0.09))
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV
Style: Main,{font},{size},&H00FFFFFF,&H00000000,&H80000000,-1,1,{max(2, size // 14)},1,2,60,60,{margin}

[Events]
Format: Layer, Start, End, Style, Text
"""
    events = []
    for line in caption_lines(words):
        text = " ".join(x["text"] for x in line).replace("\\", "/").replace("{", "(").replace("}", ")")
        events.append(f"Dialogue: 0,{ass_time(line[0]['start'])},{ass_time(line[-1]['end'])},Main,{text}")
    path.write_text(head + "\n".join(events) + "\n", encoding="utf-8")


def finish(video, voice, out, aspect=None, words=None, font="Arial", music=None, fps=None, sound_late_ms=0):
    video, voice = Path(video).resolve(), Path(voice).resolve()
    v = stream(probe(video), "video")
    if not v:
        die(f"{video} has no picture")
    seconds = duration(voice)
    if not pcm(voice).any():
        die(f"{voice} is silent")
    # Line the clean voice up with the speech the model animated to.
    measured = audio_offset(video, voice)
    shift = measured[0] if measured and measured[1] > 0.3 and abs(measured[0]) >= 0.01 else 0.0
    # Extra correction from a mouth measurement: hold the picture, or delay the sound.
    hold = max(0, sound_late_ms) / 1000
    shift += max(0, -sound_late_ms) / 1000
    chains = []
    if aspect:
        w, h = SIZES[aspect]
        # Whole frame stays visible; any gap is filled with a blurred copy, so faces are never cropped.
        chains.append(f"[0:v]split[a][b];[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
                      f"boxblur=30:2[bg];[b]scale={w}:{h}:force_original_aspect_ratio=decrease[fg];"
                      f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v0]")
    else:
        w, h = v["width"] // 2 * 2, v["height"] // 2 * 2
        chains.append(f"[0:v]scale={w}:{h},setsar=1[v0]")
    last = "v0"
    extra = (f",fps={fps}" if fps else "") + (f",tpad=start_duration={hold}:start_mode=clone" if hold else "")
    chains[0] = chains[0].replace("setsar=1[v0]", f"setsar=1{extra}[v0]")
    if words:
        words = [{**x, "start": x["start"] + shift, "end": x["end"] + shift} for x in words]
        write_captions(words, out / "captions.ass", w, h, font)
        chains.append("[v0]ass=captions.ass[v1]")
        last = "v1"

    if shift > 0:
        align = f"adelay={round(shift * 1000)}:all=1,"
    elif shift < 0:
        align = f"atrim=start={-shift:.4f},asetpts=PTS-STARTPTS,"
    else:
        align = ""
    if shift:
        print(f"aligned voice by {shift * 1000:+.0f} ms")
    norm = "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000"
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", video, "-i", voice]
    if music:
        cmd += ["-stream_loop", "-1", "-i", Path(music).resolve()]
        chains.append(f"[1:a]{align}aresample=48000,aformat=channel_layouts=stereo,asplit[say][key];"
                      "[2:a]aresample=48000,aformat=channel_layouts=stereo,volume=0.18[m];"
                      "[m][key]sidechaincompress=threshold=0.03:ratio=8:release=400[duck];"
                      f"[say][duck]amix=inputs=2:duration=first:normalize=0,{norm}[aud]")
    else:
        chains.append(f"[1:a]{align}{norm}[aud]")
    final = out / "final.mp4"
    cmd += ["-filter_complex", ";".join(chains), "-map", f"[{last}]", "-map", "[aud]",
            "-t", f"{seconds + shift:.3f}", "-c:v", "libx264", "-crf", "18", "-preset", "medium",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", final.resolve()]
    run(cmd, cwd=out)
    print(f"final video: {final}")
    return final


def check(video, voice, out):
    info = probe(video)
    v, a = stream(info, "video"), stream(info, "audio")
    problems = []
    if not v or not a:
        die("the video is missing its picture or its sound")
    vd, ad = float(v.get("duration", 0)), duration(voice)
    if vd < ad - 0.25:
        problems.append(f"picture ends {ad - vd:.2f}s before the voice")
    measured = audio_offset(video, voice)
    if not measured or measured[1] < 0.3:
        problems.append("the video's sound does not match the voice file")
    sheet = out / "check.jpg"
    # 12 frames over 1.2 s from the middle: visible mouth movement.
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0, vd / 2 - 0.6):.2f}", "-i", video,
         "-vf", "fps=10,scale=320:-2,tile=4x3", "-frames:v", "1", sheet])
    print(json.dumps({"picture_seconds": round(vd, 2), "voice_seconds": round(ad, 2),
                      "sound_offset_ms": round(measured[0] * 1000) if measured else None,
                      "size": f"{v['width']}x{v['height']}", "problems": problems, "frames": str(sheet)}, indent=1))
    print("Mouth sync is NOT measured. A person must watch the video with sound.")
    return not problems


# ---------- script to finished ad ----------

def load_plan(path):
    path = Path(path).resolve()
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        die(f"cannot read the plan: {e}")
    for field in ("first_frame", "presenter_photo", "product_photo", "music"):
        if plan.get(field):
            plan[field] = path.parent / plan[field]
            if not plan[field].is_file():
                die(f"{field} not found: {plan[field]}")
    if not plan.get("voice_id"):
        die("the plan needs a voice_id")
    if plan.get("presenter_rights") not in ("ai", "consent"):
        die('presenter_rights must be "ai" (AI-made character) or "consent" (the real person agreed)')
    if not plan.get("first_frame") and not plan.get("product_photo"):
        die("the plan needs first_frame, or product_photo to create one")
    if plan.setdefault("aspect", "16:9") not in ("16:9", "9:16"):
        die("aspect must be 16:9 or 9:16")
    if plan.setdefault("video_model", "kling") not in ACTION_MODELS:
        die(f"video_model must be one of: {', '.join(ACTION_MODELS)}")
    models = plan.setdefault("lipsync_models", ["sync-pro"])
    if not models or any(MODELS.get(m, {}).get("source") != "video" for m in models):
        die("lipsync_models must list one or more of: sync-pro, sync, latentsync")
    if not plan.get("scenes"):
        die("the plan has no scenes")
    for i, scene in enumerate(plan["scenes"], 1):
        if not scene.get("say", "").strip() or not scene.get("action", "").strip():
            die(f'scene {i} needs "say" and "action"')
    return plan


def measure_mouth(video):
    """Ask the video-qc skill how well the mouth matches. None when that skill is not set up."""
    script = Path(__file__).resolve().parents[2] / "video-qc" / "scripts" / "video_qc.py"
    if not script.exists():
        return None
    report = Path(video).with_suffix(".qc.json")
    report.unlink(missing_ok=True)
    p = subprocess.run([os.environ.get("VIDEO_QC_PYTHON", sys.executable), script, "check", video, "--json", report],
                       capture_output=True, text=True)
    if not report.exists():
        lines = [x for x in p.stderr.splitlines() if "Error" in x or "ERROR" in x]
        print(f"lip-sync was not measured: {lines[-1] if lines else 'video-qc failed'}")
        return None
    return json.loads(report.read_text(encoding="utf-8"))[0]["lip_sync"]


def clip_length(model, seconds):
    """Shortest length the model offers that covers the voice, or None."""
    return next((n for n in ACTION_MODELS[model]["lengths"] if n >= seconds + 0.2), None)


def ad_cost(plan, seconds):
    model = plan["video_model"]
    total = 0 if plan.get("first_frame") else FRAME_USD
    for i, s in enumerate(seconds, 1):
        n = clip_length(model, s)
        if n is None:
            die(f"scene {i} is about {s:.1f}s of speech; {model} allows up to "
                f"{ACTION_MODELS[model]['lengths'][-1]}s. Split it into two scenes.")
        # Lip-sync is priced on the whole clip: the safe assumption.
        total += n * ACTION_MODELS[model]["usd"] + estimate(plan["lipsync_models"][0], n)
    return total


def end_card(plan, frame, out, seconds=2.0):
    w, h = SIZES[plan["aspect"]]
    path = out / "end-card.mp4"
    run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", frame, "-loop", "1", "-i", plan["product_photo"],
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-filter_complex",
         f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=40:2[bg];"
         f"[1:v]format=rgba,scale={int(w * .7)}:{int(h * .62)}:force_original_aspect_ratio=decrease[p];"
         f"[bg][p]overlay=(W-w)/2:(H-h)*0.35,setsar=1,fps=24[v]",
         "-map", "[v]", "-map", "2:a", "-t", seconds, "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", path])
    return path


def best_lipsync(plan, action, voice, folder, n, spend, budget_left):
    """Lip-sync one scene. If it measures badly, try the next model and keep the best result."""
    target, best = plan.get("min_lipsync", 85), None
    for i, name in enumerate(plan["lipsync_models"]):
        fields = {} if name == "latentsync" else {"sync_mode": "cut_off"}
        cost = estimate(name, n)
        if i and cost > budget_left() + 1e-6:
            print(f"not trying {name}: it would pass the approved limit")
            break
        synced = run_job(MODELS[name]["app"], {"video_url": action, "audio_url": voice}, fields, folder,
                         f"synced-{name}", ".mp4", spend(cost))
        place = folder / name
        place.mkdir(exist_ok=True)
        clip = finish(synced, voice, place, aspect=plan["aspect"], fps=24)
        result = measure_mouth(clip)
        if result and abs(result.get("sound_late_ms") or 0) > 40:
            clip = finish(synced, voice, place, aspect=plan["aspect"], fps=24, sound_late_ms=result["sound_late_ms"])
            result = measure_mouth(clip)
        if result is None:
            return clip if best is None else best[1]
        print(f"{name}: lip-sync score {result['score']} (target {target})", flush=True)
        if best is None or result["score"] > best[0]:
            best = (result["score"], clip)
        if best[0] >= target:
            break
    if best[0] < target:
        print(f"WARNING: best lip-sync score is {best[0]}, below {target}. Look at this scene closely.")
    return best[1]


def make_ad(plan, out, approve_usd=None, frame_only=False):
    scenes, model = plan["scenes"], plan["video_model"]
    guess = ad_cost(plan, [len(s["say"].split()) / WORDS_PER_SECOND for s in scenes])
    if approve_usd is None:
        print(f"{len(scenes)} scene(s) | video model: {model} | estimated fal.ai cost: ${guess:.2f} "
              "(plus ElevenLabs credits)")
        print("Nothing was generated. Get the user's approval, then run again with --approve AMOUNT.")
        raise SystemExit(2)

    ledger = out / "spend.json"

    def spent_so_far():
        return json.loads(ledger.read_text())["usd"] if ledger.exists() else 0

    def spend(usd):
        def approve():
            spent = spent_so_far()
            if spent + usd > approve_usd + 1e-6:
                die(f"stopped before spending more: ${spent:.2f} used, next step is ${usd:.2f}, "
                    f"approved limit is ${approve_usd:.2f}")
            ledger.write_text(json.dumps({"usd": round(spent + usd, 4)}))
            print(f"spending about ${usd:.2f} (total ${spent + usd:.2f} of ${approve_usd:.2f})", flush=True)
        return approve

    frame = plan.get("first_frame")
    if not frame:
        if guess > approve_usd + 1e-6 and not frame_only:
            die(f"the estimate is ${guess:.2f}, above the approved ${approve_usd:.2f}")
        images, who = [plan["product_photo"]], plan.get("presenter", "a friendly presenter in their late twenties")
        if plan.get("presenter_photo"):
            images.append(plan["presenter_photo"])
            who = "the exact person in the second image, same face and hair"
        frame = run_job(FRAME_APP, {"image_urls": images}, {
            "prompt": f"Photorealistic frame from a product video. {who[0].upper() + who[1:]}, sits behind a table facing "
                      "the camera, chest up, both hands visible, mouth relaxed and closed. The product from the "
                      "first image stands on the table beside them with exactly the same shape, colours and label, "
                      f"not covering the face. Setting: {plan.get('setting', 'warm, softly lit living room')}. "
                      "Shallow depth of field. No added text.",
            "aspect_ratio": plan["aspect"], "resolution": "2K"}, out, "first-frame", ".png", spend(FRAME_USD))
    if frame_only:
        print(f"Show this to the user before continuing: {frame}")
        return frame

    voices = []
    for i, scene in enumerate(scenes, 1):
        tts = plan.get("tts_model", "eleven_v3")
        tag = hashlib.sha256(json.dumps([scene["say"].strip(), plan["voice_id"], tts, plan.get("language")]).encode()).hexdigest()[:10]
        folder = out / f"scene-{i}-{tag}"
        folder.mkdir(exist_ok=True)
        done = folder / "voice.mp3"
        voices.append(done if done.exists() else make_voice(scene["say"], plan["voice_id"], folder, tts,
                                                                  plan.get("language")))
    lengths = [duration(v) for v in voices]
    total = ad_cost(plan, lengths)
    if total > approve_usd + 1e-6:
        die(f"with the real voice length this costs about ${total:.2f}, above the approved ${approve_usd:.2f}. "
            "Ask the user to approve the new amount.")

    clips, words, clock, start = [], [], 0.0, frame
    for i, (scene, voice, seconds) in enumerate(zip(scenes, voices, lengths), 1):
        print(f"--- scene {i} of {len(scenes)} ---", flush=True)
        spec, folder, n = ACTION_MODELS[model], voice.parent, clip_length(model, seconds)
        if not scene.get("continue"):
            start = frame
        fields = {"prompt": f"{scene['action'].rstrip('. ')}. The presenter talks to the camera the whole time, mouth "
                            "clearly visible and never covered. One continuous shot, fixed camera, natural movement. "
                            "The product keeps its exact shape and label. No captions or added text.",
                  "duration": spec["format"].format(n), "generate_audio": False}
        if model == "veo":
            fields.update(aspect_ratio=plan["aspect"], resolution="720p")
        action = run_job(spec["app"], {spec["image"]: start}, fields, folder, "action", ".mp4", spend(n * spec["usd"]))
        clip = best_lipsync(plan, action, voice, folder, n, spend, lambda: approve_usd - spent_so_far())
        clips.append(clip)
        timing = folder / "words.json"
        if timing.exists():
            words += [{**w, "start": w["start"] + clock, "end": w["end"] + clock}
                      for w in json.loads(timing.read_text(encoding="utf-8"))]
        clock += duration(clip)
        # A following scene with "continue": true starts from this picture.
        start = folder / "last.png"
        run(["ffmpeg", "-y", "-v", "error", "-sseof", "-0.2", "-i", clip, "-update", "1", start])

    if plan.get("captions", True) is False:
        words = []
    if plan.get("product_photo") and plan.get("end_card", True):
        clips.append(end_card(plan, frame, out))
        if plan.get("cta"):
            words.append({"text": plan["cta"], "start": clock + 0.1, "end": clock + 2})
    joined, sound = out / "joined.mp4", out / "joined.wav"
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for clip in clips:
        cmd += ["-i", clip]
    pads = "".join(f"[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo[a{i}];" for i in range(len(clips)))
    run(cmd + ["-filter_complex", pads + "".join(f"[{i}:v][a{i}]" for i in range(len(clips)))
               + f"concat=n={len(clips)}:v=1:a=1[v][a]", "-map", "[v]", "-map", "[a]", "-c:v", "libx264",
               "-crf", "16", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "256k", joined])
    run(["ffmpeg", "-y", "-v", "error", "-i", joined, "-vn", sound])
    final = finish(joined, sound, out, words=words, font=plan.get("font", "Arial"), music=plan.get("music"))
    check(final, sound, out)
    return final


def doctor():
    ok = True
    for tool in ("ffmpeg", "ffprobe"):
        found = bool(shutil.which(tool))
        ok &= found
        print(f"{tool}: {'ok' if found else 'MISSING'}")
    if shutil.which("ffmpeg"):
        found = " ass " in run(["ffmpeg", "-hide_banner", "-filters"]).decode()
        ok &= found
        print(f"ffmpeg captions: {'ok' if found else 'MISSING (needs an ffmpeg build with libass)'}")
    for module in ("fal_client", "numpy"):
        try:
            __import__(module)
            print(f"{module}: ok")
        except ImportError:
            ok = False
            print(f"{module}: MISSING")
    for name, needed in (("FAL_KEY", True), ("ELEVENLABS_API_KEY", False)):
        found = bool(os.environ.get(name))
        ok &= found or not needed
        print(f"{name}: {'set' if found else 'MISSING' if needed else 'not set (only needed to create a voice)'}")
    return ok


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="check tools and keys")

    s = sub.add_parser("voice", help="script text -> voice.mp3 + words.json")
    s.add_argument("--script", required=True, help="UTF-8 text file")
    s.add_argument("--voice-id", required=True)
    s.add_argument("--tts-model", default="eleven_v3")
    s.add_argument("--language", help="for example bn, en, hi")

    g = sub.add_parser("generate", help="photo or video + voice -> talking video (paid)")
    g.add_argument("--source", required=True, help="photo for avatar models, video for sync models")
    g.add_argument("--audio", required=True)
    g.add_argument("--model", choices=MODELS, default="kling-pro")
    g.add_argument("--prompt", default="")
    g.add_argument("--resolution", choices=OMNIHUMAN_MAX_SECONDS, default="1080p", help="omnihuman only")
    g.add_argument("--yes", action="store_true", help="the user approved the cost")
    g.add_argument("--new-job", action="store_true", help="ignore saved results and pay again")

    f = sub.add_parser("finish", help="align voice, resize, add captions and music")
    f.add_argument("--video", required=True)
    f.add_argument("--audio", required=True)
    f.add_argument("--aspect", choices=SIZES)
    f.add_argument("--words", help="words.json from the voice step; adds captions")
    f.add_argument("--font", default="Arial")
    f.add_argument("--music")

    c = sub.add_parser("check", help="check length and sound, save mouth frames")
    c.add_argument("--video", required=True)
    c.add_argument("--audio", required=True)

    d = sub.add_parser("ad", help="script plan -> finished product video (paid)")
    d.add_argument("--plan", required=True, help="see templates/ad.json")
    d.add_argument("--approve", type=float, metavar="USD", help="most the user agreed to spend on fal.ai")
    d.add_argument("--frame-only", action="store_true", help="only create the first frame, so the user can check it")
    for x in (s, g, f, c, d):
        x.add_argument("--out", default="output", help="project folder")

    a = p.parse_args(argv)
    if a.cmd == "doctor":
        return 0 if doctor() else 1
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.cmd == "voice":
        make_voice(Path(a.script).read_text(encoding="utf-8"), a.voice_id, out, a.tts_model, a.language)
    elif a.cmd == "generate":
        generate(a.model, a.source, a.audio, out, a.prompt, a.resolution, a.yes, a.new_job)
    elif a.cmd == "finish":
        words = json.loads(Path(a.words).read_text(encoding="utf-8")) if a.words else None
        finish(a.video, a.audio, out, a.aspect, words, a.font, a.music)
    elif a.cmd == "ad":
        make_ad(load_plan(a.plan), out, a.approve, a.frame_only)
    elif a.cmd == "check":
        return 0 if check(a.video, a.audio, out) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
