# Dota 2 Team Intelligence

Аналитический контур для восьми отслеживаемых команд. Все восемь входят в исторический фильтр, форму/Elo, расписание и live-мониторинг.

## Состав команд

**Основной фокус (4):**
- Team Yandex
- Team Liquid
- Team Spirit
- PARIVISION

**Расширенный мониторинг (4):**
- 1win Team
- Aurora Gaming
- LGD Gaming
- GamerLegion

Четыре расширенные команды выбраны как ближайший следующий уровень в power ranking-превью DreamLeague Season 30 от 1 декабря 2026: 1win Team — #5, Aurora — #6, LGD — #7, GamerLegion — #8. Это редакционный рейтинг турнира, а не универсальная объективная сила и не прогноз матча: https://www.hotspawn.com/dota2/news/is-the-big-three-reign-over-dreamleague-season-30-power-rankings

Другие команды остаются соперниками и контекстом. Список и алиасы загружаются из `dota2/config/teams.json`; нормализация имён единая для истории и live-ленты.

## Возможности аналитики

- OpenDota professional matches, live feed и match details.
- PandaScore используется только для расписания/статуса серий.
- История карт, форма, Elo, team IDs, match IDs, player statistics, picks/bans и purchase logs после обработки реплея.
- Серии и карты хранятся как отдельные сущности.
- Отдельные признаки для свежести источника, задержки, полноты, неизвестных значений и качества связки.
- Отдельные снимки по фактическому игровому времени; пропущенные контрольные точки не восстанавливаются задним числом.
- Telegram принимает JSON/ZIP/CSV/TXT/MD и отправляет JSON/ZIP-отчёты.
- SQLite хранит пользователей, заявки, Telegram offset, fixtures, deduplication и snapshots.

## Источники и пределы

- OpenDota `/proMatches` — профессиональные карты, результаты, команды, серия/турнир и время.
- OpenDota `/live` — доступные live-поля: игровой таймер, счёт, net-worth lead, игроки и picks/bans.
- OpenDota `/matches/{match_id}` — post-match details и purchase logs после обработки реплея.
- PandaScore Fixtures — расписание/статус серий, не источник live-метрик и не источник вероятностей.
- Бесплатный PandaScore fixtures-план ограничен по запросам; обновление расписания выполняется раз в 5 минут.
- Если timestamp неизвестен, возраст данных остаётся UNKNOWN. Live-сигнал запрещён при возрасте или upstream delay более 60 секунд.
- Номер карты не придумывается. Если источник его не сообщает, `map_number=unknown`.
- PandaScore series ID и game ID не отождествляются автоматически с OpenDota match_id.
- Букмекерские источники, линии, коэффициенты, implied probabilities, CLV и bookmaker EV запрещены во всём проекте.

## ChatGPT thread bridge (no API key)

This bridge connects the GitHub collector, the ChatGPT scheduled monitor attached to the Dota analysis conversation, and Telegram delivery without an OpenAI API key.

### Data flow

1. The five-minute GitHub Actions collector publishes the latest successful evidence snapshot to branch `chatgpt-bridge-inbox`, file `bridge/latest.json`. The branch is force-updated as a rolling mailbox, so it contains only the latest snapshot rather than an ever-growing history.
2. The persistent Render worker polls OpenDota /live every 30 seconds while a tracked match is active. It keeps a stable first-observation anchor and confirms the same net-worth + kill direction 3–15 minutes later; it does not overwrite that anchor on every 30-second poll.
3. A confirmed live signal is explicit: BET: Team X — победитель текущей карты, with match ID, map number (or UNKNOWN), actual game minute, source age and reasons. The signal is sent only to approved Telegram users and deduplicated per recipient.
4. The GitHub Actions collector remains a five-minute best-effort fallback and publishes snapshots to the ChatGPT inbox. The separate ChatGPT monitor continues to read the inbox in its existing conversation context, compare it with the last outbox report, and perform deeper contextual analysis. Material GPT-authored reports continue through `chatgpt-bridge-outbox` and are delivered by the collector on a later five-minute run.

### Outbox JSON contract

- `status` must be `ready`; `empty` or `no_update` is never delivered.
- `analysis_id` must be unique for each material analysis.
- `source_snapshot_id` must identify the exact evidence snapshot used.
- `report_text` is plain text and is split safely under Telegram message limits.
- Reports are sent only to users whose Telegram account is approved in the existing access database.

### Important limitations and privacy

- The directional engine does not call OpenAI API. Pre-match series decisions use explicit descriptive evidence gates; the output must name the recommended team and series market. Live decisions are produced by the same deterministic rule engine in the persistent Render worker and GitHub Actions fallback.
- `BET` means a categorical team-and-market signal, not a calibrated win probability or proof of monetary value. The live screen requires a fresh feed (maximum 60 seconds old), at least 15:00 game time, aligned net-worth and kill advantages, and confirmation in two observations 3–15 minutes apart. Both live metrics come from the same OpenDota source, so they are not independent source confirmations.
- The ChatGPT scheduled monitor remains hourly on the current ChatGPT Go setup. It provides deeper contextual analysis, but the plan does not support event-triggered GitHub tasks. The five-minute rule engine is not a five-minute GPT analysis loop.
- External Dota data feeds (OpenDota and the existing PandaScore fixtures integration) are still used to obtain game data. This removes the paid OpenAI model/API dependency; it does not mean that no HTTP APIs are used at all.
- The repository is public. Both bridge branches and their match-analysis payloads are therefore public. Never put bot tokens, phone numbers, Telegram chat IDs, private user data, or other secrets in either branch.
- Bookmaker odds, lines, and market feeds are not used. Numeric win probabilities remain disabled until a model has been trained and validated on a time-separated dataset.
- Telegram Serverless is not required for this first report-delivery bridge. GitHub Actions sends the approved reports via the existing Telegram Bot API integration. Serverless can be added later for cloud-hosted command handling after Telegram grants access.

### Current bridge files

- Input: `chatgpt-bridge-inbox:bridge/latest.json`
- Output: `chatgpt-bridge-outbox:bridge/latest_analysis.json`
- Delivery implementation: `dota2/bridge_delivery.py`
- Collector workflow: `.github/workflows/dota2-five-minute.yml`

## Telegram: меню и кнопки

После авторизации команда `/start` или `/panel` открывает inline-панель:
- 📥 Получить снимок
- 📦 Пакет для ChatGPT
- 📅 Расписание
- 🩺 Статус системы
- 📊 Отслеживаемые команды
- Администратору дополнительно: заявки доступа, пользователи и админ-панель

Команды:
- `/start`, `/help`, `/panel` — меню.
- `/teams` — восемь команд, разделённых на основной и расширенный фокус.
- `/snapshot` или `/pull` — свежий JSON-снимок.
- `/bundle` — ZIP с последним снимком, prompt и свежими live/prematch/map files.
- `/last` — последний снимок.
- `/status` — состояние источников и решение.
- `/schedule` или `/fixtures` — расписание.
- `/sync` — ручное обновление PandaScore (администратор).
- `/match MATCH_ID` — post-match details карты.
- `/prompt` — инструкция для анализа JSON в ChatGPT.
- `/requests`, `/users` — управление пользователями (администратор).
- `/addfixture`, `/removefixture` — ручное управление сериями (администратор).

## Контактная авторизация

1. Пользователь открывает личный чат и отправляет `/start`.
2. Бот показывает системную кнопку Telegram «Подтвердить номер телефона».
3. Бот принимает только собственный контакт пользователя, где `contact.user_id == from.id`.
4. Совпадение с `BOOTSTRAP_ADMIN_PHONE` создаёт первичную роль admin.
5. Остальные получают статус pending; администратор разрешает/отклоняет запрос inline-кнопкой.
6. Администратор может блокировать/разблокировать обычных пользователей.

Это проверка номера, переданного Telegram через собственный контакт, а не SMS OTP от оператора.

## Постоянная работа Telegram и live-мониторинга

GitHub Actions — не постоянный сервер: cron запускает процесс примерно раз в 5 минут, может задерживать/пропускать запуск, а команды бота могут ждать следующего цикла. Для постоянной работы подготовлен отдельный Render Background Worker.

### Render worker

Blueprint находится в корне репозитория: `render.yaml`. Он создаёт Docker Background Worker на платном плане 0.5 CPU / 512 MB и SSD-диск 1 GB.

- `Dockerfile.dota2` запускает `python -m dota2.telegram_bot`.
- `run_bot()` держит Telegram long-polling и обрабатывает сообщения и callback-кнопки.
- `live_monitor_loop()` опрашивает OpenDota каждые 30 секунд во время активной игры и раз в 300 секунд в idle.
- Периодический полный snapshot / post-match sweep — раз в 300 секунд.
- PandaScore schedule refresh — раз в 300 секунд.
- SQLite, Telegram offset, fixtures, inbox и output-файлы размещаются под `/app/data` на постоянном диске.
- `/status` показывает timestamps heartbeat Telegram polling и live monitor; Telegram heartbeat обновляется при каждом успешном polling cycle, live heartbeat — не реже раза в минуту.
- Хранилище ограничено retention: до 288 последних snapshot-записей в SQLite и JSON-файлах, старые event/bundle файлы удаляются через 14 дней, старые sent-event rows — через 90 дней.
- На старте бот устанавливает команды Telegram и публикует inline-меню для уже авторизованных пользователей.
- Владелец Telegram `getUpdates` должен быть ровно один. Не запускай второй long-polling экземпляр с тем же токеном.

### Первичная настройка Render

1. Открой Render и создай Blueprint из репозитория `Pan1kajkeew/itl-engineer`, ветка `main`; Render прочитает `render.yaml`.
2. Заполни запрашиваемые секреты `TELEGRAM_BOT_TOKEN`, `BOOTSTRAP_ADMIN_PHONE`, `PANDASCORE_TOKEN`. Секреты GitHub не копируются в Render автоматически — у каждого провайдера свои secret store.
3. Проверь, что worker имеет статус Live, а persistent disk смонтирован в `/app/data`.
4. До старта worker задай в GitHub Settings → Secrets and variables → Actions → Variables переменную `TELEGRAM_UPDATES_MODE=render`. Она переключает GitHub collector в режим без Telegram polling и без дублирующих Telegram-уведомлений. После переключения Telegram updates должен обрабатывать только Render worker.
5. Напиши боту `/start` и повторно отправь собственный контакт, чтобы создать администратора в постоянной SQLite-базе Render. Старая SQLite GitHub Actions хранится отдельно в зашифрованном artifact и автоматически в Render не переносится.
6. После авторизации бот отправит inline-панель. Проверь `/teams`, `/status`, `/schedule`, кнопку «Получить снимок» и кнопку «Пакет для ChatGPT».

**Расходы Render:** текущий минимальный постоянно работающий compute plan указан как $7/месяц; SSD 1 GB — около $0.25/месяц. Итоговый счёт зависит от действующих тарифов, региона и использования. Бесплатный Render web service для этой задачи не подходит: он может засыпать после 15 минут без входящего трафика, а локальные файлы теряются при перезапуске/засыпании. Render background worker и persistent disk описаны в официальной документации:
- https://render.com/pricing
- https://render.com/docs/background-workers
- https://render.com/docs/disks

Создание Blueprint и конфигурация находятся в GitHub, но само создание Render-сервиса требует входа в аккаунт Render и подтверждения платного compute plan. Без авторизации в Render из этого чата нельзя утверждать, что внешний worker уже развёрнут.

## GitHub Actions: периодические снимки и резервный режим

- Workflow: `.github/workflows/dota2-five-minute.yml`.
- Cron: `2-59/5 * * * *` UTC.
- GitHub Actions восстанавливает/сохраняет зашифрованную SQLite-базу в artifact `dota2-runtime-state`.
- Пока переменная `TELEGRAM_UPDATES_MODE` отсутствует или равна `github-actions`, GitHub runner может обрабатывать Telegram updates сам (резервный режим).
- После запуска Render worker обязательно установить `TELEGRAM_UPDATES_MODE=render`, иначе два процесса могут конкурировать за Telegram `getUpdates`.
- GitHub Actions остаётся источником периодического snapshot/CI, но в режиме `render` не читает очередь Telegram и не дублирует live/prematch/postmatch уведомления.

## Telegram → ChatGPT inbox

Бот принимает .json, .zip, .csv, .txt и .md до 15 МБ. Для автоматической загрузки отчётов в GitHub требуется отдельный PRIVATE-репозиторий и fine-grained token с Contents: Read and write. Не загружай пользовательские файлы в публичный `itl-engineer`.

Telegram Bot API не умеет прикреплять файл к существующему диалогу ChatGPT автоматически. Рабочий сценарий: получить файл от бота, прикрепить его в ChatGPT или подключить отдельный private GitHub inbox.

## Аналитика и ограничения модели

- Форма и Elo — описательные показатели, а не вероятность победы в будущей игре.
- Серия BO3/BO5 и winner каждой карты оцениваются отдельно.
- После изменения состава форма сглаживается только при подтверждённой base frequency; сглаженное значение не называется вероятностью конкретной игры.
- После драфта учитываются player-hero comfort со shrinkage, lanes, синергия, counters, роли, tempo и scaling, когда доступны исходные данные.
- До temporal train/test, достаточной выборки, Brier/log loss и calibration report численные вероятности не выдаются.
- `NOT_CALIBRATED` блокирует численные вероятности, но не запрещает прозрачный категориальный BET, когда минимум два описательных игровых признака согласуются и качество данных достаточно. Каждый BET обязан назвать одну отслеживаемую команду и рынок; решения по карте и серии независимы.
- Букмекерские данные и коэффициенты исключены; EV/CLV не рассчитываются и не используются.

