"""SQL-запросы Quran Quest. Только параметризованные запросы, явные списки столбцов."""
from __future__ import annotations

import sqlite3
from typing import Any

IntegrityError: tuple = (sqlite3.IntegrityError,)
try:
    import psycopg
    IntegrityError += (psycopg.IntegrityError,)
except ImportError:  # pragma: no cover
    pass

Row = dict[str, Any]

QUESTION_COLUMNS = (
    "id, set_id, position, prompt, image_url, image_public_id, hint, correct_answer, accepted_answers, "
    "option_1, option_2, option_3, option_4, correct_option, explanation, time_limit, points"
)
QUESTION_WRITABLE = (
    "prompt", "image_url", "image_public_id", "hint", "correct_answer", "accepted_answers",
    "option_1", "option_2", "option_3", "option_4", "correct_option", "explanation", "time_limit", "points",
)


def _one(cur: sqlite3.Cursor) -> Row | None:
    row = cur.fetchone()
    return dict(row) if row else None


def _all(cur: sqlite3.Cursor) -> list[Row]:
    return [dict(r) for r in cur.fetchall()]


# ---------------------------------------------------------------- admins
def count_admins(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM admins").fetchone()[0]


def create_admin(conn: sqlite3.Connection, username: str, password_hash: str) -> int:
    with conn:
        return conn.execute(
            "INSERT INTO admins (username, password_hash) VALUES (?, ?) RETURNING id", (username, password_hash)
        ).fetchone()[0]


def get_admin_auth(conn: sqlite3.Connection, username: str) -> Row | None:
    """Только для проверки пароля: возвращает password_hash."""
    return _one(conn.execute(
        "SELECT id, username, password_hash FROM admins WHERE username = ?", (username,)
    ))


def get_admin_by_username(conn: sqlite3.Connection, username: str) -> Row | None:
    return _one(conn.execute("SELECT id, username FROM admins WHERE username = ?", (username,)))


def get_admin(conn: sqlite3.Connection, admin_id: int) -> Row | None:
    return _one(conn.execute(
        "SELECT id, username, created_at, last_login_at FROM admins WHERE id = ?", (admin_id,)
    ))


def touch_admin_login(conn: sqlite3.Connection, admin_id: int) -> None:
    with conn:
        conn.execute("UPDATE admins SET last_login_at = CURRENT_TIMESTAMP WHERE id = ?", (admin_id,))


# ---------------------------------------------------------------- topics
def list_topics(conn: sqlite3.Connection) -> list[Row]:
    return _all(conn.execute(
        "SELECT id, position, title, description FROM topics ORDER BY position, id"
    ))


def get_topic(conn: sqlite3.Connection, topic_id: int) -> Row | None:
    return _one(conn.execute(
        "SELECT id, position, title, description FROM topics WHERE id = ?", (topic_id,)
    ))


def create_topic(conn: sqlite3.Connection, title: str, description: str | None) -> int:
    with conn:
        position = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM topics").fetchone()[0]
        return conn.execute(
            "INSERT INTO topics (position, title, description) VALUES (?, ?, ?) RETURNING id",
            (position, title, description),
        ).fetchone()[0]


def update_topic(conn: sqlite3.Connection, topic_id: int, title: str, description: str | None) -> None:
    with conn:
        conn.execute("UPDATE topics SET title = ?, description = ? WHERE id = ?", (title, description, topic_id))


def delete_topic(conn: sqlite3.Connection, topic_id: int) -> None:
    """Удаляет тему вместе с её наборами, вопросами и проведёнными играми (ON DELETE CASCADE)."""
    with conn:
        conn.execute("DELETE FROM topics WHERE id = ?", (topic_id,))


def topic_image_urls(conn: sqlite3.Connection, topic_id: int) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT q.image_url FROM questions q JOIN question_sets s ON s.id = q.set_id "
        "WHERE s.topic_id = ? AND q.image_url IS NOT NULL",
        (topic_id,),
    ).fetchall()]


def topic_has_active_rooms(conn: sqlite3.Connection, topic_id: int) -> bool:
    return conn.execute(
        "SELECT COUNT(*) FROM rooms r JOIN question_sets s ON s.id = r.set_id "
        "WHERE s.topic_id = ? AND r.status IN ('lobby', 'running')",
        (topic_id,),
    ).fetchone()[0] > 0


# ---------------------------------------------------------------- question sets
def list_sets(conn: sqlite3.Connection, owner_id: int) -> list[Row]:
    return _all(conn.execute(
        "SELECT s.id, s.topic_id, s.title, s.description, s.game_type, s.updated_at, "
        "       COUNT(q.id) AS question_count "
        "FROM question_sets s LEFT JOIN questions q ON q.set_id = s.id "
        "WHERE s.owner_id = ? "
        "GROUP BY s.id, s.topic_id, s.title, s.description, s.game_type, s.updated_at "
        "ORDER BY s.game_type, s.id",
        (owner_id,),
    ))


def get_set(conn: sqlite3.Connection, set_id: int) -> Row | None:
    return _one(conn.execute(
        "SELECT s.id, s.owner_id, s.topic_id, t.title AS topic_title, s.title, s.description, s.game_type, "
        "       s.created_at, s.updated_at "
        "FROM question_sets s JOIN topics t ON t.id = s.topic_id WHERE s.id = ?",
        (set_id,),
    ))


def create_set(conn: sqlite3.Connection, owner_id: int, title: str, description: str | None,
               game_type: str, topic_id: int | None = None) -> int:
    """Создаёт набор в теме topic_id (без темы — в первой по порядку, так удобно в тестах и CLI)."""
    with conn:
        if topic_id is None:
            topic_id = conn.execute("SELECT id FROM topics ORDER BY position, id LIMIT 1").fetchone()[0]
        return conn.execute(
            "INSERT INTO question_sets (owner_id, topic_id, title, description, game_type) "
            "VALUES (?, ?, ?, ?, ?) RETURNING id",
            (owner_id, topic_id, title, description, game_type),
        ).fetchone()[0]


def update_set(conn: sqlite3.Connection, set_id: int, title: str, description: str | None) -> None:
    with conn:
        conn.execute(
            "UPDATE question_sets SET title = ?, description = ?, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ?",
            (title, description, set_id),
        )


def delete_set(conn: sqlite3.Connection, set_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM question_sets WHERE id = ?", (set_id,))


def _touch_set(conn: sqlite3.Connection, set_id: int) -> None:
    conn.execute("UPDATE question_sets SET updated_at = CURRENT_TIMESTAMP WHERE id = ?", (set_id,))


# ---------------------------------------------------------------- questions
def list_questions(conn: sqlite3.Connection, set_id: int) -> list[Row]:
    return _all(conn.execute(
        f"SELECT {QUESTION_COLUMNS} FROM questions WHERE set_id = ? ORDER BY position",
        (set_id,),
    ))


def get_question(conn: sqlite3.Connection, question_id: int) -> Row | None:
    return _one(conn.execute(f"SELECT {QUESTION_COLUMNS} FROM questions WHERE id = ?", (question_id,)))


def create_question(conn: sqlite3.Connection, set_id: int, data: dict[str, Any]) -> int:
    values = [data.get(col) for col in QUESTION_WRITABLE]
    placeholders = ", ".join("?" for _ in QUESTION_WRITABLE)
    with conn:
        next_pos = conn.execute(
            "SELECT COALESCE(MAX(position), 0) + 1 FROM questions WHERE set_id = ?", (set_id,)
        ).fetchone()[0]
        new_id = conn.execute(
            f"INSERT INTO questions (set_id, position, {', '.join(QUESTION_WRITABLE)}) "
            f"VALUES (?, ?, {placeholders}) RETURNING id",
            (set_id, next_pos, *values),
        ).fetchone()[0]
        _touch_set(conn, set_id)
    return new_id


def update_question(conn: sqlite3.Connection, question_id: int, data: dict[str, Any]) -> None:
    assignments = ", ".join(f"{col} = ?" for col in QUESTION_WRITABLE)  # имена из белого списка
    values = [data.get(col) for col in QUESTION_WRITABLE]
    with conn:
        conn.execute(f"UPDATE questions SET {assignments} WHERE id = ?", (*values, question_id))
        row = conn.execute("SELECT set_id FROM questions WHERE id = ?", (question_id,)).fetchone()
        if row:
            _touch_set(conn, row["set_id"])


def delete_question(conn: sqlite3.Connection, question_id: int) -> None:
    """Удаляет вопрос и перенумеровывает оставшиеся без пропусков."""
    with conn:
        row = conn.execute("SELECT set_id, position FROM questions WHERE id = ?", (question_id,)).fetchone()
        if not row:
            return
        conn.execute("DELETE FROM questions WHERE id = ?", (question_id,))
        following = conn.execute(
            "SELECT id FROM questions WHERE set_id = ? AND position > ? ORDER BY position",
            (row["set_id"], row["position"]),
        ).fetchall()
        for item in following:
            conn.execute("UPDATE questions SET position = position - 1 WHERE id = ?", (item["id"],))
        _touch_set(conn, row["set_id"])


def move_question(conn: sqlite3.Connection, question_id: int, direction: int) -> bool:
    """Меняет вопрос местами с соседним (direction = -1 вверх, +1 вниз)."""
    with conn:
        row = conn.execute("SELECT set_id, position FROM questions WHERE id = ?", (question_id,)).fetchone()
        if not row:
            return False
        neighbour = conn.execute(
            "SELECT id, position FROM questions WHERE set_id = ? AND position = ?",
            (row["set_id"], row["position"] + direction),
        ).fetchone()
        if not neighbour:
            return False
        temp = conn.execute(
            "SELECT MAX(position) + 1 FROM questions WHERE set_id = ?", (row["set_id"],)
        ).fetchone()[0]
        conn.execute("UPDATE questions SET position = ? WHERE id = ?", (temp, question_id))
        conn.execute("UPDATE questions SET position = ? WHERE id = ?", (row["position"], neighbour["id"]))
        conn.execute("UPDATE questions SET position = ? WHERE id = ?", (neighbour["position"], question_id))
        _touch_set(conn, row["set_id"])
    return True


# ---------------------------------------------------------------- rooms
ROOM_SELECT = (
    "SELECT r.id, r.set_id, r.host_id, r.pin, r.status, r.current_question_index, "
    "       r.created_at, r.started_at, r.finished_at, "
    "       r.base_points, r.speed_bonus_enabled, r.speed_bonus_max, r.advance_mode, r.advance_delay, "
    "       r.reading_mode, "
    "       s.title AS set_title, s.game_type, t.title AS topic_title "
    "FROM rooms r JOIN question_sets s ON s.id = r.set_id JOIN topics t ON t.id = s.topic_id "
)


def pin_in_use(conn: sqlite3.Connection, pin: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM rooms WHERE pin = ? AND status IN ('lobby', 'running')", (pin,)
    ).fetchone() is not None


def create_room(conn: sqlite3.Connection, set_id: int, host_id: int, pin: str) -> int:
    with conn:
        return conn.execute(
            "INSERT INTO rooms (set_id, host_id, pin) VALUES (?, ?, ?) RETURNING id", (set_id, host_id, pin)
        ).fetchone()[0]


def get_room(conn: sqlite3.Connection, room_id: int) -> Row | None:
    return _one(conn.execute(ROOM_SELECT + "WHERE r.id = ?", (room_id,)))


def get_active_room_by_pin(conn: sqlite3.Connection, pin: str) -> Row | None:
    return _one(conn.execute(
        ROOM_SELECT + "WHERE r.pin = ? AND r.status IN ('lobby', 'running')", (pin,)
    ))


def active_rooms(conn: sqlite3.Connection, host_id: int) -> list[Row]:
    """Идущие игры ведущего (для быстрого возврата к экрану ведущего)."""
    return _all(conn.execute(
        "SELECT r.id, r.pin, r.status, s.title AS set_title, s.game_type, t.title AS topic_title "
        "FROM rooms r JOIN question_sets s ON s.id = r.set_id JOIN topics t ON t.id = s.topic_id "
        "WHERE r.host_id = ? AND r.status IN ('lobby', 'running') ORDER BY r.id DESC",
        (host_id,),
    ))


def set_room_status(conn: sqlite3.Connection, room_id: int, status: str) -> None:
    started = "CURRENT_TIMESTAMP" if status == "running" else "started_at"
    finished = "CURRENT_TIMESTAMP" if status in ("finished", "aborted") else "finished_at"
    # started/finished — литералы из кода, а не пользовательский ввод
    with conn:
        conn.execute(
            f"UPDATE rooms SET status = ?, started_at = COALESCE(started_at, {started}), "
            f"finished_at = {finished} WHERE id = ?",
            (status, room_id),
        )


def update_room_settings(conn: sqlite3.Connection, room_id: int, data: dict[str, Any]) -> bool:
    """Сохраняет настройки комнаты; менять можно только до старта игры (статус lobby)."""
    with conn:
        return conn.execute(
            "UPDATE rooms SET base_points = ?, speed_bonus_enabled = ?, speed_bonus_max = ?, "
            " advance_mode = ?, advance_delay = ?, reading_mode = ? WHERE id = ? AND status = 'lobby'",
            (data["base_points"], data["speed_bonus_enabled"], data["speed_bonus_max"],
             data["advance_mode"], data["advance_delay"], data.get("reading_mode", "all"), room_id),
        ).rowcount == 1


def set_room_question_index(conn: sqlite3.Connection, room_id: int, index: int) -> None:
    with conn:
        conn.execute("UPDATE rooms SET current_question_index = ? WHERE id = ?", (index, room_id))


# ---------------------------------------------------------------- players
PLAYER_COLUMNS = (
    "id, room_id, nickname, avatar, total_score, total_time_ms, correct_count, is_kicked, joined_at"
)


def nickname_key(nickname: str) -> str:
    """Ключ уникальности никнейма: без учёта регистра для любых алфавитов."""
    return nickname.casefold().replace("ё", "е")


def create_player(conn: sqlite3.Connection, room_id: int, nickname: str, token: str, avatar: str) -> int:
    with conn:
        return conn.execute(
            "INSERT INTO players (room_id, nickname, nickname_key, token, avatar) VALUES (?, ?, ?, ?, ?) RETURNING id",
            (room_id, nickname, nickname_key(nickname), token, avatar),
        ).fetchone()[0]


def get_player(conn: sqlite3.Connection, player_id: int) -> Row | None:
    return _one(conn.execute(f"SELECT {PLAYER_COLUMNS} FROM players WHERE id = ?", (player_id,)))


def get_player_by_token(conn: sqlite3.Connection, token: str) -> Row | None:
    return _one(conn.execute(f"SELECT {PLAYER_COLUMNS} FROM players WHERE token = ?", (token,)))


def nickname_taken(conn: sqlite3.Connection, room_id: int, nickname: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM players WHERE room_id = ? AND nickname_key = ?", (room_id, nickname_key(nickname))
    ).fetchone() is not None


def count_players(conn: sqlite3.Connection, room_id: int) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM players WHERE room_id = ? AND is_kicked = 0", (room_id,)
    ).fetchone()[0]


def list_players(conn: sqlite3.Connection, room_id: int) -> list[Row]:
    return _all(conn.execute(
        f"SELECT {PLAYER_COLUMNS} FROM players WHERE room_id = ? AND is_kicked = 0 ORDER BY joined_at, id",
        (room_id,),
    ))


def kick_player(conn: sqlite3.Connection, player_id: int) -> None:
    with conn:
        conn.execute("UPDATE players SET is_kicked = 1 WHERE id = ?", (player_id,))


LEADERBOARD_ORDER = "total_score DESC, total_time_ms ASC, joined_at ASC, id ASC"


def leaderboard(conn: sqlite3.Connection, room_id: int, limit: int | None = None) -> list[Row]:
    """Рейтинг: очки ↓, суммарное время ответов ↑, время входа ↑. Ранг — с учётом ничьих."""
    rows = _all(conn.execute(
        "SELECT id, nickname, avatar, total_score, total_time_ms, correct_count "
        f"FROM players WHERE room_id = ? AND is_kicked = 0 ORDER BY {LEADERBOARD_ORDER}",
        (room_id,),
    ))
    return _rank(rows)[:limit] if limit else _rank(rows)


def _rank(rows: list[Row]) -> list[Row]:
    """Проставляет места; одинаковые очки и время — одно место."""
    rank = 0
    previous: tuple[int, int] | None = None
    for index, row in enumerate(rows, start=1):
        key = (row["total_score"], row["total_time_ms"])
        if key != previous:
            rank = index
            previous = key
        row["rank"] = rank
    return rows


def finished_games(conn: sqlite3.Connection, host_id: int) -> list[Row]:
    """Завершённые соревнования ведущего с участниками, числом вопросов и топ-3 (два запроса, без N+1)."""
    games = _all(conn.execute(
        "SELECT r.id, r.pin, r.status, r.created_at, r.started_at, r.finished_at, r.current_question_index, "
        "       s.title AS set_title, s.game_type, t.title AS topic_title, "
        "       (SELECT COUNT(*) FROM questions q WHERE q.set_id = r.set_id) AS set_questions, "
        "       (SELECT COUNT(*) FROM players p WHERE p.room_id = r.id AND p.is_kicked = 0) AS player_count "
        "FROM rooms r JOIN question_sets s ON s.id = r.set_id JOIN topics t ON t.id = s.topic_id "
        "WHERE r.host_id = ? AND r.status = 'finished' "
        "ORDER BY COALESCE(r.finished_at, r.created_at) DESC, r.id DESC",
        (host_id,),
    ))
    players = _all(conn.execute(
        "SELECT p.room_id, p.id, p.nickname, p.avatar, p.total_score, p.total_time_ms, p.correct_count "
        "FROM players p JOIN rooms r ON r.id = p.room_id "
        "WHERE r.host_id = ? AND r.status = 'finished' AND p.is_kicked = 0 "
        f"ORDER BY p.room_id, {', '.join('p.' + part for part in LEADERBOARD_ORDER.split(', '))}",
        (host_id,),
    ))
    by_room: dict[int, list[Row]] = {}
    for row in players:
        by_room.setdefault(row["room_id"], []).append(row)
    for game in games:
        game["top"] = _rank(by_room.get(game["id"], []))[:3]
        game["questions"] = max(0, min(game["current_question_index"] + 1, game["set_questions"]))
    return games


# ---------------------------------------------------------------- answers
def record_answer(conn: sqlite3.Connection, player_id: int, question_id: int, *,
                  answer_text: str | None, answer_option: int | None, is_correct: bool,
                  response_time_ms: int, points: int) -> bool:
    """Сохраняет ответ и обновляет итог игрока в одной транзакции.

    Возвращает False, если ответ на этот вопрос уже был (UNIQUE).
    """
    try:
        with conn:
            conn.execute(
                "INSERT INTO player_answers (player_id, question_id, answer_text, answer_option, "
                " is_correct, response_time_ms, points_awarded) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (player_id, question_id, answer_text, answer_option, int(is_correct),
                 response_time_ms, points),
            )
            conn.execute(
                "UPDATE players SET total_score = total_score + ?, total_time_ms = total_time_ms + ?, "
                " correct_count = correct_count + ? WHERE id = ?",
                (points, response_time_ms, int(is_correct), player_id),
            )
    except IntegrityError:
        return False
    return True


# «Арабча окуу»: ответ сначала сохраняется как «текшерилүүдө» (0 очков), затем учитель ставит оценку
READING_PENDING = "текшерилүүдө"
READING_CORRECT = "туура"
READING_WRONG = "ката бар"


def judge_reading(conn: sqlite3.Connection, player_id: int, question_id: int, *,
                  correct: bool, points: int) -> bool:
    """Оценка учителя за чтение. Только для ещё не оценённого чтения; итог игрока — в той же транзакции."""
    with conn:
        row = conn.execute(
            "UPDATE player_answers SET is_correct = ?, points_awarded = ?, answer_text = ? "
            "WHERE player_id = ? AND question_id = ? AND answer_text = ? RETURNING id",
            (int(correct), points, READING_CORRECT if correct else READING_WRONG,
             player_id, question_id, READING_PENDING),
        ).fetchone()
        if row is None:
            return False
        conn.execute(
            "UPDATE players SET total_score = total_score + ?, correct_count = correct_count + ? WHERE id = ?",
            (points, int(correct), player_id),
        )
    return True


def retry_reading(conn: sqlite3.Connection, player_id: int, question_id: int) -> bool:
    """«Кайра оку»: неоценённое чтение удаляется, чтобы ребёнок прочитал ещё раз."""
    with conn:
        row = conn.execute(
            "DELETE FROM player_answers WHERE player_id = ? AND question_id = ? AND answer_text = ? "
            "RETURNING response_time_ms",
            (player_id, question_id, READING_PENDING),
        ).fetchone()
        if row is None:
            return False
        conn.execute(
            "UPDATE players SET total_time_ms = CASE WHEN total_time_ms > ? THEN total_time_ms - ? ELSE 0 END "
            "WHERE id = ?", (row[0], row[0], player_id))
    return True


def answers_for_question(conn: sqlite3.Connection, room_id: int, question_id: int) -> list[Row]:
    return _all(conn.execute(
        "SELECT a.player_id, a.answer_text, a.answer_option, a.is_correct, a.response_time_ms, "
        "       a.points_awarded "
        "FROM player_answers a JOIN players p ON p.id = a.player_id "
        "WHERE p.room_id = ? AND a.question_id = ?",
        (room_id, question_id),
    ))


def question_stats(conn: sqlite3.Connection, room_id: int) -> list[Row]:
    """Статистика по каждому вопросу набора комнаты (один запрос, без N+1)."""
    return _all(conn.execute(
        "SELECT q.id, q.position, q.prompt, q.correct_answer, q.correct_option, "
        "       q.option_1, q.option_2, q.option_3, q.option_4, "
        "       COUNT(a.id) AS answered, "
        "       COALESCE(SUM(a.is_correct), 0) AS correct, "
        "       CAST(COALESCE(AVG(a.response_time_ms), 0) AS INTEGER) AS avg_time_ms "
        "FROM rooms r "
        "JOIN questions q ON q.set_id = r.set_id "
        "LEFT JOIN players p ON p.room_id = r.id AND p.is_kicked = 0 "
        "LEFT JOIN player_answers a ON a.question_id = q.id AND a.player_id = p.id "
        "WHERE r.id = ? "
        "GROUP BY q.id, q.position, q.prompt, q.correct_answer, q.correct_option, "
        "         q.option_1, q.option_2, q.option_3, q.option_4 "
        "ORDER BY q.position",
        (room_id,),
    ))


def player_answers(conn: sqlite3.Connection, player_id: int) -> list[Row]:
    return _all(conn.execute(
        "SELECT a.question_id, q.position, q.prompt, a.answer_text, a.answer_option, a.is_correct, "
        "       a.response_time_ms, a.points_awarded "
        "FROM player_answers a JOIN questions q ON q.id = a.question_id "
        "WHERE a.player_id = ? ORDER BY q.position",
        (player_id,),
    ))


# ---------------------------------------------------------------- история игр (очистка)
INACTIVE_STATUSES = ("finished", "aborted")  # активные комнаты (lobby/running) не трогаем никогда


def history_summary(conn: sqlite3.Connection, host_id: int, cutoff: str | None = None) -> Row:
    """Сколько записей затронет очистка. cutoff — 'YYYY-MM-DD HH:MM:SS' (UTC) для «старых» игр."""
    row = conn.execute(
        "SELECT "
        " (SELECT COUNT(*) FROM rooms WHERE host_id = ? AND status IN ('finished', 'aborted')) AS inactive_rooms, "
        " (SELECT COUNT(*) FROM rooms WHERE host_id = ? AND status IN ('lobby', 'running')) AS active_rooms, "
        " (SELECT COUNT(*) FROM players p JOIN rooms r ON r.id = p.room_id "
        "   WHERE r.host_id = ? AND r.status IN ('finished', 'aborted')) AS inactive_players, "
        " (SELECT COUNT(*) FROM player_answers a JOIN players p ON p.id = a.player_id "
        "   JOIN rooms r ON r.id = p.room_id "
        "   WHERE r.host_id = ? AND r.status IN ('finished', 'aborted')) AS inactive_answers, "
        " (SELECT COUNT(*) FROM rooms WHERE host_id = ? AND status IN ('finished', 'aborted') "
        "   AND COALESCE(finished_at, created_at) < ?) AS old_rooms",
        (host_id, host_id, host_id, host_id, host_id, cutoff or "1970-01-01 00:00:00"),
    ).fetchone()
    return dict(row)


def delete_inactive_rooms(conn: sqlite3.Connection, host_id: int, cutoff: str | None = None) -> int:
    """Удаляет завершённые/прерванные игры ведущего (каскадом — игроков и ответы)."""
    sql = "DELETE FROM rooms WHERE host_id = ? AND status IN ('finished', 'aborted')"
    params: tuple = (host_id,)
    if cutoff is not None:
        sql += " AND COALESCE(finished_at, created_at) < ?"
        params = (host_id, cutoff)
    with conn:
        return conn.execute(sql, params).rowcount


def delete_inactive_players(conn: sqlite3.Connection, host_id: int) -> int:
    """Удаляет участников и их ответы в завершённых играх; сами записи игр остаются."""
    with conn:
        return conn.execute(
            "DELETE FROM players WHERE room_id IN ("
            " SELECT id FROM rooms WHERE host_id = ? AND status IN ('finished', 'aborted'))",
            (host_id,),
        ).rowcount


def delete_inactive_room(conn: sqlite3.Connection, room_id: int) -> bool:
    """Удаляет одну игру, только если она не активна (защита на уровне SQL)."""
    with conn:
        return conn.execute(
            "DELETE FROM rooms WHERE id = ? AND status IN ('finished', 'aborted')", (room_id,)
        ).rowcount == 1


def referenced_image_urls(conn: sqlite3.Connection) -> set[str]:
    return {r["image_url"] for r in conn.execute(
        "SELECT DISTINCT image_url FROM questions WHERE image_url IS NOT NULL")}


def count_image_references(conn: sqlite3.Connection, url: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM questions WHERE image_url = ?", (url,)).fetchone()[0]


def replace_image_url(conn: sqlite3.Connection, old_url: str, new_url: str, public_id: str | None) -> int:
    """Перенос изображения в другое хранилище: обновляет все вопросы с этой ссылкой."""
    with conn:
        return conn.execute("UPDATE questions SET image_url = ?, image_public_id = ? WHERE image_url = ?",
                            (new_url, public_id, old_url)).rowcount


def local_image_urls(conn: sqlite3.Connection) -> list[str]:
    return [r["image_url"] for r in conn.execute(
        "SELECT DISTINCT image_url FROM questions WHERE image_url LIKE ? ORDER BY image_url", ("/uploads/%",))]


def set_image_urls(conn: sqlite3.Connection, set_id: int) -> list[str]:
    return [r["image_url"] for r in conn.execute(
        "SELECT image_url FROM questions WHERE set_id = ? AND image_url IS NOT NULL", (set_id,))]
