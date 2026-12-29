#!/usr/bin/env python3
"""Script -> Google Flow prompts; Flow clips -> finished video. Needs only Python 3.9+ and ffmpeg."""
import argparse
import array
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

SIZES = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080), "4:5": (1080, 1350)}
LANGUAGES = {"bn": "Bangla (Bangladesh accent)", "en": "English", "hi": "Hindi"}
MOODS = {
    "concerned": ("worried and caring, eyebrows raised together, slight head tilt",
                  "one open hand explains above the desk"),
    "empathetic": ("soft and understanding, slow nod", "one hand opens towards the camera"),
    "explaining": ("relaxed and clear, small nods", "both hands open and move with the words"),
    "serious": ("calm and serious, steady look into the camera", "hands rest, one small gesture"),
    "excited": ("bright and energetic, wide eyes, smile", "both hands lift with the words"),
    "smiling": ("warm natural smile, friendly eyes", "one hand rests on the chest"),
}
RATE = 8000   # sound is only measured at this rate, never saved at it
STEP = 0.02   # seconds per loudness reading
MAX_SECONDS = 10


def die(message):
    sys.exit(f"ERROR: {message}")


def run(cmd, cwd=None):
    r = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True)
    if r.returncode:
        die(f"{cmd[0]} failed: {r.stderr.decode(errors='replace').strip()[-700:]}")
    return r.stdout


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        die(f"cannot read {path}: {e}")


# ---------- script -> plan -> prompts ----------

TIME_LABEL = re.compile(
    r"^[^:\n।?!]{0,40}[(\[][^)\]\n]*(?:সেকেন্ড|সেঃ|सेकंड|sec|\ds)[^)\]\n]*[)\]]\s*[:：\-–]?\s*", re.I | re.M)


def clean_script(text):
    """Drop stage labels such as "Problem (0-4 seconds):" and markdown marks; keep every spoken word."""
    text = TIME_LABEL.sub("\n\n", text)
    return re.sub(r"[*_#`>]+", "", text).strip()


def sentences(text):
    out = []
    for line in text.splitlines():
        # A dot ends a sentence only before a space, so 2.5 stays whole.
        out += [s.strip() for s in re.findall(r".+?(?:[।॥?!]+[\"'”’]?|\.(?=\s|$)|$)", line) if s.strip()]
    return out


def pieces(sentence, limit):
    """Cut a sentence that is too long for one clip, at commas when possible."""
    if len(sentence.split()) <= limit:
        return [sentence]
    out, now = [], []
    for part in re.findall(r"[^,;，]+[,;，]?", sentence):
        words = part.split()
        if now and len(now) + len(words) > limit:
            out.append(now)
            now = []
        now = now + words
        while len(now) > limit:
            out.append(now[:limit])
            now = now[limit:]
    if now:
        out.append(now)
    return [" ".join(x) for x in out]


def split_script(text, seconds, words_per_second=2.3):
    """Group whole sentences into clips that can be spoken in the time."""
    limit = max(3, int(seconds * words_per_second))
    clips = []
    for section in re.split(r"\n\s*\n", clean_script(text)):
        new = True   # a new part of the script starts a new clip, unless it is only a few words
        size = len(section.split())
        for p in (p for s in sentences(section) for p in pieces(s, limit)):
            short = clips and min(size, len(clips[-1].split())) < 5
            if clips and (not new or short) and len((clips[-1] + " " + p).split()) <= limit:
                clips[-1] += " " + p
            else:
                clips.append(p)
            new = False
    if not clips:
        die("the script is empty")
    return clips


def pick_mood(text, index, count):
    if index == count - 1 and count > 1:
        return "smiling"
    return "concerned" if "?" in text else "explaining"


def make_plan(text, seconds, aspect, language, presenter, setting, rights):
    clips = split_script(text, seconds)
    return {"aspect": aspect, "language": language, "seconds": seconds, "presenter_rights": rights,
            "presenter": presenter, "setting": setting,
            "clips": [{"say": c, "mood": pick_mood(c, i, len(clips)), "action": ""} for i, c in enumerate(clips)]}


def load_plan(path):
    try:
        plan = json.loads(read_text(path))
    except ValueError as e:
        die(f"{path} is not valid JSON: {e}")
    if not isinstance(plan, dict) or not isinstance(plan.get("clips"), list) or not plan["clips"]:
        die("the plan has no clips")
    if plan.get("aspect") not in SIZES:
        die(f"aspect must be one of {', '.join(SIZES)}")
    if plan.get("presenter_rights") not in ("ai", "self", "consent"):
        die('presenter_rights must be "ai" (invented person), "self" (the user) or "consent" (a person who agreed)')
    if not isinstance(plan.get("seconds"), (int, float)) or not 3 <= plan["seconds"] <= MAX_SECONDS:
        die(f"seconds must be between 3 and {MAX_SECONDS}")
    for i, c in enumerate(plan["clips"], 1):
        if not isinstance(c, dict) or not str(c.get("say", "")).strip():
            die(f"clip {i} has nothing to say")
        if c.get("mood") not in MOODS:
            die(f"clip {i}: mood must be one of {', '.join(MOODS)}")
    return plan


def prompt_for(plan, i):
    c, first = plan["clips"][i], i == 0
    look, hands = MOODS[c["mood"]]
    who = plan.get("presenter") or "the person in the reference image"
    if plan["presenter_rights"] == "ai":
        same = f"Presenter: {who}. Keep the same face, hair and clothes in every clip."
    else:
        same = (f"Presenter: {who}. Copy the face shape, jawline, beard, eyebrows and hair exactly from the "
                "reference image. Do not make the face wider, smoother or younger.")
    lang = LANGUAGES.get(plan.get("language"), plan.get("language") or "the language of the line")
    return "\n".join([
        f"Medium shot, eye level, fixed camera, {plan['aspect']}, one continuous {plan['seconds']:g}-second shot.",
        same,
        f"Setting: {plan.get('setting') or 'the same place as the reference image'}. "
        "Softly blurred background, bright soft light, sharp face and mouth.",
        "" if first else "Same clothes, light, framing and voice as the clip before.",
        f"Expression: {look}.",
        f"Movement: {c.get('action') or hands}. Natural blinking every 3-4 seconds. Hands never cover the mouth.",
        f'The presenter looks at the camera and says in {lang}, with clear lip movement: "{c["say"].strip()}"',
        "Clean close voice, no music, no other voices. No subtitles, no captions, no text on screen.",
    ]).replace("\n\n", "\n")


def write_prompts(plan, out):
    text = []
    for i in range(len(plan["clips"])):
        text.append(f"===== CLIP {i + 1} of {len(plan['clips'])} =====\n{prompt_for(plan, i)}\n")
    path = out / "prompts.txt"
    path.write_text("\n".join(text), encoding="utf-8")
    return path


# ---------- measuring ----------

def probe(path):
    if not Path(path).is_file():
        die(f"file not found: {path}")
    info = json.loads(run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path]))
    kinds = {s["codec_type"]: s for s in reversed(info.get("streams", []))}
    return info, kinds.get("video"), kinds.get("audio")


def loudness(path):
    """Loudness in dB every STEP seconds."""
    raw = run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:a:0", "-ac", "1", "-ar", RATE,
               "-af", "highpass=f=120", "-f", "s16le", "-"])
    pcm = array.array("h", raw[:len(raw) // 2 * 2])
    if sys.byteorder == "big":
        pcm.byteswap()
    n = int(RATE * STEP)
    return [10 * math.log10(sum(x * x for x in pcm[i:i + n]) / n / 32768 ** 2 + 1e-10)
            for i in range(0, len(pcm) - n + 1, n)]


def speech(levels, gap=0.16, blip=0.08):
    """Spoken parts as [start, end] in seconds."""
    if not levels:
        return []
    s = sorted(levels)
    loud, quiet = s[int(len(s) * .95)], s[int(len(s) * .05)]
    if loud < -55:
        return []
    line = max(loud - 32, min(quiet + 8, loud - 12), -60)
    spans = []
    for i, v in enumerate(levels):
        if v > line:
            t = i * STEP
            if spans and t - spans[-1][1] < gap:
                spans[-1][1] = t + STEP
            else:
                spans.append([t, t + STEP])
    return [x for x in spans if x[1] - x[0] >= blip]


# ---------- captions ----------

def width(text):
    """Visible letters: Bangla and Hindi vowel signs do not take a place of their own."""
    return sum(unicodedata.category(c) not in ("Mn", "Mc", "Cf") for c in text)


def weight(word):
    n = max(1, sum(c.isalnum() or unicodedata.category(c) in ("Mc", "Mn") for c in word))
    return n + 3 * sum(c.isdigit() for c in word)  # numbers take longer to say than to write


def ends(word):
    return bool(re.search(r"[।॥?!.,;:—]['\"”’]?$", word))


def group(words, max_chars):
    """Short caption lines: break at punctuation first, then split what is too long evenly."""
    parts, now = [], []
    for w in words:
        now.append(w)
        if ends(w):
            stop = re.search(r"[।॥?!.]", w[-2:])
            # Short phrases before a comma stay together when they fit.
            if parts and not ends_sentence(parts[-1][-1]) and width(" ".join(parts[-1] + now)) <= max_chars:
                parts[-1] += now
                now = []
            elif stop or width(" ".join(now)) > max_chars * .45:
                parts.append(now)
                now = []
    if now:
        parts.append(now)
    lines = []
    for p in parts:
        for k in range(1, len(p) + 1):
            # Best way to cut into k lines: the longest line is as short as possible.
            best = {0: (0, [])}
            for _ in range(k):
                new = {}
                for i, (worst, cut) in best.items():
                    for j in range(i + 1, len(p) + 1):
                        x = max(worst, width(" ".join(p[i:j])))
                        if j not in new or x < new[j][0]:
                            new[j] = (x, cut + [p[i:j]])
                best = new
            if best[len(p)][0] <= max_chars or k == len(p):
                lines += best[len(p)][1]
                break
    return lines


def ends_sentence(word):
    return bool(re.search(r"[।॥?!.]['\"”’]?$", word))


def time_lines(lines, spans, total):
    """Start and end for each line: words share the spoken time, sentence ends move to real pauses."""
    if not lines:
        return []
    spans = spans or [[0.0, total]]
    spoken = sum(b - a for a, b in spans)

    def clock(share):
        left = share * spoken
        for a, b in spans:
            if left <= b - a:
                return a + left
            left -= b - a
        return spans[-1][1]

    weights = [sum(weight(w) for w in x) for x in lines]
    whole, done, cuts = sum(weights), 0, []
    pauses = [(a[1], b[0]) for a, b in zip(spans, spans[1:])]
    # Choose pauses for the line ends together, in order, so that no pause is used twice.
    marks = []
    for x, w in zip(lines[:-1], weights[:-1]):
        done += w
        marks.append((clock(done / whole), ends(x[-1])))
    n, m, big = len(marks), len(pauses), 1e9
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    take = [[False] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        guess, stop = marks[i - 1]
        alone = 0.9 if stop else 0.0
        best[i][0] = best[i - 1][0] + alone
        for j in range(1, m + 1):
            a, b = pauses[j - 1]
            far = 0 if a <= guess <= b else min(abs(guess - a), abs(guess - b))
            use = best[i - 1][j - 1] + (far - min(.6, b - a) if stop else far * 3 - .05) if far < 1.6 else big
            skip = min(best[i][j - 1], best[i - 1][j] + alone)
            best[i][j], take[i][j] = min(use, skip), use < skip
    chosen, i, j = {}, n, m
    while i and j:
        if take[i][j]:
            chosen[i - 1] = pauses[j - 1]
            i, j = i - 1, j - 1
        elif best[i][j] == best[i][j - 1]:
            j -= 1
        else:
            i -= 1
    # Lines between two known pauses share the spoken time between them.
    known = [(-1, spans[0][0], spans[0][0])] + [(k, *chosen[k]) for k in sorted(chosen)] + \
            [(len(lines) - 1, spans[-1][1], spans[-1][1])]
    times = []
    for (k0, _, start), (k1, stop, _) in zip(known, known[1:]):
        inside = [[max(a, start), min(b, stop)] for a, b in spans if b > start and a < stop]
        length, total_w, at = sum(b - a for a, b in inside), sum(weights[k0 + 1:k1 + 1]), 0
        here = start
        for k in range(k0 + 1, k1 + 1):
            at += weights[k]
            left, end = at / total_w * length, stop
            for a, b in inside:
                if left <= b - a + 1e-9:
                    end = a + left
                    break
                left -= b - a
            times.append([here, stop if k == k1 else end])
            here = end
    # Keep a line on screen a little after its last word, but never over the next one.
    for k, t in enumerate(times):
        after = times[k + 1][0] if k + 1 < len(times) else total
        t[1] = min(max(t[1] + .25, t[0] + .5), after)
    return [(round(a, 3), round(b, 3), " ".join(x)) for (a, b), x in zip(times, lines)]


def stamp(t, srt=False):
    ms = max(0, round(t * 1000))
    h, m, s = ms // 3600000, ms // 60000 % 60, ms // 1000 % 60
    return f"{h:02}:{m:02}:{s:02},{ms % 1000:03}" if srt else f"{h}:{m:02}:{s:02}.{ms % 1000 // 10:02}"


def write_captions(lines, out, w, h, font):
    (out / "captions.srt").write_text("".join(
        f"{i}\n{stamp(a, True)} --> {stamp(b, True)}\n{t}\n\n" for i, (a, b, t) in enumerate(lines, 1)), encoding="utf-8")
    tall = h > w
    size, up = round(min(w, h) * (.068 if tall else .076)), round(h * (.20 if tall else .07))
    ass = (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {w}\nPlayResY: {h}\nWrapStyle: 0\n\n[V4+ Styles]\n"
           "Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,BorderStyle,Outline,Shadow,"
           "Alignment,MarginL,MarginR,MarginV,Encoding\n"
           f"Style: C,{font},{size},&H00FFFFFF,&H00101010,&H80000000,-1,1,{size * .075:.1f},{size * .03:.1f},"
           f"2,{w // 14},{w // 14},{up},1\n\n[Events]\nFormat: Layer,Start,End,Style,Text\n")
    for a, b, t in lines:
        t = t.replace("\\", "/").replace("{", "(").replace("}", ")")
        ass += f"Dialogue: 0,{stamp(a)},{stamp(b)},C,{t}\n"
    (out / "captions.ass").write_text(ass, encoding="utf-8")


def find_font(text, wanted=None):
    if wanted:
        return wanted
    lang = "bn" if re.search(r"[\u0980-\u09ff]", text) else "hi" if re.search(r"[\u0900-\u097f]", text) else "en"
    if not shutil.which("fc-list"):
        return "Noto Sans"
    names = sorted({x.split(",")[0].strip() for x in
                    run(["fc-list", f":lang={lang}", "family"]).decode(errors="replace").splitlines() if x.strip()})
    if not names:
        die(f"no font for this language. Install one: sudo apt install fonts-noto-core (language: {lang})")
    good = [n for n in names if n.startswith("Noto Sans")] or names
    return min(good, key=len)


# ---------- finishing ----------

def finish(clips, texts, out, aspect=None, music=None, logo=None, font=None, captions=True, keep_ends=False):
    out.mkdir(parents=True, exist_ok=True)
    for extra in (music, logo):
        if extra and not Path(extra).is_file():
            die(f"file not found: {extra}")
    if texts and len(texts) != len(clips):
        die(f"the script has {len(texts)} parts but there are {len(clips)} clips. Send one clip per part, in order.")
    if captions and not texts:
        die("captions need the words: use --plan or --script, or add --no-captions")
    warn, parts, voices = [], [], []
    for i, c in enumerate(clips, 1):
        info, v, a = probe(c)
        if not v or not a:
            die(f"clip {i} ({c}) has no {'picture' if not v else 'sound'}")
        length = float(v.get("duration") or info["format"]["duration"])
        levels = loudness(c)
        spans = [[x, min(y, length)] for x, y in speech(levels) if x < length]
        if not spans:
            warn.append(f"clip {i}: no voice was found")
        start, stop = 0.0, length
        if spans and not keep_ends:   # cut dead time, keep a breath
            start, stop = max(0, spans[0][0] - .25), min(length, spans[-1][1] + .35)
        frame = 1 / fps(v)
        start, stop = round(start / frame) * frame, round(stop / frame) * frame
        if min(v["width"], v["height"]) < 700:
            warn.append(f"clip {i} is only {v['width']}x{v['height']}: download the largest size from Flow")
        said = [x for k, x in enumerate(levels) if any(s <= k * STEP < e for s, e in spans)]
        level = 10 * math.log10(sum(10 ** (x / 10) for x in said) / len(said)) if said else -20
        if texts and spans:
            speed = len(texts[i - 1].split()) / sum(e - s for s, e in spans)
            if speed > 4.5 or speed < 1:
                warn.append(f"clip {i}: {speed:.1f} words a second. Is this the right clip for these words?")
        parts.append({"start": start, "length": stop - start, "level": level, "video": v,
                      "spans": [[max(0, s - start), min(stop, e) - start] for s, e in spans if s < stop]})
        voices.append(level)
    v0 = parts[0]["video"]
    if not aspect:
        r = v0["width"] / v0["height"]
        aspect = min(SIZES, key=lambda k: abs(SIZES[k][0] / SIZES[k][1] - r))
    w, h = SIZES[aspect]
    rate = min(60, round(fps(v0), 3))
    target = sorted(voices)[len(voices) // 2]
    cmd, chain = ["ffmpeg", "-y", "-v", "error"], []
    for i, (c, p) in enumerate(zip(clips, parts)):
        cmd += ["-i", Path(c).resolve()]
        s, n = p["start"], p["length"]
        gain = max(-20, min(20, target - p["level"]))
        chain.append(
            f"[{i}:v:0]trim=start={s:.4f}:duration={n:.4f},setpts=PTS-STARTPTS,split[a{i}][b{i}];"
            f"[a{i}]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=30:2[g{i}];"
            f"[b{i}]scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos[f{i}];"
            f"[g{i}][f{i}]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={rate},format=yuv420p[v{i}];"
            f"[{i}:a:0]atrim=start={s:.4f}:duration={n:.4f},asetpts=PTS-STARTPTS,aresample=48000,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,volume={gain:.2f}dB,"
            f"apad=whole_dur={n:.4f},afade=t=in:d=0.02,afade=t=out:st={max(0, n - .03):.4f}:d=0.03[s{i}]")
    k = len(clips)
    chain.append("".join(f"[v{i}][s{i}]" for i in range(k)) + f"concat=n={k}:v=1:a=1[vj][aj]")
    picture, total = "vj", sum(p["length"] for p in parts)
    if logo:
        cmd += ["-i", Path(logo).resolve()]
        chain.append(f"[{k}:v]scale={round(min(w, h) * .16)}:-1[lg];[vj][lg]overlay=W-w-{w // 30}:{w // 30}[vl]")
        picture = "vl"
    lines = []
    if captions:
        chars, at = {"16:9": 34, "1:1": 23}.get(aspect, 22), 0.0
        for text, p in zip(texts, parts):
            lines += [(a + at, b + at, t) for a, b, t in
                      time_lines(group(clean_script(text).split(), chars), p["spans"], p["length"])]
            at += p["length"]
        write_captions(lines, out, w, h, find_font(" ".join(texts), font))
        chain.append(f"[{picture}]ass=captions.ass[vc]")
        picture = "vc"
    norm = "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000"
    if music:
        cmd += ["-stream_loop", "-1", "-i", Path(music).resolve()]
        chain.append(
            f"[aj]asplit[say][key];[{k + bool(logo)}:a:0]aresample=48000,aformat=channel_layouts=stereo,"
            f"loudnorm=I=-30:TP=-6,aresample=48000,afade=t=out:st={max(0, total - 1.2):.3f}:d=1.2[m];"
            "[m][key]sidechaincompress=threshold=0.03:ratio=4:release=400[duck];"
            f"[say][duck]amix=inputs=2:duration=first:normalize=0,{norm}[aud]")
    else:
        chain.append(f"[aj]{norm}[aud]")
    final, part = out / "final.mp4", out / "final.part.mp4"
    run(cmd + ["-filter_complex", ";".join(chain), "-map", f"[{picture}]", "-map", "[aud]", "-t", f"{total:.3f}",
               "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p", "-c:a", "aac",
               "-b:a", "192k", "-movflags", "+faststart", part.resolve()], cwd=out)
    part.replace(final)
    _, v, a = probe(final)
    if abs(float(v["duration"]) - total) > .15 or abs(float(a["duration"]) - total) > .15:
        warn.append("the picture and sound lengths differ: watch the end of the video")
    mids = [(x + y) / 2 for x, y, _ in lines] or [total * f for f in (.1, .4, .7, .95)]
    mids = [mids[round(i * (len(mids) - 1) / 5)] for i in range(6)] if len(mids) > 6 else mids
    with tempfile.TemporaryDirectory() as d:
        for i, t in enumerate(mids):
            run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", final, "-frames:v", "1",
                 "-vf", "scale=480:-2", f"{d}/{i:02}.png"])
        run(["ffmpeg", "-y", "-v", "error", "-i", f"{d}/%02d.png", "-vf", f"tile=3x{math.ceil(len(mids) / 3)}",
             "-frames:v", "1", "-update", "1", out / "check.jpg"])
    print(json.dumps({"final": str(final), "seconds": round(total, 2), "size": f"{w}x{h}", "clips": k,
                      "captions": len(lines), "check_picture": str(out / "check.jpg"), "warnings": warn},
                     ensure_ascii=False, indent=1))
    return lines


def fps(v):
    a, _, b = (v.get("avg_frame_rate") or v.get("r_frame_rate") or "24/1").partition("/")
    value = float(a) / float(b or 1) if float(b or 1) else 0
    return value if 1 <= value <= 240 else 24.0


def script_parts(path):
    return [" ".join(p.split()) for p in re.split(r"\n\s*\n", clean_script(read_text(path))) if p.strip()]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="check ffmpeg and fonts")
    s = sub.add_parser("plan", help="script -> plan.json and prompts.txt")
    s.add_argument("--script", required=True)
    s.add_argument("--rights", required=True, choices=("ai", "self", "consent"),
                   help="ai: invented person; self: the user; consent: a real person who agreed")
    s.add_argument("--presenter", default="", help="short description")
    s.add_argument("--setting", default="")
    s.add_argument("--language", default="bn")
    s.add_argument("--aspect", choices=SIZES, default="16:9")
    s.add_argument("--seconds", type=float, default=8, help="length of one Flow clip")
    r = sub.add_parser("prompts", help="plan.json (after editing) -> prompts.txt")
    r.add_argument("--plan", required=True)
    f = sub.add_parser("finish", help="Flow clips -> final.mp4")
    f.add_argument("--clips", required=True, nargs="+", help="in the order of the plan")
    words = f.add_mutually_exclusive_group()
    words.add_argument("--plan")
    words.add_argument("--script", help="spoken words, with an empty line between clips")
    f.add_argument("--aspect", choices=SIZES)
    f.add_argument("--music")
    f.add_argument("--logo")
    f.add_argument("--font")
    f.add_argument("--no-captions", action="store_true")
    f.add_argument("--keep-ends", action="store_true", help="do not cut silence at the ends of clips")
    for x in (s, r, f):
        x.add_argument("--out", default="output", type=Path)
    a = p.parse_args(argv)
    for tool in ("ffmpeg", "ffprobe"):
        if a.cmd in ("doctor", "finish") and not shutil.which(tool):
            die(f"{tool} is missing. Install it: sudo apt install ffmpeg")
    if a.cmd == "doctor":
        if " ass " not in run(["ffmpeg", "-hide_banner", "-filters"]).decode():
            die("this ffmpeg cannot draw captions (no libass). Use the ffmpeg from your system packages.")
        print("ffmpeg: ok\nBangla font:", find_font("ক"))
    elif a.cmd == "finish":
        plan = load_plan(a.plan) if a.plan else None
        texts = [c["say"] for c in plan["clips"]] if plan else script_parts(a.script) if a.script else None
        finish(a.clips, texts, a.out, a.aspect or (plan and plan["aspect"]), a.music, a.logo, a.font,
               not a.no_captions, a.keep_ends)
    else:
        a.out.mkdir(parents=True, exist_ok=True)
        if a.cmd == "plan":
            path = a.out / "plan.json"
            if path.exists():
                die(f"{path} already exists. Edit it and run 'prompts', or choose another --out.")
            if not 3 <= a.seconds <= MAX_SECONDS:
                die(f"--seconds must be between 3 and {MAX_SECONDS}")
            plan = make_plan(read_text(a.script), a.seconds, a.aspect, a.language, a.presenter, a.setting, a.rights)
            path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"plan: {path}")
        else:
            plan = load_plan(a.plan)
        print(f"prompts: {write_prompts(plan, a.out)}\n{len(plan['clips'])} clips of {plan['seconds']:g} seconds")


if __name__ == "__main__":
    main()
