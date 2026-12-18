-- Игра «Тез окуу» (скорочтение): текст показывается ограниченное время, затем исчезает,
-- и участник отвечает на вопрос по нему (варианты А–Г, как в тесте).
ALTER TABLE question_sets DROP CONSTRAINT IF EXISTS question_sets_game_type_check;
ALTER TABLE question_sets ADD CONSTRAINT question_sets_game_type_check
    CHECK (game_type IN ('rebus', 'quiz', 'reading'));

-- Текст для чтения и время на чтение (секунды); у ребусов и тестов — NULL
ALTER TABLE questions ADD COLUMN passage TEXT;
ALTER TABLE questions ADD COLUMN read_seconds INTEGER CHECK (read_seconds BETWEEN 3 AND 120);
