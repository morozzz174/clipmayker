"""3D-ролик по речи из видео/аудио. Положить рядом с app.py и scene3d.py.
python make3d.py ролик.mp4 [--ai groq|openrouter|cohere|ollama|auto] [--start 0 --end 60]
python make3d.py ролик.mp4 --script-only   # только ИИ-сценарий (.json + .txt), без Blender"""
import argparse, glob, json, os, re, shutil, subprocess, tempfile
import app as core
import vision

LOCS = {"park": "парк лес природ дач отдых", "street": "улиц город дом машин дорог",
        "warehouse": "склад товар поставк груз",
        "workshop": "труб металл завод цех", "office": "офис договор отчет отчёт клиент работ"}
ACTS = ("walk", "talk", "wave", "stand", "sit", "run", "jump", "fall",
        "punch", "pickup", "throw", "scared", "lie")
EMOTIONS = ("neutral", "happy", "sad", "surprised", "angry", "scared", "determined")
AMBIENT = {
    "park": "птицы, ветер в листве", "street": "гул машин, шаги прохожих",
    "room": "тишина комнаты, тиканье часов", "warehouse": "гул склада, эхо",
    "workshop": "гудение станков, звон металла", "office": "шум офиса, клавиатура",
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
}


def rules(text, i):
    low = text.lower()
    loc = next((k for k, v in LOCS.items() if any(w in low for w in v.split())), "room")
    a1 = "walk" if i % 3 == 0 else "talk"
    a2 = "wave" if i == 0 else "stand"
    return {"location": loc, "shot": "close" if i % 2 else "wide", "focus": 0,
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
        '"scenes":[{"location":"park|street|room|warehouse|workshop|office",'
        '"shot":"wide|close","focus":0,'
        '"characters":[{"action":"walk|talk|wave|stand|sit|run|jump|fall|punch|pickup|throw|scared|lie",'
        '"emotion":"neutral|happy|sad|surprised|angry|scared|determined"}],'
        '"sfx":["1-4 коротких звука действия/предмета по-русски, например: шаги, скрип двери, удар, звон стекла"],'
        '"ambient":"фоновый звук локации","music":"настроение музыки"}],'
        '"voice":"кто говорит: голос рассказчика или персонаж"}.\n'
        'Правила: сцен РОВНО столько же, сколько фраз; персонажей от 1 до 2; '
        'действие каждого персонажа должно соответствовать смыслу фразы; '
        'sfx и ambient должны быть слышимыми звуками, связанными с действием; '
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
             f"Источник: {data.get('source', '')}", ""]
    for n, sc in enumerate(data.get("scenes", []), 1):
        lines.append(f"Сцена {n} ({sc.get('start', 0):.1f}–{sc.get('end', 0):.1f} с, "
                     f"{sc.get('location')} / {sc.get('shot')}):")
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


def find_blender():
    found = shutil.which("blender") or next(iter(sorted(glob.glob(
        r"C:\Program Files\Blender Foundation\*\blender.exe"), reverse=True)), None)
    if not found:
        raise SystemExit("Не найден Blender. Установите: winget install BlenderFoundation.Blender")
    return found


def main():
    p = argparse.ArgumentParser()
    p.add_argument("source")
    p.add_argument("--ai", choices=["groq", "openrouter", "cohere", "ollama", "auto"], default="auto")
    p.add_argument("--speech", default="base")
    p.add_argument("--watch", choices=["groq", "openrouter", "cohere"])
    p.add_argument("--vision-model")
    p.add_argument("--start", type=float, default=0)
    p.add_argument("--end", type=float, default=60)
    p.add_argument("--out", default="cartoon.mp4")
    p.add_argument("--script-out", help="база для сценария (.json и .txt); по умолчанию рядом с --out")
    p.add_argument("--script-only", action="store_true", help="только составить сценарий, без Blender/рендера")
    a = p.parse_args()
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
        cfg = core.load_cfg()
        choice = a.ai
        if choice == "auto":
            choice = cfg.get("provider") or core.PROV_OLLAMA
            if choice not in (core.PROV_GROQ, core.PROV_API, core.PROV_COHERE, core.PROV_OLLAMA):
                choice = core.PROV_OLLAMA
        prov = {"groq": core.PROV_GROQ, "openrouter": core.PROV_API,
                "cohere": core.PROV_COHERE, "ollama": core.PROV_OLLAMA}.get(choice, choice)
        if prov == core.PROV_OLLAMA:
            model, key = cfg.get("ollama_model") or core.default_ollama_model(), ""
        else:
            field, default = core.API_MODELS[prov][:2]
            model, key = cfg.get(field) or default, core.load_api_key(prov)
        try:
            plan = direct(texts, core.make_chat(prov, model, key=key, on_switch=print))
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

    here = os.path.dirname(os.path.abspath(__file__))
    source, output = os.path.abspath(a.source), os.path.abspath(a.out)
    script_base = a.script_out or (os.path.splitext(output)[0] + "_script")
    data = {"title": plan.get("title") or os.path.splitext(os.path.basename(source))[0],
            "style": plan.get("style") or "3D-мультфильм, выразительные персонажи",
            "voice": plan.get("voice") or "исходная речь",
            "source": source, "start": round(begin, 2), "end": round(finish, 2),
            "fps": 15, "scenes": scenes}
    jp, tp = save_script(script_base, data)
    print("Сценарий сохранён:", jp, "и", tp)
    if a.script_only:
        return

    ffmpeg = core.tool("ffmpeg")
    with tempfile.TemporaryDirectory() as wd:
        job = os.path.join(wd, "scenario.json")
        with open(job, "w", encoding="utf-8") as f:
            json.dump({"fps": 15, "scenes": scenes}, f, ensure_ascii=False)
        subprocess.run([find_blender(), "-b", "--factory-startup", "--python-exit-code", "1",
                        "-P", os.path.join(here, "scene3d.py"), "--", job, wd], check=True)
        parts = []
        for i, sc in enumerate(scenes):
            d = sc["duration"]
            fade = f"fade=in:d=0.3,fade=out:st={max(0, d - 0.3):.2f}:d=0.3,scale=1080:1920"
            subprocess.run([ffmpeg, "-y", "-framerate", "15", "-i", f"s{i:03d}/%05d.png",
                            "-vf", fade, "-pix_fmt", "yuv420p", f"p{i}.mp4"], cwd=wd, check=True)
            parts.append(f"file 'p{i}.mp4'")
        with open(os.path.join(wd, "list.txt"), "w") as f:
            f.write("\n".join(parts))
        core.write_srt(os.path.join(wd, "cap.srt"),
                       [(max(0, s[0] - begin), min(s[1], finish) - begin, s[2]) for s in segs])
        subprocess.run([ffmpeg, "-y", "-f", "concat", "-i", "list.txt",
                        "-ss", str(begin), "-t", str(finish - begin), "-i", source,
                        "-map", "0:v", "-map", "1:a:0",
                        "-vf", "subtitles=cap.srt:force_style='FontSize=14,MarginV=40'",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        "-shortest", output], cwd=wd, check=True)
    print("Готово:", output)


if __name__ == "__main__":
    main()
