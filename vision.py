"""Смотрит кадры исходного ролика и повторяет действия людей в сценах."""
import base64, json, os, subprocess, tempfile, time, urllib.error, urllib.request
import app as core

PROVIDERS = {
    "groq": ("https://api.groq.com/openai/v1", "qwen/qwen3.8-27b", "PROV_GROQ"),
    "openrouter": ("https://openrouter.ai/api/v1", "openrouter/free", "PROV_API"),
    "cohere": ("https://api.cohere.ai/compatibility/v1", "command-a-vision-07-2025", "PROV_COHERE"),
}
ACTIONS = "stand, talk, wave, sit, walk, run, jump, fall, punch, pickup, throw, scared, lie"
PROMPT = ("На картинке 4 кадра одного отрезка смешного видео, по порядку слева направо. "
          "Речь в отрезке: «{}». Перескажи происходящее для мультфильма с 1-2 персонажами. "
          'Ответь только JSON: {{"location":"park|street|room|warehouse|workshop|office",'
          '"shot":"wide|close","focus":0,"characters":[{{"action":"..."}}]}}. '
          "action только из списка: " + ACTIONS + ". focus: номер главного персонажа (0 или 1).")

def sheet(video, start, end):
    with tempfile.TemporaryDirectory() as d:
        for i in range(4):
            t = start + (end - start) * (i + .5) / 4
            subprocess.run([core.tool("ffmpeg"), "-v", "error", "-ss", f"{t:.2f}", "-i", video,
                            "-frames:v", "1", "-vf", "scale=360:-2", os.path.join(d, f"{i}.png")], check=True)
        out = os.path.join(d, "s.jpg")
        subprocess.run([core.tool("ffmpeg"), "-v", "error", "-i", os.path.join(d, "%d.png"),
                        "-vf", "tile=4x1", "-frames:v", "1", out], check=True)
        with open(out, "rb") as f:
            return base64.b64encode(f.read()).decode()

def watch(video, start, end, text, provider, model=None):
    url, default, const = PROVIDERS[provider]
    key = core.load_api_key(getattr(core, const))
    if not key:
        raise RuntimeError("нет ключа: введите его в редакторе clipmayker")
    body = {"model": model or default, "messages": [{"role": "user", "content": [
        {"type": "text", "text": PROMPT.format(text)},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + sheet(video, start, end)}}]}]}
    req = urllib.request.Request(url + "/chat/completions", json.dumps(body).encode(),
                                 {"Authorization": "Bearer " + key, "Content-Type": "application/json",
                                  "User-Agent": "clipmayker"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return core.parse_json(json.load(r)["choices"][0]["message"]["content"])
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 2:
                raise
            time.sleep(20)  # лимит бесплатного тарифа
