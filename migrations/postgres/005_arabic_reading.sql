-- Игра «Арабча окуу»: ребёнок читает вслух арабский текст, учитель оценивает чтение.
ALTER TABLE question_sets DROP CONSTRAINT IF EXISTS question_sets_game_type_check;
ALTER TABLE question_sets ADD CONSTRAINT question_sets_game_type_check
    CHECK (game_type IN ('rebus', 'quiz', 'arabic'));

-- Порядок чтения: all — все читают одновременно, turns — по очереди (читающего выбирает учитель)
ALTER TABLE rooms ADD COLUMN reading_mode VARCHAR(10) NOT NULL DEFAULT 'all' CHECK (reading_mode IN ('all', 'turns'));
