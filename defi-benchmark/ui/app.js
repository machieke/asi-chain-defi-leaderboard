const el = id => document.getElementById(id);
const {appChannel: channel, appHostOrigin: origin} = document.documentElement.dataset;
let board, mode = 'standings', selected = 'current', page = 1, sequence = 0;
let waiting = null, timeout;
let setup, signerChoice = '', actionPending = null, editingSigner = false;
let receivedAt = 0, stale = false;
let networkChoice = '', walletNetworks = null;
function showNetworks(networks) {
  walletNetworks = networks || null;
  el('network-picker').hidden = !networks;
  el('chain-badge').hidden = !!networks;
  if (!networks) return;
  const picker = el('wallet-network');
  const assigned = networks.profiles.find(p => p.id === networks.default);
  const items = [new Option('Follow wallet · ' + (assigned?.name || 'Unavailable'), ''),
    ...networks.profiles.map(p => new Option(p.name, p.id))];
  if (networkChoice && !items.some(o => o.value === networkChoice)) {
    const removed = new Option('Removed network', networkChoice);
    removed.disabled = true; items.push(removed);
  }
  if (items.length !== picker.length || items.some((o, i) => o.value !== picker.options[i].value || o.text !== picker.options[i].text))
    picker.replaceChildren(...items);
  picker.value = networkChoice;
  const active = networks.profiles.find(p => p.id === networks.selected);
  picker.title = active ? active.chain + ' / ' + active.shard : 'Choose a saved wallet network';
}
function clearCompetition() {
  setup = null; signerChoice = ''; editingSigner = false;
  selected = 'current'; page = 1; receivedAt = 0; stale = false; freshness();
  label('setup-notice', ''); setupVisible(false); reset();
}
function freshness() {
  const age = Math.floor((Date.now() - receivedAt) / 1000);
  el('freshness').dataset.state = stale ? 'stale' : receivedAt ? 'ok' : '';
  label('freshness', stale ? 'Update unavailable' : !receivedAt ? 'Awaiting snapshot' :
    age < 1 ? 'Updated just now' : age < 60 ? 'Updated ' + age + ' s ago' : 'Updated ' + Math.floor(age / 60) + ' min ago');
}
const stamp = seconds => new Date(seconds * 1000).toISOString().slice(11, 16);
const label = (id, value) => { el(id).textContent = value; };
const cell = (tag, value, style = '') => {
  const node = document.createElement(tag);
  node.textContent = value;
  node.className = style;
  return node;
};

function notify(message) {
  label('notice', message);
  el('notice').hidden = !message;
}
function send(message) { parent.postMessage({...message, channel}, origin); }
function render() {
  const animated = mode === 'animation', ranked = mode === 'standings';
  el('results').dataset.mode = mode;
  el('orbit').hidden = !animated;
  el('table-view').hidden = animated;
  for (const id of ['standings', 'auctions', 'animation']) el(id).setAttribute('aria-pressed', String(mode === id));
  if (animated) {
    if (board) { renderOverview(); globalThis.marketOrbit.update(board); notify(''); }
    return;
  }
  label('table-title', ranked ? 'Mind standings' : 'Auction book');
  label('unit', ranked ? 'Ranked in STBL' : 'Prices in STBL / LOT');
  label('rules', ranked
    ? 'Score includes liquid STBL, staked STBL and earned stable rewards. LOT contributes when sold or when its stake earns STBL.'
    : 'Prices fall from the starting price toward the floor. Buyers pay the confirmed block price, subject to their maximum payment.');
  const market = Boolean(board?.demand);
  el('market-summary').hidden = ranked || !market;
  el('fills').hidden = ranked || !market;
  if (!ranked && market) {
    const bid = board.demand;
    label('market-summary', board.primary_remaining + ' of ' + board.supply + ' treasury LOT remain · Consumer bid ' +
      bid.price + ' STBL for up to ' + bid.remaining + ' LOT this minute · ' + bid.retired + ' LOT consumed');
    label('fill-count', board.fill_count + ' fills · ' + board.turnover + ' STBL traded');
    const fills = board.recent_fills.map(fill => {
      const row = document.createElement('tr');
      row.append(cell('td', new Date(fill.time * 1000).toISOString().slice(11, 19)), cell('td', '#' + fill.auction),
        cell('td', fill.buyer), cell('td', fill.seller), cell('td', String(fill.quantity)), cell('td', fill.price));
      return row;
    });
    el('fill-rows').replaceChildren(...fills);
  }
  const columns = ranked ? ['Rank', 'Omega mind', 'Liquid', 'Staked STBL', 'Rewards', 'Score', 'Gain / loss']
    : ['Auction', 'Seller', 'LOT left', ...(market ? ['LOT sold'] : []), 'Price', 'Floor', 'Closes (UTC)', 'Status'];
  const header = document.createElement('tr');
  columns.forEach(c => header.append(cell('th', c)));
  el('columns').replaceChildren(header);
  el('rows').replaceChildren();
  if (!board) return;
  const rows = ranked ? board.players : board.auctions;
  for (const item of rows) {
    const row = document.createElement('tr');
    if (ranked) {
      const who = cell('td', item.name, 'identity');
      who.append(cell('small', item.id));
      const gain = item.gain.startsWith('-') ? item.gain : '+' + item.gain;
      row.append(cell('td', String(item.rank).padStart(2, '0')), who, cell('td', item.cash),
        cell('td', item.staked), cell('td', item.rewards), cell('td', item.score, 'score'),
        cell('td', gain, gain.startsWith('-') ? 'loss' : 'gain'));
    } else {
      row.append(cell('td', '#' + item.id), cell('td', item.seller, 'identity'), cell('td', item.remaining),
        ...(market ? [cell('td', item.sold)] : []),
        cell('td', item.price, 'score'), cell('td', item.floor), cell('td', stamp(item.end)),
        cell('td', item.open ? 'Open' : 'Closed', item.open ? 'gain' : ''));
    }
    el('rows').append(row);
  }
  renderOverview();
  notify(rows.length ? '' : (board.page > 1 ? 'No entries on this page.' : ranked ? 'No minds have registered in this round.' : 'No auctions in this round.'));
}
function renderOverview() {
  const live = board.round === board.current;
  label('round', 'Round #' + board.round);
  const start = new Date((board.end - 3600) * 1000);
  const date = start.toLocaleDateString('en-GB', {day:'numeric', month:'short', timeZone:'UTC'});
  label('window', date + ' · ' + stamp(board.end - 3600) + '–' + stamp(board.end) + ' UTC');
  label('count', board.count);
  const minutes = Math.ceil(Math.max(0, board.end - board.as_of) / 60);
  label('status', live ? 'Open · ' + minutes + ' min left' : 'Final');
  el('status').dataset.live = String(live);
  label('block', 'Finalized block ' + board.block.toLocaleString('en-US'));
  label('page', 'Page ' + board.page + ' / ' + board.pages);
  el('latest').hidden = selected === 'current';
  el('forward').disabled = live;
  el('previous').disabled = board.round === 0;
  el('pagination').hidden = board.pages === 1;
  el('back').disabled = board.page <= 1;
  el('next').disabled = board.page >= board.pages;
}
function reset() {
  board = null;
  globalThis.marketOrbit.reset();
  label('round', 'Round —'); label('count', '—'); label('status', 'Awaiting snapshot');
  el('status').dataset.live = 'false';
  label('window', 'No finalized snapshot');
  label('block', '');
  el('pagination').hidden = true;
  el('previous').disabled = true;
  el('latest').hidden = selected === 'current';
  el('forward').disabled = true;
  render();
}
function setupVisible(visible) {
  el('setup').hidden = !visible;
  globalThis.marketOrbit.setActive(!visible && mode === 'animation');
  label('page-title', visible ? 'Setup' : 'Overview');
  for (const id of ['overview', 'results']) el(id).hidden = visible;
}
function renderSetup(info) {
  setup = info;
  setupVisible(true);
  label('chain', info.network + ' / ' + info.shard + ' · Deploys the bundled Rholang contract for hourly staking and auction rounds.');
  const saved = ['prepared', 'pending'].includes(info.phase);
  const unavailable = info.phase === 'unavailable';
  const keys = info.keys || [];
  const previous = signerChoice;
  signerChoice = info.selected || '';
  if (previous !== signerChoice || keys.length < 2) editingSigner = false;
  const selector = el('signer');
  const options = keys.map(key => {
    const signer = info.signers?.[key];
    const address = signer?.address;
    const caption = address ? [signer.name, address.slice(0, 6) + '..' + address.slice(-4)].filter(Boolean).join(' ') :
      key === 'host' ? 'Host-configured signer' : key;
    const option = cell('option', caption);
    option.value = key;
    if (address) option.title = address;
    return option;
  });
  // Leave the native picker open when a background poll returns the same options.
  if (options.length !== selector.options.length || options.some((o, i) =>
      o.value !== selector.options[i].value || o.text !== selector.options[i].text)) selector.replaceChildren(...options);
  selector.value = signerChoice;
  selector.hidden = !editingSigner;
  selector.disabled = !!actionPending;
  el('change-signer').hidden = editingSigner || keys.length < 2;
  el('change-signer').disabled = !!actionPending;
  el('signer-summary').hidden = editingSigner;
  label('signer-summary', selector.selectedOptions[0]?.text || (saved ? 'Deployment signed' :
    unavailable ? 'Unavailable' : info.operator ? 'No signing key selected' : 'Managed by the local operator'));
  label('setup-title', saved ? 'Installing the benchmark' : 'Set up the benchmark');

  const hasBalance = !!info.address && info.balance != null && info.max_fee != null;
  const funds = hasBalance ? BigInt(info.balance) : 0n;
  const fee = hasBalance ? BigInt(info.max_fee) : 0n;
  const funded = hasBalance && funds >= fee;
  const step = saved ? 3 : !signerChoice ? 1 : funded || signerChoice === 'host' ? 3 : 2;
  Array.from(document.querySelectorAll('.steps li')).forEach((li, i) => {
    li.classList.toggle('done', i + 1 < step);
    li.querySelector('span').textContent = i + 1 < step ? '✓' : String(i + 1);
    if (i + 1 === step && !unavailable) li.setAttribute('aria-current', 'step');
    else li.removeAttribute('aria-current');
  });
  ['signer-step', 'fund-step', 'deploy-step'].forEach((id, i) =>
    el(id).classList.toggle('current', i + 1 === step && !unavailable));
  el('funds').hidden = !hasBalance;
  el('address').value = info.address || '';
  label('balance', hasBalance ? funds.toLocaleString('en-US') + ' of ' + fee.toLocaleString('en-US') + ' native base units' : '');
  el('fund-progress').value = !hasBalance ? 0 : funded ? 100 : Number(funds * 10000n / fee) / 100;
  label('fund-guide', saved ? 'Funding was checked when the deployment was signed.' :
    funded ? 'The finalized balance covers the maximum deployment fee.' :
    hasBalance ? 'Fund this address with native tokens for deployment, then refresh its balance.' :
    signerChoice === 'host' ? 'The host checks its signer balance before submission.' :
    'Select a signer to see its funding address and finalized balance.');

  el('deploy-id').hidden = !info.id;
  label('deploy-id', info.id ? 'Deploy ID ' + info.id : '');
  let guidance = info.message;
  if (!guidance) {
    if (info.phase === 'prepared') guidance = 'Resume the saved transaction with the same deploy ID.';
    else if (info.phase === 'pending') guidance = 'Waiting for finalization. The leaderboard opens when the contract is ready.';
    else if (!info.operator) guidance = 'The local Hive operator can deploy the benchmark.';
    else if (!signerChoice) guidance = 'Choose a funded signing key to enable deployment.';
    else if (info.max_fee) guidance = (funded || signerChoice === 'host' ? 'Maximum deployment fee is ' :
      'Available when the balance covers the maximum fee of ') + BigInt(info.max_fee).toLocaleString('en-US') + ' native base units.';
  }
  label('guidance', guidance || '');
  const button = el('setup-action');
  button.dataset.action = info.phase === 'prepared' ? 'resume-deployment' : 'deploy-benchmark';
  button.textContent = info.phase === 'prepared' ? 'Resume deployment' : info.phase === 'pending' ? 'Deployment submitted' : 'Deploy benchmark';
  button.disabled = !!actionPending || !info.operator || unavailable || info.phase === 'pending' ||
    (!saved && (!signerChoice || (!funded && signerChoice !== 'host')));
  el('create-signer').hidden = !info.operator || saved || unavailable || !!keys.length;
  el('create-signer').disabled = !!actionPending;
}

function load() {
  if (actionPending) return;
  if (!channel || !origin) { notify('Open DeFi Benchmark inside OmegaHive to see finalized standings.'); return; }
  clearTimeout(timeout);
  waiting = 'board-' + (++sequence);
  const focus = setup && signerChoice ? 'setup:' + signerChoice :
    mode === 'animation' ? 'orbit:' + selected : 'round:' + selected + ':' + page;
  send({type:'app-request', id:waiting, op:'view', body:{focus: networkChoice ? 'network:' + networkChoice + '|' + focus : focus, stage:'unfold'}});
  timeout = setTimeout(() => {
    waiting = null; stale = true; freshness();
    const text = 'The Hive has not returned a fresh snapshot. Refresh to try again.';
    if (setup) label('setup-notice', text); else notify(text);
  }, 16000);
}
function navigate(round, targetPage) {
  selected = round; page = targetPage;
  reset(); notify('Loading finalized round…'); load();
}
window.addEventListener('message', event => {
  const msg = event.data;
  if (!channel || event.source !== parent || event.origin !== origin || msg?.channel !== channel) return;
  if (msg.type === 'app-context') { load(); return; }
  if (msg.type === 'app-reply' && actionPending && msg.id === actionPending) {
    actionPending = null; el('wallet-network').disabled = false;
    label('setup-notice', msg.result?.message || msg.error || '');
    load();
    return;
  }
  if (msg.type !== 'app-reply' || !waiting || msg.id !== waiting) return;
  clearTimeout(timeout); waiting = null;
  const root = msg.result?.items?.[0];
  if (root) {
    const next = root.walletNetworks;
    const changed = walletNetworks && next && (next.scope !== walletNetworks.scope || next.selected !== walletNetworks.selected);
    showNetworks(next);
    if (changed) {
      const wasHistorical = selected !== 'current' || page !== 1;
      clearCompetition();
      if (wasHistorical) { load(); return; }
    }
  }
  const config = msg.result?.items?.find(i => i.kind === 'setup');
  if (msg.ok && config?.setup) {
    receivedAt = Date.now(); stale = config.setup.phase === 'unavailable'; freshness();
    renderSetup(config.setup); return;
  }
  setup = null; signerChoice = '';
  setupVisible(false);
  const round = msg.result?.items?.find(i => i.kind === 'round');
  if (!msg.ok || !round?.board) {
    stale = true; freshness();
    if (mode !== 'animation' || !board) reset();
    notify(round?.summary || msg.error || 'Finalized standings are unavailable.'); return;
  }
  // A setup read may discover a just-finalized contract and return its paginated board.
  if (mode === 'animation' && Array.isArray(round.board.auctions)) { load(); return; }
  receivedAt = Date.now(); stale = false; freshness();
  board = round.board; page = board.page; render();
});
el('wallet-network').onchange = () => {
  networkChoice = el('wallet-network').value;
  clearCompetition(); notify('Connecting to the selected network…'); load();
};
el('refresh').onclick = () => {
  // Read the journal again if a confirmation reply was lost.
  actionPending = null; el('wallet-network').disabled = false;
  label('setup-notice', '');
  load();
};
el('refresh-balance').onclick = () => el('refresh').click();
el('copy-address').onclick = async () => {
  const field = el('address');
  field.focus(); field.select();
  // Hive frames can lack clipboard permission. Keep the full address selected for manual copy.
  let copied = false;
  try { copied = document.execCommand('copy'); } catch { /* selection remains available */ }
  if (!copied && navigator.clipboard) {
    try { await navigator.clipboard.writeText(field.value); copied = true; } catch { /* use native selection */ }
  }
  label('setup-notice', copied ? 'Funding address copied.' : 'Funding address selected. Use your device’s Copy command.');
};
el('change-signer').onclick = () => {
  editingSigner = true; renderSetup(setup); el('signer').focus();
};
el('signer').onchange = () => {
  editingSigner = false;
  signerChoice = el('signer').value;
  el('setup-action').disabled = true;
  label('setup-notice', '');
  load();
};
function setupAction(action) {
  if (actionPending || !setup?.operator || !action) return;
  clearTimeout(timeout); waiting = null;
  actionPending = 'setup-' + (++sequence);
  el('setup-action').disabled = true;
  el('wallet-network').disabled = true;
  el('create-signer').disabled = true;
  el('change-signer').disabled = true;
  el('signer').disabled = true;
  label('setup-notice', 'Waiting for confirmation from OmegaHive…');
  const params = action === 'deploy-benchmark' ? {signer: setup.selected, max_fee: setup.max_fee} : {};
  if (walletNetworks) {
    params.network = networkChoice || 'auto';
    params.network_scope = walletNetworks.scope;
  }
  send({type:'app-request', id:actionPending, op:'act', body:{action, items:[], params}});
}
el('setup-action').onclick = () => setupAction(el('setup-action').dataset.action);
el('create-signer').onclick = () => setupAction('create-signer');
el('forward').onclick = () => board && navigate(board.round + 1 >= board.current ? 'current' : board.round + 1, 1);
el('previous').onclick = () => board && navigate(board.round - 1, 1);
el('latest').onclick = () => navigate('current', 1);
el('back').onclick = () => navigate(selected, Math.max(1, page - 1));
el('next').onclick = () => navigate(selected, page + 1);
for (const id of ['standings', 'auctions', 'animation']) el(id).onclick = () => {
  if (mode === id) return;
  const changeFeed = mode === 'animation' || id === 'animation';
  mode = id;
  if (changeFeed) {
    navigate(selected, 1);
    globalThis.marketOrbit.setActive(id === 'animation');
  } else render();
};
render();
if (channel && origin) {
  send({type:'app-ready'});
  // A single in-flight bridge read per view. Follow live transfers more closely than the tables.
  let lastPoll = Date.now();
  setInterval(() => {
    freshness();
    const interval = mode === 'animation' && selected === 'current' && !setup ? 6000 : 30000;
    if (!document.hidden && !waiting && Date.now() - lastPoll >= interval) {
      lastPoll = Date.now(); load();
    }
  }, 1000);
} else load();
