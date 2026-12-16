// Экран ведущего: лобби с QR-кодом → вопросы → раскрытие ответа и рейтинг → финал
import { createSocket } from '../socket-client.js';
import {
  Countdown, el, renderLeaderboard, renderPodium, renderPrompt, showScreen, toast,
} from '../ui.js';

const root = document.getElementById('host-app');
const roomId = Number(root.dataset.roomId);
const gameType = root.dataset.gameType;
const $ = (id) => document.getElementById(id);

const state = { players: [], current: null, ranks: null };
const countdown = new Countdown($('timer-fill'), $('timer-value'), {
  onTick: (remaining, share) => {
    if (state.current?.question?.hint && share <= 0.5) $('q-hint').hidden = false;
  },
});

// ------------------------------------------------------------------ отрисовка
function renderPlayers(players) {
  state.players = players;
  $('player-count').textContent = players.length;
  $('lobby-empty').hidden = players.length > 0;
  $('btn-start').disabled = players.length === 0;
  $('h-total').textContent = players.length;
  $('host-players').replaceChildren(...players.map((p) => el('li', {
    className: `player-chip player-chip--host${p.connected ? '' : ' is-offline'}`,
  }, [
    el('span', { text: p.avatar, attrs: { 'aria-hidden': 'true' } }),
    el('span', { text: p.nickname }),
    el('button', {
      className: 'player-chip__kick',
      text: '×',
      attrs: { type: 'button', 'data-kick': p.id, 'aria-label': `Удалить игрока ${p.nickname}` },
    }),
  ])));
}

function showQuestion(payload) {
  state.current = payload;
  const q = payload.question;
  $('h-progress').textContent = `Вопрос ${payload.index + 1} из ${payload.total}`;
  $('h-answered').textContent = '0';
  $('h-total').textContent = state.players.length;
  renderPrompt($('q-prompt'), q.prompt, gameType === 'rebus');
  const image = $('q-image');
  // у «Правды или лжи» без своей картинки — тематическая иллюстрация
  const src = q.image_url || (gameType === 'truth_or_lie' ? root.dataset.truthArt : null);
  image.hidden = !src;
  image.onerror = src ? () => { image.hidden = true; } : null;
  if (src) image.src = src;
  image.classList.toggle('question__image--art', !q.image_url && Boolean(src));
  $('q-ask').hidden = gameType !== 'truth_or_lie';
  $('q-hint').hidden = true;
  $('q-hint').textContent = q.hint ? `Подсказка: ${q.hint}` : '';
  $('q-letters').textContent = q.answer_length ? `Слово из ${q.answer_length} символов` : '';
  $('tf-legend').hidden = gameType !== 'truth_or_lie';
  $('btn-skip').disabled = false;
  showScreen(root, 'question');
  if (payload.paused) countdown.freeze(payload.remaining_ms);
  else countdown.start(payload);
}

function bar(label, value, total, kind) {
  const share = total ? Math.round((value / total) * 100) : 0;
  return el('div', { className: `stat-bar stat-bar--${kind}` }, [
    el('span', { className: 'stat-bar__label', text: label }),
    el('span', { className: 'stat-bar__track' }, [
      el('span', { className: 'stat-bar__fill', attrs: { style: `--share:${share}%` } }),
    ]),
    el('span', { className: 'stat-bar__value', text: `${value}` }),
  ]);
}

function showReveal(reveal) {
  countdown.stop();
  const info = reveal.reveal;
  const stats = reveal.stats;
  $('r-progress').textContent = `Вопрос ${reveal.index + 1} из ${reveal.total}`;
  renderPrompt($('r-prompt'), reveal.prompt, gameType === 'rebus');

  const answer = $('r-answer');
  answer.replaceChildren();
  // После перезапуска сервера ответа прошлого вопроса нет в памяти — блок ответа не показываем
  const hasAnswer = info.correct_answer !== undefined || info.correct_bool !== undefined;
  if (hasAnswer && gameType === 'rebus') {
    answer.append(el('p', { className: 'reveal__label', text: 'Ответ' }),
      el('p', { className: 'reveal__answer', text: (info.correct_answer ?? '').toUpperCase() }));
  } else if (hasAnswer) {
    answer.append(el('p', {
      className: `reveal__answer ${info.correct_bool ? 'text-truth' : 'text-lie'}`,
      text: info.correct_bool ? 'ПРАВДА' : 'ЛОЖЬ',
    }));
  }
  if (info.explanation) answer.append(el('p', { className: 'reveal__explanation', text: info.explanation }));

  const total = Math.max(stats.answered + stats.no_answer, 1);
  const bars = $('r-stats');
  bars.replaceChildren();
  if (gameType === 'rebus') {
    bars.append(bar('Верно', stats.correct, total, 'correct'), bar('Неверно', stats.wrong, total, 'wrong'));
  } else {
    bars.append(
      bar('Правда', stats.truth, total, info.correct_bool ? 'correct' : 'wrong'),
      bar('Ложь', stats.lie, total, info.correct_bool ? 'wrong' : 'correct'),
    );
  }
  bars.append(bar('Без ответа', stats.no_answer, total, 'none'));
  if (stats.top_wrong?.length) {
    bars.append(el('p', {
      className: 'muted',
      text: `Частые ошибки: ${stats.top_wrong.map(([text, n]) => `«${text}» (${n})`).join(', ')}`,
    }));
  }

  // переход: в автоматическом режиме сервер сам откроет следующий вопрос, после последнего — итоги
  const advance = reveal.advance ?? { mode: 'manual', automatic: false, next: reveal.is_last ? 'finish' : 'question' };
  $('btn-next').hidden = reveal.is_last || advance.mode === 'auto';
  const note = $('advance-note');
  note.hidden = !advance.automatic;
  note.textContent = advance.next === 'finish'
    ? `Итоговая таблица откроется через ${advance.delay} с`
    : `Следующий вопрос откроется автоматически через ${advance.delay} с`;
  $('btn-finish').classList.toggle('btn--primary', reveal.is_last);
  $('btn-finish').classList.toggle('btn--secondary', !reveal.is_last);
  $('btn-finish-label').textContent = 'Показать итоги';
  $('recovery-note').hidden = true;
  showScreen(root, 'reveal');
}

// После перезапуска сервера: баллы сохранены, решение о продолжении — за ведущим (в любом режиме)
function showRecovered(snapshot) {
  countdown.stop();
  const done = snapshot.index + 1;
  const isLast = snapshot.index >= snapshot.total - 1;
  $('r-progress').textContent = done > 0 ? `Пройдено вопросов: ${done} из ${snapshot.total}` : `Вопросов: ${snapshot.total}`;
  $('r-prompt').textContent = 'Набранные баллы сохранены';
  $('r-answer').replaceChildren();
  $('r-stats').replaceChildren();
  $('recovery-text').textContent = isLast
    ? 'Это был последний вопрос. Нажмите «Завершить игру», чтобы показать итоги.'
    : 'Ответы, принятые до перезапуска, засчитаны. Продолжите со следующего вопроса или завершите игру.';
  $('recovery-note').hidden = false;
  $('advance-note').hidden = true;
  $('btn-next').hidden = isLast;
  $('btn-finish-label').textContent = 'Завершить игру';
  $('btn-finish').classList.toggle('btn--primary', isLast);
  $('btn-finish').classList.toggle('btn--secondary', !isLast);
  showScreen(root, 'reveal');
}

function showFinal(board) {
  countdown.stop();
  root.querySelector('.host-close').hidden = true;
  renderPodium($('final-podium'), board);
  showScreen(root, 'final');
}

function showMessage(title, text) {
  countdown.stop();
  $('message-title').textContent = title;
  $('message-text').textContent = text;
  showScreen(root, 'message');
}

// ------------------------------------------------------------------ сокет
let socket;
try {
  socket = createSocket({
    statusEl: $('connection'),
    onConnect: (s) => s.emit('host_join', { room_id: roomId }),
  });
} catch (error) {
  showMessage('Нет связи', error.message);
}

if (socket) {
  socket.on('host_state', (snapshot) => {
    renderPlayers(snapshot.players);
    if (snapshot.leaderboard) state.ranks = renderLeaderboard($('leaderboard'), snapshot.leaderboard.top);
    switch (snapshot.phase) {
      case 'lobby':
        showScreen(root, 'lobby');
        break;
      case 'question':
        showQuestion(snapshot.current);
        $('h-answered').textContent = snapshot.answered_count ?? 0;
        break;
      case 'reveal':
        if (snapshot.recovered || !snapshot.reveal) showRecovered(snapshot);
        else showReveal(snapshot.reveal);
        break;
      case 'finished':
        showFinal(snapshot.leaderboard?.top ?? []);
        break;
      default:
        break;
    }
  });

  socket.on('player_list', ({ players }) => renderPlayers(players));
  socket.on('question_started', showQuestion);
  socket.on('question_resumed', (payload) => payload && countdown.start(payload));
  socket.on('answer_count', ({ answered, total }) => {
    $('h-answered').textContent = answered;
    $('h-total').textContent = total;
  });
  socket.on('question_ended', showReveal);
  socket.on('leaderboard', ({ top }) => {
    state.ranks = renderLeaderboard($('leaderboard'), top, null, state.ranks);
  });
  socket.on('game_finished', ({ leaderboard }) => showFinal(leaderboard));
  socket.on('game_aborted', ({ message }) => showMessage('Игра прервана', message));
  socket.on('error_message', ({ code, message }) => {
    toast(message, 'error');
    if (['UNAUTHORIZED', 'FORBIDDEN', 'ROOM_CLOSED', 'ROOM_NOT_FOUND'].includes(code)) {
      showMessage('Нет доступа к игре', message);
    }
    $('btn-start').disabled = state.players.length === 0;
    $('btn-skip').disabled = false;
    $('btn-next').disabled = false;
    $('btn-finish').disabled = false;
  });

  // ---------------------------------------------------------------- кнопки
  const action = (button, event, confirmText) => {
    button.addEventListener('click', () => {
      if (confirmText && !window.confirm(confirmText)) return;
      button.disabled = true;
      socket.emit(event, {});
      setTimeout(() => { button.disabled = false; }, 1500);
    });
  };
  action($('btn-start'), 'start_game');
  action($('btn-skip'), 'skip_question');
  action($('btn-next'), 'next_question');
  $('btn-finish').addEventListener('click', () => {
    const last = $('btn-next').hidden;
    if (!last && !window.confirm('Остались вопросы. Завершить игру и показать итоги?')) return;
    $('recovery-note').hidden = true;
    $('btn-finish').disabled = true;
    socket.emit('finish_game', {});
  });

  $('host-players').addEventListener('click', (event) => {
    const button = event.target.closest('[data-kick]');
    if (!button) return;
    const player = state.players.find((p) => p.id === Number(button.dataset.kick));
    if (player && window.confirm(`Удалить игрока «${player.nickname}» из игры?`)) {
      socket.emit('kick_player', { player_id: player.id });
    }
  });
}

