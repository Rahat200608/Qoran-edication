// Панель администратора: окно подтверждения опасных действий, даты в местном времени,
// загрузка изображений к вопросам.
// Форма с data-confirm не отправится, пока пользователь не подтвердит действие.
//   data-confirm            — основной текст
//   data-confirm-title      — заголовок окна
//   data-confirm-items      — JSON-массив строк: что именно будет удалено
//   data-confirm-items-from — id <select>, чей выбранный option[data-summary] добавить в список
//   data-confirm-keep       — что сохранится
//   data-confirm-button     — текст кнопки подтверждения
import { el, toast } from '../ui.js';

let dialog = null;

function buildDialog() {
  const node = el('dialog', { className: 'confirm-dialog', attrs: { 'aria-labelledby': 'confirm-title' } }, [
    el('form', { className: 'confirm-dialog__body', attrs: { method: 'dialog' } }, [
      el('div', { className: 'confirm-dialog__icon', text: '⚠️', attrs: { 'aria-hidden': 'true' } }),
      el('h2', { className: 'confirm-dialog__title h3', attrs: { id: 'confirm-title' } }),
      el('p', { className: 'confirm-dialog__text' }),
      el('ul', { className: 'confirm-dialog__items' }),
      el('p', { className: 'confirm-dialog__keep' }),
      el('div', { className: 'btn-row confirm-dialog__buttons' }, [
        el('button', { className: 'btn btn--ghost', text: 'Жокко чыгаруу', attrs: { value: 'cancel', type: 'submit' } }),
        el('button', { className: 'btn btn--danger confirm-dialog__ok', attrs: { value: 'ok', type: 'submit' } }),
      ]),
    ]),
  ]);
  document.body.append(node);
  return node;
}

function itemsFor(form) {
  let items = [];
  try {
    items = JSON.parse(form.dataset.confirmItems ?? '[]');
  } catch {
    items = [];
  }
  const select = form.dataset.confirmItemsFrom && document.getElementById(form.dataset.confirmItemsFrom);
  const summary = select?.selectedOptions[0]?.dataset.summary;
  if (summary) items.push(summary);
  return items;
}

function askConfirmation(form) {
  if (typeof HTMLDialogElement !== 'function') {
    return Promise.resolve(window.confirm(form.dataset.confirm));
  }
  dialog ??= buildDialog();
  dialog.querySelector('.confirm-dialog__title').textContent = form.dataset.confirmTitle ?? 'Аракетти ырастаңыз';
  dialog.querySelector('.confirm-dialog__text').textContent = form.dataset.confirm;
  const list = dialog.querySelector('.confirm-dialog__items');
  const items = itemsFor(form);
  list.replaceChildren(...items.map((text) => el('li', { text })));
  list.hidden = items.length === 0;
  const keep = dialog.querySelector('.confirm-dialog__keep');
  keep.textContent = form.dataset.confirmKeep ?? '';
  keep.hidden = !form.dataset.confirmKeep;
  dialog.querySelector('.confirm-dialog__ok').textContent = form.dataset.confirmButton ?? 'Ырастоо';

  // Решение принимаем синхронно по нажатой кнопке, а не по событию close:
  // close ставится в очередь и может задержаться в фоновой вкладке.
  return new Promise((resolve) => {
    const body = dialog.querySelector('form');
    const finish = (ok) => {
      body.removeEventListener('submit', onSubmit);
      dialog.removeEventListener('cancel', onCancel);
      resolve(ok);
    };
    const onSubmit = (event) => finish(event.submitter?.value === 'ok');
    const onCancel = () => finish(false); // Escape
    body.addEventListener('submit', onSubmit);
    dialog.addEventListener('cancel', onCancel);
    dialog.showModal();
    dialog.querySelector('.btn--ghost').focus(); // безопасный выбор по умолчанию
  });
}

document.addEventListener('submit', async (event) => {
  const form = event.target.closest('form[data-confirm]');
  if (!form || form.dataset.confirmed === '1') return;
  event.preventDefault();
  const submitter = event.submitter;
  if (await askConfirmation(form)) {
    form.dataset.confirmed = '1';
    form.requestSubmit(submitter && form.contains(submitter) ? submitter : undefined);
  }
});

// ------------------------------------------------------------------ даты
// Время хранится в UTC; показываем в часовом поясе устройства.
const dateFormat = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit' });
for (const node of document.querySelectorAll('time[data-local-time]')) {
  const value = new Date(node.getAttribute('datetime'));
  if (!Number.isNaN(value.getTime())) node.textContent = dateFormat.format(value);
}

// ------------------------------------------------------------------ загрузка изображения к вопросу
const ALLOWED_TYPES = ['image/jpeg', 'image/png', 'image/webp'];
const ALLOWED_EXT = /\.(jpe?g|png|webp)$/i;

for (const widget of document.querySelectorAll('[data-image-upload]')) {
  const input = widget.querySelector('[data-input]');
  const preview = widget.querySelector('[data-preview]');
  const empty = widget.querySelector('[data-empty]');
  const fileName = widget.querySelector('[data-file-name]');
  const removeButton = widget.querySelector('[data-remove]');
  const removeFlag = widget.querySelector('[data-remove-flag]');
  const pickText = widget.querySelector('[data-pick-text]');
  const errorEl = widget.querySelector('[data-error]');
  const dropzone = widget.querySelector('[data-dropzone]');
  const maxBytes = Number(widget.dataset.maxBytes) || 5 * 1024 * 1024;
  const originalSrc = preview.getAttribute('src');
  let objectUrl = null;

  const showError = (message) => {
    errorEl.textContent = message ?? '';
    errorEl.hidden = !message;
  };

  const render = (src, name = '') => {
    if (objectUrl && src !== objectUrl) {
      URL.revokeObjectURL(objectUrl);
      objectUrl = null;
    }
    preview.hidden = !src;
    if (src) preview.src = src;
    else preview.removeAttribute('src');
    empty.hidden = Boolean(src);
    removeButton.hidden = !src;
    pickText.textContent = src ? 'Сүрөттү алмаштыруу' : 'Сүрөт жүктөө';
    fileName.textContent = name;
  };

  const validate = (file) => {
    if (!ALLOWED_TYPES.includes(file.type) && !ALLOWED_EXT.test(file.name)) {
      return 'JPG, JPEG, PNG же WebP гана жүктөсө болот';
    }
    if (file.size > maxBytes) {
      return `Файл өтө чоң: ${(file.size / 1048576).toFixed(1)} МБ. Эң көп — ${Math.round(maxBytes / 1048576)} МБ`;
    }
    if (file.size === 0) return 'Файл бош';
    return null;
  };

  const useFile = (file) => {
    const error = validate(file);
    if (error) {
      input.value = '';
      showError(error);
      return;
    }
    showError(null);
    removeFlag.value = '';
    objectUrl = URL.createObjectURL(file);
    render(objectUrl, `${file.name} · ${(file.size / 1024).toFixed(0)} КБ — суроо менен кошо сакталат`);
  };

  input.addEventListener('change', () => {
    const file = input.files?.[0];
    if (file) useFile(file);
  });

  removeButton.addEventListener('click', () => {
    input.value = '';
    showError(null);
    removeFlag.value = originalSrc ? '1' : '';
    render(null, originalSrc ? 'Сактаганда сүрөт өчүрүлөт' : '');
  });

  // Перетаскивание файла на компьютере
  dropzone.addEventListener('dragover', (event) => {
    event.preventDefault();
    dropzone.classList.add('is-dragover');
  });
  dropzone.addEventListener('dragleave', () => dropzone.classList.remove('is-dragover'));
  dropzone.addEventListener('drop', (event) => {
    event.preventDefault();
    dropzone.classList.remove('is-dragover');
    const file = event.dataTransfer?.files?.[0];
    if (!file) return;
    const transfer = new DataTransfer();
    transfer.items.add(file);
    input.files = transfer.files;
    useFile(file);
  });
}

// ------------------------------------------------------------------ копирование ссылки (комната управления)
async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }
  // по адресу http://<IP> API буфера обмена недоступен — запасной способ
  const area = el('textarea', { attrs: { readonly: '', 'aria-hidden': 'true' } });
  area.value = text;
  area.style.position = 'fixed';
  area.style.opacity = '0';
  document.body.append(area);
  area.select();
  const ok = document.execCommand('copy');
  area.remove();
  if (!ok) throw new Error('copy failed');
}

document.addEventListener('click', async (event) => {
  const button = event.target.closest('[data-copy]');
  if (!button) return;
  try {
    await copyText(button.dataset.copy);
    toast('Шилтеме көчүрүлдү', 'success');
  } catch {
    toast('Шилтемени көчүрүү мүмкүн болгон жок', 'error');
  }
});

// ------------------------------------------------------------------ настройки игры (комната ожидания)
// Предпросмотр только показывает формулу; баллы начисляет сервер.
for (const form of document.querySelectorAll('[data-score-preview]')) {
  const base = form.elements.base_points;
  const bonus = form.querySelector('[data-bonus-max]');
  const toggle = form.querySelector('[data-bonus-toggle]');
  const preview = form.querySelector('[data-preview]');
  const delay = form.querySelector('[data-advance-delay]');
  const questions = Number(form.dataset.questions) || 0;
  const num = (input) => Math.max(0, Number.parseInt(input.value, 10) || 0);

  const render = () => {
    const bonusOn = toggle.checked;
    bonus.disabled = !bonusOn;
    const max = num(base) + (bonusOn ? num(bonus) : 0);
    const half = num(base) + (bonusOn ? Math.round(num(bonus) / 2) : 0);
    preview.textContent = bonusOn
      ? `Бир суроого эң көп: ${max} (туура жооп үчүн ${num(base)} + ылдамдык үчүн ${num(bonus)}гө чейин). `
        + `Убакыттын ортосундагы жооп: ${half}. ${questions} суроолуу оюнда: ${max * questions}гө чейин.`
      : `Туура жооп үчүн: ${max} упай, ылдамдыкка карабай. ${questions} суроолуу оюнда: ${max * questions}гө чейин.`;
    const manual = form.querySelector('[data-advance-mode]:checked')?.value === 'manual';
    if (delay) delay.hidden = manual; // у «Арабча окуу» переход всегда ручной — поля паузы нет
  };
  form.addEventListener('input', render);
  form.addEventListener('change', render);
  render();
}
