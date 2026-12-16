// Socket.IO-клиент ECO QUEST. Контракт событий — .claude/skills/realtime-game/SKILL.md
//
// Клиент → сервер: host_join {room_id} · player_join {pin, token} · start_game · next_question ·
//   skip_question · finish_game · kick_player {player_id} · submit_answer {question_id, answer}
// Сервер → клиент: host_state · joined · player_list · game_started · question_started ·
//   answer_accepted · answer_count · question_ended · leaderboard · your_result ·
//   game_paused · question_resumed · game_finished · final_result · game_aborted · kicked · error_message

export function createSocket({ statusEl, onConnect } = {}) {
  if (typeof window.io !== 'function') {
    throw new Error('Не удалось загрузить библиотеку Socket.IO. Проверьте подключение к интернету.');
  }
  const socket = window.io({ transports: ['websocket', 'polling'], reconnectionDelayMax: 4000 });

  const setStatus = (text, kind = 'warn') => {
    if (!statusEl) return;
    statusEl.hidden = !text;
    statusEl.textContent = text ?? '';
    statusEl.dataset.kind = kind;
  };

  socket.on('connect', () => {
    setStatus(null);
    onConnect?.(socket);
  });
  socket.on('disconnect', (reason) => {
    if (reason !== 'io client disconnect') setStatus('Связь потеряна. Переподключаемся…');
  });
  socket.on('connect_error', () => setStatus('Не удаётся подключиться к серверу. Пробуем снова…', 'error'));

  return socket;
}
