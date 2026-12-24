# Быстрое развёртывание Aider на другом ПК

Инструкция для переноса Aider + LiteLLM-роутера + ClipMaker на новый рабочий компьютер.
Секреты в репозиторий не входят: `.env` и ключи ClipMaker переносятся отдельно.

## 1. Что где лежит

| Что | Репозиторий | Куда клонировать |
|---|---|---|
| Aider, роутер, лаунчеры, `config.yaml`, `AGENTS.machine.md` | `https://github.com/morozzz174/open_aider.git` | `C:\Users\Work\llm-router` |
| ClipMaker + правила Aider (`AGENTS.md`, `.aiderignore`, `.aider.conf.yml`, `scripts\check.ps1`) | `https://github.com/morozzz174/clipmayker.git` | `C:\clipmayker` |
| Рабочая копия ClipMaker для Aider | тот же `clipmayker` | `C:\Users\Work\aider-workspace\clipmayker` |

Если на новом ПК другое имя пользователя, замените `C:\Users\Work` на свой профиль
(в PowerShell это `$HOME`). Скрипты используют свои пути относительно `$PSScriptRoot`,
поэтому работать будут из любой папки.

## 2. Что взять с собой со старого ПК

Перенесите **отдельно от git**, например через защищённую флешку или корпоративное хранилище:

- `C:\Users\Work\llm-router\.env` — ключи API для роутера, `LITELLM_MASTER_KEY`,
  при необходимости `LLM_ROUTER_PROXY`.
- Ключи API ClipMaker, если они нужны в самом приложении: они лежат в Windows Credential
  Manager, а не в `.env`. На новом ПК их нужно ввести в ClipMaker заново или импортировать
  штатными средствами Windows.
- Если используется локальный HTTP-прокси `http://127.0.0.1:10809` — убедитесь, что на новом
  ПК он тоже запущен, либо укажите другой адрес в `LLM_ROUTER_PROXY` в `.env`.
  Если прокси недоступен, `start-router.ps1` сам переключится на прямое подключение;
  Cloudflare/Pollinations работают напрямую, а Groq/OpenRouter/Cohere могут вернуть 403.

Не переносите папки `.venv` и `aider-venv` — на новом ПК создайте их заново.
Ярлыки рабочего стола тоже не в git; команды запуска есть ниже.

## 3. Установка на новом ПК

Нужны: Windows PowerShell 5.1, Git, Python 3.12 (проверьте: `python --version`).
Выполняйте в PowerShell:

```powershell
# 1. Клонируем оба репозитория
git clone https://github.com/morozzz174/open_aider.git C:\Users\Work\llm-router
git clone https://github.com/morozzz174/clipmayker.git C:\clipmayker

# 2. Клон ClipMaker для работы Aider
New-Item -ItemType Directory -Force -Path C:\Users\Work\aider-workspace | Out-Null
git clone https://github.com/morozzz174/clipmayker.git C:\Users\Work\aider-workspace\clipmayker

# 3. Окружение роутера LiteLLM
Set-Location C:\Users\Work\llm-router
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\pip.exe install "litellm[proxy]==1.115.0"

# 4. Окружение Aider (отдельный venv — версии litellm несовместимы)
py -3.12 -m venv aider-venv
.\aider-venv\Scripts\python.exe -m pip install --upgrade pip
.\aider-venv\Scripts\pip.exe install "aider-chat==0.86.2"
```

Если команды `py -3.12` нет, используйте `python -m venv .venv` и `python -m venv aider-venv`
(подойдёт Python 3.11/3.12/3.13, желательно 3.12).

## 4. Настройка `.env`

Вариант А — скопировать готовый `.env` со старого ПК в `C:\Users\Work\llm-router\.env`.

Вариант Б — создать из шаблона и заполнить:

```powershell
Set-Location C:\Users\Work\llm-router
Copy-Item .env.example .env
notepad .env
```

В `.env` должны быть заполнены нужные ключи:

```text
GROQ_API_KEY=
SAMBANOVA_API_KEY=
COHERE_API_KEY=
CLOUDFLARE_ACCOUNT_ID=
CLOUDFLARE_API_KEY=
HF_TOKEN=
POLLINATIONS_API_KEY=
ZAI_API_KEY=
OPENROUTER_API_KEY=
LITELLM_MASTER_KEY=sk-local-aider-router-change-me
# LLM_ROUTER_PROXY=http://127.0.0.1:10809
```

Для Cloudflare ключ в поле `CLOUDFLARE_API_KEY` хранится в формате `account_id|API token`.
Не коммитьте `.env` в git и не вставляйте его содержимое в чаты/логи.

## 5. Запуск Aider для ClipMaker

```powershell
Set-Location C:\Users\Work\llm-router
.\launch-aider.ps1 -Workspace C:\Users\Work\aider-workspace\clipmayker
```

Лаунчер сам проверит порт `4000` и при необходимости скрыто запустит роутер
(первый старт может занять 1–2 минуты, ожидание до 180 секунд).

После запуска Aider подхватит из клона ClipMaker:

- `AGENTS.md` — правила проекта (read-only);
- `.aiderignore` — исключения тяжёлых и локальных файлов;
- `.aider.conf.yml` — auto-lint, auto-test через `scripts\check.ps1`, восстановление истории;
- модель `coder` (Groq + fallback-цепочка), weak-model `groq-gpt-oss-20b`.

Полезные режимы:

```powershell
.\launch-aider.ps1 -Workspace C:\Users\Work\aider-workspace\clipmayker -Mode code
.\launch-aider.ps1 -Workspace C:\Users\Work\aider-workspace\clipmayker -Mode plan
.\launch-aider.ps1 -Workspace C:\Users\Work\aider-workspace\clipmayker -Mode ask
```

## 6. Режим всей машины

```powershell
Set-Location C:\Users\Work\llm-router
.\launch-aider-machine.ps1 -AutoYes
.\launch-aider-machine.ps1 -Admin -AutoYes
```

- `-Admin` запрашивает UAC и нужен для `winget` и системных установок.
- Режим работает из `C:\`, без git и repo map; читает `AGENTS.machine.md`.
- Файлы для правки добавляются явно: `/add C:\путь\файл`; читать можно через
  `/read-only C:\путь\файл`.
- История чата хранится в `%LOCALAPPDATA%\AiderMachine`.
- `-AutoYes` автоматически выполняет предложенные shell-команды — используйте осторожно,
  в этом режиме нет `/undo` и git-страховки.

## 7. Проверка после развёртывания

```powershell
# Проверка ClipMaker и наличия провайдеров
powershell -NoProfile -ExecutionPolicy Bypass -File C:\clipmayker\scripts\check.ps1

# Проверка, что роутер слушает порт
Test-NetConnection 127.0.0.1 -Port 4000
```

Для проверки самого интерфейса ClipMaker (нужен установленный PySide6 в его venv):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File C:\clipmayker\scripts\check.ps1 -WithUi
```

Если нужен GUI ClipMaker, установите его зависимости:

```powershell
Set-Location C:\clipmayker
.\setup.bat
```

## 8. Если что-то пошло не так

- **PowerShell блокирует скрипты** — запускайте через обход политики:
  `powershell -NoProfile -ExecutionPolicy Bypass -File .\launch-aider.ps1 ...`
- **Роутер не поднялся** — смотрите `C:\Users\Work\llm-router\router.out.log` и
  `router.err.log`, запустите вручную: `.\start-router.ps1`.
- **Порт 4000 занят** — укажите другой порт:
  `.\launch-aider.ps1 -Port 4001 -Workspace C:\Users\Work\aider-workspace\clipmayker`.
- **Aider просит git identity** — настройте один раз:
  ```powershell
  git config --global user.name "Ваше Имя"
  git config --global user.email "you@example.com"
  ```
- **Groq/OpenRouter отвечают 403** — проверьте прокси `127.0.0.1:10809` или задайте
  `LLM_ROUTER_PROXY` в `.env`.
- **Не работают ИИ-провайдеры внутри ClipMaker** — это отдельные ключи в Windows Credential
  Manager; введите их в настройках ClipMaker. `.env` роутера на них не влияет.

## 9. Короткая шпаргалка

```powershell
# Запуск проекта ClipMaker в Aider
cd C:\Users\Work\llm-router
.\launch-aider.ps1 -Workspace C:\Users\Work\aider-workspace\clipmayker

# Вся машина
.\launch-aider-machine.ps1 -AutoYes
.\launch-aider-machine.ps1 -Admin -AutoYes

# Проверка проекта
powershell -NoProfile -ExecutionPolicy Bypass -File C:\clipmayker\scripts\check.ps1

# Логи роутера
Get-Content .\router.err.log -Tail 50
Get-Content .\router.out.log -Tail 50
```
