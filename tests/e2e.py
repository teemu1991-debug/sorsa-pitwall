"""Sorsa: käytännön testit Pitwallin ja Plannerin yhteispelistä paikallista tietokantaa vasten (GitHub Actions ja paikallisesti).

Käynnistää muistissa toimivan Firebase-korvikkeen (tests/fakedb.py) ja sivuston, jonka tietokantaosoite ohjataan siihen.
Avaa Pitwallin ja Plannerin rinnakkain kuten tiimi kisapäivänä ja tarkistaa:
  A. Planner lataa kisan arvot, siirto ei muuta kisan pituutta, stint plan vastaa Plannerin taktiikkaa (stintit, renkaat, kisan loppu)
  B. siirto pyytää vahvistuksen, jos se muuttaisi Asetuksissa olevia auton arvoja
  C. Pitwallin kuskivalinta näkyy Plannerin haussa heti, uusi siirto nollaa rengasvalinnat ja säilyttää kuskit
  D. harjoituksen aikana stint plan suunnittelee koko kisan, ei harjoituksen jäljellä olevaa aikaa
  E. kisan aikana (29.11. Okayaman data): pitit yhdistyvät pysähdyksiin, tankkausnopeus mitataan, ei 1–2 kierroksen stinttejä
Ajo: python tests/e2e.py   (vaatii: pip install playwright && python -m playwright install chromium)
"""
import asyncio, functools, http.server, json, os, sys, threading, time, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tests'))
import fakedb  # noqa: E402

DBP, WEBP = 8921, 8922
DB = f'http://127.0.0.1:{DBP}'
SITE = f'http://sorsa.test:{WEBP}'   # ei 127.0.0.1: Planner kohtelee sitä Bridgen paikallisena sivuna
FAILS = []
PROD_DB = b'https://sorsa-pitwall-default-rtdb.europe-west1.firebasedatabase.app'


def same(got, st):
    """Stintit samat; maalikierros saa pyöristyä yhdellä (Planner pyöristää, stint plan ajaa alkaneen kierroksen loppuun)."""
    return len(got) == len(st) and got[:-1] == st[:-1] and abs(got[-1] - st[-1]) <= 1


def check(ok, name, info=''):
    print(('OK   ' if ok else 'FAIL ') + name + (f'  ({info})' if info else ''))
    if not ok:
        FAILS.append(name)


def serve():
    fakedb.ThreadingHTTPServer.daemon_threads = True
    db = fakedb.ThreadingHTTPServer(('127.0.0.1', DBP), fakedb.H)
    threading.Thread(target=db.serve_forever, daemon=True).start()

    class Site(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k): super().__init__(*a, directory=ROOT, **k)
        def log_message(self, *a): pass
        def do_GET(self):
            if self.path.split('?')[0].endswith('core/sorsa-core.js'):
                b = open(os.path.join(ROOT, 'core/sorsa-core.js'), 'rb').read().replace(PROD_DB, DB.encode())
                self.send_response(200); self.send_header('Content-Type', 'application/javascript'); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b); return
            super().do_GET()
    web = http.server.ThreadingHTTPServer(('127.0.0.1', WEBP), Site)
    threading.Thread(target=web.serve_forever, daemon=True).start()


def req(method, path, data=None):
    r = urllib.request.Request(DB + path + '.json', data=None if data is None else json.dumps(data).encode(), method=method)
    return json.loads(urllib.request.urlopen(r).read() or b'null')


def race(key, tpl, extra=None):
    """Kisa kuten Pitwallin Uusi kisa -dialogi pohjasta."""
    base = json.load(open(os.path.join(ROOT, 'templates', tpl + '.json')))
    cfg = {'type': base.get('type', 'lan'), 'raceLen': base.get('raceLen'), 'rules': base.get('rules', {}), 'cars': base.get('cars', {}),
           'pitcal': base.get('pitcal', {}), 'plan': {}, 'planner': {}, 'forecast': [], 'name': 'E2E ' + tpl, 'created': 1}
    cfg.update(extra or {})
    req('PUT', f'/e/{key}/c', {'ts': 1}); req('PUT', f'/e/{key}/d/config', cfg)
    return cfg


def ROWS(sel='#plans'):
    return """()=>[...document.querySelectorAll('SEL table.uni tbody tr')].map(r=>{const td=[...r.querySelectorAll('td')];if(!td.length)return null;
  const b=td[6].querySelector('.rb'),sl=td[0].querySelector('select');return{d:(sl?(sl.value||sl.options[0].textContent):td[0].innerText).replace(' (auto)','').trim(),man:td[0].classList.contains('man'),
  laps:td[3].querySelector('input')?+td[3].querySelector('input').value:parseInt(td[3].innerText),end:td[5].innerText.trim(),r:b?b.getAttribute('aria-pressed')==='true':false,last:/maali/.test(td[6].innerText)}}).filter(Boolean)""".replace('SEL', sel)


async def open_page(b, path, w=1440, h=900):
    pg = await b.new_page(viewport={'width': w, 'height': h})
    errs = []
    pg.on('pageerror', lambda e: errs.append(str(e)[:200]))
    await pg.route('**/*', lambda r: r.abort() if not (r.request.url.startswith(SITE) or r.request.url.startswith(DB)) else r.continue_())
    await pg.goto(SITE + '/' + path)
    await pg.wait_for_timeout(2500)
    return pg, errs


async def main():
    from playwright.async_api import async_playwright
    serve()
    async with async_playwright() as p:
        b = await p.chromium.launch(args=[f'--host-resolver-rules=MAP sorsa.test 127.0.0.1'])
        # ---------- A–C: IEC Barcelona ennen kisaa ----------
        K = 'e2e-iec-a1b2c3d4e5'
        race(K, 'iec-barcelona')
        pw, e1 = await open_page(b, '#k=' + K)
        await pw.click('[data-view="plan"]'); await pw.wait_for_timeout(500)
        pl, e2 = await open_page(b, 'planner/#k=' + K)
        v = await pl.evaluate("()=>({lap:V('lap'),f:V('f'),tank:V('tank'),race:V('race'),dis:$('race').disabled})")
        check(v['lap'] == '1:31.000' and v['f'] == '3.09' and v['race'] == '360' and v['dis'], 'A Planner lataa kisan arvot', str(v))
        await pl.click('#tabs button[data-t="kisa"]'); await pl.wait_for_timeout(600)
        tac = await pl.evaluate("()=>{const x=selT(),q=x.r[0];return{key:x.key,st:q.st.map(s=>Math.round(s.l)),m:q.pits.map(p=>!!p.m),name:x.name}}")
        pv = await pl.evaluate(ROWS('#pvBox'))
        check(same([r['laps'] for r in pv], tac['st']), 'A Plannerin aikataulu on Pitwallin stint planin esikatselu', f"{[r['laps'] for r in pv]} vs {tac['st']}")
        check('muutettu' not in await pl.inner_text('#activeTac'), 'A avattaessa ei väitetä auton arvoja muutetuiksi')
        lk = await pl.evaluate("()=>['race','clock','mp','fsr','inc','cn3'].filter(id=>!$(id).disabled)")
        check(not lk, 'A kisasta tulevat kentät ovat Plannerissa lukittuja (ei syötetä kahteen paikkaan)', str(lk))
        check(await pw.evaluate("()=>!document.getElementById('pcRate')"), 'A Asetuksissa ei ole erillisiä pittiarvoja (syötetään Plannerissa)')
        bad = []
        for key, st in await pl.evaluate("()=>TACS.map(x=>[x.key,x.r[0].st.map(s=>Math.round(s.l))])"):
            await pl.evaluate(f"()=>pick({json.dumps(key)})"); await pl.wait_for_timeout(150)
            got = [r['laps'] for r in await pl.evaluate(ROWS('#pvBox'))]
            if not same(got, st):
                bad.append(f'{key}: {got} vs {st}')
        check(not bad, 'A esikatselu = taktiikan stintit kaikilla taktiikoilla (viimeinen stintti ei pilkkoudu)', '; '.join(bad[:2]))
        await pl.evaluate("k=>pick(k)", tac.get('key') or await pl.evaluate("()=>TACS[0].key")); await pl.wait_for_timeout(300)
        tac = await pl.evaluate("()=>{const x=selT(),q=x.r[0];return{st:q.st.map(s=>Math.round(s.l)),m:q.pits.map(p=>!!p.m),name:x.name}}")
        await pl.click('#xferBtn'); await pl.wait_for_timeout(1200)
        msg = await pl.inner_text('#xferMsg')
        check('Käytössä kisassa' in msg, 'A Ota käyttöön ilman vahvistusta, kun arvot ovat samat', msg[:80])
        d = req('GET', f'/e/{K}/d/config')
        check(d['raceLen'] == 21600 and d['cars']['125']['lap'] == 91, 'A käyttöönotto ei muuta kisan pituutta eikä auton arvoja', f"{d['raceLen']} {d['cars']['125'].get('lap')}")
        await pw.wait_for_timeout(800)
        rows = await pw.evaluate(ROWS())
        check(same([r['laps'] for r in rows], tac['st']), 'A stint plan = Plannerin taktiikka', f"{[r['laps'] for r in rows]} vs {tac['st']}")
        check([r['r'] for r in rows[:-1]] == tac['m'], 'A renkaat siirtyvät', f"{[r['r'] for r in rows[:-1]]} vs {tac['m']}")
        check(rows and rows[-1]['last'] and rows[-1]['end'] in ('klo 20.00', 'klo 20.01', 'klo 20.02'), 'A kisa päättyy ajallaan (pitit mukana)', rows[-1]['end'] if rows else '')
        check([r['d'] for r in pv] == [r['d'] for r in rows], 'A esikatselun kuskit = Pitwallin kierto', f"{[r['d'][:5] for r in pv]} vs {[r['d'][:5] for r in rows]}")
        await pl.wait_for_timeout(600)
        act = await pl.inner_text('#activeTac')
        check('valittu taktiikka on käytössä' in act and await pl.evaluate("()=>ALL.some(x=>x.kind==='sp')"), 'A käytössä oleva taktiikka näkyy Plannerissa', act[:90])
        # Asetusten muutokset näkyvät avoimessa Plannerissa heti
        req('PATCH', f'/e/{K}/d/config/rules', {'incidentLimit': 65})
        await pl.wait_for_timeout(1200)
        check(await pl.evaluate("()=>V('inc')") == '65', 'A Asetusten muutos (inc-raja) näkyy avoimessa Plannerissa heti')
                # B: Asetuksissa muutettu tankki → vahvistus
        req('PATCH', f'/e/{K}/d/config/cars/125', {'tank': 72})
        await pl.click('#xferBtn'); await pl.wait_for_timeout(800)
        msg = await pl.inner_text('#xferMsg')
        t1 = req('GET', f'/e/{K}/d/config/cars/125/tank')
        check('Vahvista' in await pl.inner_text('#xferBtn') and 'tankki 72' in msg and t1 == 72, 'B käyttöönotto pyytää vahvistuksen ennen auton arvojen muuttamista', msg[:90])
        await pl.click('#xferBtn'); await pl.wait_for_timeout(800)
        check(req('GET', f'/e/{K}/d/config/cars/125/tank') == 75, 'B vahvistettu käyttöönotto tallentaa')
        # C: kuskivalinta Pitwallissa sidotaan kellonaikaan; uusi taktiikka säilyttää kuskin ja nollaa rengasvalinnat
        await pw.wait_for_timeout(600)
        opts = await pw.evaluate("()=>[...document.querySelector('#plans select[data-f=\"d\"][data-n=\"3\"]').options].map(o=>o.text)")
        who = [o for o in opts[1:] if o != opts[0].replace(' (auto)', '')][0]
        await pw.select_option('#plans select[data-f="d"][data-n="3"]', index=opts.index(who, 1)); await pw.wait_for_timeout(500)
        await pw.click('#plans button.rb[data-n="1"]'); await pw.wait_for_timeout(600)
        ov = req('GET', f'/e/{K}/d/config/plan/cars/125/over') or {}
        ak = [k for k, o in ov.items() if o.get('d') == who]
        check(ak and ak[0].startswith('a') and 'el' in ov[ak[0]], 'C kuskivalinta sidotaan suunniteltuun alkuaikaan', json.dumps(ov))
        await pl.evaluate("()=>{const x=ALL.find(t=>t.kind!=='sp'&&t.key!==tselKey);pick(x.key)}"); await pl.wait_for_timeout(300)
        await pl.click('#xferBtn'); await pl.wait_for_timeout(1000)
        ov = req('GET', f'/e/{K}/d/config/plan/cars/125/over') or {}
        check(any(o.get('d') == who for o in ov.values()) and not any('t' in o for o in ov.values()), 'C uusi taktiikka: kuski säilyy, rengasvalinnat nollautuvat', json.dumps(ov))
        # ylimääräinen pysähdys alussa (lyhyt 1. stintti): valittu kuski pysyy samassa kellonajassa, ei stintin numerossa
        await pw.wait_for_timeout(600)
        before = await pw.evaluate(ROWS())
        i0 = [i for i, r in enumerate(before) if r['man']][0]
        st = req('GET', f'/e/{K}/d/config/plan/cars/125/stints')
        req('PATCH', f'/e/{K}/d/config/plan/cars/125', {'stints': [st[0] // 2, st[0] - st[0] // 2] + st[1:]})
        await pw.wait_for_timeout(900)
        after = await pw.evaluate(ROWS())
        check(after[i0 + 1]['d'] == who and after[i0 + 1]['man'] and not after[i0]['man'], 'C ylimääräinen pysähdys ei siirrä kuskivalintaa väärään stinttiin',
              f"ennen stintti {i0 + 1}, jälkeen {[r['d'][:6] + ('*' if r['man'] else '') for r in after[:i0 + 3]]}")
        req('PATCH', f'/e/{K}/d/config/plan/cars/125', {'stints': st})
        # D: harjoitus käynnissä → koko kisa
        now = time.time()
        req('PUT', f'/e/{K}/d/session', {'ts': now, 'remain': 1100, 'len': 1800, 'type': 'Practice', 'tod': 50400})
        await pw.wait_for_timeout(1000)
        rows = await pw.evaluate(ROWS())
        tot = sum(r['laps'] for r in rows)
        check(len(rows) >= 8 and 220 <= tot <= 240, 'D harjoituksen aikana suunnitelma kattaa koko kisan', f'{len(rows)} stinttiä, {tot} krs')
        for pg, e, n in ((pw, e1, 'Pitwall'), (pl, e2, 'Planner')):
            check(not e, f'A–D {n}: ei JS-virheitä', '; '.join(e[:2]))
        # H: stintin pituus suoraan stint planissa (bensa tarkistetaan)
        await pw.fill('#plans input.lapin[data-n="2"]', '20'); await pw.press('#plans input.lapin[data-n="2"]', 'Enter'); await pw.wait_for_timeout(300)
        await pw.evaluate("()=>document.activeElement.blur()"); await pw.wait_for_timeout(700)
        st2 = req('GET', f'/e/{K}/d/config/plan/cars/125/stints') or []
        rows = await pw.evaluate(ROWS())
        check(len(st2) > 1 and st2[1] == 20 and rows[1]['laps'] == 20, 'H stintin pituuden muutos stint planissa', f"{st2[:4]} / {[r['laps'] for r in rows[:4]]}")
        await pw.fill('#plans input.lapin[data-n="3"]', '60'); await pw.press('#plans input.lapin[data-n="3"]', 'Enter'); await pw.wait_for_timeout(300)
        await pw.evaluate("()=>document.activeElement.blur()"); await pw.wait_for_timeout(700)
        st3 = req('GET', f'/e/{K}/d/config/plan/cars/125/stints') or []
        check(len(st3) > 2 and 24 <= st3[2] <= 28 and 'ei riitä' in (await pw.evaluate("()=>document.getElementById('note0')?.textContent||''")), 'H liian pitkä stintti rajataan bensan mukaan ja siitä ilmoitetaan', str(st3[:4]))
        # J: automallin profiili autolle, jolla ei ole omia arvoja
        req('PATCH', f'/e/{K}/d/config/cars', {'126': {'crew': 'Testi', 'drivers': ['A Kuski', 'B Kuski'], 'model': 'Dallara P217'}})
        req('PUT', f'/e/{K}/d/config/models/dallara-p217', {'name': 'Dallara P217', 'lap': 92, 'fpl': 3.1, 'tank': 75, 'rate': 1.85})
        await pw.wait_for_timeout(900)
        cp = await pw.evaluate("()=>{const c=PL.carP('126');return{lt:c.lt,fpl:c.fpl,miss:c.miss}}")
        check(cp['lt'] == 92 and abs(cp['fpl'] - 3.1) < 1e-6 and not cp['miss'], 'J automallin profiili antaa arvot autolle ilman omia arvoja', json.dumps(cp))
        tr = await pl.evaluate("()=>[V('cn3'),V('cng')]")
        check('Hypercar' in tr and 'GT3 PRO' in tr, 'J Plannerin liikenneluokat Pitwallin luokista', str(tr))
        req('PUT', f'/e/{K}/d/config/cars/126', None); await pw.wait_for_timeout(500)
        # F: puhelimessa stint plan kortteina, sivu ei leviä
        ph, e4 = await open_page(b, '#k=' + K, 390, 844)
        await ph.click('[data-view="plan"]'); await ph.wait_for_timeout(700)
        m = await ph.evaluate("()=>({cards:document.querySelectorAll('#plans .pcards .pcard').length,vis:getComputedStyle(document.querySelector('#plans .pcards')).display,ov:document.documentElement.scrollWidth-innerWidth})")
        check(m['cards'] >= 8 and m['vis'] != 'none' and m['ov'] <= 1, 'F puhelimessa stint plan kortteina ilman sivuttaisvieritystä', json.dumps(m))
        await ph.close()
        # G: Asetusten tallennus ei kirjoita Plannerin arvojen tai suunnitelman päälle
        await pw.evaluate("()=>document.getElementById('cfgBtn').click()"); await pw.wait_for_timeout(400)
        req('PATCH', f'/e/{K}/d/config/cars/125', {'lap': 92.5})
        await pw.fill('#cfgCars [name="crew"]', 'HAVU testi')
        await pw.evaluate("()=>document.getElementById('cfgSave').click()"); await pw.wait_for_timeout(900)
        c125 = req('GET', f'/e/{K}/d/config/cars/125')
        check(c125.get('crew') == 'HAVU testi' and c125.get('lap') == 92.5 and req('GET', f'/e/{K}/d/config/plan/cars/125/stints'), 'G Asetusten tallennus säilyttää samaan aikaan muutetut auton arvot', json.dumps({k: c125.get(k) for k in ('crew', 'lap')}))
        check(not e4, 'F puhelin: ei JS-virheitä', '; '.join(e4[:2]))
        await pw.close(); await pl.close()

        # ---------- E: kisan aikana, 29.11. Okayaman oikea data ----------
        K2 = 'e2e-okayama-a1b2c3d4e5'
        demo = json.load(open(os.path.join(ROOT, 'demo', 'okayama.json')))
        cfg = race(K2, 'clicra', {'cars': {'54': {'crew': 'Purple4', 'drivers': ['Teemu Korhonen', 'Ossi Peltola'], 'tank': 60, 'lap': 104.4, 'fpl': 1.09}}, 'raceLen': 14400})
        for k, val in demo.items():
            if k in ('_demo', 'config'):
                continue
            req('PUT', f'/e/{K2}/d/{k}', val)
        now = time.time()
        req('PATCH', f'/e/{K2}/d/session', {'ts': now})
        req('PATCH', f'/e/{K2}/d/cars/54', {'ts': now})
        pw, e3 = await open_page(b, '#k=' + K2)
        cal = await pw.evaluate("()=>{const c=pitCal();return{n:c.n,src:c.src,rate:PL.carRate('54')}}")
        check(cal['n'] >= 2 and cal['rate'] != 2, 'E omat pitit yhdistyvät pysähdyksiin (tankkausnopeus mitataan)', json.dumps(cal))
        own = await pw.evaluate("()=>[...document.querySelectorAll('#pitSum tr.own')].map(r=>r.innerText).join(' / ')")
        check('54' in own and '~' not in own.split('54')[-1][:80], 'E oman auton tankkaus mitattuna, ei arvauksena', own[:120])
        await pw.click('[data-view="plan"]'); await pw.wait_for_timeout(500)
        rows = await pw.evaluate(ROWS())
        fut = [r for r in rows if r['laps'] and not r['last']]
        check(rows and all(r['laps'] >= 3 for r in rows if not r['last']), 'E ei lyhyitä välistinttejä', str([r['laps'] for r in rows]))
        # I: Laske loppu uudelleen (kaksivaiheinen) → optimi nykytilasta suunnitelmaksi
        await pw.click('#plans [data-reopt="54"]'); await pw.wait_for_timeout(200); await pw.click('#plans [data-reopt="54"]'); await pw.wait_for_timeout(1000)
        q = req('GET', f'/e/{K2}/d/config/plan/cars/54') or {}
        rows2 = await pw.evaluate(ROWS())
        check(str(q.get('src', '')).startswith('Optimi loppukisaan') and len(q.get('stints') or []) >= 2 and len(rows2) >= 3, 'I Laske loppu uudelleen tallentaa optimin suunnitelmaksi', f"{q.get('src')} {q.get('stints')} / {[r['laps'] for r in rows2]}")
        await pw.click('[data-view="race"]'); await pw.wait_for_timeout(300)
        await pw.evaluate("()=>document.getElementById('repBtn').click()"); await pw.wait_for_timeout(500)
        rep = await pw.inner_text('#repBody')
        check('24,7' in rep or '24.7' in rep, 'E kisaraportissa pitin tankkaus', rep[-200:].replace('\n', ' '))
        check(not e3, 'E Pitwall: ei JS-virheitä', '; '.join(e3[:2]))
        await b.close()
    print(f'\n{len(FAILS)} virhettä' if FAILS else '\nKaikki e2e-testit OK')
    sys.exit(1 if FAILS else 0)


if __name__ == '__main__':
    asyncio.run(main())
