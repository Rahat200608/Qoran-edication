// Обёртка fetch для JSON API ECO QUEST: формат {ok, data | error}
const csrfToken = () => document.querySelector('meta[name="csrf-token"]')?.content ?? '';

export class ApiError extends Error {
  constructor(message, code = 'ERROR', status = 0) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

export async function request(url, { method = 'GET', body, headers = {} } = {}) {
  const init = {
    method,
    credentials: 'same-origin',
    headers: { Accept: 'application/json', 'X-CSRFToken': csrfToken(), ...headers },
  };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(url, init);
  } catch {
    throw new ApiError('Сервер менен байланыш жок. Интернетти текшериңиз.', 'NETWORK');
  }
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok || !payload?.ok) {
    const error = payload?.error ?? {};
    throw new ApiError(error.message ?? `Сервердин катасы (${response.status})`, error.code ?? 'HTTP', response.status);
  }
  return payload.data;
}
