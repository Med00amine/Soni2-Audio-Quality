// What can be done with one sentence: move where its voice begins and ends, put its text right, or mark it.

import { api, attempt, h, time } from './lib.js';

const AROUND = 1500;

export function openEditor({ unit, path, player, editable, marks, update, onclose }) {
  const element = h('section', { class: 'editor', 'aria-label': 'Frase elegida' });
  let frame;
  const close = () => {
    cancelAnimationFrame(frame);
    element.remove();
    onclose();
  };
  element.append(h('header', {}, h('h3', {}, 'Frase elegida'),
    h('button', { class: 'button small', type: 'button', onclick: close }, 'Cerrar')));

  for (const clip of unit.clips) element.append(cut(clip));
  if (!unit.clips.length) element.append(h('p', {}, 'Esta frase no tiene audio.'));

  if (editable && unit.editable) {
    const area = h('textarea', { id: 'edit-text' }, unit.text);
    const save = h('button', { class: 'button', type: 'submit' }, 'Guardar texto');
    element.append(h('form', { onsubmit: (event) => {
      event.preventDefault();
      attempt(async () => update(await api(`${path}/text`, { method: 'POST', body: { unit: unit.unit, text: area.value } }), 'Texto guardado'), save);
    } }, h('div', { class: 'field' }, h('label', { for: 'edit-text' }, 'Texto'), area), h('div', {}, save)));
  }

  const kind = h('select', { id: 'mark-kind' }, Object.entries(marks).map(([key, label]) => h('option', { value: key }, label)));
  const note = h('input', { id: 'mark-note' });
  const add = h('button', { class: 'button', type: 'submit' }, 'Marcar');
  element.append(h('form', { onsubmit: (event) => {
    event.preventDefault();
    attempt(async () => update(await api(`${path}/marks`, { method: 'POST', body: { unit: unit.unit, kind: kind.value, note: note.value } }), 'Frase marcada'), add);
  } }, h('div', { class: 'two' },
    h('div', { class: 'field' }, h('label', { for: 'mark-kind' }, 'Qué has oído mal'), kind),
    h('div', { class: 'field' }, h('label', { for: 'mark-note' }, 'Nota para el proveedor (opcional)'), note)), h('div', {}, add)));
  return { element, close, unit: unit.unit };

  /** The voice around the clip, with its two edges to move. */
  function cut(clip) {
    let { begin, end } = clip;
    const from = Math.max(0, begin - AROUND);
    let to = end + AROUND;
    let shape = [];
    const canvas = h('canvas', { 'aria-hidden': 'true' });
    const begins = h('output', {});
    const ends = h('output', {});
    const save = h('button', { class: 'button', type: 'button', disabled: true, onclick: () => attempt(async () => {
      await update(await api(`${path}/clip`, { method: 'POST', body: { index: clip.index, begin, end } }), 'Corte guardado');
    }, save) }, 'Guardar corte');

    const set = (which, ms) => {
      if (which === 'begin') begin = Math.round(Math.max(from, Math.min(ms, end - 50)));
      else end = Math.round(Math.max(begin + 50, Math.min(ms, to)));
      save.disabled = begin === clip.begin && end === clip.end;
      draw();
    };
    const nudge = (which, by, label) => h('button', { class: 'button small', type: 'button', 'aria-label': `${which === 'begin' ? 'Principio' : 'Final'} ${by < 0 ? 'antes' : 'después'}`,
      onclick: () => set(which, (which === 'begin' ? begin : end) + by) }, label);

    function draw() {
      begins.textContent = time(begin, true);
      ends.textContent = time(end, true);
      const { clientWidth: width, clientHeight: height } = canvas;
      if (!width) return;
      const scale = window.devicePixelRatio || 1;
      canvas.width = width * scale;
      canvas.height = height * scale;
      const pen = canvas.getContext('2d');
      pen.scale(scale, scale);
      const x = (ms) => ((ms - from) / (to - from)) * width;
      const wide = width / Math.max(1, shape.length);
      shape.forEach((level, index) => {
        const inside = index * wide >= x(begin) && index * wide <= x(end);
        pen.fillStyle = inside ? '#ffd60a' : '#767d89';
        const tall = Math.max(1, level * (height - 16));
        pen.fillRect(index * wide, (height - tall) / 2, Math.max(1, wide - 0.5), tall);
      });
      pen.fillStyle = '#fff';
      for (const [edge, side] of [[begin, 1], [end, -1]]) {
        pen.fillRect(x(edge) - 1.5, 0, 3, height);
        pen.fillRect(side > 0 ? x(edge) : x(edge) - 10, 0, 10, 14);
      }
      if (player.playing && player.stop !== null) pen.fillRect(x(player.audio.currentTime * 1000), 0, 1, height);
    }

    const tick = () => {
      if (player.playing) draw();
      frame = requestAnimationFrame(tick);
    };
    if (editable) {
      const at = (event) => from + (event.offsetX / canvas.clientWidth) * (to - from);
      let held = null;
      canvas.addEventListener('pointerdown', (event) => {
        held = Math.abs(at(event) - begin) < Math.abs(at(event) - end) ? 'begin' : 'end';
        canvas.setPointerCapture(event.pointerId);
        set(held, at(event));
      });
      canvas.addEventListener('pointermove', (event) => { if (held) set(held, at(event)); });
      canvas.addEventListener('pointerup', () => { held = null; });
      canvas.addEventListener('pointercancel', () => { held = null; });
    } else canvas.style.cursor = 'default';

    attempt(async () => {
      const wave = await api(`${path}/wave?audio=${encodeURIComponent(clip.audio)}&begin=${from}&end=${to}`);
      shape = wave.shape;
      to = Math.min(to, wave.ms);
      draw();
      cancelAnimationFrame(frame);
      tick();
    });
    const hear = (a, b, label) => h('button', { class: 'button small', type: 'button', onclick: () => player.stretch(clip.audio, a(), b()) }, label);
    return h('div', {}, canvas,
      h('div', { class: 'edges' },
        h('div', {}, 'Empieza en ', begins, editable && h('div', { class: 'row' }, nudge('begin', -50, '− 0,05 s'), nudge('begin', 50, '+ 0,05 s'))),
        h('div', {}, 'Acaba en ', ends, editable && h('div', { class: 'row' }, nudge('end', -50, '− 0,05 s'), nudge('end', 50, '+ 0,05 s')))),
      h('div', { class: 'row', style: 'margin-top:.9rem' }, hear(() => begin, () => end, 'Oír la frase'),
        hear(() => Math.max(0, end - 700), () => Math.min(to, end + 900), 'Oír el final y lo que sigue'), editable && save));
  }
}
