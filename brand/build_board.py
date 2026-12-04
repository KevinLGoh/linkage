"""Writes the presentation board to brand/kit/board.html from the exported kit."""
from build_kit import BLUE, INK, KIT, PAPER

art = lambda name: (KIT / "svg" / f"linkage-{name}.svg").read_text()
icon = lambda name: (KIT / "icons" / f"{name}.svg").read_text()
sw = "".join(f'<div class="sw" style="background:{h};color:{c}"><b>{n}</b>{h}</div>' for n, h, c in (
    ("Ink", INK, PAPER), ("Paper", PAPER, INK), ("Blue", BLUE, INK)))

(KIT / "board.html").write_text(f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Linkage logo board</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#fff;color:{INK};font:15px/1.5 system-ui}}svg{{display:block;width:100%;height:auto}}
section{{max-width:1120px;margin:auto;padding:44px 28px;border-bottom:1px solid #e5e2ea}}h2{{font-size:19px;margin:0 0 6px}}p{{max-width:65ch;margin:0 0 22px}}
.g{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:18px}}.c{{border:1px solid #e5e2ea;min-height:220px;display:grid;place-items:center;padding:30px;min-width:0}}
.d{{background:{INK};color:{PAPER};border-color:{INK}}}.v{{background:{BLUE}}}.w70{{width:70%}}.w45{{width:45%}}.w30{{width:30%}}
.sw{{padding:20px;min-height:110px;font-family:ui-monospace,monospace;border:1px solid #e5e2ea}}.sw b{{display:block;font-family:system-ui}}
.row{{display:flex;gap:26px;align-items:end;flex-wrap:wrap}}small{{display:block;color:#6b6674;margin-top:8px}}.m{{padding:0;overflow:hidden;place-items:stretch;align-items:start}}
.top{{display:flex;align-items:center;gap:14px;padding:14px 18px;background:#0f0f11;width:100%}}.top .b{{width:132px}}.srch{{margin-left:auto;border:1px solid #34313c;border-radius:8px;padding:6px 14px;color:#8d8796;font-size:13px}}
.graph{{background:#0f0f11;height:100%;min-height:200px}}.tabs{{background:#dfdce4;padding:10px 10px 0;width:100%}}.tab{{background:#fff;border-radius:8px 8px 0 0;padding:9px 14px;display:inline-flex;gap:9px;align-items:center;font-size:13px}}.tab i{{width:16px;height:16px;flex:none}}
.read,.term,.paper{{padding:26px;width:100%}}.term{{background:#101014;color:#d8d4de;font:13px/1.6 ui-monospace,monospace;height:100%;overflow-wrap:anywhere}}pre{{margin:0;white-space:pre-wrap}}
</style>
<section><div class="w70" style="margin:30px auto">{art("horizontal-colour")}</div></section>
<section><h2>The idea</h2><p>A web of company links whose spokes differ in length, each as long as its link has been known. The lengths are illustrative and don't come from the graph.</p>
<div class="g"><div class="c"><div class="w45">{art("symbol-colour")}</div></div><div class="c d"><div class="w45">{art("symbol-reversed")}</div></div><div class="c"><div class="w45">{art("symbol-black")}</div></div><div class="c v"><div class="w45">{art("symbol-white")}</div></div></div></section>
<section><h2>Lockups</h2><div class="g"><div class="c"><div class="w70">{art("horizontal-colour")}</div></div><div class="c d"><div class="w70">{art("horizontal-reversed")}</div></div><div class="c"><div class="w45">{art("stacked-colour")}</div></div><div class="c d"><div class="w45">{art("stacked-reversed")}</div></div></div></section>
<section><h2>Small sizes</h2><p>Below 32 px, use the small cut. It has five spokes and one ring. At 16 px, the favicon only, it reads as a small star.</p><div class="row">
{"".join(f'<div style="width:{p}px">{art("symbol-colour" if p >= 32 else "symbol-small-colour")}</div>' for p in (96, 64, 48, 32, 24))}
<div style="width:96px">{icon("app-icon")}</div><div style="width:48px">{icon("favicon")}</div><div style="width:16px">{icon("favicon")}</div></div></section>
<section><h2>Colour</h2><div class="g">{sw}</div></section>
<section><h2>In use</h2><p>Mockups only.</p><div class="g">
<div><div class="c m d"><div class="top"><div class="b">{art("horizontal-reversed")}</div><span class="srch">Search companies</span></div><svg class="graph" viewBox="0 0 400 150"><g stroke="#4d4763" fill="none"><path d="M90 80L180 45L260 95L330 50M180 45L215 125L260 95M90 80L215 125"/></g><g fill="{BLUE}"><circle cx="90" cy="80" r="7"/><circle cx="180" cy="45" r="10"/><circle cx="260" cy="95" r="8"/><circle cx="330" cy="50" r="5"/><circle cx="215" cy="125" r="6"/></g></svg></div><small>Viewer top bar</small></div>
<div><div class="c m"><div class="tabs"><span class="tab"><i>{icon("favicon")}</i>Linkage</span></div><div class="read">Browser tab with the 16 px favicon.</div></div><small>Browser tab</small></div>
<div><div class="c m"><div class="read"><div style="width:190px;margin-bottom:16px">{art("horizontal-colour")}</div>A point-in-time network of company relationships, built from SEC filings.</div></div><small>README header</small></div>
<div><div class="c m d"><div class="term"><div style="width:64px;margin-bottom:14px">{art("symbol-white")}</div><pre>$ linkage --as-of &lt;date&gt;</pre></div></div><small>Terminal (made-up command)</small></div>
<div><div class="c m"><div class="paper"><div style="width:140px;margin-bottom:60px">{art("horizontal-black")}</div><b style="font:24px/1.25 Georgia,serif">Do disclosed company links predict industry returns?</b></div></div><small>Working paper cover, one colour</small></div>
<div><div class="c v"><div class="w30">{art("symbol-white")}</div></div><small>Sticker</small></div></div></section></html>
""")
