// Экран игрока: лобби → вопрос → ответ принят → результат → … → финал
import { request } from '../api.js';
import { RebusKeyboard } from '../rebus-keyboard.js';
import { createSocket } from '../socket-client.js';
import {
  Countdown, el, formatScore, playerStore, renderPodium, renderPrompt, showScreen, toast,
} from '../ui.js';

const root = document.getElementById('play-app');
const { pin, joinUrl } = root.dataset;
const $ = (id) => document.getElementById(id);

const stored = playerStore.get(pin);
if (!stored?.token) {
  window.location.replace(joinUrl);
  throw new Error('Оюнга катталган эмессиз');
}

const state = {
  me: { id: stored.player_id, nickname: stored.nickname, avatar: stored.avatar, total_score: 0 },
  gameType: null,
  question: null,
  answeredThisQuestion: false,
  submitting: false,
  submittedAnswer: null,
  lastReveal: null,
  reading: false,
};

let submit = () => {}; // назначается после подключения сокета
const LETTERS = ['А', 'Б', 'В', 'Г'];

const keyboard = new RebusKeyboard({
  keyboard: $('keyboard'),
  actions: root.querySelector('.keyboard__actions'),
  tiles: $('answer-tiles'),
  live: $('answer-sr'),
  display: $('answer-display'),
  onSubmit: (value) => submit(value),
  onEmpty: () => toast('Жоопту клавиатура менен жазыңыз', 'error'),
});

// «Тез окуу»: отдельный таймер чтения; по его окончании текст скрывается и появляется вопрос
const readCountdown = new Countdown($('reading-fill'), $('reading-value'), {
  onEnd: () => finishReading(),
});

function readKey(questionId) {
  return `quranquest:read:${pin}:${questionId}`;
}

function rememberRead(questionId) {
  try { sessionStorage.setItem(readKey(questionId), '1'); } catch { /* приватный режим — не страшно */ }
}

function alreadyRead(questionId) {
  try { return sessionStorage.getItem(readKey(questionId)) === '1'; } catch { return false; }
}

function setReading(reading) {
  state.reading = reading;
  $('reading').hidden = !reading;
  $('question').hidden = reading;
  $('quiz-options').hidden = reading || state.gameType === 'rebus';
  if (!reading) readCountdown.stop();
}

function finishReading() {
  if (!state.reading) return;
  if (state.question) rememberRead(state.question.id);
  setReading(false);
  $('quiz-options').querySelector('.quiz-btn')?.focus({ preventScroll: true });
}

/** Таймер чтения: заканчивается за answer-окно до конца вопроса (payload от сервера). */
function startReading(payload) {
  const readMs = payload.read_ms ?? 0;
  const left = payload.read_remaining_ms ?? 0;
  if (state.gameType !== 'reading' || !readMs || left <= 0 || alreadyRead(payload.question.id)) {
    setReading(false);
    return;
  }
  setReading(true);
  const answerWindowMs = payload.duration * 1000 - readMs;
  if (payload.paused) {
    readCountdown.freeze(left);
  } else {
    readCountdown.start({ ends_at: payload.ends_at - answerWindowMs, server_now: payload.server_now, duration: readMs / 1000 });
  }
}

const countdown = new Countdown($('timer-fill'), $('timer-value'), {
  onTick: (remaining, share) => {
    // подсказка к ребусу появляется на второй половине времени
    // место под подсказку зарезервировано заранее, поэтому клавиатура не сдвигается
    if (state.question?.hint && share <= 0.5) $('q-hint').classList.add('is-shown');
  },
  onEnd: () => setControlsDisabled(true),
});

// ------------------------------------------------------------------ отрисовка
function showImage(image, url) {
  image.hidden = !url;
  image.onerror = url ? () => { image.hidden = true; } : null;
  if (url) image.src = url;
  else image.removeAttribute('src');
}

function renderMe() {
  $('me-avatar').textContent = state.me.avatar ?? '';
  $('me-name').textContent = state.me.nickname ?? '';
  $('me-score').textContent = formatScore(state.me.total_score);
  $('lobby-avatar').textContent = state.me.avatar ?? '';
  $('lobby-name').textContent = state.me.nickname ?? '';
}

function renderPlayers(players) {
  $('lobby-count').textContent = players.length;
  $('lobby-players').replaceChildren(...players.map((p) => el('li', {
    className: `player-chip${p.id === state.me.id ? ' is-me' : ''}${p.connected ? '' : ' is-offline'}`,
  }, [el('span', { text: p.avatar, attrs: { 'aria-hidden': 'true' } }), el('span', { text: p.nickname })])));
}

function setProgress(index, total) {
  $('progress').textContent = index >= 0 ? `${index + 1}-суроо / ${total}` : '';
  // визуальный индикатор прогресса соревнования
  $('progress-fill').style.transform = `scaleX(${index >= 0 && total ? (index + 1) / total : 0})`;
}

function renderOptions(options) {
  // четыре цветные кнопки А–Г; текст — через textContent (без HTML)
  $('quiz-options').replaceChildren(...options.map((text, index) => el('button', {
    className: `quiz-btn quiz-btn--${index + 1}`,
    attrs: { type: 'button', 'data-option': String(index + 1) },
  }, [el('span', { className: 'quiz-btn__letter', text: LETTERS[index], attrs: { 'aria-hidden': 'true' } }),
    el('span', { className: 'quiz-btn__text', text })])));
}

function setControlsDisabled(disabled) {
  for (const control of root.querySelectorAll('.quiz-btn')) control.disabled = disabled;
  if (disabled) keyboard.lock({ submitted: state.submitting || state.answeredThisQuestion });
  else keyboard.unlock();
}

function showQuestion(payload, { alreadyAnswered = false } = {}) {
  const q = payload.question;
  state.question = q;
  state.answeredThisQuestion = alreadyAnswered;
  state.submitting = false;
  state.submittedAnswer = null;
  $('answered-value').hidden = true;
  setProgress(payload.index, payload.total);

  renderPrompt($('q-prompt'), q.prompt, state.gameType === 'rebus');
  showImage($('q-image'), q.image_url);
  $('q-hint').hidden = !q.hint;
  $('q-hint').classList.remove('is-shown');
  $('q-hint').textContent = q.hint ? `Жардам: ${q.hint}` : '';

  const isRebus = state.gameType === 'rebus';
  $('rebus-input').hidden = !isRebus;
  $('quiz-options').hidden = isRebus;
  if (!isRebus) renderOptions(q.options ?? []);
  $('reading-text').textContent = q.passage ?? '';
  $('reading-words').textContent = q.words ? `${q.words} сөз` : '';
  startReading(payload);
  keyboard.active = isRebus;
  if (isRebus) {
    keyboard.reset(q.answer_length);
    $('rebus-letters').textContent = q.answer_length
      ? `${q.answer_length} тамгадан турган сөз`
      : '';
  }
  setControlsDisabled(false);

  if (alreadyAnswered) {
    showScreen(root, 'answered');
  } else {
    showScreen(root, 'question');
  }
  if (payload.paused) {
    countdown.freeze(payload.remaining_ms);
    $('paused').hidden = false;
  } else {
    countdown.start(payload);
  }
}

function describeReveal(reveal) {
  const box = $('reveal');
  box.replaceChildren();
  if (!reveal) return;
  const info = reveal.reveal;
  if (state.gameType === 'rebus') {
    box.append(el('p', { className: 'reveal__label', text: 'Туура жооп' }),
      el('p', { className: 'reveal__answer', text: (info.correct_answer ?? '').toUpperCase() }));
  } else {
    const index = (info.correct_option ?? 1) - 1;
    const text = state.question?.options?.[index] ?? '';
    box.append(el('p', { className: 'reveal__label', text: 'Туура жооп' }),
      el('p', { className: `reveal__answer reveal__answer--option reveal__answer--${index + 1}`, text: `${LETTERS[index]}) ${text}` }));
  }
  if (info.explanation) box.append(el('p', { className: 'reveal__explanation', text: info.explanation }));
  if (info.passage) {
    // после ответа текст можно перечитать и проверить себя
    box.append(el('details', { className: 'reveal__passage' }, [
      el('summary', { text: 'Текстти кайра окуу' }),
      el('p', { text: info.passage }),
    ]));
  }
}

function setWaitText(reveal) {
  const advance = reveal?.advance;
  let text = 'Кийинки суроону күтөбүз…';
  if (advance?.next === 'finish') text = 'Жыйынтык чыгарабыз…';
  else if (advance?.mode === 'manual') text = 'Алып баруучуну күтөбүз';
  else if (advance?.mode === 'auto') text = `Кийинки суроо ${advance.delay} секунддан кийин`;
  $('result-wait').textContent = text;
}

function showResult(result) {
  const icon = $('result-icon');
  const title = $('result-title');
  $('result').dataset.kind = result.correct ? 'correct' : (result.answered ? 'wrong' : 'timeout');
  if (result.correct) {
    icon.textContent = '🎉';
    title.textContent = 'Туура! Азаматсың!';
    $('result-points').textContent = `+${formatScore(result.points)} упай`;
  } else if (result.answered) {
    icon.textContent = '😕';
    title.textContent = 'Туура эмес';
    $('result-points').textContent = '+0 упай';
  } else {
    icon.textContent = '⌛';
    title.textContent = 'Убакыт бүттү';
    $('result-points').textContent = '+0 упай';
  }
  if (result.rank) {
    $('result-rank').textContent = `Сен ${result.total_players} катышуучунун ичинен ${result.rank}-орундасың`;
  }
  if (typeof result.total_score === 'number') {
    state.me.total_score = result.total_score;
    renderMe();
  }
}

function showFinal(board, standing) {
  setProgress(-1, 0);
  renderPodium($('final-podium'), board, state.me.id);
  const tbody = $('final-table').querySelector('tbody');
  tbody.replaceChildren(...board.map((row) => el('tr', { className: row.id === state.me.id ? 'is-me' : '' }, [
    el('td', { text: row.rank }),
    el('td', { text: `${row.avatar ?? ''} ${row.nickname}` }),
    el('td', { text: row.correct_count }),
    el('td', { text: formatScore(row.total_score) }),
  ])));
  const me = standing ?? board.find((row) => row.id === state.me.id);
  const box = $('final-me');
  box.replaceChildren();
  if (me) {
    state.me.total_score = me.total_score;
    renderMe();
    box.append(
      el('p', { className: 'final-me__place', text: `${me.rank}-орун` }),
      el('p', { text: `${formatScore(me.total_score)} упай, туура жооптор: ${me.correct_count}` }),
    );
  }
  countdown.stop();
  showScreen(root, 'final');
}

async function loadFinal() {
  try {
    const data = await request('/api/v1/me', { headers: { 'X-Player-Token': stored.token } });
    if (data.room.status === 'finished') {
      showFinal(data.top, data.standing);
      return true;
    }
  } catch {
    // нет данных — покажем сообщение ниже
  }
  return false;
}

function showMessage(icon, title, text) {
  countdown.stop();
  $('paused').hidden = true;
  $('message-icon').textContent = icon;
  $('message-title').textContent = title;
  $('message-text').textContent = text;
  showScreen(root, 'message');
}

// Кыскача эрежелер — бөлмөдөгү оюндун түрүнө жараша (лобби экранында)
const RULES = {
  rebus: {
    title: '🧩 Ребус: кантип ойнойбуз?',
    items: [
      'Экранда шифрленген сөз чыгат — аны чечип, жашырылган сөздү тап.',
      'Жоопту экрандагы баскычтар же компьютердин клавиатурасы менен жаз (Ң, Ө, Ү — экрандагы баскычтар).',
      '«Жооп берүү» баскычын же Enter бас. Жооп бир гана жолу кабыл алынат.',
      'Туура жана тез жооп берсең — көбүрөөк упай!',
    ],
  },
  reading: {
    title: '📖 Тез окуу: кантип ойнойбуз?',
    items: [
      'Экранда кыска текст чыгат — аны мүмкүн болушунча тез жана көңүл коюп оку.',
      'Окуп бүтсөң, «Окуп бүттүм» баскычын бас. Убакыт бүткөндө текст өзү жоголот.',
      'Анан текст боюнча суроо чыгат: төрт варианттын ичинен туурасын танда (А, Б, В, Г).',
      'Тез окуп, туура жооп берсең — көбүрөөк упай! Жооптон кийин текстти кайра окуй аласың.',
    ],
  },
  quiz: {
    title: '✅ Тест: кантип ойнойбуз?',
    items: [
      'Суроо жана төрт вариант чыгат: А, Б, В, Г.',
      'Туура деп ойлогон вариантты бас. Жоопту өзгөртүүгө болбойт.',
      'Убакыт бүткөндө туура жооп жана түшүндүрмө көрсөтүлөт.',
      'Туура жана тез жооп берсең — көбүрөөк упай!',
    ],
  },
};

function renderRules(gameType) {
  const rules = RULES[gameType];
  $('lobby-rules').hidden = !rules;
  if (!rules) return;
  $('lobby-rules-title').textContent = rules.title;
  $('lobby-rules-list').replaceChildren(...rules.items.map((text) => el('li', { text })));
}

function applySnapshot(snapshot) {
  state.gameType = snapshot.game_type;
  renderRules(snapshot.game_type);
  renderPlayers(snapshot.players);
  $('paused').hidden = true;
  switch (snapshot.phase) {
    case 'lobby':
      setProgress(-1, 0);
      showScreen(root, 'lobby');
      break;
    case 'question':
      showQuestion(snapshot.current, { alreadyAnswered: snapshot.already_answered });
      break;
    case 'reveal':
      setProgress(snapshot.index, snapshot.total);
      $('result-points').textContent = '';
      $('result').dataset.kind = '';
      if (snapshot.recovered || !snapshot.reveal) {
        // сервер перезапускался: баллы сохранены, ведущий решает, продолжать ли игру
        describeReveal(null);
        $('result-icon').textContent = '⏳';
        $('result-title').textContent = 'Алып баруучуну күтөбүз';
        $('result-wait').textContent = 'Байланыш калыбына келди, упайларың сакталды. Алып баруучу оюнду жакында улантат.';
      } else {
        describeReveal(snapshot.reveal);
        setWaitText(snapshot.reveal);
        $('result-icon').textContent = '📊';
        $('result-title').textContent = 'Жооп ачылды';
      }
      showScreen(root, 'result');
      break;
    case 'finished':
      loadFinal();
      break;
    default:
      break;
  }
}

// ------------------------------------------------------------------ сокет
let socket;
try {
  socket = createSocket({
    statusEl: $('connection'),
    onConnect: (s) => s.emit('player_join', { pin, token: stored.token }),
  });
} catch (error) {
  showMessage('⚠️', 'Байланыш жок', error.message);
}

if (socket) {
  socket.on('joined', ({ player, state: snapshot }) => {
    Object.assign(state.me, player);
    renderMe();
    applySnapshot(snapshot);
  });

  socket.on('player_list', ({ players }) => renderPlayers(players));

  socket.on('question_started', (payload) => {
    $('paused').hidden = true;
    showQuestion(payload);
  });

  socket.on('answer_accepted', () => {
    state.answeredThisQuestion = true;
    state.submitting = false;
    keyboard.active = false;
    if (state.submittedAnswer) {
      $('answered-value').textContent = `Сенин жообуң: ${state.submittedAnswer}`;
      $('answered-value').hidden = false;
    }
    showScreen(root, 'answered');
  });

  socket.on('answer_count', ({ answered, total }) => {
    $('answered-count').textContent = answered;
    $('answered-total').textContent = total;
  });

  socket.on('question_ended', (reveal) => {
    countdown.stop();
    setReading(false);
    keyboard.active = false;
    keyboard.lock({ submitted: state.answeredThisQuestion });
    state.lastReveal = reveal;
    describeReveal(reveal);
    setWaitText(reveal);
    showResult({ answered: state.answeredThisQuestion, correct: false, points: 0 });
    $('result-rank').textContent = '';
    showScreen(root, 'result');
  });

  socket.on('your_result', (result) => showResult(result));

  socket.on('game_paused', ({ reason }) => {
    $('paused-text').textContent = reason;
    $('paused').hidden = false;
    countdown.stop();
    readCountdown.stop();
  });

  socket.on('question_resumed', (payload) => {
    $('paused').hidden = true;
    if (payload) {
      countdown.start(payload);
      if (state.reading) startReading(payload);
    }
  });

  socket.on('game_finished', ({ leaderboard }) => showFinal(leaderboard));

  socket.on('final_result', (standing) => {
    const box = $('final-me');
    box.replaceChildren(
      el('p', { className: 'final-me__place', text: `${standing.total_players} катышуучунун ичинен ${standing.rank}-орун` }),
      el('p', { text: `${formatScore(standing.total_score)} упай, туура жооптор: ${standing.correct_count} / ${standing.total_questions}` }),
    );
  });

  socket.on('game_aborted', ({ message }) => {
    playerStore.clear(pin);
    showMessage('🛑', 'Оюн токтотулду', message);
  });

  socket.on('kicked', ({ message }) => {
    playerStore.clear(pin);
    socket.disconnect();
    showMessage('🚪', 'Сен оюндан чыктың', message);
  });

  socket.on('error_message', async ({ code, message }) => {
    switch (code) {
      case 'BAD_TOKEN':
      case 'KICKED':
        playerStore.clear(pin);
        socket.disconnect();
        showMessage('🚪', 'Оюнга кирүүгө мүмкүн эмес', message);
        break;
      case 'ROOM_NOT_FOUND':
        socket.disconnect();
        if (!(await loadFinal())) {
          playerStore.clear(pin);
          showMessage('🔍', 'Оюн табылган жок', message);
        }
        break;
      case 'ALREADY_ANSWERED':
        showScreen(root, 'answered');
        break;
      case 'TIME_UP':
      case 'NOT_ACCEPTING':
      case 'STALE_QUESTION':
        toast(message, 'error');
        setControlsDisabled(true);
        break;
      default:
        toast(message, 'error');
        state.submitting = false;
        setControlsDisabled(false);
    }
  });

  // ---------------------------------------------------------------- ответы
  submit = (answer) => {
    // один ответ на вопрос: после отправки изменить его нельзя
    if (!state.question || state.answeredThisQuestion || state.submitting) return;
    state.submitting = true;
    state.submittedAnswer = typeof answer === 'string'
      ? answer
      : `${LETTERS[answer - 1]}) ${state.question.options?.[answer - 1] ?? ''}`;
    setControlsDisabled(true);
    socket.emit('submit_answer', { question_id: state.question.id, answer });
  };

  $('reading-done').addEventListener('click', () => finishReading());

  $('quiz-options').addEventListener('click', (event) => {
    const button = event.target.closest('.quiz-btn');
    if (!button || button.disabled) return;
    button.setAttribute('aria-pressed', 'true');
    button.classList.add('is-chosen');
    submit(Number(button.dataset.option));
  });
}

renderMe();
