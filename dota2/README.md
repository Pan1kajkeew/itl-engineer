# Dota 2 Team Intelligence

Отдельный аналитический контур для Team Yandex и Team Liquid. Другие команды используются только как соперники и контекст.

## Что делает система
- Собирает историю профессиональных карт и текущую live-ленту из OpenDota.
- Считает описательную форму на последних 20 картах и описательный Elo.
- Хранит series fixtures отдельно от map records.
- Отправляет JSON-снимки в Telegram по запросу и контрольные файлы по игровым таймингам.
- Получает post-match match details по конкретному ID, включая purchase logs, если реплей уже обработан.
- Сохраняет snapshots и deduplication state в SQLite и JSON.

## Источники и ограничения
- OpenDota /proMatches — профессиональные карты, результаты, команды, серия/турнир, время.
- OpenDota /live — текущие live-состояния, игровой таймер, счёт, net-worth lead и доступные поля игроков.
- OpenDota /matches/{match_id} — post-match details и purchase logs после обработки реплея.
- PandaScore /dota2/matches/upcoming и /running — расписание серий, формат BO, статусы, переносы, series ID и отдельные game ID/position для карт, когда провайдер их публикует. Нужен отдельный API token; это esports data provider, не букмекер.
- Live /live не предоставляет гарантированную потоковую историю покупок предметов.
- Live endpoint может не вернуть названия команд в строке матча; сборщик сопоставляет team ID с именами из proMatches.
- Если timestamp неизвестен, возраст данных считается UNKNOWN. Если источник старше 60 секунд или сообщает задержку более 60 секунд, live signal запрещён.
- Номер карты не придумывается: если источник не сообщает его, значение map_number остаётся null/unknown.
- OpenDota /live может содержать не только турнирные матчи; система фильтрует Team Yandex и Team Liquid по известному team ID/имени.
- Будущее расписание не публикуется OpenDota /proMatches. Fixtures автоматически синхронизируются из PandaScore при наличии PANDASCORE_TOKEN; ручной ввод остаётся резервом. API-запись содержит внешний match ID, scheduled_at/begin_at, формат серии и reschedule status. Если PandaScore недоступен или токен не задан, система не выдумывает расписание и сохраняет ручные fixtures.
- PandaScore используется только как дополнительный источник расписания и статуса серий; игровой live/statistics pipeline остаётся на OpenDota. План PandaScore Fixtures доступен бесплатно; у него есть лимит запросов, поэтому расписание обновляется раз в 10 минут, а не при каждом 5-секундном цикле бота. Букмекерские источники, линии, коэффициенты, implied probabilities, CLV и bookmaker EV запрещены.

## Telegram-команды
- /start, /help — справка.
- /id — показать numeric chat ID при настройке.
- /snapshot или /pull — собрать полный JSON и отправить файл.
- /last — повторно отправить последний полный JSON.
- /status — состояние источников и решение.
- /match MATCH_ID — отдельный файл post-match details по карте из последнего снимка.
- /prompt — отправить текст инструкции для загрузки JSON в ChatGPT.
- /fixtures — показать fixtures.
- /sync — вручную обновить расписание из PandaScore.
- /addfixture TEAM1|TEAM2|YYYY-MM-DDTHH:MM:SSZ|BO3|SOURCE|URL — добавить серию.
- /removefixture ID — удалить fixture.

## Жёсткие контрольные точки
Перед серией: T−15, T−5 и T0. Проверка расписания выполняется локально каждые 5 секунд. Это не гарантирует точность старта матча: если турнир перенёс время, fixture нужно обновить. Время серии хранится в UTC. Для T0 допускается окно ±30 секунд.

Внутри карты: 0, 10, 15, 20, 29, 33, 40, 45, 50 и 60 минут игрового таймера. Live API опрашивается каждые 30 секунд в активном окне (от 15 минут до начала до 6 часов после начала), а вне активного окна — каждые 300 секунд. Снимок отправляется только если точка наблюдена с задержкой не более 60 секунд, timestamp известен и источник свежий. Пропущенные точки не отправляются задним числом.

map_id — OpenDota match ID конкретной карты. series_fixture_id — отдельная fixture записи серии. PandaScore series ID и game ID сохраняются отдельно; они не отождествляются автоматически с OpenDota match_id. Номер карты берётся только из явного game position/number; иначе остаётся unknown.

## Аналитика и решение
- Форма — описательная частота побед в последнем окне, не вероятность будущей игры.
- Elo — описательный рейтинг, не откалиброванная вероятность.
- До temporal holdout, Brier/log-loss и calibration report автоматическое решение остаётся NO_PICK для серии и карты.
- После получения JSON прикрепите его в ChatGPT вместе с текстом из /prompt. Файл сам по себе не передаётся в текущий чат автоматически.
- Результат анализа должен отдельно описывать серию и карту, freshness, состав, патч, opponent, draft и игровые метрики, с объяснением причин.

## Установка на VPS через Docker
1. Создать Telegram-бота у @BotFather.
2. На VPS клонировать репозиторий и перейти на feature/dota2-intelligence-bootstrap.
3. Скопировать конфигурацию: cp .env.example .env, затем отредактировать .env.
4. Указать TELEGRAM_BOT_TOKEN и (для автоматического расписания) PANDASCORE_TOKEN. Не отправляйте токены в ChatGPT и не коммитьте .env.
5. Запустить docker compose up -d --build и проверить docker compose logs -f.
6. Написать боту /start. Он покажет numeric chat ID. Добавить его в TELEGRAM_ALLOWED_CHAT_IDS, затем выполнить docker compose up -d --force-recreate.
7. Добавить подтверждённую серию, например:
/addfixture Team Yandex|Opponent|2026-12-03T16:00:00Z|BO3|Tournament site|https://example.com/schedule

## Termux
Нужны Python и Git. Запуск: cp .env.example .env, настроить .env, затем bash scripts/run_dota2_bot.sh.
Отключите для Termux оптимизацию батареи и используйте wake lock. Android может остановить долгоживущий процесс; для надёжной работы расписания предпочтителен VPS с systemd или Docker Compose.

## Текущая готовность модели
Доступны описательная форма/Elo и post-match detail features. Полноценная live win-probability model не обучена и не откалибрована. Поэтому автоматический сигнал — NO_PICK, пока не появится достаточная выборка и честная проверка качества.
