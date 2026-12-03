import os
import json
import random
import asyncio
import pathlib
import subprocess
import datetime

import requests
import edge_tts
import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont

# ---------- الإعدادات (يمكنك تغييرها) ----------
GEMINI_KEY = os.environ["GEMINI_API_KEY"]
PEXELS_KEY = os.environ.get("PEXELS_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-4-hydrogen")
VOICE = os.environ.get("TTS_VOICE", "ar-SA-HamedNeural")
THEME = os.environ.get("STORY_THEME", "قصة قصيرة مشوقة تنتهي بعبرة")
SCENES = 6
W, H = 1080, 1920
FPS = 30
# ------------------------------------------------


def gemini_story(prev_titles):
    prompt = f"""اكتب {THEME} بالعربية الفصحى المبسطة، مدتها حوالي 40 ثانية عند القراءة (نحو 100 كلمة).
قسّمها إلى {SCENES} مشاهد قصيرة. لكل مشهد:
- "text": جملة أو جملتان بالعربية.
- "keywords": كلمتان أو ثلاث بالإنجليزية للبحث عن صورة مناسبة (مناظر وأشياء عامة، بدون أشخاص مشهورين).
ابدأ بجملة تشدّ الانتباه. لا تكرر هذه العناوين السابقة: {prev_titles}
أعد JSON فقط بهذا الشكل:
{{"title": "...", "hashtags": ["...", "..."], "scenes": [{{"text": "...", "keywords": "..."}}]}}"""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
       body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 1.0},
    }
    for attempt in range(5):
        r = requests.post(
            url,
            headers={"x-goog-api-key": GEMINI_KEY},
            json=body,
            timeout=120,
        )
        if r.status_code in (429, 500, 503):
            print(f"Gemini busy ({r.status_code}), retry {attempt + 1}/5", flush=True)
            time.sleep(15 * (attempt + 1))
            continue
        break
    print(r.status_code, r.text[:300], flush=True)
    r.raise_for_status()
    r.raise_for_status()
    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text)


async def tts(text, path):
    await edge_tts.Communicate(text, VOICE, rate="-5%").save(path)


def duration(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", path]
    )
    return float(out)


def gradient_image(path):
    top = (random.randint(20, 90), random.randint(20, 90), random.randint(60, 140))
    bottom = (10, 10, 30)
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        c = tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
        d.line([(0, y), (W, y)], fill=c)
    img.save(path, "JPEG")


def get_image(keywords, path):
    if PEXELS_KEY:
        try:
            r = requests.get(
                "https://api.pexels.com/v1/search",
                headers={"Authorization": PEXELS_KEY},
                params={"query": keywords, "orientation": "portrait", "per_page": 10},
                timeout=30,
            )
            photos = r.json().get("photos", [])
            if photos:
                p = random.choice(photos)
                data = requests.get(p["src"]["large2x"], timeout=60).content
                with open(path, "wb") as f:
                    f.write(data)
                return
        except Exception as e:
            print("pexels failed:", e)
    gradient_image(path)


def find_font():
    try:
        return subprocess.check_output(["fc-match", "-f", "%{file}", "Amiri:bold"]).decode()
    except Exception:
        return "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


FONT = find_font()


def shape(s):
    return get_display(arabic_reshaper.reshape(s))


def make_subtitle(text, path):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, 70)
    max_w = W - 160
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if cur and d.textlength(shape(t), font=font) > max_w:
            lines.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        lines.append(cur)
    lh = 110
    block_h = lh * len(lines) + 60
    top = int(H * 0.72) - block_h // 2
    d.rounded_rectangle([60, top, W - 60, top + block_h], radius=30, fill=(0, 0, 0, 150))
    y = top + 30
    for ln in lines:
        s = shape(ln)
        tw = d.textlength(s, font=font)
        d.text(((W - tw) / 2, y), s, font=font, fill="white")
        y += lh
    img.save(path)


def render_segment(img, sub, audio, dur, out):
    frames = int(dur * FPS) + 1
    vf = (
        f"[0:v]scale=1188:2112:force_original_aspect_ratio=increase,crop=1188:2112,"
        f"zoompan=z='min(zoom+0.0007,1.15)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={frames}:s={W}x{H}:fps={FPS}[bg];"
        f"[bg][1:v]overlay=0:0,format=yuv420p[v]"
    )
    subprocess.check_call([
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", img, "-i", sub, "-i", audio,
        "-filter_complex", vf,
        "-map", "[v]", "-map", "2:a",
        "-af", "apad",
        "-t", f"{dur:.2f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-ar", "44100", "-ac", "2",
        out,
    ])


def main():
    out_dir = pathlib.Path("videos")
    out_dir.mkdir(exist_ok=True)
    work = pathlib.Path("work")
    work.mkdir(exist_ok=True)

    titles_file = out_dir / "titles.txt"
    prev = []
    if titles_file.exists():
        prev = titles_file.read_text(encoding="utf-8").splitlines()[-30:]

    story = gemini_story(prev)
    scenes = story["scenes"][:SCENES]
    print("Title:", story.get("title"))

    segs = []
    for i, sc in enumerate(scenes):
        a = work / f"a{i}.mp3"
        im = work / f"i{i}.jpg"
        sub = work / f"s{i}.png"
        seg = work / f"seg{i}.mp4"
        asyncio.run(tts(sc["text"], str(a)))
        dur = duration(str(a)) + 0.4
        get_image(sc["keywords"], str(im))
        make_subtitle(sc["text"], str(sub))
        render_segment(str(im), str(sub), str(a), dur, str(seg))
        segs.append(seg)

    lst = work / "list.txt"
    lst.write_text("".join(f"file '{s.resolve()}'\n" for s in segs), encoding="utf-8")

    stamp = datetime.datetime.utcnow().strftime("%Y-%m-%d_%H%M")
    final = out_dir / f"short_{stamp}.mp4"
    subprocess.check_call([
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(lst),
        "-c", "copy", str(final),
    ])

    tags = " ".join("#" + t.strip("# ").replace(" ", "_") for t in story.get("hashtags", []))
    caption = f"{story.get('title', '')}\n\n{tags}\n"
    (out_dir / f"short_{stamp}.txt").write_text(caption, encoding="utf-8")
    with open(titles_file, "a", encoding="utf-8") as f:
        f.write(story.get("title", "") + "\n")
    print("Done:", final)


if __name__ == "__main__":
    main()
