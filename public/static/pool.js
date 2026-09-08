/* Pick-card state.
 *
 * Editing is entirely local: tapping a winner or reordering the ladder never
 * touches the network. The whole card is posted once, 800ms after the last
 * edit. The previous version fired one request per pick -- up to 48 per sync --
 * which is unusable on a phone with a weak signal.
 *
 * The ranking is a list order, so a duplicate confidence value is not
 * representable. There is no validation to fail and no error to show.
 */
function card() {
  const raw = JSON.parse(document.getElementById('pool-data').textContent);

  return {
    week: raw.week,
    games: Object.fromEntries(raw.games.map((g) => [g.id, g])),
    allGames: raw.games,
    winners: {},
    order: [],
    lockedConf: {},
    step: 1,
    status: '',
    error: '',
    justMoved: null,
    timer: null,

    init() {
      for (const [id, p] of Object.entries(raw.picks)) {
        if (p.team) this.winners[id] = p.team;
        const g = this.games[id];
        if (g && g.locked && p.confidence) this.lockedConf[id] = p.confidence;
      }
      // Server-supplied order is weakest-first; the UI shows strongest-first.
      this.order = raw.ladder.filter((id) => this.unlockedPicked(id)).reverse();
      this.syncOrder();
      if (this.picked > 0 && this.picked === this.total) this.step = 2;
      this.$nextTick(() => this.initDrag());
      this.restoreLocal();
    },

    // ---- derived ---------------------------------------------------------
    get total() { return this.allGames.length; },
    get picked() {
      return this.allGames.filter((g) => this.winners[g.id]).length;
    },
    get available() {
      const taken = new Set(Object.values(this.lockedConf));
      const out = [];
      for (let i = 1; i <= this.total; i++) if (!taken.has(i)) out.push(i);
      return out;
    },
    get lockedList() {
      return this.allGames
        .filter((g) => g.locked && this.winners[g.id])
        .map((g) => ({
          id: g.id,
          confidence: this.lockedConf[g.id] ?? null,
          label: this.label(g.id),
          sub: this.sub(g.id),
        }));
    },

    unlockedPicked(id) {
      const g = this.games[id];
      return g && !g.locked && this.winners[id];
    },

    /** Confidence for row i. Top of the list gets the highest value left. */
    confFor(i) {
      const pool = this.available;
      const idx = pool.length - 1 - i;
      return idx >= 0 ? pool[idx] : '--';
    },
    topValue() { return this.confFor(0); },

    label(id) {
      const g = this.games[id];
      if (!g) return '';
      const pick = this.winners[id];
      const opp = pick === g.home ? g.away : g.home;
      return `${pick} over ${opp}`;
    },
    sub(id) {
      const g = this.games[id];
      if (!g) return '';
      const wp = this.winners[id] === g.home ? g.wpHome : g.wpAway;
      return `${g.when} · ${Math.round(wp * 100)}%`;
    },
    headline() {
      if (this.picked < this.total) return `${this.total - this.picked} games still to pick.`;
      return 'All picked. Check the order, then you’re done.';
    },
    dots() {
      const on = this.picked;
      return `<b>${'●'.repeat(on)}</b>${'○'.repeat(Math.max(0, this.total - on))} ${on}/${this.total}`;
    },

    // ---- edits -----------------------------------------------------------
    choose(id, team) {
      const g = this.games[id];
      if (!g || g.locked) return;
      const flipped = this.winners[id] && this.winners[id] !== team;
      this.winners[id] = team;
      if (!this.order.includes(id)) {
        // New pick starts at the position its odds suggest.
        this.order.push(id);
        this.sortByOdds(false);
      } else if (flipped) {
        this.sortByOdds(false);
      }
      this.queueSave();
    },

    move(i, delta) {
      const j = i + delta;
      if (j < 0 || j >= this.order.length) return;
      const id = this.order[i];
      this.order.splice(i, 1);
      this.order.splice(j, 0, id);
      this.justMoved = id;
      setTimeout(() => { this.justMoved = null; }, 260);
      this.$nextTick(() => {
        const el = this.$refs.list?.querySelector(`[data-id="${id}"]`);
        // Keep the moved row under the thumb instead of letting the list
        // shift out from under it.
        el?.scrollIntoView({ block: 'nearest' });
      });
      this.queueSave();
    },

    sortByOdds(save = true) {
      this.order.sort((a, b) => this.conviction(b) - this.conviction(a));
      if (save) this.queueSave();
    },
    seedFromVegas() { this.sortByOdds(true); },

    conviction(id) {
      const g = this.games[id];
      if (!g) return 0;
      return this.winners[id] === g.home ? g.wpHome : g.wpAway;
    },

    syncOrder() {
      const seen = new Set(this.order);
      for (const g of this.allGames) {
        if (this.unlockedPicked(g.id) && !seen.has(g.id)) this.order.push(g.id);
      }
      this.order = this.order.filter((id) => this.unlockedPicked(id));
    },

    initDrag() {
      if (!this.$refs.list || typeof Sortable === 'undefined') return;
      Sortable.create(this.$refs.list, {
        animation: 150,
        handle: '.rank__drag',
        ghostClass: 'sortable-ghost',
        onEnd: () => {
          this.order = Array.from(this.$refs.list.querySelectorAll('[data-id]'))
            .map((el) => el.dataset.id);
          this.queueSave();
        },
      });
    },

    // ---- persistence -----------------------------------------------------
    localKey() { return `card:${this.week}`; },

    saveLocal() {
      try {
        localStorage.setItem(this.localKey(), JSON.stringify({
          winners: this.winners, order: this.order, at: Date.now(),
        }));
      } catch (e) { /* private browsing; the server copy is authoritative */ }
    },

    restoreLocal() {
      // Only used to surface work that never reached the server.
      try {
        const cached = JSON.parse(localStorage.getItem(this.localKey()) || 'null');
        if (cached && cached.pending) this.queueSave();
      } catch (e) { /* ignore */ }
    },

    queueSave() {
      this.syncOrder();
      this.saveLocal();
      this.status = 'Saving…';
      this.error = '';
      clearTimeout(this.timer);
      this.timer = setTimeout(() => this.flush(), 800);
    },

    async flush() {
      clearTimeout(this.timer);
      const body = {
        winners: this.winners,
        // Server expects weakest-first; the UI is strongest-first.
        order: [...this.order].reverse(),
      };
      try {
        const res = await fetch(`/w/${this.week}/save`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        const data = await res.json();
        if (!data.ok) {
          this.error = data.error || 'Could not save.';
          return;
        }
        this.error = '';
        this.status = `Saved · ${data.ranked}/${data.total} ranked`;
        if (data.skipped && data.skipped.length) {
          this.error = `${data.skipped.length} game(s) already kicked off.`;
        }
        try { localStorage.removeItem(this.localKey()); } catch (e) { /* ignore */ }
      } catch (e) {
        this.error = 'Offline — saved on this phone.';
      }
    },
  };
}

// Commit immediately when the app is backgrounded, rather than losing the
// debounce window to the phone locking.
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') {
    document.querySelectorAll('[x-data]').forEach((el) => {
      if (el._x_dataStack?.[0]?.flush) el._x_dataStack[0].flush();
    });
  }
});
