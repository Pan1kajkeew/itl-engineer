# ITL Engineer

Мобильный инструмент для выездных IT-инженеров: каталог магазинов, чек-лист оборудования, история выездов и отчёты.

## Web / Android
```bash
npm install
npm test
npm run build
npx cap sync android
```

Android APK проверяется отдельным GitHub Actions workflow при изменениях мобильного приложения.

## Dota 2 Team Intelligence
Отдельная подсистема Dota 2 находится в `dota2/`: закреплённый фокус из 8 команд плюс динамический рейтинг OpenDota Top 150 (с дедупликацией).
- OpenDota: профессиональные карты, live snapshots и post-match details.
- PandaScore Fixtures: расписание и статусы серий, без per-game/live статистики в бесплатном плане.
- Контрольные точки привязаны к реальному game clock, UTC schedule и свежести источника.
- В JSON доступны историческая форма, описательный Elo, live-метрики и purchase logs после обработки реплея.
- Серии и карты не смешиваются; неподтверждённая связь остаётся candidate.
- Букмекерские источники, линии, коэффициенты и рыночные вероятности полностью исключены из сбора, анализа, отчётов и калибровки.
- Пока модель не прошла временную валидацию и калибровку, система показывает только ограниченный игровой вывод; денежные и букмекерские рекомендации не формируются (`WAIT`).

См. [dota2/README.md](dota2/README.md).

## Telegram bot (VPS)
Бот присылает:
- `/pull` или `/snapshot` — свежий JSON;
- `/bundle` — ZIP с последним снимком, prompt и свежими checkpoints для загрузки в ChatGPT;
- `/last` — последний снимок;
- автоматические предматчевые и игровые checkpoints при известном расписании и свежих данных.

Файл из Telegram нужно вручную прикрепить в ChatGPT: передача из Telegram в текущий чат автоматически не выполняется.

Развёртывание: `bash scripts/deploy_dota2_vps.sh` (Docker Compose) или `sudo bash scripts/deploy_dota2_systemd.sh` (Linux/systemd). Нужны Telegram BotFather token и Telegram chat ID; при желании автоматического расписания — PandaScore token. Секреты хранятся только в `.env`, который не коммитится.

Полная инструкция по развёртыванию и командам — в [dota2/README.md](dota2/README.md).
