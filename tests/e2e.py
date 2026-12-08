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


ROWS = """()=>[...document.querySelectorAll('#plans table.uni tbody tr')].map(r=>{const td=[...r.querySelectorAll('td')];if(!td.length)return null;
  const b=td[6].querySelector('button.rb');return{d:(td[0].querySelector('select')?.value||td[0].querySelector('select')?.options[0]?.textContent||td[0].innerText).trim(),
  laps:parseInt(td[3].innerText),end:td[5].innerText.trim(),r:b?b.getAttribute('aria-pressed')==='true':null,last:/maali/.test(td[6].innerText)}}).filter(Boolean)"""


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
        await pl.click('#tabs button[data-t="kisa"]')
        tac = await pl.evaluate("()=>{const x=selT(),q=x.r[0];return{st:q.st.map(s=>Math.round(s.l)),m:q.pits.map(p=>!!p.m),name:x.name}}")
        await pl.click('#xferBtn'); await pl.wait_for_timeout(1200)
        msg = await pl.inner_text('#xferMsg')
        check('Siirretty' in msg, 'A siirto ilman vahvistusta, kun arvot ovat samat', msg[:80])
        d = req('GET', f'/e/{K}/d/config')
        check(d['raceLen'] == 21600 and d['cars']['125']['lap'] == 91, 'A siirto ei muuta kisan pituutta eikä auton arvoja', f"{d['raceLen']} {d['cars']['125'].get('lap')}")
        await pw.wait_for_timeout(800)
        rows = await pw.evaluate(ROWS)
        check([r['laps'] for r in rows[:-1]] == tac['st'][:-1] and len(rows) == len(tac['st']), 'A stint plan = Plannerin stintit',
              f"{[r['laps'] for r in rows]} vs {tac['st']}")
        check([r['r'] for r in rows[:-1]] == tac['m'], 'A renkaat siirtyvät', f"{[r['r'] for r in rows[:-1]]} vs {tac['m']}")
        check(rows and rows[-1]['last'] and rows[-1]['end'] in ('klo 20.00', 'klo 20.01', 'klo 20.02'), 'A kisa päättyy ajallaan (pitit mukana)', rows[-1]['end'] if rows else '')
        # B: Asetuksissa muutettu tankki → vahvistus
        req('PATCH', f'/e/{K}/d/config/cars/125', {'tank': 72})
        await pl.click('#xferBtn'); await pl.wait_for_timeout(800)
        msg = await pl.inner_text('#xferMsg')
        t1 = req('GET', f'/e/{K}/d/config/cars/125/tank')
        check('Vahvista' in await pl.inner_text('#xferBtn') and 'tankki 72' in msg and t1 == 72, 'B siirto pyytää vahvistuksen ennen Asetusten muuttamista', msg[:90])
        await pl.click('#xferBtn'); await pl.wait_for_timeout(800)
        check(req('GET', f'/e/{K}/d/config/cars/125/tank') == 75, 'B vahvistettu siirto tallentaa')
        # C: kuskivalinta Pitwallissa → Plannerin haku heti; uusi siirto säilyttää kuskin ja nollaa renkaat
        who = await pw.evaluate("()=>{const s=document.querySelector('#plans select[data-f=\"d\"][data-n=\"3\"]');return [...s.options].slice(1).map(o=>o.text).find(t=>t!==s.options[0].text)}")
        await pw.select_option('#plans select[data-f="d"][data-n="3"]', index=[o for o in await pw.evaluate("()=>[...document.querySelector('#plans select[data-f=\"d\"][data-n=\"3\"]').options].map(o=>o.text)")].index(who, 1)); await pw.wait_for_timeout(400)
        await pw.click('#plans button.rb[data-n="1"]'); await pw.wait_for_timeout(600)
        await pl.click('#xferGet'); await pl.wait_for_timeout(900)
        nm = await pl.evaluate("()=>[...document.querySelectorAll('#sch .drv')].map(e=>e.value)")
        check(len(nm) > 2 and nm[2] == who, 'C Pitwallin kuskivalinta näkyy Plannerin haussa heti', str(nm[:4]))
        sp = await pl.evaluate("()=>ALL.some(x=>x.kind==='sp')")
        check(sp, 'C haettu suunnitelma näkyy taktiikkalistassa')
        await pl.evaluate("()=>{const x=ALL.find(t=>t.kind!=='sp');pick(x.key)}")
        await pl.click('#xferBtn'); await pl.wait_for_timeout(1000)
        ov = req('GET', f'/e/{K}/d/config/plan/cars/125/over') or {}
        check(ov.get('3', {}).get('d') == who and not any('t' in o for o in ov.values()), 'C uusi siirto: kuski säilyy, rengasvalinnat nollautuvat', json.dumps(ov))
        # D: harjoitus käynnissä → koko kisa
        now = time.time()
        req('PUT', f'/e/{K}/d/session', {'ts': now, 'remain': 1100, 'len': 1800, 'type': 'Practice', 'tod': 50400})
        await pw.wait_for_timeout(1000)
        rows = await pw.evaluate(ROWS)
        tot = sum(r['laps'] for r in rows)
        check(len(rows) >= 8 and 220 <= tot <= 240, 'D harjoituksen aikana suunnitelma kattaa koko kisan', f'{len(rows)} stinttiä, {tot} krs')
        for pg, e, n in ((pw, e1, 'Pitwall'), (pl, e2, 'Planner')):
            check(not e, f'A–D {n}: ei JS-virheitä', '; '.join(e[:2]))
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
        cal = await pw.evaluate("()=>{const c=pitCal();return{n:c.n,src:c.src,rate:carRate('54')}}")
        check(cal['n'] >= 2 and cal['rate'] != 2, 'E omat pitit yhdistyvät pysähdyksiin (tankkausnopeus mitataan)', json.dumps(cal))
        own = await pw.evaluate("()=>[...document.querySelectorAll('#pitSum tr.own')].map(r=>r.innerText).join(' / ')")
        check('54' in own and '~' not in own.split('54')[-1][:80], 'E oman auton tankkaus mitattuna, ei arvauksena', own[:120])
        await pw.click('[data-view="plan"]'); await pw.wait_for_timeout(500)
        rows = await pw.evaluate(ROWS)
        fut = [r for r in rows if r['laps'] and not r['last']]
        check(rows and all(r['laps'] >= 3 for r in rows if not r['last']), 'E ei lyhyitä välistinttejä', str([r['laps'] for r in rows]))
        await pw.evaluate("()=>document.getElementById('repBtn').click()"); await pw.wait_for_timeout(500)
        rep = await pw.inner_text('#repBody')
        check('24,7' in rep or '24.7' in rep, 'E kisaraportissa pitin tankkaus', rep[-200:].replace('\n', ' '))
        check(not e3, 'E Pitwall: ei JS-virheitä', '; '.join(e3[:2]))
        await b.close()
    print(f'\n{len(FAILS)} virhettä' if FAILS else '\nKaikki e2e-testit OK')
    sys.exit(1 if FAILS else 0)


if __name__ == '__main__':
    asyncio.run(main())
