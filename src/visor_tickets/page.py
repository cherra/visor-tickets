"""Página del visor. El QR y los códigos de barras los dibuja bwip-js; sin red queda el texto."""

PAGE = """<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Visor de tickets</title>
<script src="https://cdn.jsdelivr.net/npm/bwip-js@4.6.0/dist/bwip-js-min.js"></script>
<style>
  :root { --bg:#0A0A0A; --surface:#141414; --border:#2A2A2A; --text:#EDEDED; --muted:#9A9A9A; --blue:#1E63AD; }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--text); font:14px system-ui, sans-serif; }
  header { position:sticky; top:0; display:flex; gap:12px; align-items:center; padding:12px 16px;
           background:var(--surface); border-bottom:1px solid var(--border); z-index:1; }
  header h1 { font-size:16px; margin:0; flex:1; }
  header span { color:var(--muted); }
  button { background:var(--blue); color:#fff; border:0; border-radius:8px; padding:8px 14px; font-weight:600; cursor:pointer; }
  main { display:flex; flex-wrap:wrap; gap:24px; padding:16px; align-items:flex-start; }
  .card { display:flex; flex-direction:column; gap:6px; }
  .meta { color:var(--muted); font-size:12px; }
  .paper { background:#fff; color:#111; padding:14px 10px 18px; box-shadow:0 2px 0 #ccc;
           font:16px/1.25 "DejaVu Sans Mono", "Courier New", monospace;
           min-width:0; }
  .row { white-space:pre; min-height:1.25em; }
  .b { font-weight:700; }
  .u { text-decoration:underline; }
  .rev { background:#111; color:#fff; }
  .fontb { font-size:0.75em; }
  .big { display:inline-block; transform-origin:left top; }
  .qr { display:flex; padding:6px 0; }
  .qr canvas, .qr img { image-rendering:pixelated; height:auto; }
  /* En pantalla el QR ocupa poco más de la mitad del ticket, no el rollo entero ni un sello. */
  .qr.is-qr canvas { width:55%; max-width:55%; min-width:0; height:auto; }
  .qr-text { font-size:11px; word-break:break-all; white-space:normal; }
  .raster { display:flex; width:100%; }
  .raster img { display:block; height:auto; image-rendering:pixelated; }
  .cut { border-top:2px dashed #999; margin:10px -10px 0; text-align:center; color:#999; font-size:11px; }
  .event { text-align:center; color:#b45309; font:600 12px system-ui, sans-serif; padding:4px 0; }
  .empty { color:var(--muted); padding:40px 16px; }
</style></head><body>
<header><h1>Visor de tickets</h1><span id="info"></span><button id="clear">Limpiar</button></header>
<main id="list"><p class="empty">Esperando tickets en el puerto __PORT__…</p></main>
<script>
const list = document.getElementById('list');
let seen = -1;
const esc = s => s.replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const attr = s => esc(s).replace(/"/g, '&quot;');
function renderRow(row, head) {
  if (row.type === 'cut') return '<div class="cut">corte</div>';
  if (row.type === 'event') return '<div class="event">' + esc(row.text) + '</div>';
  if (row.type === 'feed') return '<div class="feed" style="height:' + (row.dots || 0) + 'px"></div>';
  const just = ['flex-start', 'center', 'flex-end'][row.align] || 'flex-start';
  if (row.type === 'qr' || row.type === 'barcode') {
    const bcid = row.type === 'qr' ? (row.model === 3 ? 'microqrcode' : 'qrcode') : (row.format || 'unknown');
    const qrClass = row.type === 'qr' ? 'qr is-qr' : 'qr';
    return '<div class="' + qrClass + '" style="justify-content:' + just + '"'
      + ' data-code="' + attr(row.data || '') + '"'
      + ' data-bcid="' + attr(bcid) + '"'
      + ' data-scale="' + (row.module || 3) + '"'
      + ' data-ec="' + attr(row.ec || '') + '"'
      + ' data-hri="' + (row.hri ? '1' : '0') + '"'
      + ' data-height="' + (row.height || 0) + '"></div>';
  }
  if (row.type === 'raster') {
    // Font A: 12 puntos por columna. 48 columnas = 576 (80 mm), 32 = 384 (58 mm).
    let pct = row.w / head * 100;
    if (pct < 0) pct = 0;
    if (pct > 100) pct = 100;
    return '<div class="raster" style="justify-content:' + just + '"><img alt="" style="width:' + pct + '%" src="data:image/png;base64,' + row.png + '"></div>';
  }
  const ta = ['left', 'center', 'right'][row.align] || 'left';
  const parts = (row.parts || []).map(p => {
    const classes = [];
    if (p.bold) classes.push('b');
    if (p.underline) classes.push('u');
    if (p.reverse) classes.push('rev');
    if (p.font === 'b') classes.push('fontb');
    const cls = classes.join(' ');
    if (p.w > 1 || p.h > 1) {
      const fs = p.h;
      const sx = p.w / p.h;
      return '<span class="big ' + cls + '" style="font-size:' + fs + 'em;transform:scaleX(' + sx + ')">' + esc(p.text) + '</span>';
    }
    return cls ? '<span class="' + cls + '">' + esc(p.text) + '</span>' : esc(p.text);
  }).join('');
  const gap = row.gap ? 'margin-bottom:' + row.gap + 'px;' : '';
  return '<div class="row" style="text-align:' + ta + ';' + gap + '">' + parts + '</div>';
}
function drawCodes(root) {
  root.querySelectorAll('[data-code]').forEach(el => {
    const text = el.dataset.code;
    const bcid = el.dataset.bcid;
    const moduleDots = Number(el.dataset.scale || 3);
    const isQr = bcid === 'qrcode' || bcid === 'microqrcode';
    const show = '<div class="qr-text">[' + esc(bcid) + '] ' + esc(text) + '</div>';
    if (!text || !window.bwipjs || bcid === 'unknown') {
      el.innerHTML = show;
      return;
    }
    const canvas = document.createElement('canvas');
    // Nítido al dibujar; en pantalla cabe en el texto: fuente A son 12 puntos por carácter.
    const drawScale = isQr ? 2 : (moduleDots || 3);
    const opts = { bcid, text, scale: drawScale, includetext: el.dataset.hri === '1' };
    if (el.dataset.ec && bcid === 'qrcode') opts.eclevel = el.dataset.ec;
    const height = Number(el.dataset.height || 0);
    if (height && !isQr) opts.height = Math.max(6, Math.round(height / 8));
    try {
      bwipjs.toCanvas(canvas, opts);
      el.replaceChildren(canvas);
    } catch (e) {
      el.innerHTML = show;
    }
  });
}
async function refresh() {
  try {
    const res = await fetch('/tickets.json', { cache: 'no-store' });
    const data = await res.json();
    if (data.count === seen && list.children.length) return;
    seen = data.count;
    document.getElementById('info').textContent = data.count + ' recibidos';
    if (!data.tickets.length) {
      list.innerHTML = '<p class="empty">Esperando tickets en el puerto __PORT__…</p>';
      return;
    }
    list.innerHTML = data.tickets.map(t => {
      const head = t.columns === 48 ? 576 : 384;
      const width = 'width:calc(' + t.columns + 'ch + 20px)';
      return '<div class="card"><div class="meta">#' + t.number + ' · ' + t.received + ' · ' + esc(t.origin) +
      ' · ' + t.size + ' bytes · ' + (t.columns === 48 ? '80' : '58') + ' mm</div>' +
      '<div class="paper" style="' + width + '">' + t.rows.map(row => renderRow(row, head)).join('') + '</div></div>';
    }).join('');
    drawCodes(list);
  } catch (e) { /* el visor se cerró: se reintenta en el siguiente ciclo */ }
}
document.getElementById('clear').onclick = async () => { await fetch('/limpiar', { method: 'POST' }); seen = -1; refresh(); };
setInterval(refresh, 1500);
refresh();
</script></body></html>
"""
