/* Inputs tab. A blank field means "automatic", so only typed values are sent. */
(function () {
  'use strict';
  const data = JSON.parse(document.getElementById('opt-data').textContent);
  const form = document.getElementById('inputs');
  const $ = (id) => document.getElementById(id);
  const error = $('save-error');

  /* Scores from typed numbers or a pasted standings table. Rank, handle and
   * weekly change are ignored: a score is a last-on-the-line 3+ digit number. */
  function parseStandings(text) {
    const scores = [];
    let ours = null, oursNext = false;
    for (const line of text.split('\n')) {
      if (/(^|\s)KFL(\s|$)/.test(line)) oursNext = true;
      const cells = line.trim().split(/[\s;]+|,(?!\d{3}(?!\d))/).filter(Boolean);
      // A plain list may hold several scores on one line; a table row holds one.
      const isScore = (c) => /^(\d{3,4}|\d{1,2},\d{3})$/.test(c);
      const found = cells.length && cells.every(isScore) ? cells : cells.slice(-1).filter(isScore);
      for (const c of found) {
        const value = Number(c.replace(',', ''));
        if (oursNext) { ours = value; oursNext = false; } else scores.push(value);
      }
    }
    return { scores, ours };
  }
  if (typeof window.__testInputs === 'object') window.__testInputs.parse = parseStandings;

  const original = $('standings').value, originalOurs = $('our_score').value;
  function recount() {
    const { scores, ours } = parseStandings($('standings').value);
    if (ours !== null) $('our_score').value = ours;
    const need = Number($('pool_size').value) - 1;
    $('count').textContent = `Reading ${scores.length} of ${need} opponents.`;
  }
  $('standings').addEventListener('input', recount);
  $('pool_size').addEventListener('input', recount);
  recount();

  // Win % and public % are two views of one number: keep both sides at 100.
  form.addEventListener('input', (e) => {
    const { field, side } = e.target.dataset;
    if (field !== 'win' && field !== 'public') return;
    const other = e.target.closest('.game')
      .querySelector(`[data-field="${field}"][data-side="${side === 'away' ? 'home' : 'away'}"]`);
    const v = e.target.value.trim();
    other.value = v === '' || isNaN(v) ? '' : String(Math.round((100 - Number(v)) * 100) / 100);
  });

  const reset = $('reset');
  if (reset) reset.addEventListener('click', () => {
    form.querySelectorAll('.game input, .game select').forEach((el) => { el.value = ''; });
  });

  function collect() {
    const games = {};
    form.querySelectorAll('.game').forEach((el) => {
      const get = (field, side) => el.querySelector(`[data-field="${field}"][data-side="${side}"]`).value.trim();
      const share = (v) => (v === '' ? null : isNaN(v) ? v : Number(v) / 100);
      games[el.dataset.id] = {
        win: share(get('win', 'away')), public: share(get('public', 'away')),
        pts_away: get('pts', 'away'), pts_home: get('pts', 'home'),
        side: el.querySelector('[data-lock="side"]').value,
        pts: el.querySelector('[data-lock="pts"]').value.trim(),
      };
    });
    const untouched = $('standings').value === original && $('our_score').value === originalOurs;
    const old = data.pool.as_of !== data.week;
    return {
      games,
      pool: {
        pool_size: $('pool_size').value.trim(),
        our_score: $('our_score').value.replace(/[,\s]/g, ''),
        weekly_prize: $('weekly_prize').value.replace(/[$,\s]/g, ''),
        season_prizes: $('season_prizes').value.replace(/\$/g, '').split(/[,\s]+/).filter(Boolean),
        standings: old && untouched ? null : parseStandings($('standings').value).scores,
      },
    };
  }

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    error.hidden = true;
    try {
      const response = await fetch(`/w/${data.week}/inputs`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(collect()),
      });
      const body = await response.json();
      if (!body.ok) throw new Error(body.error);
      location.href = `/w/${data.week}/optimal`;
    } catch (err) {
      error.textContent = `Not saved. ${err.message}`;
      error.hidden = false;
    }
  });
})();
