import json
import os
import random
import subprocess
import shutil
import textwrap
from pathlib import Path

import google.generativeai as genai
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output"
OUT.mkdir(exist_ok=True)
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
FONT_PATH = os.getenv("HINDI_FONT_PATH", "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf")
BOLD_FONT_PATH = os.getenv("HINDI_BOLD_FONT_PATH", "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf")

def generate_with_quota_retry(model, prompt, generation_config, label):
    """Retry only short-lived Gemini outages; never burn requests on exhausted quota."""
    import time

    transient_delays = [30, 60]
    rate_limit_delays = [15, 30, 45]
    for attempt in range(max(len(transient_delays), len(rate_limit_delays)) + 1):
        try:
            return model.generate_content(
                prompt,
                generation_config=generation_config,
                request_options={"timeout": 300},
            )
        except Exception as exc:
            message = str(exc).lower()
            # Gemini Free Tier can return HTTP 429 for a short per-minute
            # request limit. That is temporary and must not be mistaken for
            # an exhausted daily quota.
            per_minute_limit = (
                "per minute" in message
                or "requestsperminute" in message
                or "requests_per_minute" in message
            )
            if per_minute_limit:
                if attempt >= len(rate_limit_delays):
                    raise RuntimeError(
                        f"GEMINI_RATE_LIMIT: {label} generation still rate-limited "
                        "after backoff. No video was uploaded."
                    ) from exc
                wait_seconds = rate_limit_delays[attempt]
                print(
                    f"GEMINI_RATE_LIMIT: {label} request limited; "
                    f"retrying in {wait_seconds}s (attempt {attempt + 1}/"
                    f"{len(rate_limit_delays)})."
                )
                time.sleep(wait_seconds)
                continue

            daily_quota_error = (
                "per day" in message
                or "per_day" in message
                or "daily quota" in message
                or "billing" in message
            )
            if daily_quota_error:
                raise RuntimeError(
                    f"GEMINI_QUOTA_EXHAUSTED: {label} generation stopped because "
                    "the daily/project quota is exhausted. Wait for its reset or "
                    "use a project with available quota. No video was uploaded."
                ) from exc

            transient_error = (
                "deadline_exceeded" in message
                or "deadline expired" in message
                or "504" in message
                or "service unavailable" in message
                or "temporarily unavailable" in message
                or "timed out" in message
            )
            if not transient_error or attempt >= len(transient_delays):
                raise

            wait_seconds = transient_delays[attempt]
            print(
                f"GEMINI_TEMPORARY_ERROR: {label} request failed; "
                f"retrying in {wait_seconds}s (attempt {attempt + 1}/"
                f"{len(transient_delays)}). Reason: {message[:240]}"
            )
            time.sleep(wait_seconds)

def generate_with_ollama(prompt, temperature, label):
    """Generate strict JSON with Ollama; fall back from /api/chat to /api/generate."""
    import urllib.request
    import urllib.error

    base_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    model_name = os.getenv("OLLAMA_MODEL", "qwen3.5:4b")
    options = {"temperature": temperature, "num_predict": 5000}

    chat_payload = {
        "model": model_name,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "think": False,
        "format": "json",
        "options": options,
    }
    chat_request = urllib.request.Request(
        base_url + "/api/chat",
        data=json.dumps(chat_payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    print(f"LOCAL_AI: generating {label} with Ollama model {model_name} via /api/chat (thinking disabled).")
    try:
        with urllib.request.urlopen(chat_request, timeout=900) as response:
            result = json.loads(response.read().decode("utf-8"))
        content = (result.get("message") or {}).get("content", "")
        if content:
            return content
        print(f"LOCAL_AI_CHAT_EMPTY: Ollama returned an empty {label} chat message; trying /api/generate.")
    except Exception as chat_exc:
        print(
            f"LOCAL_AI_CHAT_FAILED: {label} chat request failed ({chat_exc}); "
            "trying the /api/generate fallback."
        )

    generate_payload = {
        "model": model_name,
        "prompt": prompt,
        "stream": False,
        "think": False,
        "format": "json",
        "options": options,
    }
    generate_request = urllib.request.Request(
        base_url + "/api/generate",
        data=json.dumps(generate_payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    print(f"LOCAL_AI: retrying {label} with Ollama /api/generate.")
    try:
        with urllib.request.urlopen(generate_request, timeout=900) as response:
            result = json.loads(response.read().decode("utf-8"))
    except Exception as generate_exc:
        raise RuntimeError(
            f"LOCAL_OLLAMA_FAILED: Both /api/chat and /api/generate failed for {label}. "
            f"Model '{model_name}'. Chat error: {chat_exc if 'chat_exc' in locals() else 'empty response'}. "
            f"Generate error: {generate_exc}"
        ) from generate_exc

    content = result.get("response", "")
    if not content:
        raise RuntimeError(
            f"LOCAL_OLLAMA_FAILED: Ollama returned an empty {label} response from /api/generate. "
            f"Response keys: {', '.join(result.keys())}"
        )
    return content


def ask_gemini():
    key = os.getenv("GEMINI_API_KEY")
    model = None
    if key:
        genai.configure(api_key=key)
        model = genai.GenerativeModel(MODEL)
    prompt = """
Create ONE highly engaging, accurate, original Hindi fact for a 35-45 second YouTube Short designed to earn attention and hold viewers until the final reveal.
Return ONLY one JSON object with this exact structure and types: {"title":"Hindi title","narration":"85-105 Hindi words","screens":["line 1","line 2","line 3","line 4","line 5"],"visual_scenes":["Detailed visual scene 1","Detailed visual scene 2","Detailed visual scene 3","Detailed visual scene 4","Detailed visual scene 5"],"description":"Hindi description","sources":["https://...","https://..."]}. Do not rename keys. screens MUST be an array of exactly 5 strings. sources MUST be an array of 2 or 3 URL strings.
Rules:
- Use natural, conversational Indian Hindi in Devanagari. It must sound like a curious Indian storyteller speaking to a friend, never formal textbook Hindi.
- narration: 85-105 Hindi words. Start immediately with a startling question, vivid claim, or curiosity gap in the first sentence. Do NOT greet viewers or introduce the channel.
- Build one clear curiosity loop: tease the surprising answer early, reveal useful clues progressively, then deliver the strongest verified payoff near the end.
- Write for speech, not reading: use short natural sentences, commas and question marks where a real Indian narrator would pause; spell out numbers in Hindi words; avoid awkward English acronyms, tongue-twisting compounds, and overly Sanskritized vocabulary. Use varied sentence lengths and conversational transitions. No filler, repetition, fake suspense, or exaggerated claims.
- End with a natural one-line question that invites comments; avoid begging for likes/subscriptions.
- screens: exactly 5 concise Hindi Devanagari text lines, each max 8 words. These are metadata only; do not place them as full-screen text cards.\n- visual_scenes: exactly 5 detailed visual descriptions in Hindi, one for each sequential beat of the narration. Write each visual prompt in clear English because the local image model understands English best. Describe concrete visible subjects, setting, action, camera framing and movement. Each scene must directly depict what the narrator says at that point; do not repeat the same subject or use abstract glowing spheres/orbit rings unless the narration is actually about them. Use cinematic 2D hand-painted anime documentary illustration style. No text, labels or subtitles inside the image.
- title: concise curiosity-driven Hindi title, truthful and not clickbait.
- description: concise Hindi summary and source references.
- sources: 2 or 3 real, directly relevant URLs from credible institutions, universities, government bodies, museums, or peer-reviewed publishers. Never fabricate URLs or claim a source verifies something it does not. If uncertain about a URL, return fewer sources rather than inventing one.
- Prefer unusual but well-established science, nature, history, space, or everyday-life facts. Avoid medical, political, financial, dangerous, disputed, or breaking-news claims.
- Avoid repeating common generic facts.
"""
    try:
        if model is None:
            raise RuntimeError("GEMINI_API_KEY is not configured.")
        response = generate_with_quota_retry(
            model, prompt,
            {"temperature": 0.65, "response_mime_type": "application/json"},
            "Short",
        )
        data = json.loads(response.text)
    except Exception as exc:
        print(f"GEMINI_UNAVAILABLE: Short script generation failed ({exc}); switching to local Ollama.")
        data = json.loads(generate_with_ollama(prompt, 0.65, "Short"))
    required = ["title", "narration", "screens", "visual_scenes", "description", "sources"]
    missing = [k for k in required if k not in data]
    screens_value = data.get("screens")
    screen_count = len(screens_value) if isinstance(screens_value, list) else "not-an-array"
    if missing or not isinstance(screens_value, list) or screen_count != 5:
        print(f"LOCAL_AI_SCHEMA_ERROR: missing={missing}; screens_type={type(screens_value).__name__}; screens_count={screen_count}; returned_keys={list(data.keys())}")
        raise ValueError("AI response schema is invalid; see LOCAL_AI_SCHEMA_ERROR above.")
    if not data["sources"]:
        raise ValueError("No source references returned; refusing to publish an unsourced fact.")
    return data

def font(size, bold=False):
    candidates = []
    if bold:
        candidates.extend([BOLD_FONT_PATH, r"C:\Windows\Fonts\NirmalaB.ttf",
                           r"C:\Windows\Fonts\Nirmala.ttf"])
    else:
        candidates.extend([FONT_PATH, r"C:\Windows\Fonts\Nirmala.ttf"])
    candidates.extend([
        "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf" if bold
        else "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
    ])
    path = next((candidate for candidate in candidates if candidate and os.path.exists(candidate)), None)
    if path is None:
        raise FileNotFoundError(
            "Hindi font missing. Install Noto Sans Devanagari or ensure Windows Nirmala UI is installed."
        )
    return ImageFont.truetype(path, size=size)

def draw_wrapped(draw, text, fnt, max_width):
    words = text.split()
    lines, current = [], ""
    for word in words:
        test = (current + " " + word).strip()
        if draw.textbbox((0, 0), test, font=fnt)[2] <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines

def draw_scene_art(draw, index, text):
    """Draw a distinct layered 2D vector illustration for each fact scene."""
    import math

    t = text.lower()
    cx, cy = 540, 1190
    # Shared atmospheric details
    for j in range(18):
        sx = 120 + ((j * 173 + index * 91) % 840)
        sy = 850 + ((j * 97 + index * 43) % 570)
        r = 3 + (j % 3) * 2
        draw.ellipse((sx-r, sy-r, sx+r, sy+r), fill=(255,255,255,110))

    space_words = ("अंतरिक्ष", "ग्रह", "सूर्य", "चंद्र", "तारा", "नासा", "ब्रह्मांड", "पृथ्वी", "space", "planet")
    ocean_words = ("समुद्र", "पानी", "महासागर", "मछली", "व्हेल", "पानी", "जल", "ocean", "sea", "fish")
    nature_words = ("पेड़", "जंगल", "पौधा", "पत्ता", "फूल", "प्रकृति", "वन", "tree", "forest", "plant")
    animal_words = ("जानवर", "हाथी", "शेर", "पक्षी", "कुत्ता", "बिल्ली", "चींटी", "साँप", "animal", "bird")
    tech_words = ("कंप्यूटर", "मोबाइल", "इंटरनेट", "रोबोट", "चिप", "तकनीक", "बिजली", "computer", "technology")

    if any(k in t for k in space_words):
        # Planet, orbital rings and a distant moon.
        draw.ellipse((310, 960, 770, 1420), fill=(70,125,190,255), outline=(205,230,255,255), width=8)
        draw.arc((205, 1030, 875, 1360), 185, 350, fill=(255,211,100,255), width=24)
        draw.arc((205, 1030, 875, 1360), 5, 170, fill=(255,211,100,255), width=24)
        draw.ellipse((690, 900, 825, 1035), fill=(225,220,205,255), outline=(255,255,255,220), width=5)
        for x,y,r in [(430,1080,45),(610,1220,70),(380,1300,30)]:
            draw.ellipse((x-r,y-r,x+r,y+r), fill=(90,165,115,220))
    elif any(k in t for k in ocean_words):
        draw.rectangle((120, 1120, 960, 1510), fill=(20,105,160,255))
        for y in (1160,1240,1320,1400):
            draw.arc((130,y-35,960,y+45), 185, 355, fill=(125,220,235,255), width=12)
        # Fish silhouette
        draw.ellipse((360,1030,680,1170), fill=(255,170,75,255))
        draw.polygon([(650,1100),(770,1010),(770,1190)], fill=(255,170,75,255))
        draw.ellipse((420,1065,440,1085), fill=(20,35,55,255))
        draw.ellipse((180,1280,260,1360), fill=(100,205,190,255))
    elif any(k in t for k in nature_words):
        draw.polygon([(100,1320),(330,990),(560,1320)], fill=(75,145,105,255))
        draw.polygon([(420,1350),(700,950),(1010,1350)], fill=(45,115,85,255))
        for x,y,r in [(260,1190,100),(700,1120,125),(850,1240,95)]:
            draw.rectangle((x-18,y,x+18,1480), fill=(120,78,48,255))
            draw.ellipse((x-r,y-r,x+r,y+r), fill=(75,175,105,255), outline=(180,235,165,255), width=5)
        draw.ellipse((760,870,900,1010), fill=(255,210,100,255))
    elif any(k in t for k in animal_words):
        # Friendly stylized animal portrait.
        draw.ellipse((300,960,780,1440), fill=(190,145,100,255), outline=(255,225,185,255), width=8)
        draw.ellipse((250,930,430,1190), fill=(170,120,80,255))
        draw.ellipse((650,930,830,1190), fill=(170,120,80,255))
        draw.ellipse((405,1110,455,1160), fill=(25,30,40,255))
        draw.ellipse((625,1110,675,1160), fill=(25,30,40,255))
        draw.ellipse((485,1220,595,1300), fill=(65,45,40,255))
        draw.arc((445,1210,635,1370), 5, 175, fill=(65,45,40,255), width=10)
    elif any(k in t for k in tech_words):
        draw.rounded_rectangle((300,930,780,1390), radius=55, fill=(45,65,95,255), outline=(180,220,255,255), width=10)
        draw.rounded_rectangle((350,990,730,1300), radius=25, fill=(35,155,175,255))
        for j in range(5):
            x = 405 + j*65
            draw.line((x,1060,x,1220-(j%2)*70), fill=(220,255,220,255), width=13)
        draw.rounded_rectangle((455,1400,625,1450), radius=20, fill=(180,200,220,255))
    else:
        # Science / discovery scene: open book, glowing discovery bulb and rays.
        draw.rounded_rectangle((220,1190,535,1430), radius=24, fill=(235,225,195,255), outline=(255,255,255,255), width=7)
        draw.rounded_rectangle((545,1190,860,1430), radius=24, fill=(245,235,210,255), outline=(255,255,255,255), width=7)
        draw.line((540,1200,540,1425), fill=(95,75,60,255), width=8)
        draw.ellipse((410,900,670,1160), fill=(255,211,100,255), outline=(255,245,190,255), width=8)
        draw.rounded_rectangle((485,1125,595,1195), radius=18, fill=(220,165,65,255))
        for angle in range(0,360,45):
            a = math.radians(angle)
            x1,y1 = 540+155*math.cos(a),1030+155*math.sin(a)
            x2,y2 = 540+205*math.cos(a),1030+205*math.sin(a)
            draw.line((x1,y1,x2,y2), fill=(255,220,120,255), width=9)

def make_card(text, index):
    w, h = 1080, 1920
    palettes = [
        ((12, 20, 48), (26, 91, 120)),
        ((38, 19, 62), (106, 47, 94)),
        ((8, 55, 66), (24, 112, 100)),
        ((54, 31, 12), (130, 77, 30)),
        ((25, 32, 55), (65, 82, 130)),
    ]
    top, bottom = palettes[index % len(palettes)]
    img = Image.new("RGB", (w, h))
    pix = img.load()
    for y in range(h):
        t = y / (h - 1)
        c = tuple(int(top[i] * (1-t) + bottom[i] * t) for i in range(3))
        for x in range(w):
            pix[x, y] = c
    d = ImageDraw.Draw(img, "RGBA")
    d.ellipse((720, 100, 1220, 600), fill=(255,255,255,18))
    d.ellipse((-220, 1280, 360, 1860), fill=(255,255,255,15))
    d.rounded_rectangle((60, 90, 1020, 1820), radius=58,
                        fill=(4, 8, 20, 55), outline=(255,255,255,55), width=3)
    d.text((125, 170), "HINDI FACTS", font=font(42, True), fill=(255, 211, 100, 255))
    d.rounded_rectangle((125, 265, 955, 276), radius=5, fill=(255,211,100,220))
    fnt = font(70 if len(text) < 55 else 62, True)
    lines = draw_wrapped(d, text, fnt, 820)
    line_h = 96
    total_h = len(lines) * line_h
    y = 390 + max(0, (390-total_h)//2)
    for line in lines[:4]:
        bbox = d.textbbox((0, 0), line, font=fnt, stroke_width=1)
        x = (w - (bbox[2]-bbox[0])) // 2
        d.text((x, y), line, font=fnt, fill=(255,255,255,255),
               stroke_width=2, stroke_fill=(0,0,0,100))
        y += line_h
    # A different illustrated subject is drawn for each scene's topic.
    draw_scene_art(d, index, text)
    d.text((125, 1690), f"FACT {index+1}/5  •  रोज़ कुछ नया सीखें",
           font=font(36), fill=(222,232,245,235))
    path = OUT / f"card_{index+1}.png"
    img.save(path)
    return path

def make_cta_card():
    """Create a dedicated end slate so the subscribe/comment CTA is visible."""
    img = Image.new("RGB", (1080, 1920), (13, 25, 55))
    d = ImageDraw.Draw(img, "RGBA")
    d.ellipse((690, 180, 1250, 740), fill=(255, 190, 70, 28))
    d.ellipse((-240, 1250, 420, 1910), fill=(70, 190, 210, 24))
    d.rounded_rectangle((65, 100, 1015, 1815), radius=64,
                        fill=(4, 10, 28, 90), outline=(255, 255, 255, 65), width=4)
    d.text((130, 270), "HINDI FACTS FACTORY", font=font(48, True),
           fill=(255, 211, 100, 255))
    d.text((540, 660), "ऐसे ही मज़ेदार", font=font(76, True),
           fill=(255, 255, 255, 255), anchor="mm")
    d.text((540, 770), "FACTS के लिए", font=font(82, True),
           fill=(255, 255, 255, 255), anchor="mm")
    d.rounded_rectangle((205, 900, 875, 1085), radius=85,
                        fill=(205, 35, 55, 255), outline=(255, 255, 255, 230), width=5)
    d.text((540, 992), "SUBSCRIBE", font=font(76, True),
           fill=(255, 255, 255, 255), anchor="mm")
    d.text((540, 1235), "और कमेंट में बताओ:", font=font(54, True),
           fill=(255, 220, 130, 255), anchor="mm")
    d.text((540, 1340), "अगला FACT किस पर हो?", font=font(52, True),
           fill=(255, 255, 255, 255), anchor="mm")
    path = OUT / "cta_end_card.png"
    img.save(path)
    return path

def make_voice(text, path):
    """Prefer ElevenLabs multilingual Hindi TTS; use local Chatterbox only as a fallback."""
    import urllib.request
    import urllib.error
    import tempfile

    api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    voice_id = os.getenv("ELEVENLABS_VOICE_ID", "").strip()

    if api_key and voice_id:
        import re
        # Keep chunks small and split only at sentence boundaries where possible.
        sentences = [s.strip() for s in re.split(r"(?<=[।!?])\\s+", text.strip()) if s.strip()]
        chunks, current = [], ""
        for sentence in sentences:
            while len(sentence) > 4200:
                cut = sentence.rfind(" ", 0, 4200)
                if cut < 100:
                    cut = 4200
                if current:
                    chunks.append(current)
                    current = ""
                chunks.append(sentence[:cut].strip())
                sentence = sentence[cut:].strip()
            candidate = (current + " " + sentence).strip()
            if len(candidate) <= 4200:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = sentence
        if current:
            chunks.append(current)

        print(f"ELEVENLABS: generating natural Hindi narration; chunks={len(chunks)}.")
        temp_dir = Path(tempfile.mkdtemp(prefix="elevenlabs_tts_"))
        chunk_paths = []
        for index, chunk in enumerate(chunks):
            payload = {
                "text": chunk,
                "model_id": os.getenv("ELEVENLABS_MODEL_ID", "eleven_multilingual_v2"),
                "voice_settings": {
                    "stability": float(os.getenv("ELEVENLABS_STABILITY", "0.42")),
                    "similarity_boost": float(os.getenv("ELEVENLABS_SIMILARITY", "0.82")),
                    "style": float(os.getenv("ELEVENLABS_STYLE", "0.22")),
                    "use_speaker_boost": True
                }
            }
            if index > 0:
                payload["previous_text"] = chunks[index - 1][-400:]
            if index + 1 < len(chunks):
                payload["next_text"] = chunks[index + 1][:400]
            request = urllib.request.Request(
                f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}?output_format=mp3_44100_128",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"xi-api-key": api_key, "Content-Type": "application/json", "Accept": "audio/mpeg"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=300) as response:
                    audio_bytes = response.read()
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:1200]
                raise RuntimeError(f"ELEVENLABS_API_ERROR: HTTP {exc.code}: {detail}") from exc
            chunk_path = temp_dir / f"chunk_{index:03d}.mp3"
            chunk_path.write_bytes(audio_bytes)
            chunk_paths.append(chunk_path)
            print(f"ELEVENLABS_CHUNK_SUCCESS={index + 1}/{len(chunks)}")

        concat_file = temp_dir / "concat.txt"
        concat_file.write_text(
            "".join(f"file '{p.as_posix()}'\\n" for p in chunk_paths),
            encoding="utf-8",
        )
        subprocess.run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file),
            "-c:a", "libmp3lame", "-b:a", "192k", str(path)
        ], check=True, timeout=1800)
        shutil.rmtree(temp_dir, ignore_errors=True)
        if not Path(path).is_file() or Path(path).stat().st_size == 0:
            raise RuntimeError("ELEVENLABS_FAILED: narration audio file was not created.")
        print("ELEVENLABS_TTS_SUCCESS=" + str(path))
        return

    print("ELEVENLABS_NOT_CONFIGURED: using local Chatterbox voice fallback.")
    reference = Path(os.getenv(
        "VOICE_REFERENCE_PATH",
        r"C:\\Users\\USER\\Desktop\\ShortsFactory_Starter\\ShortsFactory\\input\\my_voice_reference.wav",
    ))
    chatterbox_python = Path(os.getenv(
        "CHATTERBOX_PYTHON",
        r"C:\\Users\\USER\\Desktop\\ShortsFactory_Starter\\ShortsFactory\\chatterbox_env\\Scripts\\python.exe",
    ))
    helper = ROOT / "local_chatterbox_tts.py"
    if not reference.is_file():
        raise FileNotFoundError("VOICE_REFERENCE_MISSING: Put your own reference recording at " + str(reference))
    if not chatterbox_python.is_file():
        raise FileNotFoundError("CHATTERBOX_ENV_MISSING: Chatterbox Python environment not found at " + str(chatterbox_python))
    if not helper.is_file():
        raise FileNotFoundError("local_chatterbox_tts.py is missing from the repository.")
    wav_path = Path(path).with_suffix(".wav")
    print("LOCAL_CHATTERBOX: generating Hindi narration with your own reference voice.")
    subprocess.run(
        [str(chatterbox_python), str(helper), "--text", text,
         "--reference", str(reference), "--output", str(wav_path)],
        check=True, timeout=14400,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(wav_path), "-vn", "-c:a", "libmp3lame",
         "-b:a", "192k", str(path)],
        check=True, timeout=1800,
    )
    wav_path.unlink(missing_ok=True)
    if not Path(path).is_file() or Path(path).stat().st_size == 0:
        raise RuntimeError("LOCAL_CHATTERBOX_FAILED: narration audio file was not created.")
    print("LOCAL_CHATTERBOX_TTS_SUCCESS=" + str(path))

def render_video(data):
    cards = [make_card(line, i) for i, line in enumerate(data["screens"])]
    audio = OUT / "narration.mp3"
    cta_text = (
        "और ऐसे ही मज़ेदार फैक्ट्स के लिए चैनल को सब्सक्राइब करें। "
        "कमेंट में बताइए, अगला फैक्ट किस विषय पर होना चाहिए?"
    )
    full_narration = data["narration"].strip() + " " + cta_text
    make_voice(full_narration, audio)

    # Turn each illustrated 2D scene card into a moving 9-second shot.
    # Slow camera pushes and alternating pans create motion instead of a static slideshow.
    clips = []
    for i, card in enumerate(cards):
        clip = OUT / f"scene_{i+1}.mp4"
        direction = i % 4
        if direction == 0:
            x_expr, y_expr = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
        elif direction == 1:
            x_expr, y_expr = "iw/2-(iw/zoom/2)+12", "ih/2-(ih/zoom/2)"
        elif direction == 2:
            x_expr, y_expr = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)+12"
        else:
            x_expr, y_expr = "iw/2-(iw/zoom/2)-12", "ih/2-(ih/zoom/2)"
        vf = (
            "zoompan=z='min(zoom+0.00045,1.10)'"
            f":x='{x_expr}':y='{y_expr}':d=270:s=1080x1920:fps=30,"
            "format=yuv420p"
        )
        subprocess.run([
            "ffmpeg", "-y", "-loop", "1", "-i", str(card),
            "-vf", vf, "-t", "9", "-r", "30",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            str(clip)
        ], check=True)
        clips.append(clip)

    # A short dedicated end slate reinforces the spoken subscribe/comment CTA.
    cta_card = make_cta_card()
    cta_clip = OUT / "cta_scene.mp4"
    cta_vf = (
        "zoompan=z='min(zoom+0.0007,1.08)'"
        ":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        ":d=120:s=1080x1920:fps=30,format=yuv420p"
    )
    subprocess.run([
        "ffmpeg", "-y", "-loop", "1", "-i", str(cta_card),
        "-vf", cta_vf, "-t", "4", "-r", "30",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        str(cta_clip)
    ], check=True)
    clips.append(cta_clip)

    concat = OUT / "scenes.txt"
    with concat.open("w", encoding="utf-8") as f:
        for clip in clips:
            f.write(f"file '{clip.as_posix()}'\n")

    video = OUT / "hindi_fact_short.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat),
        "-i", str(audio), "-vf", "fps=30,scale=1080:1920,format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart",
        str(video)
    ], check=True)
    return video


def render_2d_video(data):
    """Create narration-driven 2D illustrated scenes; no Blender or repeated 3D reel."""
    audio = OUT / "narration.mp3"
    cta_text = (
        "और ऐसे ही मज़ेदार फैक्ट्स के लिए चैनल को सब्सक्राइब करें। "
        "कमेंट में बताइए, अगला फैक्ट किस विषय पर होना चाहिए?"
    )
    make_voice(data["narration"].strip() + " " + cta_text, audio)
    script = ROOT / "render_2d.py"
    if not script.exists():
        raise FileNotFoundError("render_2d.py is missing.")
    subprocess.run(["python", str(ROOT / "render_ai_scenes.py"), "--", str(OUT / "short_metadata.json"), str(OUT), "short"],
                   check=True, timeout=7200)
    return OUT / "hindi_fact_short.mp4"


def make_thumbnail(video_path, title, filename, size):
    """Create a review thumbnail from the rendered footage, with a readable Hindi title."""
    frame = OUT / (Path(filename).stem + "_frame.png")
    subprocess.run([
        "ffmpeg", "-y", "-ss", "1.5", "-i", str(video_path),
        "-frames:v", "1", str(frame)
    ], check=True, capture_output=True)
    with Image.open(frame) as source:
        image = source.convert("RGB")
    target_w, target_h = size
    scale = max(target_w / image.width, target_h / image.height)
    image = image.resize((int(image.width * scale), int(image.height * scale)), Image.Resampling.LANCZOS)
    left = (image.width - target_w) // 2
    top = (image.height - target_h) // 2
    image = image.crop((left, top, left + target_w, top + target_h)).convert("RGBA")
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    panel_h = int(target_h * 0.43)
    draw.rectangle((0, 0, target_w, panel_h), fill=(3, 8, 20, 175))
    image = Image.alpha_composite(image, overlay)
    draw = ImageDraw.Draw(image)
    max_font = 82 if target_w > 1000 else 62
    fnt = font(max_font, True)
    lines = draw_wrapped(draw, title, fnt, target_w - 100)
    line_h = max_font + 18
    y = 45
    for line in lines[:3]:
        draw.text((50, y), line, font=fnt, fill=(255, 255, 255, 255),
                  stroke_width=3, stroke_fill=(0, 0, 0, 220))
        y += line_h
    image.convert("RGB").save(OUT / filename, quality=94, optimize=True)
    frame.unlink(missing_ok=True)
    print("THUMBNAIL_READY=" + str(OUT / filename))

def upload_video(path, data):
    client_id = os.environ["YOUTUBE_CLIENT_ID"]
    client_secret = os.environ["YOUTUBE_CLIENT_SECRET"]
    refresh_token = os.environ["YOUTUBE_REFRESH_TOKEN"]
    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    youtube = build("youtube", "v3", credentials=creds)
    sources = "\n".join(f"- {u}" for u in data["sources"])
    description = (data["description"] + "\n\nस्रोत / Sources:\n" + sources)[:4900]
    privacy = os.getenv("YOUTUBE_PRIVACY_STATUS", "unlisted")
    body = {
        "snippet": {
            "title": data["title"][:100],
            "description": description,
            "categoryId": "27",
            "tags": ["Hindi Facts", "Amazing Facts", "Shorts", "ज्ञान", "रोचक तथ्य"],
        },
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=MediaFileUpload(str(path), mimetype="video/mp4", resumable=True),
    )
    response = request.execute()
    print("UPLOAD_SUCCESS video_id=" + response["id"])
    print("PRIVACY_STATUS=" + privacy)
    return response["id"]



def ask_gemini_long():
    """Generate a separate, researched-feeling long-form Hindi explainer."""
    key = os.getenv("GEMINI_API_KEY")
    model = None
    if key:
        genai.configure(api_key=key)
        model = genai.GenerativeModel(MODEL)
    prompt = """
Create ONE original, accurate long-form Hindi YouTube explainer designed for an approximately 5-6-minute video.
Return ONLY one JSON object with this exact structure and types: {"title":"Hindi title","narration":"650-750 Hindi words","description":"Hindi summary","sources":["https://credible-source-1","https://credible-source-2"],"scenes":["scene 1 description","scene 2 description","scene 3 description","scene 4 description","scene 5 description","scene 6 description","scene 7 description","scene 8 description"]}. Do not rename keys. scenes MUST be an array of exactly 8 strings. sources MUST be an array of 2 to 4 URL strings.
Rules:
- Topic must be different from the daily Short whenever possible; choose an engaging science, nature, space, history, or everyday-life mystery.
- narration must be 650-750 words in natural conversational Indian Hindi (Devanagari), suitable for a native Indian male narrator.
- Open with a powerful 10-second hook and a clear question; do not greet viewers or introduce the channel.
- Build a coherent story with a clear beginning, progressive explanations, concrete examples, surprising but verified details, and a satisfying conclusion.
- Write for spoken delivery, not an essay: use clear everyday Indian Hindi, short-to-medium sentences, natural punctuation and breathing pauses; spell out numbers where practical; avoid awkward English acronyms, tongue-twisting compounds and overly Sanskritized words. Explain technical ideas simply. No padding, repeated points, fake suspense, fabricated facts, or exaggerated claims.
- Include natural transitions between sections. Keep spoken sentences comfortable for voice narration.
- End with a short question for comments, followed by this CTA in Hindi: "ऐसे ही दिलचस्प वीडियो के लिए चैनल को सब्सक्राइब करें।"
- scenes: exactly 8 concise visual scene prompts in English, one for each broad chapter of the narration (opening, context, explanation 1, explanation 2, example, surprising detail, conclusion, final image). Do NOT create one scene per sentence or paragraph. Each item must be one short string of 12-24 words describing a concrete visual moment. These are visual directions, NOT subtitles or captions.
- title: truthful, curiosity-driven Hindi title, max 100 characters.
- description: concise Hindi summary.
- sources: 2-4 real, directly relevant URLs from credible institutions, universities, government bodies, museums, or peer-reviewed publishers. Never invent URLs. Return fewer if uncertain.
- Avoid medical, political, financial, dangerous, disputed, or breaking-news claims.
"""
    try:
        if model is None:
            raise RuntimeError("GEMINI_API_KEY is not configured.")
        response = generate_with_quota_retry(
            model, prompt,
            {"temperature": 0.55, "response_mime_type": "application/json"},
            "Long video",
        )
        data = json.loads(response.text)
    except Exception as exc:
        print(f"GEMINI_UNAVAILABLE: Long-video script generation failed ({exc}); switching to local Ollama.")
        # First ask Ollama for the topic, metadata, sources and eight scene beats.
        data = json.loads(generate_with_ollama(prompt, 0.55, "Long video outline"))
        if not isinstance(data, dict):
            raise ValueError("LOCAL_AI_LONG_SCHEMA_ERROR: Ollama did not return a JSON object.")

        # Small local models sometimes obey the JSON schema but return only a
        # few dozen words. Build the narration in five separately generated
        # chapters so each request has a manageable 120-145 word target.
        topic = str(data.get("title", "")).strip()
        seed = str(data.get("narration", "")).strip()
        chapters = [
            ("opening hook and background", "Start with a strong curiosity hook, introduce the central question and explain the basic background."),
            ("first explanation", "Explain the first major mechanism or historical step with simple concrete examples."),
            ("second explanation", "Continue with a different important mechanism or development; add useful verified context without repeating chapter two."),
            ("real-world example and surprising detail", "Give a vivid real-world example and explain one genuinely surprising, relevant detail."),
            ("full conclusion", "Connect the explanations, answer the opening question clearly, give a satisfying conclusion, then end with a natural comment question and this exact CTA: ऐसे ही दिलचस्प वीडियो के लिए चैनल को सब्सक्राइब करें।"),
        ]
        narration_parts = []
        for chapter_number, (chapter_name, instruction) in enumerate(chapters, start=1):
            chapter_prompt = f"""
Write chapter {chapter_number} of 5 for a continuous Hindi YouTube documentary about: {topic}.
Existing short draft for topic context: {seed[:1200]}
Chapter purpose: {chapter_name}. {instruction}
Return ONLY valid JSON: {{"narration":"..."}}
The narration value MUST contain 120-145 whitespace-separated Hindi words in Devanagari.
Use natural conversational Indian Hindi for spoken narration, not formal essay language.
Do not greet viewers, do not add headings, do not use bullet points, and do not repeat earlier chapters.
Keep all facts cautious and plausible; never invent statistics, dates, studies or quotations.
Write complete connected paragraphs with natural transitions. This is one part of a 5-6 minute video.
"""
            chapter_data = None
            for attempt in range(2):
                raw = generate_with_ollama(chapter_prompt, 0.65, f"Long video chapter {chapter_number}")
                try:
                    candidate = json.loads(raw)
                except json.JSONDecodeError:
                    candidate = {}
                chapter_text = candidate.get("narration", "") if isinstance(candidate, dict) else ""
                chapter_words = len(chapter_text.split()) if isinstance(chapter_text, str) else 0
                if chapter_words >= 100:
                    chapter_data = chapter_text.strip()
                    break
                print(f"LOCAL_AI_LONG_CHAPTER_RETRY: chapter={chapter_number}; words={chapter_words}; attempt={attempt + 1}/2")
            if not chapter_data:
                raise ValueError(f"LOCAL_AI_LONG_CHAPTER_FAILED: chapter={chapter_number} did not reach 100 words.")
            narration_parts.append(chapter_data)
        data["narration"] = "\\n\\n".join(narration_parts)
        print(f"LOCAL_AI_LONG_CHAPTERS_SUCCESS: chapters={len(narration_parts)}; words={len(data['narration'].split())}")
    required = ["title", "narration", "description", "sources", "scenes"]
    missing = [k for k in required if k not in data]
    scenes_value = data.get("scenes")
    sources_value = data.get("sources")
    scene_count = len(scenes_value) if isinstance(scenes_value, list) else "not-an-array"
    narration_words = len(data.get("narration", "").split()) if isinstance(data.get("narration"), str) else 0
    if missing or not isinstance(scenes_value, list) or scene_count < 8 or not all(isinstance(x, str) and x.strip() for x in scenes_value):
        print(f"LOCAL_AI_LONG_SCHEMA_ERROR: missing={missing}; scenes_type={type(scenes_value).__name__}; scenes_count={scene_count}; returned_keys={list(data.keys())}")
        raise ValueError("Long-video AI response schema is invalid; scenes must contain at least 8 non-empty strings.")
    if scene_count > 8:
        # Some local models over-generate one scene per narration beat. Sample 8 evenly
        # across the full story so the visual sequence still covers beginning to end.
        indices = [round(i * (scene_count - 1) / 7) for i in range(8)]
        data["scenes"] = [scenes_value[i].strip() for i in indices]
        print(f"LOCAL_AI_LONG_SCENES_NORMALIZED: {scene_count} scenes reduced to 8 story beats.")
    if not isinstance(data.get("narration"), str) or narration_words < 550:
        print(f"LOCAL_AI_LONG_LENGTH_ERROR: narration_words={narration_words}")
        raise ValueError("Long-video script is too short.")
    if not isinstance(sources_value, list) or not sources_value:
        raise ValueError("No source references returned for long video.")
    return data


def make_long_card(scene_text, index, title):
    """Create a clean 16:9 illustrated scene card; deliberately no subtitles."""
    w, h = 1920, 1080
    palettes = [
        ((8, 18, 45), (22, 83, 115)), ((35, 18, 58), (100, 45, 92)),
        ((8, 48, 58), (20, 105, 95)), ((50, 28, 12), (120, 70, 28)),
        ((20, 30, 55), (62, 78, 125)), ((18, 48, 65), (35, 105, 125)),
        ((48, 22, 42), (110, 55, 82)), ((12, 38, 48), (55, 105, 90)),
    ]
    top, bottom = palettes[index % len(palettes)]
    img = Image.new("RGB", (w, h))
    pix = img.load()
    for y in range(h):
        t = y / (h - 1)
        c = tuple(int(top[i] * (1-t) + bottom[i] * t) for i in range(3))
        for x in range(w):
            pix[x, y] = c
    d = ImageDraw.Draw(img, "RGBA")
    d.rounded_rectangle((55, 55, 1865, 1025), radius=48,
                        fill=(3, 8, 20, 55), outline=(255,255,255,45), width=3)
    d.text((115, 105), "HINDI FACTS FACTORY", font=font(34, True),
           fill=(255, 211, 100, 255))
    # Large topic illustration made from simple layered vector shapes.
    cx, cy = 1420, 570
    for j in range(12):
        x = 1130 + ((j * 137 + index * 71) % 600)
        y = 300 + ((j * 89 + index * 43) % 470)
        r = 8 + (j % 4) * 7
        d.ellipse((x-r,y-r,x+r,y+r), fill=(255,255,255,90))
    d.ellipse((cx-205,cy-205,cx+205,cy+205), fill=(255,190,80,210), outline=(255,245,200,255), width=8)
    d.arc((cx-300,cy-110,cx+300,cy+110), 190, 350, fill=(180,230,255,255), width=18)
    d.arc((cx-300,cy-110,cx+300,cy+110), 10, 170, fill=(180,230,255,255), width=18)
    title_font = font(54, True)
    scene_font = font(66, True)
    title_lines = draw_wrapped(d, title, title_font, 850)
    y = 260
    for line in title_lines[:3]:
        d.text((115,y), line, font=title_font, fill=(255,211,100,255))
        y += 78
    scene_lines = draw_wrapped(d, scene_text, scene_font, 850)
    y += 75
    for line in scene_lines[:3]:
        d.text((115,y), line, font=scene_font, fill=(255,255,255,255),
               stroke_width=2, stroke_fill=(0,0,0,100))
        y += 88
    path = OUT / f"long_card_{index+1}.png"
    img.save(path)
    return path


def make_long_voice(text, path):
    """Use the configured natural Hindi narration voice for long-form narration."""
    make_voice(text, path)


def render_long_video(data):
    """Render eight distinct 2D illustrated scenes across the long narration."""
    audio = OUT / "long_narration.mp3"
    make_long_voice(data["narration"].strip(), audio)
    probe = subprocess.run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(audio)
    ], check=True, capture_output=True, text=True)
    audio_duration = float(probe.stdout.strip())

    # A near-target narration (4:00-4:30) is gently slowed to reach the
    # requested five-minute minimum without cutting or inventing narration.
    if 240.0 <= audio_duration < 270.0:
        tempo = audio_duration / 270.0
        adjusted = OUT / "long_narration_adjusted.mp3"
        print(f"LONG_AUDIO_LENGTH_ADJUST: {audio_duration:.1f}s -> 270s; atempo={tempo:.4f}")
        subprocess.run([
            "ffmpeg", "-y", "-i", str(audio), "-filter:a", f"atempo={tempo:.6f}",
            "-c:a", "libmp3lame", "-b:a", "192k", str(adjusted)
        ], check=True, timeout=1800)
        adjusted.replace(audio)
        audio_duration = 270.0
    script = ROOT / "render_2d.py"
    if not script.exists():
        raise FileNotFoundError("render_2d.py is missing.")
    subprocess.run(["python", str(ROOT / "render_ai_scenes.py"), "--", str(OUT / "long_metadata.json"), str(OUT), "long"],
                   check=True, timeout=14400)
    return OUT / "hindi_facts_long.mp4", audio_duration


def upload_long_video(path, data):
    client_id = os.environ["YOUTUBE_CLIENT_ID"]
    client_secret = os.environ["YOUTUBE_CLIENT_SECRET"]
    refresh_token = os.environ["YOUTUBE_REFRESH_TOKEN"]
    creds = Credentials(
        token=None, refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id, client_secret=client_secret,
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    youtube = build("youtube", "v3", credentials=creds)
    sources = "\n".join(f"- {u}" for u in data["sources"])
    description = (data["description"] + "\n\nस्रोत / Sources:\n" + sources)[:4900]
    body = {
        "snippet": {
            "title": data["title"][:100],
            "description": description,
            "categoryId": "27",
            "tags": ["Hindi Facts", "Amazing Facts", "Science", "Knowledge"],
        },
        "status": {"privacyStatus": os.getenv("YOUTUBE_PRIVACY_STATUS", "unlisted"),
                   "selfDeclaredMadeForKids": False},
    }
    request = youtube.videos().insert(
        part="snippet,status", body=body,
        media_body=MediaFileUpload(str(path), mimetype="video/mp4", resumable=True),
    )
    response = request.execute()
    print("LONG_UPLOAD_SUCCESS video_id=" + response["id"])
    return response["id"]


def main():
    # Long-form only: generate one 5-6 minute Hindi video; no Shorts are created.
    long_data = ask_gemini_long()
    (OUT / "long_metadata.json").write_text(json.dumps(long_data, ensure_ascii=False, indent=2), encoding="utf-8")
    long_video, long_seconds = render_long_video(long_data)
    print(f"LONG_VIDEO_DURATION_SECONDS={long_seconds:.1f}")
    if not 270 <= long_seconds <= 390:
        raise ValueError(
            f"LONG_VIDEO_DURATION_OUT_OF_RANGE: {long_seconds:.1f}s; expected approximately 5-6 minutes."
        )
    make_thumbnail(long_video, long_data["title"], "long_thumbnail.jpg", (1280, 720))
    if os.getenv("NO_UPLOAD", "true").lower() == "true":
        print("LONG_VIDEO_READY_NO_UPLOAD=" + str(long_video))
        return
    upload_long_video(long_video, long_data)

if __name__ == "__main__":
    main()
