/* Sorsa-mallit: kisan omasta datasta oppivat laskurit. Käyttävät window.Sorsa-ydintä.
   - lapModel: kierrosaika = kuski + bensa + renkaat + radan lämpö, robusti regressio (Huber)
   - Kalman: ero ja sen muutosnopeus kilpailijaan
   - monteCarlo: taktiikoiden vertailu satunnaisilla turva-autoilla ja hajonnalla */
(function () {
  'use strict';
  const med = a => { const s = a.slice().sort((x, y) => x - y), n = s.length; return n ? (n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2) : null };

  /* Painotettu pienimmän neliösumman ratkaisu normaaliyhtälöistä (Gauss, osittainen pivotointi). */
  function wls(X, y, w) {
    const p = X[0].length, A = Array.from({ length: p }, () => new Array(p + 1).fill(0));
    for (let i = 0; i < X.length; i++) {
      const xi = X[i], wi = w[i];
      for (let a = 0; a < p; a++) { if (!xi[a]) continue; for (let b = 0; b < p; b++) A[a][b] += wi * xi[a] * xi[b]; A[a][p] += wi * xi[a] * y[i] }
    }
    for (let a = 0; a < p; a++) A[a][a] += 1e-9;   // pieni harjanne: tunnistamattomat kertoimet pysyvät nollassa
    for (let c = 0; c < p; c++) {
      let m = c; for (let r = c + 1; r < p; r++) if (Math.abs(A[r][c]) > Math.abs(A[m][c])) m = r;
      [A[c], A[m]] = [A[m], A[c]];
      const d = A[c][c]; if (Math.abs(d) < 1e-12) continue;
      for (let r = 0; r < p; r++) { if (r === c) continue; const f = A[r][c] / d; if (!f) continue; for (let k = c; k <= p; k++) A[r][k] -= f * A[c][k] }
    }
    return A.map((row, i) => Math.abs(row[i]) < 1e-12 ? 0 : row[p] / row[i]);
  }
  const corr = (a, b) => { const n = a.length, ma = a.reduce((s, v) => s + v, 0) / n, mb = b.reduce((s, v) => s + v, 0) / n; let sab = 0, sa = 0, sb = 0; for (let i = 0; i < n; i++) { sab += (a[i] - ma) * (b[i] - mb); sa += (a[i] - ma) ** 2; sb += (b[i] - mb) ** 2 } return sa && sb ? sab / Math.sqrt(sa * sb) : 0 };

  /* Kierrosaikamalli. rows = [{t, d (kuski), burned (l poltettu stintin alusta), age (renkaan ikä krs), tt (radan lämpö), inStint (min kuskin vuoron alusta)}].
     Pittikierrokset jätetään pois ennen kutsua; muut kierrokset pidetään ja Huber-painot vaimentavat poikkeamat.
     Jos bensa ja renkaiden ikä kulkevat yhdessä (renkaat vaihdetaan joka pitissä), ne yhdistetään stintin trendiksi. */
  function lapModel(rows) {
    rows = rows.filter(r => r && r.t > 0 && r.d);
    if (rows.length < 8) return null;
    const D = [...new Set(rows.map(r => r.d))], T0 = med(rows.map(r => r.tt).filter(v => v != null)) ?? 0;
    const tts = rows.map(r => r.tt ?? T0), useT = Math.max(...tts) - Math.min(...tts) >= 2;
    const B = rows.map(r => r.burned || 0), G = rows.map(r => r.age || 0);
    const sep = Math.abs(corr(B, G)) < 0.9 && Math.max(...G) > 0;      // erottuvatko bensa ja renkaat
    const X = rows.map((r, i) => [...D.map(d => r.d === d ? 1 : 0), sep ? B[i] : (G[i] || B[i]), ...(sep ? [G[i]] : []), ...(useT ? [tts[i] - T0] : [])]);
    const y = rows.map(r => r.t);
    let w = rows.map(() => 1), beta = null, s = 1;
    for (let it = 0; it < 6; it++) {
      beta = wls(X, y, w);
      const res = X.map((x, i) => y[i] - x.reduce((a, v, j) => a + v * beta[j], 0));
      s = 1.4826 * med(res.map(Math.abs)) || 0.3;
      const k = 1.345 * s; w = res.map(r => Math.abs(r) <= k ? 1 : k / Math.abs(r));
    }
    const nd = D.length, mu = {}; D.forEach((d, i) => mu[d] = beta[i]);
    const res = X.map((x, i) => y[i] - x.reduce((a, v, j) => a + v * beta[j], 0));
    const out = { mu, T0, sigma: s, n: rows.length, sep, useT,
      trend: sep ? null : beta[nd],                 // s/krs stintin aikana (bensa + renkaat yhdessä); negatiivinen = nopeutuu
      fuel: sep ? beta[nd] : null,                  // s per poltettu litra (negatiivinen = kevenevä auto nopeutuu)
      tyre: sep ? beta[nd + 1] : null,              // s per renkaan ikäkierros
      temp: useT ? beta[nd + (sep ? 2 : 1)] : null, // s per °C
      resid: res };
    // väsymys: jäännöksen kulmakerroin kuskin vuoron kestosta (s/h), vain kun dataa on riittävästi
    out.fatigue = {};
    D.forEach(d => {
      const P = rows.map((r, i) => [r.inStint, res[i], w[i]]).filter((p, i) => rows[i].d === d && p[0] != null);
      if (P.length < 12) return;
      const mx = P.reduce((a, p) => a + p[0], 0) / P.length, my = P.reduce((a, p) => a + p[1], 0) / P.length;
      let sxy = 0, sxx = 0; P.forEach(p => { sxy += (p[0] - mx) * (p[1] - my); sxx += (p[0] - mx) ** 2 });
      if (!sxx) return;
      const b = sxy / sxx, se = Math.sqrt(P.reduce((a, p) => a + (p[1] - my - b * (p[0] - mx)) ** 2, 0) / Math.max(1, P.length - 2) / sxx);
      out.fatigue[d] = { perHour: b * 60, sig: Math.abs(b) > 2 * se, n: P.length };
    });
    return out;
  }
  /* Kuskin vauhti vakio-olosuhteissa (sama bensa, renkaat ja radan lämpö kaikille): reilu vertailu. */
  function fairPace(m, d, ref) {
    if (!m || m.mu[d] == null) return null;
    const r = ref || {};
    return m.mu[d] + (m.sep ? (m.fuel || 0) * (r.burned || 0) + (m.tyre || 0) * (r.age || 0) : (m.trend || 0) * (r.age || 0));
  }

  /* Kalman-suodin erolle: tila [ero s, muutos s/krs]. Mittaus = ero, aika-askel = kierroksia. */
  class Kalman {
    constructor(q = 0.002, r = 0.09) { this.q = q; this.r = r; this.x = null; this.P = null; this.lap = null }
    update(gap, lap) {
      if (gap == null || lap == null) return this;
      if (this.x == null) { this.x = [gap, 0]; this.P = [[1, 0], [0, 0.25]]; this.lap = lap; return this }
      const dt = Math.max(0, lap - this.lap); this.lap = lap;
      if (dt > 3) { this.x = [gap, this.x[1]]; return this }             // pitkä tauko (pitti): nollataan taso
      const [g, v] = this.x, P = this.P;
      const xp = [g + v * dt, v], q = this.q;
      const Pp = [[P[0][0] + dt * (P[1][0] + P[0][1]) + dt * dt * P[1][1] + q * dt, P[0][1] + dt * P[1][1]], [P[1][0] + dt * P[1][1], P[1][1] + q * dt]];
      const S = Pp[0][0] + this.r, K = [Pp[0][0] / S, Pp[1][0] / S], y = gap - xp[0];
      if (Math.abs(y) > 8) { this.x = [gap, v]; this.P = [[1, 0], [0, 0.25]]; return this }   // pitti tai vaurio: uusi taso
      this.x = [xp[0] + K[0] * y, xp[1] + K[1] * y];
      this.P = [[(1 - K[0]) * Pp[0][0], (1 - K[0]) * Pp[0][1]], [Pp[1][0] - K[1] * Pp[0][0], Pp[1][1] - K[1] * Pp[0][1]]];
      return this;
    }
    get rate() { return this.x ? this.x[1] : null }
    get gap() { return this.x ? this.x[0] : null }
    get sd() { return this.P ? Math.sqrt(this.P[1][1]) : null }
  }

  /* Monte Carlo: tactics = [{name, tot: [aika skenaariossa k]}], pr = skenaarioiden todennäköisyydet,
     laps ja pits = kisan kierrokset ja pittien määrä taktiikalla. Palauttaa jokaiselle: odotusarvo, huonoin 10 %, P(nopein). */
  function monteCarlo(tactics, pr, opt) {
    const N = (opt && opt.n) || 800, sl = (opt && opt.lapSd) || 0.4, sp = (opt && opt.pitSd) || 2.5;
    let seed = 12345; const rnd = () => (seed = (seed * 1664525 + 1013904223) % 4294967296) / 4294967296;   // toistettava
    const norm = () => { let u = 0, v = 0; while (!u) u = rnd(); while (!v) v = rnd(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v) };
    const cum = []; let c = 0; pr.forEach(p => { c += p; cum.push(c) });
    const res = tactics.map(() => []), wins = tactics.map(() => 0);
    for (let i = 0; i < N; i++) {
      const u = rnd() * c, k = Math.max(0, cum.findIndex(x => u <= x));
      let best = Infinity, bi = 0;
      tactics.forEach((t, j) => {
        const base = t.tot[k] ?? t.tot[0];
        const v = base + norm() * sl * Math.sqrt(t.laps || 100) + norm() * sp * Math.sqrt(t.pits || 1);
        res[j].push(v); if (v < best) { best = v; bi = j }
      });
      wins[bi]++;
    }
    return tactics.map((t, j) => { const s = res[j].sort((a, b) => a - b); return { name: t.name, mean: s.reduce((a, v) => a + v, 0) / N, p10: s[Math.floor(N * 0.1)], p90: s[Math.floor(N * 0.9)], pBest: wins[j] / N } });
  }

  /* Rengaskuluman kutistus: kuskin oma arvo vedetään yhteisen keskiarvon suuntaan, kun dataa on vähän (k = kierroksia). */
  const shrink = (own, nOwn, common, k = 20) => own == null ? common : (nOwn * own + k * common) / (nOwn + k);

  /* Dynaaminen ohjelmointi stinteille: jokaisen stintin pituus ja renkaanvaihto (kaikki neljä) jokaiseen pittiin.
     Minimoi pittiajan + rengas- ja bensakustannukset. o: {N kierroksia maaliin, fpl, tank, res, mp pakollisia pittejä,
     fs täysi pitti joka kerta, save (0.85 = enintään 15 % säästö), cap (lyhennä maksimistinttiä), fuel0 ja age0 (nykytila),
     pitCost(litrat, renkaat), tyreCost(ikä, L), tyreOk(ikä, L), fuelCost(alkubensa, L)}.
     Palauttaa {Ls: stintit ennen kutakin pittiä, ms: renkaat pitti pitiltä (15/0), last, first, cost} tai null. */
  function dpStints(o) {
    const N = Math.max(1, Math.round(o.N)), f = o.fpl, res = o.res || 0, use = o.tank - res, FS = !!o.fs, mp = Math.max(0, o.mp || 0), a0 = Math.max(0, Math.round(o.age0 || 0));
    if (!(f > 0) || !(use > 0)) return null;
    const sv = o.save || 1, Lmax = Math.max(1, Math.floor(use / (f * sv) + 1e-9) - (o.cap || 0));
    const tc = o.tyreCost || (() => 0), ok = o.tyreOk || (() => true), fc = o.fuelCost || (() => 0), pit = o.pitCost, A = N + a0 + 2;
    const FW = [0]; for (let L = 1; L <= Lmax; L++) FW[L] = fc(FS ? o.tank : Math.min(o.tank, L * f + res), L);
    const lit = L => Math.min(L * f, use), pitFS = L => pit(lit(L), true);
    const P = mp + 1, ix = (p, n, a) => (p * (N + 1) + n) * (A + 1) + a, Q = new Float64Array(P * (N + 1) * (A + 1)).fill(Infinity), CH = new Int32Array(Q.length).fill(-1);
    for (let n = N - 1; n >= 1; n--) for (let p = P - 1; p >= 0; p--) for (let a = 0; a <= Math.min(A - 1, n + a0); a++) {
      let best = Infinity, ch = -1;
      for (const m of FS ? [1] : [0, 1]) { const a1 = m ? 0 : a;
        for (let L = 1; L <= Lmax && n + L <= N; L++) { if (!ok(a1, L)) break;
          const end = n + L === N ? (p >= mp ? 0 : Infinity) : (FS ? pitFS(L) : 0) + Q[ix(Math.min(p + 1, mp), n + L, Math.min(A - 1, a1 + L))]; if (end === Infinity) continue;
          const c = (FS ? 0 : pit(lit(L), !!m)) + tc(a1, L) + FW[L] + end; if (c < best) { best = c; ch = m * 10000 + L } } }
      Q[ix(p, n, a)] = best; CH[ix(p, n, a)] = ch }
    const L0max = o.fuel0 != null ? Math.floor(Math.max(0, o.fuel0 - res) / (f * sv) + 1e-9) : Lmax; let best = Infinity, L0 = -1;
    for (let L = 1; L <= Math.min(L0max, N); L++) { if (!ok(a0, L)) break;
      const fw = o.fuel0 != null ? fc(o.fuel0, L) : FW[L], end = L === N ? (mp <= 0 ? 0 : Infinity) : (FS ? pitFS(L) : 0) + Q[ix(Math.min(1, mp), L, Math.min(A - 1, a0 + L))];
      const c = tc(a0, L) + fw + end; if (c < best) { best = c; L0 = L } }
    if (L0 < 0) return null;
    const Ls = [], ms = []; let n = L0, p = Math.min(1, mp), a = a0 + L0; if (n < N) Ls.push(L0);
    while (n < N) { const ch = CH[ix(p, n, Math.min(A - 1, a))]; if (ch < 0) return null; const m = Math.floor(ch / 10000), L = ch % 10000; ms.push(m ? 15 : 0); if (m) a = 0;
      if (n + L < N) Ls.push(L); n += L; a += L; p = Math.min(p + 1, mp) }
    return { Ls, ms, last: N - Ls.reduce((x, y) => x + y, 0), cost: best, first: L0 };
  }

  window.SorsaModels = { lapModel, fairPace, Kalman, monteCarlo, shrink, wls, med, dpStints };
})();
