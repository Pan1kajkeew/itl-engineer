# ITL Engineer

Мобильный инструмент для выездных IT-инженеров: адресный каталог, чек-лист оборудования, история выездов и отчёты.

## Запуск Android / Web
```bash
npm install
npm test
npm run build
npx cap sync android
```

Android APK собирается GitHub Actions. Рабочая ветка разработки: `feature/dota2-intelligence-bootstrap`.

## Dota 2 Team Intelligence
Отдельная подсистема мониторинга Team Yandex и Team Liquid находится в `dota2/`.

- OpenDota: профессиональные карты и публичная live-лента.
- PandaScore Free: расписание, статусы и результаты серий.
- Букмекерские источники полностью исключены.
- До калибровки модели решение остаётся `NO_PICK`.
- Снимки JSON выдаются Telegram-ботом по команде и на контрольных точках.

См. [dota2/README.md](dota2/README.md).

## Telegram-сервис (VDS / Docker)
1. Создай бота через [@BotFather](https://t.me/BotFather) и получи токен.
2. На сервере клонируй репозиторий и перейди в рабочую ветку.
3. Выполни:
   ```bash
   cp .env.example .env
   nano .env
   ```
4. Заполни `TELEGRAM_BOT_TOKEN` и при необходимости `PANDASCORE_TOKEN`. Секреты не коммить.
5. Запусти:
   ```bash
   docker compose up -d --build
   docker compose logs -f
   ```
6. Напиши боту `/start`. Он покажет chat ID. Добавь его в `TELEGRAM_ALLOWED_CHAT_IDS`, перезапусти контейнер.

Команды: `/snapshot`, `/matches`, `/live`, `/last`, `/health`, `/help`.

**Важно:** Telegram-бот работает как постоянный процесс на VDS/Termux. GitHub Actions используется для CI/сборки и не гарантирует точность cron до секунды.
