// Экран игрока: лобби → вопрос → ответ принят → результат → … → финал
import { request } from '../api.js';
import { RebusKeyboard } from '../rebus-keyboard.js';
import { createSocket } from '../socket-client.js';
import {
  Countdown, el, formatScore, playerStore, pluralize, renderPodium, renderPrompt, showScreen, toast,
} from '../ui.js';

const root = document.getElementById('play-app');
const { pin, joinUrl } = root.dataset;
const $ = (id) => document.getElementById(id);

const stored = playerStore.get(pin);
if (!stored?.token) {
  window.location.replace(joinUrl);
  throw new Error('Нет регистрации в игре');
}

const state = {
  me: { id: stored.player_id, nickname: stored.nickname, avatar: stored.avatar, total_score: 0 },
  gameType: null,
  question: null,
  answeredThisQuestion: false,
  submitting: false,
  submittedAnswer: null,
  lastReveal: null,
};

let submit = () => {}; // назначается после подключения сокета

const keyboard = new RebusKeyboard({
  keyboard: $('keyboard'),
  actions: root.querySelector('.keyboard__actions'),
  tiles: $('answer-tiles'),
  live: $('answer-sr'),
  display: $('answer-display'),
  onSubmit: (value) => submit(value),
  onEmpty: () => toast('Наберите ответ на клавиатуре', 'error'),
});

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
  $('progress').textContent = index >= 0 ? `Вопрос ${index + 1} из ${total}` : '';
  // визуальный индикатор прогресса соревнования
  $('progress-fill').style.transform = `scaleX(${index >= 0 && total ? (index + 1) / total : 0})`;
}

function setControlsDisabled(disabled) {
  for (const control of root.querySelectorAll('.tf-btn')) control.disabled = disabled;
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
  // у «Правды или лжи» без своей картинки — тематическая иллюстрация
  const fallbackArt = state.gameType === 'truth_or_lie' ? root.dataset.truthArt : null;
  showImage($('q-image'), q.image_url || fallbackArt);
  $('q-image').classList.toggle('question__image--art', !q.image_url && Boolean(fallbackArt));
  $('q-ask').hidden = state.gameType !== 'truth_or_lie';
  $('q-hint').hidden = !q.hint;
  $('q-hint').classList.remove('is-shown');
  $('q-hint').textContent = q.hint ? `Подсказка: ${q.hint}` : '';

  const isRebus = state.gameType === 'rebus';
  $('rebus-input').hidden = !isRebus;
  $('tf-buttons').hidden = isRebus;
  keyboard.active = isRebus;
  if (isRebus) {
    keyboard.reset(q.answer_length);
    $('rebus-letters').textContent = q.answer_length
      ? `Слово из ${q.answer_length} ${pluralize(q.answer_length, 'символа', 'символов', 'символов')}`
      : '';
  }
  setControlsDisabled(false);
  for (const button of root.querySelectorAll('.tf-btn')) {
    button.removeAttribute('aria-pressed');
    button.classList.remove('is-chosen');
  }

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
    box.append(el('p', { className: 'reveal__label', text: 'Правильный ответ' }),
      el('p', { className: 'reveal__answer', text: (info.correct_answer ?? '').toUpperCase() }));
  } else {
    box.append(el('p', { className: 'reveal__label', text: 'Это утверждение —' }),
      el('p', {
        className: `reveal__answer ${info.correct_bool ? 'text-truth' : 'text-lie'}`,
        text: info.correct_bool ? 'ПРАВДА' : 'ЛОЖЬ',
      }));
  }
  if (info.explanation) box.append(el('p', { className: 'reveal__explanation', text: info.explanation }));
}

function setWaitText(reveal) {
  const advance = reveal?.advance;
  let text = 'Ждём следующий вопрос…';
  if (advance?.next === 'finish') text = 'Подводим итоги…';
  else if (advance?.mode === 'manual') text = 'Ожидаем ведущего';
  else if (advance?.mode === 'auto') text = `Следующий вопрос через ${advance.delay} с`;
  $('result-wait').textContent = text;
}

function showResult(result) {
  const icon = $('result-icon');
  const title = $('result-title');
  $('result').dataset.kind = result.correct ? 'correct' : (result.answered ? 'wrong' : 'timeout');
  if (result.correct) {
    icon.textContent = '🎉';
    title.textContent = 'Верно!';
    $('result-points').textContent = `+${formatScore(result.points)} очков`;
  } else if (result.answered) {
    icon.textContent = '😕';
    title.textContent = 'Неверно';
    $('result-points').textContent = '+0 очков';
  } else {
    icon.textContent = '⌛';
    title.textContent = 'Время вышло';
    $('result-points').textContent = '+0 очков';
  }
  if (result.rank) {
    $('result-rank').textContent = `Вы на ${result.rank}-м месте из ${result.total_players}`;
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
      el('p', { className: 'final-me__place', text: `${me.rank} место` }),
      el('p', { text: `${formatScore(me.total_score)} очков, верных ответов: ${me.correct_count}` }),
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

function applySnapshot(snapshot) {
  state.gameType = snapshot.game_type;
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
        $('result-title').textContent = 'Ожидаем ведущего';
        $('result-wait').textContent = 'Связь восстановлена, ваши баллы сохранены. Ведущий скоро продолжит игру.';
      } else {
        describeReveal(snapshot.reveal);
        setWaitText(snapshot.reveal);
        $('result-icon').textContent = '📊';
        $('result-title').textContent = 'Ответ раскрыт';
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
  showMessage('⚠️', 'Нет связи', error.message);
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
      $('answered-value').textContent = `Ваш ответ: ${state.submittedAnswer}`;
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
  });

  socket.on('question_resumed', (payload) => {
    $('paused').hidden = true;
    if (payload) countdown.start(payload);
  });

  socket.on('game_finished', ({ leaderboard }) => showFinal(leaderboard));

  socket.on('final_result', (standing) => {
    const box = $('final-me');
    box.replaceChildren(
      el('p', { className: 'final-me__place', text: `${standing.rank} место из ${standing.total_players}` }),
      el('p', { text: `${formatScore(standing.total_score)} очков, верных ответов: ${standing.correct_count} из ${standing.total_questions}` }),
    );
  });

  socket.on('game_aborted', ({ message }) => {
    playerStore.clear(pin);
    showMessage('🛑', 'Игра прервана', message);
  });

  socket.on('kicked', ({ message }) => {
    playerStore.clear(pin);
    socket.disconnect();
    showMessage('🚪', 'Вы покинули игру', message);
  });

  socket.on('error_message', async ({ code, message }) => {
    switch (code) {
      case 'BAD_TOKEN':
      case 'KICKED':
        playerStore.clear(pin);
        socket.disconnect();
        showMessage('🚪', 'Нет доступа к игре', message);
        break;
      case 'ROOM_NOT_FOUND':
        socket.disconnect();
        if (!(await loadFinal())) {
          playerStore.clear(pin);
          showMessage('🔍', 'Игра не найдена', message);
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
    state.submittedAnswer = typeof answer === 'string' ? answer : (answer ? 'Правда' : 'Ложь');
    setControlsDisabled(true);
    socket.emit('submit_answer', { question_id: state.question.id, answer });
  };

  $('tf-buttons').addEventListener('click', (event) => {
    const button = event.target.closest('.tf-btn');
    if (!button || button.disabled) return;
    button.setAttribute('aria-pressed', 'true');
    button.classList.add('is-chosen');
    submit(button.dataset.answer === 'true');
  });
}

renderMe();
