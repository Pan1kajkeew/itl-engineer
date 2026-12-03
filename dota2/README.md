# Dota 2 Team Intelligence

Отдельный аналитический контур для Team Yandex и Team Liquid.

## Источники

- **OpenDota `/proMatches`** — профессиональные карты, результаты и турнирные метаданные.
- **OpenDota `/live`** — текущие live games, игровой таймер, счёт, net-worth lead, player/hero identifiers и source freshness.
- PandaScore не используется в betting-related сценарии. Не вставляйте его token в этот проект: его актуальные условия ограничивают odds-related использование и передачу raw data.
- **Будущее расписание серий** — вручную подтверждённые fixtures с датой, форматом, названием источника и ссылкой. Бот не выдумывает время матча или отдельной карты.

Букмекерские источники запрещены: коэффициенты, линии, букмекерские вероятности, CLV и рыночные сигналы не собираются.

## Telegram

Бот работает через long polling без сторонних Python-пакетов. Он формирует JSON по командам `/snapshot` и `/pull`, а live-worker отправляет отдельные JSON checkpoint-файлы для текущих карт.

Команды:
- `/start`, `/help` — инструкция.
- `/id` — показать ваш numeric chat ID при первичной настройке.
- `/snapshot`, `/pull` — собрать и отправить JSON-файл.
- `/last` — отправить последний файл.
- `/status` — состояние источников.
- `/fixtures` — ближайшие подтверждённые вручную серии.
- `/addfixture TEAM1|TEAM2|YYYY-MM-DDTHH:MM:SSZ|BO3|SOURCE|URL` — добавить fixture с источником.
- `/removefixture ID` — удалить fixture.

## Переменные окружения

Скопируйте `.env.example` в `.env`:
- `TELEGRAM_BOT_TOKEN` — token от BotFather.
- `TELEGRAM_ALLOWED_CHAT_IDS` — ваш numeric Telegram chat ID через запятую.
- `OPENDOTA_API_KEY` — необязательный ключ OpenDota для повышенных лимитов.
- `LIVE_POLL_SECONDS` — по умолчанию 60 секунд, чтобы беречь бесплатный API и учитывать кэш источника.
- `SOURCE_STALE_SECONDS` — по умолчанию 60 секунд.

## Запуск

```bash
cp .env.example .env
# заполните .env
bash scripts/run_dota2_bot.sh
```

Процесс должен оставаться запущенным. Для Android/Termux исключите Termux из оптимизации батареи и используйте wake lock. Для постоянной работы предпочтительнее VPS + systemd.

## Тайминг карт

- `scheduled_start_utc` — время серии из fixture-ссылки.
- `map_id` — фактический OpenDota match ID отдельной карты.
- `game_time_seconds` — игровой таймер live endpoint.
- `observed_at_utc` — момент получения ответа.
- `source_updated_at` и `data_age_seconds` — рассчитываются по upstream timestamp, а не времени загрузки HTTP.
- Номер карты остаётся неизвестным, если источник не сообщает series score/номер карты. Он не выводится из предположений.
- Checkpoints: 0, 10, 15, 20, 29, 33, 40, 45, 50, 60 минут. Файл отправляется, если capture lag не превышает 60 секунд и source status свежий.

OpenDota live endpoint не предоставляет live K/D/A и полную историю покупок предметов. Подробные item purchase logs и picks/bans доступны через post-match match details, если replay уже обработан; для live-покупок нужен иной допущенный источник.

## Модель и решение

В JSON входят форма и описательный Elo по доступной исторической выборке. Это не откалиброванные вероятности. До temporal holdout, Brier/log loss и calibration audit решение остаётся `NO_PICK`. После загрузки JSON в ChatGPT анализ может объяснить игровой lean и причины WAIT/PASS, но не гарантирует выигрыш.
