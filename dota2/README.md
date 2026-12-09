# Dota2ty — Dota 2 Team Intelligence

Dota2ty — единая система сбора и аналитики профессиональной Dota 2. Этот документ описывает работающий runtime-контур; подтверждённые составы когорт, состояние моделей и происхождение исторических данных ведутся отдельно в [PROJECT_BASELINE.md](PROJECT_BASELINE.md).

## Слои команд и когорт

Важно различать четыре независимых списка:

1. **Owner-selected Top-10** — десять команд и исходные Team ID из переданного seed workbook. Это целевая когорта владельца проекта; её нельзя подменять автоматическим рейтингом.
2. **Runtime aliases (8 групп)** — статический список имён и псевдонимов в `config/teams.json`. Он используется текущим кодом для распознавания команд и пока не равен owner-selected Top-10.
3. **Dynamic OpenDota Top-150** — оперативный каталог команд из OpenDota; это рейтинг провайдера и не отдельная обучающая когорта.
4. **Historical calibration Top-10** — автоматически выбранная когорта конкретного исторического backfill. В проверенном Actions artifact она отличается от owner-selected Top-10.

Исходный owner-selected Top-10, список фактической runtime-конфигурации и состав исторического calibration artifact сверяйте по [PROJECT_BASELINE.md](PROJECT_BASELINE.md). Не изменяйте Team ID или ранги без подтверждённого источника и интервалов валидности.

### Runtime aliases (8 групп)

- Team Yandex
- Team Liquid
- Team Spirit
- PARIVISION
- 1win Team
- Aurora Gaming
- LGD Gaming
- GamerLegion

**Dynamic layer:** до 150 записей из OpenDota `/teams`, сортировка по рейтингу OpenDota и обновление кэша не чаще одного раза в 12 часов. Это рейтинг источника, а не утверждение о мировом Top 150 и не вероятность победы.

Команды с последней картой старше 180 дней помечаются INACTIVE; неизвестная дата — UNKNOWN. Они остаются в историческом справочнике, но не получают автоматического допуска к ставке. При ошибке OpenDota используется последний успешный кэш; если его нет, остаётся статический список runtime aliases.
## Возможности аналитики

- OpenDota professional matches, live feed и match details.
- PandaScore используется только для расписания/статуса серий.
- История карт, форма, Elo, team IDs, match IDs, player statistics, picks/bans и purchase logs после обработки реплея.
- Серии и карты хранятся как отдельные сущности.
- Отдельные признаки для свежести источника, задержки, полноты, неизвестных значений и качества связки.
- Отдельные снимки по фактическому игровому времени; пропущенные контрольные точки не восстанавливаются задним числом.
- Telegram принимает JSON/ZIP/CSV/TXT/MD и отправляет JSON/ZIP-отчёты.
- SQLite хранит пользователей, заявки, Telegram offset, fixtures, deduplication и snapshots.

## Диагностика расписания

Текущая проверенная история scheduled events, фактические интервалы, возраст последнего snapshot и оставшиеся критерии приёмки описаны в [SCHEDULER_HEALTH.md](SCHEDULER_HEALTH.md). Кодовая диагностика вычисляет FRESH/STALE/UNKNOWN независимо от статуса ответа OpenDota; ручные и push-запуски не обновляют отметку успешного cron.

Telegram `/status` получает authoritative scheduler heartbeat из GitHub Actions Workflow Runs API (workflow ID `439535751`), а не из Render-local SQLite: у GitHub runner и Render разные persistent volumes. Для публичного репозитория запрос чтения не требует токена; при наличии `GITHUB_TOKEN` он передаётся для более высокого API rate limit. Результат кешируется в памяти на 30 секунд и freshness пересчитывается при каждом запросе. Если GitHub API недоступен или ответ некорректен, scheduler status обязан быть `UNKNOWN`, а не доверять локальному snapshot. Настройки: `DOTA2_SCHEDULER_REPOSITORY`, `DOTA2_SCHEDULER_WORKFLOW_ID`, `DOTA2_SCHEDULER_CACHE_SECONDS`, `DOTA2_SCHEDULER_API_TIMEOUT_SECONDS`.

## Источники и пределы

- OpenDota `/proMatches` — профессиональные карты, результаты, команды, серия/турнир и время.
- OpenDota `/live` — доступные live-поля: игровой таймер, счёт, net-worth lead, игроки и picks/bans.
- OpenDota `/matches/{match_id}` — post-match details и purchase logs после обработки реплея.
- PandaScore Fixtures — расписание/статус серий, не источник live-метрик и не источник вероятностей.
- Бесплатный PandaScore fixtures-план ограничен по запросам; обновление расписания выполняется раз в 5 минут.
- Если timestamp неизвестен, возраст данных остаётся UNKNOWN. Live-сигнал запрещён при возрасте или upstream delay более 60 секунд.
- Номер карты не придумывается. Если источник его не сообщает, `map_number=unknown`.
- PandaScore series ID и game ID не отождествляются автоматически с OpenDota match_id.
- Букмекерские источники, линии, коэффициенты и рыночные вероятности полностью запрещены в сборе, анализе, отчётах, benchmark и калибровке.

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
- Bookmaker sources are disabled and prohibited across collection, reporting, benchmarking, training and calibration. Dota2ty has no bookmaker integration or odds-comparison helper. Bookmaker lines, decimal odds, market probabilities and derived pricing metrics are excluded from collection, analysis, training and reports.
- Numeric win probabilities for BO3/BO5 series and live in-game state remain disabled until each corresponding model is trained and validated on a time-separated dataset. The pooled single-map pre-match baseline is calibrated separately and does not certify series, draft, live or individual-team models.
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
- `/teams` — закреплённый фокус и динамический OpenDota Top 150.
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
- `NOT_CALIBRATED` блокирует численные вероятности и любой actionable BET. До калибровки допускается только предварительный кандидат с итогом WAIT; решения по карте и серии независимы.
- Букмекерские данные и коэффициенты исключены; EV/CLV не рассчитываются и не используются.


## Top 150: пределы покрытия

- OpenDota /teams обновляется раз в 12 часов; в кэш сохраняется 150 команд по рейтингу источника.
- В каждом snapshot есть top_150_teams, team_universe и source_health.OpenDotaTeams.
- Основная карта-история всё ещё зависит от доступной выдачи /proMatches (в текущем сборщике — максимум 1000 записей). Наличие команды в каталоге не означает, что для неё уже есть 6/10/20 подходящих карт.
- Post-match details и purchase logs остаются лимитированными (до 8 запросов за snapshot); приоритет — участники предстоящих fixtures, затем до 3 активных Top-150 команд по ротации, затем закреплённые команды. Это постепенно расширяет глубокое покрытие без 150 запросов каждые 5 минут.
- Для полноценного набора Top 150 нужна накопительная история и точечный догруз матчей участников подтверждённых upcoming fixtures. Не делаем 150 запросов каждые 5 минут.
- Команды с малым sample сохраняются, но получают WAIT с указанием конкретного кандидата и недостающих данных.

## Формула анализа и допуска к ставке

Предматчевая модель должна рассчитывать вероятность через логистическую функцию над признаками, доступными на момент прогноза:

z = β0 + β1·ΔElo + β2·ΔForm + β3·Roster + β4·Draft + β5·Patch + β6·TournamentContext

P(A wins map) = 1 / (1 + exp(-z))

Коэффициенты β подбираются только на тренировочной части хронологической выборки; они не задаются вручную как «готовая» вероятность. Elo обновляется по результату и ожидаемому исходу:

E_A = 1 / (1 + 10^(-(R_A - R_B)/400))
R'_A = R_A + K·(S_A - E_A)

Форма рассчитывается с временным затуханием и сглаживанием:
Form_A = (Σ w_i·y_i + α·μ) / (Σ w_i + α), где w_i = exp(-ln(2)·age_i/half_life).

Значения half-life и сглаживания подбираются на train/validation, а не на тесте. Драфт учитывает патч, сторону, роли, комфорт игрока на герое, синергию и counters, но только при достаточном числе матчей. Состав и stand-in влияют прежде всего на рейтинг и неопределённость. Постматчевые покупки, итоговый GPM/XPM и duration не попадают в pre-match features.

Для BO3/BO5 предпочтительна отдельная серия-модель. На раннем baseline допустимо вычислять серию из вероятности карты при допущении одинаковой независимой вероятности карт, но это допущение явно маркируется и не заменяет series-level обучение.

**Проверка модели:** chronological split с группировкой по серии; на каждой дате признаки строятся строго из прошлого. Обязательные метрики — log loss, Brier score, calibration curve/slope; ROC-AUC и accuracy вторичны. Последний временной отрезок остаётся нетронутым test set. Никакой случайный split, который допускает будущие карты в train относительно тестовых матчей, не считается достаточным.

**Проверенный статус (2026-12-07):** pooled global single-map pre-match baseline имеет статус `CALIBRATED` после chronological 70/15/15 split (201 165 примеров; holdout 30 186; Brier 0.241840; Log Loss 0.676365; ECE 0.015161). Это одна общая модель карты с диагностикой Top-10, а не индивидуальные team calibrators. Series BO3/BO5 model остаётся `COLLECTING_PLAYER_HISTORY` (0 пригодных примеров на последнем snapshot), live-state model — `NOT_CALIBRATED`. Численные вероятности серии и live остаются заблокированы; map baseline разрешён только как предматчевая оценка exact/fresh map ID с подтверждёнными сторонами и достаточной историей, а не как live win probability. Решение BET/WAIT/SKIP проходит отдельные gates.

## Запрет букмекерских данных

Dota2ty не собирает, не запрашивает, не принимает вручную и не отображает букмекерские линии, коэффициенты или рыночные вероятности. Не рассчитываются implied/no-vig probability, overround, edge, EV, CLV или ROI. Эти сведения не используются для формирования игрового вывода, обучения, калибровки или отчётности. В проекте отсутствует поддерживаемый модуль сравнения букмекерских коэффициентов. Букмекерские источники и расчёты рыночных вероятностей исключены из Dota2ty.


## Calibration audit and per-team coverage

The map-winner baseline is one pooled model trained across the available professional-match universe; it is **not 10 separately fitted team models**. The current historical Top-10 teams are listed in `team_coverage` with their lookback history count, final holdout appearances, and a per-team diagnostic when at least 30 holdout maps exist. This threshold only enables a diagnostic; it does not create an individual team calibrator or guarantee team-level reliability.

Platt regularization is selected using expanding chronological folds inside the calibration window. The final holdout is not used to select the regularization parameter. The holdout calibration slope/intercept diagnostic is unregularized: an L2 penalty would shrink its fitted logit slope toward zero and distort the standard diagnostic, whose ideal values are slope 1 and intercept 0.

`CALIBRATED` applies only to the pooled **single-map Radiant/Dire baseline** after all global holdout gates pass. It does not certify 10 independent team models, series BO3/BO5 probabilities, draft predictions, or live in-game probabilities. Those require separate, correctly mapped historical labels and features. Teams with insufficient holdout history remain `INSUFFICIENT_TEAM_HOLDOUT` or `NO_HOLDOUT_OBSERVATIONS` and must not be presented as individually calibrated.

No bookmaker data is collected, benchmarked, reported, trained on or used for calibration.


## Active Top-150 roster selection

The operational Top-150 directory is ranked by OpenDota rating **after** filtering to teams whose `last_match_time` is within the 180-day activity window. Duplicate display identities are collapsed, preferring the most recently active OpenDota team ID. If fewer than 150 teams qualify, the directory reports the actual smaller count instead of filling the list with inactive historical teams. The archived all-time `/teams` ranking is not treated as an active opponent universe.


The five-minute GitHub runner compares its restored calibration report with the newest `dota2-historical-calibration` Actions artifact. A newer archived historical fit replaces an older runtime copy; a newer runtime incremental refit is never rolled back to an older archive. The report stores the source artifact ID and creation timestamp to avoid repeatedly downloading the same artifact.


## Calibrated pre-match map baseline output

The collector exposes `map_probability_forecasts` only for an OpenDota live record with an exact `match_id`, confirmed Radiant/Dire team names, fresh source age within the configured limit, and sufficient history for both teams. The output is a **pre-match team-form baseline**, not a live in-game probability: it does not use the current draft, kill score, net worth, game clock, or other in-game state. It is context only (`decision=WAIT`, `bet_allowed=false`). A separate validated live-state model is still required before in-play probability or a live `BET` signal can be enabled. Series BO3/BO5 forecasts also remain uncalibrated and are not derived from map probabilities.


## Full professional-match history and historical Top-10 universe

The historical backfill does not depend on the current `/teams` directory row limit. It walks the OpenDota `/proMatches` cursor (`less_than_match_id`, up to 100 maps per page) from the earliest supported timestamp until the provider's history feed is exhausted, subject to a hard ceiling of 5,000 pages (up to 500,000 raw rows). The model's training lookback is configured to 7,300 days, with 180 days of pre-window warm-up. Maps are normalized and deduplicated by match ID; contradictory identities/results are discarded. The current `/teams` directory only enriches IDs/metadata for teams already present in the history and cannot inject a directory-only team into the historical Top-10.

The historical Top-10 is selected from teams that appeared in the professional-match feed during the trailing 365 days. Their ranking uses walk-forward Elo calculated from the deepest collected history; the report distinguishes teams active in the trailing 180 days from teams last seen earlier in the trailing 365 days. Every backfill rebuilds the Top-10, allowing current contenders to enter. The report records page count, raw rows, unique maps, conflicts, cursor stop reason, history completeness, team count, activity counts, and holdout coverage.

**Completeness is a release gate.** A successful short/empty final page marks the provider cursor as exhausted and the available history as complete. Reaching the 5,000-page cap, an upstream failure, or an invalid/non-decreasing cursor leaves history incomplete and blocks numeric model probabilities, even when sample metrics otherwise pass.

The trained map model remains one pooled model over the professional-match universe, with separate Top-10 holdout diagnostics; it is not 10 independent team models. Per-team holdout diagnostics are reported separately; teams without sufficient holdout observations are not described as individually calibrated. Series BO3/BO5 and live in-game probability models remain separate and uncalibrated.


Platt L2 selection uses an expanded grid down to an unregularized candidate. Expanding chronological cross-validation selects the lowest pooled out-of-fold Log Loss; stronger shrinkage is preferred only when candidates are within 1e-6 Log Loss, not a broad 0.001 tolerance. The final holdout is not involved in penalty selection.

The dedicated historical-calibration workflow has a 240-minute timeout and a 5,000-page hard ceiling. The five-minute live collector does not perform historical backfills: long-running pagination and model fitting are isolated in the dedicated workflow so they cannot interrupt live polling.


## Историческая модель победителя серии

Отдельный контур исторической модели BO3/BO5 описан в [SERIES_MODEL.md](SERIES_MODEL.md). Он загружает состав первой карты каждой завершённой серии по явному series ID, собирает историю игроков, ранговые снимки, роли/позиции, наблюдаемые переходы между командами, стабильность пятёрки и сыгранность. Дополнительный backfill ограничен четырьмя деталями карты за цикл GitHub Actions; уже загруженные данные хранятся в зашифрованном runtime artifact.

Текущая модель не приравнивает rank_tier к MMR. Точное значение MMR используется только при наличии явно возвращённого числового поля и достоверного времени наблюдения. Позиции, выведенные из lane/GPM, помечаются как inferred и отделяются от прямых position-полей. Неизвестные значения остаются неизвестными.

Одна completed series = один обучающий пример. Статистика первой карты не попадает в признаки той же серии: она становится историей игрока только для последующих серий. Численные вероятности победителя серии блокируются до прохождения хронологической калибровки и контрольных метрик. Букмекерские данные не используются.


## Versioned API and dashboard

The read-only API service is declared in the root `render.yaml` as `dota2ty-api`. It reads the canonical public snapshot from `chatgpt-bridge-inbox:bridge/latest.json`; it does not read a second database or recompute model decisions.

- `/health` — process health for the Render health check.
- `/dashboard` — mobile-friendly dashboard.
- `/openapi.json` — versioned OpenAPI description.
- `/api/v1/health` — API and snapshot health.
- `/api/v1/freshness` — snapshot freshness, GitHub Actions schedule health, and runtime worker health as separate fields.
- `/api/v1/snapshot` — exact canonical snapshot.
- `/api/v1/teams` — tracked, provider and historical team cohorts.
- `/api/v1/players` — player identities keyed by OpenDota account ID, with per-match observations and purchase logs.
- `/api/v1/rosters` — observed five-player lineups per match, with side, account IDs and provenance; not a current-roster claim.
- `/api/v1/series` — fixtures and series.
- `/api/v1/matches` — live games, maps and post-match details.
- `/api/v1/decisions` — existing decision output and model status; the API does not calculate new probabilities.
- `/api/v1/quality` — source, calibration and data-quality diagnostics.

Data freshness is computed from `captured_at_utc`; scheduler cadence remains a separate status from `scheduler_health`. Missing or invalid timestamps are `UNKNOWN`, not `FRESH`. If the snapshot source is unavailable, data endpoints return 503 with `UNKNOWN`; `/health` still reports whether the HTTP process is alive.

The API exposes the same canonical snapshot fields used by the collector and Telegram status path. The Render API service is read-only and requires no bot token or provider credentials. Player identity is merged only by stable account ID; missing IDs remain unresolved. `lane_role` and `is_roaming` are exposed as source evidence and are not promoted to verified player positions.


### Render runtime cadence and restart proof

The Render Background Worker is designed to be the persistent five-minute runtime owner. The service must be deployed and verified in the Render workspace before this design is considered active. When deployed, its live monitor runs a periodic snapshot loop using `DOTA2_SNAPSHOT_INTERVAL_SECONDS=300`; this is distinct from GitHub Actions scheduled events, which remain best-effort backup/diagnostics.

- The worker records a durable boot ID, start counter, last successful snapshot ID/time, and Telegram poller heartbeat in the SQLite database on the persistent `/app/data` disk.
- Each periodic snapshot carries a `runtime_health` object and is republished to `chatgpt-bridge-inbox:bridge/latest.json` when `DOTA2_BRIDGE_PUBLISH_ENABLED=true`.
- The Render worker needs a GitHub token with repository Contents: Read and write permission in its `GITHUB_TOKEN` environment variable. Configure it as a Render secret; never commit it.
- After Render is confirmed Live, set the GitHub Actions repository variable `TELEGRAM_UPDATES_MODE=render`. The Actions collector then disables its `getUpdates` polling and skips snapshot publishing, preventing a second Telegram poller and a competing bridge writer.
- Do not set that GitHub variable before the Render worker is Live and verified; otherwise Telegram command polling would be disabled without a confirmed replacement owner.
- A restart is considered proven only after a new boot ID appears with an incremented start counter and `restart_recovery=PERSISTED_STATE_RESTORED`, referencing the previous persisted snapshot. A CI run or a single artifact upload is not restart proof.
