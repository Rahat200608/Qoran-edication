"""Настройки gunicorn для Railway и Render.

Игровые комнаты хранятся в памяти процесса, поэтому воркер ровно один.
Каждое подключение Socket.IO (WebSocket) занимает поток: число потоков = максимум одновременных
участников и ведущих плюс запас на обычные страницы. Считается из MAX_PLAYERS_PER_ROOM
или задаётся явно переменной WEB_THREADS.
"""
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = 1
worker_class = "gthread"
# По умолчанию — лимит участников комнаты + 50 потоков на ведущего, страницы и переподключения:
# если потоков меньше, чем участников, лишние встанут в очередь и не смогут подключиться.
threads = int(os.environ.get("WEB_THREADS") or int(os.environ.get("MAX_PLAYERS_PER_ROOM", "100")) + 50)
timeout = 120            # поток с WebSocket не считается «зависшим» воркером
graceful_timeout = 25    # при перезапуске даём завершить текущие запросы
keepalive = 5
accesslog = "-"
errorlog = "-"
loglevel = "info"
