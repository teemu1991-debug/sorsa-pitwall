/* Sorsa: yhteinen ydin kaikille näkymille.
   Firebase-yhteys, kisan luonti, säännöt pohjista, muotoilut ja kuskien päättely.
   Ei riippuvuuksia. Ladataan <script src="core/sorsa-core.js"> ennen näkymän omaa koodia. */
(function () {
  const DB = 'https://sorsa-pitwall-default-rtdb.europe-west1.firebasedatabase.app';
  const KEY_RE = /^[a-z0-9-]{3,40}-[a-z0-9]{10}$/;

  /* ---------- avain ja polut ---------- */
  function keyFrom(text) {
    const m = String(text || '').match(/k=([a-z0-9-]+)/) || String(text || '').trim().match(/^([a-z0-9-]+)$/);
    return m && KEY_RE.test(m[1]) ? m[1] : '';
  }
  const KEY = keyFrom(location.hash);
  /* kisan linkin vaihto samassa välilehdessä (osoiteriville liitetty uusi #k=): ladataan sivu uudelleen, ettei uusi osoite näytä vanhaa kisaa */
  addEventListener('hashchange', () => { if (keyFrom(location.hash) !== KEY) location.reload() });
  /* d = Pitwallin data, s = osuusajat (Coach), p = ajavan auton live-data (Planner). Polku 's:sec' osoittaa s-osaan. */
  const url = (path, key) => { const m = String(path || '').match(/^([sp]):(.*)$/); const part = m ? m[1] : 'd', p = m ? m[2] : path; return `${DB}/e/${key || KEY}/${part}${p ? '/' + p : ''}.json` };

  async function req(method, path, data, key) {
    const r = await fetch(url(path, key), { method, body: data === undefined ? undefined : JSON.stringify(data) });
    if (!r.ok) throw new Error(r.status === 401 ? 'Ei oikeutta (tarkista avain)' : 'HTTP ' + r.status);
    return r.json();
  }
  const get = (p, k) => req('GET', p, undefined, k);
  const put = (p, d, k) => req('PUT', p, d, k);
  const patch = (p, d, k) => req('PATCH', p, d, k);

  /* Firebase-striimi: pitää yllä objektia polun alla ja kutsuu cb(state, event) jokaisen muutoksen jälkeen. */
  function apply(obj, type, path, data) {
    const parts = path.split('/').filter(Boolean);
    if (!parts.length) {
      if (type === 'patch') { obj = obj && typeof obj === 'object' ? obj : {}; for (const [k, v] of Object.entries(data || {})) { if (v === null) delete obj[k]; else obj[k] = v } return obj }
      return data;
    }
    obj = obj && typeof obj === 'object' ? obj : {};
    let o = obj;
    for (let i = 0; i < parts.length - 1; i++) { if (!o[parts[i]] || typeof o[parts[i]] !== 'object') o[parts[i]] = {}; o = o[parts[i]] }
    const k = parts[parts.length - 1];
    if (type === 'patch') { if (!o[k] || typeof o[k] !== 'object') o[k] = {}; for (const [kk, v] of Object.entries(data || {})) { if (v === null) delete o[k][kk]; else o[k][kk] = v } }
    else if (data === null) delete o[k]; else o[k] = data;
    return obj;
  }
  function stream(path, cb, onStatus, key) {
    let state = null;
    const es = new EventSource(url(path, key));
    const on = type => e => { const m = JSON.parse(e.data); if (!m) return; state = apply(state, type, m.path, m.data); onStatus && onStatus(true, 'Yhteys päällä'); cb(state, { type, path: m.path }) };
    es.addEventListener('put', on('put'));
    es.addEventListener('patch', on('patch'));
    es.addEventListener('auth_revoked', () => onStatus && onStatus(false, 'Avain ei kelpaa'));
    es.addEventListener('cancel', () => onStatus && onStatus(false, 'Ei oikeutta: kisaa ei ole tai avain on väärä'));
    es.onerror = () => onStatus && onStatus(false, 'Yhteys katkesi, yritetään uudelleen…');
    return es;
  }

  /* ---------- kisan luonti ---------- */
  function slugify(s) {
    return String(s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40) || 'kisa';
  }
  function suffix(n = 10) {
    const a = 'abcdefghijkmnpqrstuvwxyz23456789', b = new Uint32Array(n);
    crypto.getRandomValues(b);
    return [...b].map(x => a[x % a.length]).join('');
  }
  /* Luo kisan: e/{avain}/c vaatii tiimin pääkoodin (Firebasen säännöt vertaavat sitä), sitten asetukset. */
  async function createEvent({ code, slug, config }) {
    const key = slugify(slug) + '-' + suffix();
    const r = await fetch(`${DB}/e/${key}/c.json`, { method: 'PUT', body: JSON.stringify({ code: String(code || ''), ts: Date.now() }) });
    if (r.status === 401) throw new Error('Pääkoodi on väärä');
    if (!r.ok) throw new Error('Kisan luonti epäonnistui (HTTP ' + r.status + ')');
    await put('config', { ...config, created: Date.now() }, key);
    return key;
  }

  /* ---------- pohjat ja säännöt ---------- */
  const ROOT = (document.currentScript && document.currentScript.src || '').replace(/core\/sorsa-core\.js.*$/, '');
  const TEMPLATES = [['rt24h', 'Rengas Turku 24h'], ['clicra', 'Clicra Endurance'], ['vapaa', 'Vapaa kisa'], ['iec-barcelona', 'IEC Barcelona 6 h (LMP2)']];
  async function template(id) {
    const r = await fetch(ROOT + 'templates/' + id + '.json');
    if (!r.ok) throw new Error('Pohjaa ei löytynyt');
    return r.json();
  }
  const DEFAULT_RULES = { classes: { source: 'iracing', list: [] }, drivers: { unit: 'laps', limits: [] }, coach: { usLimit: 1.10, pushDelta: 0.25 } };
  /* swapMode: 'auto' = Bridge kirjaa kuskinvaihdot iRacingin kuljettajanimestä (online), 'manual' = Pitwallin napista (LAN).
     Oletus kisatyypin mukaan, mutta asetuksista voi valita kumman tahansa. */
  const rulesOf = cfg => { const r = cfg && cfg.rules || {}; return { ...DEFAULT_RULES, swapMode: cfg && cfg.type === 'online' ? 'auto' : 'manual', ...r, coach: { ...DEFAULT_RULES.coach, ...(r.coach || {}) } } };
  /* Ratakartta: Bridgen tekemä (trackmap/{TrackID}) tai repon valmis kartta core/tracks/{TrackID}.json. */
  const _maps = {};
  function trackMap(st, cb) {
    const tid = st && st.session && st.session.tid, m = tid != null && st.trackmap && st.trackmap[tid];
    if (m && Array.isArray(m.pts) && m.pts.length === 1000) return m;
    // vanha Bridge (ei TrackID:tä): valmis kartta vain, jos radan nimi täsmää
    const id = tid != null ? tid : /okayama/i.test(st && st.session && st.session.track_name || '') ? 166 : null;
    if (id == null) return null;
    if (!(id in _maps)) { _maps[id] = null; fetch(ROOT + 'core/tracks/' + id + '.json').then(r => r.ok ? r.json() : null).then(j => { _maps[id] = j; if (j && cb) cb() }).catch(() => {}) }
    return _maps[id];
  }
  /* Ajosuunta kartasta: SVG:n y kasvaa alaspäin, joten positiivinen pinta-ala = myötäpäivään. */
  function trackDir(M) {
    const p = M && M.pts; if (!p || p.length < 3) return '';
    let a = 0; for (let i = 0; i < p.length; i++) { const q = p[(i + 1) % p.length]; a += p[i][0] * q[1] - q[0] * p[i][1] }
    return a > 0 ? 'myötäpäivään' : 'vastapäivään';
  }
  /* Ero kahden kenttärivin välillä: {t: sekunnit} tai {l: kierrokset}. a edellä, b takana. */
  function gap(a, b) {
    if (!a || !b) return null;
    if (a.f2 != null && b.f2 != null && Math.abs(a.prog - b.prog) < 1) return { t: Math.max(0, b.f2 - a.f2) };
    const L = a.avg3 || a.last || 500;
    return a.prog - b.prog >= 1 ? { l: Math.floor(a.prog - b.prog) } : { t: (a.prog - b.prog) * L };
  }
  const gapTxt = d => !d ? '' : d.l != null ? `+${d.l} krs` : '+' + d.t.toFixed(1);
  /* Arvioitu kierrosmäärä seuraavaan pittiin: oma auto bensasta, muut edellisen stintin pituudesta. */
  function pitIn(st, r) {
    if (r.onPit) return 0;
    const c = st && st.cars && st.cars[r.num], own = st && st.config && st.config.cars && st.config.cars[r.num];
    if (own && c && c.fuel != null && c.fpl) return Math.max(0, Math.floor(c.fuel / c.fpl));
    const p = rivalPit(st, r);
    return p ? p.in : null;
  }
  /* Yksi demo kaikkiin näkymiin: Clicra Endurance, Okayama 29.11.2026, tilanne 2 h 40 min kohdalla.
     Data on tuotettu ajamalla Bridge kisan lokin läpi, joten se on täsmälleen sitä, mitä Bridge lähettää. */
  async function demoState() {
    const [d, tpl] = await Promise.all([fetch(ROOT + 'demo/okayama.json').then(r => r.json()), template('clicra').catch(() => ({}))]);
    const now = Date.now() / 1000;
    const shift = o => Array.isArray(o) ? o.map(shift) : o && typeof o === 'object' ? Object.fromEntries(Object.entries(o).map(([k, v]) => [k, k === 'ts' && typeof v === 'number' ? now + v : shift(v)])) : o;
    const st = shift(d), rows = (st.field && st.field.rows) || [], row = n => rows.find(r => String(r.num) === n) || {};
    st.config = { name: 'Demo: ' + ((d._demo && d._demo.name) || 'Okayama'), type: 'online', rules: tpl.rules || {}, cars: {
      '54': { crew: row('54').team || 'Purple4 Racing', drivers: ['Teemu Korhonen'], tank: 60 },
      '44': { crew: row('44').team || 'Purple4 Racing Las Palmas', drivers: [row('44').driver || 'Kuski'], tank: 60 } } };
    st.drivers = { '54': { swaps: [{ lap: 0, name: 'Teemu Korhonen' }] }, '44': { swaps: [{ lap: 0, name: row('44').driver || 'Kuski' }] } };
    delete st._demo;
    return st;
  }
  const BRIDGE_VERSION = '3.10';   // uusin julkaistu Sorsa Bridge; vanhemmista varoitetaan Pitwallissa
  const vnum = v => String(v || '0').split('.').map(Number).reduce((a, x, i) => a + (x || 0) / Math.pow(100, i), 0);
  const isOnline = cfg => !!(cfg && cfg.type === 'online');

  /* Luokka: sääntöjen numerovälit tai iRacingin oma luokka. */
  function classOf(rules, num, iracingClass) {
    const c = rules.classes || {};
    if (c.source === 'numbers') {
      const n = parseInt(num, 10);
      const hit = (c.list || []).find(x => n >= x.from && n <= x.to);
      if (hit) return hit.name;
    }
    return iracingClass || '';
  }
  const classInfo = (rules, name) => ((rules.classes && rules.classes.list) || []).find(x => x.name === name) || {};
  const classNames = rules => ((rules.classes && rules.classes.list) || []).map(x => x.name);
  /* Pakollinen tankkaus ja renkaat joka pitissä (luokan asetus). */
  const mandatoryStop = (rules, cls) => !!classInfo(rules, cls).fullStop;
  /* Kuskien ajorajat: rivi kuskimäärän mukaan, muuten oletusrivi (drivers: 0). Palauttaa kierroksina. */
  function driverLimits(rules, nDrivers, lapTime, raceS, lapsTotal) {
    const d = rules.drivers || {}, L = d.limits || [];
    const row = L.find(x => +x.drivers === nDrivers) || L.find(x => !+x.drivers) || {};
    /* percent = osuus luokan voittajan kierroksista: lapsTotal (kisan aikana luokan kärjen ennuste, ennen kisaa pitit vähennettynä), muuten kisan pituus / oma kierrosaika */
    const laps = lapsTotal > 0 ? lapsTotal : raceS > 0 ? raceS / (lapTime || 120) : 0;
    const conv = v => v == null || v === '' ? Infinity : d.unit === 'minutes' ? Math.floor(v * 60 / (lapTime || 120)) : d.unit === 'percent' ? (laps > 0 ? Math.floor(v / 100 * laps) : Infinity) : +v;
    return { lc: conv(row.cons), lt: conv(row.total), unit: d.unit || 'laps' };
  }

  /* ---------- kuskit ---------- */
  /* Kuski kierroksella n kuskinvaihtolistasta [{lap,name}]. */
  function driverAt(swaps, n, fallback) {
    const a = (Array.isArray(swaps) ? swaps : Object.values(swaps || {})).filter(Boolean).filter(s => (s.lap ?? 0) <= n).sort((x, y) => x.lap - y.lap);
    return a.length ? a[a.length - 1].name : fallback;
  }

  /* ---------- muotoilut ---------- */
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const lap = (t, d = 3) => !(t > 0) ? '–' : (t >= 60 ? Math.floor(t / 60) + ':' + (t % 60).toFixed(d).padStart(d + 3, '0') : t.toFixed(d));
  const hms = s => { if (!(s >= 0)) return '--:--:--'; s = Math.floor(s); return Math.floor(s / 3600) + ':' + String(Math.floor(s / 60) % 60).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0') };
  const dec = (v, d = 2) => v.toFixed(d).replace('.', ',');
  const sgn = (v, d = 2) => (v > 0 ? '+' : v < 0 ? '−' : '±') + dec(Math.abs(v), d);
  const med = a => { const s = [...a].sort((x, y) => x - y), n = s.length; return n ? (n % 2 ? s[n >> 1] : (s[n / 2 - 1] + s[n / 2]) / 2) : NaN };
  const mean = a => a.length ? a.reduce((x, y) => x + y, 0) / a.length : NaN;
  const num = v => { const x = parseFloat(String(v ?? '').replace(',', '.')); return isNaN(x) ? null : x };

  /* ---------- linkit näkymien välillä ---------- */
  /* Sorsan julkinen osoite (GitHub Pages). Ainoa paikka, jossa GitHub-käyttäjänimi on; Bridgen tarjoilemasta Plannerista linkit menevät tänne. */
  const HOME = 'https://thiimu.github.io/sorsa-pitwall/';
  const PUBLIC = /\.github\.io$/.test(location.hostname) ? ROOT : HOME;
  const link = (path) => PUBLIC + path + (KEY ? '#k=' + KEY : '');
  /* Yhteinen näkymävalitsin kaikkiin näkymiin, aina samassa järjestyksessä. */
  /* Kisan linkillä Planner on Pitwallin Stint plan -näkymän Taktiikka-paneeli; ilman kisaa erillinen sivu. */
  const VIEWS = [['', 'Pitwall'], ['coach/', 'Coach'], [KEY ? '?view=plan' : 'planner/', 'Planner'], ['standings/', 'Standings'], ['driver/', 'Driver']];
  /* Julkinen kisa katsojille: oma avain, jonne johtava Bridge kopioi vain ajanoton. Palauttaa julkisen avaimen. */
  async function createPublic(cfg) {
    if (!KEY) throw new Error('Ei kisaa');
    const key = slugify(((cfg && cfg.name) || 'kisa') + '-julkinen').slice(0, 40) + '-' + suffix();
    const r = await fetch(`${DB}/e/${key}/c.json`, { method: 'PUT', body: JSON.stringify({ ts: Date.now(), pub: true }) }); if (!r.ok) throw new Error('HTTP ' + r.status);
    await fetch(`${DB}/e/${key}/d/config.json`, { method: 'PUT', body: JSON.stringify({ name: (cfg && cfg.name) || 'Kisa', type: (cfg && cfg.type) || 'lan', rules: { classes: rulesOf(cfg).classes || null }, pub: true }) });
    await put('config/pub', key);
    return key;
  }
  function nav(cur, el) {
    if (!el) return;
    /* sama näkymävalitsin jokaisen sivun ylimpänä, aina samankokoisena (sivun oma yläpalkki sen alla) */
    let bar = document.querySelector('.sbar');
    if (!bar) { bar = document.createElement('div'); bar.className = 'sbar'; document.body.prepend(bar) }
    bar.appendChild(el); bar.hidden = !!el.hidden;
    el.innerHTML = VIEWS.map(([p, n]) => `<a href="${link(p)}"${p === cur ? ' aria-current="page"' : ''}>${n}</a>`).join('');
  }
  /* ---------- päätöstuki ---------- */
  /* Kulutuksen yläraja: 90 %:n kvantiili viimeisistä 12 kierroksesta (pittikierrokset pois). Turvallinen, ei optimistinen. */
  /* Pitti (pits, kierros ajettuna) ja pysähdys (stops, kierros varikkotiellä) kirjautuvat Bridgeltä peräkkäisillä kierrosnumeroilla: yhdistetään kierroksen tarkkuudella. */
  const stopOf = (st, num, lap) => { const x = (st.stops && st.stops[num]) || {}; return x['l' + lap] || x['l' + (lap + 1)] || null };
  const pitOf = (st, num, lap) => { const x = (st.pits && st.pits[num]) || {}; return x['l' + lap] || x['l' + (lap - 1)] || null };
  /* Kulutus per kierros: kierrosdatan mediaani (10 viimeisintä vihreää kierrosta, ei kierrosta 1 eikä pittikierroksia), kun niitä on vähintään 3;
     muuten Bridgen keskiarvo, jos se on vähintään 3 kierroksesta, muuten fb (asetus). Kisan alun 1–2 kierrosta antavat liian pienen kulutuksen. */
  function fuelPerLap(st, num, fb) {
    const c = (st.cars && st.cars[num]) || {}, pl = new Set();
    [...Object.values((st.pits && st.pits[num]) || {}), ...Object.values((st.stops && st.stops[num]) || {})].forEach(p => { if (p && p.lap != null) { pl.add(p.lap); pl.add(p.lap + 1) } });
    const v = Object.entries((st.laps && st.laps[num]) || {}).map(([k, x]) => ({ n: +k.slice(1), ...(x || {}) })).filter(l => l.n >= 2 && l.ok && l.fuel > 0 && !pl.has(l.n)).sort((a, b) => a.n - b.n).slice(-10).map(l => l.fuel);
    if (v.length >= 3) return med(v);
    if (c.fpl > 0 && (c.nFpl || 0) >= 3) return c.fpl;
    return fb > 0 ? fb : (c.fpl || c.fplEst || null);
  }
  /* Luokan kärjen ennustettu kierrosmäärä maaliin (kuskirajan %-yksikkö): kärjen kierrokset + jäljellä oleva aika / kärjen kierrosaika. */
  function leaderLaps(st, num, remain) {
    const rows = (st.field && st.field.rows) || [], me = rows.find(r => String(r.num) === String(num)); if (!me || !(remain >= 0)) return null;
    const lead = rows.filter(r => r.cls === me.cls).sort((a, b) => (a.pos || 999) - (b.pos || 999))[0], lt = lead && (lead.avg3 || lead.last);
    return lead && lead.laps > 0 && lt > 0 ? lead.laps + remain / lt : null;
  }
  function fuelHi(st, num) {
    const L = Object.entries((st.laps && st.laps[num]) || {}).filter(([k, v]) => v && v.fuel > 0 && +k.slice(1) > 0).sort((a, b) => +a[0].slice(1) - +b[0].slice(1)).map(([, v]) => v.fuel).slice(-12);
    if (L.length < 3) return null;
    const s = L.slice().sort((a, b) => a - b), q = (s.length - 1) * 0.9, i = Math.floor(q);
    return s[i] + (s[Math.min(s.length - 1, i + 1)] - s[i]) * (q - i);
  }
  /* Pitti-ikkuna: aikaisin kierros, jolla pitti ei lisää pysähdyksiä, ja viimeisin, johon bensa (yläraja) ja kuskin ajoraja riittävät. */
  function pitWindow(st, num, o) {
    const c = (st.cars && st.cars[num]) || {}, fpl = fuelPerLap(st, num, o.fpl);
    if (c.fuel == null || !fpl || !(o.lt > 0) || !(o.remain > 0)) return null;
    const hi = Math.max(fpl, fuelHi(st, num) || fpl * 1.03), laps = c.laps || 0;
    const fuelLaps = Math.floor(c.fuel / hi), tank = c.tank || o.tank, stintLen = tank ? Math.max(1, Math.floor(tank / hi)) : null;
    const fin = v => typeof v === 'number' && isFinite(v), Lr = o.remain / o.lt, drv = Math.min(fin(o.consLeft) ? o.consLeft : 1e9, fin(o.totLeft) ? o.totLeft : 1e9);
    if (Lr <= fuelLaps && Lr <= drv) return { finish: true, fuelLaps };
    const latest = laps + Math.max(0, Math.min(fuelLaps, drv));
    const N = stintLen ? Math.max(1, Math.ceil((Lr - fuelLaps) / stintLen)) : 1;
    const earliest = stintLen ? laps + Math.max(0, Math.ceil(Lr - N * stintLen)) : laps;
    return { earliest: Math.min(earliest, latest), latest, stops: N, fuelLaps, by: fuelLaps <= drv ? 'bensa' : 'ajoraja' };
  }
  /* Auton stinttien pituudet pysähdyksistä (kenttädata: kaikki autot). */
  function stints(st, num) {
    const L = Object.values((st.stops && st.stops[num]) || {}).filter(s => s && s.lap > 1).map(s => s.lap).sort((a, b) => a - b);
    const out = []; let p = 0; L.forEach(l => { if (l - p > 2) out.push(l - p); p = l });
    return { laps: out, last: p };
  }
  /* Kilpailijan seuraava pitti: stinttien mediaani, väli pienimmästä suurimpaan. */
  function rivalPit(st, r) {
    if (!r) return null;
    if (r.onPit) return { now: true };
    let ls = stints(st, r.num).laps, same = false; if (!ls.length && r.prevStint > 0) ls = [r.prevStint];
    /* ennen ensimmäistä pittiä: saman automallin muiden autojen stintit (eri autoilla eri tankki ja kulutus) */
    if (!ls.length && r.car) { (((st.field && st.field.rows) || []).filter(x => x && x.car === r.car && String(x.num) !== String(r.num))).forEach(x => { const l = stints(st, x.num).laps; if (l.length) ls.push(...l); else if (x.prevStint > 0) ls.push(x.prevStint) }); same = ls.length > 0 }
    if (!ls.length) return null;
    const done = r.stint || 0, m = med(ls), f = v => Math.max(0, Math.round(v - done));
    return { in: f(m), lo: f(Math.min(...ls)), hi: f(Math.max(...ls)), n: ls.length, same };
  }
  /* Pitin kesto kilpailijalle: sen omien pysähdysten mediaani (pit lane + seisonta). */
  function pitDur(st, num) {
    const v = Object.values((st.stops && st.stops[num]) || {}).filter(s => s && s.lap > 1 && s.loss > 0 && s.stall > 0).map(s => s.loss + s.stall);
    return v.length ? med(v) : null;
  }
  /* Ero pittien jälkeen: nykyinen ero + oma pitti - kilpailijan pitti - vauhtiero kierroksilta ennen kilpailijan pittiä.
     gap > 0 = kilpailija edellä. Positiivinen tulos = kilpailija on yhä edellä. */
  function afterPits(gapNow, ourPit, theirPit, paceDiff, lapsToTheirs) {
    if (gapNow == null || ourPit == null || theirPit == null) return null;
    return gapNow + ourPit - theirPit - (paceDiff || 0) * (lapsToTheirs || 0);
  }
  /* Yhteiset hälytykset tiimin autoille (Standings, kuskinäkymä). Taso 3 = toimi nyt, 2 = varoitus, 1 = tieto. */
  function alerts(st, onlyCar) {
    const out = [], now = Date.now() / 1000, R = rulesOf(st && st.config), rows = (st && st.field && st.field.rows) || [];
    Object.keys((st && st.config && st.config.cars) || {}).filter(n => !onlyCar || n === String(onlyCar)).forEach(num => {
      const c = (st.cars && st.cars[num]) || {}, me = rows.find(r => String(r.num) === num), fpl = c.fpl || c.fplEst;
      const lf = c.fuel != null && fpl ? c.fuel / fpl : null;
      if (lf != null && !c.onPit) { if (lf < 1.5) out.push({ lv: 3, car: num, t: 'Pittiin tällä kierroksella', k: 'fuel' }); else if (lf < 2.5) out.push({ lv: 2, car: num, t: 'Pitti seuraavalla kierroksella', k: 'fuel' }) }
      const lim = R.incidentLimit; if (lim > 0 && c.inc != null) { if (c.inc >= lim) out.push({ lv: 3, car: num, t: `Incident-raja täynnä (${c.inc}/${lim})`, k: 'inc' }); else if (c.inc >= lim * 0.8) out.push({ lv: 2, car: num, t: `Incidentit ${c.inc}/${lim}`, k: 'inc' }) }
      const sw = ((st.drivers && st.drivers[num] && st.drivers[num].swaps) || []).filter(Boolean).slice().sort((a, b) => a.lap - b.lap), cur = sw[sw.length - 1];
      const nD = ((st.config.cars[num] || {}).drivers || []).length || 1, L = driverLimits(R, nD, c.avg3 || c.avg5 || 120, (st.session && st.session.len > 0 && st.session.len < 604800 ? st.session.len : (st.config && st.config.raceLen) || 0)), laps = c.laps != null ? c.laps : me ? me.laps : 0;
      if (cur && isFinite(L.lc)) { const left = L.lc - Math.max(0, laps - cur.lap); if (left <= 0) out.push({ lv: 3, car: num, t: `${cur.name}: ajoraja täynnä, vaihto tässä pitissä`, k: 'drv' }); else if (left <= 3) out.push({ lv: 2, car: num, t: `${cur.name}: ${left} krs ajorajaan`, k: 'drv' }) }
      if (me) { const cl = rows.filter(r => r.cls === me.cls), i = cl.indexOf(me);
        [[cl[i - 1], 'Edellä'], [cl[i + 1], 'Takana']].forEach(([r, w]) => { if (r && r.onPit) out.push({ lv: 1, car: num, t: `${w} #${r.num} pitissä`, k: 'rival' }) }) }
      const br = Object.values(st.bridges || {}).some(b => b && String(b.car) === num && b.driving && now - (b.ts || 0) < 30);
      if (KEY && me && st.session && now - (st.session.ts || 0) < 60 && !br) out.push({ lv: 2, car: num, t: 'Ei ajavaa Bridgeä', k: 'bridge' });
    });
    return out.sort((a, b) => b.lv - a.lv);
  }
  /* Viimeksi avatut kisat tähän selaimeen (aloitussivulle). */
  function remember(name) {
    if (!KEY) return;
    try {
      const L = JSON.parse(localStorage.getItem('sorsa-recent') || '[]').filter(x => x && x.key !== KEY);
      L.unshift({ key: KEY, name: name || KEY, ts: Date.now() });
      localStorage.setItem('sorsa-recent', JSON.stringify(L.slice(0, 8)));
    } catch (e) {}
  }
  function recent() { try { return JSON.parse(localStorage.getItem('sorsa-recent') || '[]') } catch (e) { return [] } }
  function forget(key) { try { localStorage.setItem('sorsa-recent', JSON.stringify(recent().filter(x => x.key !== key))) } catch (e) {} }
  const linkFor = (path, key) => PUBLIC + path + '#k=' + key;

  window.Sorsa = { createPublic, DB, KEY, KEY_RE, keyFrom, url, get, put, patch, stream, apply, slugify, suffix, createEvent, TEMPLATES, template, BRIDGE_VERSION, vnum, demoState, trackMap, trackDir, gap, gapTxt, pitIn, rulesOf, isOnline, classOf, classInfo, classNames, mandatoryStop, driverLimits, driverAt, fuelPerLap, stopOf, pitOf, leaderLaps, esc, lap, hms, dec, sgn, med, mean, num, link, linkFor, nav, alerts, fuelHi, pitWindow, stints, rivalPit, pitDur, afterPits, remember, recent, forget, VIEWS, ROOT, HOME: PUBLIC };
})();
