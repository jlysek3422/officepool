/* Optimal tab: turn the page data into an optimizer input, solve it in a
 * worker, and draw the card. */
(function () {
  'use strict';
  const data = JSON.parse(document.getElementById('opt-data').textContent);
  const $ = (id) => document.getElementById(id);
  const SIDE = { away: 1, home: 0, tie: 2 };

  function el(tag, text, cls) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }
  function note(text, link, bad) {
    const box = el('div', text + ' ', 'banner' + (bad ? ' banner--bad' : ''));
    if (link) {
      const a = el('a', link);
      a.href = `/w/${data.week}/inputs`;
      box.append(a);
    }
    $('notes').append(box);
  }
  const money = (x) => (Math.abs(x) >= 100 ? `$${x.toFixed(0)}` : `$${x.toFixed(2)}`);
  const pct = (x, d) => `${(100 * x).toFixed(d || 0)}%`;

  /* What is already fixed for a game: something forced on Inputs, or the
   * entered card once the game has started. */
  function lockFor(g) {
    const o = g.override;
    if (!g.started) return { side: o.side, pts: o.pts };
    if (o.side && o.pts) return { side: o.side, pts: o.pts };
    if (g.submitted) return g.submitted;
    return { dead: true };
  }

  function toInput() {
    const games = data.games.map((g) => {
      const o = g.override, a = g.auto, lock = lockFor(g);
      return {
        id: g.id,
        p: o.win ?? a.win, q: o.public ?? a.public,
        ptsAway: o.pts_away ?? a.pts_away, ptsHome: o.pts_home ?? a.pts_home,
        lockSide: lock.side ? SIDE[lock.side] : null,
        lockPts: lock.pts ?? null,
        dead: !!lock.dead,
        result: g.result ? SIDE[g.result] : null,
      };
    });
    return {
      games,
      // Later weeks have no settled odds or picks, so this week's slate stands
      // in for them, without our manual changes.
      future: data.games.map((g) => ({
        p: g.auto.win, q: g.auto.public, ptsAway: g.auto.pts_away, ptsHome: g.auto.pts_home,
      })),
      weeksLeft: data.weeks_left,
      ourScore: data.pool.our_score,
      standings: data.pool.standings,
      poolSize: data.pool.pool_size,
      seasonPrizes: data.pool.season_prizes,
      weeklyPrize: data.pool.weekly_prize,
    };
  }

  function draw(input, r) {
    const tiles = $('tiles');
    const tile = (label, value, sub) => {
      const t = el('div', null, 'opt-tile');
      t.append(el('span', label), el('b', value), el('small', sub));
      tiles.append(t);
    };
    const c = r.chalkReport, o = r.report;
    tile('Expected winnings', money(o.total), `favorites only: ${money(c.total)}`);
    tile('Finish in the money', pct(o.cash, 1), `favorites only: ${pct(c.cash, 1)}`);
    tile(`Win week ${data.week}`, pct(o.winWeek, 1), `favorites only: ${pct(c.winWeek, 1)}`);
    tile('Expected points', o.points.toFixed(1), `favorites only: ${c.points.toFixed(1)}`);

    const paid = input.seasonPrizes.length;
    let text = `The average opponent is expected to score ${r.fieldAverage.toFixed(1)} this week.`;
    if (paid && data.pool.as_of != null) {
      const gap = r.opponents[Math.min(paid, r.opponents.length) - 1] - input.ourScore;
      const left = `${input.weeksLeft + 1} week${input.weeksLeft ? 's' : ''} to play`;
      text = (gap > 0 ? `We are ${gap} points out of the money with ${left}. `
        : `We are in the money by ${-gap} points with ${left}. `) + text;
    }
    $('strategy').textContent = text;

    const order = data.games.map((_, i) => i).sort((a, b) => r.pts[b] - r.pts[a]);
    for (const i of order) {
      const g = data.games[i], x = input.games[i], row = el('tr');
      if (x.dead) {
        row.append(el('td', '–', 'num'), el('td', `${g.away} @ ${g.home}: not recorded`),
          el('td', ''), el('td', ''), el('td', ''));
        $('rows').append(row);
        continue;
      }
      const away = r.side[i] === 1;
      const win = away ? x.p : 1 - x.p, share = away ? x.q : 1 - x.q;
      const pick = el('td');
      pick.append(el('b', away ? g.away : g.home), el('span', away ? ` at ${g.home}` : ` vs ${g.away}`, 'opt-vs'));
      if (g.result) {
        const hit = SIDE[g.result] === r.side[i];
        pick.append(' ', el('span', hit ? 'won' : 'lost', 'chip' + (hit ? ' chip--final' : '')));
      } else {
        if (g.started) pick.append(' ', el('span', 'playing', 'chip chip--live'));
        if (share < 0.5) pick.append(' ', el('span', win < 0.5 ? 'underdog' : 'against public', 'chip chip--live'));
        if (!g.started && (x.lockSide != null || x.lockPts != null)) pick.append(' ', el('span', 'forced', 'chip chip--over'));
      }
      const s = g.submitted;
      if (s && !g.started && (SIDE[s.side] !== r.side[i] || s.pts !== r.pts[i])) {
        pick.append(el('small', `entered: ${s.side === 'away' ? g.away : g.home} for ${s.pts}`, 'opt-was'));
      }
      const cost = r.flipCost[i];
      const worth = g.result || cost == null ? '–' : money(Math.max(0, cost));
      row.append(el('td', r.pts[i], 'num opt-pts'), pick, el('td', pct(win), 'num'),
        el('td', pct(share), 'num'), el('td', worth, 'num'));
      $('rows').append(row);
    }
    $('progress').hidden = true;
    $('result').hidden = false;

    const button = $('submit');
    if (button) button.addEventListener('click', async () => {
      button.disabled = true;
      const card = {};
      data.games.forEach((g, i) => {
        if (!input.games[i].dead) card[g.id] = { side: r.side[i] === 1 ? 'away' : 'home', pts: r.pts[i] };
      });
      try {
        const response = await fetch(`/w/${data.week}/submitted`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ card }),
        });
        const body = await response.json();
        if (!body.ok) throw new Error(body.error);
        button.textContent = 'Saved as our entered card';
      } catch (err) {
        button.disabled = false;
        $('submit-note').textContent = `Not saved. ${err.message}`;
      }
    });
  }

  function start() {
    if (!data.games.length) return note('No games on the schedule for this week yet.');
    if (data.pool.as_of === null) {
      note('No standings entered, so only the weekly prize counts.', 'Add standings', true);
    } else if (data.pool.as_of !== data.week) {
      note(`Using the standings from week ${data.pool.as_of}.`, 'Update them');
    }
    const missing = data.games.filter((g) => lockFor(g).dead);
    if (missing.length === data.games.length) return note('This week has already been played.');
    if (missing.length) {
      note(`Started with no entered pick on record: ${missing.map((g) => `${g.away} @ ${g.home}`).join(', ')}. These count as zero for us until the pick is added.`, 'Add it', true);
    }
    const noOdds = data.games.filter((g) => !g.has_odds && !g.result && g.override.win == null);
    if (noOdds.length) note(`No betting odds yet for ${noOdds.length} of ${data.games.length} games; their win chances are estimated from public picks.`);
    if (!data.source) note('No public pick data yet, so the field is estimated from the odds.');

    const input = toInput();
    if (data.pool.as_of === null) input.seasonPrizes = [];
    const points = input.games.map((g) => g.lockPts).filter((x) => x != null);
    if (new Set(points).size !== points.length) {
      return note('Two games are fixed at the same number of points.', 'Fix it', true);
    }

    // The answer depends only on the input and the code, so reuse it.
    const key = 'optimal', stamp = window.OPTIMIZER_URL + JSON.stringify(input);
    try {
      const saved = JSON.parse(localStorage.getItem(key));
      if (saved && saved.stamp === stamp) return draw(input, saved.result);
    } catch (_) { /* private mode or bad data: just solve it */ }

    $('progress').hidden = false;
    const worker = new Worker(window.OPTIMIZER_URL);
    const fail = (msg) => { $('progress').hidden = true; note(`The optimizer stopped: ${msg}. Reload to try again.`, null, true); };
    worker.onerror = (e) => fail(e.message || 'could not load');
    worker.onmessage = (e) => {
      if (e.data.progress) { $('bar').value = e.data.progress; return; }
      worker.terminate();
      if (e.data.error) return fail(e.data.error);
      try { localStorage.setItem(key, JSON.stringify({ stamp, result: e.data.done })); } catch (_) { /* fine */ }
      draw(input, e.data.done);
    };
    worker.postMessage(input);
  }
  start();
})();
