// Экранная кыргызская клавиатура для «Ребуса» + ввод с обычной клавиатуры.
// Ответ хранится в одном месте (this.value), отрисовывается крупными плитками.

const LAYOUT = [
  ['Й', 'Ц', 'У', 'К', 'Е', 'Н', 'Г', 'Ш', 'Щ', 'З', 'Х', 'Ъ'],
  ['Ф', 'Ы', 'В', 'А', 'П', 'Р', 'О', 'Л', 'Д', 'Ж', 'Э'],
  ['Я', 'Ч', 'С', 'М', 'И', 'Т', 'Ь', 'Б', 'Ю'],
  ['Ң', 'Ө', 'Ү'], // кыргызские буквы — отдельным заметным рядом
];
// Положение клавиши (event.code) → буква русской/кыргызской раскладки ЙЦУКЕН.
// Так ребус можно писать с компьютера, даже если включена английская раскладка.
const CODE_TO_LETTER = {
  KeyQ: 'Й', KeyW: 'Ц', KeyE: 'У', KeyR: 'К', KeyT: 'Е', KeyY: 'Н', KeyU: 'Г', KeyI: 'Ш', KeyO: 'Щ', KeyP: 'З',
  BracketLeft: 'Х', BracketRight: 'Ъ', KeyA: 'Ф', KeyS: 'Ы', KeyD: 'В', KeyF: 'А', KeyG: 'П', KeyH: 'Р',
  KeyJ: 'О', KeyK: 'Л', KeyL: 'Д', Semicolon: 'Ж', Quote: 'Э', KeyZ: 'Я', KeyX: 'Ч', KeyC: 'С', KeyV: 'М',
  KeyB: 'И', KeyN: 'Т', KeyM: 'Ь', Comma: 'Б', Period: 'Ю', Backquote: 'Ё',
};
const CYRILLIC_RE = /^[\p{Script=Cyrillic}]$/u;
const MAX_LENGTH = 24;

export class RebusKeyboard {
  /**
   * @param {{keyboard: HTMLElement, actions: HTMLElement, tiles: HTMLElement, live: HTMLElement,
   *          display: HTMLElement, onSubmit: (value: string) => void, onEmpty: () => void}} options
   */
  constructor({ keyboard, actions, tiles, live, display, onSubmit, onEmpty }) {
    this.keyboard = keyboard;
    this.actions = actions;
    this.tiles = tiles;
    this.live = live;
    this.display = display;
    this.onSubmit = onSubmit;
    this.onEmpty = onEmpty;
    this.value = '';
    this.answerLength = 0;
    this.locked = true;
    this.active = false;
    this.buildKeys();
    this.bindEvents();
  }

  buildKeys() {
    const rows = LAYOUT.map((letters, index) => {
      const row = document.createElement('div');
      row.className = `keyboard__row keyboard__row--${index + 1}`;
      for (const letter of letters) {
        const key = document.createElement('button');
        key.type = 'button';
        key.className = 'key';
        key.dataset.key = letter;
        key.textContent = letter;
        key.setAttribute('aria-label', `${letter} тамгасы`);
        row.append(key);
      }
      return row;
    });
    this.keyboard.replaceChildren(...rows);
  }

  bindEvents() {
    const onTap = (event) => {
      const button = event.target.closest('button');
      if (!button || button.disabled) return;
      this.flash(button);
      if (button.dataset.key) this.type(button.dataset.key);
      else this.runAction(button.dataset.action);
    };
    this.keyboard.addEventListener('click', onTap);
    this.actions.addEventListener('click', onTap);

    // Обычная (физическая) клавиатура
    document.addEventListener('keydown', (event) => {
      if (!this.active || this.locked || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.target.closest?.('input, textarea, select, [contenteditable="true"]')) return;
      let handled = true;
      if (event.key === 'Enter') this.runAction('submit');
      else if (event.key === 'Backspace') this.runAction('erase');
      else if (event.key === 'Escape' || event.key === 'Delete') this.runAction('clear');
      else {
        const letter = this.letterFromEvent(event);
        if (letter) {
          this.type(letter);
          event.preventDefault();
          this.flash(this.findButton(letter));
        }
        return;
      }
      if (handled) {
        event.preventDefault();
        this.flash(this.findButton(event.key));
      }
    });
  }

  /** Буква с физической клавиатуры: кириллица как есть (в т.ч. кыргызская раскладка), иначе по положению клавиши. */
  letterFromEvent(event) {
    if (CYRILLIC_RE.test(event.key)) return event.key;
    if (CODE_TO_LETTER[event.code]) return CODE_TO_LETTER[event.code];
    if (/^\d$/.test(event.key)) return event.key;
    return null;
  }

  findButton(key) {
    const actionByKey = { Enter: 'submit', Backspace: 'erase', Escape: 'clear', Delete: 'clear' };
    if (actionByKey[key]) return this.actions.querySelector(`[data-action="${actionByKey[key]}"]`);
    return this.keyboard.querySelector(`[data-key="${CSS.escape(key.toUpperCase())}"]`);
  }

  flash(button) {
    if (!button) return;
    button.classList.remove('is-pressed');
    void button.offsetWidth; // перезапуск анимации
    button.classList.add('is-pressed');
    setTimeout(() => button.classList.remove('is-pressed'), 180);
    navigator.vibrate?.(8);
  }

  type(char) {
    if (this.locked) return;
    if (this.value.length >= MAX_LENGTH) {
      this.shake();
      return;
    }
    this.value += char.toUpperCase();
    this.render(true);
  }

  runAction(action) {
    if (this.locked) return;
    if (action === 'erase') {
      this.value = this.value.slice(0, -1);
      this.render();
    } else if (action === 'clear') {
      this.value = '';
      this.render();
    } else if (action === 'submit') {
      if (!this.value.trim()) {
        this.shake();
        this.onEmpty?.();
        return;
      }
      this.lock({ submitted: true });
      this.onSubmit(this.value);
    }
  }

  shake() {
    this.display.classList.remove('is-shaking');
    void this.display.offsetWidth;
    this.display.classList.add('is-shaking');
  }

  render(popLast = false) {
    const cells = Math.max(this.answerLength, this.value.length, 1);
    const tiles = [];
    for (let i = 0; i < cells; i += 1) {
      const tile = document.createElement('span');
      const char = this.value[i];
      tile.className = `answer-tile${char ? ' is-filled' : ''}${i === this.value.length && !this.locked ? ' is-current' : ''}`;
      if (popLast && i === this.value.length - 1) tile.classList.add('is-new');
      tile.textContent = char ?? '';
      tiles.push(tile);
    }
    this.tiles.replaceChildren(...tiles);
    this.display.classList.toggle('is-empty', this.value.length === 0);
    this.live.textContent = this.value ? `Сенин жообуң: ${this.value}` : 'Жооп бош';
  }

  setDisabled(disabled) {
    for (const button of [...this.keyboard.querySelectorAll('button'), ...this.actions.querySelectorAll('button')]) {
      button.disabled = disabled;
    }
  }

  /** Новый вопрос: очищаем и открываем ввод. */
  reset(answerLength = 0) {
    this.value = '';
    this.answerLength = Math.min(answerLength || 0, MAX_LENGTH);
    this.locked = false;
    this.display.classList.remove('is-locked', 'is-submitted');
    this.setDisabled(false);
    this.render();
  }

  /** Блокировка: время вышло или ответ отправлен (изменить ответ больше нельзя). */
  lock({ submitted = false } = {}) {
    this.locked = true;
    this.setDisabled(true);
    this.display.classList.add('is-locked');
    this.display.classList.toggle('is-submitted', submitted);
    this.render();
  }

  /** Сервер отклонил ответ из-за формата — даём исправить. */
  unlock() {
    this.locked = false;
    this.display.classList.remove('is-locked', 'is-submitted');
    this.setDisabled(false);
    this.render();
  }
}
