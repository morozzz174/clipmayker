"""3D-ролик по речи из видео/аудио. Положить рядом с app.py и scene3d.py.
python make3d.py ролик.mp4 [--ai groq|openrouter|cohere|sambanova|cloudflare|pollinations|zai|hf|oxion|ollama|auto] [--start 0 --end 60]
python make3d.py ролик.mp4 --script-only   # только ИИ-сценарий (.json + .txt), без Blender"""
import argparse, glob, hashlib, json, math, os, re, shutil, subprocess, tempfile, threading, time, urllib.request, wave, zipfile
from array import array
import app as core
import vision

LOCS = {"park": "парк лес природ дач отдых", "street": "улиц город дом машин дорог",
        "warehouse": "склад товар поставк груз",
        "workshop": "труб металл завод цех", "office": "офис договор отчет отчёт клиент работ",
        "beach": "пляж море океан песок прибой волна", "forest": "лес чаща тропа дерев",
        "lab": "лаборатор исследован колб реактор робот наук",
        "spaceport": "космодром ангар ракета шаттл космос"}
ACTS = ("walk", "talk", "wave", "stand", "sit", "run", "jump", "fall",
        "punch", "pickup", "throw", "scared", "lie")
CAMERAS = ("follow", "orbit", "dolly", "handheld", "static")
CAMERA_CYCLE = ("follow", "orbit", "dolly", "handheld")
FPS_DEFAULT = 24
# максимум сцен в ИИ-ролике по промту: при 60 с хватает на все 13 движений hero и смену локаций
TOPIC_MAX_SCENES = 14
STUNTS = {"fall": ("БУМ!", "sine=f=70:d=0.5,volume=4"),
          "punch": ("БАЦ!", "anoisesrc=d=0.2:c=brown,volume=3"),
          "jump": ("ОП!", "aevalsrc=0.5*sin(2*PI*(300*t+900*t*t)):d=0.4"),
          "scared": ("ОЙ!", "aevalsrc=0.4*sin(2*PI*(900*t-700*t*t)):d=0.4")}
EMOTIONS = ("neutral", "happy", "sad", "surprised", "angry", "scared", "determined")
AMBIENT = {
    "park": "птицы, ветер в листве", "street": "гул машин, шаги прохожих",
    "room": "тишина комнаты, тиканье часов", "warehouse": "гул склада, эхо",
    "workshop": "гудение станков, звон металла", "office": "шум офиса, клавиатура",
    "beach": "прибой, крики чаек, ветер", "forest": "шорох листвы, птицы, треск веток",
    "lab": "жужжание приборов, тихие сигналы", "spaceport": "гул турбин, дальние объявления",
}
SFX_ACTION = {
    "walk": "шаги", "run": "быстрый топот", "talk": "бормотание",
    "wave": "свист ветра", "stand": "скрип половиц", "sit": "скрип стула",
    "jump": "прыжок и приземление", "fall": "глухой удар", "punch": "удар",
    "pickup": "хлопок захвата", "throw": "свист броска", "scared": "резкий вдох",
    "lie": "шорох травы",
}
SFX_ITEM = {
    "телефон": "звонок телефона", "phone": "звонок телефона", "звон": "звонок",
    "двер": "хлопок двери", "door": "хлопок двери", "машин": "сигнал машины",
    "car": "сигнал машины", "стекл": "звон стекла", "glass": "звон стекла",
    "гром": "раскат грома", "thunder": "раскат грома", "дожд": "шум дождя",
    "rain": "шум дождя", "ветер": "порыв ветра", "wind": "порыв ветра",
    "стук": "стук в дверь", "knock": "стук в дверь", "всплеск": "всплеск воды",
    "splash": "всплеск воды", "грохот": "грохот", "crash": "грохот",
    "шаг": "шаги", "step": "шаги", "foot": "шаги", "крик": "крик",
    "смех": "смех", "сигнал": "сигнал",
}
MUSIC = {
    "park": "лёгкая, добрая", "street": "ритмичная, городская",
    "room": "спокойная, бытовая", "warehouse": "напряжённая, тревожная",
    "workshop": "деловая, энергичная", "office": "нейтральная, офисная",
    "beach": "воздушная, тёплая", "forest": "таинственная, приключенческая",
    "lab": "технологичная, пульсирующая", "spaceport": "эпичная, космическая",
}


def rules(text, i):
    low = text.lower()
    loc = next((k for k, v in LOCS.items() if any(w in low for w in v.split())), "room")
    a1 = "walk" if i % 3 == 0 else "talk"
    a2 = "wave" if i == 0 else "stand"
    return {"location": loc, "shot": "close" if i % 2 else "wide", "focus": 0,
            "camera": CAMERA_CYCLE[i % len(CAMERA_CYCLE)],
            "characters": [{"action": a1, "emotion": "happy" if i % 2 == 0 else "neutral"},
                           {"action": a2, "emotion": "neutral"}],
            "sfx": [SFX_ACTION.get(a1, "шаги"), SFX_ACTION.get(a2, "дыхание")],
            "ambient": AMBIENT.get(loc, "тихий фон"),
            "music": MUSIC.get(loc, "спокойная")}


def clean_sfx(value, fallback):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return list(fallback)
    out = []
    for x in value:
        s = " ".join(str(x).split()).strip(" .,;")
        if s and s.lower() not in [v.lower() for v in out]:
            out.append(s[:80])
    return out[:4] or list(fallback)


def valid(sc):
    try:
        return (isinstance(sc, dict) and sc.get("location") in list(LOCS) + ["room"]
                and 1 <= len(sc["characters"]) <= 2
                and all(c["action"] in ACTS for c in sc["characters"]))
    except (KeyError, TypeError):
        return False


def stunt_hero(sc):
    chars = sc.get("characters") or []
    return 1 if str(sc.get("focus")) == "1" and len(chars) > 1 else 0


def stunt_reactions(scenes):
    """Второй герой пугается, когда первый персонаж делает трюк."""
    for sc in scenes:
        chars = sc.get("characters") or []
        if len(chars) < 2:
            continue
        hero = stunt_hero(sc)
        if chars[hero].get("action") in STUNTS and chars[1 - hero].get("action") in ("stand", "talk"):
            chars[1 - hero]["action"] = "scared"
    return scenes


def normalize(sc, text, i, start, end):
    """Привести сцену ИИ/правил к полному формату сценария; сохранить речь."""
    base = rules(text, i)
    out = dict(base)
    if isinstance(sc, dict):
        if sc.get("location") in list(LOCS) + ["room"]:
            out["location"] = sc["location"]
        if sc.get("shot") in ("wide", "close"):
            out["shot"] = sc["shot"]
        if sc.get("focus") in (0, 1, "0", "1"):
            out["focus"] = int(sc["focus"])
        cam = str(sc.get("camera") or "").strip().lower()
        if cam in CAMERAS:
            out["camera"] = cam
        g = str(sc.get("gender") or "").strip().lower()
        if g in ("female", "male"):
            out["gender"] = g
        chars = []
        for j, c in enumerate((sc.get("characters") or [])[:2]):
            if not isinstance(c, dict) or c.get("action") not in ACTS:
                continue
            em = c.get("emotion")
            chars.append({"action": c["action"],
                          "emotion": em if em in EMOTIONS else base["characters"][min(j, 1)]["emotion"]})
        if chars:
            out["characters"] = chars
        default_sfx = [SFX_ACTION.get(c["action"], "фон") for c in out["characters"]]
        out["sfx"] = clean_sfx(sc.get("sfx"), default_sfx)
        amb = " ".join(str(sc.get("ambient") or "").split()).strip(" .,;")
        out["ambient"] = (amb[:120] if amb else AMBIENT.get(out["location"], "тихий фон"))
        mus = " ".join(str(sc.get("music") or "").split()).strip(" .,;")
        out["music"] = (mus[:120] if mus else MUSIC.get(out["location"], "спокойная"))
    low = text.lower()
    # если ИИ не указал звук, но в речи явно есть предмет/событие — добавим подсказку
    if not any(any(k in x.lower() for k in ("шаг", "удар", "двер", "телефон", "стекл", "гром", "дожд", "ветер", "звон", "стук"))
               for x in out["sfx"]):
        extra = [v for k, v in SFX_ITEM.items() if k in low]
        if extra:
            out["sfx"] = clean_sfx(out["sfx"] + extra[:1], out["sfx"])
    out["speech"] = text
    out["start"] = round(start, 2)
    out["end"] = round(end, 2)
    out["duration"] = round(end - start, 2)
    return out


def direct(texts, chat):
    """Один запрос на весь ролик: сцены, действие, эмоции, звук и музыка."""
    system = (
        'Ты режиссёр, сценарист и звукорежиссёр короткометражного 3D-мультфильма. '
        f'Для КАЖДОЙ из {len(texts)} пронумерованных фраз придумай одну сцену по смыслу — '
        'так, будто это связный мультфильм. Верни ТОЛЬКО JSON без пояснений:\n'
        '{"title":"название ролика","style":"краткое описание визуального стиля",'
        '"scenes":[{"location":"park|street|room|warehouse|workshop|office|beach|forest|lab|spaceport",'
        '"shot":"wide|close","focus":0,"camera":"follow|orbit|dolly|handheld|static",'
        '"characters":[{"action":"walk|talk|wave|stand|sit|run|jump|fall|punch|pickup|throw|scared|lie",'
        '"emotion":"neutral|happy|sad|surprised|angry|scared|determined"}],'
        '"sfx":["1-4 коротких звука действия/предмета по-русски, например: шаги, скрип двери, удар, звон стекла"],'
        '"ambient":"фоновый звук локации","music":"настроение музыки"}],'
        '"voice":"кто говорит: голос рассказчика или персонаж"}.\n'
        'Правила: сцен РОВНО столько же, сколько фраз; персонажей от 1 до 2; '
        'действие каждого персонажа должно соответствовать смыслу фразы; '
        'sfx и ambient должны быть слышимыми звуками, связанными с действием; '
        'камера: follow — плавно следует за говорящим героем, orbit — облёт, '
        'dolly — наезд, handheld — ручная с лёгким покачиванием, static — статичный план; '
        'локацию меняй только при смене темы; wide и close чередуй; '
        'не добавляй реплики, которых нет в исходной фразе.'
    )
    user = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts))
    d = core.parse_json(chat(system, user))
    if isinstance(d, list):
        d = {"scenes": d}
    if not isinstance(d, dict):
        return {}
    scenes = d.get("scenes")
    if isinstance(scenes, dict):
        scenes = [scenes]
    return {"title": str(d.get("title") or "").strip()[:120],
            "style": str(d.get("style") or "").strip()[:200],
            "voice": str(d.get("voice") or "").strip()[:120],
            "scenes": scenes if isinstance(scenes, list) else []}


def save_script(base, data):
    base = os.path.splitext(base)[0]
    if os.path.dirname(base):
        os.makedirs(os.path.dirname(base), exist_ok=True)
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    lines = [f"Название: {data.get('title') or '(без названия)'}",
             f"Стиль: {data.get('style') or '3D-мультфильм'}",
             f"Голос: {data.get('voice') or 'исходная речь'}",
             f"Источник: {data.get('source', '')}"]
    custom_music = data.get("music")
    if custom_music:
        if isinstance(custom_music, dict):
            try:
                pct = int(round(float(custom_music.get("volume", 0.3)) * 100))
            except (TypeError, ValueError):
                pct = 30
            lines.append(f"Своя музыка: {custom_music.get('file', '')} (громкость {pct}%)")
        else:
            lines.append(f"Своя музыка: {custom_music}")
    lines.append("")
    for n, sc in enumerate(data.get("scenes", []), 1):
        lines.append(f"Сцена {n} ({sc.get('start', 0):.1f}–{sc.get('end', 0):.1f} с, "
                     f"{sc.get('location')} / {sc.get('shot')} / камера {sc.get('camera') or 'follow'}):")
        lines.append(f"  Речь: {sc.get('speech', '')}")
        acts = []
        for j, c in enumerate(sc.get("characters") or [], 1):
            acts.append(f"Герой {j}: {c.get('action')} ({c.get('emotion')})")
        lines.append("  Действие: " + ("; ".join(acts) or "—"))
        lines.append("  Звуки: " + (", ".join(sc.get("sfx") or []) or "—"))
        lines.append(f"  Фон: {sc.get('ambient', '—')} · Музыка: {sc.get('music', '—')}")
        lines.append("")
    txt = base + ".txt"
    with open(txt, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return base + ".json", txt


def make_title(*candidates):
    """Короткий ЗАГЛАВНЫМИ заголовок для 3D-текста: ИИ → имя файла → первая фраза."""
    for c in candidates:
        t = " ".join(str(c or "").split()).strip(" .,!?:;—-")
        words = t.split()
        while words and len(" ".join(words)) > 32:
            words.pop()
        t = " ".join(words).upper()
        if len(t) >= 4:
            return t
    return ""


TOPIC_FALLBACK = [
    "Герой отправляется в путь навстречу приключению.",
    "На пути возникает неожиданное препятствие.",
    "Приходится проявить смелость и находчивость.",
    "На помощь приходят верные друзья.",
    "Всё меняется к лучшему в самый нужный момент.",
    "Герой понимает, что главное — не сдаваться.",
    "И тогда история приходит к счастливому финалу!",
]


def topic_direct(prompt, seconds, chat):
    """Сценарий самостоятельного 3D-ролика по промту/теме (без исходного видео)."""
    n = max(3, min(TOPIC_MAX_SCENES, round(seconds / 4)))
    system = (
        'Ты сценарист, режиссёр и звукорежиссёр короткометражного 3D-мультфильма. '
        f'По идее/промту пользователя придумай ЦЕЛЬНУЮ историю на ~{seconds} секунд '
        f'РОВНО из {n} сцен. Верни ТОЛЬКО JSON без пояснений:\n'
        '{"title":"название ролика","style":"краткое описание визуального стиля",'
        '"voice":"голос рассказчика или персонажа",'
        '"scenes":[{"duration":5,"speech":"реплика или закадровый текст сцены, 1-2 коротких предложения по-русски",'
        '"location":"park|street|room|warehouse|workshop|office|beach|forest|lab|spaceport",'
        '"shot":"wide|close","focus":0,"gender":"female|male",'
        '"camera":"follow|orbit|dolly|handheld|static",'
        ' (focus — кто произносит реплику: 0 женщина, 1 мужчина; чередуй в диалоге; '
        'gender — пол говорящего: female — девушка, male — мужчина) '
        '"characters":[{"action":"walk|talk|wave|stand|sit|run|jump|fall|punch|pickup|throw|scared|lie",'
        '"emotion":"neutral|happy|sad|surprised|angry|scared|determined"}],'
        '"sfx":["1-4 слышимых звука действия/предмета по-русски: шаги, скрип двери, звон стекла, удар"],'
        '"ambient":"фоновый звук локации","music":"настроение музыки"}]}.\n'
        f'Правила: сцен РОВНО {n}; сумма duration примерно {seconds} секунд (обычно 3-7 с на сцену); '
        'в КАЖДОЙ сцене обязательно есть непустой speech на русском, связанный с историей; '
        'история должна быть последовательной: начало, развитие, кульминация и финал; '
        'персонажей от 1 до 2; действия и эмоции должны совпадать со смыслом speech; '
        'действия персонажей разнообразь от сцены к сцене; '
        'gender — пол говорящего (female — девушка, male — мужчина); '
        'звуки sfx/ambient/music должны соответствовать происходящему; '
        'camera: follow — плавно следует за говорящим героем, orbit — облёт, '
        'dolly — наезд, handheld — ручная с лёгким покачиванием, static — статичный план; '
        'локацию меняй только при смене места действия; wide и close чередуй.'
    )
    user = f"Идея/промт пользователя:\n{prompt[:5000]}\n\nДлительность: ~{seconds} с. Сцен: {n}."
    d = core.parse_json(chat(system, user))
    if isinstance(d, list):
        d = {"scenes": d}
    if not isinstance(d, dict):
        return {}
    scenes = d.get("scenes")
    if isinstance(scenes, dict):
        scenes = [scenes]
    return {"title": str(d.get("title") or "").strip()[:120],
            "style": str(d.get("style") or "").strip()[:200],
            "voice": str(d.get("voice") or "").strip()[:120],
            "scenes": scenes if isinstance(scenes, list) else []}


def _topic_speeches(prompt, n):
    topic = " ".join(str(prompt).split())
    sentences = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", topic) if s.strip()]
    out = []
    for i in range(n):
        if sentences and len(sentences) >= n:
            a = int(i * len(sentences) / n)
            b = len(sentences) if i == n - 1 else int((i + 1) * len(sentences) / n)
            speech = " ".join(sentences[a:b]).strip()
        elif i < len(sentences):
            speech = sentences[i]
        else:
            speech = TOPIC_FALLBACK[(i - len(sentences)) % len(TOPIC_FALLBACK)]
        out.append(speech or TOPIC_FALLBACK[i % len(TOPIC_FALLBACK)])
    return out, topic


def topic_plan(prompt, seconds, chat=None, log=None, fps=FPS_DEFAULT):
    """План ролика по идее: ИИ-сценарий, а при сбое — связные сцены по правилам."""
    log = log or (lambda m: None)
    try:
        fps = max(8, min(60, int(fps or FPS_DEFAULT)))
    except (TypeError, ValueError):
        fps = FPS_DEFAULT
    prompt = " ".join(str(prompt or "").split())
    if not prompt:
        raise ValueError("Введите промт или тему ролика")
    import screenplay
    ready = screenplay.plan(prompt, normalize)
    if ready:
        ready["fps"] = fps
        return ready
    seconds = max(4.0, min(120.0, float(seconds or 20.0)))
    n = max(3, min(TOPIC_MAX_SCENES, round(seconds / 4)))
    raw = {}
    if chat:
        try:
            raw = topic_direct(prompt, seconds, chat)
        except Exception as e:
            log(f"ИИ не составил сценарий ({e}), использую правила.")
            raw = {}
    ai_scenes = raw.get("scenes") if isinstance(raw, dict) else []
    if not isinstance(ai_scenes, list):
        ai_scenes = []
    # сколько сцен дал ИИ, столько и берём: куски промта в речь не добавляются
    good = [r for r in ai_scenes if isinstance(r, dict) and any(
        str(r.get(k) or "").strip() for k in ("speech", "text", "narration", "voiceover", "line"))]
    if len(good) >= 2:
        ai_scenes = good[:TOPIC_MAX_SCENES]
        n = len(ai_scenes)
    fallback_speeches, topic = _topic_speeches(prompt, n)
    rows = []
    for i in range(n):
        r = ai_scenes[i] if i < len(ai_scenes) and isinstance(ai_scenes[i], dict) else {}
        speech = next((str(r.get(k)).strip() for k in ("speech", "text", "narration", "voiceover", "line")
                       if str(r.get(k) or "").strip()), "")
        if not speech:
            speech = fallback_speeches[i]
        dur = 0.0
        for k in ("duration", "seconds", "dur"):
            try:
                if float(r.get(k) or 0) > 0:
                    dur = float(r[k])
                    break
            except (TypeError, ValueError):
                pass
        if dur <= 0:
            dur = seconds / n
        rows.append([r, speech, max(2.0, min(12.0, dur))])
    total = sum(x[2] for x in rows) or 1.0
    factor = seconds / total
    for x in rows:
        x[2] = max(2.0, min(10.0, x[2] * factor))
    scenes = []
    t = 0.0
    for i, (r, speech, dur) in enumerate(rows):
        end = t + dur
        scenes.append(normalize(r, speech, i, t, end))
        t = end
    short = topic[:70].rstrip(" .!?…")
    return {"title": (str(raw.get("title") or "").strip()[:120] if isinstance(raw, dict) else "")
                     or (short[:1].upper() + short[1:] if short else "ИИ-ролик"),
            "style": (str(raw.get("style") or "").strip()[:200] if isinstance(raw, dict) else "")
                     or "3D-мультфильм, выразительные персонажи, мягкий свет",
            "voice": (str(raw.get("voice") or "").strip()[:120] if isinstance(raw, dict) else "")
                     or "голос рассказчика",
            "prompt": prompt, "source": "Промт: " + topic[:300],
            "start": 0.0, "end": round(t, 2), "fps": fps, "scenes": scenes}


SAMPLE_RATE = 44100
MUSIC_VOLUME_DEFAULT = 0.3
MUSIC_FILTER = ("Аудио (*.mp3 *.wav *.m4a *.aac *.ogg *.opus *.flac *.wma *.aiff *.aif *.mka);;"
                "Все файлы (*.*)")


def _music_volume(value):
    """Громкость своей музыки в долях 0..1 (по умолчанию 0.3)."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = MUSIC_VOLUME_DEFAULT
    return max(0.0, min(1.0, value))


def normalize_music(music):
    """Путь к своей музыке без кавычек; '' если музыка не выбрана."""
    text = str(music or "").strip().strip('"').strip("'")
    return os.path.abspath(os.path.expanduser(text)) if text else ""


def check_music(music, ffmpeg=None):
    """Проверить свою музыку до старта рендера: файл есть и читается ffmpeg.

    Возвращает абсолютный путь или '' (если музыка не задана). Ошибки — с
    понятным русским текстом, чтобы окно ИИ-ролика показало их сразу.
    """
    path = normalize_music(music)
    if not path:
        return ""
    if not os.path.exists(path):
        raise RuntimeError(f"Файл музыки не найден:\n{path}")
    if not os.path.isfile(path):
        raise RuntimeError(f"Это не файл музыки, а папка или устройство:\n{path}")
    try:
        if os.path.getsize(path) <= 0:
            raise RuntimeError(f"Файл музыки пуст:\n{path}")
    except OSError as e:
        raise RuntimeError(f"Не удалось прочитать файл музыки:\n{path}\n{e}") from None
    ffmpeg = ffmpeg or core.tool("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("Не найден ffmpeg — без него нельзя обработать свою музыку.")
    cmd = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-i", path,
           "-map", "0:a:0", "-t", "1", "-f", "null", "-"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=getattr(core, "NOWIN", 0),
                           stdin=subprocess.DEVNULL, timeout=60)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"ffmpeg не смог проверить файл музыки за 60 с:\n{path}") from None
    except OSError as e:
        raise RuntimeError(f"Не удалось запустить ffmpeg для проверки музыки: {e}") from None
    if p.returncode:
        detail = (p.stderr or p.stdout or "").strip().splitlines()
        tail = detail[-1][:240] if detail else f"код {p.returncode}"
        raise RuntimeError(
            f"Не удалось прочитать файл музыки «{os.path.basename(path)}»: "
            "это не аудио или формат не поддерживается.\n"
            f"Подробности ffmpeg: {tail}\n"
            "Подойдут MP3, WAV, M4A, AAC, OGG, OPUS, FLAC, WMA и другие форматы, "
            "которые понимает ffmpeg.")
    return path


def _decode_pcm(ffmpeg, mp3, stop_event=None):
    core.check_stop_event(stop_event)
    p = subprocess.run([ffmpeg, "-v", "error", "-i", mp3, "-f", "s16le", "-ac", "1",
                        "-ar", str(SAMPLE_RATE), "-"], capture_output=True, check=True)
    return p.stdout


def _srt_sec(s):
    h, m, rest = s.strip().replace(".", ",").split(":")
    sec, ms = rest.split(",")
    return int(h) * 3600 + int(m) * 60 + int(sec) + int(ms) / 1000.0


def _read_srt(path):
    try:
        raw = open(path, encoding="utf-8-sig", errors="replace").read().replace("\r\n", "\n")
    except OSError:
        return []
    out = []
    for block in re.split(r"\n\s*\n", raw):
        lines = [ln for ln in block.split("\n") if ln.strip()]
        for k, ln in enumerate(lines):
            if "-->" in ln:
                a, b = ln.split("-->", 1)
                text = " ".join(lines[k + 1:]).strip()
                if text:
                    try:
                        out.append((_srt_sec(a), _srt_sec(b), text))
                    except (ValueError, IndexError):
                        pass
                break
    return out


def _tone(buf, start, dur, freq, amp, decay=8.0, mod=None):
    n = len(buf)
    i0 = max(0, int(start * SAMPLE_RATE))
    i1 = min(n, i0 + int(dur * SAMPLE_RATE))
    for i in range(i0, i1):
        t = (i - i0) / SAMPLE_RATE
        env = min(1.0, t / 0.012) * (math.exp(-decay * t) if decay > 0 else
                                     min(1.0, (dur - t) / 0.08))
        if mod:
            env *= 0.55 + 0.45 * math.sin(2 * math.pi * mod * t)
        buf[i] += math.sin(2 * math.pi * freq * t) * amp * env


def _noise_burst(buf, start, dur, amp, decay=6.0, lp=0.25):
    n = len(buf)
    i0 = max(0, int(start * SAMPLE_RATE))
    i1 = min(n, i0 + int(dur * SAMPLE_RATE))
    x = 13579 + i0
    y = 0.0
    for i in range(i0, i1):
        t = (i - i0) / SAMPLE_RATE
        x = (x * 1103515245 + 12345) & 0x7fffffff
        y += lp * ((x / 1073741823.5 - 1.0) - y)
        env = min(1.0, t / 0.012) * (math.exp(-decay * t) if decay > 0 else
                                     min(1.0, (dur - t) / 0.08))
        buf[i] += y * amp * env


def _add_sfx(buf, text, start, seed):
    s = str(text or "").lower()
    if any(k in s for k in ("стекл", "glass", "бокал", "бутыл")):
        for j, f in enumerate((1750, 2350, 3150)):
            _tone(buf, start + j * .03, .45, f + seed * 37, .085, decay=10)
    elif any(k in s for k in ("телефон", "звонок", "звон", "phone", "ring")):
        for off in (0.0, 0.34):
            _tone(buf, start + off, .24, 880 + seed * 11, .14, decay=3, mod=18)
            _tone(buf, start + off, .24, 1320 + seed * 11, .055, decay=3, mod=18)
    elif any(k in s for k in ("гром", "thunder")):
        _noise_burst(buf, start, .95, .5, decay=1.4, lp=.03)
        _tone(buf, start, .7, 52, .22, decay=2.0)
    elif any(k in s for k in ("дожд", "rain")):
        _noise_burst(buf, start, .9, .22, decay=0, lp=.08)
    elif any(k in s for k in ("ветер", "свист", "wind", "whistle")):
        _noise_burst(buf, start, .75, .28, decay=0, lp=.045)
        _tone(buf, start + .12, .42, 520 + seed * 40, .045, decay=3, mod=7)
    elif any(k in s for k in ("двер", "стук", "knock", "door")):
        for off in (0.0, 0.16 if any(k in s for k in ("стук", "knock")) else .9):
            if off < .8:
                _tone(buf, start + off, .25, 82, .36, decay=13)
                _noise_burst(buf, start + off, .08, .3, decay=20, lp=.4)
    elif any(k in s for k in ("машин", "сигнал", "гудок", "car", "horn")):
        _tone(buf, start, .36, 392, .11, decay=1, mod=1)
        _tone(buf, start, .36, 494, .09, decay=1, mod=1)
    elif any(k in s for k in ("шаг", "топот", "step", "foot")):
        for j in range(4):
            off = j * .17
            _tone(buf, start + off, .12, 92 + seed * 3, .25, decay=22)
            _noise_burst(buf, start + off, .05, .11, decay=32, lp=.5)
    elif any(k in s for k in ("удар", "грохот", "упал", "punch", "hit", "crash")):
        _tone(buf, start, .32, 68, .46, decay=11)
        _noise_burst(buf, start, .18, .4, decay=13, lp=.3)
    elif any(k in s for k in ("вдох", "испуг", "scared", "sigh")):
        _noise_burst(buf, start, .48, .23, decay=0, lp=.14)
    elif any(k in s for k in ("крик", "смех", "laugh", "shout")):
        for j in range(3):
            _tone(buf, start + j * .12, .14, 900 + j * 180 + seed * 20, .09, decay=4, mod=14)
    else:
        _tone(buf, start, .32, 620 + seed * 25, .11, decay=6)
        _tone(buf, start, .32, 930 + seed * 25, .045, decay=6)


def _mix_scene(sc, speech, index, with_music=True):
    """Дорожка одной сцены: фоновый шум + (свой пэд) + речь + эффекты.

    with_music=False отключает встроенный синтезированный пэд — так делается,
    когда пользователь выбрал свою музыку (она подмешивается позже).
    """
    dur = float(sc.get("duration") or 4.0)
    n = max(1, int(round(dur * SAMPLE_RATE)))
    buf = [0.0] * n
    amb = str(sc.get("ambient") or "").lower()
    mus = str(sc.get("music") or "").lower()
    amb_amp = .26 if any(k in amb for k in ("дожд", "rain")) else (.07 if "тишин" in amb else .16)
    x = 2463534242 + index * 7919
    y = 0.0
    for i in range(n):
        t = i / SAMPLE_RATE
        x = (x * 1103515245 + 12345) & 0x7fffffff
        y += .022 * ((x / 1073741823.5 - 1.0) - y)
        buf[i] += y * amb_amp * (.7 + .3 * math.sin(2 * math.pi * .11 * t + index))
    if any(k in amb for k in ("птиц", "bird")):
        for k in range(max(1, int(dur * .8))):
            _tone(buf, .4 + k * 1.25, .13, 1900 + 350 * (k % 3), .015, decay=12, mod=32)
    if with_music:
        minor = any(k in mus for k in ("тревог", "напряж", "страх", "печал", "груст", "тёмн", "темн", "драм", "тайн"))
        root = 130.8 if any(k in mus for k in ("спокой", "тих", "нежн")) else 174.6
        freqs = [root, root * (1.2 if minor else 1.26), root * 1.498]
        for i in range(n):
            t = i / SAMPLE_RATE
            pad = (math.sin(2 * math.pi * freqs[0] * t) +
                   math.sin(2 * math.pi * freqs[1] * t) * .75 +
                   math.sin(2 * math.pi * freqs[2] * t) * .55)
            env = .55 + .45 * math.sin(2 * math.pi * .09 * t + .3 * index)
            buf[i] += pad * .018 * env
    if speech:
        off = int(.3 * SAMPLE_RATE)
        m = min(len(speech), n - off)
        for j in range(max(0, m)):
            buf[off + j] += (speech[j] / 32768.0) * .95
    items = sc.get("sfx") or []
    if isinstance(items, str):
        items = [items]
    for j, item in enumerate(items[:3]):
        start = .35 + j * .95
        if start > dur - .25:
            break
        _add_sfx(buf, item, start, index + j)
    raw = array("h", (int(max(-1.0, min(1.0, v)) * 32767) for v in buf))
    return raw


def _sapi_voice(voice):
    v = str(voice or "").lower()
    if any(k in v for k in ("dmitry", "pavel", "голос павел")):
        return "Microsoft Pavel"
    if any(k in v for k in ("svetlana", "irina", "светлана")):
        return "Microsoft Irina"
    if any(k in v for k in ("guy", "david", "mark")):
        return "Microsoft David"
    if "en-" in v or "jenny" in v or "zira" in v:
        return "Microsoft Zira"
    return "Microsoft Irina"


def _sapi_tts(text, voice, wav_path, wd, log=None, stop_event=None):
    """Офлайн-озвучка голосами Windows (System.Speech), если edge-tts недоступен."""
    # сначала нейроголос, голос Windows только без интернета
    try:
        mp3 = wav_path + ".mp3"
        core.tts(text, voice, mp3, wav_path + ".srt", log=log, stop_event=stop_event)
        _run_tool([core.tool("ffmpeg"), "-y", "-i", mp3, wav_path], cwd=wd,
                  label="ffmpeg", stop_event=stop_event)
        return wav_path
    except core.StopRequested:
        raise
    except Exception as e:
        (log or print)(f"Нейроголос недоступен: {e}")
    log = log or (lambda m: None)
    tag = "sapi_" + str(abs(hash(text)) % 100000000)
    text_path = os.path.join(wd, tag + ".txt")
    ps_path = os.path.join(wd, tag + ".ps1")
    with open(text_path, "w", encoding="utf-8-sig") as f:
        f.write(text)
    script = (
        "param([string]$TextFile,[string]$Out,[string]$Voice)\n"
        "Add-Type -AssemblyName System.Speech\n"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer\n"
        "try {\n"
        "  $names = @($s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name })\n"
        "  if ($names -contains $Voice) { $s.SelectVoice($Voice) }\n"
        "  elseif ($names -contains 'Microsoft Irina') { $s.SelectVoice('Microsoft Irina') }\n"
        "  elseif ($names.Count -gt 0) { $s.SelectVoice($names[0]) }\n"
        "  $s.Rate = 0\n"
        "  $s.Volume = 100\n"
        "  $body = Get-Content -LiteralPath $TextFile -Raw -Encoding UTF8\n"
        "  $s.SetOutputToWaveFile($Out)\n"
        "  $s.Speak($body)\n"
        "} finally { $s.Dispose() }\n"
    )
    with open(ps_path, "w", encoding="utf-8-sig") as f:
        f.write(script)
    if os.path.exists(wav_path):
        os.remove(wav_path)
    log(f"Озвучка Windows ({_sapi_voice(voice)}): {text[:60]}")
    _run_tool(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps_path,
               "-TextFile", text_path, "-Out", wav_path, "-Voice", _sapi_voice(voice)],
              cwd=wd, label="Озвучка Windows", stop_event=stop_event)
    if not os.path.exists(wav_path) or os.path.getsize(wav_path) < 1000:
        raise RuntimeError("Windows не создал файл озвучки")
    return wav_path


# эмоция -> (темп, высота) для нейроголоса
STYLE = {"happy": ("+10%", "+15Hz"), "sad": ("-12%", "-10Hz"), "surprised": ("+8%", "+25Hz"),
         "angry": ("+12%", "-5Hz"), "scared": ("+18%", "+20Hz"), "determined": ("+0%", "-8Hz")}
HERO_VOICES = ("ru-RU-SvetlanaNeural", "ru-RU-DmitryNeural")  # герой 0 и герой 1


def build_topic_audio(data, voice, wd, ffmpeg, log=None, stop_event=None,
                      music=None, music_volume=MUSIC_VOLUME_DEFAULT):
    """Озвучка реплик + фоновые шумы/музыка/эффекты → WAV и общий SRT.

    Если задана своя музыка (music), встроенный синтезированный пэд не
    добавляется: трек зацикливается до общей длительности ролика, плавно
    входит и затихает в конце и подмешивается к речи, шумам и эффектам с
    громкостью music_volume (0..1).
    """
    log = log or (lambda m: None)
    scenes = data.get("scenes") or []
    if not scenes:
        raise RuntimeError("В сценарии нет сцен")
    music = check_music(music, ffmpeg)
    music_volume = _music_volume(music_volume)
    speeches, tts_srts = [], []
    dialog = any(len(sc.get("characters") or []) > 1 for sc in scenes)
    for i, sc in enumerate(scenes):
        core.check_stop_event(stop_event)
        speech = str(sc.get("speech") or "").strip()
        # два голоса: по полу героя, если в ролике есть и мужские, и женские реплики
        if {s.get("gender") for s in scenes} >= {"female", "male"} and sc.get("gender"):
            voice = "ru-RU-SvetlanaNeural" if sc["gender"] == "female" else "ru-RU-DmitryNeural"
        if not speech:
            raise RuntimeError(f"В сцене {i + 1} нет текста для озвучки")
        log(f"Озвучка сцены {i + 1}/{len(scenes)}: {speech[:70]}")
        # голос по говорящему герою, подача по его эмоции
        hero = stunt_hero(sc)
        chars = sc.get("characters") or [{}]
        who = HERO_VOICES[hero] if dialog else voice
        rate, pitch = STYLE.get(chars[min(hero, len(chars) - 1)].get("emotion"), ("+0%", "+0Hz"))
        srt = None
        mp3, srt_path = os.path.join(wd, f"v{i}.mp3"), os.path.join(wd, f"v{i}.srt")
        try:
            core.tts(speech, who, mp3, srt_path, log=log, stop_event=stop_event,
                     rate=rate, pitch=pitch)
            raw = _decode_pcm(ffmpeg, mp3, stop_event)
            srt = srt_path
        except core.StopRequested:
            raise
        except Exception as online_err:
            log(f"Нейроголос недоступен ({online_err}), беру голос Windows…")
            try:
                wav = _sapi_tts(speech, who, os.path.join(wd, f"v{i}.wav"), wd,
                                log=log, stop_event=stop_event)
                raw = _decode_pcm(ffmpeg, wav, stop_event)
            except core.StopRequested:
                raise
            except Exception as e:
                raise RuntimeError(f"Не удалось озвучить сцену {i + 1}: {e}") from e
        arr = array("h")
        arr.frombytes(raw[:len(raw) // 2 * 2])
        if not arr:
            raise RuntimeError(f"Пустая озвучка сцены {i + 1}")
        sc["duration"] = round(max(float(sc.get("duration") or 4.0),
                                   len(arr) / SAMPLE_RATE + .7), 2)
        speeches.append(arr)
        tts_srts.append(srt)
    audio, cap = os.path.join(wd, "movie_audio.wav"), os.path.join(wd, "cap.srt")
    cues, t = [], 0.0
    with wave.open(audio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        for i, (sc, speech) in enumerate(zip(scenes, speeches)):
            d = float(sc["duration"])
            sc["start"], sc["end"] = round(t, 2), round(t + d, 2)
            t += d
            wf.writeframes(_mix_scene(sc, speech, i, with_music=not music).tobytes())
            offset = sc["start"] + .3
            parsed = _read_srt(tts_srts[i]) if tts_srts[i] else []
            if parsed:
                for a, b, txt in parsed:
                    if a < d - .1:
                        cues.append((offset + a, offset + min(b, d - .15), txt))
            else:
                cues.append((offset, offset + len(speech) / SAMPLE_RATE, sc["speech"]))
    core.write_srt(cap, cues)
    if music:
        ffmpeg = ffmpeg or core.tool("ffmpeg")
        log(f"Своя музыка: «{os.path.basename(music)}» — зацикливаю до {t:.1f} с, "
            f"громкость {int(round(music_volume * 100))}%…")
        mixed = os.path.join(wd, "movie_audio_music.wav")
        audio = _mix_topic_music(audio, music, t, music_volume, mixed, ffmpeg,
                                 stop_event=stop_event)
    return audio, cap


def _run_tool(cmd, cwd=None, label="", stop_event=None, env=None, on_line=None):
    core.check_stop_event(stop_event)
    if stop_event is None and on_line is None:
        p = subprocess.run(cmd, cwd=cwd, env=env)
        if p.returncode:
            raise RuntimeError(f"{label}: код {p.returncode}")
        return
    # вывод читается построчно в отдельном потоке: on_line получает строки сразу
    # (по ним виден прогресс Blender), а хвост вывода сохраняется для текста ошибки
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as out:
        p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             env=env, text=True, encoding="utf-8", errors="replace",
                             creationflags=getattr(core, "NOWIN", 0))

        def pump():
            try:
                for raw in iter(p.stdout.readline, ""):
                    out.write(raw)
                    out.flush()
                    if on_line:
                        try:
                            on_line(raw.rstrip("\r\n"))
                        except Exception:
                            pass
            except Exception:
                pass
            finally:
                try:
                    p.stdout.close()
                except Exception:
                    pass

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        try:
            while p.poll() is None:
                if stop_event is not None and stop_event.is_set():
                    p.terminate()
                    try:
                        p.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait(timeout=3)
                    raise core.StopRequested(f"{label} остановлен")
                time.sleep(.1)
        finally:
            reader.join(timeout=5)
        if p.returncode:
            out.seek(0)
            tail = "\n".join(out.read().splitlines()[-12:])
            raise RuntimeError(f"{label}: код {p.returncode}\n{tail}")


def _mix_topic_music(base_wav, music, total_dur, volume, out_wav, ffmpeg, stop_event=None):
    """Подмешать свою музыку к готовой дорожке ролика (WAV → WAV, mono 44.1 кГц).

    Музыка зацикливается (-stream_loop -1) и обрезается по длительности ролика,
    получает громкость volume, плавное появление и затухание в конце; микс идёт
    без нормализации (normalize=0), чтобы не менять громкость речи, а лимитер
    только страхует от перегруза.
    """
    total_dur = max(0.05, float(total_dur))
    fade_in = min(0.8, total_dur * 0.1)
    fade_out = min(1.5, total_dur * 0.15)
    if fade_in + fade_out > total_dur:
        k = total_dur / (fade_in + fade_out)
        fade_in, fade_out = fade_in * k, fade_out * k
    fade_out_start = max(0.0, total_dur - fade_out)
    fc = (
        f"[0:a]aresample={SAMPLE_RATE},aformat=channel_layouts=mono[base];"
        f"[1:a]atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,"
        f"volume={volume:.4f},"
        f"afade=t=in:st=0:d={fade_in:.3f},"
        f"afade=t=out:st={fade_out_start:.3f}:d={fade_out:.3f},"
        f"aresample={SAMPLE_RATE},aformat=channel_layouts=mono[bgm];"
        f"[base][bgm]amix=inputs=2:duration=first:normalize=0:dropout_transition=0,"
        f"alimiter=limit=0.95:level=false:latency=true[out]"
    )
    cmd = [ffmpeg, "-y", "-hide_banner", "-v", "error", "-nostdin",
           "-i", base_wav, "-stream_loop", "-1", "-i", music,
           "-filter_complex", fc, "-map", "[out]", "-t", f"{total_dur:.3f}",
           "-ar", str(SAMPLE_RATE), "-ac", "1", "-c:a", "pcm_s16le", out_wav]
    try:
        _run_tool(cmd, cwd=os.path.dirname(out_wav) or ".", label="Музыка",
                  stop_event=stop_event)
    except core.StopRequested:
        raise
    except Exception as e:
        raise RuntimeError(f"Не удалось смешать свою музыку с озвучкой: {e}") from e
    return out_wav


def blender_with_fallback(cmd, cwd, log=None, stop_event=None, on_line=None):
    """Запуск Blender со ступенчатым откатом для слабой видеокарты:
    eevee → без теней → Cycles (CPU) → Workbench."""
    log = log or (lambda m: None)
    forced = os.environ.get("CLIPMAKER_BLENDER_ENGINE", "").strip().lower()
    steps = [(forced, "")] if forced else [
        ("eevee", ""), ("eevee", "safe"), ("cycles", "safe"), ("workbench", "safe")]

    def name_of(eng, mode):
        return {"": eng, "safe": "без теней" if eng == "eevee" else eng}.get(mode, eng)

    for idx, (eng, mode) in enumerate(steps):
        tag = name_of(eng, mode)
        env = os.environ.copy()
        env["CLIPMAKER_BLENDER_ENGINE"] = eng
        if mode:
            env["CLIPMAKER_3D_SAFE"] = "1"
        try:
            _run_tool(cmd, cwd=cwd, label="Blender", stop_event=stop_event, env=env,
                      on_line=on_line)
            if idx:
                log(f"Blender отрендерил сцены в режиме «{tag}» (аварийный движок).")
            break
        except core.StopRequested:
            raise
        except RuntimeError as e:
            if idx == len(steps) - 1:
                raise RuntimeError(f"{e}\nРежим «{tag}» не смог выполнить рендер на этом ПК.") from None
            nxt = name_of(*steps[idx + 1])
            log(f"Blender: режим «{tag}» не подошёл "
                f"({str(e).splitlines()[0][:150]}) — пробую «{nxt}»…")


def _fmt_eta(sec):
    """Оставшееся время по-человечески: «45 с», «2 мин 05 с», «1 ч 12 мин»."""
    sec = int(round(max(0.0, float(sec))))
    if sec < 60:
        return f"{sec} с"
    if sec < 3600:
        return f"{sec // 60} мин {sec % 60:02d} с"
    return f"{sec // 3600} ч {(sec % 3600) // 60:02d} мин"


def render_topic(scenes, fps, wd, audio, cap, output, blender, ffmpeg,
                 log=None, progress=None, stop_event=None, title=""):
    log = log or (lambda m: None)
    progress = progress or (lambda p: None)
    try:
        fps = max(8, min(60, int(fps or FPS_DEFAULT)))
    except (TypeError, ValueError):
        fps = FPS_DEFAULT
    os.makedirs(os.path.dirname(output) or ".", exist_ok=True)
    job = os.path.join(wd, "scenario.json")
    with open(job, "w", encoding="utf-8") as f:
        json.dump({"fps": fps, "title": title, "scenes": scenes}, f, ensure_ascii=False)
    here = os.path.dirname(os.path.abspath(__file__))
    cmd = [blender, "-b", "--factory-startup", "--python-exit-code", "1",
           "-P", os.path.join(here, "scene3d.py"), "--", job, wd]
    n = len(scenes)
    frames_of = [max(1, round(float(sc["duration"]) * fps)) for sc in scenes]
    starts = [0]
    for k in frames_of:
        starts.append(starts[-1] + k)
    total_frames = max(1, starts[-1])
    # Blender занимает 28..78 % общего прогресса, сборка ffmpeg — 78..92 %,
    # финальная склейка — 94..100 %. scene3d.py печатает SCENE_START / SCENE_BEGIN /
    # FRAME_DONE / SCENE_DONE, по ним считаем проценты, сцену, кадр и ETA.
    st = {"t0": time.monotonic(), "last_log": 0.0, "done": 0, "total": max(1, n), "loc": ""}

    def pct_at(done):
        return 28 + int(50 * min(max(0, done), total_frames) / total_frames)

    def eta_text(now, done):
        el = now - st["t0"]
        if done < 2 or el < 2.0 or done >= total_frames:
            return ""                        # по одному кадру оценка ещё слишком грубая
        rate = done / el                     # кадров в секунду с учётом подготовки сцен
        return _fmt_eta((total_frames - done) / rate) if rate > 0 else ""

    def on_blender(line):
        parts = (line or "").strip().split()
        if not parts:
            return
        tag, now = parts[0], time.monotonic()
        try:
            if tag == "SCENE_START" and len(parts) >= 3:
                sn, tot = int(parts[1]), int(parts[2])
                if sn <= 1:                  # начался рендер (или заново после отката движка)
                    st["t0"], st["last_log"] = now, 0.0
                st["scene"], st["total"], st["loc"] = sn, max(1, tot), ""
                st["done"] = starts[sn - 1] if 1 <= sn <= n else 0
                pct = pct_at(st["done"])
                progress(pct)
                log(f"Рендер 3D-сцен: сцена {sn}/{st['total']} — подготовка сцены… ({pct}%)")
                st["last_log"] = now
            elif tag == "SCENE_BEGIN" and len(parts) >= 6:
                sn, tot, frames = int(parts[1]), int(parts[2]), int(parts[3])
                st["scene"], st["total"], st["loc"] = sn, max(1, tot), parts[4]
                st["done"] = starts[sn - 1] if 1 <= sn <= n else 0
                pct = pct_at(st["done"])
                progress(pct)
                eta = eta_text(now, st["done"])
                log(f"Рендер 3D-сцен: сцена {sn}/{st['total']} ({parts[4]}), кадров {frames} — "
                    f"{pct}%" + (f", осталось ~{eta}" if eta else ""))
                st["last_log"] = now
            elif tag == "FRAME_DONE" and len(parts) >= 5:
                sn, tot, fr, frames = int(parts[1]), int(parts[2]), int(parts[3]), int(parts[4])
                st["scene"], st["total"] = sn, max(1, tot)
                st["done"] = (starts[sn - 1] if 1 <= sn <= n else 0) + fr
                pct = pct_at(st["done"])
                progress(pct)
                if fr < frames and now - st["last_log"] >= 1.0:   # последний кадр отметит SCENE_DONE
                    st["last_log"] = now
                    eta = eta_text(now, st["done"])
                    loc = f" ({st['loc']})" if st["loc"] else ""
                    log(f"Рендер 3D-сцен: сцена {sn}/{st['total']}{loc}, кадр {fr}/{frames} — "
                        f"{pct}%" + (f", осталось ~{eta}" if eta else ""))
            elif tag == "SCENE_DONE" and len(parts) >= 3:
                sn, tot = int(parts[1]), int(parts[2])
                st["scene"], st["total"] = sn, max(1, tot)
                st["done"] = starts[sn] if 1 <= sn <= n else total_frames
                pct = pct_at(st["done"])
                progress(pct)
                eta = eta_text(now, st["done"])
                loc = f" ({st['loc']})" if st["loc"] else ""
                log(f"Рендер 3D-сцен: сцена {sn}/{st['total']}{loc} готова — {pct}%"
                    + (f", осталось ~{eta}" if eta else ""))
                st["last_log"] = now
        except (ValueError, IndexError):
            pass

    blender_with_fallback(cmd, here, log=log, stop_event=stop_event, on_line=on_blender)
    progress(78)
    parts = []
    if n:
        log(f"Blender отрендерил все сцены — собираю видео (ffmpeg, {n} шт.)…")
    for i, sc in enumerate(scenes):
        d = float(sc["duration"])
        fade = f"fade=in:d=0.3,fade=out:st={max(0, d - 0.3):.2f}:d=0.3,scale=1080:1920"
        _run_tool([ffmpeg, "-y", "-framerate", str(fps), "-i", f"s{i:03d}/%05d.png",
                   "-vf", fade, "-pix_fmt", "yuv420p", f"p{i}.mp4"],
                  cwd=wd, label="ffmpeg", stop_event=stop_event)
        parts.append(f"file 'p{i}.mp4'")
        pct = 78 + int(14 * (i + 1) / max(1, n))
        progress(pct)
        log(f"Сборка ролика: сцена {i + 1}/{n} — {pct}%")
    with open(os.path.join(wd, "list.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    log("Сборка ролика: видео + озвучка + звук + субтитры…")
    progress(94)
    vf = f"subtitles={os.path.basename(cap)}:force_style='FontSize=14,MarginV=40'"
    fx, offset = [], 0.0
    for sc in scenes:
        act = (sc.get("characters") or [{}])[stunt_hero(sc)].get("action")
        if act in STUNTS:
            t0 = float(sc.get("start", offset))
            fx.append((t0 + float(sc["duration"]) * .35 + (.5 if act == "fall" else 0),
                       STUNTS[act][0]))
        offset = float(sc.get("start", offset)) + float(sc["duration"])
    if fx:
        core.write_srt(os.path.join(wd, "fx.srt"), [(t, t + .8, word) for t, word in fx])
        vf += ",subtitles=fx.srt:force_style='FontSize=30,Alignment=6,MarginV=60,Outline=3,PrimaryColour=&H00FFFF&'"
    _run_tool([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", "list.txt", "-i", audio,
               "-map", "0:v", "-map", "1:a",
               "-vf", vf,
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "160k", "-shortest", output],
              cwd=wd, label="ffmpeg", stop_event=stop_event)
    progress(97)


def make_topic(prompt, seconds, voice, chat, out_base, script_base=None, render=True,
               log=None, progress=None, stop_event=None, fps=FPS_DEFAULT,
               music=None, music_volume=MUSIC_VOLUME_DEFAULT):
    """Полный цикл: промт/тема → ИИ-сценарий → озвучка/звук → 3D-рендер.

    music — необязательный путь к своей музыке (MP3, WAV, M4A, AAC, OGG, OPUS,
    FLAC, WMA…): заменяет встроенный синтезированный пэд, зацикливается до конца
    ролика и подмешивается с громкостью music_volume (0..1). В режиме
    «только сценарий» (render=False) музыка не проверяется и не используется.
    """
    log = log or print
    progress = progress or (lambda p: None)
    progress(3)
    try:
        fps = max(8, min(60, int(fps or FPS_DEFAULT)))
    except (TypeError, ValueError):
        fps = FPS_DEFAULT
    # свою музыку проверяем сразу, до обращения к ИИ и рендера
    music = check_music(music) if render else ""
    music_volume = _music_volume(music_volume)
    if music:
        log(f"Своя музыка: «{os.path.basename(music)}» (громкость "
            f"{int(round(music_volume * 100))}%) — заменяю встроенную фоновую музыку.")
    data = topic_plan(prompt, seconds, chat, log=log, fps=fps)
    data["fps"] = fps
    if music:
        data["music"] = {"file": music, "volume": round(music_volume, 3)}
    stunt_reactions(data.get("scenes") or [])
    core.check_stop_event(stop_event)
    base = script_base or (os.path.splitext(os.path.abspath(out_base))[0] + "_script")
    jp, tp = save_script(base, data)
    log(f"Сценарий сохранён: {tp}")
    res = {"output": None, "script": jp, "txt": tp, "data": data}
    if not render:
        progress(100)
        return res
    try:
        blender = find_blender()
    except Exception as e:
        raise RuntimeError(f"{e}\nСценарий сохранён: {tp}") from None
    ffmpeg = core.tool("ffmpeg")
    with tempfile.TemporaryDirectory(prefix="cm_ai_") as wd:
        log("Озвучка реплик, фоновые звуки и ваша музыка…" if music else
            "Озвучка реплик, фоновые звуки и музыка…")
        audio, cap = build_topic_audio(data, voice, wd, ffmpeg, log=log, stop_event=stop_event,
                                       music=music, music_volume=music_volume)
        core.check_stop_event(stop_event)
        save_script(base, data)
        progress(28)
        log("Рендер 3D-сцен в Blender…")
        render_topic(data["scenes"], int(data.get("fps", FPS_DEFAULT)), wd, audio, cap,
                     os.path.abspath(out_base), blender, ffmpeg,
                     log=log, progress=progress, stop_event=stop_event,
                     title=make_title(data.get("title")))
    log(f"Готово: {os.path.abspath(out_base)}")
    res["output"] = os.path.abspath(out_base)
    progress(100)
    return res


BLENDER_VERSION = "3.6.23"
BLENDER_ZIP_NAME = f"blender-{BLENDER_VERSION}-windows-x64.zip"
BLENDER_ZIP_URL = f"https://download.blender.org/release/Blender3.6/{BLENDER_ZIP_NAME}"
BLENDER_SHA256 = "e3296eba7eab32c2e5182459ec7614af32224eee2bd32c9d0a08ffd751c54f3b"
BLENDER_ZIP_SIZE = 388356346


def _blender_roots():
    local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(local, "Programs", "Blender")


def find_blender(optional=False):
    candidates = []
    exact = os.path.join(_blender_roots(), f"blender-{BLENDER_VERSION}-windows-x64", "blender.exe")
    if os.path.isfile(exact):
        candidates.append(exact)
    w = shutil.which("blender")
    if w:
        candidates.append(w)
    for pat in (os.path.join(_blender_roots(), "*", "blender.exe"),
                os.path.join(_blender_roots(), "blender.exe"),
                r"C:\Program Files\Blender Foundation\*\blender.exe"):
        candidates.extend(sorted(glob.glob(pat), reverse=True))
    found = next((p for p in candidates if os.path.isfile(p)), None)
    if not found and not optional:
        raise RuntimeError("Не найден Blender. Установите его кнопкой в программе "
                           "или скачайте с https://www.blender.org/download/")
    return found


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(2 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _download_blender(part, log, progress, stop_event):
    last = None
    for attempt in range(1, 5):
        core.check_stop_event(stop_event)
        have = os.path.getsize(part) if os.path.exists(part) else 0
        req = urllib.request.Request(BLENDER_ZIP_URL, headers={"User-Agent": "ClipMaker/1.0"})
        if have:
            req.add_header("Range", f"bytes={have}-")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                code = getattr(r, "status", 200) or 200
                clen = int(r.headers.get("Content-Length") or 0)
                if have and code != 206:
                    have, mode, total = 0, "wb", clen
                else:
                    mode, total = ("ab" if have else "wb"), have + clen
                log(f"Скачивание Blender {BLENDER_VERSION}: {total / 1048576:.0f} МБ…")
                last_mark = -1
                with open(part, mode) as f:
                    while True:
                        core.check_stop_event(stop_event)
                        block = r.read(1024 * 1024)
                        if not block:
                            break
                        f.write(block)
                        have += len(block)
                        if total:
                            pct = min(100, int(have * 100 / total))
                            progress(int(pct * .6))
                            if pct // 10 != last_mark:
                                last_mark = pct // 10
                                log(f"Blender: {have / 1048576:.0f}/{total / 1048576:.0f} МБ ({pct}%)")
                got = os.path.getsize(part)
                if got < BLENDER_ZIP_SIZE or (total and got < total):
                    raise IOError(f"недокачано {got} из {max(total, BLENDER_ZIP_SIZE)} байт")
                return got
        except core.StopRequested:
            raise
        except Exception as e:
            last = e
            log(f"Скачивание Blender: попытка {attempt}/4 — {str(e)[:140]}")
            if attempt < 4:
                core.wait_stoppable(2 * attempt, stop_event)
    raise RuntimeError(f"Не удалось скачать Blender: {last}")


def install_blender(log=None, progress=None, stop_event=None):
    """Скачать и распаковать Blender LTS в папку пользователя (без прав админа)."""
    log = log or print
    progress = progress or (lambda p: None)
    found = find_blender(optional=True)
    if found:
        log(f"Blender уже установлен: {found}")
        progress(100)
        return found
    root = _blender_roots()
    os.makedirs(root, exist_ok=True)
    need = 2600 * 1024 * 1024
    free = shutil.disk_usage(root).free
    if free < need:
        raise RuntimeError(f"Для установки Blender нужно ~2.6 ГБ свободно, есть {free / 1048576:.0f} МБ")
    cache = os.path.join(tempfile.gettempdir(), "ClipMaker")
    os.makedirs(cache, exist_ok=True)
    zip_path, part = os.path.join(cache, BLENDER_ZIP_NAME), os.path.join(cache, BLENDER_ZIP_NAME + ".part")
    good = False
    if os.path.exists(zip_path):
        log("Проверяю уже скачанный архив Blender…")
        progress(55)
        if _sha256_file(zip_path).lower() == BLENDER_SHA256:
            good = True
        else:
            os.remove(zip_path)
    if not good:
        _download_blender(part, log, progress, stop_event)
        core.check_stop_event(stop_event)
        log("Проверяю контрольную сумму Blender…")
        progress(62)
        if os.path.exists(zip_path):
            os.remove(zip_path)
        os.replace(part, zip_path)
        if _sha256_file(zip_path).lower() != BLENDER_SHA256:
            os.remove(zip_path)
            raise RuntimeError("Архив Blender повреждён (SHA256 не совпал) — попробуйте установить ещё раз")
    core.check_stop_event(stop_event)
    log("Распаковка Blender (около 1 ГБ)…")
    progress(64)
    extract = os.path.join(root, ".extract")
    shutil.rmtree(extract, ignore_errors=True)
    os.makedirs(extract, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()
        for idx, info in enumerate(infos, 1):
            core.check_stop_event(stop_event)
            z.extract(info, extract)
            if idx % 80 == 0 or idx == len(infos):
                progress(64 + int(26 * idx / max(1, len(infos))))
    exe = None
    for dirpath, _dirs, files in os.walk(extract):
        if "blender.exe" in files:
            exe = os.path.join(dirpath, "blender.exe")
            break
    if not exe:
        shutil.rmtree(extract, ignore_errors=True)
        raise RuntimeError("В архиве Blender не найден blender.exe")
    dest = os.path.join(root, f"blender-{BLENDER_VERSION}-windows-x64")
    src_dir = os.path.dirname(exe)
    progress(91)
    if os.path.abspath(src_dir) != os.path.abspath(dest):
        shutil.rmtree(dest, ignore_errors=True)
        shutil.move(src_dir, dest)
    shutil.rmtree(extract, ignore_errors=True)
    exe = os.path.join(dest, "blender.exe")
    if not os.path.isfile(exe):
        exe = next((p for p in glob.glob(os.path.join(root, "*", "blender.exe"))), None)
    if not exe or not os.path.isfile(exe):
        raise RuntimeError("Blender распакован, но blender.exe не найден")
    log("Проверяю установленный Blender…")
    progress(94)
    try:
        p = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=60,
                           creationflags=getattr(core, "NOWIN", 0))
        if p.returncode == 0 and p.stdout.strip():
            log("Установлен " + p.stdout.strip().splitlines()[0])
    except Exception as e:
        log(f"Blender установлен, но проверка версии не удалась: {e}")
    try:
        os.remove(zip_path)
    except OSError:
        pass
    progress(100)
    return exe


def movie_chat(preferred=None, model="", key="", log=None, stop_event=None, per_try=20):
    """Чат для ИИ-ролика: выбранный провайдер, затем быстрый Groq и остальные.

    Зависший бесплатный маршрут (например, openrouter/free) обрывается по
    таймауту и запрос продолжается на следующем доступном провайдере.
    """
    log = log or (lambda m: None)
    cfg = core.load_cfg()
    preferred = preferred or cfg.get("provider") or core.PROV_API
    if preferred not in (core.PROV_OLLAMA,) + core.API_PROVIDERS:
        preferred = core.PROV_OLLAMA
    order = [preferred] + [p for p in (*core.AI_ORDER, core.PROV_OLLAMA) if p != preferred]
    chain = []
    for p in order:
        if p == core.PROV_OLLAMA:
            m, k = cfg.get("ollama_model") or core.default_ollama_model(), ""
        else:
            field, default = core.API_MODELS[p][:2]
            m = model if (p == preferred and model) else (cfg.get(field) or default)
            k = (key if (p == preferred and key) else "") or core.load_api_key(p)
            if not k:
                continue
        chain.append((p, m, k))
    url = cfg.get("ollama_url") or "http://localhost:11434"

    def call_one(p, m, k, system, user, ev):
        pt = 60 if p == core.PROV_CLOUDFLARE else per_try   # CF генерирует длинный JSON дольше
        if p == core.PROV_OLLAMA:
            return core.ollama_chat(url, m, system, user, timeout=pt, stop_event=ev)
        return core.provider_chat(p, m, system, user, k, timeout=pt, stop_event=ev)

    def chat(system, user):
        errs = []
        for p, m, k in chain:
            core.check_stop_event(stop_event)
            label = "Ollama" if p == core.PROV_OLLAMA else core.API_MODELS[p][3]
            if p != core.PROV_OLLAMA:
                cd = core.provider_cooldown(p)
                if cd:
                    errs.append(f"{label}: временно исключён ({cd['reason']})")
                    continue
            ev = threading.Event()
            pt = 60 if p == core.PROV_CLOUDFLARE else per_try

            def watch(ev=ev, pt=pt):
                end = time.monotonic() + pt
                while not ev.is_set():
                    if stop_event is not None and stop_event.is_set():
                        ev.set()
                        return
                    left = end - time.monotonic()
                    if left <= 0:
                        ev.set()
                        return
                    ev.wait(min(.1, left))

            threading.Thread(target=watch, daemon=True).start()
            log(f"ИИ-сценарий: спрашиваю {label} ({m})…")
            try:
                out = call_one(p, m, k, system, user, ev)
                core.check_stop_event(stop_event)
                if out and out.strip():
                    return out
                errs.append(f"{label}: пустой ответ")
            except core.StopRequested:
                core.check_stop_event(stop_event)
                errs.append(f"{label}: не ответил за {pt} с")
                log(f"⚠ {label} не ответил за {pt} с — пробую следующего…")
            except Exception as e:
                core.check_stop_event(stop_event)
                why = str(e).replace("\n", " ")[:160]
                errs.append(f"{label}: {why}")
                log(f"⚠ {label} недоступен: {why[:90]}")
        raise RuntimeError("Все ИИ-провайдеры недоступны:\n• " + "\n• ".join(errs))

    chat.last_provider = None
    return chat


def open_chat(choice):
    cfg = core.load_cfg()
    if choice == "auto":
        choice = cfg.get("provider") or core.PROV_OLLAMA
        if choice not in (core.PROV_OLLAMA,) + core.API_PROVIDERS:
            choice = core.PROV_OLLAMA
    prov = core.CLI_PROVIDERS.get(choice, choice)
    if prov not in (core.PROV_OLLAMA,) + core.API_PROVIDERS:
        prov = core.PROV_OLLAMA
    if prov == core.PROV_OLLAMA:
        model, key = cfg.get("ollama_model") or core.default_ollama_model(), ""
    else:
        field, default = core.API_MODELS[prov][:2]
        model, key = cfg.get(field) or default, core.load_api_key(prov)
    return core.make_chat(prov, model, key=key, on_switch=print)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("source", nargs="?", help="видео/аудио для 3D-ролика по речи")
    p.add_argument("--ai", choices=["groq", "openrouter", "cohere", "sambanova", "cloudflare",
                                    "pollinations", "zai", "hf", "oxion", "ollama", "auto"],
                   default="auto")
    p.add_argument("--speech", default="base")
    p.add_argument("--watch", choices=["groq", "openrouter", "cohere"])
    p.add_argument("--vision-model")
    p.add_argument("--start", type=float, default=0)
    p.add_argument("--end", type=float, default=60)
    p.add_argument("--out", default="cartoon.mp4")
    p.add_argument("--script-out", help="база для сценария (.json и .txt); по умолчанию рядом с --out")
    p.add_argument("--script-only", action="store_true", help="только составить сценарий, без Blender/рендера")
    p.add_argument("--topic", help="создать ИИ-ролик по промту/теме без исходного видео")
    p.add_argument("--seconds", type=float, default=20, help="длительность ИИ-ролика по теме, секунд")
    p.add_argument("--voice", default=list(core.VOICES)[0], help="голос озвучки для --topic")
    p.add_argument("--fps", type=int, default=FPS_DEFAULT, help="частота кадров видео (8–60, по умолчанию 24)")
    p.add_argument("--music", help="своя музыка для --topic (MP3, WAV, M4A, AAC, OGG, OPUS, FLAC, WMA…); "
                                   "заменяет встроенную фоновую музыку")
    p.add_argument("--music-volume", type=float, default=MUSIC_VOLUME_DEFAULT,
                   help="громкость своей музыки 0–1 (по умолчанию 0.3); для --music")
    a = p.parse_args()
    fps = max(8, min(60, int(a.fps or FPS_DEFAULT)))
    if a.topic:
        base = os.path.splitext(os.path.abspath(a.out))[0]
        voice = core.VOICES.get(a.voice, a.voice)
        prov = core.CLI_PROVIDERS.get(a.ai)
        if not prov:
            prov = core.load_cfg().get("provider") or core.PROV_API
        if prov not in (core.PROV_OLLAMA,) + core.API_PROVIDERS:
            prov = core.PROV_OLLAMA
        res = make_topic(a.topic, a.seconds, voice,
                         movie_chat(prov, log=print), os.path.abspath(a.out),
                         script_base=a.script_out or (base + "_script"),
                         render=not a.script_only, log=print, fps=fps,
                         music=a.music, music_volume=a.music_volume)
        print("Готово:", res["output"] or res["txt"])
        return
    if not a.source:
        p.error("укажите видеофайл или --topic \"промт/тема\"")
    segs = [s for s in core.transcribe_cached(a.source, a.speech) if s[1] > a.start and s[0] < a.end]
    if not segs:
        raise SystemExit("В этом отрезке не найдена речь.")
    # фразы объединяются в сцены примерно по 6 секунд
    groups = [[]]
    for s in segs:
        if groups[-1] and s[1] - groups[-1][0][0] > 7:
            groups.append([])
        groups[-1].append(s)
    begin, finish = max(a.start, segs[0][0]), min(a.end, segs[-1][1])
    cuts = [begin] + [g[0][0] for g in groups[1:]] + [finish]
    texts = [" ".join(s[2] for s in g) for g in groups]
    plan = {}
    if a.ai:
        try:
            plan = direct(texts, open_chat(a.ai))
            print(f"ИИ-сценарий: {len(plan.get('scenes', []))} сцен; "
                  f"название: {plan.get('title') or '(без названия)'}")
        except Exception as e:
            print("ИИ не ответил, сцены по правилам:", e)
    plan_scenes = plan.get("scenes", []) if isinstance(plan, dict) else []
    scenes = []
    for i, text in enumerate(texts):
        raw = plan_scenes[i] if i < len(plan_scenes) and valid(plan_scenes[i]) else None
        sc = raw or rules(text, i)
        if a.watch:
            try:
                seen = vision.watch(a.source, cuts[i], cuts[i + 1], text, a.watch, a.vision_model)
                if valid(seen):
                    merged = dict(sc)
                    merged.update({k: v for k, v in seen.items() if k not in ("sfx", "ambient", "music")})
                    sc = merged
                else:
                    print("Непонятный ответ по кадрам, сцена", i + 1)
            except Exception as e:
                print("Кадры не разобраны, сцена", i + 1, e)
        scenes.append(normalize(sc, text, i, cuts[i] - begin, cuts[i + 1] - begin))
    stunt_reactions(scenes)

    here = os.path.dirname(os.path.abspath(__file__))
    source, output = os.path.abspath(a.source), os.path.abspath(a.out)
    script_base = a.script_out or (os.path.splitext(output)[0] + "_script")
    data = {"title": plan.get("title") or os.path.splitext(os.path.basename(source))[0],
            "style": plan.get("style") or "3D-мультфильм, выразительные персонажи",
            "voice": plan.get("voice") or "исходная речь",
            "source": source, "start": round(begin, 2), "end": round(finish, 2),
            "fps": fps, "scenes": scenes}
    jp, tp = save_script(script_base, data)
    print("Сценарий сохранён:", jp, "и", tp)
    if a.script_only:
        return

    ffmpeg = core.tool("ffmpeg")
    with tempfile.TemporaryDirectory() as wd:
        job = os.path.join(wd, "scenario.json")
        with open(job, "w", encoding="utf-8") as f:
            json.dump({"fps": fps, "title": make_title(data.get("title"), data.get("source")),
                       "scenes": scenes}, f, ensure_ascii=False)
        cmd = [find_blender(), "-b", "--factory-startup", "--python-exit-code", "1",
               "-P", os.path.join(here, "scene3d.py"), "--", job, wd]
        blender_with_fallback(cmd, here, log=print)
        parts = []
        for i, sc in enumerate(scenes):
            d = sc["duration"]
            fade = f"fade=in:d=0.3,fade=out:st={max(0, d - 0.3):.2f}:d=0.3,scale=1080:1920"
            subprocess.run([ffmpeg, "-y", "-framerate", str(fps), "-i", f"s{i:03d}/%05d.png",
                            "-vf", fade, "-pix_fmt", "yuv420p", f"p{i}.mp4"], cwd=wd, check=True)
            parts.append(f"file 'p{i}.mp4'")
        with open(os.path.join(wd, "list.txt"), "w") as f:
            f.write("\n".join(parts))
        core.write_srt(os.path.join(wd, "cap.srt"),
                       [(max(0, s[0] - begin), min(s[1], finish) - begin, s[2]) for s in segs])
        fx = []  # (время, подпись, звук)
        for i, sc in enumerate(scenes):
            act = (sc.get("characters") or [{}])[stunt_hero(sc)].get("action")
            if act in STUNTS:
                fx.append((cuts[i] - begin + sc["duration"] * .35 + (.5 if act == "fall" else 0),
                           *STUNTS[act]))
        vfilter = "subtitles=cap.srt:force_style='FontSize=14,MarginV=40'"
        if fx:
            core.write_srt(os.path.join(wd, "fx.srt"), [(t, t + .8, word) for t, word, _ in fx])
            vfilter += ",subtitles=fx.srt:force_style='FontSize=30,Alignment=6,MarginV=60,Outline=3,PrimaryColour=&H00FFFF&'"
        cmd = [ffmpeg, "-y", "-f", "concat", "-i", "list.txt",
               "-ss", str(begin), "-t", str(finish - begin), "-i", source]
        if fx:
            mix, labels = [], ""
            for n, (t, _word, sound) in enumerate(fx):
                cmd += ["-f", "lavfi", "-i", sound]
                mix.append(f"[{n + 2}:a]adelay={int(t * 1000)}:all=1[f{n}]")
                labels += f"[f{n}]"
            mix.append("[0:v]" + vfilter + "[v]")
            mix.append(labels + f"amix=inputs={len(fx) + 1}:duration=first:normalize=0,alimiter[a]")
            cmd += ["-filter_complex", ";".join(mix), "-map", "[v]", "-map", "[a]"]
        else:
            cmd += ["-map", "0:v", "-map", "1:a:0", "-vf", vfilter]
        subprocess.run(cmd + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                              "-shortest", output], cwd=wd, check=True)
    print("Готово:", output)


if __name__ == "__main__":
    main()
