import { sweep, skyline } from './engine.js';
let grid;
onmessage = ({ data: m }) => {
  if (m.grid) { grid = m.grid; return; }
  if (m.kind === 'skyline') { postMessage({ id: m.id, r: skyline(m.on ?? grid, m.st) }); return; }
  sweep(grid, m.f, m.st, m.rx, m.stride, m.part, m.parts, m.out);
  // Without cross-origin isolation the main thread gets a copy, so return the completed arrays.
  if (m.out.loss.buffer instanceof ArrayBuffer) {
    postMessage({ id: m.id, out: m.out }, Object.values(m.out).map(a => a.buffer));
  } else postMessage({ id: m.id });
};
