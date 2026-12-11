// Which screen is showing, the way in for a book, and its journey through the tests.

import { openBook } from './book.js';
import { api, attempt, count, h, say, size, toast, verdictWords } from './lib.js';

const main = document.getElementById('main');
const nav = document.getElementById('top-nav');
let leave = () => {};
let uploading = null;

async function route() {
  leave();
  leave = () => {};
  const id = location.hash.match(/^#\/libro\/([0-9a-f]{12})$/)?.[1];
  nav.replaceChildren();
  if (location.hash === '#/libros') return tested();
  if (!id) return home();
  another();
  if (uploading === id) return undefined;
  main.replaceChildren(h('p', { class: 'running' }, 'Abriendo…'));
  const status = await attempt(() => api(`/books/${id}/status`));
  if (!status) {
    location.hash = '#/';
    return undefined;
  }
  return status.working || status.error || !status.verdict ? follow(id, status) : show(id);
}

const another = () => nav.replaceChildren(h('a', { href: '#/' }, 'Probar otro libro'));

async function show(id) {
  const view = await attempt(() => api(`/books/${id}`));
  if (!view) return;
  if (!view.result) {
    follow(id, view);
    return;
  }
  document.title = `${view.result.title} · Soni2 Audio Quality`;
  leave = await openBook(main, view, (status) => follow(id, status));
  main.focus({ preventScroll: true });
}

// ------------------------------------------------------------------- home

async function home() {
  document.title = 'Soni2 Audio Quality';
  const folder = h('input', { type: 'file', class: 'hidden', tabindex: '-1', 'aria-hidden': 'true', webkitdirectory: true, multiple: true,
    onchange: () => begin([...folder.files].map((file) => ({ file, path: file.webkitRelativePath || file.name }))) });
  const zip = h('input', { type: 'file', class: 'hidden', tabindex: '-1', 'aria-hidden': 'true', accept: '.zip,.epub', onchange: () => begin([...zip.files].map((file) => ({ file, path: file.name }))) });
  const drop = h('section', { class: 'drop', 'aria-labelledby': 'drop-title',
    ondragover: (event) => { event.preventDefault(); drop.classList.add('over'); },
    ondragleave: (event) => { if (!drop.contains(event.relatedTarget)) drop.classList.remove('over'); },
    ondrop: async (event) => {
      event.preventDefault();
      drop.classList.remove('over');
      begin(await dropped(event.dataTransfer));
    } },
    h('h1', { id: 'drop-title' }, 'Trae el audiolibro y lo escuchamos.'),
    h('p', {}, 'Arrastra aquí la carpeta tal como te la han entregado, o su ZIP. Vale de cualquier proveedor. La prueba empieza sola y tu original no se toca.'),
    h('div', { class: 'row' },
      h('button', { class: 'button main', type: 'button', onclick: () => folder.click() }, 'Elegir carpeta'),
      h('button', { class: 'button', type: 'button', onclick: () => zip.click() }, 'Elegir ZIP'), folder, zip));
  main.replaceChildren(h('div', { class: 'home' }, drop));
  nav.replaceChildren(h('a', { href: '#/libros' }, 'Libros anteriores'));
}

/** The books already tested, on their own page: coming in is for testing. */
async function tested() {
  document.title = 'Libros anteriores · Soni2 Audio Quality';
  another();
  const list = h('div', { class: 'home' }, h('h1', {}, 'Libros anteriores'));
  main.replaceChildren(list);
  const books = await attempt(() => api('/books'));
  if (!books) return;
  if (!books.length) {
    list.append(h('p', {}, 'Todavía no has probado ningún libro.'));
    return;
  }
  list.append(h('ul', { class: 'books' }, books.map((book) => {
    const row = h('li', {},
      h('div', {}, h('a', { href: `#/libro/${book.id}` }, book.title),
        h('small', {}, `${new Date(book.created).toLocaleDateString('es-ES', { day: 'numeric', month: 'long' })}${book.changes ? `, ${count(book.changes, 'cambio hecho', 'cambios hechos')}` : ''}`)),
      book.verdict ? h('span', { class: `state ${book.verdict.status}` }, verdictWords(book.verdict))
        : h('span', { class: 'soft' }, book.working ? 'Probándose' : 'Sin terminar'),
      h('button', { class: 'button small', type: 'button', 'aria-label': `Borrar ${book.title}`, onclick: (event) => attempt(async () => {
        if (!confirm(`¿Borrar «${book.title}» de Soni2 Audio Quality? Se pierden sus correcciones y marcas. Tu archivo original no se toca.`)) return;
        await api(`/books/${book.id}`, { method: 'DELETE' });
        row.remove();
        say('Libro borrado');
      }, event.currentTarget) }, 'Borrar'));
    return row;
  })));
}

/** Every file of what was dropped, going into its folders. */
async function dropped(transfer) {
  const entries = [...transfer.items].map((item) => item.webkitGetAsEntry?.()).filter(Boolean);
  const found = [];
  async function walk(entry) {
    if (entry.isFile) {
      const file = await new Promise((resolve, reject) => { entry.file(resolve, reject); });
      found.push({ file, path: entry.fullPath.replace(/^\//, '') });
      return;
    }
    const reader = entry.createReader();
    for (;;) {
      // A folder gives its files in batches, until one comes empty.
      const batch = await new Promise((resolve, reject) => { reader.readEntries(resolve, reject); });
      if (!batch.length) break;
      for (const child of batch) await walk(child);
    }
  }
  for (const entry of entries) await walk(entry);
  return found;
}

// --------------------------------------------------------------- uploading

async function begin(files) {
  if (!files.length) return;
  const total = files.reduce((sum, { file }) => sum + file.size, 0);
  const first = files[0].path;
  const name = files.length === 1 ? first.replace(/\.(zip|epub)$/i, '').split('/').pop() : first.includes('/') ? first.split('/')[0] : 'Audiolibro';
  let id;
  const sent = new Map();
  const requests = new Set();
  let stopped = false;
  try {
    ({ id } = await api('/books', { method: 'POST', body: { name } }));
    uploading = id;
    history.pushState(null, '', `#/libro/${id}`);
    nav.replaceChildren(h('a', { href: '#/' }, 'Cancelar'));
    leave = () => {
      stopped = true;
      requests.forEach((request) => request.abort());
    };
    const screen = pipeline(name);
    const queue = [...files];
    const send = async () => {
      while (queue.length && !stopped) {
        const { file, path } = queue.shift();
        await put(id, file, path, requests, (bytes) => {
          sent.set(path, bytes);
          const done = [...sent.values()].reduce((sum, value) => sum + value, 0);
          screen.set('upload', done, total, `${size(done)} de ${size(total)}`);
        });
      }
    };
    await Promise.all([send(), send(), send(), send()]);
    if (stopped) throw new Error('Subida cancelada.');
    const status = await api(`/books/${id}/start`, { method: 'POST' });
    uploading = null;
    another();
    follow(id, status, screen);
  } catch (error) {
    uploading = null;
    requests.forEach((request) => request.abort());
    toast(error.message);
    if (id) api(`/books/${id}`, { method: 'DELETE' }).catch(() => {});
    if (location.hash === `#/libro/${id}`) location.hash = '#/';
  }
}

function put(id, file, path, requests, progress) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    requests.add(request);
    request.open('PUT', `/api/books/${id}/files?path=${encodeURIComponent(path)}`);
    request.upload.onprogress = (event) => progress(event.loaded);
    request.onload = () => {
      requests.delete(request);
      progress(file.size);
      if (request.status < 300) resolve();
      else {
        let detail;
        try { detail = JSON.parse(request.responseText).detail; } catch { /* not from Soni2 Audio Quality */ }
        reject(new Error(detail || `No se ha podido subir «${path}».`));
      }
    };
    request.onerror = () => reject(new Error(`Se cortó la subida de «${path}».`));
    request.onabort = () => reject(new Error('Subida cancelada.'));
    request.send(file);
  });
}

// ---------------------------------------------------------------- pipeline

const STAGES = [
  ['upload', 'Recibir', 'Copiando los archivos'], ['open', 'Abrir', 'Sacando el libro de su envoltorio'],
  ['read', 'Reconocer', 'Viendo qué formato es y cómo está ordenado'], ['listen', 'Escuchar', 'Oyendo cada audio de principio a fin'],
  ['check', 'Comprobar', 'Comparando la voz, el texto, el índice y los tiempos'],
];
const FIXING = [['listen', 'Escuchar', 'Oyendo el audio'], ['fix', 'Corregir', 'Escribiendo las correcciones'],
  ['check', 'Comprobar', 'Probando el libro otra vez']];

function pipeline(title, stages = STAGES) {
  const rows = stages.map(([key, label, detail]) => {
    const note = h('small', {}, detail);
    const bar = h('progress', { max: 1, 'aria-label': label, hidden: true });
    return { key, label, note, bar, detail, row: h('li', {}, h('span', {}, label), note, bar) };
  });
  main.replaceChildren(h('div', { class: 'running' }, h('h1', { tabindex: '-1' }, title), h('ol', { class: 'stages' }, rows.map((item) => item.row))));
  main.querySelector('h1').focus({ preventScroll: true });
  let current = '';
  const screen = {
    set(stage, done, total, words) {
      let at = rows.findIndex((item) => item.key === stage);
      if (at < 0) at = 0;
      rows.forEach((item, index) => {
        item.row.className = index < at ? 'done' : index === at ? 'now' : '';
        item.row.toggleAttribute('aria-current', index === at);
        item.bar.hidden = index !== at;
        if (index !== at) item.note.textContent = item.detail;
      });
      const { bar, note, label, detail } = rows[at];
      if (total) bar.value = done / total;
      else bar.removeAttribute('value');
      note.textContent = total ? words || `${done} de ${total}` : detail;
      if (current !== stage) say(label);
      current = stage;
    },
  };
  screen.set(stages[0][0], 0, 0);
  return screen;
}

function follow(id, status, screen) {
  let timer;
  let stopped = false;
  leave = () => { stopped = true; clearTimeout(timer); };
  const fixing = status.verdict !== null;
  const view = screen || pipeline(status.title, fixing ? FIXING : STAGES);
  async function look(latest) {
    if (stopped) return;
    if (latest.error) {
      if (latest.verdict) {
        toast(latest.error);
        show(id);
        return;
      }
      main.replaceChildren(h('div', { class: 'running', role: 'alert' }, h('h1', {}, 'Este libro no se puede probar'), h('p', {}, latest.error),
        h('div', { class: 'row' }, h('a', { class: 'button main', href: '#/' }, 'Probar otro'))));
      return;
    }
    if (!latest.working) {
      say('Prueba terminada');
      show(id);
      return;
    }
    view.set(latest.progress.stage, latest.progress.done, latest.progress.total);
    timer = setTimeout(async () => {
      try {
        look(await api(`/books/${id}/status`));
      } catch (error) {
        toast(error.message);
        timer = setTimeout(() => look(latest), 3000);
      }
    }, 400);
  }
  look(status);
}

window.addEventListener('hashchange', route);
window.addEventListener('dragover', (event) => event.preventDefault());
window.addEventListener('drop', (event) => event.preventDefault());
route();
