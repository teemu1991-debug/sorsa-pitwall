// Hakee iRacingin viralliset kisatulokset kierrostasolla ja tallentaa ne yhteen JSON-tiedostoon.
//
// Käyttö:
//  1. Kirjaudu Chromessa osoitteeseen https://members-ng.iracing.com
//  2. Avaa kehittäjätyökalut (F12) ja Console-välilehti.
//     Jos Chrome pyytää, kirjoita ensin:  allow pasting  ja paina Enter.
//  3. Liitä tämä koko tiedosto konsoliin ja paina Enter.
//  4. Anna kisan subsession ID (näkyy tulossivun osoitteessa, esim. 90464278).
//  5. Selain lataa tiedoston iracing_tulokset_<ID>.json. Lähetä se analysoitavaksi.
//
// Skripti käyttää vain sinun omaa kirjautumistasi, ei lähetä tietoja minnekään muualle
// kuin iRacingille, eikä tallenna tunnuksia.
(async () => {
  const BASE = "https://members-ng.iracing.com/data";
  const sub = (prompt("Kisan subsession ID:") || "").trim();
  if (!/^\d+$/.test(sub)) { console.log("Peruttu: ID puuttuu."); return; }

  const sleep = ms => new Promise(r => setTimeout(r, ms));
  async function getJson(url, tries = 4) {
    for (let k = 0; k < tries; k++) {
      const r = await fetch(url, { credentials: url.startsWith(BASE) ? "include" : "omit" });
      if (r.status === 429) { await sleep(5000 * (k + 1)); continue; }
      if (r.status === 401) throw new Error("Ei kirjautunut: kirjaudu members-ng.iracing.com-sivulle ja yritä uudelleen.");
      if (!r.ok) throw new Error(`${r.status} ${url}`);
      return r.json();
    }
    throw new Error("Liikaa pyyntöjä (429), yritä myöhemmin.");
  }
  // iRacingin /data palauttaa linkin varsinaiseen dataan; isot aineistot ovat paloina (chunk_info).
  async function data(path, params) {
    const q = new URLSearchParams(params).toString();
    let d = await getJson(`${BASE}/${path}?${q}`);
    if (d && d.link) d = await getJson(d.link);
    const ci = d && d.chunk_info;
    if (ci && ci.chunk_file_names) {
      const rows = [];
      for (const f of ci.chunk_file_names) rows.push(...await getJson(ci.base_download_url + f));
      d.rows = rows;
    }
    return d;
  }

  const out = { fetched: new Date().toISOString(), subsession_id: Number(sub) };
  console.log("Haetaan tulokset…");
  out.results = await data("results/get", { subsession_id: sub, include_licenses: false });
  const race = (out.results.session_results || []).find(s => s.simsession_number === 0)
            || (out.results.session_results || []).slice(-1)[0];
  const sn = race ? race.simsession_number : 0;
  out.simsession_number = sn;

  console.log("Haetaan tapahtumaloki…");
  out.event_log = await data("results/event_log", { subsession_id: sub, simsession_number: sn });
  console.log("Haetaan sijoitukset kierroksittain…");
  out.lap_chart = await data("results/lap_chart_data", { subsession_id: sub, simsession_number: sn });

  out.lap_data = {};
  const rows = (race && race.results) || [];
  for (let k = 0; k < rows.length; k++) {
    const r = rows[k];
    const key = r.team_id ? `team_${r.team_id}` : `cust_${r.cust_id}`;
    const p = { subsession_id: sub, simsession_number: sn };
    if (r.team_id) p.team_id = r.team_id; else p.cust_id = r.cust_id;
    console.log(`Kierrokset ${k + 1}/${rows.length}: #${r.car_number || ""} ${r.display_name}`);
    try { out.lap_data[key] = await data("results/lap_data", p); }
    catch (e) { console.warn("Ohitettu:", r.display_name, e.message); }
    await sleep(300);
  }

  const blob = new Blob([JSON.stringify(out)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `iracing_tulokset_${sub}.json`;
  document.body.appendChild(a); a.click(); a.remove();
  console.log(`Valmis: iracing_tulokset_${sub}.json (${(blob.size / 1e6).toFixed(1)} MB)`);
})().catch(e => console.error("Virhe:", e.message));
