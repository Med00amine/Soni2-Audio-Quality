// One book: its mistakes on one side, its text on the other, and its voice across the top.

import { openEditor } from './editor.js';
import { api, attempt, count, h, icon, say, size, time, toast, verdictWords } from './lib.js';
import { Player } from './player.js';

const INLINE = new Set(['sent', 'w', 'span', 'a', 'noteref', 'annoref', 'em', 'strong']);
const HEADING = /^(h[1-6]|hd|doctitle|docauthor)$/;
const FIELD_NAMES = {
  'dc:Title': 'Título', 'dc:Creator': 'Autor', 'dc:Publisher': 'Editor del audiolibro', 'dc:Date': 'Fecha del audiolibro',
  'dc:Language': 'Idioma', 'dc:Identifier': 'Identificador', 'dc:Subject': 'Materia', 'dc:Source': 'ISBN del original',
  'dc:Rights': 'Derechos', 'dc:Description': 'Descripción', 'dc:Contributor': 'Colaborador',
  'dtb:sourceTitle': 'Título del original', 'dtb:sourcePublisher': 'Editorial del original', 'dtb:sourceDate': 'Fecha del original',
  'dtb:sourceEdition': 'Edición del original', 'dtb:narrator': 'Voz', 'dtb:producer': 'Productor', 'dtb:producedDate': 'Fecha de producción',
};
const FIELD_HINTS = { 'dc:Date': 'AAAA-MM-DD', 'dtb:sourceDate': 'AAAA-MM-DD', 'dtb:producedDate': 'AAAA-MM-DD', 'dc:Language': 'es-ES' };

let rules;

export async function openBook(main, first, follow) {
  rules ||= await api('/catalogue');
  let view = first;
  let strip = { ms: 0, shape: [], places: {}, sections: [] };
  let structure = null;
  let section = -1;
  let queue = [];
  let nodes = new Map();
  let editor = null;
  let tab = 'faults';
  let now = null;
  let closed = false;
  const open = new Set();
  const shown = { error: true, warning: true };
  const path = `/books/${view.id}`;
  const editable = () => view.result.format === 'daisy3';

  const player = new Player({
    source: (audio) => `/api${path}/audio?path=${encodeURIComponent(audio)}`,
    onunit: reading,
    onstate: (playing, problem) => {
      play.replaceChildren(icon(playing ? 'pause' : 'play'));
      play.setAttribute('aria-label', playing ? 'Pausar' : 'Escuchar');
      if (problem) toast(problem);
      if (playing) move();
    },
    onend: async () => {
      const next = strip.sections.find((row) => row.index > section && row.begin !== null);
      if (next && await openSection(next.index)) player.from(0);
    },
  });

  // ---------------------------------------------------------------- frame

  const head = h('header', { class: 'head' });
  const canvas = h('canvas', { role: 'slider', tabindex: '0', 'aria-label': 'Posición en el libro', 'aria-valuemin': 0,
    onclick: (event) => seek((event.offsetX / canvas.clientWidth) * strip.ms),
    onkeydown: (event) => {
      const step = { ArrowLeft: -10000, ArrowRight: 10000, PageUp: -60000, PageDown: 60000 }[event.key];
      if (!step) return;
      event.preventDefault();
      seek(position() + step);
    } });
  const play = h('button', { class: 'button main play', type: 'button', 'aria-label': 'Escuchar', onclick: () => player.toggle() }, icon('play'));
  const where = h('div', { class: 'where' }, h('strong', {}, ''), h('span', {}, ''));
  const step = (by, label) => h('button', { class: 'button small', type: 'button', onclick: () => stepFault(by) }, label);
  const speed = h('select', { 'aria-label': 'Velocidad', onchange: () => player.speed(Number(speed.value)) },
    [0.75, 1, 1.25, 1.5, 2].map((rate) => h('option', { value: String(rate), selected: rate === 1 }, `${String(rate).replace('.', ',')}×`)));
  const band = h('section', { class: 'band', 'aria-label': 'Reproductor' }, canvas,
    h('div', { class: 'transport' }, play, where, step(-1, 'Error anterior'), step(1, 'Error siguiente'), speed));

  const TABS = { faults: 'Errores', structure: 'Índice', data: 'Datos', changes: 'Cambios' };
  const tabs = h('div', { class: 'tabs', role: 'tablist', 'aria-label': 'Partes de la prueba' }, Object.entries(TABS).map(([key, label]) =>
    h('button', { type: 'button', role: 'tab', id: `tab-${key}`, 'aria-controls': 'panel', onclick: () => choose(key), onkeydown: (event) => {
      const by = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
      if (!by) return;
      const keys = Object.keys(TABS);
      const to = keys[(keys.indexOf(key) + by + keys.length) % keys.length];
      choose(to);
      document.getElementById(`tab-${to}`).focus();
    } }, label)));
  const panel = h('div', { id: 'panel', role: 'tabpanel' });
  const picker = h('select', { id: 'section', onchange: () => openSection(Number(picker.value)) });
  const text = h('div', { class: 'text', onclick: clicked, onkeydown: keyed });
  const page = h('section', { class: 'page', 'aria-label': 'Texto del libro' },
    h('div', { class: 'page-head' }, h('label', { class: 'field', for: 'section' }, h('span', {}, 'Parte del libro'), picker),
      h('p', { class: 'soft' }, 'Pulsa una frase para oírla, ajustarla o marcarla.')), text);
  main.replaceChildren(head, band, h('div', { class: 'work' }, h('section', { class: 'side', 'aria-label': 'Resultado' }, tabs, panel), page));

  const sized = new ResizeObserver(() => draw());
  sized.observe(canvas);
  const keys = (event) => {
    if (event.key !== ' ' || event.target.closest('button, input, select, textarea, summary, a, dialog, [role=button]')) return;
    event.preventDefault();
    player.toggle();
  };
  document.addEventListener('keydown', keys);

  drawHead();
  choose(tab);
  await reload();
  return () => {
    closed = true;
    document.removeEventListener('keydown', keys);
    sized.disconnect();
    player.close();
  };

  // ----------------------------------------------------------- everything

  /** Take in what changed on the server, leaving the person where they were. */
  async function update(latest, message) {
    view = latest;
    structure = null;
    drawHead();
    choose(tab);
    await reload();
    if (message) say(`${message}. ${verdictWords(view.result.verdict)}.`);
  }

  async function reload() {
    const found = await attempt(() => api(`${path}/strip`));
    if (!found || closed) return;
    strip = found;
    canvas.setAttribute('aria-valuemax', Math.round(strip.ms / 1000));
    picker.replaceChildren(...strip.sections.map((row) => h('option', { value: String(row.index) },
      row.begin === null ? row.title : `${row.title} (${time(row.begin)})`)));
    const start = strip.sections[section] ? section : strip.sections.find((row) => row.begin !== null)?.index ?? 0;
    if (strip.sections.length) await openSection(start, editor?.unit ?? now?.unit);
    draw();
  }

  function drawHead() {
    const { result } = view;
    const { verdict, totals, plan } = result;
    const before = view.history.length && view.first && view.first.errors !== verdict.errors
      ? ` Al llegar tenía ${count(view.first.errors, 'error', 'errores')}.` : '';
    const fixes = Object.values(plan).some((list) => list.length);
    const others = view.books.length > 1 && h('select', { class: 'plain', 'aria-label': 'Libro de la entrega', onchange: () => options({ chosen: Number(others.value) }) },
      view.books.map((name, index) => h('option', { value: String(index), selected: index === view.chosen }, name || 'Principal')));
    head.replaceChildren(
      h('div', {}, h('h1', {}, result.title),
        h('p', { class: 'facts' }, [result.format_label, time(totals.ms), count(totals.audio, 'audio', 'audios'), size(totals.bytes)].join(' · ')),
        h('p', { class: `state ${verdict.status}` }, verdictWords(verdict) + (before ? `.${before}` : ''))),
      h('div', { class: 'row' }, others,
        h('a', { class: 'button', href: `/api${path}/report`, target: '_blank' }, 'Informe'),
        view.history.length > 0 && h('a', { class: fixes ? 'button' : 'button main', href: `/api${path}/download`, download: '' }, 'Descargar corregido'),
        fixes && h('button', { class: 'button main', type: 'button', onclick: askCorrect }, 'Corregir lo automático')));
  }

  async function options(body) {
    const status = await attempt(() => api(`${path}/options`, { method: 'POST', body }));
    if (status) {
      player.pause();
      follow(status);
    } else drawHead();
  }

  function askCorrect() {
    const { plan } = view.result;
    const { audio, ...rest } = plan;
    const convert = h('input', { type: 'checkbox', checked: true });
    const dialog = h('dialog', { 'aria-labelledby': 'correct-title', onclose: () => dialog.remove() }, h('div', {},
      h('h2', { id: 'correct-title' }, 'Esto es lo que se corregirá'),
      Object.keys(rest).length > 0 && h('ul', {}, Object.entries(rest).map(([key, lines]) => h('li', {}, h('strong', {}, rules.fixes[key]),
        lines.slice(0, 4).map((line) => h('p', { class: 'soft' }, line)),
        lines.length > 4 && h('p', { class: 'soft' }, `Y ${lines.length - 4} más.`)))),
      audio && h('label', { class: 'check' }, convert, h('span', {}, h('strong', {}, 'Convertir también el audio'),
        h('span', { class: 'soft' }, ` (${audio[0]}). Tarda más y vuelve a comprimir el sonido.`))),
      h('p', {}, 'Se cambia la copia que hay en Soni2 Audio Quality, no tu original. Puedes deshacerlo en «Cambios».'),
      h('div', { class: 'row' },
        h('button', { class: 'button main', type: 'button', onclick: async (event) => {
          const status = await attempt(() => api(`${path}/correct`, { method: 'POST', body: { audio: Boolean(audio) && convert.checked } }), event.currentTarget);
          if (!status) return;
          dialog.close();
          follow(status);
        } }, 'Corregir'),
        h('button', { class: 'button', type: 'button', onclick: () => dialog.close() }, 'Cancelar'))));
    document.body.append(dialog);
    dialog.showModal();
  }

  // ----------------------------------------------------------------- tabs

  function choose(key) {
    tab = key;
    for (const button of tabs.children) {
      const selected = button.id === `tab-${key}`;
      button.setAttribute('aria-selected', String(selected));
      button.tabIndex = selected ? 0 : -1;
    }
    panel.setAttribute('aria-labelledby', `tab-${key}`);
    ({ faults: drawFaults, structure: drawStructure, data: drawData, changes: drawChanges })[key]();
  }

  function drawFaults() {
    const { issues, counts, plan } = view.result;
    const groups = Map.groupBy ? Map.groupBy(issues, (issue) => issue.rule) : issues.reduce((map, issue) => map.set(issue.rule, [...(map.get(issue.rule) || []), issue]), new Map());
    const parts = [];
    if (view.marks.length) {
      parts.push(h('h2', {}, 'Lo que has marcado'), fold('marks', 'person', 'Marcas al escuchar', view.marks.length, null,
        () => view.marks.map((mark) => faultCase({ ...mark, detail: `${mark.label}: «${mark.text}»` }, mark.note, h('button', { class: 'link', type: 'button', onclick: (event) => attempt(async () => {
          await update(await api(`${path}/marks/${mark.id}`, { method: 'DELETE' }), 'Marca quitada');
        }, event.currentTarget) }, 'Quitar marca')))));
    }
    for (const [category, label] of Object.entries(rules.categories)) {
      const found = [...groups.keys()].map((key) => rules.rules[key]).filter((rule) => rule.category === category && shown[rule.severity])
        .sort((a, b) => a.severity.localeCompare(b.severity) || counts[b.id] - counts[a.id]);
      if (!found.length) continue;
      parts.push(h('h2', {}, label), ...found.map((rule) => fold(rule.id, rule.severity, rule.title, counts[rule.id], rule,
        () => [...groups.get(rule.id).map((issue) => faultCase(issue)),
          counts[rule.id] > groups.get(rule.id).length && h('li', {}, `Y ${count(counts[rule.id] - groups.get(rule.id).length, 'caso más', 'casos más')} iguales.`)].filter(Boolean),
        Boolean(rule.fix && plan[rule.fix]))));
    }
    const filter = (severity, label) => h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: shown[severity], onchange: (event) => {
      shown[severity] = event.currentTarget.checked;
      drawFaults();
      panel.querySelector(`[data-filter=${severity}]`).focus();
    }, 'data-filter': severity }), h('span', {}, label));
    const { errors, warnings } = view.result.verdict;
    panel.replaceChildren(h('div', { class: 'faults' },
      errors > 0 && warnings > 0 && h('div', { class: 'filters' }, filter('error', `Errores (${errors})`), filter('warning', `Avisos (${warnings})`)),
      parts.length ? parts : h('p', { class: 'empty' }, errors || warnings ? 'Marca «Errores» o «Avisos» para verlos.'
        : 'No se ha encontrado nada que corregir. Escucha algunos fragmentos antes de darlo por bueno: si la voz dice bien las palabras solo lo sabe una persona.')));
  }

  function fold(key, severity, title, number, rule, cases, automatic) {
    const body = h('div', {});
    const fill = () => {
      if (!body.childNodes.length) {
        body.append(...[rule && h('div', { class: 'explain' }, h('p', {}, rule.why), h('p', {}, rule.how)), h('ol', { class: 'cases' }, cases())].filter(Boolean));
      }
    };
    const kind = { error: 'Error', warning: 'Aviso', person: 'Tuyo' }[severity];
    const details = h('details', { ontoggle: () => {
      if (details.open) { open.add(key); fill(); } else open.delete(key);
    } }, h('summary', {}, h('span', { class: `mark ${severity}` }), h('strong', {}, h('span', { class: 'hidden' }, `${kind}: `), title,
      automatic && h('span', { class: 'auto' }, 'Se corrige solo')), h('span', { class: 'count' }, number.toLocaleString('es-ES'))), body);
    if (open.has(key)) {
      fill();
      details.open = true;
    }
    return details;
  }

  function faultCase(issue, note, extra) {
    const heard = issue.audio && issue.begin !== null && issue.end > issue.begin;
    const line = issue.file ? `${issue.file}${issue.line ? `, línea ${issue.line}` : ''}` : '';
    const item = h('li', {}, h('span', {}, issue.detail), note && h('span', {}, note),
      h('small', {}, [line, heard && `${issue.audio} ${time(issue.begin, true)}`].filter(Boolean).join(' · ')),
      h('div', { class: 'row' },
        heard && h('button', { class: 'button small', type: 'button', onclick: () => visit(issue, item) }, 'Oír'),
        !heard && issue.unit !== null && issue.unit !== undefined && h('button', { class: 'button small', type: 'button', onclick: () => visit(issue, item) }, 'Ver en el texto'),
        editable() && issue.rule === 'time_gap_voice' && h('button', { class: 'button small', type: 'button', onclick: (event) => attempt(async () => {
          await update(await api(`${path}/gap`, { method: 'POST', body: { previous: issue.data.previous, following: issue.data.next } }), 'Voz incluida');
        }, event.currentTarget) }, 'Incluir esta voz'),
        editable() && issue.data?.name in FIELD_NAMES && h('button', { class: 'button small', type: 'button', onclick: () => {
          choose('data');
          document.getElementById(`field-${issue.data.name}`)?.focus();
        } }, 'Corregir el dato'),
        editable() && issue.data?.nav !== undefined && h('button', { class: 'button small', type: 'button', onclick: async () => {
          await drawStructure(choose('structure'));
          panel.querySelector(`[data-nav="${issue.data.nav}"]`)?.focus();
        } }, 'Ver en el índice'), extra));
    return item;
  }

  async function visit(issue, item) {
    panel.querySelectorAll('.current').forEach((other) => other.classList.remove('current'));
    item?.classList.add('current');
    const at = sectionOf(issue.unit);
    if (at !== undefined && at !== section) await openSection(at);
    if (nodes.has(issue.unit)) select(issue.unit, true);
    if (!issue.audio || issue.begin === null || issue.end <= issue.begin) return;
    const position = queue.findIndex((clip) => clip.unit === issue.unit);
    if (position >= 0) {
      player.at = position;
      reading(queue[position]);
    }
    player.stretch(issue.audio, Math.max(0, issue.begin - 250), issue.end + 250);
  }

  /** What can be heard, in the order of the book, leaving out what is filtered away. */
  function heardFaults() {
    return [...view.result.issues, ...view.marks]
      .filter((issue) => strip.places[issue.unit] !== undefined && (issue.kind || shown[rules.rules[issue.rule].severity]))
      .sort((a, b) => strip.places[a.unit] - strip.places[b.unit] || a.begin - b.begin);
  }

  function stepFault(by) {
    const list = heardFaults();
    if (!list.length) {
      toast('No hay errores que oír en este libro.');
      return;
    }
    let at = list.indexOf(stepFault.last);
    if (at >= 0 && list[at].unit === now?.unit) at += by;
    else {
      const here = position();
      at = by > 0 ? list.findIndex((issue) => strip.places[issue.unit] >= here) : list.findLastIndex((issue) => strip.places[issue.unit] < here);
    }
    if (at < 0 || at >= list.length) {
      toast(by > 0 ? 'No hay más errores hacia delante.' : 'No hay más errores hacia atrás.');
      return;
    }
    stepFault.last = list[at];
    const label = list[at].label || rules.rules[list[at].rule].title;
    say(`${label}. ${list[at].detail || ''}`);
    visit(list[at]);
  }

  async function drawStructure() {
    if (!structure) {
      panel.replaceChildren(h('p', { class: 'soft' }, 'Leyendo el índice…'));
      const found = await attempt(() => api(`${path}/structure`));
      if (!found || tab !== 'structure') return;
      structure = found;
    }
    const points = structure.nav.filter((nav) => nav.kind === 'point');
    const pages = structure.nav.filter((nav) => nav.kind === 'page');
    const { totals } = view.result;
    const entry = (nav) => {
      const go = h('button', { class: 'link', type: 'button', 'data-nav': String(nav.index), disabled: nav.section === undefined || nav.section === null,
        onclick: () => openSection(nav.section) }, nav.title || 'Sin nombre');
      const row = h('li', { style: `padding-left:${(Math.max(1, nav.level) - 1) * 1.4}rem` }, go,
        editable() && h('button', { class: 'button small', type: 'button', 'aria-label': `Cambiar «${nav.title}»`, onclick: () => {
          const input = h('input', { value: nav.title, 'aria-label': 'Nombre en el índice' });
          const form = h('form', { class: 'field', onsubmit: (event) => {
            event.preventDefault();
            attempt(async () => update(await api(`${path}/label`, { method: 'POST', body: { index: nav.index, text: input.value } }), 'Índice corregido'));
          } }, input);
          row.replaceChildren(form, h('button', { class: 'button small main', type: 'button', onclick: () => form.requestSubmit() }, 'Guardar'));
          input.focus();
        } }, 'Cambiar'));
      return row;
    };
    panel.replaceChildren(
      h('h2', {}, count(points.length, 'entrada', 'entradas')),
      points.length ? h('ul', { class: 'tree' }, points.map(entry)) : h('p', {}, 'Este libro no tiene índice.'),
      pages.length > 0 && h('p', { class: 'soft' }, `Páginas: ${count(pages.length, 'marca', 'marcas')}, de la ${pages[0].title} a la ${pages.at(-1).title}.`),
      h('h2', {}, count(totals.files, 'archivo', 'archivos')),
      h('ul', { class: 'files', tabindex: '0', 'aria-label': 'Archivos del libro' }, structure.files.map((file) => h('li', {}, h('span', {}, file.path), h('span', { class: 'soft' }, size(file.bytes))))));
  }

  function drawData() {
    const { fields, issues } = view.result;
    const problems = new Map(issues.filter((issue) => issue.data?.name).map((issue) => [issue.data.name, rules.rules[issue.rule].title + (issue.rule === 'data_invalid' ? `. ${issue.detail}` : '')]));
    if (!editable()) {
      panel.replaceChildren(h('dl', { class: 'facts-list' }, Object.entries(fields).flatMap(([name, value]) => [h('dt', {}, FIELD_NAMES[name] || name), h('dd', {}, value)])),
        h('p', { class: 'soft' }, 'Soni2 Audio Quality solo corrige libros DAISY 3; los demás los prueba.'));
      return;
    }
    const inputs = rules.fields.map((name) => {
      const problem = problems.get(name);
      const input = h('input', { id: `field-${name}`, name, value: fields[name] || '', placeholder: FIELD_HINTS[name], 'aria-invalid': problem ? 'true' : undefined, 'aria-describedby': problem ? `problem-${name}` : undefined });
      return h('div', { class: 'field' }, h('label', { for: `field-${name}` }, FIELD_NAMES[name] || name), input, problem && h('small', { id: `problem-${name}` }, problem));
    });
    const save = h('button', { class: 'button main', type: 'submit' }, 'Guardar datos');
    panel.replaceChildren(h('form', { class: 'form', onsubmit: (event) => {
      event.preventDefault();
      const changed = Object.fromEntries([...new FormData(event.currentTarget)].filter(([name, value]) => value.trim() !== (fields[name] || '')));
      if (!Object.keys(changed).length) {
        toast('No has cambiado ningún dato.');
        return;
      }
      attempt(async () => update(await api(`${path}/fields`, { method: 'POST', body: { fields: changed } }), 'Datos guardados'), save);
    } }, inputs, h('div', {}, save)));
  }

  function drawChanges() {
    if (!view.history.length) {
      panel.replaceChildren(h('p', { class: 'empty' }, 'Todavía no se ha cambiado nada. Aquí verás cada corrección y podrás deshacerla.'));
      return;
    }
    const last = view.history.length - 1;
    panel.replaceChildren(h('ol', { class: 'changes' }, view.history.map((entry, index) => h('li', {},
      h('strong', {}, entry.label), h('span', { class: 'soft' }, ` ${new Date(entry.at).toLocaleTimeString('es-ES', { hour: '2-digit', minute: '2-digit' })}. Antes había ${count(entry.before.errors, 'error', 'errores')} y ${count(entry.before.warnings, 'aviso', 'avisos')}.`),
      h('ul', {}, entry.done.slice(0, 40).map((line) => h('li', {}, line)), entry.done.length > 40 && h('li', {}, `Y ${entry.done.length - 40} más.`)),
      index === last && h('button', { class: 'button small', type: 'button', onclick: (event) => attempt(async () => update(await api(`${path}/undo`, { method: 'POST' }), 'Cambio deshecho'), event.currentTarget) }, 'Deshacer'))).reverse()));
  }

  // ----------------------------------------------------------------- text

  function sectionOf(unit) {
    return strip.sections.find((row) => row.first !== null && unit >= row.first && unit < row.first + row.units)?.index;
  }

  async function openSection(index, keep) {
    const units = await attempt(() => api(`${path}/sections/${index}`));
    if (!units || closed) return false;
    section = index;
    picker.value = String(index);
    let at = strip.sections[index].begin || 0;
    queue = [];
    nodes = new Map();
    const marked = new Set(view.marks.map((mark) => mark.unit));
    const parts = [];
    for (const unit of units) {
      for (const clip of unit.clips) {
        queue.push({ ...clip, unit: unit.unit, start: at });
        at += clip.end - clip.begin;
      }
      const kind = unit.kind.toLowerCase();
      const fault = view.result.flagged[unit.unit];
      const note = [fault && (fault === 'error' ? 'con error' : 'con aviso'), marked.has(unit.unit) && 'marcada'].filter(Boolean).join(', ');
      const node = h('span', { class: ['said', fault, marked.has(unit.unit) && 'marked'].filter(Boolean).join(' '), role: 'button', tabindex: '-1', 'data-unit': String(unit.unit) },
        unit.text || (unit.clips.length ? 'Audio sin texto' : 'Sin texto'), note && h('span', { class: 'hidden' }, ` (${note})`));
      node.unit = unit;
      nodes.set(unit.unit, node);
      if (HEADING.test(kind)) parts.push(h('span', { class: 'title' }, node));
      else if (kind === 'pagenum') parts.push(h('span', { class: 'sheet' }, 'Página ', node));
      else if (INLINE.has(kind)) parts.push(node, ' ');
      else parts.push(h('div', { class: 'block' }, node));
    }
    editor = null;
    text.replaceChildren(...(parts.length ? parts : [h('p', { class: 'soft' }, 'Esta parte no tiene texto ni audio.')]));
    const held = nodes.has(keep) ? keep : undefined;
    const start = Math.max(0, queue.findIndex((clip) => clip.unit === held));
    player.load(queue, start);
    const tabbable = nodes.get(held) || nodes.values().next().value;
    if (tabbable) tabbable.tabIndex = 0;
    now = queue[start] || null;
    place();
    return true;
  }

  function clicked(event) {
    const node = event.target.closest('.said');
    if (!node) return;
    const unit = Number(node.dataset.unit);
    select(unit);
    const at = queue.findIndex((clip) => clip.unit === unit);
    if (at >= 0) {
      player.at = at;
      reading(queue[at]);
      const last = queue.findLast((clip) => clip.unit === unit);
      if (last.audio === queue[at].audio) player.stretch(last.audio, queue[at].begin, last.end);
      else player.from(at);
    }
  }

  function keyed(event) {
    const node = event.target.closest('.said');
    if (!node) return;
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      node.click();
      return;
    }
    const by = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[event.key];
    if (!by) return;
    event.preventDefault();
    const all = [...nodes.values()];
    const next = all[all.indexOf(node) + by];
    if (!next) return;
    node.tabIndex = -1;
    next.tabIndex = 0;
    next.focus();
  }

  function select(unit, scroll) {
    const node = nodes.get(unit);
    editor?.close();
    for (const other of nodes.values()) other.tabIndex = -1;
    node.tabIndex = 0;
    node.classList.add('chosen');
    editor = openEditor({
      unit: node.unit, path, player, editable: editable(), marks: rules.marks, update,
      onclose: () => { node.classList.remove('chosen'); editor = null; },
    });
    (INLINE.has(node.unit.kind.toLowerCase()) ? node : node.parentElement).after(editor.element);
    if (scroll) node.scrollIntoView({ block: 'center' });
  }

  // ---------------------------------------------------------------- voice

  function reading(clip) {
    nodes.get(now?.unit)?.classList.remove('now');
    now = clip;
    const node = nodes.get(clip.unit);
    if (node) {
      node.classList.add('now');
      const { top, bottom } = node.getBoundingClientRect();
      const covered = band.getBoundingClientRect().bottom;
      if (player.playing && !editor && (bottom > innerHeight || top < covered)) {
        window.scrollBy({ top: top - covered - innerHeight / 4, behavior: 'smooth' });
      }
    }
    place();
  }

  function position() {
    return now ? now.start + Math.min(player.fresh ? 0 : player.inside, now.end - now.begin) : 0;
  }

  async function seek(ms) {
    const to = Math.max(0, Math.min(ms, strip.ms - 1));
    const row = strip.sections.find((item) => item.begin !== null && to >= item.begin && to < item.end);
    if (!row) return;
    editor?.close();
    if (row.index !== section && !await openSection(row.index)) return;
    const at = queue.findLastIndex((clip) => clip.start <= to);
    if (at >= 0) player.from(at, to - queue[at].start);
  }

  function move() {
    if (closed || !player.playing) return;
    place();
    requestAnimationFrame(move);
  }

  function place() {
    const here = position();
    where.firstChild.textContent = strip.sections[section]?.title || '';
    where.lastChild.textContent = `${time(here)} de ${time(strip.ms)}`;
    canvas.setAttribute('aria-valuenow', Math.round(here / 1000));
    canvas.setAttribute('aria-valuetext', `${time(here)} de ${time(strip.ms)}, ${strip.sections[section]?.title || ''}`);
    draw(here);
  }

  /** The whole book as its sound: what has been heard in yellow, and under it where the faults are. */
  function draw(here = position()) {
    const { clientWidth: width, clientHeight: height } = canvas;
    if (!width || !strip.ms) return;
    const scale = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(width * scale) || canvas.height !== Math.round(height * scale)) {
      canvas.width = Math.round(width * scale);
      canvas.height = Math.round(height * scale);
    }
    const pen = canvas.getContext('2d');
    pen.setTransform(scale, 0, 0, scale, 0, 0);
    pen.clearRect(0, 0, width, height);
    const tall = height - 18;
    const x = (ms) => (ms / strip.ms) * width;
    const bars = Math.floor(width / 3);
    for (let bar = 0; bar < bars; bar += 1) {
      const from = Math.floor((bar / bars) * strip.shape.length);
      const to = Math.max(from + 1, Math.floor(((bar + 1) / bars) * strip.shape.length));
      const level = Math.max(...strip.shape.slice(from, to)) * tall;
      pen.fillStyle = bar * 3 < x(here) ? '#ffd60a' : '#868d99';
      pen.fillRect(bar * 3, (tall - level) / 2, 2, level);
    }
    pen.fillStyle = '#4a4f59';
    for (const row of strip.sections) if (row.begin) pen.fillRect(x(row.begin), 0, 1, tall);
    const severe = new Set(Object.keys(view.result.flagged).filter((unit) => view.result.flagged[unit] === 'error').map(Number));
    // Errors last, so a notice on the same spot never hides one.
    for (const unit of Object.keys(strip.places).map(Number).sort((a, b) => severe.has(a) - severe.has(b))) {
      const at = Math.max(5, Math.min(width - 5, x(strip.places[unit])));
      pen.beginPath();
      if (severe.has(unit)) {
        pen.fillStyle = '#ff6a61';
        pen.arc(at, height - 7, 5, 0, 7);
        pen.fill();
      } else {
        pen.strokeStyle = '#8db4ff';
        pen.lineWidth = 2;
        pen.moveTo(at, height - 12);
        pen.lineTo(at + 5, height - 7);
        pen.lineTo(at, height - 2);
        pen.lineTo(at - 5, height - 7);
        pen.closePath();
        pen.stroke();
      }
    }
    pen.fillStyle = '#fff';
    pen.fillRect(Math.min(width - 2, x(here)), 0, 2, tall);
  }
}
