"""Готовый сценарий с репликами в «кавычках» разбирается без ИИ: в речь идут только реплики."""
import re

LINE = re.compile(r"([A-Za-zА-ЯЁа-яё-]+)\s*(?:\(([^)]*)\))?\s*:\s*«([^«»]+)»")
FEMALE = ("hr", "девушка", "женщина", "мама", "бабушка", "жена", "она", "начальница")
NOT_ROLES = ("экране", "текст", "звук", "формат", "подпись", "заголовок", "титр")

def plan(prompt, normalize):
    """Вернуть план ролика или None, если это не готовый сценарий."""
    lines = []
    for m in LINE.finditer(prompt):
        role, remark, text = m.group(1), m.group(2) or "", m.group(3).strip()
        if role.lower() not in NOT_ROLES:
            # ремарка перед репликой: от конца прошлой реплики до этой
            prev = lines[-1]["end_pos"] if lines else 0
            lines.append({"role": role.lower(), "note": (re.split(r"кадр \d", prompt[prev:m.start()], flags=re.I)[-1] + remark).lower(),
                          "text": text, "end_pos": m.end()})
    roles = list(dict.fromkeys(x["role"] for x in lines))
    if len(lines) < 2 or len(roles) < 2:
        return None
    scenes, t = [], 0.0
    for i, line in enumerate(lines):
        hero = min(roles.index(line["role"]), 1)
        note, last = line["note"], i == len(lines) - 1
        chars = [{"action": "stand", "emotion": "neutral"}, {"action": "stand", "emotion": "neutral"}]
        chars[hero] = {"action": "talk", "emotion": "happy" if "усмех" in note else "neutral"}
        if last:  # реакция второго на финальную фразу
            chars[1 - hero] = {"action": "scared", "emotion": "surprised"}
        sc = {"location": "office" if re.search("hr|собеседован|офис", prompt, re.I) else "room",
              "shot": "close" if last or "зум" in note or "наезд" in note else "wide",
              "focus": hero, "characters": chars,
              "sfx": ["резкий зум"] if last else []}
        out = normalize(sc, line["text"], i, t, t + 2.5)
        out.update(location=sc["location"], shot=sc["shot"], focus=hero, characters=chars,
                   gender="female" if line["role"] in FEMALE else "male")
        scenes.append(out)
        t += 2.5
    caption = re.search(r"на экране:\s*«([^«»]+)»", prompt, re.I)
    title = caption.group(1) if caption else "Диалог"
    return {"title": title, "style": "диалог по сценарию", "voice": "по ролям", "prompt": prompt,
            "source": "Готовый сценарий", "start": 0.0, "end": t, "fps": 15, "scenes": scenes}
