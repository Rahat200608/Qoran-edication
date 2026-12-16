// Вход в игру, шаг 2 — регистрация игрока: POST /api/v1/rooms/<pin>/players → токен в sessionStorage → экран игры
import { request } from '../api.js';
import { playerStore } from '../ui.js';

const page = document.getElementById('nickname-page');
const form = document.getElementById('nickname-form');
const input = document.getElementById('nickname');
const errorEl = document.getElementById('nickname-error');
const { pin, playUrl } = page.dataset;

// Уже зарегистрированы в этой игре (например, перезагрузили вкладку) — сразу в игру
if (playerStore.get(pin)?.token) {
  window.location.replace(playUrl);
}

const showError = (message) => {
  errorEl.textContent = message;
  errorEl.hidden = !message;
  input.setAttribute('aria-invalid', message ? 'true' : 'false');
};

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const nickname = input.value.trim().replace(/\s+/g, ' ');
  if (nickname.length < 2 || nickname.length > 20) {
    showError('Никнейм должен содержать от 2 до 20 символов');
    input.focus();
    return;
  }
  const button = form.querySelector('button[type="submit"]');
  button.disabled = true;
  showError('');
  try {
    const data = await request(`/api/v1/rooms/${pin}/players`, { method: 'POST', body: { nickname } });
    playerStore.set(pin, data);
    window.location.assign(playUrl);
  } catch (error) {
    showError(error.message);
    button.disabled = false;
    input.focus();
  }
});
