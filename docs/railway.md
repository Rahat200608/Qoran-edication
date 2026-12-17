# Как выложить Quran Quest в интернет (Neon + Railway)

Код лежит в GitHub: `Rahat200608/Qoran-edication`. Пароли и ключи никому не пересылайте:
вписывайте их только в панели Neon, Railway и Cloudinary.

## 1. База данных в Neon (своя, не база ECO QUEST)

1. Откройте https://console.neon.tech, затем **New Project**.
2. Name: `quranquest`. Postgres: последняя версия. Регион: тот же, что у базы ECO QUEST. Нажмите **Create**.
   Если бесплатный план не даёт создать ещё один проект, откройте проект ECO QUEST,
   выберите **Branches → New branch** и назовите ветку `quranquest`.
   Ветка — отдельная копия базы, но её нужно сразу очистить: см. пункт 4.
3. Нажмите **Connect** и включите **Connection pooling**. Скопируйте строку вида
   `postgresql://...@ep-...-pooler....neon.tech/neondb?sslmode=require`. Это значение для `DATABASE_URL`.
4. Только для варианта с веткой: ветка содержит данные ECO QUEST, а Quran Quest ждёт пустую базу.
   В Neon откройте **SQL Editor**, выберите ветку `quranquest` и выполните:
   `DROP SCHEMA public CASCADE; CREATE SCHEMA public;`
   Убедитесь, что вверху выбрана именно ветка `quranquest`, а не `main`.

Таблицы, три проверочные темы и вопросы сайт создаст сам при первом запуске.

## 2. Сервис в Railway

На бесплатном плане Railway разрешает 1 проект и до 3 сервисов в нём.
Поэтому Quran Quest добавляется вторым сервисом в тот же проект, где стоит ECO QUEST.

1. Откройте проект, нажмите **+ Create** (или **New**), затем **GitHub Repo** и выберите `Rahat200608/Qoran-edication`.
   Railway сам найдёт Python, а `railway.json` задаёт команду запуска и проверку `/healthz`.
2. В новом сервисе откройте **Variables** и добавьте переменные:

| Переменная | Значение |
|---|---|
| `FLASK_CONFIG` | `production` |
| `SECRET_KEY` | длинная случайная строка. Получить: `python -c "import secrets;print(secrets.token_hex(32))"` |
| `DATABASE_URL` | строка из Neon (пункт 1.3) |
| `CLOUDINARY_URL` | тот же, что у ECO QUEST: можно скопировать из его переменных |
| `CLOUDINARY_FOLDER` | `quranquest/questions`, чтобы картинки не смешались с ECO QUEST |
| `ADMIN_USERNAME` | логин администратора |
| `ADMIN_PASSWORD` | пароль не короче 10 символов |
| `MAX_PLAYERS_PER_ROOM` | `100` |

   Пока логин не нужен, вместо `ADMIN_USERNAME` и `ADMIN_PASSWORD` можно поставить `ADMIN_LOGIN_DISABLED` = `1`.
   Но тогда **любой**, кто знает адрес `/admin`, сможет удалить темы и вопросы. Лучше задать логин и пароль сразу.
   Если Cloudinary не нужен (вопросы без картинок), вместо `CLOUDINARY_URL` поставьте `ALLOW_LOCAL_UPLOADS` = `1`.
   Учтите: загруженные картинки тогда пропадут при перезапуске.

3. Откройте **Settings → Networking → Generate Domain**. Railway выдаст адрес вида `https://....up.railway.app`.
   Добавьте переменную `PUBLIC_BASE_URL` с этим адресом, чтобы QR-код вёл на него.
4. Railway пересоберёт сервис сам. Если нет, нажмите **Deploy**. Логи смотрите во вкладке **Deployments → View logs**.
5. По желанию: в **Settings → Source** отключите автодеплой, чтобы сайт обновлялся только по вашей команде.

## 3. Проверка

- `https://ВАШ-АДРЕС/healthz` должен отвечать `{"status": "ok"}`.
- Главная открывается. Кабинет `/admin/` показывает темы Куран, Фикх и Акыйда.
- Запустите игру и войдите с телефона по QR-коду.

## Если сайт не запускается

В логах будет строка «Сервер не запущен:» со списком причин:
- нет `SECRET_KEY` (нужно не меньше 32 символов);
- нет `DATABASE_URL`;
- нет `CLOUDINARY_URL`;
- слишком простой пароль.

## Резервная копия

Кабинет, «Панель», внизу «Камдык көчүрмө»: ZIP со всеми темами, вопросами, картинками и результатами.
Восстановление делается на компьютере командой `flask --app run restore-backup ФАЙЛ.zip`.
Оно работает только в **пустую** базу (новый проект или ветка Neon). Затем `DATABASE_URL` в Railway меняют на эту базу.

## Как сменить логин или пароль

В Railway откройте **Variables**, поменяйте `ADMIN_USERNAME` и/или `ADMIN_PASSWORD` (пароль от 10 символов)
и нажмите **Deploy** (или Railway перезапустит сам). При запуске сайт применит новые данные входа.
