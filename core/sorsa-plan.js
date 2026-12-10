/* Sorsa: stint planin laskenta ja taulukko. Pitwall, Planner ja Sorsa Driver käyttävät samaa, joten suunnitelma on kaikissa sama.
   SorsaPlan.make(getS) palauttaa funktiot, jotka lukevat kisan tilaa getS():stä (sama rakenne kuin tietokannan d-osa).
   Planner antaa muokatun tilan (valitun taktiikan ja auton arvot) esikatseluun ennen käyttöönottoa.
   Ladataan sorsa-core.js:n ja sorsa-models.js:n jälkeen. */
(function () {
  const CORN = ['LF', 'RF', 'LR', 'RR'];
  const PAL = ['#ff6b6b', '#ff8fd8', '#b48cff', '#6fb8ff', '#4fd1c5', '#7be27b', '#ffd166', '#ff9f5a', '#d0d5da', '#e0a3ff', '#a3e635', '#fda4af', '#93c5fd', '#fcd34d', '#86efac', '#f0abfc'];
  const esc = s => Sorsa.esc(s);
  const klo = t => t == null ? '–' : 'klo ' + Sorsa.hms(((Math.round(t / 60) * 60 % 86400) + 86400) % 86400).slice(0, -3).replace(':', '.');

  function make(getS) {
    const St = () => { const s = getS() || {}; for (const k of ['cars', 'drivers', 'pits', 'laps', 'stops', 'temps']) if (!s[k] || typeof s[k] !== 'object') s[k] = {}; return s };
    const R = () => Sorsa.rulesOf(St().config);
    const isRace = () => { const t = St().session?.type; return !t || /race/i.test(t) };
    const effCls = num => { const S = St(); return S.config?.cars?.[num]?.cls || (S.field?.rows || []).find(r => String(r.num) === String(num))?.cls || '' };
    const ruleCls = num => St().config?.cars?.[num]?.cls || Sorsa.classOf(R(), num, effCls(num)) || effCls(num);   // luokka sääntöjen nimellä (numeroalueet)
    const roster = num => (St().config?.cars?.[num]?.drivers || []).filter(Boolean);   // kiertojärjestys = Asetusten kuskilista

    /* ---------- kuskit ---------- */
    function swapsOf(num) {
      const S = St(), sw = (S.drivers?.[num]?.swaps || []).filter(Boolean).slice().sort((a, b) => a.lap - b.lap);
      if (!sw.length || sw[0].lap > 0) { const first = roster(num)[0]; if (first) sw.unshift({ lap: 0, name: first, auto: true }) }
      return sw;
    }
    function lapsByDriver(num, a, b) { const sw = swapsOf(num), out = {}; sw.forEach((s, i) => { const e = i + 1 < sw.length ? sw[i + 1].lap : Infinity, lo = Math.max(a, s.lap), hi = Math.min(b, e); if (hi > lo) out[s.name] = (out[s.name] || 0) + hi - lo }); return out }
    function rotation(num) {
      const S = St(), pre = preRace(), car = pre ? {} : (S.cars[num] || {}), sw = pre ? [] : swapsOf(num), ros = roster(num);
      const laps = car.laps || 0, tot = {}; ros.forEach(d => tot[d] = 0);
      sw.forEach((s, i) => { const end = i + 1 < sw.length ? sw[i + 1].lap : laps; tot[s.name] = (tot[s.name] || 0) + Math.max(0, end - s.lap) });
      const cur = sw.length ? sw[sw.length - 1] : null, n = ros.length || Object.keys(tot).length;
      const lim = Sorsa.driverLimits(R(), n, carP(num).lt, raceLen(), raceLapsEst(num));
      return { cur: cur?.name || '–', cons: cur ? Math.max(0, laps - cur.lap) : 0, tot, lc: lim.lc, lt: lim.lt, n };
    }
    /* Kuskit, jotka eivät ole Asetusten kuskilistassa (esim. iRacing-nimi eri kuin asetettu nimi): rajat ja kierto menisivät väärin. */
    const dist = (a, b) => { a = a.toLowerCase(); b = b.toLowerCase(); const d = Array.from({ length: b.length + 1 }, (_, i) => i); for (let i = 1; i <= a.length; i++) { let p = d[0]; d[0] = i; for (let j = 1; j <= b.length; j++) { const t = d[j]; d[j] = Math.min(d[j] + 1, d[j - 1] + 1, p + (a[i - 1] === b[j - 1] ? 0 : 1)); p = t } } return d[b.length] };
    function similarNames(num) { const L = roster(num), out = []; for (let i = 0; i < L.length; i++) for (let j = i + 1; j < L.length; j++) if (dist(L[i], L[j]) <= 2) out.push([L[i], L[j]]); return out }
    function unknownDrivers(num) { const ros = new Set(roster(num)); return [...new Set((St().drivers?.[num]?.swaps || []).filter(s => s && !s.auto).map(s => s.name))].filter(n => n && !ros.has(n)) }

    /* ---------- renkaat ---------- */
    /* Pitissä vaihdetut renkaat: Bridgen kirjaus + päätelmä seuraavasta pitistä (kuluma parani = vaihdettiin, vaikka vaihtoa ei kirjattu). */
    function changedAt(num, e) {
      const S = St(), ch = new Set(e?.changed || []), L = Object.values(S.pits?.[num] || {}).filter(x => x && x.lap > e.lap && x.wear).sort((a, b) => a.lap - b.lap)[0];
      if (L && e.wear) CORN.forEach(c => { if (L.wear[c] != null && e.wear[c] != null && L.wear[c] > e.wear[c] + 1) ch.add(c) }); return [...ch];
    }
    function stintWear(num) {
      const S = St(), E = Object.values(S.pits?.[num] || {}).filter(e => e && e.stintLaps > 0).sort((a, b) => a.lap - b.lap), out = [];
      let prev = { LF: 100, RF: 100, LR: 100, RR: 100 };
      for (const e of E) {
        if (!e.wear) { prev = { LF: 100, RF: 100, LR: 100, RR: 100 }; continue }
        const rate = {};
        for (const c of CORN) {
          const w = e.wear[c]; if (w == null) continue; if (w > prev[c] + 1) prev[c] = 100;   // kuluma parani: rengas vaihdettiin edellisessä pitissä
          let r = (prev[c] - w) / e.stintLaps; if (r < 0 && e.age?.[c]) r = (100 - w) / e.age[c]; rate[c] = Math.max(0, r);
        }
        const by = lapsByDriver(num, e.stintStart, e.lap), drv = Object.entries(by).sort((a, b) => b[1] - a[1])[0]?.[0] || '–';
        out.push({ ...e, rate, by, drv });
        prev = { ...e.wear }; (e.changed || []).forEach(c => prev[c] = 100);
      }
      return out;
    }
    function fitWear(num) {
      const st = stintWear(num), model = {};
      for (const c of CORN) {
        const pts = []; st.forEach(s => Object.entries(s.by).forEach(([d, l]) => { if (s.rate[c] != null) pts.push({ d, l, T: s.track ?? 25, r: s.rate[c] }) }));
        if (!pts.length) { model[c] = null; continue }
        const W = pts.reduce((a, p) => a + p.l, 0), mean = pts.reduce((a, p) => a + p.l * p.r, 0) / W, Tm = pts.reduce((a, p) => a + p.l * p.T, 0) / W;
        const drv = {}; pts.forEach(p => { const o = drv[p.d] || (drv[p.d] = { W: 0, r: 0, T: 0 }); o.W += p.l; o.r += p.l * p.r; o.T += p.l * p.T });
        Object.values(drv).forEach(o => { o.r /= o.W; o.T /= o.W });
        let num_ = 0, den = 0; pts.forEach(p => { const o = drv[p.d]; num_ += p.l * (p.T - o.T) * (p.r - o.r); den += p.l * (p.T - o.T) ** 2 });
        const Ts = pts.map(p => p.T), spread = Math.max(...Ts) - Math.min(...Ts);
        const b = (pts.length >= 4 && spread >= 3 && den > 0) ? num_ / den : null;
        // kuskikohtainen kuluma kutistetaan yhteisen keskiarvon suuntaan, kun kuskilla on vähän kierroksia (20 krs paino)
        const a = {}; Object.entries(drv).forEach(([d, o]) => { const own = o.r - (b || 0) * (o.T - Tm); a[d] = window.SorsaModels ? SorsaModels.shrink(own, o.W, mean, 20) : own });
        model[c] = { mean, Tm, b, a, a0: mean, n: pts.length };
      }
      return { model, st };
    }
    const rateAt = (m, d, T) => m ? ((m.a[d] ?? m.a0) + (m.b || 0) * (T - m.Tm)) : null;
    /* Rengasraja (% jäljellä): auton Planner-profiilin raja, jotta Pitwallin ja Plannerin optimit laskevat samalla rajalla; oletus 35 %. */
    const tyreLimit = num => { const v = +String(St().config?.planner?.[num]?.v?.wl ?? '').replace(',', '.'); return v > 0 && v < 90 ? v : 35 };
    function fcTemp(tod) {
      const S = St(), F = (S.config?.forecast || []).map(([t, v]) => { const [h, m] = String(t).split(':').map(Number); return [(h * 3600 + (m || 0) * 60), +v] }).filter(x => !isNaN(x[1]));
      if (!F.length) return S.session?.track ?? null;
      if (F.length === 1) return F[0][1];
      for (let i = 1; i < F.length; i++) while (F[i][0] < F[i - 1][0]) F[i][0] += 86400;   // ennuste yli keskiyön
      let x = tod % 86400; if (x < F[0][0]) x += 86400;
      for (let i = 0; i < F.length - 1; i++) { if (x >= F[i][0] && x <= F[i + 1][0]) { const t = (x - F[i][0]) / (F[i + 1][0] - F[i][0]); return F[i][1] + (F[i + 1][1] - F[i][1]) * t } }
      return x < F[0][0] ? F[0][1] : F[F.length - 1][1];
    }

    /* ---------- auto, pitit ja aika ---------- */
    function colorMap() { const S = St(), m = {}; let i = 0; const add = n => { if (n && !(n in m)) m[n] = PAL[i++ % PAL.length] };
      Object.entries(S.config?.cars || {}).forEach(([num, c]) => { (c.drivers || []).forEach(add); (S.config?.plan?.cars?.[num]?.spotters || []).forEach(add) }); return m }
    /* Automallin profiili (config/models/{avain}): RT24h:ssa noin 10 mallia, joilla oma tankki, kulutus ja tankkausnopeus.
       Malli tulee Asetuksista tai iRacingista (kentän auto). Auton omat arvot voittavat mallin arvot. */
    const modelKey = name => String(name || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 60);
    const modelOf = num => { const S = St(); return S.config?.cars?.[num]?.model || (S.field?.rows || []).find(r => String(r.num) === String(num))?.car || '' };
    const modelProf = num => { const k = modelKey(modelOf(num)); return (k && St().config?.models?.[k]) || {} };
    const carCfg = num => { const m = modelProf(num), c = St().config?.cars?.[num] || {}, o = {}; for (const k of ['lap', 'fpl', 'tank', 'rate', 'tt', 'loss', 'to', 'sim']) { const v = c[k] ?? m[k]; if (v != null) o[k] = v } return { ...c, ...o } };
    /* Kisan muiden autojen asetettujen arvojen mediaani: väliaikainen arvio autolle, jonka arvot puuttuvat */
    function otherCars(num) { const L = Object.entries(St().config?.cars || {}).filter(([n]) => n !== String(num)).map(([, c]) => c || {}), m = k => { const v = L.map(c => +c[k]).filter(x => x > 0); return v.length ? Sorsa.med(v) : null }; return { tank: m('tank'), fpl: m('fpl'), lap: m('lap') } }
    function carP(num) { // auton arvot: mitattu > Bridgen arvio iRacingista > asetus (Planner) > kisan muiden autojen asetukset > yleinen oletus
      const S = St(), c = S.cars[num] || {}, cfg = carCfg(num), o = otherCars(num), tank = c.tank || cfg.tank || o.tank || 100;
      const fpl = Sorsa.fuelPerLap(S, num, cfg.fpl || o.fpl || 3), lt = c.avg3 || c.avg5 || cfg.lap || c.estLap || (c.best ? c.best * 1.02 : null) || o.lap || 120;
      const miss = [!(cfg.lap || c.avg3 || c.avg5 || c.estLap || c.best) && 'kierrosaika', !(cfg.fpl || c.fpl || c.fplEst) && 'kulutus', !(cfg.tank || c.tank) && 'tankki'].filter(Boolean);
      return { tank, fpl, lt, sl: Math.max(1, Math.floor(tank / fpl + 1e-9)), est: !(c.fpl && (c.avg3 || c.avg5)), miss };
    }
    /* Turva-autopitti: montako pittiä maaliin, jos pitataan nyt (täysi tankki) tai jatketaan nykyisellä bensalla. */
    function scStops(num) { const c = St().cars[num] || {}, cp = carP(num), T = timing(num), L = Math.max(0, (T.remain || 0) / cp.lt), sl = Math.max(1, cp.sl), fl = c.fuel != null ? c.fuel / cp.fpl : sl;
      return { now: 1 + Math.ceil(Math.max(0, L - sl) / sl - 1e-9), later: Math.ceil(Math.max(0, L - fl) / sl - 1e-9) } }
    /* Kisan pituus: iRacingin session pituus kisan aikana, muuten Asetusten arvo, muuten 24 h. */
    function raceLen() { const S = St(), ss = S.session || {}; if (isRace() && ss.len > 0 && ss.len < 7 * 86400) return ss.len; return S.config?.raceLen > 0 ? S.config.raceLen : 24 * 3600 }
    /* Tankkausnopeus autokohtaisesti: mitattu omista piteistä ilman renkaanvaihtoa > auton arvo > yleinen asetus. */
    function carRate(num) { const S = St(), v = Object.values(S.pits?.[num] || {}).map(p => [p, p && Sorsa.stopOf(S, num, p.lap)]).filter(([p, sp]) => p && sp && !changedAt(num, p).length && p.fuelAdded > 2 && sp.stall > 3).map(([p, sp]) => p.fuelAdded / Math.max(1, sp.stall - (+S.config?.pitcal?.c || 2)));
      return v.length ? Sorsa.med(v) : (+carCfg(num).rate || +S.config?.pitcal?.rate || 2) }
    /* Pitin kesto: pit lane loss (mitattu omista piteistä, auton arvo tai yleinen) + tankkaus + renkaat. */
    const nTyres = t => t === true ? 4 : typeof t === 'number' && t > 0 ? [1, 2, 4, 8].filter(b => t & b).length : 0;   // true = kaikki, luku = rengasmaski (1=LF 2=RF 4=LR 8=RR)
    function pitTime(num, litres, tyres) { const S = St(), pc = S.config?.pitcal || {}, cc = carCfg(num), own = Object.values(S.stops?.[num] || {}).map(s => s && s.loss).filter(v => v > 0), nt = nTyres(tyres);
      const loss = own.length ? Sorsa.med(own) : (+cc.loss || +pc.loss || 40), ft = Math.max(0, litres || 0) / carRate(num);
      if (cc.loss != null || cc.to != null) {   // auton arvot Plannerista: sama pittimalli kuin Plannerissa (lane loss + palvelu, vähintään 2 s)
        const tt = nt ? (+cc.to || 0) + nt * (+cc.tt || +pc.tt || 5.5) : 0, sim = cc.sim != null ? !!cc.sim : !!pc.sim;
        return loss + Math.max(2, sim ? Math.max(ft, tt) : ft + tt) }
      const tt = nt * (+cc.tt || +pc.tt || 5.5);
      return loss + (+pc.c || 2) + (pc.sim ? Math.max(ft, tt) : ft + tt) }
    /* Ennen kisaa (harjoitus, aika-ajo, gridi tai ei vielä sessiota) suunnitelma alkaa kisan alusta asetusten mukaan. */
    function preRace() { const S = St(), ss = S.session || {}; if (!ss.type || !isRace()) return true;
      const laps = Math.max(0, ...Object.keys(S.config?.cars || {}).map(n => S.cars?.[n]?.laps || 0));
      if (laps > 0) return false;   // oma auto ajanut kisassa: kisa on käynnissä
      if (ss.state != null) return ss.state < 4;   // Bridge 3.10: iRacingin SessionState (4 = kisa käynnissä)
      return laps === 0 && ss.len > 0 && ss.remain != null && ss.remain < 1200 && ss.remain < ss.len - 600 }   // vanhempi Bridge: gridin lähtölaskenta
    /* Oikea kellonaika (irl): erotus simun kellosta selaimen paikalliseen kelloon. Kisan aikana Bridgen datasta (sama hetki molemmilla kelloilla),
       ennen kisaa Asetusten "Kisan alku (oikea aika)" -kentästä, tai jos kisan alkua ei ole asetettu, harjoituksen kellosta (suunnitelma alkaa nyt). */
    function realOff() { const S = St(), ss = S.session || {}, now = Date.now() / 1000, d = new Date(), loc = d.getHours() * 3600 + d.getMinutes() * 60 + d.getSeconds(), st = startTod();
      const nowTod = ss.tod != null && ss.ts ? ss.tod + (now - ss.ts) : null, pre = preRace();
      if (!pre && nowTod != null) return loc - nowTod;
      const m = String(S.config?.startReal || '').match(/^(\d{1,2})[:.](\d{2})$/); if (m && pre) return (+m[1]) * 3600 + (+m[2]) * 60 - (st ?? nowTod ?? 14 * 3600);   // sama alku kuin timing()
      if (pre && st == null && nowTod != null) return loc - nowTod;
      return null }
    const irl = t => { const o = t == null ? null : realOff(); return o == null ? '' : klo(t + o).replace('klo ', '') };
    const tm = t => { const r = irl(t); return klo(t) + (r ? `<small class="irl" style="display:block;font-size:11px;color:var(--mute);font-weight:400">irl ${r}</small>` : '') };
    function startTod() { const m = String(St().config?.start || '').match(/^(\d{1,2})[:.](\d{2})$/); return m ? (+m[1]) * 3600 + (+m[2]) * 60 : null }
    function timing(num) { const ss = St().session || {}, now = Date.now() / 1000, total = raceLen(), cp = carP(num), nowTod = ss.tod != null ? ss.tod + (now - (ss.ts || now)) : null;
      if (preRace()) { const st = startTod() ?? nowTod ?? 14 * 3600; return { remain: total, elapsed0: 0, tod0: st, start: st, lt: cp.lt, sl: cp.sl, pre: true } }
      const remain = ss.remain != null ? ss.remain - (now - (ss.ts || now)) : total, elapsed0 = Math.max(0, total - remain), tod0 = nowTod ?? (startTod() ?? 14 * 3600) + elapsed0;
      return { remain, elapsed0, tod0, start: tod0 - elapsed0, lt: cp.lt, sl: cp.sl, pre: false } }
    /* Kuskirajan %-yksikkö: luokan voittajan kierrokset. Kisan aikana luokan kärjen ennuste, ennen kisaa kisan pituus miinus pitit. */
    function raceLapsEst(num) { const cp = carP(num), T = timing(num);
      if (!T.pre) { const L = Sorsa.leaderLaps(St(), num, Math.max(0, T.remain)); if (L) return L }
      const L = raceLen() / cp.lt, stops = Math.max(0, Math.ceil(L / cp.sl) - 1); return Math.max(1, (raceLen() - stops * pitTime(num, cp.tank * 0.9, false)) / cp.lt) }
    const pitsDone = num => Object.values(St().pits?.[num] || {}).filter(e => e && e.stintLaps > 0).length;
    const mandPits = num => +(Sorsa.classInfo(R(), ruleCls(num)).mp) || 0;   // luokan pakolliset pitit (Asetukset)
    function spotAuto(num, todStart) { const q = St().config?.plan?.cars?.[num] || {}, sp = q.spotters || [], T = timing(num); return sp.length ? sp[Math.floor(Math.max(0, todStart - T.start) / ((q.shift || 3) * 3600)) % sp.length] : '' }

    /* Käsin valitut kuskit ja spotterit on sidottu suunniteltuun alkuaikaan (el = sekuntia kisan alusta), ei stintin numeroon:
       ylimääräinen pysähdys ei siirrä valintoja väärille stinteille. Vanhat numeroon sidotut valinnat (ilman el) toimivat numerolla. */
    function anchorer(ov) {
      const A = Object.entries(ov || {}).filter(([, o]) => o && o.el != null && (o.d || o.s)).map(([k, o]) => ({ k, ...o })), used = new Set();
      const fn = (el, dur, f) => { let best = null; for (const a of A) { if (!a[f] || used.has(a.k + f)) continue; const dd = Math.abs(a.el - el); if (dd <= Math.max(900, dur / 2) && (!best || dd < best.dd)) best = { a, dd } } if (best) { used.add(best.a.k + f); return best.a } return null };
      fn.left = f => A.filter(a => a[f] && !used.has(a.k + f));   // valinnat, jotka eivät osuneet mihinkään stinttiin
      return fn;
    }
    /* Pitit kentän pysähdyksistä autolle, jolla ei ole omaa Bridgeä (esim. tiimin toinen auto): kierros ja kellonaika, ei renkaita eikä bensaa. */
    function fieldStints(num) { const st = Object.values(St().stops?.[num] || {}).filter(x => x && x.lap > 0).sort((a, b) => a.lap - b.lap), out = []; let prev = 0;
      for (const x of st) { if (x.lap - prev < 2) continue; out.push({ lap: x.lap, stintStart: prev, stintLaps: x.lap - prev, tod: x.tod ?? null, field: true }); prev = x.lap }
      return out }
    /* Auton tila: oman Bridgen data, tai kenttädatasta (kierrokset, nykyisen stintin pituus), jos autolla ei ole omaa Bridgeä. */
    function carNowOf(num) { const S = St(); if (S.cars?.[num]) return S.cars[num]; const r = (S.field?.rows || []).find(x => String(x.num) === String(num)); return r ? { laps: r.laps, stint: r.stint, field: true } : {} }
    /* Viimeisin ajettu stintti, joka poikkesi taktiikasta yli 2 kierrosta (esim. turva-auto tai vaurio). Laske loppu uudelleen kirjaa ajetut stintit taktiikkaan, jolloin poikkeama poistuu. */
    function planDev(num) { const q = St().config?.plan?.cars?.[num] || {}, P = pastStints(num); if (!q.stints?.length) return null;
      for (let i = P.length - 1; i >= 0; i--) { const pl = +q.stints[i]; if (pl > 0 && Math.abs(P[i].laps - pl) > 2) return { n: P[i].n, laps: P[i].laps, pl } }
      return null }
    function pastStints(num) {
      if (preRace()) return [];
      const S = St(), T = timing(num), ov = S.config?.plan?.cars?.[num]?.over || {}, pick = anchorer(ov);
      let E = Object.values(S.pits?.[num] || {}).filter(e => e && e.stintLaps > 0).sort((a, b) => a.lap - b.lap);
      if (!E.length) E = fieldStints(num);   // autolla ei omaa Bridgeä: pitit kentän pysähdyksistä (johtava Bridge kirjaa kaikki autot)
      let prevEnd = T.start;
      return E.map((e, i) => { const by = lapsByDriver(num, e.stintStart, e.lap), d = Object.entries(by).sort((a, b) => b[1] - a[1])[0]?.[0] || '–', n = i + 1;
        const st = prevEnd, en = e.tod != null ? e.tod : null; prevEnd = en;
        const el = st != null ? st - T.start : null, a = el != null ? pick(el, (en != null ? en - st : 3600), 's') : null, o = ov[n] && ov[n].el == null ? ov[n] : {};
        return { n, d, laps: e.stintLaps, from: e.stintStart, to: e.lap, tod: st, end: en, spot: a?.s || o.s || spotAuto(num, st ?? T.start), tyre: changedAt(num, e).length > 0, past: true, man: !!(a?.s || o.s) } });
    }
    /* Stint plan kellosta: stintit lisätään, kunnes kisan aika loppuu (pitit mukaan lukien). Taktiikka (Plannerista) antaa stinttien pituudet ja renkaat;
       pituutta noudatetaan, jos bensa riittää enintään 15 % säästäen. Pieni vaje (enintään 2 krs) lopussa näytetään säästötavoitteena, ei pittinä.
       Kuskikierto: Asetusten kuskilista, stinttejä per vuoro, ajorajat; käsin valitut kuskit voittavat. */
    function buildPlan(num) {
      const S = St(), cfg = S.config.cars[num], T = timing(num), pre = T.pre, c = pre ? {} : carNowOf(num), P = S.config?.plan || {}, q = P.cars?.[num] || {}, ov = q.over || {};
      const r = rotation(num), order = roster(num), per = q.per || 2, { lt, sl } = T, cp = carP(num), fpl = cp.fpl, tl = tyreLimit(num), pick = anchorer(ov);
      const past = pastStints(num), lastEnd = past.length ? past[past.length - 1].end : T.start, raceEnd = T.tod0 + Math.max(0, T.remain);
      let lap = c.laps || 0;
      const tot = { ...r.tot }; let cur = r.cur === '–' ? (order[0] || '–') : r.cur, cons = r.cons, block = pre ? 0 : Math.max(1, Math.ceil(cons / sl));
      const fixed = Sorsa.mandatoryStop(R(), ruleCls(num)), { model } = pre ? { model: {} } : fitWear(num);
      const last = pre ? null : stintWear(num).slice(-1)[0]; const rem = {}; CORN.forEach(k => { const b = last && !(last.changed || []).includes(k) ? last.wear?.[k] ?? 100 : 100; rem[k] = b - ((model[k]?.a0) || 0) * Math.max(0, (c.laps || 0) - (last?.lap || 0)) });
      const rows = []; let n = past.length + 1, first = true, t = T.tod0;
      const canDo = (d, l) => (!isFinite(r.lc) || ((d === cur ? cons : 0) + l <= r.lc)) && (!isFinite(r.lt) || ((tot[d] || 0) + l <= r.lt));
      while (rows.length < 80) {
        const live = first && !pre && (c.fuel != null || !!c.field), fuelNow = !live ? cp.tank : c.fuel != null ? c.fuel : Math.max(0, cp.tank - (c.stint || 0) * fpl), fuelLaps = Math.max(0, Math.floor(fuelNow / fpl + 1e-9)), saveLaps = Math.max(1, Math.floor(fuelNow / (fpl * 0.85) + 1e-9));
        const toEnd = Math.max(1, Math.ceil((raceEnd - t) / lt - 1e-9));   // kierroksia maaliin: maaliviiva ylitetään ajan loputtua
        const pl = +(q.stints?.[n - 1]) || 0, plRem = pl && live ? Math.max(1, pl - (c.stint || 0)) : pl;   // taktiikan stintin pituus (nykyisestä stintistä jäljellä oleva osa)
        const tacLast = !pl && q.stints?.length && n - 1 >= q.stints.length;   // taktiikan viimeinen stintti (loput): maaliin, jos bensa riittää säästäen
        const want = Math.max(1, plRem ? Math.min(plRem, saveLaps) : tacLast ? saveLaps : (live ? Math.max(1, fuelLaps) : sl));
        let laps, isLast = false;
        if (want >= toEnd || (toEnd - want <= 2 && toEnd <= saveLaps)) { laps = toEnd; isLast = true } else laps = want;
        const save = laps > fuelLaps && fuelLaps > 0 ? fuelNow / laps : null;   // tavoitekulutus, kun stintti vaatii säästöä
        const st = first && !pre ? (lastEnd ?? t - (c.stint || 0) * lt) : t, en = t + laps * lt, el = Math.round(st - T.start), dur = en - st;
        const aD = pick(el, dur, 'd'), aS = pick(el, dur, 's'), lg = ov[n] && ov[n].el == null ? ov[n] : {}, manD = aD?.d || lg.d || null, manS = aS?.s || lg.s || null;
        let d = cur;
        const shortEnd = isLast && laps <= Math.max(3, Math.round(sl * 0.15));   // lyhyt loppustintti (splash): sama kuski jatkaa
        if (!first && !shortEnd && (block >= per || !canDo(cur, laps))) { let i = order.indexOf(cur), tries = 0; do { i = (i + 1) % Math.max(1, order.length); d = order[i]; tries++ } while (order.length && !canDo(d, laps) && tries <= order.length); if (d !== cur) { cons = 0; block = 0 } }
        const pd = q.drivers?.[n - 1];   // vanha Planner-siirto (kuskit stinteittäin)
        if (!first && !manD && pd && pd !== d) { if (pd !== cur) { cons = 0; block = 0 } d = pd }
        if ((!first || pre) && manD && manD !== d) { if (manD !== cur) { cons = 0; block = 0 } d = manD }
        const warn = !canDo(d, laps) ? (isFinite(r.lc) && (d === cur ? cons : 0) + laps > r.lc ? 'peräkkäinen raja' : 'kokonaisraja') : '';
        const Tc = fcTemp(t + laps * lt / 2) ?? 25;
        CORN.forEach(k => rem[k] -= (model[k] ? (model[k].a[d] ?? model[k].a0) + (model[k].b || 0) * (Tc - model[k].Tm) : 0) * laps);
        const minRem = Math.min(...CORN.map(k => rem[k]));
        const autoTyre = !isLast && (fixed || minRem - (Object.values(model).some(Boolean) ? Math.max(...CORN.map(k => model[k]?.a0 || 0)) * sl : 0) < tl);
        const planTyre = !isLast && q.tyres?.[n - 1] != null ? !!q.tyres[n - 1] : null, defTyre = planTyre ?? autoTyre, ot = ov[n]?.t;
        const tyre = ot != null ? ot : defTyre, pm = +(q.tmask?.[n - 1]) || 0, tmask = !tyre ? 0 : ot == null && planTyre && pm > 0 ? pm : 15;   // taktiikan rengasvalinta (mitkä renkaat)
        rows.push({ n, d, laps, save, tmask, done: first && !pre ? (c.stint || 0) : 0, from: lap, to: lap + laps, tod: st, end: en, el, kd: aD?.k || null, ks: aS?.k || null, spot: manS || spotAuto(num, st), spotMan: !!manS, drvMan: (!first || pre) && !!manD, tyre, autoTyre: defTyre, tyreMan: ot != null, warn, cur: first && !pre, isLast });
        tot[d] = (tot[d] || 0) + laps; cons = (d === cur ? cons : 0) + laps; cur = d; block++;
        if (tyre) CORN.forEach(k => rem[k] = 100);
        lap += laps; if (isLast) break;
        const left = Math.max(0, fuelNow - laps * fpl), need = Math.min(cp.tank, Math.min(sl, Math.max(1, toEnd - laps)) * fpl);
        const litT = !live && pl && laps === pl && q.lit?.[n - 1] != null ? Math.max(0, Math.min(cp.tank, +q.lit[n - 1])) : null;   // taktiikan tankkaus (sama kuin Plannerissa), kun stintti on taktiikan mukainen
        t = en + pitTime(num, fixed ? cp.tank - left : litT ?? Math.max(0, need - left), tmask); n++; first = false;   // tankkaus: täysi pitti = tankki täyteen, muuten seuraavan stintin tarve
      }
      const orphan = pick.left('d').filter(a => a.el > (pre ? -60 : T.elapsed0));   // tulevat käsin valitut kuskit, joiden kellonaikaan ei enää osu stinttiä
      return { rows: [...past, ...rows], tot, r, order, sl, lt, orphan };
    }
    /* Seuraava kuski suunnitelmasta (Sorsa Driver): nykyistä stinttiä seuraava stintti. */
    function nextDriver(num) { try { const rows = buildPlan(num).rows, i = rows.findIndex(x => x.cur), nx = i >= 0 ? rows[i + 1] : rows.find(x => !x.past); return nx ? { d: nx.d, tod: nx.tod, n: nx.n } : null } catch (e) { return null } }

    /* Kuskien vuorolista: ajettu aika, seuraava vuoro ja lepo ennen sitä. */
    function rota(num, plan, chip) {
      const S = St(), T = timing(num), now = T.pre ? T.start - 1 : T.tod0, rows = plan.rows.filter(x => x.tod != null && x.end != null), D = [...new Set([...roster(num), ...rows.map(x => x.d)])].filter(d => d && d !== '–');
      if (!D.length || !rows.length) return '';
      const dur = s => { s = Math.max(0, s); return Math.floor(s / 3600) + ' h ' + String(Math.round(s / 60) % 60).padStart(2, '0') + ' min' };
      const r0 = T.pre ? null : rotation(num);
      const tr = D.map(d => { const mine = rows.filter(x => x.d === d); let driven = 0; if (r0) driven = (r0.tot[d] || 0) * T.lt; else mine.forEach(x => { driven += Math.max(0, Math.min(x.end, now) - x.tod) });
        const curr = mine.find(x => x.tod <= now && x.end > now), next = mine.find(x => x.tod > now && x !== curr), prev = next ? mine.filter(x => x.end <= next.tod).slice(-1)[0] : null;
        const restFrom = prev ? Math.max(prev.end, now) : now, rest = next ? next.tod - restFrom : null;
        return `<tr><td class="l">${chip(d)}</td><td>${dur(driven)}</td><td>${curr ? '<b>ajaa nyt</b>' : next ? tm(next.tod) : '–'}</td><td>${rest != null && !curr ? dur(rest) : '–'}</td></tr>` }).join('');
      return `<div class="scroll"><table class="t" style="margin-top:6px;font-size:13px"><thead><tr><th class="l">Kuski</th><th>Ajettu</th><th>Seuraava vuoro</th><th>Lepoa ennen</th></tr></thead><tbody>${tr}</tbody></table></div>`;
    }
    /* Optimi maaliin (dynaaminen ohjelmointi) nykytilasta: pittien ajoitus ja renkaat. Rengasraja ja pakolliset pitit samat kuin Plannerissa. */
    const OPTC = {};
    function optLine(num) {
      const S = St(); if (!window.SorsaModels?.dpStints || !isRace() || preRace()) return ''; const c = S.cars[num] || {}, cp = carP(num), T = timing(num); if (c.fuel == null || !(cp.fpl > 0) || !(cp.tank > 0)) return '';
      const N = Math.ceil(Math.max(0, T.remain) / cp.lt); if (N < 1) return '';
      const tl = tyreLimit(num), mp = Math.max(0, mandPits(num) - pitsDone(num));
      const key = `${c.laps}|${Math.round(c.fuel * 2)}|${N}|${cp.tank}|${Math.round(cp.fpl * 100)}|${tl}|${mp}`; if (OPTC[num]?.key === key) return OPTC[num].html;
      const { model } = fitWear(num), rate = Math.max(0, ...CORN.map(k => model[k]?.a0 || 0)), last = stintWear(num).slice(-1)[0];
      const remNow = Math.min(...CORN.map(k => { const b = last && !(last.changed || []).includes(k) ? last.wear?.[k] ?? 100 : 100; return b - ((model[k]?.a0) || 0) * Math.max(0, (c.laps || 0) - (last?.lap || 0)) }));
      const memo = new Map(), pc = (lit, t) => { const k = lit.toFixed(2) + (t ? 't' : ''); let v = memo.get(k); if (v == null) { v = pitTime(num, lit, t); memo.set(k, v) } return v };
      const d = optCalc(num, { N, cp, c, tl, mp, model, rate, remNow, pc }); OPTD[num] = d;
      const html = !d ? '' : !d.Ls.length ? `<div class="mute" style="font-size:13px">Optimi maaliin: ei pittejä</div>` :
        `<div class="mute" style="font-size:13px">Optimi maaliin: pitti krs <b>${(c.laps || 0) + d.first}</b> (${d.first} krs päästä), ${d.Ls.length} ${d.Ls.length === 1 ? 'pitti' : 'pittiä'}, stintit ${[...d.Ls, d.last].join(' + ')}${d.ms.some(Boolean) ? ` · renkaat pitissä ${d.ms.map((m, i) => m ? i + 1 : null).filter(Boolean).join(', ')}` : ''}</div>`;
      OPTC[num] = { key, html }; return html;
    }
    function optCalc(num, { N, cp, c, tl, mp, rate, remNow, pc }) {
      return SorsaModels.dpStints({ N, fpl: cp.fpl, tank: cp.tank, res: 0, mp, fs: Sorsa.mandatoryStop(R(), ruleCls(num)), fuel0: c.fuel, age0: rate > 0 ? Math.max(0, Math.round((100 - remNow) / rate)) : 0,
        pitCost: pc, tyreOk: (a, L) => !(rate > 0) || 100 - rate * (a + L) >= tl });
    }
    /* Laske loppu uudelleen: optimi nykytilasta taktiikaksi (stintit kisan alusta: ajetut, nykyinen kokonaisuutena, loput optimista). */
    const OPTD = {};
    function reoptPlan(num) {
      optLine(num); const d = OPTD[num]; if (!d) return null;
      const S = St(), c = S.cars[num] || {}, past = pastStints(num), stints = past.map(x => Math.round(x.laps)), tyres = past.map(x => !!x.tyre);
      if (!d.Ls.length) return { stints, tyres };
      stints.push((c.stint || 0) + d.Ls[0]); d.Ls.slice(1).forEach(l => stints.push(l));
      d.ms.forEach(m => tyres.push(!!m));
      return { stints, tyres };
    }

    /* ---------- taulukko ----------
       o.editable: kuski-, spotteri- ja rengasvalinnat (Pitwall); muuten pelkkä näkymä (Plannerin esikatselu).
       o.unplan: taktiikan poisto -nappi. Puhelimessa sama suunnitelma kortteina (CSS valitsee). */
    function html(nums, o = {}) {
      const S = St(), CM = colorMap(), plans = {}; nums.forEach(n => plans[n] = buildPlan(n));
      const chip = (name, extra = '') => name && name !== '–' ? `<span class="pchip ${extra}" style="background:${CM[name] || '#ccc'}">${esc(name)}</span>` : '';
      const head = nums.map(num => { const cfg = S.config.cars[num], q = S.config?.plan?.cars?.[num] || {}, { tot, r, sl, lt } = plans[num], dur = sl * lt, cp = carP(num), T0 = timing(num), unk = unknownDrivers(num);
        const pits = plans[num].rows.filter(x => !x.isLast).length, mp = mandPits(num);
        return `<div><h3>#${esc(num)} ${esc(cfg.crew)} <span class="cls">${esc(effCls(num))}</span></h3>
        ${cp.miss.length ? `<div class="bad" style="font-size:13px">Auton arvot puuttuvat (${cp.miss.join(', ')}): syötä ne Taktiikka-paneelissa ja ota käyttöön. Nyt käytössä arvio kisan muista autoista tai oletus.</div>` : ''}
        ${unk.length ? `<div class="bad" style="font-size:13px">Kuski ${unk.map(esc).join(', ')} ei ole Asetusten kuskilistassa: korjaa nimi Asetuksiin, jotta kierto ja ajorajat laskevat oikein.</div>` : ''}
        ${similarNames(num).map(([a, b]) => `<div class="bad" style="font-size:13px">Kuskilistassa lähes samat nimet: ${esc(a)} ja ${esc(b)}. Kirjoitusvirhe?</div>`).join('')}
        ${mp && pits < mp ? `<div class="bad" style="font-size:13px">Suunnitelmassa ${pits} pittiä, sääntöjen mukaan vähintään ${mp}.</div>` : ''}
        ${plans[num].orphan.map(a => `<div class="bad" style="font-size:13px">Käsin valittu kuski ${esc(a.d)} (alku ${klo(T0.start + a.el)}${irl(T0.start + a.el) ? `, irl ${irl(T0.start + a.el)}` : ''}) ei osu enää mihinkään stinttiin, koska suunnitelma siirtyi. Valitse kuski uudelleen oikeaan stinttiin${o.editable ? ` tai <button class="ghost" data-orphan="${esc(num)}" data-k="${esc(a.k)}" style="min-height:26px;padding:1px 8px;font-size:12px">poista valinta</button>` : ''}.</div>`).join('')}
        ${(dv => dv ? `<div class="warn" style="font-size:13px;margin-top:2px">Pitti ${dv.n}: stintti ${dv.laps} krs, suunnitelmassa ${dv.pl} krs (${dv.laps > dv.pl ? '+' : ''}${dv.laps - dv.pl}). Loppukisa ei ole enää optimaalinen${o.editable ? ': Laske loppu uudelleen laskee sen nykytilasta' : ''}.</div>` : '')(T0.pre ? null : planDev(num))}
        ${o.editable && !T0.pre && window.SorsaModels?.dpStints ? `<div style="margin:2px 0"><button class="ghost" data-reopt="${esc(num)}" style="min-height:30px;padding:2px 10px;font-size:13px" title="Korvaa loppukisan stintit optimilla nykytilasta (esim. turva-auton tai ylimääräisen pysähdyksen jälkeen)">Laske loppu uudelleen</button></div>` : ''}
        <div class="mute" style="font-size:13px">Täysi tankki ${Math.round(dur / 60)} min (${sl} krs)${q.quali ? ` · Quali ${chip(q.quali)}` : ''}${T0.pre ? ` · ennen kisaa: alku ${klo(T0.start)}${irl(T0.start) ? ` (irl ${irl(T0.start)})` : ''}${startTod() == null ? ' (aseta kisan alku Asetuksista)' : ''}` : ''}</div>${optLine(num)}
        <div class="mute" style="font-size:13px;margin-top:2px">${q.stints?.length ? `Taktiikka: ${esc((q.src || 'Sorsa Planner').replace(/^Sorsa Planner: /, ''))}, stintit ${q.stints.join(' + ')} krs + loput${o.unplan ? ` <button class="ghost" data-unplan="${esc(num)}" style="min-height:28px;padding:2px 8px;font-size:12px">Poista taktiikka</button>` : ''}` : 'Taktiikka: täydet tankit (valitse taktiikka Taktiikka-paneelissa)'}</div>
        <div style="margin-top:4px">${roster(num).map(d => `<span style="white-space:nowrap;display:inline-block">${chip(d, isFinite(r.lt) && (tot[d] || 0) > r.lt ? 'bad' : '')}<span class="mute" style="font-size:12px;margin-right:8px">${tot[d] || 0}${isFinite(r.lt) ? '/' + r.lt : ''} krs</span></span>`).join('')}</div>
        ${(q.spotters || []).length ? `<div style="margin-top:2px"><span class="mute" style="font-size:12px">Spot: </span>${q.spotters.map(x => chip(x)).join('')}</div>` : ''}
        ${rota(num, plans[num], chip)}</div>` }).join('');
      const maxN = Math.max(0, ...nums.map(n => plans[n].rows.length ? plans[n].rows[plans[n].rows.length - 1].n : 0));
      const sel = (num, x, f, opts, val, man) => `<select class="pc ${val ? '' : 'none'}" data-f="${f}" data-num="${esc(num)}" data-n="${x.n}" data-el="${x.el ?? ''}" data-k="${esc((f === 'd' ? x.kd : x.ks) || '')}" style="${val ? `background:${CM[val] || '#ccc'}` : ''}" aria-label="${f === 'd' ? 'Kuski' : 'Spotteri'} stintti ${x.n}" title="${man ? 'Valittu käsin' : 'Automaattinen (kierto)'}"><option value="">${esc(val || '–')}${man ? '' : ' (auto)'}</option>${opts.map(op => `<option value="${esc(op)}" ${man && op === val ? 'selected' : ''}>${esc(op)}</option>`).join('')}</select>`;
      const stat = v => v ? `<span class="pv" style="background:${CM[v] || '#ccc'}">${esc(v)}</span>` : '';
      const cells = (num, x) => { const cfg = S.config.cars[num], q = S.config?.plan?.cars?.[num] || {}, ed = o.editable && !x.past;
        const dCell = x.past || x.cur || !ed ? stat(x.d) : sel(num, x, 'd', roster(num), x.d, x.drvMan);
        const sCell = !ed ? stat(x.spot) : sel(num, x, 's', [...new Set([...(q.spotters || []), ...roster(num)])], x.spot, x.spotMan);
        const lapsC = ed && !x.isLast && !x.cur ? `<input class="lapin" type="number" min="1" max="${carP(num).sl * 2}" inputmode="numeric" data-num="${esc(num)}" data-n="${x.n}" value="${Math.round(x.laps || 0)}" aria-label="Stintin ${x.n} kierrokset" title="Muuta stintin pituutta (kierrosta)">${x.save ? `<br><span class="warn" style="font-size:11px;white-space:nowrap">${Sorsa.dec(x.save, 2)} l/krs</span>` : ''}` : `${x.cur ? `${Math.round(x.laps || 0)}<small style="display:block;font-size:10px;color:var(--mute);white-space:nowrap" title="Ajossa oleva stintti: kierroksia jäljellä, ajettu">jäljellä · ajettu ${x.done}</small>` : Math.round(x.laps || 0)}${x.save ? `<br><span class="warn" style="font-size:11px;white-space:nowrap">${Sorsa.dec(x.save, 2)} l/krs</span>` : ''}`, lapsK = x.cur ? `${Math.round(x.laps || 0)} krs jäljellä (ajettu ${x.done})${x.save ? ` <span class="warn" style="font-size:11px">${Sorsa.dec(x.save, 2)} l/krs</span>` : ''}` : `${Math.round(x.laps || 0)} krs${x.save ? ` <span class="warn" style="font-size:11px;white-space:nowrap">${Sorsa.dec(x.save, 2)} l/krs</span>` : ''}`;
        const part = x.tyre && x.tmask && x.tmask !== 15 ? CORN.filter((k, i) => x.tmask & (1 << i)).join(' ') : '', rT = 'R' + (part ? `<small style="font-size:10px;margin-left:3px">${part}</small>` : '');
        const rC = x.isLast ? '<span class="mute" style="font-size:12px">maali</span>' : !ed ? (x.tyre ? `<span class="rb" style="display:inline-flex;align-items:center;justify-content:center;min-width:30px;min-height:26px" aria-pressed="true" title="Renkaanvaihto: ${part || 'kaikki'}">${rT}</span>` : '') : `<button class="rb" data-f="t" data-num="${esc(num)}" data-n="${x.n}" data-auto="${x.autoTyre}" aria-pressed="${x.tyre}" title="Renkaanvaihto pitissä: ${part || 'kaikki'}${x.tyreMan ? ' (käsin)' : ' (taktiikka tai kuluma)'}">${rT}</button>`;
        return { dCell, sCell, lapsC, lapsK, rC } };
      let body = '';
      for (let i = 1; i <= maxN; i++) {
        body += '<tr>' + nums.map((num, k) => { const x = plans[num].rows.find(r => r.n === i);
          if (!x) return `<td class="${k ? 'b' : ''}"></td><td></td><td></td><td></td><td></td><td></td><td></td>`;
          const cls = x.past ? 'past' : x.cur ? 'cur' : '', C = cells(num, x);
          return `<td class="${k ? 'b ' : ''}${cls} ${x.drvMan ? 'man' : ''} ${x.warn ? 'warn' : ''}" ${x.warn ? `title="Ylittää ${x.warn}n"` : ''}>${C.dCell}</td><td class="${cls} ${x.spotMan ? 'man' : ''}">${C.sCell}</td><td class="n ${cls}">${x.n}</td><td class="n ${cls}" ${x.save ? `title="Vaatii säästöä: enintään ${Sorsa.dec(x.save, 2)} l/krs"` : ''}>${C.lapsC}</td><td class="t ${cls}">${tm(x.tod)}</td><td class="t ${cls}">${tm(x.end)}</td><td class="${cls}">${C.rC}</td>` }).join('') + '</tr>';
      }
      const cards = nums.map(num => `<div class="pcar"><h4>#${esc(num)} ${esc(S.config.cars[num].crew)}</h4>${plans[num].rows.map(x => { const C = cells(num, x), cls = x.past ? 'past' : x.cur ? 'cur' : '';
        return `<div class="pcard ${cls} ${x.warn ? 'warn' : ''}"><div class="pc-h"><b>${x.n}</b><span>${klo(x.tod)}–${klo(x.end).replace('klo ', '')}${irl(x.tod) ? `<small class="irl" style="display:block;font-size:11px;color:var(--mute)">irl ${irl(x.tod)}–${irl(x.end)}</small>` : ''}</span><span>${C.lapsK}</span><span class="pc-r">${C.rC}</span></div><div class="pc-d ${x.drvMan ? 'man' : ''}">${C.dCell}</div><div class="pc-s ${x.spotMan ? 'man' : ''}"><span class="mute">Spot</span>${C.sCell}</div></div>` }).join('')}</div>`).join('');
      return `<div class="uhead">${head}</div><div data-plan class="pwide"><div class="scroll"><table class="uni"><thead><tr>${nums.map((num, k) => `<th colspan="7" class="${k ? 'b' : ''}">#${esc(num)} ${esc(S.config.cars[num].crew)}</th>`).join('')}</tr><tr>${nums.map((num, k) => `<th class="${k ? 'b' : ''}">Kuski</th><th>Spot</th><th>#</th><th>Krs</th><th>Start</th><th>End</th><th>R</th>`).join('')}</tr></thead><tbody>${body}</tbody></table></div></div>
      <div data-plan class="pcards">${cards}</div>
      <p class="mute" style="font-size:13px;margin:8px 0 0">${o.editable ? 'Himmeät rivit on ajettu, vihreäreunainen on nyt ajossa. Keltainen reuna = valittu käsin (pysyy samassa kellonajassa, vaikka pittejä tulisi lisää), "(auto)" = kierron mukaan. ' : ''}Punainen reuna = kuski ylittäisi ajorajan. Krs-sarakkeen l/krs = stintti vaatii bensansäästöä (tavoitekulutus). Arvioitu kisan loppu: ${(e => klo(e) + (irl(e) ? ` (irl ${irl(e)})` : ''))(nums.length ? plans[nums[0]].rows.slice(-1)[0]?.end : null)}. Ajat ovat simun kellonaikoja (radan kello)${realOff() != null ? ', irl = oikea kellonaika' : '. Oikea kellonaika (irl) näkyy, kun kisa on käynnissä tai Asetuksissa on kisan alku oikeana aikana'}.</p>`;
    }

    return { realOff, irl, modelKey, modelOf, modelProf, carCfg, reoptPlan, CORN, R, isRace, effCls, ruleCls, roster, swapsOf, lapsByDriver, rotation, unknownDrivers, similarNames, changedAt, stintWear, fitWear, rateAt, tyreLimit, fcTemp, colorMap, otherCars, carP, scStops, raceLen, carRate, pitTime, preRace, startTod, timing, raceLapsEst, pitsDone, mandPits, spotAuto, pastStints, buildPlan, nextDriver, rota, optLine, html, klo };
  }
  window.SorsaPlan = { make, CORN, klo };
})();
