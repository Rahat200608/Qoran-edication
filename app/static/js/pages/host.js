// Экран ведущего: лобби с QR-кодом → вопросы → раскрытие ответа и рейтинг → финал
import { createSocket } from '../socket-client.js';
import {
  Countdown, el, renderLeaderboard, renderPodium, renderPrompt, showScreen, toast,
} from '../ui.js';

const root = document.getElementById('host-app');
const roomId = Number(root.dataset.roomId);
const gameType = root.dataset.gameType;
const isArabic = gameType === 'arabic';
const readingTurns = isArabic && root.dataset.readingMode === 'turns';
const LETTERS = ['А', 'Б', 'В', 'Г'];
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
  for (const select of root.querySelectorAll('[data-reader-select]')) {
    const chosen = select.value;
    select.replaceChildren(el('option', { text: '🎲 Кокустан', attrs: { value: '' } }),
      ...players.map((p) => el('option', { text: `${p.avatar} ${p.nickname}`, attrs: { value: String(p.id) } })));
    select.value = players.some((p) => String(p.id) === chosen) ? chosen : '';
  }
  $('host-players').replaceChildren(...players.map((p) => el('li', {
    className: `player-chip player-chip--host${p.connected ? '' : ' is-offline'}`,
  }, [
    el('span', { text: p.avatar, attrs: { 'aria-hidden': 'true' } }),
    el('span', { text: p.nickname }),
    el('button', {
      className: 'player-chip__kick',
      text: '×',
      attrs: { type: 'button', 'data-kick': p.id, 'aria-label': `${p.nickname} оюнчусун чыгаруу` },
    }),
  ])));
}

// ------------------------------------------------------------------ «Арабча окуу»: оценки учителя
const VERDICT_TEXT = { pending: 'угуп баалаңыз', correct: '✅ Туура', wrong: '❌ Ката бар' };

function seconds(ms) {
  return `${(ms / 1000).toFixed(1).replace('.', ',')} сек`;
}

function renderJudge(items) {
  if (!isArabic) return;
  state.readings = items;
  $('judge-empty').hidden = items.length > 0;
  $('judge-list').replaceChildren(...items.map((r) => {
    const buttons = r.verdict === 'pending' ? [
      el('button', { className: 'btn btn--primary btn--small', text: '✅ Туура', attrs: { type: 'button', 'data-judge': 'correct', 'data-player': r.player_id } }),
      el('button', { className: 'btn btn--danger btn--small', text: '❌ Ката бар', attrs: { type: 'button', 'data-judge': 'wrong', 'data-player': r.player_id } }),
      el('button', { className: 'btn btn--ghost btn--small', text: '🔁 Кайра оку', attrs: { type: 'button', 'data-judge': 'retry', 'data-player': r.player_id } }),
    ] : [el('span', { className: 'judge__points', text: r.verdict === 'correct' ? `+${r.points} упай` : '0 упай' })];
    return el('li', { className: `judge__item judge__item--${r.verdict}` }, [
      el('span', { className: 'judge__who', text: `${r.avatar ?? ''} ${r.nickname}` }),
      el('span', { className: 'judge__time', text: `${seconds(r.response_time_ms)} · ${VERDICT_TEXT[r.verdict]}` }),
      el('span', { className: 'judge__actions' }, buttons),
    ]);
  }));
}

function readerId(selectId) {
  const value = $(selectId)?.value;
  return value ? Number(value) : null;
}

function showQuestion(payload) {
  state.current = payload;
  const q = payload.question;
  $('h-progress').textContent = `${payload.index + 1}-суроо / ${payload.total}`;
  $('h-answered').textContent = '0';
  $('h-total').textContent = state.players.length;
  renderPrompt($('q-prompt'), q.prompt, gameType === 'rebus', isArabic);
  if (isArabic) {
    $('judge').hidden = false;
    if (state.currentId !== q.id) renderJudge([]);
    state.currentId = q.id;
    const reader = payload.reader;
    $('h-reader').hidden = !reader;
    $('h-reader').textContent = reader ? `📖 Азыр окуйт: ${reader.avatar ?? ''} ${reader.nickname}` : '';
    $('btn-skip').textContent = 'Окууну бүтүрүү';
  }
  const image = $('q-image');
  const src = q.image_url;
  image.hidden = !src;
  image.onerror = src ? () => { image.hidden = true; } : null;
  if (src) image.src = src;
  $('q-hint').hidden = true;
  $('q-hint').textContent = q.hint ? `Жардам: ${q.hint}` : '';
  $('q-letters').textContent = q.answer_length ? `${q.answer_length} тамгадан турган сөз` : '';
  $('quiz-legend').hidden = gameType !== 'quiz';
  $('q-letters').hidden = isArabic;
  $('quiz-legend').replaceChildren(...(q.options ?? []).map((text, index) => el('li', {
    className: `quiz-legend__item quiz-btn--${index + 1}`,
  }, [el('span', { className: 'quiz-btn__letter', text: LETTERS[index] }), el('span', { text })])));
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
  $('r-progress').textContent = `${reveal.index + 1}-суроо / ${reveal.total}`;
  renderPrompt($('r-prompt'), reveal.prompt, gameType === 'rebus', isArabic);

  const answer = $('r-answer');
  answer.replaceChildren();
  // После перезапуска сервера ответа прошлого вопроса нет в памяти — блок ответа не показываем
  const hasAnswer = info.correct_answer !== undefined || info.correct_option !== undefined;
  if (hasAnswer && gameType === 'rebus') {
    answer.append(el('p', { className: 'reveal__label', text: 'Туура жооп' }),
      el('p', { className: 'reveal__answer', text: (info.correct_answer ?? '').toUpperCase() }));
  } else if (hasAnswer) {
    const index = (info.correct_option ?? 1) - 1;
    const text = state.current?.question?.options?.[index] ?? '';
    answer.append(el('p', { className: 'reveal__label', text: 'Туура жооп' }),
      el('p', { className: `reveal__answer reveal__answer--option reveal__answer--${index + 1}`, text: `${LETTERS[index]}) ${text}` }));
  }
  if (info.explanation) answer.append(el('p', { className: 'reveal__explanation', text: info.explanation }));

  const total = Math.max(stats.answered + stats.no_answer, 1);
  const bars = $('r-stats');
  bars.replaceChildren();
  if (isArabic) {
    bars.append(bar('Туура', stats.correct, total, 'correct'), bar('Ката бар', stats.wrong, total, 'wrong'));
    if (stats.pending) bars.append(bar('Бааланбады', stats.pending, total, 'none'));
  } else if (gameType === 'rebus') {
    bars.append(bar('Туура', stats.correct, total, 'correct'), bar('Туура эмес', stats.wrong, total, 'wrong'));
  } else {
    bars.append(...(stats.options ?? []).map((value, index) => bar(
      LETTERS[index], value, total, info.correct_option === index + 1 ? 'correct' : 'wrong',
    )));
  }
  bars.append(bar('Жооп жок', stats.no_answer, total, 'none'));
  if (stats.top_wrong?.length) {
    bars.append(el('p', {
      className: 'muted',
      text: `Көп кетирилген каталар: ${stats.top_wrong.map(([text, n]) => `«${text}» (${n})`).join(', ')}`,
    }));
  }

  // переход: в автоматическом режиме сервер сам откроет следующий вопрос, после последнего — итоги
  const advance = reveal.advance ?? { mode: 'manual', automatic: false, next: reveal.is_last ? 'finish' : 'question' };
  $('btn-next').hidden = reveal.is_last || advance.mode === 'auto';
  const note = $('advance-note');
  note.hidden = !advance.automatic;
  note.textContent = advance.next === 'finish'
    ? `Жыйынтык таблица ${advance.delay} секунддан кийин ачылат`
    : `Кийинки суроо ${advance.delay} секунддан кийин өзү ачылат`;
  $('btn-finish').classList.toggle('btn--primary', reveal.is_last);
  $('btn-finish').classList.toggle('btn--secondary', !reveal.is_last);
  $('btn-finish-label').textContent = 'Жыйынтыкты көрсөтүү';
  $('recovery-note').hidden = true;
  showScreen(root, 'reveal');
}

// После перезапуска сервера: баллы сохранены, решение о продолжении — за ведущим (в любом режиме)
function showRecovered(snapshot) {
  countdown.stop();
  const done = snapshot.index + 1;
  const isLast = snapshot.index >= snapshot.total - 1;
  $('r-progress').textContent = done > 0 ? `Өтүлгөн суроолор: ${done} / ${snapshot.total}` : `Суроолор: ${snapshot.total}`;
  $('r-prompt').textContent = 'Топтолгон упайлар сакталды';
  $('r-answer').replaceChildren();
  $('r-stats').replaceChildren();
  $('recovery-text').textContent = isLast
    ? 'Бул акыркы суроо болчу. Жыйынтыкты көрсөтүү үчүн «Оюнду бүтүрүү» баскычын басыңыз.'
    : 'Кайра иштетүүгө чейинки жооптор эсептелди. Кийинки суроо менен улантыңыз же оюнду бүтүрүңүз.';
  $('recovery-note').hidden = false;
  $('advance-note').hidden = true;
  $('btn-next').hidden = isLast;
  $('btn-finish-label').textContent = 'Оюнду бүтүрүү';
  $('btn-finish').classList.toggle('btn--primary', isLast);
  $('btn-finish').classList.toggle('btn--secondary', !isLast);
  showScreen(root, 'reveal');
}

function showFinal(board) {
  countdown.stop();
  if (isArabic) $('judge').hidden = true;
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
  showMessage('Байланыш жок', error.message);
}

if (socket) {
  socket.on('host_state', (snapshot) => {
    renderPlayers(snapshot.players);
    if (snapshot.readings) renderJudge(snapshot.readings);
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
  socket.on('readings', ({ items }) => renderJudge(items));
  socket.on('leaderboard', ({ top }) => {
    state.ranks = renderLeaderboard($('leaderboard'), top, null, state.ranks);
  });
  socket.on('game_finished', ({ leaderboard }) => showFinal(leaderboard));
  socket.on('game_aborted', ({ message }) => showMessage('Оюн токтотулду', message));
  socket.on('error_message', ({ code, message }) => {
    toast(message, 'error');
    if (['UNAUTHORIZED', 'FORBIDDEN', 'ROOM_CLOSED', 'ROOM_NOT_FOUND'].includes(code)) {
      showMessage('Оюнга кирүүгө мүмкүн эмес', message);
    }
    $('btn-start').disabled = state.players.length === 0;
    $('btn-skip').disabled = false;
    $('btn-next').disabled = false;
    $('btn-finish').disabled = false;
    if (isArabic && state.readings) renderJudge(state.readings);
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
  action($('btn-skip'), 'skip_question');
  // «Кезек менен»: учитель выбирает, кто читает (пусто — сайт выбирает случайно)
  const withReader = (button, event, selectId) => {
    button.addEventListener('click', () => {
      button.disabled = true;
      socket.emit(event, readingTurns ? { reader_id: readerId(selectId) } : {});
      setTimeout(() => { button.disabled = false; }, 1500);
    });
  };
  withReader($('btn-start'), 'start_game', 'reader-lobby');
  withReader($('btn-next'), 'next_question', 'reader-next');

  $('judge')?.addEventListener('click', (event) => {
    const button = event.target.closest('[data-judge]');
    if (!button) return;
    for (const b of button.parentElement.querySelectorAll('button')) b.disabled = true;
    socket.emit('judge_reading', { player_id: Number(button.dataset.player), verdict: button.dataset.judge });
  });
  $('btn-finish').addEventListener('click', () => {
    const last = $('btn-next').hidden;
    if (!last && !window.confirm('Суроолор калды. Оюнду бүтүрүп, жыйынтыкты көрсөтөбүзбү?')) return;
    $('recovery-note').hidden = true;
    $('btn-finish').disabled = true;
    socket.emit('finish_game', {});
  });

  $('host-players').addEventListener('click', (event) => {
    const button = event.target.closest('[data-kick]');
    if (!button) return;
    const player = state.players.find((p) => p.id === Number(button.dataset.kick));
    if (player && window.confirm(`«${player.nickname}» оюнчусун оюндан чыгарабызбы?`)) {
      socket.emit('kick_player', { player_id: player.id });
    }
  });
}

