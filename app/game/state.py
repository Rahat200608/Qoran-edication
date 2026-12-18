"""Состояние игр в памяти: комната (Room) и реестр комнат (GameManager)."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .rules import GameType, get_game_type


# ======================================================================
# Комната
# ======================================================================
LOBBY = "lobby"
QUESTION = "question"
REVEAL = "reveal"
FINISHED = "finished"


def now_ms() -> int:
    """Текущее время UTC в миллисекундах (для клиентских таймеров)."""
    return int(time.time() * 1000)


@dataclass
class PlayerState:
    id: int
    nickname: str
    avatar: str
    sids: set[str] = field(default_factory=set)

    @property
    def connected(self) -> bool:
        return bool(self.sids)

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "nickname": self.nickname, "avatar": self.avatar,
                "connected": self.connected}


@dataclass
class Room:
    room_id: int
    pin: str
    host_id: int
    game_type_key: str
    set_title: str
    questions: list[dict[str, Any]]
    phase: str = LOBBY
    index: int = -1
    seq: int = 0                      # номер «поколения» вопроса: защищает от устаревших таймеров
    started_mono: float = 0.0
    deadline_mono: float = 0.0
    ends_at_ms: int = 0
    paused: bool = False
    paused_remaining: float = 0.0
    answered: set[int] = field(default_factory=set)
    players: dict[int, PlayerState] = field(default_factory=dict)
    host_sids: set[str] = field(default_factory=set)
    last_reveal: dict[str, Any] | None = None
    # True — комната поднята из БД после перезапуска сервера и ждёт решения ведущего
    recovered: bool = False
    # настройки комнаты (фиксируются при старте игры)
    base_points: int = 500
    bonus_enabled: bool = True
    bonus_max: int = 500
    advance_mode: str = "auto"
    advance_delay: int = 3
    reading_mode: str = "all"         # «Арабча окуу»: all — все читают сразу, turns — по очереди
    reader_id: int | None = None      # кто читает текущий текст в режиме turns
    readers_done: set[int] = field(default_factory=set)  # кто уже читал в этой игре (для случайного выбора)
    last_activity: float = field(default_factory=time.monotonic)
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    # ответы, которые сейчас записываются в БД (запись идёт вне блокировки комнаты)
    pending_writes: int = 0
    # склейка частых рассылок: ключ → время последней отправки; ключи с запланированной отправкой
    last_emits: dict[str, float] = field(default_factory=dict, repr=False)
    pending_emits: set[str] = field(default_factory=set, repr=False)

    def __post_init__(self) -> None:
        self.writes_done = threading.Condition(self.lock)

    def wait_for_writes(self, timeout: float = 5.0) -> None:
        """Ждёт окончания записи уже принятых ответов (вызывать под room.lock)."""
        deadline = time.monotonic() + timeout
        while self.pending_writes > 0:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            self.writes_done.wait(left)

    # ---------------------------------------------------------------- свойства
    @property
    def channel(self) -> str:
        return f"game:{self.pin}"

    @property
    def host_channel(self) -> str:
        return f"host:{self.pin}"

    @property
    def game_type(self) -> GameType:
        return get_game_type(self.game_type_key)

    @property
    def total_questions(self) -> int:
        return len(self.questions)

    @property
    def current_question(self) -> dict[str, Any] | None:
        if 0 <= self.index < len(self.questions):
            return self.questions[self.index]
        return None

    @property
    def is_last_question(self) -> bool:
        return self.index >= len(self.questions) - 1

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    # ---------------------------------------------------------------- игроки
    def add_player(self, player: dict[str, Any]) -> PlayerState:
        state = self.players.get(player["id"])
        if state is None:
            state = PlayerState(player["id"], player["nickname"], player.get("avatar") or "")
            self.players[player["id"]] = state
        return state

    def connected_player_ids(self) -> set[int]:
        return {pid for pid, p in self.players.items() if p.connected}

    def player_list(self) -> list[dict[str, Any]]:
        return [p.public() for p in self.players.values()]

    # ---------------------------------------------------------------- вопросы
    def begin_question(self, duration: float) -> dict[str, Any]:
        """Переход к следующему вопросу. Возвращает вопрос."""
        self.index += 1
        self.seq += 1
        self.phase = QUESTION
        self.paused = False
        self.answered = set()
        self.last_reveal = None
        self.recovered = False
        self.started_mono = time.monotonic()
        self.deadline_mono = self.started_mono + duration
        self.ends_at_ms = now_ms() + int(duration * 1000)
        self.touch()
        return self.questions[self.index]

    def remaining(self) -> float:
        if self.paused:
            return self.paused_remaining
        return max(self.deadline_mono - time.monotonic(), 0.0)

    def pause(self) -> bool:
        if self.phase != QUESTION or self.paused:
            return False
        self.paused_remaining = self.remaining()
        self.paused = True
        self.seq += 1  # таймер, запущенный до паузы, станет недействительным
        return True

    def resume(self) -> bool:
        if not self.paused:
            return False
        now = time.monotonic()
        duration = self.deadline_mono - self.started_mono
        # сдвигаем начало так, чтобы прошедшее время не учитывало паузу
        self.started_mono = now - (duration - self.paused_remaining)
        self.deadline_mono = now + self.paused_remaining
        self.ends_at_ms = now_ms() + int(self.paused_remaining * 1000)
        self.paused = False
        self.seq += 1
        return True

    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self.started_mono) * 1000)

    def duration_ms(self) -> int:
        return int((self.deadline_mono - self.started_mono) * 1000)

    # ---------------------------------------------------------------- снимки состояния
    def question_payload(self) -> dict[str, Any] | None:
        q = self.current_question
        if q is None:
            return None
        return {
            "question": self.game_type.public_question(q),
            "index": self.index,
            "total": self.total_questions,
            "duration": round(self.duration_ms() / 1000, 2),
            "ends_at": self.ends_at_ms,
            "server_now": now_ms(),
            "remaining_ms": int(self.remaining() * 1000),
            "paused": self.paused,
            "reading_mode": self.reading_mode,
            "reader": self.reader_public(),
        }

    def reader_public(self) -> dict[str, Any] | None:
        """Кто читает сейчас (режим «по очереди»)."""
        if self.reading_mode != "turns" or self.reader_id is None:
            return None
        player = self.players.get(self.reader_id)
        return player.public() if player else None

    def expected_readers(self) -> set[int]:
        """Чьё чтение учитель должен оценить в текущем вопросе."""
        if self.reading_mode == "turns":
            return {self.reader_id} if self.reader_id in self.players else set()
        return self.connected_player_ids()

    def snapshot(self, player_id: int | None = None) -> dict[str, Any]:
        """Полное состояние для (пере)подключившегося клиента."""
        data: dict[str, Any] = {
            "pin": self.pin,
            "phase": self.phase,
            "game_type": self.game_type_key,
            "set_title": self.set_title,
            "index": self.index,
            "total": self.total_questions,
            "players": self.player_list(),
            "server_now": now_ms(),
            "recovered": self.recovered,
            "reading_mode": self.reading_mode,
        }
        if self.phase in (QUESTION, REVEAL) and self.current_question is not None:
            data["current"] = self.question_payload()
        if self.phase == QUESTION:
            data["answered_count"] = len(self.answered)
            if player_id is not None:
                data["already_answered"] = player_id in self.answered
        if self.phase == REVEAL and self.last_reveal:
            data["reveal"] = self.last_reveal
        return data

    def apply_settings(self, row: dict[str, Any]) -> None:
        """Настройки баллов и перехода из записи комнаты (если столбцы есть)."""
        self.base_points = int(row.get("base_points", self.base_points))
        self.bonus_enabled = bool(row.get("speed_bonus_enabled", self.bonus_enabled))
        self.bonus_max = int(row.get("speed_bonus_max", self.bonus_max))
        self.advance_mode = row.get("advance_mode") or self.advance_mode
        self.advance_delay = int(row.get("advance_delay", self.advance_delay))
        self.reading_mode = row.get("reading_mode") or self.reading_mode
        if self.game_type.judged_by_host:
            self.advance_mode = "manual"  # учитель сначала оценивает чтение, потом сам переходит дальше

    @classmethod
    def from_db(cls, room: dict[str, Any], questions: list[dict[str, Any]],
                players: list[dict[str, Any]]) -> "Room":
        state = cls(
            room_id=room["id"], pin=room["pin"], host_id=room["host_id"],
            game_type_key=room["game_type"], set_title=room["set_title"], questions=questions,
        )
        state.apply_settings(room)
        for p in players:
            state.add_player(p)
        if room["status"] == "running":
            # После перезапуска сервера: текущий вопрос закрыт (ответы, принятые до сбоя, уже в БД
            # и повторно не принимаются), автопереход не запускается — решение за ведущим.
            # Если сбой случился до показа первого вопроса, index = -1 и «Далее» откроет вопрос 1.
            state.index = max(min(room["current_question_index"], len(questions) - 1), -1)
            state.phase = REVEAL
            state.recovered = True
        return state


# ======================================================================
# Реестр комнат и привязок sid
# ======================================================================
@dataclass(frozen=True)
class SidBinding:
    pin: str
    role: str               # "host" | "player"
    player_id: int | None = None


class GameManager:
    """Хранит комнаты по PIN. Один процесс — одна копия (для нескольких воркеров нужен Redis)."""

    def __init__(self) -> None:
        self._rooms: dict[str, Room] = {}
        self._sids: dict[str, SidBinding] = {}
        self._rate: dict[str, list[float]] = {}
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- комнаты
    def get(self, pin: str) -> Room | None:
        with self._lock:
            return self._rooms.get(pin)

    def add(self, room: Room) -> Room:
        with self._lock:
            existing = self._rooms.get(room.pin)
            if existing and existing.room_id == room.room_id:
                return existing
            self._rooms[room.pin] = room
            return room

    def remove(self, pin: str) -> Room | None:
        with self._lock:
            room = self._rooms.pop(pin, None)
            for sid in [s for s, b in self._sids.items() if b.pin == pin]:
                self._sids.pop(sid, None)
            return room

    def cleanup(self, ttl_seconds: float) -> list[str]:
        """Удаляет из памяти комнаты без активности дольше ttl."""
        now = time.monotonic()
        with self._lock:
            stale = [pin for pin, r in self._rooms.items() if now - r.last_activity > ttl_seconds]
        for pin in stale:
            self.remove(pin)
        return stale

    def reset(self) -> None:
        with self._lock:
            self._rooms.clear()
            self._sids.clear()
            self._rate.clear()

    # ---------------------------------------------------------------- sid
    def bind(self, sid: str, binding: SidBinding) -> None:
        with self._lock:
            self._sids[sid] = binding

    def unbind(self, sid: str) -> SidBinding | None:
        with self._lock:
            self._rate.pop(sid, None)
            return self._sids.pop(sid, None)

    def binding(self, sid: str) -> SidBinding | None:
        with self._lock:
            return self._sids.get(sid)

    def allow(self, sid: str, limit: int = 20, window: float = 5.0) -> bool:
        """Простой rate limit: не больше limit событий за window секунд с одного sid."""
        now = time.monotonic()
        with self._lock:
            items = [t for t in self._rate.get(sid, []) if now - t < window]
            if len(items) >= limit:
                self._rate[sid] = items
                return False
            items.append(now)
            self._rate[sid] = items
            return True


game_manager = GameManager()
