// What every screen uses: building elements, talking to the server, writing times.

export function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key === 'class') node.className = value;
    else if (key in node && typeof value !== 'string') node[key] = value;
    else node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

export function icon(name) {
  const paths = {
    play: 'M7 4v16l13-8z', pause: 'M6 4h4v16H6zM14 4h4v16h-4z',
  };
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', paths[name]);
  path.setAttribute('fill', 'currentColor');
  svg.append(path);
  return svg;
}

export async function api(path, { method = 'GET', body } = {}) {
  let response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error('Soni2 Audio Quality no responde. Comprueba que el programa sigue abierto.');
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : `No se ha podido hacer (${response.status}).`);
  }
  return data;
}

/** Milliseconds as a person reads them: 1:02:03, with tenths when the moment matters. */
export function time(ms, tenths = false) {
  if (ms === null || ms === undefined) return '';
  const total = Math.max(0, ms) / 1000;
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor(total / 60) % 60;
  const seconds = tenths ? (total % 60).toFixed(2).padStart(5, '0').replace('.', ',') : String(Math.floor(total % 60)).padStart(2, '0');
  return `${hours ? `${hours}:${String(minutes).padStart(2, '0')}` : minutes}:${seconds}`;
}

export const count = (number, one, many) => `${number.toLocaleString('es-ES')} ${number === 1 ? one : many}`;

export function size(bytes) {
  return bytes > 1e6 ? `${(bytes / 1e6).toLocaleString('es-ES', { maximumFractionDigits: 1 })} MB`
    : `${Math.max(1, Math.round(bytes / 1000)).toLocaleString('es-ES')} kB`;
}

/** Told to a screen reader without moving the person from where they are. */
export function say(text) {
  document.getElementById('live').textContent = text;
}

let hide;
export function toast(text) {
  const box = document.getElementById('toast');
  clearTimeout(hide);
  box.replaceChildren(h('p', {}, text));
  hide = setTimeout(() => box.replaceChildren(), 7000);
}

/** Run something that can fail, and tell the person if it does. */
export async function attempt(work, button) {
  if (button) button.disabled = true;
  try {
    return await work();
  } catch (error) {
    toast(error.message);
    return undefined;
  } finally {
    if (button) button.disabled = false;
  }
}

export function verdictWords(verdict) {
  const parts = [];
  if (verdict.errors) parts.push(count(verdict.errors, 'error', 'errores'));
  if (verdict.warnings) parts.push(count(verdict.warnings, 'aviso', 'avisos'));
  if (verdict.marks) parts.push(count(verdict.marks, 'marca tuya', 'marcas tuyas'));
  return parts.length ? parts.join(' y ').replace(/ y (?=.* y )/, ', ') : 'Sin errores';
}
