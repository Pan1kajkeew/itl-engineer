# ITL Engineer

Мобильный инструмент для выездных IT-инженеров: каталог магазинов, чек-лист оборудования, история выездов и отчёты.

## Web / Android
```bash
npm install
npm test
npm run build
npx cap sync android
```

APK проверяется отдельным GitHub Actions workflow при изменениях мобильного приложения.

## Dota 2 Team Intelligence
Отдельная подсистема для Team Yandex и Team Liquid находится в dota2/.
- OpenDota: pro matches, live snapshots, post-match match details.
- Будущие серии добавляются с URL и точным временем UTC через Telegram-команду.
- Контрольные точки привязаны к реальному game clock и свежести источника.
- В JSON доступны историческая форма, описательный Elo, live-метрики и purchase logs после обработки реплея.
- Серия и карта не смешиваются; неподтверждённая связь остаётся candidate.
- Букмекерские источники полностью запрещены.
- Пока модель не прошла временную валидацию и калибровку, решение — NO_PICK.

См. [dota2/README.md](dota2/README.md).

## Telegram bot (VPS / Termux)
Бот присылает JSON-файл по /pull, /snapshot, /last, а также автоматически на контрольных точках. Пользователь вручную прикрепляет полученный JSON в ChatGPT для анализа.

Полная инструкция по развёртыванию и командам — в [dota2/README.md](dota2/README.md).
