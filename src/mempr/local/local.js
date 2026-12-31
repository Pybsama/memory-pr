const $ = (id) => document.getElementById(id);
const nodes = new Map();
const edges = new Map();
let revision,
  selected,
  lookup = 0,
  preview = 0;
const element = (tag, text) => {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
};
async function api(path, options) {
  const response = await fetch('/api/' + path, options);
  const data = await response.json();
  if (!response.ok) throw Error(data.error || 'Request failed');
  if (revision && data.revision !== revision) throw Error('Revision changed. Reload this page.');
  return data;
}
function fail(error) {
  $('error').hidden = false;
  $('error').textContent = 'Could not load local data. ' + error.message;
}
function nodeButton(id, caption) {
  const n = nodes.get(id);
  const b = element('button', n?.props.name || id);
  b.type = 'button';
  b.className = 'link';
  b.dataset.node = id;
  b.prepend(element('small', caption || n?.label || 'Reference'));
  b.onclick = () => inspect(id);
  return b;
}
function openDraft(n) {
  const form = $('review');
  form.reset();
  const about = edges.get(n?.id)?.find((e) => e.type === 'ABOUT');
  form.elements.entity.value =
    n?.label === 'Entity' ? n.props.name : nodes.get(about?.target)?.props.name || '';
  form.elements.predicate.value = n?.props.predicate || '';
  clearPreview();
  $('draft').showModal();
}
async function inspect(id) {
  const n = nodes.get(id);
  if (!n) return;
  selected = n;
  for (const button of $('matches').children) {
    button.setAttribute('aria-current', String(button.dataset.node === id));
  }
  const panel = $('details');
  panel.replaceChildren(element('h2', n.label), element('h3', n.props.name || id));
  const dl = element('dl', '');
  for (const [key, value] of Object.entries(n.props)) {
    if (key !== 'name')
      dl.append(
        element('dt', key),
        element('dd', typeof value === 'string' ? value : JSON.stringify(value)),
      );
  }
  panel.append(dl);
  const current = element('div', '');
  panel.append(current);
  const neighbors = edges.get(id) || [];
  panel.append(element('h2', 'Connections · ' + neighbors.length));
  for (const edge of neighbors) {
    const out = edge.source === id;
    panel.append(nodeButton(out ? edge.target : edge.source, (out ? '→ ' : '← ') + edge.type));
  }
  if (!neighbors.length) panel.append(element('p', 'No linked notes.'));
  panel.scrollTop = 0;
  if (matchMedia('(max-width:720px)').matches) panel.scrollIntoView();
  if (n.label === 'Entity') {
    try {
      const data = await api('recall?entity=' + encodeURIComponent(n.props.name));
      current.append(element('h2', 'Current facts · ' + data.fact_count));
      for (const f of data.facts)
        current.append(nodeButton('Fact/' + f.fact, f.predicate + ' = ' + f.value));
      if (data.truncated) current.append(element('p', 'Showing the first 100 facts.'));
    } catch (e) {
      if (selected === n) fail(e);
    }
  }
}
function renderList(rows, note) {
  $('matches').replaceChildren(...rows.map(([id, caption]) => nodeButton(id, caption)));
  $('count').textContent = note || (rows.length ? rows.length + ' nodes' : 'No matching facts.');
}
function browse() {
  lookup++;
  renderList([...nodes.keys()].map((id) => [id]));
}
$('search').onsubmit = async (event) => {
  event.preventDefault();
  const q = $('term').value.trim();
  if (!q) return browse();
  const token = ++lookup;
  $('error').hidden = true;
  renderList([], 'Searching…');
  try {
    const data = await api('search?q=' + encodeURIComponent(q));
    if (token !== lookup) return;
    const rows = [...data.hits, ...data.connected].map((f) => [
      'Fact/' + f.fact,
      f.via ? f.via + ' · ' + f.hops + ' hops' : 'Direct match',
    ]);
    renderList(rows, data.note || (data.truncated ? 'Showing a subset. Narrow your search.' : ''));
    if (rows.length) inspect(rows[0][0]);
  } catch (e) {
    if (token === lookup) {
      renderList([], 'Search unavailable');
      fail(e);
    }
  }
};
$('term').oninput = () => {
  if (!$('term').value) browse();
};
$('new').onclick = () => openDraft(selected);
$('close').onclick = () => $('draft').close();
const download = $('download-patch');
function clearPreview() {
  $('patch-panel').hidden = true;
  $('patch-status').textContent = '';
  download.onclick = null;
  preview++;
  $('submit').disabled = false;
  $('verdict').textContent = $('findings').textContent = '';
  $('verdict').className = '';
}
$('draft').onclose = $('review').oninput = clearPreview;
$('review').onsubmit = async (event) => {
  event.preventDefault();
  clearPreview();
  const token = preview;
  const draft = Object.fromEntries(new FormData(event.target));
  draft.supersedes = draft.supersedes.split(',').map((id) => id.trim()).filter(Boolean);
  const request = {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'If-Match': revision },
    body: JSON.stringify({ draft }),
  };
  $('submit').disabled = true;
  $('findings').textContent = '';
  $('verdict').textContent = 'Checking…';
  try {
    const data = await api('review', request);
    if (token !== preview) return;
    $('verdict').className = data.blocked ? 'blocked' : '';
    $('verdict').textContent = data.blocked
      ? `Blocked · ${data.problems} ${data.problems === 1 ? 'problem' : 'problems'}`
      : 'Passed';
    $('findings').textContent = data.comment;
    const label = data.blocked ? 'blocked' : 'passed';
    const filename = `memory-${label}-${revision.slice(0, 12)}.patch`;
    $('patch-meta').textContent = 'Base ' + revision;
    download.textContent = data.blocked ? 'Download blocked patch' : 'Download Git patch';
    download.classList.toggle('blocked', data.blocked);
    download.disabled = false;
    $('patch-steps').textContent = [
      `git apply --stat ${filename}`,
      `git switch -c memory/proposal ${revision}`,
      `git apply --check --index ${filename}`,
      `git apply --index ${filename}`,
      'git commit -m "Review memory proposal"',
      `mempr --vault '${data.vault.replaceAll("'", "'\\''")}' check --base ${revision}`,
    ].join('\n');
    $('patch-panel').hidden = false;
    download.onclick = async () => {
      download.disabled = true;
      $('patch-status').textContent = 'Generating patch…';
      try {
        const result = await api('patch', request);
        if (preview !== token) return;
        if (result.blocked !== data.blocked || result.problems !== data.problems) {
          throw Error('Verdict changed. Review the draft again.');
        }
        const link = document.createElement('a');
        link.href = URL.createObjectURL(new Blob([result.patch], { type: 'text/x-patch' }));
        link.download = filename;
        link.click();
        URL.revokeObjectURL(link.href);
        $('patch-status').textContent = 'Downloaded ' + filename;
        download.disabled = false;
      } catch (e) {
        if (preview === token) $('patch-status').textContent = 'Patch unavailable. ' + e.message;
      }
    };
  } catch (e) {
    if (token === preview) $('verdict').textContent = 'Review unavailable. ' + e.message;
  } finally {
    if (token === preview) $('submit').disabled = false;
  }
};
$('new').disabled = true;
api('graph')
  .then((data) => {
    revision = data.revision;
    $('version').textContent = data.vault + '  /  ' + revision.slice(0, 12);
    data.nodes.forEach((n) => nodes.set(n.id, n));
    for (const e of data.rels) {
      for (const id of new Set([e.source, e.target])) {
        if (!edges.has(id)) edges.set(id, []);
        edges.get(id).push(e);
      }
    }
    $('stats').textContent = nodes.size + ' nodes · ' + data.rels.length + ' connections';
    $('new').disabled = false;
    browse();
    const initial = data.nodes.find((n) => n.label === 'Entity') || data.nodes[0];
    if (initial) inspect(initial.id);
    else $('details').textContent = 'This vault contains no notes.';
  })
  .catch((e) => {
    $('stats').textContent = 'Snapshot unavailable';
    fail(e);
  });
