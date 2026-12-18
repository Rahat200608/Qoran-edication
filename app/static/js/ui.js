// Общие помощники интерфейса. Пользовательский текст выводится только через textContent.

/** Создаёт элемент: el('li', { className: 'x', text: 'y', attrs: { 'data-id': 1 } }, [children]) */
export function el(tag, { className, text, attrs } = {}, children = []) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (attrs) {
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
  }
  for (const child of children) if (child) node.append(child);
  return node;
}

/** Показывает один экран внутри root[data-screen], скрывая остальные. */
export function showScreen(root, name) {
  for (const screen of root.querySelectorAll('[data-screen]')) {
    screen.hidden = screen.dataset.screen !== name;
  }
  root.dataset.phase = name;
}

export function toast(message, type = 'info', timeout = 3500) {
  const host = document.getElementById('toast-root');
  if (!host) return;
  const item = el('div', { className: `toast toast--${type}`, text: message, attrs: { role: 'status' } });
  host.append(item);
  setTimeout(() => item.remove(), timeout);
}

export const formatScore = (n) => new Intl.NumberFormat('ru-RU').format(n ?? 0);

export function pluralize(n, one, few, many) {
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return one;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few;
  return many;
}

/** Данные игрока в sessionStorage (переживают перезагрузку вкладки). */
export const playerStore = {
  key: (pin) => `quranquest:player:${pin}`,
  get(pin) {
    try {
      return JSON.parse(sessionStorage.getItem(this.key(pin)) ?? 'null');
    } catch {
      return null;
    }
  },
  set(pin, data) {
    sessionStorage.setItem(this.key(pin), JSON.stringify(data));
  },
  clear(pin) {
    sessionStorage.removeItem(this.key(pin));
  },
};

/**
 * Обратный отсчёт по серверному времени: ends_at (UTC мс) + поправка часов по server_now.
 * Локальный счётчик не используется — у всех игроков таймер одинаковый.
 */
export class Countdown {
  constructor(fillEl, valueEl, { onTick, onEnd } = {}) {
    this.fillEl = fillEl;
    this.valueEl = valueEl;
    this.onTick = onTick;
    this.onEnd = onEnd;
    this.frame = null;
  }

  start({ ends_at: endsAt, server_now: serverNow, duration }) {
    this.stop();
    this.offset = serverNow - Date.now();
    this.endsAt = endsAt;
    this.durationMs = Math.max(duration * 1000, 1);
    this.ended = false;
    const tick = () => {
      const remaining = Math.max(this.endsAt - (Date.now() + this.offset), 0);
      const share = remaining / this.durationMs;
      this.fillEl.style.transform = `scaleX(${Math.min(share, 1)})`;
      this.fillEl.classList.toggle('is-low', share < 0.25);
      this.valueEl.textContent = String(Math.ceil(remaining / 1000));
      this.onTick?.(remaining, share);
      if (remaining <= 0) {
        if (!this.ended) {
          this.ended = true;
          this.onEnd?.();
        }
        return;
      }
      this.frame = requestAnimationFrame(tick);
    };
    tick();
  }

  freeze(remainingMs) {
    this.stop();
    this.valueEl.textContent = String(Math.ceil(remainingMs / 1000));
  }

  stop() {
    if (this.frame) cancelAnimationFrame(this.frame);
    this.frame = null;
  }
}

/** Пьедестал из первых трёх мест (визуальный порядок 2-1-3 задаётся в CSS). */
export function renderPodium(list, board, myId = null) {
  list.replaceChildren();
  board.slice(0, 3).forEach((row, i) => {
    list.append(el('li', {
      className: `podium__place podium__place--${i + 1}${row.id === myId ? ' is-me' : ''}`,
    }, [
      el('span', { className: 'podium__avatar', text: row.avatar || '🙂', attrs: { 'aria-hidden': 'true' } }),
      el('span', { className: 'podium__name', text: row.nickname }),
      el('span', { className: 'podium__score', text: `${formatScore(row.total_score)} упай` }),
      el('span', { className: 'podium__block', text: String(row.rank) }),
    ]));
  });
}

/**
 * Таблица лидеров. previousRanks — Map(id → место) прошлого рейтинга для стрелок ▲▼.
 * Возвращает новую Map мест для следующего вызова.
 */
export function renderLeaderboard(list, top, myId = null, previousRanks = null) {
  list.replaceChildren();
  const ranks = new Map();
  for (const row of top) {
    ranks.set(row.id, row.rank);
    const before = previousRanks?.get(row.id);
    let move = null;
    if (before && before !== row.rank) {
      const up = before > row.rank;
      move = el('span', {
        className: `leaderboard__move leaderboard__move--${up ? 'up' : 'down'}`,
        text: `${up ? '▲' : '▼'}${Math.abs(before - row.rank)}`,
        attrs: { 'aria-label': up ? `${before - row.rank} орунга көтөрүлдү` : `${row.rank - before} орунга түштү` },
      });
    }
    list.append(el('li', { className: `leaderboard__row${row.id === myId ? ' is-me' : ''}` }, [
      el('span', { className: 'leaderboard__rank', text: row.rank }),
      el('span', { className: 'leaderboard__avatar', text: row.avatar || '🙂', attrs: { 'aria-hidden': 'true' } }),
      el('span', { className: 'leaderboard__name' }, [document.createTextNode(row.nickname), move]),
      el('span', { className: 'leaderboard__score', text: formatScore(row.total_score) }),
    ]));
  }
  return ranks;
}

/**
 * Текст вопроса. В ребусах цифры выделяются цветом, чтобы «3» не путалась с «З», «0» — с «О».
 * Пользовательский текст выводится только через textContent.
 */
export function renderPrompt(node, text, isRebus, isArabic = false) {
  node.replaceChildren();
  node.classList.toggle('question__prompt--rebus', Boolean(isRebus));
  // арабский текст: справа налево, шрифт с харакатами
  node.classList.toggle('arabic-text', Boolean(isArabic));
  node.classList.toggle('question__prompt--arabic', Boolean(isArabic));
  if (isArabic) {
    node.setAttribute('dir', 'rtl');
    node.setAttribute('lang', 'ar');
  } else {
    node.removeAttribute('dir');
    node.removeAttribute('lang');
  }
  if (!isRebus) {
    node.textContent = text;
    return;
  }
  for (const part of String(text).split(/(\d+)/)) {
    if (!part) continue;
    node.append(/^\d+$/.test(part) ? el('span', { className: 'question__digit', text: part }) : document.createTextNode(part));
  }
}
