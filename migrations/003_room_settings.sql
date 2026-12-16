-- Настройки конкретной игровой комнаты: начисление баллов и переход между вопросами.
-- Значения по умолчанию повторяют прежнее поведение (до 1000 очков: 500 основных + бонус за скорость до 500).
ALTER TABLE rooms ADD COLUMN base_points INTEGER NOT NULL DEFAULT 500 CHECK (base_points BETWEEN 0 AND 5000);
ALTER TABLE rooms ADD COLUMN speed_bonus_enabled INTEGER NOT NULL DEFAULT 1 CHECK (speed_bonus_enabled IN (0, 1));
ALTER TABLE rooms ADD COLUMN speed_bonus_max INTEGER NOT NULL DEFAULT 500 CHECK (speed_bonus_max BETWEEN 0 AND 5000);
ALTER TABLE rooms ADD COLUMN advance_mode VARCHAR(10) NOT NULL DEFAULT 'auto' CHECK (advance_mode IN ('auto', 'manual'));
ALTER TABLE rooms ADD COLUMN advance_delay INTEGER NOT NULL DEFAULT 3 CHECK (advance_delay BETWEEN 2 AND 10);
