# ClipMaker: правила для ИИ-агента

Этот файл читается Aider/OpenCode как инструкция по проекту. Следуй ему при любых правках.

## Что это за проект

ClipMaker — настольное приложение (Windows) для нарезки вертикальных роликов 9:16:
Whisper-субтитры, озвучка edge-tts, ИИ-подбор моментов, 3D-ролики и ИИ-видео.

Основные файлы:
- `editor.py` — главный GUI на **PySide6** (не PyQt6) и основная точка входа.
- `app.py` — ядро: конфиг, провайдеры ИИ, ключи, Whisper, TTS, ffmpeg, старый Tk-интерфейс.
- `make3d.py` — сценарии/рендер 3D-роликов и ИИ-видео, CLI (`--ai`, `--watch`).
- `vision.py` — разбор кадров для `--watch`.
- `batch.py` — пакетный запуск.
- `scripts/check.ps1` — быстрая проверка проекта для Aider (`--auto-test`).

## Окружение и проверки

- Python: `venv\Scripts\python.exe`, если есть; иначе `python` (3.12). В клоне для Aider `venv` может отсутствовать — это нормально.
- Быстрая проверка после правок:
  `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\check.ps1`
- Расширенная проверка UI (по желанию, не при каждом изменении):
  `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\check.ps1 -WithUi`
- Не запускай долгие GUI-сессии, рендер Blender или обработку видео ради проверки синтаксиса.
- Новые зависимости не добавляй без явной необходимости; если нужна — согласуй.

## Правила кода

- Сохраняй русскоязычные тексты интерфейса и сообщений, кодировку UTF-8.
- PowerShell-скрипты держи ASCII-only: PowerShell 5.1 читает UTF-8 без BOM как ANSI.
- Не хардкодь списки провайдеров в нескольких местах. Источник истины в `app.py`:
  `PROV_*`, `API_PROVIDERS`, `AI_ORDER`, `API_MODELS`, `CLI_PROVIDERS`, `CRED_TARGETS`,
  `KEY_HINTS`, `PING_URL`, `provider_chat`, `make_chat`, `ai_status`.
- При добавлении провайдера обновляй все эти структуры и проверяй `editor.py`/`make3d.py`.
- Ключи API хранятся в Windows Credential Manager (`save_api_key`/`load_api_key`) и
  `%LOCALAPPDATA%\ClipMaker`; никогда не записывай ключи в код, `.md`, логи или git.
- Не выводи секреты в консоль и не коммить `.env` или файлы с ключами.
- Следуй стилю окружающего кода; делай минимальные точечные изменения.
- Для Cloudflare ключ в одном поле имеет формат `account_id|API token`.

## Чего не трогать без явной просьбы

- `files (1)/` — локальная папка пользователя со старыми версиями.
- `venv/`, `.venv/`, `ffmpeg.exe`, `ffprobe.exe`, `files.zip`, `video/`, `downloads/`, `assets/`, `sources/`, `cartoons/`.
- Локальные `.aider*`, `.gitignore` (там могут быть пользовательские правила) и `%LOCALAPPDATA%\ClipMaker`.
- Не делай `git reset --hard`, `git clean`, `git checkout -- .`, не удаляй неотслеживаемые файлы.
- Не коммить и не пушь изменения без явной просьбы пользователя.

## Делегирование задач Aider через API (экономия токенов)

Самодостаточную задачу на 1–2 файла (много чтения/правок) можно поручить локальному Aider через LiteLLM-роутер. Aider сам читает код и обращается к API-провайдерам, а в основную сессию возвращаются только команда запуска, хвост лога и краткий итог. Aider может выполнять shell-команды, поэтому давай ему узкую задачу, явные файлы и запрет команд/коммитов.

1. Проверь роутер `127.0.0.1:4000`; если порт закрыт — запусти скрыто и подожди до 180 с:
   ```powershell
   function Test-AiderRouter {
       $c = New-Object System.Net.Sockets.TcpClient
       try {
           $ar = $c.BeginConnect('127.0.0.1', 4000, $null, $null)
           return ($ar.AsyncWaitHandle.WaitOne(300, $false) -and $c.Connected)
       } catch { return $false } finally { $c.Close() }
   }
   if (-not (Test-AiderRouter)) {
       $router = Join-Path $env:USERPROFILE 'llm-router'
       $p = Start-Process powershell.exe -WindowStyle Hidden -PassThru -ArgumentList @(
           '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $router 'start-router.ps1')
       ) -RedirectStandardOutput (Join-Path $router 'router.out.log') -RedirectStandardError (Join-Path $router 'router.err.log')
       $deadline = (Get-Date).AddSeconds(180)
       while ((Get-Date) -lt $deadline -and -not (Test-AiderRouter) -and -not $p.HasExited) {
           Start-Sleep -Milliseconds 1000
       }
       if (-not (Test-AiderRouter)) { throw "LiteLLM router не готов; смотрите $router\router.err.log" }
   }
   ```
2. Создай временный промт вне репозитория (например `%TEMP%\aider_task.md`): цель, конкретные файлы, требования и критерии проверки, запрет менять другие файлы, выполнять shell-команды, коммитить и выводить секреты.
3. Запусти Aider неинтерактивно из корня проекта, вывод перенаправь в лог (не выводи весь лог в сессию):
   ```powershell
   $router = Join-Path $env:USERPROFILE 'llm-router'
   $prompt = Join-Path $env:TEMP 'aider_task.md'
   $log = Join-Path $env:TEMP 'aider_task.log'
   & (Join-Path $router 'start-aider.ps1') -Workspace 'C:\clipmayker' -AiderArgs @(
       '--file', 'editor.py',
       '--message-file', $prompt,
       '--no-auto-lint', '--no-auto-test', '--no-restore-chat-history'
   ) *> $log
   "exit=$LASTEXITCODE"
   Get-Content -LiteralPath $log -Tail 25
   git diff --stat
   ```
   Если Aider ждёт подтверждения правки и не применяет её без `--yes-always`, добавь этот флаг только вместе с явным запретом shell-команд в промте и проверь diff вручную. Для machine-режима и незнакомых задач `--yes-always` не использовать.
4. Проверь `git diff`, запусти `scripts\check.ps1` (и точечный тест для UI), при необходимости исправь результат сам. Если роутер/API недоступны или Aider не справился — сделай задачу напрямую.
5. Не коммить и не пушь изменения Aider без явной просьбы пользователя. В `.env`, ключи и `files (1)/` Aider не показывать.

## Рабочий процесс

1. Сначала прочитай нужные файлы и пойми текущую реализацию.
2. Вноси правки небольшими diff-ами; не переписывай несвязанный код.
3. После правок запусти `scripts\check.ps1`; при изменении UI — `-WithUi`, если доступен PySide6.
4. Если проверка упала — исправь причину и повтори.
5. В ответе кратко перечисли изменённые файлы, результаты проверки и ограничения.

## Критерий готовности

- `scripts\check.ps1` завершается с кодом 0.
- Изменение действительно решает задачу и не ломает существующих провайдеров/сценарии.
- В репозиторий не попали секреты и локальные тяжёлые файлы.
