-- Уникальность никнейма без учёта регистра для любых алфавитов.
-- SQLite lower() понимает только латиницу, поэтому ключ (casefold) вычисляется в Python.
ALTER TABLE players ADD COLUMN nickname_key VARCHAR(20);
UPDATE players SET nickname_key = lower(nickname) WHERE nickname_key IS NULL;
CREATE UNIQUE INDEX uq_players_room_nickname_key ON players(room_id, nickname_key);
