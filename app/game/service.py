"""Игровой процесс ECO QUEST: комнаты (PIN, QR-код), регистрация игроков, лобби, вопросы, ответы,
рейтинг и итоги. Сервер — единственный источник истины: правильный ответ уходит клиентам только
в question_ended, очки, время и места считаются здесь.
"""
from __future__ import annotations

import io
import re
import secrets
import socket
import sqlite3
import time
from typing import Any
from urllib.parse import urlsplit

import qrcode
import qrcode.image.svg
from flask import current_app
from flask_socketio import join_room, leave_room

from .. import socketio
from ..db import get_db
from ..db import repositories as repo
from ..helpers import AppError, ConflictError, NotFoundError, PermissionDeniedError, ValidationError
from ..management import get_owned_set
from .rules import AnswerFormatError, calculate_points
from .state import FINISHED, LOBBY, QUESTION, REVEAL, Room, SidBinding, game_manager


# ======================================================================
# Игровые комнаты: PIN, создание, ссылка и QR-код
# ======================================================================
PIN_LENGTH = 6
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


def normalize_pin(raw: str | None) -> str:
    """Оставляет только цифры; проверяет длину PIN."""
    pin = "".join(ch for ch in (raw or "") if ch.isdigit())
    if len(pin) != PIN_LENGTH:
        raise ValidationError("PIN 6 сандан турат", code="BAD_PIN")
    return pin


def generate_pin(conn: sqlite3.Connection, attempts: int = 50) -> str:
    """Случайный 6-значный PIN, не занятый активной комнатой."""
    for _ in range(attempts):
        pin = f"{secrets.randbelow(900000) + 100000}"
        if not repo.pin_in_use(conn, pin):
            return pin
    raise ConflictError("Бош PIN табылган жок, кайра аракет кылыңыз")


def create_room(conn: sqlite3.Connection, set_id: int, admin_id: int) -> dict:
    """Создаёт комнату в статусе lobby для набора администратора."""
    question_set = get_owned_set(conn, set_id, admin_id)
    if not repo.list_questions(conn, set_id):
        raise ValidationError("Топтомдо суроо жок")
    for _ in range(3):
        pin = generate_pin(conn)
        try:
            room_id = repo.create_room(conn, question_set["id"], admin_id, pin)
        except repo.IntegrityError:  # гонка за PIN — пробуем другой
            continue
        return repo.get_room(conn, room_id)
    raise ConflictError("Бөлмө түзүлгөн жок, кайра аракет кылыңыз")


def get_active_room(conn: sqlite3.Connection, pin: str) -> dict:
    room = repo.get_active_room_by_pin(conn, pin)
    if not room:
        raise NotFoundError("Мындай PIN менен оюн табылган жок же ал бүтүп калган", code="ROOM_NOT_FOUND")
    return room


def _lan_ip() -> str | None:
    """IP-адрес компьютера в локальной сети (пакеты не отправляются)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            return sock.getsockname()[0]
    except OSError:
        return None


def join_base_url(public_base_url: str, host_url: str) -> str:
    """Базовый адрес для ссылок игроков.

    PUBLIC_BASE_URL из конфигурации важнее всего. Если сайт открыт как localhost,
    подставляем IP в локальной сети, чтобы QR-код работал с телефонов.
    """
    if public_base_url:
        return public_base_url.rstrip("/")
    parts = urlsplit(host_url)
    hostname = parts.hostname or "localhost"
    if hostname in LOCAL_HOSTS:
        lan = _lan_ip()
        if lan:
            port = f":{parts.port}" if parts.port else ""
            return f"{parts.scheme}://{lan}{port}"
    return f"{parts.scheme}://{parts.netloc}"


def qr_svg(data: str) -> str:
    """SVG-изображение QR-кода (без Pillow)."""
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=2)
    qr.add_data(data)
    qr.make(fit=True)
    image = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
    buffer = io.BytesIO()
    image.save(buffer)
    return buffer.getvalue().decode("utf-8")


# ======================================================================
# Игровой процесс
# ======================================================================
AVATARS = ["🦊", "🐼", "🐯", "🐸", "🐙", "🦉", "🐧", "🦁", "🐨", "🐵", "🦄", "🐝", "🐬", "🦖", "🐢", "🐳"]
NICKNAME_RE = re.compile(r"^[\w .\-]{2,20}$", re.UNICODE)


class GameError(AppError):
    status = 409
    code = "GAME_ERROR"


# ====================================================================== вспомогательное
def _cfg(name: str) -> Any:
    return current_app.config[name]


def personal_channel(pin: str, player_id: int) -> str:
    return f"p:{pin}:{player_id}"


def _emit(event: str, data: Any, to: str) -> None:
    socketio.emit(event, data, to=to)


def _scaled(seconds: float) -> float:
    return seconds * float(_cfg("GAME_TIME_SCALE"))


def load_room(conn: sqlite3.Connection, pin: str) -> Room:
    """Комната из памяти; если её нет (перезапуск сервера) — восстанавливается из БД."""
    room = game_manager.get(pin)
    if room is not None and room.phase != FINISHED:
        return room
    if room is not None:  # завершённая игра не должна перехватывать новую с тем же PIN
        game_manager.remove(pin)
    row = repo.get_active_room_by_pin(conn, pin)
    if row is None:
        raise NotFoundError("Оюн табылган жок же бүтүп калган", code="ROOM_NOT_FOUND")
    state = Room.from_db(row, repo.list_questions(conn, row["set_id"]), repo.list_players(conn, row["id"]))
    game_manager.cleanup(_cfg("ROOM_IDLE_TTL_SECONDS"))
    return game_manager.add(state)


def _require(sid: str, role: str) -> tuple[SidBinding, Room]:
    binding = game_manager.binding(sid)
    if binding is None or binding.role != role:
        raise PermissionDeniedError("Адегенде оюнга кошулуңуз", code="NOT_JOINED")
    room = game_manager.get(binding.pin)
    if room is None:
        raise NotFoundError("Оюн табылган жок", code="ROOM_NOT_FOUND")
    return binding, room


def _leaderboard_payload(conn: sqlite3.Connection, room: Room, limit: int = 10) -> dict[str, Any]:
    board = repo.leaderboard(conn, room.room_id)
    return {"top": board[:limit], "total_players": len(board)}


def emit_player_list(room: Room, *, throttle: bool = True) -> None:
    def build():
        with room.lock:
            players = room.player_list()
        return "player_list", {"players": players, "count": len(players)}, room.channel
    if throttle:
        _throttled_emit(room, "player_list", build)
    else:
        _emit(*build())


def _throttled_emit(room: Room, key: str, build) -> None:
    """Частое событие для всей комнаты: первое уходит сразу, повторы в течение окна склеиваются
    в одну отправку в конце окна с самым свежим состоянием (build() вызывается в момент отправки)."""
    window = float(_cfg("BROADCAST_THROTTLE_SECONDS"))
    if window <= 0:
        _emit(*build())
        return
    now = time.monotonic()
    with room.lock:
        if key in room.pending_emits:
            return  # отправка уже запланирована и возьмёт свежие данные
        wait = window - (now - room.last_emits.get(key, 0.0))
        if wait <= 0:
            room.last_emits[key] = now
        else:
            room.pending_emits.add(key)
    if wait <= 0:
        _emit(*build())
    else:
        app = current_app._get_current_object()
        socketio.start_background_task(_throttled_flush, app, room, key, build, wait)


def _throttled_flush(app, room: Room, key: str, build, delay: float) -> None:
    socketio.sleep(delay)
    with app.app_context():
        with room.lock:
            room.pending_emits.discard(key)
            room.last_emits[key] = time.monotonic()
        if _current(room):
            try:
                _emit(*build())
            except Exception:  # фоновая задача не должна падать молча
                app.logger.exception("Ошибка рассылки %s (PIN %s)", key, room.pin)


# ====================================================================== регистрация (HTTP)
def clean_nickname(raw: object) -> str:
    if not isinstance(raw, str):
        raise ValidationError("Атыңды жаз", code="BAD_NICKNAME")
    nickname = " ".join(raw.split())
    if not NICKNAME_RE.match(nickname):
        raise ValidationError("Аты: 2–20 белги — тамгалар, сандар, боштук, «.», «-», «_»",
                              code="BAD_NICKNAME")
    return nickname


def register_player(conn: sqlite3.Connection, pin: str, nickname_raw: str | None) -> dict[str, Any]:
    """Регистрирует игрока-гостя в комнате и выдаёт токен для подключения."""
    nickname = clean_nickname(nickname_raw)
    row = repo.get_active_room_by_pin(conn, pin)
    if row is None:
        raise NotFoundError("Мындай PIN менен оюн табылган жок же ал бүтүп калган", code="ROOM_NOT_FOUND")
    if repo.count_players(conn, row["id"]) >= _cfg("MAX_PLAYERS_PER_ROOM"):
        raise ConflictError("Бөлмөдө бош орун жок", code="ROOM_FULL")
    if repo.nickname_taken(conn, row["id"], nickname):
        raise ConflictError("Бул ат оюнда бар — башка ат тандаңыз", code="NICKNAME_TAKEN")
    token = secrets.token_hex(16)
    avatar = secrets.choice(AVATARS)
    try:
        player_id = repo.create_player(conn, row["id"], nickname, token, avatar)
    except repo.IntegrityError as err:
        raise ConflictError("Бул ат оюнда бар — башка ат тандаңыз",
                            code="NICKNAME_TAKEN") from err
    room = game_manager.get(pin)
    if room is not None:
        with room.lock:
            room.add_player({"id": player_id, "nickname": nickname, "avatar": avatar})
            room.touch()
        emit_player_list(room)
    return {"player_id": player_id, "nickname": nickname, "avatar": avatar, "token": token,
            "pin": pin, "status": row["status"]}


# ====================================================================== подключение по сокету
def host_join(conn: sqlite3.Connection, sid: str, admin_id: int | None, room_id: Any) -> None:
    if admin_id is None:
        raise PermissionDeniedError("Администратор катары кириңиз", code="UNAUTHORIZED")
    if not isinstance(room_id, int):
        raise ValidationError("Оюн туура эмес")
    row = repo.get_room(conn, room_id)
    if row is None or row["host_id"] != admin_id:
        raise PermissionDeniedError("Бул сиздин оюн эмес")
    if row["status"] not in ("lobby", "running"):
        raise GameError("Оюн бүтүп калган", code="ROOM_CLOSED")
    room = load_room(conn, row["pin"])
    with room.lock:
        room.host_sids.add(sid)
        room.touch()
        resumed = room.resume()
        seq, remaining = room.seq, room.remaining()
    game_manager.bind(sid, SidBinding(room.pin, "host"))
    join_room(room.channel, sid=sid)
    join_room(room.host_channel, sid=sid)
    if resumed:
        _start_timer(room, seq, remaining)
        _emit("question_resumed", room.question_payload(), room.channel)
    state = room.snapshot()
    state["leaderboard"] = _leaderboard_payload(conn, room)
    if room.game_type.judged_by_host:
        state["readings"] = _readings_payload(conn, room)
    _emit("host_state", state, sid)


def player_join(conn: sqlite3.Connection, sid: str, pin: Any, token: Any) -> None:
    if not isinstance(pin, str) or not isinstance(token, str) or len(token) != 32:
        raise ValidationError("Оюнга кирүү үчүн маалымат жок", code="BAD_TOKEN")
    player = repo.get_player_by_token(conn, token)
    room = load_room(conn, pin) if player else None
    if player is None or room is None or player["room_id"] != room.room_id:
        raise PermissionDeniedError("Сен бул оюнга катталган эмессиң", code="BAD_TOKEN")
    if player["is_kicked"]:
        raise PermissionDeniedError("Алып баруучу сени оюндан чыгарды", code="KICKED")
    with room.lock:
        state = room.add_player(player)
        state.sids.add(sid)
        room.touch()
    game_manager.bind(sid, SidBinding(room.pin, "player", player["id"]))
    join_room(room.channel, sid=sid)
    join_room(personal_channel(room.pin, player["id"]), sid=sid)
    snapshot = room.snapshot(player["id"])
    if room.game_type.judged_by_host and snapshot.get("already_answered"):
        mine = [r for r in _readings_payload(conn, room) if r["player_id"] == player["id"]]
        snapshot["my_reading"] = mine[0] if mine else None
    fresh = repo.get_player(conn, player["id"])
    _emit("joined", {
        "player": {"id": fresh["id"], "nickname": fresh["nickname"], "avatar": fresh["avatar"],
                   "total_score": fresh["total_score"], "correct_count": fresh["correct_count"]},
        "state": snapshot,
    }, sid)
    emit_player_list(room)


def handle_disconnect(conn: sqlite3.Connection, sid: str) -> None:
    binding = game_manager.unbind(sid)
    if binding is None:
        return
    room = game_manager.get(binding.pin)
    if room is None:
        return
    if binding.role == "host":
        with room.lock:
            room.host_sids.discard(sid)
            paused = not room.host_sids and room.pause()
        if paused:
            _emit("game_paused", {"reason": "Алып баруучу ажырап калды. Оюн тыныгууда."}, room.channel)
        return
    with room.lock:
        state = room.players.get(binding.player_id)
        if state:
            state.sids.discard(sid)
        everyone_answered = _everyone_answered(room)
        seq = room.seq
    emit_player_list(room)
    if everyone_answered:
        end_question(conn, room, seq)


def _everyone_answered(room: Room) -> bool:
    if room.phase != QUESTION or room.paused or room.game_type.judged_by_host:
        return False  # чтение закрывается, когда учитель оценил всех (judge_reading)
    connected = room.connected_player_ids()
    return bool(connected) and connected <= room.answered


# ====================================================================== управление игрой (ведущий)
def start_game(conn: sqlite3.Connection, sid: str, reader_id: Any = None) -> None:
    _binding, room = _require(sid, "host")
    with room.lock:
        if room.phase != LOBBY:
            raise GameError("Оюн жүрүп жатат", code="ALREADY_STARTED")
        if not room.players:
            raise GameError("Жок дегенде бир оюнчуну күтүңүз", code="NO_PLAYERS")
    settings = repo.get_room(conn, room.room_id)
    with room.lock:
        if settings:
            room.apply_settings(settings)  # настройки баллов и перехода фиксируются при старте
        seq = room.seq
    repo.set_room_status(conn, room.room_id, "running")
    _emit("game_started", {"total": room.total_questions}, room.channel)
    _begin_next_question(conn, room, expected_phase=LOBBY, expected_seq=seq, reader_id=reader_id)


def next_question(conn: sqlite3.Connection, sid: str, reader_id: Any = None) -> None:
    _binding, room = _require(sid, "host")
    with room.lock:
        if room.phase != REVEAL:
            raise GameError("Азыр кийинки суроого өтүүгө болбойт", code="BAD_PHASE")
        if room.is_last_question:
            raise GameError("Бул акыркы суроо болчу — жыйынтыкты көрсөтүңүз", code="NO_MORE_QUESTIONS")
        seq = room.seq
    if not _begin_next_question(conn, room, expected_phase=REVEAL, expected_seq=seq, reader_id=reader_id):
        raise GameError("Кийинки суроо ачылып калган", code="BAD_PHASE")


def skip_question(conn: sqlite3.Connection, sid: str) -> None:
    """Досрочно закрыть приём ответов."""
    _binding, room = _require(sid, "host")
    with room.lock:
        if room.phase != QUESTION:
            raise GameError("Азыр ачык суроо жок", code="BAD_PHASE")
        seq = room.seq
    end_question(conn, room, seq)


def _choose_reader(room: Room, reader_id: Any) -> int | None:
    """Режим «по очереди»: читает выбранный учителем; иначе — случайный из тех, кто ещё не читал."""
    if isinstance(reader_id, int) and not isinstance(reader_id, bool) and reader_id in room.players:
        return reader_id
    connected = room.connected_player_ids() or set(room.players)
    waiting = connected - room.readers_done
    pool = sorted(waiting or connected)
    return secrets.choice(pool) if pool else None


def _begin_next_question(conn: sqlite3.Connection, room: Room, *, expected_phase: str,
                         expected_seq: int, reader_id: Any = None) -> bool:
    """Открывает следующий вопрос ровно один раз.

    Проверка состояния и переход выполняются под одной блокировкой: если комната уже ушла
    дальше (вопрос открыт вручную или автоматически, игра завершена), ничего не происходит.
    """
    with room.lock:
        if room.phase != expected_phase or room.seq != expected_seq or room.is_last_question:
            return False
        question = room.questions[room.index + 1]
        duration = _scaled(question["time_limit"])
        room.reader_id = None
        if room.game_type.judged_by_host and room.reading_mode == "turns":
            room.reader_id = _choose_reader(room, reader_id)
            if room.reader_id is not None:
                room.readers_done.add(room.reader_id)
        room.begin_question(duration)
        seq, index = room.seq, room.index
        payload = room.question_payload()
    repo.set_room_question_index(conn, room.room_id, index)
    _emit("question_started", payload, room.channel)
    _start_timer(room, seq, duration)
    return True


def _start_timer(room: Room, seq: int, seconds: float) -> None:
    app = current_app._get_current_object()
    delay = seconds + float(app.config["ANSWER_GRACE_SECONDS"])
    socketio.start_background_task(_timer_task, app, room, seq, delay)


def _current(room: Room) -> bool:
    """Фоновая задача относится к той же комнате в памяти (не к восстановленной заново копии)."""
    return game_manager.get(room.pin) is room


def _timer_task(app, room: Room, seq: int, delay: float) -> None:
    socketio.sleep(delay)
    pin = room.pin
    with app.app_context():
        if _current(room):
            try:
                end_question(get_db(), room, seq)
            except Exception:  # фоновая задача не должна падать молча
                app.logger.exception("Ошибка завершения вопроса по таймеру (PIN %s)", pin)


def _schedule_advance(room: Room, seq: int, action: str) -> None:
    """Через заданную паузу сервер сам открывает следующий вопрос или показывает итоги."""
    app = current_app._get_current_object()
    delay = _scaled(room.advance_delay)
    socketio.start_background_task(_advance_task, app, room, seq, action, delay)


def _advance_task(app, room: Room, seq: int, action: str, delay: float) -> None:
    socketio.sleep(delay)
    pin = room.pin
    with app.app_context():
        if not _current(room):
            return
        try:
            if action == "finish":
                _finish_room(get_db(), room, expected_seq=seq)
            else:
                _begin_next_question(get_db(), room, expected_phase=REVEAL, expected_seq=seq)
        except Exception:  # фоновая задача не должна падать молча
            app.logger.exception("Ошибка автоматического перехода (PIN %s)", pin)


def end_question(conn: sqlite3.Connection, room: Room, seq: int) -> bool:
    """Закрывает вопрос ровно один раз (по таймеру, досрочно или когда все ответили)."""
    with room.lock:
        if room.phase != QUESTION or room.seq != seq:
            return False
        room.phase = REVEAL  # новые ответы больше не принимаются
        room.touch()
        room.wait_for_writes()  # уже принятые ответы должны попасть в статистику и баллы
        question = room.current_question
        game_type = room.game_type
        answers = repo.answers_for_question(conn, room.room_id, question["id"])
        reveal = {
            "question_id": question["id"],
            "index": room.index,
            "total": room.total_questions,
            "is_last": room.is_last_question,
            "prompt": question["prompt"],
            "reveal": game_type.reveal(question),
            "stats": game_type.stats(question, answers, len(room.players)),
        }
        # что дальше: после последнего вопроса итоги показываются автоматически в любом режиме
        next_action = "finish" if room.is_last_question else (
            "question" if room.advance_mode == "auto" else None)
        if game_type.judged_by_host:
            next_action = None  # учитель может дооценить чтение и сам переходит дальше
        reveal["advance"] = {"mode": room.advance_mode, "delay": room.advance_delay,
                             "next": "finish" if room.is_last_question else "question",
                             "automatic": next_action is not None}
        room.last_reveal = reveal
        player_ids = list(room.players)
    by_player = {a["player_id"]: a for a in answers}
    board = repo.leaderboard(conn, room.room_id)
    ranks = {row["id"]: row for row in board}

    _emit("question_ended", reveal, room.channel)
    _emit("leaderboard", {"top": board[:10], "total_players": len(board)}, room.channel)
    for pid in player_ids:
        answer = by_player.get(pid)
        standing = ranks.get(pid)
        if standing is None:
            continue
        _emit("your_result", {
            "question_id": question["id"],
            "answered": answer is not None,
            "pending": bool(game_type.judged_by_host and answer
                            and answer["answer_text"] == repo.READING_PENDING),
            "correct": bool(answer and answer["is_correct"]),
            "points": answer["points_awarded"] if answer else 0,
            "total_score": standing["total_score"],
            "rank": standing["rank"],
            "total_players": len(board),
        }, personal_channel(room.pin, pid))
    if next_action is not None:
        _schedule_advance(room, seq, next_action)
    return True


def finish_game(conn: sqlite3.Connection, sid: str) -> None:
    _binding, room = _require(sid, "host")
    with room.lock:
        phase, seq = room.phase, room.seq
    if phase == LOBBY:
        raise GameError("Оюн али башталган жок", code="BAD_PHASE")
    if phase == FINISHED:
        raise GameError("Оюн бүтүп калган", code="BAD_PHASE")
    if phase == QUESTION:
        end_question(conn, room, seq)
    if not _finish_room(conn, room):
        raise GameError("Оюн бүтүп калган", code="BAD_PHASE")


def _finish_room(conn: sqlite3.Connection, room: Room, expected_seq: int | None = None) -> bool:
    """Показывает итоговую таблицу и ТОП-3 ровно один раз."""
    with room.lock:
        if room.phase in (FINISHED, LOBBY):
            return False
        if expected_seq is not None and (room.phase != REVEAL or room.seq != expected_seq):
            return False
        room.phase = FINISHED
        room.touch()
        player_ids = list(room.players)
    repo.set_room_status(conn, room.room_id, "finished")
    board = repo.leaderboard(conn, room.room_id)
    ranks = {row["id"]: row for row in board}
    _emit("game_finished", {"leaderboard": board, "total_players": len(board),
                            "total_questions": room.total_questions}, room.channel)
    for pid in player_ids:
        standing = ranks.get(pid)
        if standing:
            _emit("final_result", {**standing, "total_players": len(board),
                                   "total_questions": room.total_questions},
                  personal_channel(room.pin, pid))
    # итоги сохранены в БД; переподключившийся игрок получит их через /api/v1/me
    game_manager.remove(room.pin)
    return True


def kick_player(conn: sqlite3.Connection, sid: str, player_id: Any) -> None:
    _binding, room = _require(sid, "host")
    if not isinstance(player_id, int):
        raise ValidationError("Оюнчу туура эмес")
    with room.lock:
        state = room.players.pop(player_id, None)
        room.answered.discard(player_id)
    if state is None:
        raise NotFoundError("Оюнчу табылган жок")
    repo.kick_player(conn, player_id)
    channel = personal_channel(room.pin, player_id)
    _emit("kicked", {"message": "Алып баруучу сени оюндан чыгарды"}, channel)
    for player_sid in list(state.sids):
        game_manager.unbind(player_sid)
        leave_room(room.channel, sid=player_sid, namespace="/")
        leave_room(channel, sid=player_sid, namespace="/")
    emit_player_list(room, throttle=False)


def abort_game(room_row: dict[str, Any]) -> None:
    """Прерывает игру (из панели администратора)."""
    conn = get_db()
    repo.set_room_status(conn, room_row["id"], "aborted")
    room = game_manager.get(room_row["pin"])
    if room is not None and room.room_id == room_row["id"]:
        with room.lock:
            room.phase = FINISHED
            room.seq += 1
        _emit("game_aborted", {"message": "Алып баруучу оюнду бүтүрдү"}, room.channel)
        game_manager.remove(room.pin)


# ====================================================================== ответы игроков
def submit_answer(conn: sqlite3.Connection, sid: str, data: dict[str, Any]) -> None:
    binding, room = _require(sid, "player")
    player_id = binding.player_id
    question_id = data.get("question_id")
    if not isinstance(question_id, int):
        raise ValidationError("Суроо туура эмес", code="BAD_QUESTION")
    grace = float(_cfg("ANSWER_GRACE_SECONDS"))
    with room.lock:
        if room.phase != QUESTION or room.paused:
            raise GameError("Жооп кабыл алуу жабылды", code="NOT_ACCEPTING")
        question = room.current_question
        if question["id"] != question_id:
            raise GameError("Бул суроо жабылып калган", code="STALE_QUESTION")
        if player_id not in room.players:
            raise PermissionDeniedError("Сен бул оюнга катышпайсың", code="NOT_PLAYER")
        if player_id in room.answered:
            raise GameError("Сен бул суроого жооп бердиң", code="ALREADY_ANSWERED")
        if room.game_type.judged_by_host and room.reading_mode == "turns" and player_id != room.reader_id:
            raise GameError("Азыр башка катышуучу окуп жатат", code="NOT_YOUR_TURN")
        if time.monotonic() > room.deadline_mono + grace:
            raise GameError("Убакыт бүттү", code="TIME_UP")
        try:
            answer = room.game_type.parse_answer(data)
        except AnswerFormatError as err:
            raise ValidationError(str(err), code="BAD_ANSWER") from err
        correct = room.game_type.is_correct(question, answer)
        duration_ms = room.duration_ms()
        elapsed_ms = min(room.elapsed_ms(), duration_ms)
        points = calculate_points(room.base_points, room.bonus_max, room.bonus_enabled,
                                  elapsed_ms, duration_ms, correct)
        # Ответ принят: место занято сразу (повторный ответ невозможен), а запись в БД идёт
        # вне блокировки — ответы разных игроков сохраняются параллельно, а не в одну очередь.
        # end_question дождётся окончания всех начатых записей (pending_writes).
        room.answered.add(player_id)
        room.pending_writes += 1
        room.touch()
        seq = room.seq
    crashed = True
    try:
        saved = repo.record_answer(conn, player_id, question_id, answer_text=answer["answer_text"],
                                   answer_option=answer["answer_option"], is_correct=correct,
                                   response_time_ms=elapsed_ms, points=points)
        crashed = False
    finally:
        with room.lock:
            room.pending_writes -= 1
            if crashed and room.seq == seq:
                room.answered.discard(player_id)  # сбой базы: ответ не сохранён, можно отправить снова
            room.writes_done.notify_all()
    if not saved:
        raise GameError("Сен бул суроого жооп бердиң", code="ALREADY_ANSWERED")
    with room.lock:
        everyone = room.seq == seq and room.phase == QUESTION and _everyone_answered(room)
    # правильность не раскрываем до конца вопроса
    _emit("answer_accepted", {"question_id": question_id, "response_time_ms": elapsed_ms}, sid)
    _throttled_emit(room, "answer_count", lambda: _answer_count_event(room))
    if room.game_type.judged_by_host:
        _emit("readings", {"question_id": question_id, "items": _readings_payload(conn, room)},
              room.host_channel)
    if everyone:
        end_question(conn, room, seq)


# ====================================================================== «Арабча окуу»: оценка учителя
def _readings_payload(conn: sqlite3.Connection, room: Room) -> list[dict[str, Any]]:
    """Список прочитавших текущий текст: имя, время чтения, оценка (для экрана учителя)."""
    with room.lock:
        question = room.current_question
        players = {pid: p.public() for pid, p in room.players.items()}
    if question is None:
        return []
    verdicts = {repo.READING_PENDING: "pending", repo.READING_CORRECT: "correct", repo.READING_WRONG: "wrong"}
    items = []
    for a in repo.answers_for_question(conn, room.room_id, question["id"]):
        player = players.get(a["player_id"])
        if player is None:
            continue
        items.append({"player_id": a["player_id"], "nickname": player["nickname"], "avatar": player["avatar"],
                      "response_time_ms": a["response_time_ms"], "points": a["points_awarded"],
                      "verdict": verdicts.get(a["answer_text"], "pending")})
    return sorted(items, key=lambda r: r["response_time_ms"])


def judge_reading(conn: sqlite3.Connection, sid: str, player_id: Any, verdict: Any) -> None:
    """Учитель оценивает чтение: «Туура» (очки + бонус за скорость), «Ката бар» (0) или «Кайра оку»."""
    _binding, room = _require(sid, "host")
    if not room.game_type.judged_by_host:
        raise GameError("Бул оюнда окууну баалоо жок", code="BAD_PHASE")
    if not isinstance(player_id, int) or isinstance(player_id, bool) or verdict not in ("correct", "wrong", "retry"):
        raise ValidationError("Бааны тандаңыз", code="BAD_VERDICT")
    with room.lock:
        question = room.current_question
        if room.phase not in (QUESTION, REVEAL) or question is None:
            raise GameError("Азыр баалай турган окуу жок", code="BAD_PHASE")
        if verdict == "retry" and room.phase != QUESTION:
            raise GameError("Убакыт бүттү — кайра окууга болбойт", code="TIME_UP")
        duration_ms, seq, phase = room.duration_ms(), room.seq, room.phase
    answer = next((a for a in repo.answers_for_question(conn, room.room_id, question["id"])
                   if a["player_id"] == player_id), None)
    if answer is None or answer["answer_text"] != repo.READING_PENDING:
        raise GameError("Бул окуу бааланып калган же али окула элек", code="ALREADY_JUDGED")
    channel = personal_channel(room.pin, player_id)
    if verdict == "retry":
        if not repo.retry_reading(conn, player_id, question["id"]):
            raise GameError("Бул окуу бааланып калган", code="ALREADY_JUDGED")
        with room.lock:
            room.answered.discard(player_id)
        _emit("reading_judged", {"question_id": question["id"], "verdict": "retry"}, channel)
    else:
        correct = verdict == "correct"
        points = calculate_points(room.base_points, room.bonus_max, room.bonus_enabled,
                                  answer["response_time_ms"], duration_ms, correct)
        if not repo.judge_reading(conn, player_id, question["id"], correct=correct, points=points):
            raise GameError("Бул окуу бааланып калган", code="ALREADY_JUDGED")
        board = repo.leaderboard(conn, room.room_id)
        standing = next((row for row in board if row["id"] == player_id), None)
        _emit("reading_judged", {
            "question_id": question["id"], "verdict": verdict, "points": points,
            "response_time_ms": answer["response_time_ms"],
            "total_score": standing["total_score"] if standing else None,
            "rank": standing["rank"] if standing else None, "total_players": len(board),
        }, channel)
        _emit("leaderboard", {"top": board[:10], "total_players": len(board)}, room.channel)
    items = _readings_payload(conn, room)
    _emit("readings", {"question_id": question["id"], "items": items}, room.host_channel)
    if phase == QUESTION and verdict != "retry":
        judged = {r["player_id"] for r in items if r["verdict"] != "pending"}
        with room.lock:
            expected = room.expected_readers()
        if expected and expected <= judged:
            end_question(conn, room, seq)  # все прочитали и оценены — показываем итог текста


def _answer_count_event(room: Room) -> tuple[str, dict[str, int], str]:
    with room.lock:
        return "answer_count", {"answered": len(room.answered), "total": len(room.players)}, room.channel

