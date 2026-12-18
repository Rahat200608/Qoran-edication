# Quran Quest

Исламская игра-соревнование для детей на кыргызском языке: «Оку. Ойно. Үйрөн.»
Администратор выбирает тему (Куран, Фикх, Акыйда…) и игру — **Ребус**, **Тест** (варианты А–Г) или **Арабча окуу** (чтение вслух, оценивает учитель),
выводит на экран QR-код; дети подключаются с телефонов и отвечают на время, рейтинг обновляется сразу.

Стек: Python 3.12, Flask, Flask-SocketIO, SQLite локально / PostgreSQL на сервере, HTML/CSS/Vanilla JS.

## Запуск на компьютере

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python run.py
```

Откройте http://localhost:5000. Кабинет: http://localhost:5000/admin/ (пока без логина и пароля).

## Вопросы

Сейчас стоят временные проверочные вопросы. Формат для вопросов от устаза — `docs/questions.md`.

## Переменные окружения

См. `.env.example`. На сервере: `FLASK_CONFIG=production`, `SECRET_KEY`, `DATABASE_URL` (своя база Neon,
не база ECO QUEST), `CLOUDINARY_URL` (папка `quranquest/questions`), `PUBLIC_BASE_URL`,
`ADMIN_USERNAME`/`ADMIN_PASSWORD` или временно `ADMIN_LOGIN_DISABLED=1`.
