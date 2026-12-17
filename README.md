# ClipMaker — нарезка и озвучка вертикальных роликов 9:16

Две программы:

| Файл | Что делает |
|---|---|
| `editor.py` | Редактор с предпросмотром: открывает видео, ищет моменты, правит границы/текст/озвучку/музыку, сохраняет ролики |
| `app.py` | Пакетная нарезка: текст, ссылка или видеофайл → готовые ролики с субтитрами |

Лицензия: MIT (см. `LICENSE`).

## Первый запуск

```bat
setup.bat          :: ставит ffmpeg, окружение и зависимости
start_editor.bat   :: редактор (рекомендуется)
start.bat          :: пакетная нарезка
build_exe.bat      :: сборка dist\ClipMaker.exe и dist\ClipMakerEditor.exe
```

Нужен Python 3.10+. `ffmpeg.exe`/`ffprobe.exe` в репозитории **нет** (вес больше лимита
GitHub) — `setup.bat` ставит их через winget, либо положите их вручную в эту папку.

## Где что хранится

- `%LOCALAPPDATA%\ClipMaker\models\<имя>` — модели распознавания речи
  (tiny/base/small/medium), качаются сами при первом запуске (~480 МБ для `small`).
- `%LOCALAPPDATA%\ClipMaker\transcripts` — кэш расшифровок: одно и то же видео
  распознаётся один раз.

## Скачивание модели (важно)

Модель качается сама, обычным HTTP с резюме: обрыв на 60% → следующий запуск
продолжает с того же места, есть повторы и запасное зеркало `hf-mirror.com`.
Транспорт xet/CAS Hugging Face отключён — именно он падал с ошибкой
`CAS Client Error: Request middleware error`.

Если сеть совсем плохая: положите в `%LOCALAPPDATA%\ClipMaker\models\small` файлы
`config.json`, `model.bin`, `tokenizer.json`, `vocabulary.txt` с
https://huggingface.co/Systran/faster-whisper-small/tree/main — и скачивание не потребуется.

## ИИ-подбор: Ollama или API

В редакторе строка **«ИИ-подбор»**: галочка + провайдер + модель.

- **Ollama (локально)** — как раньше: `qwen3:8b`, адрес `http://localhost:11434`.
  Работает на CPU, первый запрос долгий (модель грузится), далее ~35 с на видео.
- **API (OpenRouter)** — для слабых ПК: ключ в поле «Ключ API», модель по умолчанию
  `openrouter/free` (маршрутизатор сам выбирает бесплатную). Можно указать любую
  бесплатную с `:free`, например `z-ai/glm-5.3:free`, `google/gemma-4-31b-it:free`.
  Ключ берётся на https://openrouter.ai/keys (бесплатные модели с лимитом запросов).

Настройки (провайдер, модели, ключ) хранятся в `%LOCALAPPDATA%\ClipMaker\config.json` —
**вне репозитория, в git не попадают**.

Если в видео нет речи, расшифровка пустая: ИИ подбирать нечего, клипы добавляются
вручную кнопкой «+ Клип с текущего места».

## Заметки

- Ссылки на YouTube требуют доступа к youtube.com (без VPN в некоторых сетях не открываются).
- Модель речи выбирается в редакторе: tiny (быстро) → base → small (точно) → medium (медленно).

## Участие в разработке

Репозиторий: https://github.com/morozzz174/clipmayker

```bat
git clone https://github.com/morozzz174/clipmayker.git
cd clipmayker
setup.bat
```

- Права на запись выдаются через **Settings → Collaborators → Add collaborators** (роль **Write**).
- Перед пушем: `git pull --rebase origin main`, потом `git push`.
- В коммиты не попадают: `venv/`, `dist/`, `build/`, `ffmpeg.exe`, `ffprobe.exe`,
  модели и кэш расшифровок (см. `.gitignore`).
