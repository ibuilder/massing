"""Open every page in Chrome on a desktop and a phone, load all three IFC files and all 14 sheets, and fail on any error."""
import functools, http.server, json, sys, threading, base64, pathlib
from playwright.sync_api import sync_playwright
class Q(http.server.SimpleHTTPRequestHandler):
    def log_message(s, *a): pass
h = http.server.ThreadingHTTPServer(("127.0.0.1", 8124), functools.partial(Q, directory="docs")); threading.Thread(target=h.serve_forever, daemon=True).start(); U = "http://127.0.0.1:8124/"; bad = []; shots = pathlib.Path("/tmp/shots"); shots.mkdir(exist_ok=True)
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox"])
    for name, w, hh in (("desktop", 1280, 900), ("phone", 390, 844)):
        c = b.new_context(viewport=dict(width=w, height=hh)); g = c.new_page(); g.route("**/fonts.g*/**", lambda r: r.abort())
        g.on("pageerror", lambda e: bad.append(str(e))); g.on("console", lambda m: m.type == "error" and "ERR_FAILED" not in m.text and bad.append(m.text)); g.on("response", lambda r: r.status >= 400 and bad.append(f"{r.status} {r.url}"))
        wide = lambda: g.evaluate("document.documentElement.scrollWidth") > w and bad.append(f"{name} {g.url} is too wide")
        g.goto(U); g.wait_for_function("!document.getElementById('load')", timeout=60000); g.wait_for_timeout(1200); g.screenshot(path=shots/f"{name}-home.png"); wide()
        if name == "desktop": g.set_viewport_size(dict(width=1180, height=1100)); g.wait_for_timeout(900); g.locator("#stage").screenshot(path=shots/"cover.jpg", type="jpeg", quality=88); g.set_viewport_size(dict(width=w, height=hh))
        for v in ("sub", "sta", "both"): g.click(f"[data-v={v}]"); g.wait_for_timeout(300)
        g.click("[data-v=sub]"); g.click("#cut"); g.wait_for_timeout(900); g.screenshot(path=shots/f"{name}-cut.png")
        for t in ("Protection", "Power", "Escape"): g.locator("#sys button", has_text=t).click(); g.wait_for_timeout(200)
        x = g.locator("#stage canvas").bounding_box(); g.mouse.click(x["x"]+x["width"]/2, x["y"]+x["height"]/2); g.locator("#phase").fill("3"); g.wait_for_timeout(200)
        g.goto(U + "models.html"); want = {}
        for f in ("ondine-submarine", "benthos-station", "station-with-submarine-docked"):
            g.click(f"[data-f={f}]") if f != "ondine-submarine" else None; g.wait_for_function(f"document.getElementById('say').textContent.startsWith('{f}.ifc: ')", timeout=90000); want[f] = int(g.evaluate("document.body.dataset.parts")); g.wait_for_timeout(300); g.screenshot(path=shots/f"{name}-{f}.png")
        wide(); import re
        for f, n in want.items():
            k = len(re.findall(r"=IFC(?:TANK|MEMBER|WINDOW|DOOR|SLAB|PLATE|COVERING|FURNITURE|BUILDINGELEMENTPROXY|FAN|SENSOR|COLUMN|FOOTING|BEAM|LIGHTFIXTURE|HEATEXCHANGER|CABLESEGMENT|PIPESEGMENT|UNITARYEQUIPMENT|TRANSFORMER|ELECTRIC[A-Z]+|ENERGYCONVERSIONDEVICE|COMMUNICATIONSAPPLIANCE|GEOGRAPHICELEMENT)\(", open(f"docs/ifc/{f}.ifc").read()))
            if n != k: bad.append(f"{f}: page shows {n} of {k} parts")
        g.set_input_files("#file", "docs/ifc/ondine-submarine.ifc"); g.wait_for_function("document.getElementById('say').textContent.startsWith('ondine-submarine.ifc: ')", timeout=60000)
        g.goto(U + "drawings.html"); L = json.load(open("docs/drawings/index.json"))
        for i, s in enumerate(L):
            g.wait_for_function(f"document.body.dataset.ready=='{s['no']}'", timeout=20000); i == 1 and g.screenshot(path=shots/f"{name}-drawing.png")
            ink = g.evaluate("(()=>{const c=document.getElementById('c'),d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;let n=0;for(let i=0;i<d.length;i+=40)n+=d[i]<200;return n})()"); ink < 100 and bad.append(s["no"] + " is blank"); g.click("#b")
        g.click("#i"); g.click("#i"); g.wait_for_timeout(300); wide(); c.close(); print(name, want, len(L), "sheets")
    b.close()
print("\n".join(sorted(set(bad))) or "no errors"); sys.exit(bool(bad))
