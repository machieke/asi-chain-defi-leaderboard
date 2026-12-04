const {stake, auction, treasury, fillMove, changes} = globalThis.orbitData;
const get = id => document.getElementById(id);
const canvas = get('orbit-sky'), ctx = canvas.getContext('2d');
const tau = Math.PI * 2;
const ink = {stake:'#71e5ce', auction:'#ffbf79', grant:'#c9baff'};
const mindColor = '#ac9bff', selectedColor = '#78cbff';
const names = new Map([[stake, 'Staking'], [auction, 'Dutch auctions'], [treasury, 'Round treasury']]);
const media = matchMedia('(prefers-reduced-motion: reduce)');
let board = null, active = false, paused = media.matches, replay = false, selected = null;
let events = [], flights = [], tracks = [], spots = new Map(), colors = new Map();
let last = 0, elapsed = 0, frame = 0, width = 0, height = 0, gap = false;

function element(tag, value) {
  const node = document.createElement(tag);
  node.textContent = value;
  return node;
}
function controls() {
  const status = !board ? 'Awaiting snapshot' : replay ? 'Replaying fills' : board.round === board.current ? 'Live round' : 'Final round';
  get('orbit-status').textContent = status;
  get('orbit-status').dataset.live = String(!!board && board.round === board.current && !replay);
  get('orbit-motion').textContent = paused ? 'Resume motion' : 'Pause motion';
  const button = get('orbit-replay');
  button.disabled = paused || !board?.recent_fills?.length;
  button.textContent = replay ? 'Stop replay' : 'Replay fills';
  button.title = paused ? 'Resume motion to replay settled auction fills' : 'Replay the most recent settled auction fills';
}
function updateAccount() {
  const mind = board?.players.find(p => p.id === selected);
  get('orbit-account').hidden = !mind;
  if (!mind) return;
  get('orbit-mind-name').textContent = mind.name;
  const fields = [['Liquid', '$' + mind.cash], ['Staked', '$' + mind.staked], ['Rewards', '$' + mind.rewards],
    ['Liquid LOT', mind.lots], ['Staked LOT', mind.staked_lots], ['Auction LOT', mind.escrow_lots]];
  get('orbit-holdings').replaceChildren(...fields.map(([label, value]) => {
    const group = document.createElement('div');
    group.append(element('dt', label), element('dd', value));
    return group;
  }));
}
function select(id) {
  selected = id;
  for (const row of get('orbit-rank-rows').rows) {
    row.querySelector('button').setAttribute('aria-pressed', String(row.dataset.id === id));
  }
  updateAccount();
  paint();
}
function rankings() {
  const body = get('orbit-rank-rows');
  const focused = body.contains(document.activeElement) ? document.activeElement.closest('tr')?.dataset.id : null;
  body.replaceChildren(...(board?.players || []).map(p => {
    const row = document.createElement('tr');
    row.dataset.id = p.id;
    const name = document.createElement('td');
    const button = element('button', p.name);
    button.type = 'button';
    button.setAttribute('aria-pressed', String(selected === p.id));
    button.style.setProperty('--mind', colors.get(p.id));
    button.onclick = () => select(p.id);
    name.append(button);
    row.append(element('td', String(p.rank).padStart(2,'0')), name, element('td', p.score));
    return row;
  }));
  if (focused) [...body.rows].find(row => row.dataset.id === focused)?.querySelector('button').focus({preventScroll:true});
  updateAccount();
}
function activity() {
  get('orbit-events').replaceChildren(...events.slice(0, 6).map(event => {
    const row = document.createElement('li');
    row.dataset.kind = event.kind;
    if (event.quantity) row.title = event.quantity + ' settled for ' + event.amount;
    const time = new Date(event.time * 1000).toISOString().slice(11,19);
    row.append(element('time', time), element('b', event.title), element('span', event.detail), element('strong', event.amount));
    return row;
  }));
  get('orbit-clock').textContent = board ? 'Finalized block ' + board.block.toLocaleString('en-US') : '';
  const quiet = get('orbit-quiet');
  quiet.textContent = !board ? 'Waiting for a finalized snapshot.' : gap ? 'Some fills between snapshots are outside the on-chain history.' :
    !board.players.length ? 'Waiting for minds to register.' : !events.length ?
      (board.round === board.current ? 'Watching for finalized transfers.' : 'No recorded transfers available for this round.') : '';
  quiet.hidden = !quiet.textContent;
}
function queue(moves, spacing) {
  let start = Math.max(elapsed, flights.at(-1)?.start + spacing || 0);
  for (const event of moves) { flights.push({event, start}); start += spacing; }
}
function update(next) {
  if (board && next.round === board.round && next.block < board.block) return;
  const fresh = !board || next.round !== board.round;
  if (fresh) {
    reset();
    events = (next.recent_fills || []).map(fillMove);
  } else if (next.hash !== board.hash || next.block !== board.block) {
    const diff = changes(board, next);
    gap ||= diff.missed;
    events = [...diff.events.slice().reverse(), ...events].slice(0, 32);
    if (!paused && !replay) queue(diff.events, .42);
  }
  board = next;
  // Keep identities on their orbital tracks even as the table reorders by score.
  const assigned = new Set(tracks);
  for (const p of next.players.slice().sort((a, b) => a.id.localeCompare(b.id))) {
    if (!assigned.has(p.id)) {
      colors.set(p.id, mindColor);
      tracks.push(p.id);
    }
  }
  selected ??= next.players[0]?.id;
  rankings(); activity(); controls(); paint();
}
function reset() {
  board = null; events = []; flights = []; tracks = []; colors.clear(); spots.clear();
  selected = null; replay = false; gap = false; elapsed = 0;
  rankings(); activity(); controls(); paint();
}
function setActive(visible) {
  if (active === visible) return;
  active = visible;
  if (!visible) { flights = []; replay = false; cancelAnimationFrame(frame); frame = 0; }
  last = 0;
  if (visible) { resize(); schedule(); }
}
function resize() {
  const rect = canvas.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  width = rect.width; height = rect.height;
  const dpr = Math.min(devicePixelRatio || 1, 2);
  canvas.width = Math.round(width * dpr); canvas.height = Math.round(height * dpr);
  ctx?.setTransform(dpr, 0, 0, dpr, 0, 0);
  paint();
}
function schedule() {
  if (frame || !active || document.hidden || paused) return;
  frame = requestAnimationFrame(t => {
    frame = 0;
    elapsed += last ? Math.min((t - last) / 1000, .1) : 0;
    last = t; paint(); schedule();
  });
}
function changeMotion(value) {
  paused = value; last = 0;
  if (paused) { flights = []; replay = false; cancelAnimationFrame(frame); frame = 0; }
  controls(); paint(); schedule();
}
get('orbit-motion').onclick = () => changeMotion(!paused);
media.addEventListener('change', e => changeMotion(e.matches));
get('orbit-replay').onclick = () => {
  flights = []; replay = !replay;
  if (replay) queue(board.recent_fills.slice().reverse().map(fillMove), .72);
  controls();
};
get('orbit-rank-toggle').onclick = e => {
  const toggle = e.currentTarget, open = toggle.getAttribute('aria-expanded') === 'true';
  toggle.setAttribute('aria-expanded', String(!open));
  get('orbit-rank-scroll').hidden = open;
};
document.addEventListener('visibilitychange', () => { last = 0; schedule(); });
new ResizeObserver(resize).observe(canvas);
canvas.onclick = e => {
  const hit = [...spots.entries()].find(([id, p]) => colors.has(id) && Math.hypot(e.offsetX - p.x, e.offsetY - p.y) < 17);
  if (hit) select(hit[0]);
};

function glow(x, y, radius, color) {
  const gradient = ctx.createRadialGradient(x, y, 0, x, y, radius);
  gradient.addColorStop(0, color + 'fa'); gradient.addColorStop(.12, color + 'b0');
  gradient.addColorStop(.38, color + '46'); gradient.addColorStop(1, color + '00');
  ctx.fillStyle = gradient; ctx.fillRect(x-radius, y-radius, radius*2, radius*2);
}
function disc(x,y,r,color) {
  ctx.beginPath(); ctx.arc(x,y,r,0,tau); ctx.fillStyle = color; ctx.fill();
}
function ellipse(x,y,rx,ry,tilt,stroke,dotted = false) {
  ctx.beginPath(); ctx.ellipse(x,y,rx,ry,tilt,0,tau);
  ctx.setLineDash(dotted ? [2,6] : []); ctx.strokeStyle = stroke; ctx.lineWidth = 1; ctx.stroke(); ctx.setLineDash([]);
}
function edge(a, b, dashed = false) {
  ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y);
  ctx.setLineDash(dashed ? [3, 5] : []);
  ctx.strokeStyle = dashed ? '#75678588' : '#74628888'; ctx.lineWidth = 1; ctx.stroke();
  ctx.setLineDash([]);
}
function star(point, size, color) {
  glow(point.x, point.y, size, color);
  disc(point.x, point.y, size * .14, '#fffaff');
}
function pool(point, radius, color) {
  disc(point.x, point.y, radius, '#40324d55');
  ellipse(point.x, point.y, radius, radius, 0, '#9a88ac99', true);
  for (const offset of [-1, 1]) {
    star({x: point.x + offset * radius * .28, y: point.y - offset * radius * .18}, radius * .31, color);
  }
}
function comet(event, age) {
  const route = event.path.map(id => spots.get(id));
  if (route.some(p => !p) || route.length < 2) return;
  const color = ink[event.kind];
  // A peer payment follows one continuous path through its auction.
  const position = progress => {
    const v = Math.min(.99999, Math.max(0,progress)) * (route.length-1);
    const i = Math.floor(v), t = v-i, a = route[i], b = route[i+1];
    const bend = Math.sin(t*Math.PI)*.13;
    return {x:a.x+(b.x-a.x)*t-(b.y-a.y)*bend, y:a.y+(b.y-a.y)*t+(b.x-a.x)*bend};
  };
  let previous = position(age);
  for (let i=1; i<=12; i++) {
    const next = position(age-i*.013), alpha = (13-i)/13;
    ctx.strokeStyle = color; ctx.globalAlpha = alpha*.87; ctx.lineWidth = 3*alpha;
    ctx.beginPath(); ctx.moveTo(previous.x,previous.y); ctx.lineTo(next.x,next.y); ctx.stroke(); previous = next;
  }
  ctx.globalAlpha = 1;
  const head = position(age); glow(head.x,head.y,11,color); disc(head.x,head.y,2,'#fff');
  const text = event.title + ' · ' + event.amount;
  ctx.font = '11px "IBM Plex Mono", ui-monospace, monospace';
  const w = Math.min(width - 6, ctx.measureText(text).width + 14);
  const x = Math.max(3, Math.min(width - w - 3, head.x - w / 2));
  const y = Math.max(3, Math.min(height - 25, head.y - 28));
  ctx.beginPath(); ctx.roundRect(x, y, w, 21, 7);
  ctx.fillStyle = '#261d2a'; ctx.fill(); ctx.strokeStyle = color; ctx.lineWidth = 1; ctx.stroke();
  ctx.textAlign = 'center'; ctx.fillStyle = color; ctx.fillText(text, x + w / 2, y + 14, w - 8);
}

function paint() {
  if (!active || !ctx || !width || !height) return;
  ctx.clearRect(0, 0, width, height);
  if (!board) return;
  const compact = width < 510;
  const center = {x: width * (compact ? .5 : .44), y: height * (compact ? .34 : .49)};
  const radiusX = width * (compact ? .33 : .28);
  const radiusY = height * (compact ? .23 : .35);
  const poolRadius = Math.min(51, width * .052, height * .11);
  const earning = board.players.filter(p => Number(p.staked) > 0 || p.staked_lots > 0).length;
  spots.set(treasury, center);
  spots.set(auction, {x: width * (compact ? .28 : .87), y: height * (compact ? .78 : .24)});
  spots.set(stake, {x: width * (compact ? .74 : .87), y: height * (compact ? .78 : .72)});
  for (const id of [auction, stake]) {
    const point = spots.get(id);
    edge(center, point, true);
    pool(point, poolRadius, id === stake ? ink.stake : ink.auction);
  }
  tracks.forEach((id, i) => {
    const angle = -Math.PI * .55 + i * tau / tracks.length + elapsed * .011;
    const point = {x: center.x + radiusX * Math.cos(angle), y: center.y + radiusY * Math.sin(angle)};
    spots.set(id, point); edge(center, point);
  });

  star(center, compact ? 29 : 45, mindColor);
  for (const id of tracks) {
    const point = spots.get(id);
    star(point, compact ? 14 : 19, id === selected ? selectedColor : mindColor);
    if (id === selected) ellipse(point.x, point.y, compact ? 13 : 18, compact ? 13 : 18, 0, selectedColor);
  }

  // Place text after the stars. Try the opposite side when adjacent captions would overlap.
  const occupied = [];
  function caption(point, name, detail, offset) {
    const font = compact ? 10 : 12;
    ctx.font = '600 ' + font + 'px Inter, system-ui, sans-serif';
    const nameWidth = ctx.measureText(name).width;
    ctx.font = (font - 1) + 'px "IBM Plex Mono", ui-monospace, monospace';
    const w = Math.min(width * (compact ? .48 : .30), Math.max(nameWidth, ctx.measureText(detail).width) + 8);
    const x = Math.max(2, Math.min(width - w - 2, point.x - w / 2));
    const h = font * 2 + 8;
    for (const dy of [offset, -offset - h, offset + h, -offset - 2 * h]) {
      const y = point.y + dy;
      if (y < 0 || y + h > height || occupied.some(b => x < b.x+b.w && x+w > b.x && y < b.y+b.h && y+h > b.y)) continue;
      occupied.push({x,y,w,h});
      ctx.textAlign = 'center'; ctx.font = '600 ' + font + 'px Inter, system-ui, sans-serif';
      ctx.fillStyle = '#f4f2f8'; ctx.fillText(name, x + w/2, y + font, w - 4);
      ctx.font = (font - 1) + 'px "IBM Plex Mono", ui-monospace, monospace'; ctx.fillStyle = '#c0b5cd';
      ctx.fillText(detail, x + w/2, y + 2 * font + 4, w - 4);
      break;
    }
  }
  caption(center, names.get(treasury), compact ? '100 STBL entry' : 'Round #' + board.round + ' · 100 STBL entry', compact ? 14 : 25);
  caption(spots.get(auction), names.get(auction), [board.auction_count != null && board.auction_count + ' auctions',
    board.fill_count != null && board.fill_count + ' fills'].filter(Boolean).join(' · '), poolRadius + 6);
  caption(spots.get(stake), names.get(stake), earning === 1 ? '1 mind earning rewards' : earning + ' minds earning rewards', poolRadius + 6);
  const labelMind = mind => caption(spots.get(mind.id), mind.name, '$' + mind.score + ' · #' + String(mind.rank).padStart(2, '0'), compact ? 8 : 15);
  const current = board.players.find(p => p.id === selected);
  if (current) labelMind(current);
  board.players.forEach(p => { if (p !== current) labelMind(p); });
  flights = flights.filter(f=>elapsed-f.start < 2.25);
  for (const f of flights) if (elapsed>=f.start) comet(f.event,(elapsed-f.start)/2.25);
  if (replay && !flights.length) { replay=false; controls(); }
}
globalThis.marketOrbit = {update, reset, setActive};
