# Dota 2 Team Intelligence

Отдельный аналитический контур для Team Yandex и Team Liquid.

## Источники и правила
- OpenDota `/proMatches`: история профессиональных карт.
- OpenDota `/live`: текущие live games, игровой таймер, счёт, net-worth lead и доступные поля игроков.
- OpenDota `/matches/{match_id}`: post-match details, включая purchase logs, если replay уже обработан.
- Букмекерские источники запрещены.
- PandaScore не используется в этом betting-related процессе.
- Будущее расписание серий добавляется в реестр только со ссылкой на источник. Серия и карта всегда хранятся раздельно.

## Telegram-команды
- `/start`, `/help` — инструкция.
- `/id` — numeric chat ID при настройке.
- `/snapshot`, `/pull` — собрать JSON и отправить файл.
- `/last` — отправить последний файл.
- `/status` — состояние источников.
- `/fixtures` — ручное расписание.
- `/addfixture TEAM1|TEAM2|YYYY-MM-DDTHH:MM:SSZ|BO3|SOURCE|URL` — добавить серию.
- `/removefixture ID` — удалить серию.

## Настройка
1. Создать Telegram-бота через @BotFather.
2. Скопировать `.env.example` в `.env`.
3. Указать `TELEGRAM_BOT_TOKEN`.
4. Запустить `bash scripts/run_dota2_bot.sh`.
5. Отправить боту `/start`, получить chat ID, добавить его в `TELEGRAM_ALLOWED_CHAT_IDS` и перезапустить процесс.

## Данные и тайминг
- `map_id` — OpenDota match ID отдельной карты.
- `series_fixture_id` — ручная запись серии; не равна map ID.
- `game_time_seconds` — игровой таймер текущей карты.
- `source_updated_at` и `data_age_seconds` рассчитываются только по upstream timestamp. Неизвестный timestamp остаётся UNKNOWN.
- Checkpoints: 0, 10, 15, 20, 29, 33, 40, 45, 50, 60 минут. Снимок для live-сигнала допускается при source freshness <=60 секунд и отставании checkpoint <=60 секунд.
- Номер карты не вычисляется из предположений, если upstream его не сообщает.
- Live endpoint не предоставляет полную live purchase log; покупки доступны в post-match details, если реплей обработан.

## Запуск и хранение
Запускать как постоянно работающий процесс на VPS (systemd) или Android Termux. SQLite хранит dedup/checkpoint state; JSON snapshots сохраняются в `dota2/output`. Не запускайте несколько экземпляров бота с одним Telegram token одновременно.

## Модель
Форма и Elo — описательные показатели, а не вероятности. Пока модель не прошла temporal holdout и калибровку, автоматический вывод — `NO_PICK`. После загрузки JSON в ChatGPT он анализируется с учётом source health, timestamps, состава, патча, соперника и игровых метрик.
