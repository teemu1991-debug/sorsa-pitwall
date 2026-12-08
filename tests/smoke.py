"""Sorsa: savutestit jokaiselle näkymälle (GitHub Actions ja paikallisesti).

Käynnistää paikallisen palvelimen repon juuressa ja avaa jokaisen näkymän demotilassa Chromiumilla.
Tarkistaa, ettei sivulla ole JavaScript-virheitä ja että keskeiset osat piirtyvät.
Ajo: python tests/smoke.py   (vaatii: pip install playwright && python -m playwright install chromium)
"""
import asyncio, functools, http.server, os, py_compile, sys, threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8911
FAILS = []


def check(ok, name, info=""):
    print(("OK   " if ok else "FAIL ") + name + (f"  ({info})" if info else ""))
    if not ok:
        FAILS.append(name)


def serve():
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    h = functools.partial(Quiet, directory=ROOT)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


async def page(b, path, w=1440, h=900):
    pg = await b.new_page(viewport={"width": w, "height": h})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
    # ulkoiset fontit ja CDN eivät kuulu testiin
    await pg.route("**/*", lambda r: r.abort() if not r.request.url.startswith(f"http://127.0.0.1:{PORT}") else r.continue_())
    await pg.goto(f"http://127.0.0.1:{PORT}/{path}")
    await pg.wait_for_timeout(2500)
    return pg, errs


async def main():
    from playwright.async_api import async_playwright
    py_compile.compile(os.path.join(ROOT, "bridge", "sorsa_bridge.py"), doraise=True)
    check(True, "Bridge kääntyy (py_compile)")
    serve()
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for w, h in [(1440, 900), (390, 844)]:
            sz = f"{w}x{h}"
            pg, e = await page(b, "", w, h)
            await pg.evaluate("()=>document.getElementById('startDemo')?.click()")
            await pg.wait_for_timeout(2000)
            check(not e, f"Pitwall demo {sz}", "; ".join(e))
            check(await pg.evaluate("()=>document.body.innerText.includes('Okayama')"), f"Pitwall näyttää demokisan {sz}")
            ov = await pg.evaluate("()=>document.documentElement.scrollWidth-innerWidth")
            check(ov <= 2, f"Pitwall ei vaakavieritystä {sz}", f"{ov}px")
            await pg.close()
            for path, name in [("coach/", "Coach"), ("standings/", "Standings"), ("standings/?org=1", "Järjestäjän näyttö"),
                               ("driver/", "Kuskinäkymä"), ("driver/?auto=54&tv=1", "Kuskinäkymä TV"), ("driver/?auto=54&tv=1&nakyma=kentta", "Kuskinäkymä kenttä")]:
                pg, e = await page(b, path, w, h)
                check(not e, f"{name} {sz}", "; ".join(e))
                ov = await pg.evaluate("()=>document.documentElement.scrollWidth-innerWidth")
                check(ov <= 2, f"{name} ei vaakavieritystä {sz}", f"{ov}px")
                await pg.close()
        # Planner: taktiikat ja dynaaminen ohjelmointi laskevat
        pg, e = await page(b, "planner/")
        check(not [x for x in e if "WebSocket" not in x], "Planner latautuu", "; ".join(e))
        r = await pg.evaluate("""()=>{const s=document.getElementById('trk');s.value='okc';s.dispatchEvent(new Event('change'));calc();
            return {n:TACS.length,dp:TACS.some(x=>x.kind==='dp'),best:TACS[0].name,live:document.getElementById('o_dp').textContent}}""")
        check(r["n"] >= 2, "Planner laskee taktiikat", str(r["n"]))
        check(r["dp"], "Planner: DP-optimi mukana", r["best"])
        check(bool(r["live"]) and r["live"] != "–", "Planner: optimi loppukisaan", r["live"])
        await pg.close()
        # Coach: analyysinäkymä
        pg, e = await page(b, "coach/")
        await pg.evaluate("()=>document.getElementById('ta').click()")
        await pg.wait_for_timeout(500)
        check(not e, "Coach analyysi", "; ".join(e))
        check(await pg.evaluate("()=>document.querySelectorAll('#drv tr').length>1"), "Coach: kuskitaulukko piirtyy")
        await pg.close()
        await b.close()
    print(f"\n{len(FAILS)} virhettä" if FAILS else "\nKaikki testit OK")
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
