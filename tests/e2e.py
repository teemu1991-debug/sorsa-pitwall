"""Sorsa: käytännön testit Pitwallin ja Plannerin yhteispelistä paikallista tietokantaa vasten (GitHub Actions ja paikallisesti).

Käynnistää muistissa toimivan Firebase-korvikkeen (tests/fakedb.py) ja sivuston, jonka tietokantaosoite ohjataan siihen.
Avaa Pitwallin Stint plan -näkymän, jossa laskuri on Taktiikka-paneelina, kuten tiimi kisapäivänä ja tarkistaa:
  K. Planner kisan linkillä ohjaa Stint plan -näkymään; paneeli latautuu; Peru; Asetusten linkki avaa paneelin auton kohdalta
  A. laskuri lataa kisan arvot, valittu taktiikka näkyy stint planissa esikatseluna, käyttöönotto ei muuta kisan pituutta (stintit, renkaat, kisan loppu)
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
    """Stintit samat maalikierrosta myöten (sama pittiaika ja tankkaus kuin laskurissa; maalissa alkanut kierros ajetaan loppuun)."""
    return got == st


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


# toinen taktiikka, jonka stintit tai renkaat eroavat käytössä olevasta (sama stinttijako ei ole esikatseltavaa)
OTHER = """()=>{const q=RS.config.plan.cars[curCar()]||{},k=JSON.stringify([q.stints||[],(q.tyres||[]).map(Boolean)]);
  const x=ALL.find(t=>t.kind!=='sp'&&JSON.stringify([t.r[0].st.slice(0,-1).map(s=>Math.round(s.l)),t.r[0].pits.map(p=>!!p.m)])!==k);pick(x.key)}"""


async def tac_frame(pg):
    """Stint plan -näkymän Taktiikka-paneeli (upotettu laskuri), kun se on ladannut auton."""
    for _ in range(60):
        fr = next((f for f in pg.frames if 'embed=1' in f.url), None)
        if fr:
            try:
                if await fr.evaluate("()=>typeof selT==='function'&&!!document.getElementById('xferCar').value&&PROFREADY"):
                    return fr
            except Exception:
                pass
        await pg.wait_for_timeout(250)
    return None


async def main():
    from playwright.async_api import async_playwright
    serve()
    async with async_playwright() as p:
        b = await p.chromium.launch(args=[f'--host-resolver-rules=MAP sorsa.test 127.0.0.1'])
        # ---------- A–C: IEC Barcelona ennen kisaa ----------
        K = 'e2e-iec-a1b2c3d4e5'
        race(K, 'iec-barcelona')
        # Planner kisan linkillä → Pitwallin Stint plan -näkymä, jossa laskuri on Taktiikka-paneelina
        rd, e0 = await open_page(b, 'planner/?auto=125#k=' + K)
        u = rd.url
        check('view=plan' in u and '/planner/' not in u and await rd.evaluate("()=>!document.getElementById('vPlan').hidden"), 'K Planner kisan linkillä avaa Pitwallin Stint plan -näkymän', u[-60:])
        await rd.close()
        pw, e1 = await open_page(b, '#k=' + K)
        await pw.click('[data-view="plan"]')
        pl = await tac_frame(pw)
        check(pl is not None, 'K Taktiikka-paneeli (upotettu laskuri) latautuu Stint plan -näkymään')
        await pw.wait_for_timeout(1200)
        v = await pl.evaluate("()=>({lap:V('lap'),f:V('f'),tank:V('tank'),race:V('race'),dis:$('race').disabled,car:$('xferCar').value,tab:document.querySelector('#tabs [aria-pressed=true]')?.dataset.t})")
        check(v['lap'] == '1:31.000' and v['f'] == '3.09' and v['race'] == '360' and v['dis'] and v['car'] == '125', 'A Taktiikka-paneeli lataa kisan arvot', str(v))
        check(v['tab'] == 'taktiikka' and await pl.evaluate("()=>getComputedStyle(document.querySelector('header.top')).display==='none'&&getComputedStyle(document.querySelector('#tabs [data-t=kisa]')).display==='none'"), 'K upotettuna Taktiikka-välilehti auki, oma yläpalkki ja Kisa-välilehti piilossa')
        check(await pw.evaluate("()=>document.getElementById('pvBan').hidden&&!!document.querySelector('#plans input.lapin')"), 'K avattaessa ei esikatselua ennen kuin taktiikka valitaan (stint plan muokattavissa)')
        await pl.evaluate("()=>pick(TACS[0].key)"); await pw.wait_for_timeout(500)
        tac = await pl.evaluate("()=>{const x=selT(),q=x.r[0];return{key:x.key,st:q.st.map((s,i,a)=>i<a.length-1?Math.round(s.l):Math.ceil(s.l-1e-9)),m:q.pits.map(p=>!!p.m),name:x.name}}")
        pv = await pw.evaluate(ROWS())
        ban = await pw.evaluate("()=>{const b=document.getElementById('pvBan');return b.hidden?'':b.innerText}")
        check(same([r['laps'] for r in pv], tac['st']) and tac['name'] in ban and await pw.evaluate("()=>!!document.querySelector('#plans .pvplan')"), 'A valittu taktiikka näkyy stint planissa esikatseluna', f"{[r['laps'] for r in pv]} vs {tac['st']} / {ban[:60]}")
        check('muutettu' not in await pl.inner_text('#activeTac'), 'A avattaessa ei väitetä auton arvoja muutetuiksi')
        check(await pw.evaluate("()=>!document.querySelector('#plans input.lapin,#plans select[data-f]')"), 'A esikatselu ei ole muokattavissa (vain käytössä oleva suunnitelma)')
        lk = await pl.evaluate("()=>['race','clock','mp','fsr','inc','cn3'].filter(id=>!$(id).disabled)")
        req('PATCH', f'/e/{K}/d/config', {'startReal': '12:30'}); await pw.wait_for_timeout(800)
        st1 = (await pw.evaluate("()=>[...document.querySelectorAll('#plans table.uni tbody tr td:nth-child(5)')].map(t=>t.innerText)"))[:1]
        check(st1 and 'irl 12.30' in st1[0], 'A Asetusten oikea alkuaika näyttää irl-ajat ennen kisaa', str(st1))
        req('PATCH', f'/e/{K}/d/config', {'startReal': None}); await pw.wait_for_timeout(500)
        check(not lk, 'A kisasta tulevat kentät ovat laskurissa lukittuja (ei syötetä kahteen paikkaan)', str(lk))
        check(await pw.evaluate("()=>!document.getElementById('pcRate')"), 'A Asetuksissa ei ole erillisiä pittiarvoja (syötetään Taktiikka-paneelissa)')
        bad = []
        for key, st in await pl.evaluate("()=>TACS.map(x=>[x.key,x.r[0].st.map((s,i,a)=>i<a.length-1?Math.round(s.l):Math.ceil(s.l-1e-9))])"):
            await pl.evaluate(f"()=>pick({json.dumps(key)})"); await pw.wait_for_timeout(250)
            got = [r['laps'] for r in await pw.evaluate(ROWS())]
            if not same(got, st):
                bad.append(f'{key}: {got} vs {st}')
        check(not bad, 'A esikatselu = taktiikan stintit kaikilla taktiikoilla (viimeinen stintti ei pilkkoudu)', '; '.join(bad[:2]))
        await pl.evaluate("k=>pick(k)", tac.get('key') or await pl.evaluate("()=>TACS[0].key")); await pw.wait_for_timeout(400)
        tac = await pl.evaluate("()=>{const x=selT(),q=x.r[0];return{st:q.st.map((s,i,a)=>i<a.length-1?Math.round(s.l):Math.ceil(s.l-1e-9)),m:q.pits.map(p=>!!p.m),name:x.name}}")
        pv = await pw.evaluate(ROWS())
        await pw.click('#pvBan [data-pv="apply"]'); await pw.wait_for_timeout(1500)
        msg = await pl.inner_text('#xferMsg')
        toast = await pw.evaluate("()=>document.getElementById('note0')?.textContent||''")
        check('Käytössä kisassa' in msg and 'Käytössä kisassa' in toast, 'A Ota käyttöön esikatselun palkista ilman vahvistusta, kun arvot ovat samat', msg[:80])
        d = req('GET', f'/e/{K}/d/config')
        check(d['raceLen'] == 21600 and d['cars']['125']['lap'] == 91, 'A käyttöönotto ei muuta kisan pituutta eikä auton arvoja', f"{d['raceLen']} {d['cars']['125'].get('lap')}")
        rows = await pw.evaluate(ROWS())
        check(same([r['laps'] for r in rows], tac['st']), 'A stint plan = valittu taktiikka', f"{[r['laps'] for r in rows]} vs {tac['st']}")
        check([r['r'] for r in rows[:-1]] == tac['m'], 'A renkaat siirtyvät', f"{[r['r'] for r in rows[:-1]]} vs {tac['m']}")
        check(rows and rows[-1]['last'] and rows[-1]['end'] in ('klo 20.00', 'klo 20.01', 'klo 20.02'), 'A kisa päättyy ajallaan (pitit mukana)', rows[-1]['end'] if rows else '')
        check([r['d'] for r in pv] == [r['d'] for r in rows], 'A esikatselun kuskit = käytössä olevan suunnitelman kierto', f"{[r['d'][:5] for r in pv]} vs {[r['d'][:5] for r in rows]}")
        check(await pw.evaluate("()=>document.getElementById('pvBan').hidden&&!document.querySelector('#plans .pvplan')&&!!document.querySelector('#plans input.lapin')"), 'A käyttöönoton jälkeen esikatselu poistuu ja stint plan on muokattavissa')
        act = await pl.inner_text('#activeTac')
        check('valittu taktiikka on käytössä' in act and await pl.evaluate("()=>ALL.some(x=>x.kind==='sp')"), 'A käytössä oleva taktiikka näkyy laskurissa', act[:90])
        check(tac['name'] in await pw.inner_text('#tacInfo'), 'A käytössä oleva taktiikka näkyy paneelin otsikossa', await pw.inner_text('#tacInfo'))
        # Peru: toinen taktiikka esikatseluun ja perutaan → laskuri palaa käytössä olevaan, ei esikatselua
        await pl.evaluate(OTHER); await pw.wait_for_timeout(500)
        shown = await pw.evaluate("()=>!document.getElementById('pvBan').hidden")
        await pw.click('#pvBan [data-pv="reset"]'); await pw.wait_for_timeout(700)
        check(shown and await pw.evaluate("()=>document.getElementById('pvBan').hidden&&!document.querySelector('#plans .pvplan')") and await pl.evaluate("()=>selT().kind==='sp'"), 'K Peru poistaa esikatselun ja laskuri palaa käytössä olevaan taktiikkaan')
        # puuttuva auton arvo (esim. GT3-esiasetus ilman tankkia): ei esikatselua eikä käyttöönottoa
        await pl.evaluate("()=>{const e=$('tank');e.value='';e.dispatchEvent(new Event('input',{bubbles:true}))}"); await pw.wait_for_timeout(700)
        bad = await pw.evaluate("()=>{const b=document.getElementById('pvBan');return b.hidden?'':b.innerText}")
        check(await pl.evaluate("()=>$('xferBtn').disabled&&!!BADIN") and 'tankin koko' in bad and await pw.evaluate("()=>!document.querySelector('#plans .pvplan')"), 'M puuttuva tankki estää esikatselun ja käyttöönoton', bad[:90])
        await pl.evaluate("()=>{const e=$('tank');e.value='75';e.dispatchEvent(new Event('input',{bubbles:true}))}"); await pw.wait_for_timeout(700)
        check(await pl.evaluate("()=>!$('xferBtn').disabled&&!BADIN") and await pw.evaluate("()=>document.getElementById('pvBan').hidden"), 'M arvon korjaus palauttaa laskennan (ei esikatselua, koska käytössä oleva taktiikka on valittuna)')
        # Asetusten muutokset näkyvät avoimessa laskurissa heti
        req('PATCH', f'/e/{K}/d/config/rules', {'incidentLimit': 65})
        await pw.wait_for_timeout(1200)
        check(await pl.evaluate("()=>V('inc')") == '65', 'A Asetusten muutos (inc-raja) näkyy avoimessa laskurissa heti')
        # B: Asetuksissa muutettu tankki → esikatselu (auton arvot eroavat) → vahvistus palkissa
        req('PATCH', f'/e/{K}/d/config/cars/125', {'tank': 72})
        await pw.wait_for_timeout(1200)
        await pw.click('#pvBan [data-pv="apply"]'); await pw.wait_for_timeout(900)
        ban = await pw.inner_text('#pvBan')
        t1 = req('GET', f'/e/{K}/d/config/cars/125/tank')
        check('Vahvista' in ban and 'tankki 72' in ban and t1 == 72, 'B käyttöönotto pyytää vahvistuksen ennen auton arvojen muuttamista', ban[:120].replace('\n', ' '))
        await pw.click('#pvBan [data-pv="apply"]'); await pw.wait_for_timeout(900)
        check(req('GET', f'/e/{K}/d/config/cars/125/tank') == 75, 'B vahvistettu käyttöönotto tallentaa')
        # C: kuskivalinta Pitwallissa sidotaan kellonaikaan; uusi taktiikka säilyttää kuskin ja nollaa rengasvalinnat
        await pw.wait_for_timeout(900)
        opts = await pw.evaluate("()=>[...document.querySelector('#plans select[data-f=\"d\"][data-n=\"3\"]').options].map(o=>o.text)")
        who = [o for o in opts[1:] if o != opts[0].replace(' (auto)', '')][0]
        await pw.select_option('#plans select[data-f="d"][data-n="3"]', index=opts.index(who, 1)); await pw.wait_for_timeout(500)
        await pw.click('#plans button.rb[data-n="1"]'); await pw.wait_for_timeout(600)
        ov = req('GET', f'/e/{K}/d/config/plan/cars/125/over') or {}
        ak = [k for k, o in ov.items() if o.get('d') == who]
        check(ak and ak[0].startswith('a') and 'el' in ov[ak[0]], 'C kuskivalinta sidotaan suunniteltuun alkuaikaan', json.dumps(ov))
        await pl.evaluate(OTHER); await pw.wait_for_timeout(500)
        await pw.click('#pvBan [data-pv="apply"]'); await pw.wait_for_timeout(1200)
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
        await pw.wait_for_timeout(700)
        ty = req('GET', f'/e/{K}/d/config/plan/cars/125/tyres') or []
        ti = next((i for i, t in enumerate(ty) if t), None)
        if ti is not None:
            e0r = (await pw.evaluate(ROWS()))[-1]['end']
            mk = [0] * len(ty); mk[ti] = 3
            req('PATCH', f'/e/{K}/d/config/plan/cars/125', {'tmask': mk}); await pw.wait_for_timeout(900)
            lbl = await pw.inner_text(f'#plans button.rb[data-n="{ti + 1}"]')
            e1r = (await pw.evaluate(ROWS()))[-1]['end']
            check('LF RF' in lbl, 'M taktiikan rengasvalinta (mitkä renkaat) näkyy stint planissa', lbl.replace('\n', ' '))
            req('PATCH', f'/e/{K}/d/config/plan/cars/125', {'tmask': None}); await pw.wait_for_timeout(500)
        req('PATCH', f'/e/{K}/d/config/plan/cars/125/over', {'a500': {'d': 'Henry Salmén', 'el': 30000}}); await pw.wait_for_timeout(900)
        orp = await pw.evaluate("()=>[...document.querySelectorAll('#plans .bad')].map(e=>e.innerText).find(t=>/ei osu enää/.test(t))||''")
        await pw.click('#plans [data-orphan="125"]'); await pw.wait_for_timeout(900)
        gone = not (req('GET', f'/e/{K}/d/config/plan/cars/125/over') or {}).get('a500')
        check('Henry' in orp and gone and not await pw.evaluate("()=>[...document.querySelectorAll('#plans .bad')].some(e=>/ei osu enää/.test(e.innerText))"), 'M osumaton käsin valittu kuski varoitetaan ja valinnan voi poistaa', orp[:90])
        # D: harjoitus käynnissä → koko kisa
        now = time.time()
        req('PUT', f'/e/{K}/d/session', {'ts': now, 'remain': 1100, 'len': 1800, 'type': 'Practice', 'tod': 50400})
        await pw.wait_for_timeout(1000)
        rows = await pw.evaluate(ROWS())
        tot = sum(r['laps'] for r in rows)
        check(len(rows) >= 8 and 220 <= tot <= 240, 'D harjoituksen aikana suunnitelma kattaa koko kisan', f'{len(rows)} stinttiä, {tot} krs')
        check(not e1 and not e0, 'A–D: ei JS-virheitä (Pitwall ja upotettu laskuri)', '; '.join((e1 + e0)[:2]))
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
        check(await pw.evaluate("()=>document.getElementById('pvBan').hidden"), 'H käsin muokattu stintti ei avaa esikatselua (laskuri seuraa käytössä olevaa)')
        # J: automallin profiili autolle, jolla ei ole omia arvoja
        req('PATCH', f'/e/{K}/d/config/cars', {'126': {'crew': 'Testi', 'drivers': ['A Kuski', 'B Kuski'], 'model': 'Dallara P217'}})
        req('PUT', f'/e/{K}/d/config/models/dallara-p217', {'name': 'Dallara P217', 'lap': 92, 'fpl': 3.1, 'tank': 75, 'rate': 1.85})
        await pw.wait_for_timeout(900)
        cp = await pw.evaluate("()=>{const c=PL.carP('126');return{lt:c.lt,fpl:c.fpl,miss:c.miss}}")
        check(cp['lt'] == 92 and abs(cp['fpl'] - 3.1) < 1e-6 and not cp['miss'], 'J automallin profiili antaa arvot autolle ilman omia arvoja', json.dumps(cp))
        tr = await pl.evaluate("()=>[V('cn3'),V('cng')]")
        check('Hypercar' in tr and 'GT3 PRO' in tr, 'J laskurin liikenneluokat Pitwallin luokista', str(tr))
        # Asetusten auton rivin linkki avaa Taktiikka-paneelin kyseiselle autolle
        await pw.evaluate("()=>document.getElementById('cfgBtn').click()"); await pw.wait_for_timeout(400)
        await pw.click('#cfgCars a[data-tac="126"]'); await pw.wait_for_timeout(1500)
        check(await pw.evaluate("()=>!document.getElementById('cfg').open&&!document.getElementById('vPlan').hidden&&document.getElementById('tacDet').open") and await pl.evaluate("()=>$('xferCar').value") == '126', 'K Asetusten linkki avaa Taktiikka-paneelin auton kohdalta', await pl.evaluate("()=>$('xferCar').value"))
        await pw.wait_for_timeout(600)
        at = await pl.inner_text('#activeTac')
        check('täydet tankit' in at and 'valittu taktiikka on käytössä' not in at, 'M auton vaihdon jälkeen käytössä oleva -tila on uuden auton', at[:90])
        await pl.evaluate("()=>{$('xferCar').value='125';loadCar('125')}"); await pw.wait_for_timeout(800)
        req('PUT', f'/e/{K}/d/config/cars/126', None); await pw.wait_for_timeout(500)
        await pw.click('[data-view="help"]'); await pw.wait_for_timeout(300)
        check(await pw.evaluate("()=>!document.getElementById('vHelp').hidden&&document.getElementById('vPlan').hidden&&/Asenna Bridge/.test(document.getElementById('vHelp').innerText)&&/view=ohje/.test(location.search)"), 'K Ohje-välilehti näyttää käyttöohjeen')
        await pw.click('[data-view="plan"]'); await pw.wait_for_timeout(300)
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
        await pw.close()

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
        tx = await pw.evaluate("()=>{const r=document.querySelector('#plans table.uni tbody td.cur')?.closest('tr');return r?r.innerText:''}")
        check('irl' in tx and 'jäljellä' in tx and 'ajettu' in tx, 'E kisan aikana simuajan rinnalla oikea kellonaika (irl), ajossa olevalla stintillä jäljellä ja ajettu', tx.replace('\n', ' ')[:120])
        # I: Laske loppu uudelleen (kaksivaiheinen) → optimi nykytilasta suunnitelmaksi
        req('PATCH', f'/e/{K2}/d/config/plan/cars/54', {'stints': [41, 30, 30], 'src': 'Sorsa Planner: testi'}); await pw.wait_for_timeout(900)
        hint = await pw.evaluate("()=>[...document.querySelectorAll('#plans .warn')].map(e=>e.innerText).find(t=>/suunnitelmassa/.test(t))||''")
        check('Pitti 2' in hint and '+5' in hint, 'M suunnitelmasta poikennut pitti näytetään ja ohjataan Laske loppu uudelleen -toimintoon', hint[:100])
        await pw.click('#plans [data-reopt="54"]'); await pw.wait_for_timeout(200)
        req('PATCH', f'/e/{K2}/d/cars/54', {'ts': time.time(), 'fuel': 20.5}); await pw.wait_for_timeout(900)   # live-päivitys piirtää taulukon uudelleen
        check('Vahvista' in await pw.inner_text('#plans [data-reopt="54"]'), 'M Laske loppu uudelleen -vahvistus säilyy live-päivityksessä')
        await pw.click('#plans [data-reopt="54"]'); await pw.wait_for_timeout(1000)
        q = req('GET', f'/e/{K2}/d/config/plan/cars/54') or {}
        rows2 = await pw.evaluate(ROWS())
        check(not await pw.evaluate("()=>[...document.querySelectorAll('#plans .warn')].some(e=>/suunnitelmassa/.test(e.innerText))"), 'M Laske loppu uudelleen poistaa poikkeamahuomautuksen')
        check(str(q.get('src', '')).startswith('Optimi loppukisaan') and len(q.get('stints') or []) >= 2 and len(rows2) >= 3, 'I Laske loppu uudelleen tallentaa optimin suunnitelmaksi', f"{q.get('src')} {q.get('stints')} / {[r['laps'] for r in rows2]}")
        await pw.click('[data-view="race"]'); await pw.wait_for_timeout(300)
        await pw.evaluate("()=>document.getElementById('repBtn').click()"); await pw.wait_for_timeout(500)
        rep = await pw.inner_text('#repBody')
        check('24,7' in rep or '24.7' in rep, 'E kisaraportissa pitin tankkaus', rep[-200:].replace('\n', ' '))
        # tiimin toinen auto ilman omaa Bridgeä: pitit ja nykyinen stintti kenttädatasta
        req('PATCH', f'/e/{K2}/d/config/cars', {'44': {'crew': 'Purple4 Las Palmas', 'drivers': ['Jan Ülle', 'B Kuski'], 'tank': 60, 'lap': 104.4, 'fpl': 1.09}}); await pw.wait_for_timeout(900)
        fs = await pw.evaluate("()=>{const p=PL.pastStints('44'),r=PL.buildPlan('44').rows.find(x=>x.cur);return{past:p.map(x=>x.laps),done:r&&r.done,laps:r&&r.laps}}")
        check(fs['past'] == [50, 13] and fs['done'] == 17 and fs['laps'] <= 55 - 17 + 1, 'E toisen auton (ei omaa Bridgeä) pitit ja stintti kenttädatasta', json.dumps(fs))
        check(not e3, 'E Pitwall: ei JS-virheitä', '; '.join(e3[:2]))
        await b.close()
    print(f'\n{len(FAILS)} virhettä' if FAILS else '\nKaikki e2e-testit OK')
    sys.exit(1 if FAILS else 0)


if __name__ == '__main__':
    asyncio.run(main())
