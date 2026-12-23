/* Pool optimizer: which card wins the most prize money, not the most points.
 *
 * Runs as a Web Worker in the browser and as a plain module under node (tests).
 *
 *   1. Simulate the week many times: game results from the win probabilities,
 *      every opponent's full card from the public pick % and average points,
 *      then the remaining weeks and the season standings.
 *   2. A card's value is its average payout across those simulations:
 *      weekly prize + season prizes, ties splitting the money.
 *   3. Hill-climb over cards (flip a pick, swap two point values, or both).
 *   4. Report every number on a second, independent set of simulations, so the
 *      winner is not flattered by the luck of the draw it was chosen on.
 *
 * "How far behind are we" needs no special rule. It is in the standings, so
 * the best card turns safer or bolder by itself.
 */
(function (root) {
  'use strict';

  const AWAY = 1, HOME = 0, TIE = 2;
  // Dollars per expected point. Only separates cards whose prize value is the
  // same to within simulation noise, in favour of the one scoring more.
  const POINT_VALUE = 0.02;
  const TOP = 8; // opponents' best totals kept per simulation

  function rng(seed) { // mulberry32
    let a = seed >>> 0;
    return () => {
      a = (a + 0x6D2B79F5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  function gaussian(rand) {
    return Math.sqrt(-2 * Math.log(1 - rand())) * Math.cos(2 * Math.PI * rand());
  }

  // ------------------------------------------------------------ the field

  /* One opponent = a side per game drawn from the public %, then a ranking of
   * those picks by "how sure they are" plus personal noise. Writes the rank to
   * pts and the side to side. */
  function drawCard(games, lat, rand, pts, side, off) {
    const n = games.length;
    const keys = drawCard.keys || (drawCard.keys = new Float64Array(64));
    for (let g = 0; g < n; g++) {
      const s = rand() < games[g].q ? AWAY : HOME;
      side[off + g] = s;
      keys[g] = lat[s][g] + gaussian(rand);
    }
    for (let g = 0; g < n; g++) {
      let r = 1;
      for (let h = 0; h < n; h++) if (keys[h] < keys[g]) r++;
      pts[off + g] = r;
    }
  }

  /* Find how sure the field is about each side so that simulated cards
   * reproduce the average points given. The spread between games is what sets
   * how much individuals disagree, so there is nothing to hand-tune. */
  function fitField(games, rand) {
    const n = games.length, mid = (n + 1) / 2, max = n * (n + 1) / 2;
    let sum = 0;
    for (const g of games) sum += g.q * g.ptsAway + (1 - g.q) * g.ptsHome;
    // Real cards use 1..N once each, so the averages must add up to that.
    const scale = sum > 0 ? max / sum : 1;
    const clamp = (x) => Math.min(n - 0.2, Math.max(1.2, x * scale));
    const target = [games.map((g) => clamp(g.ptsHome)), games.map((g) => clamp(g.ptsAway))];
    const lat = target.map((t) => t.map((x) => (x - mid) / 4));
    const M = 1500, pts = new Uint8Array(n), side = new Uint8Array(n);
    for (let it = 0; it < 40; it++) {
      const tot = [new Float64Array(n), new Float64Array(n)];
      const cnt = [new Float64Array(n), new Float64Array(n)];
      for (let m = 0; m < M; m++) {
        drawCard(games, lat, rand, pts, side, 0);
        for (let g = 0; g < n; g++) { tot[side[g]][g] += pts[g]; cnt[side[g]][g]++; }
      }
      const step = it < 25 ? 1.5 : 0.6;
      for (const s of [0, 1]) for (let g = 0; g < n; g++) {
        if (cnt[s][g] > 15) lat[s][g] += step * (target[s][g] - tot[s][g] / cnt[s][g]) / n;
      }
    }
    return lat;
  }

  function buildBank(games, size, rand) {
    const n = games.length, lat = fitField(games, rand);
    const pts = new Uint8Array(size * n), side = new Uint8Array(size * n);
    for (let c = 0; c < size; c++) drawCard(games, lat, rand, pts, side, c * n);
    return { n, size, pts, side };
  }

  /* Standings we were not given: fit a bell curve to the scores we have (they
   * are the top of the table) and read the missing places off it. */
  function normalQuantile(p) {
    let lo = -6, hi = 6;
    const cdf = (x) => {
      const t = 1 / (1 + 0.2316419 * Math.abs(x));
      const d = 0.3989423 * Math.exp(-x * x / 2);
      const u = d * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274))));
      return x > 0 ? 1 - u : u;
    };
    for (let i = 0; i < 50; i++) { const m = (lo + hi) / 2; if (cdf(m) < p) lo = m; else hi = m; }
    return (lo + hi) / 2;
  }
  function fillStandings(scores, count) {
    const known = scores.slice(0, count).sort((a, b) => b - a);
    if (known.length >= count) return known;
    const z = (i) => normalQuantile(1 - (i + 0.625) / (count + 0.25));
    let slope = 28, icpt = known.length ? known[known.length - 1] - slope * z(known.length - 1) : 0;
    if (known.length >= 8) {
      const xs = known.map((_, i) => z(i)), k = known.length;
      const mx = xs.reduce((a, b) => a + b) / k, my = known.reduce((a, b) => a + b) / k;
      let sxy = 0, sxx = 0;
      for (let i = 0; i < k; i++) { sxy += (xs[i] - mx) * (known[i] - my); sxx += (xs[i] - mx) ** 2; }
      slope = sxy / sxx; icpt = my - slope * mx;
    }
    const floor = known.length ? known[known.length - 1] : Infinity;
    const out = known.slice();
    for (let i = known.length; i < count; i++) out.push(Math.round(Math.min(floor, icpt + slope * z(i))));
    return out;
  }

  // --------------------------------------------------------------- cards

  /* The most-points card: every favourite, biggest favourite highest. Locked
   * sides and points are respected. */
  function chalkCard(games, sideOf) {
    const n = games.length;
    const side = games.map((g) => (g.lockSide != null ? g.lockSide
      : sideOf ? sideOf(g) : g.p >= 0.5 ? AWAY : HOME));
    const pts = new Array(n).fill(0), used = new Set();
    games.forEach((g, i) => { if (g.lockPts != null) { pts[i] = g.lockPts; used.add(g.lockPts); } });
    // A game that kicked off with nothing recorded scores 0; assume it used up
    // one of the smallest values.
    const free = [];
    for (let v = 1; v <= n; v++) if (!used.has(v)) free.push(v);
    games.forEach((g, i) => { if (g.dead) { pts[i] = 0; free.shift(); } });
    const pr = (i) => (side[i] === AWAY ? games[i].p : 1 - games[i].p);
    const open = games.map((_, i) => i).filter((i) => games[i].lockPts == null && !games[i].dead);
    open.sort((a, b) => pr(a) - pr(b));
    open.forEach((i, k) => { pts[i] = free[k]; });
    return { side, pts };
  }

  // --------------------------------------------------------- simulations

  function simulate(input, banks, S, seed) {
    const rand = rng(seed);
    const { games, future, weeksLeft } = input;
    const n = games.length, opp = input.opponents, nOpp = opp.length;
    const outcome = games.map(() => new Uint8Array(S));
    const base = new Int32Array(S);      // our total before this week's points
    const wkMax = new Int16Array(S), wkTies = new Uint8Array(S);
    const top = new Int32Array(S * TOP).fill(-1);
    const fieldWk = { sum: 0, count: 0 };
    const fn = future.length, paid = input.seasonPrizes.length;
    const res = new Uint8Array(n), fres = new Uint8Array(fn);
    const best = new Int32Array(TOP), tot = new Int32Array(nOpp);
    const rank = () => { // opponents' best totals, highest first
      best.fill(-1);
      for (let o = 0; o < nOpp; o++) {
        const t = tot[o];
        if (t <= best[TOP - 1]) continue;
        let k = TOP - 1;
        while (k > 0 && best[k - 1] < t) { best[k] = best[k - 1]; k--; }
        best[k] = t;
      }
    };
    for (let s = 0; s < S; s++) {
      for (let g = 0; g < n; g++) {
        const r = games[g].result != null ? games[g].result : rand() < games[g].p ? AWAY : HOME;
        res[g] = r; outcome[g][s] = r;
      }
      let mx = -1, ties = 0;
      for (let o = 0; o < nOpp; o++) {
        const c = ((rand() * banks.now.size) | 0) * n;
        let wk = 0;
        for (let g = 0; g < n; g++) if (banks.now.side[c + g] === res[g]) wk += banks.now.pts[c + g];
        fieldWk.sum += wk; fieldWk.count++;
        if (wk > mx) { mx = wk; ties = 1; } else if (wk === mx) ties++;
        tot[o] = opp[o] + wk;
      }
      rank();
      // Later weeks: we play it safe while in the money and take chances while
      // out of it. This week's card is not known here, so its average stands in
      // when judging where we are.
      let me = input.ourScore;
      for (let w = 0; w < weeksLeft; w++) {
        const behind = paid > 0 && me + input.typicalWeek < best[paid - 1];
        const mine = behind ? input.plans.bold : input.plans.safe;
        for (let g = 0; g < fn; g++) {
          const r = rand() < future[g].p ? AWAY : HOME;
          fres[g] = r;
          if (r === mine.side[g]) me += mine.pts[g];
        }
        for (let o = 0; o < nOpp; o++) {
          const c = ((rand() * banks.future.size) | 0) * fn;
          for (let g = 0; g < fn; g++) if (banks.future.side[c + g] === fres[g]) tot[o] += banks.future.pts[c + g];
        }
        rank();
      }
      base[s] = me;
      wkMax[s] = mx; wkTies[s] = ties;
      top.set(best, s * TOP);
    }
    return { S, n, outcome, base, wkMax, wkTies, top, fieldAverage: fieldWk.sum / fieldWk.count };
  }

  function scores(sim, card) {
    const out = new Int16Array(sim.S);
    for (let g = 0; g < sim.n; g++) {
      const o = sim.outcome[g], side = card.side[g], pts = card.pts[g];
      for (let s = 0; s < sim.S; s++) if (o[s] === side) out[s] += pts;
    }
    return out;
  }

  /* Season money at one total, given the opponents' best totals. Tied places
   * pool their prizes and split them. */
  function seasonPrize(prizes, top, at, total) {
    let above = 0;
    while (above < TOP && top[at + above] > total) above++;
    if (above >= prizes.length) return 0;
    let tied = 0;
    while (above + tied < TOP && top[at + above + tied] === total) tied++;
    let pot = 0;
    for (let k = above; k <= above + tied && k < prizes.length; k++) pot += prizes[k];
    return pot / (tied + 1);
  }

  /* Average payout, with columns a and b of the card changed by the given
   * side/points. This is the inner loop: no allocation. */
  function value(sim, input, sc, card, a, sa, pa, b, sb, pb) {
    const { S, wkMax, wkTies, top, base } = sim, prizes = input.seasonPrizes;
    const last = prizes.length - 1, weekly = input.weeklyPrize;
    const oa = a >= 0 ? sim.outcome[a] : null, ob = b >= 0 ? sim.outcome[b] : null;
    const a0 = a >= 0 ? card.side[a] : 0, ap = a >= 0 ? card.pts[a] : 0;
    const b0 = b >= 0 ? card.side[b] : 0, bp = b >= 0 ? card.pts[b] : 0;
    let money = 0, points = 0;
    for (let s = 0; s < S; s++) {
      let x = sc[s];
      if (oa) { const o = oa[s]; if (o === a0) x -= ap; if (o === sa) x += pa; }
      if (ob) { const o = ob[s]; if (o === b0) x -= bp; if (o === sb) x += pb; }
      points += x;
      if (x >= wkMax[s]) money += x > wkMax[s] ? weekly : weekly / (wkTies[s] + 1);
      const t = base[s] + x;
      if (last >= 0 && t >= top[s * TOP + last]) money += seasonPrize(prizes, top, s * TOP, t);
    }
    return money / S + input.pointValue * points / S;
  }

  function climb(sim, input, start) {
    const games = input.games, n = games.length;
    const card = { side: start.side.slice(), pts: start.pts.slice() };
    let sc = scores(sim, card), best = value(sim, input, sc, card, -1, 0, 0, -1, 0, 0);
    for (let sweep = 0; sweep < 40; sweep++) {
      let top = best + 1e-9, move = null;
      const consider = (a, sa, pa, b, sb, pb) => {
        const v = value(sim, input, sc, card, a, sa, pa, b, sb, pb);
        if (v > top) { top = v; move = [a, sa, pa, b, sb, pb]; }
      };
      for (let i = 0; i < n; i++) {
        const gi = games[i];
        if (gi.dead) continue;
        const flipI = gi.lockSide == null, si = card.side[i];
        if (flipI) consider(i, 1 - si, card.pts[i], -1, 0, 0);
        if (gi.lockPts != null) continue;
        for (let j = i + 1; j < n; j++) {
          const gj = games[j];
          if (gj.dead || gj.lockPts != null) continue;
          const sj = card.side[j], flipJ = gj.lockSide == null;
          consider(i, si, card.pts[j], j, sj, card.pts[i]);
          if (flipI) consider(i, 1 - si, card.pts[j], j, sj, card.pts[i]);
          if (flipJ) consider(i, si, card.pts[j], j, 1 - sj, card.pts[i]);
        }
      }
      if (!move) break;
      const [a, sa, pa, b, sb, pb] = move;
      card.side[a] = sa; card.pts[a] = pa;
      if (b >= 0) { card.side[b] = sb; card.pts[b] = pb; }
      sc = scores(sim, card); best = top;
    }
    return { card, value: best };
  }

  function report(sim, input, card) {
    const sc = scores(sim, card), S = sim.S, prizes = input.seasonPrizes;
    let weekly = 0, season = 0, pWeek = 0, pCash = 0, pFirst = 0, points = 0, sq = 0;
    for (let s = 0; s < S; s++) {
      const x = sc[s], t = sim.base[s] + x;
      points += x;
      let w = 0;
      if (x > sim.wkMax[s]) w = 1; else if (x === sim.wkMax[s]) w = 1 / (sim.wkTies[s] + 1);
      const m = seasonPrize(prizes, sim.top, s * TOP, t);
      pWeek += w; weekly += w * input.weeklyPrize; season += m;
      if (m > 0) pCash++;
      if (t >= sim.top[s * TOP]) pFirst++;
      sq += (w * input.weeklyPrize + m) ** 2;
    }
    const total = (weekly + season) / S;
    return {
      total, weekly: weekly / S, season: season / S, winWeek: pWeek / S,
      cash: pCash / S, first: pFirst / S, points: points / S,
      error: Math.sqrt(Math.max(0, sq / S - total * total) / S),
    };
  }

  function average(games, card) {
    return games.reduce((sum, g, i) => {
      const hit = g.result != null ? +(g.result === card.side[i]) : card.side[i] === AWAY ? g.p : 1 - g.p;
      return sum + hit * card.pts[i];
    }, 0);
  }

  /* How we would play later weeks: favourites in order while in the money, and
   * a bolder card while out of it. How bold is itself tested -- several cards,
   * from mildly contrarian to win-this-week-or-bust, each played out over the
   * rest of the season -- because too bold wastes points as surely as too safe. */
  function futurePlans(input, banks, opt, chalk) {
    const games = input.future.map((g) => ({ p: g.p, q: g.q }));
    const safe = chalkCard(games);
    if (opt.alwaysSafe || !input.seasonPrizes.length) return { safe, bold: safe };
    const solo = {
      games, future: [], weeksLeft: 0, ourScore: 0, seasonPrizes: [],
      weeklyPrize: 50, opponents: input.opponents.map(() => 0),
    };
    const sim = simulate(solo, { now: banks.future }, 12000, opt.seed + 3);
    let bold = safe, best = -1;
    for (const pointValue of [null, 0.5, 0.2, 0.02]) {
      const plan = pointValue === null ? safe
        : climb(sim, Object.assign({ pointValue }, solo), safe).card;
      const trial = Object.assign({}, input, { plans: { safe, bold: plan } });
      const money = report(simulate(trial, banks, 12000, opt.seed + 4), input, chalk).season;
      if (money > best) { best = money; bold = plan; }
    }
    return { safe, bold };
  }

  // ------------------------------------------------------------ top level

  /* input: { games: [{id, p, q, ptsAway, ptsHome, lockSide, lockPts, dead, result}],
   *          future: [{p, q, ptsAway, ptsHome}], weeksLeft, ourScore,
   *          standings: [opponent scores], poolSize, seasonPrizes, weeklyPrize } */
  function optimize(raw, options, onProgress) {
    const opt = Object.assign({ search: 12000, check: 50000, bank: 20000, seed: 20260917 }, options);
    const tick = onProgress || (() => {});
    const input = Object.assign({ pointValue: POINT_VALUE }, raw);
    input.opponents = fillStandings(raw.standings, raw.poolSize - 1);
    const rand = rng(opt.seed);
    tick(0.03);
    const banks = { now: buildBank(input.games, opt.bank, rand) };
    banks.future = input.weeksLeft ? buildBank(input.future, opt.bank, rand) : banks.now;
    tick(0.1);
    const chalk = chalkCard(input.games);
    input.typicalWeek = average(input.games, chalk);
    input.plans = input.weeksLeft ? futurePlans(input, banks, opt, chalk) : null;
    tick(0.18);
    const sim = simulate(input, banks, opt.search, opt.seed + 1);
    tick(0.25);

    // Different starting points, so one bad hill does not decide the answer.
    const starts = [chalk];
    for (const edge of [0.42, 0.35]) {
      // Side with the unpopular team in games it can plausibly win.
      starts.push(chalkCard(input.games, (g) => {
        const fav = g.p >= 0.5 ? AWAY : HOME, dogP = Math.min(g.p, 1 - g.p);
        const favShare = fav === AWAY ? g.q : 1 - g.q;
        return dogP > edge && favShare > 0.65 ? 1 - fav : fav;
      }));
    }
    for (let k = 0; k < 2; k++) {
      starts.push(chalkCard(input.games, (g) => (rand() < g.p ? AWAY : HOME)));
    }
    const found = starts.map((s, k) => {
      const r = climb(sim, input, s);
      tick(0.25 + 0.5 * (k + 1) / starts.length);
      return r;
    });

    const check = simulate(input, banks, opt.check, opt.seed + 2);
    tick(0.95);
    const score = (r) => r.total + POINT_VALUE * r.points;
    const seen = found.map((f) => ({ card: f.card, report: report(check, input, f.card) }));
    seen.push({ card: chalk, report: report(check, input, chalk) });
    seen.sort((x, y) => score(y.report) - score(x.report));
    const best = seen[0];

    // What each pick is worth: the prize money lost by taking the other team.
    const flipCost = input.games.map((g, i) => {
      if (g.dead || g.lockSide != null) return null;
      const side = best.card.side.slice(); side[i] = 1 - side[i];
      return best.report.total - report(check, input, { side, pts: best.card.pts }).total;
    });
    tick(1);
    return {
      side: best.card.side, pts: best.card.pts, flipCost,
      report: best.report, chalk, chalkReport: report(check, input, chalk),
      fieldAverage: check.fieldAverage, opponents: input.opponents,
    };
  }

  const api = { optimize, chalkCard, fillStandings, buildBank, seasonPrize, rng, AWAY, HOME, TIE };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else if (typeof WorkerGlobalScope !== 'undefined' && root instanceof WorkerGlobalScope) {
    root.onmessage = (e) => {
      try {
        root.postMessage({ done: optimize(e.data, null, (p) => root.postMessage({ progress: p })) });
      } catch (err) { root.postMessage({ error: String(err && err.message || err) }); }
    };
  }
})(typeof self !== 'undefined' ? self : globalThis);
