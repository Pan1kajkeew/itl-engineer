# Dota 2 Team Intelligence

Отдельный аналитический контур для Team Yandex и Team Liquid. Другие команды используются только как соперники и контекст.

## Возможности
- История профессиональных карт и текущая live-лента OpenDota.
- PandaScore Fixtures для автоматического расписания и статуса серий при наличии API token.
- Описательная форма, Elo, team IDs, match IDs, player statistics и purchase logs после обработки реплея OpenDota.
- Серии и отдельные карты — раздельные сущности.
- Telegram отправляет JSON-снимки, отдельные карты и ZIP-пакет для анализа в ChatGPT.
- SQLite хранит offset Telegram, deduplication и snapshots.

## Источники и пределы
- OpenDota /proMatches — профессиональные карты, результаты, команды, серия/турнир и время.
- OpenDota /live — доступные live-поля: игровой таймер, счёт, net-worth lead, игроки и picks/bans.
- OpenDota /matches/{match_id} — post-match details и purchase logs после обработки реплея.
- PandaScore Fixtures — только расписание/статус серий. Бесплатный fixtures-план ограничен 1000 REST-запросами в час. Мы используем не более двух страниц на двух endpoints раз в 30 секунд: до ~480 запросов/час при одном процессе.
- PandaScore free fixtures не гарантирует detailed per-game data или live frames Dota 2. Система не использует платные PandaScore game/live endpoints.
- Неизвестный timestamp означает UNKNOWN; возраст данных неизвестен, а не 0. Если live-источник старше 60 секунд или сообщает задержку более 60 секунд, live signal запрещён.
- Номер карты не придумывается. Если источник его не сообщает, map_number остаётся unknown.
- PandaScore series ID и game ID не отождествляются автоматически с OpenDota match_id. Серия и карта не смешиваются.
- Букмекерские источники, линии, коэффициенты, implied probabilities, CLV и bookmaker EV запрещены.

## Telegram-команды
- /start, /help — справка.
- /id — показать numeric chat ID при настройке.
- /snapshot или /pull — собрать и отправить полный JSON-снимок.
- /bundle — ZIP с последним снимком, инструкцией анализа и свежими live/prematch/map files. Токены и SQLite в пакет не попадают.
- /last — повторно отправить последний полный JSON.
- /status — состояние источников и решения.
- /match MATCH_ID — отдельный файл post-match details по карте.
- /prompt — отправить инструкцию анализа для ChatGPT.
- /fixtures — список будущих серий.
- /sync — вручную обновить расписание PandaScore.
- /addfixture TEAM1|TEAM2|YYYY-MM-DDTHH:MM:SSZ|BO3|SOURCE|URL — добавить ручную серию.
- /removefixture ID — удалить fixture.

## Тайминги
- PandaScore fixture sync: каждые 30 секунд. Один процесс, 2 endpoints, до 2 pages each ~= 480 requests/hour.
- Предматчевые series checkpoints: T−15, T−5, T0, окно ±30 секунд.
- OpenDota /live: каждые 30 секунд в активном окне (от 15 минут до планового начала до 6 часов после); вне активного окна — каждые 300 секунд.
- Game-clock checkpoints: 0, 10, 15, 20, 29, 33, 40, 45, 50, 60 минут. Отправка только при известном свежем timestamp, lag не более 60 секунд; пропущенные точки не восстанавливаются задним числом.
- Предматчевые точки для отдельной карты создаются только если поставщик реально сообщил game ID и begin_at. Фактическое начало следующей карты не выводится из start time серии.
- Строгий тайминг зависит от непрерывно работающего процесса на VPS. GitHub Actions/Codespaces/Android sleep не подходят как гарантированный live scheduler.

## Аналитика и решения
- Форма и Elo — описательные показатели, а не вероятности будущей игры.
- Пока модель не прошла temporal holdout, Brier/log-loss и calibration report, автоматическое решение остаётся NO_PICK для серии и карты.
- Даже валидированная вероятность не доказывает финансовую ценность без цены/коэффициента. Поскольку букмекерские данные запрещены, система не рассчитывает EV и не утверждает, что денежная ставка выгодна.
- После получения JSON/ZIP прикрепите файл в ChatGPT. Telegram-бот не передаёт файл в текущий чат автоматически.
- Анализ должен отдельно описывать серию и карту, freshness, состав, патч, opponent, draft и игровые метрики, объясняя причины выводов.

## VPS: Docker Compose
1. Создать Telegram-бота через @BotFather.
2. Клонировать репозиторий на VPS и перейти на feature/dota2-intelligence-bootstrap.
3. Выполнить cp .env.example .env, заполнить TELEGRAM_BOT_TOKEN и (для автоматического расписания) PANDASCORE_TOKEN. Токены не отправлять в ChatGPT и не коммитить.
4. Запустить bash scripts/deploy_dota2_vps.sh. Скрипт проверит Docker/.env, соберёт контейнер, запустит сервис и покажет логи.
5. Написать боту /start. Он покажет numeric chat ID. Добавить ID в TELEGRAM_ALLOWED_CHAT_IDS и выполнить docker compose up -d --force-recreate.
6. Проверить /status, затем /sync и /pull. Команда /bundle отдаёт архив для загрузки в ChatGPT.

## VPS: systemd без Docker
Для Linux-хоста с Python 3.11+ и systemd настроить .env, затем выполнить:
sudo bash scripts/deploy_dota2_systemd.sh

## Termux
Нужны Python и Git. Настроить .env и выполнить bash scripts/run_dota2_bot.sh. Отключить оптимизацию батареи и использовать wake lock. Android может остановить долгоживущий процесс; для строгого расписания предпочтителен VPS с Docker Compose или systemd.

## Текущая готовность модели
Доступны описательная форма/Elo и post-match detail features. Полноценная live win-probability model не обучена и не откалибрована. Поэтому автоматический сигнал — NO_PICK, пока не появится достаточная выборка и честная проверка качества.
