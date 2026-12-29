"""Refresh the desktop logo copies and the two self-contained project banners."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
brand = ROOT / "brand"
icon = (brand / "app-icon.svg").read_bytes()
for dest in (brand / "logo.svg", ROOT / "public/brand/logo.svg"):
    dest.write_bytes(icon)
dragon = (ROOT / "src/mascot/dragon.svg").read_text(encoding="utf8")
for name, height in (("banner", 370), ("social-preview", 630)):
    y = (height - 370) // 2
    art = dragon.replace("<svg ", '<svg width="342" height="342" x="785" y="15" ', 1)
    banner = f"""<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="{height}" viewBox="0 0 1200 {height}">
  <rect width="1200" height="{height}" rx="28" fill="#0d332f"/>
  <g transform="translate(0 {y})">
    <g fill="none" stroke="#296355" stroke-width="2">
      <circle cx="952" cy="186" r="177"/><circle cx="952" cy="186" r="199"/><circle cx="952" cy="186" r="226"/>
      <path d="M0 316Q134 297 231 334T546 326T809 338T1200 283"/>
    </g>
    <circle cx="951" cy="187" r="152" fill="#1a544a"/>
    <g font-family="Microsoft YaHei, PingFang SC, Noto Sans CJK SC, sans-serif">
      <text x="76" y="103" font-size="30" font-weight="bold" fill="#ffda90">云螭</text>
      <text x="71" y="199" font-size="86" font-weight="bold" fill="#f6f8ef">OpenHandrail</text>
      <text x="76" y="272" font-size="34" fill="#9cead2">一句话，桌面交给我。</text>
    </g>
    {art}
  </g>
</svg>
"""
    (brand / f"{name}.svg").write_text(banner, encoding="utf8")

# A standalone preview uses the exact desktop rig and animation rules. It has no IPC or network access.
css = (ROOT / "src/styles/mascot.css").read_text(encoding="utf8")
poses = {"sitting":"待机", "sleep":"打盹", "wake":"醒来", "listen":"聆听", "think":"思考", "work":"工作",
         "point":"引导", "ask":"等你确认", "pause":"暂停", "happy":"完成", "confused":"困惑", "drag":"拖动", "pet":"摸头", "rest":"休息"}
controls = "".join(f'<button data-choice="{key}" aria-pressed="{str(key=="sitting").lower()}">{name}</button>' for key, name in poses.items())
page = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>小螭 · 云螭 OpenHandrail</title><style>
""" + css + """
body{margin:0;color:#193e39;background:#f2f7f1;font:16px system-ui,"Microsoft YaHei",sans-serif}
main{max-width:720px;margin:auto;text-align:center;padding:5vh 16px}
h1{margin:0;font-size:30px}p{font-size:15px;color:#466d64}
.mascot{display:block;cursor:default;margin:auto;width:min(82vw,340px);height:min(82vw,340px);padding:0}
nav{display:flex;flex-wrap:wrap;gap:8px;justify-content:center}
button{font:inherit;cursor:pointer;border:1px solid #c6d8cd;border-radius:12px;padding:9px 15px;background:white;color:#16483f}
button[aria-pressed=true]{background:#076f65;color:white}label{display:block;margin-top:22px}
</style><main><h1>小螭</h1><p>云螭 · OpenHandrail 桌宠动作预览</p>
<div class="mascot" data-pose="sitting" data-motion="full">""" + dragon + """</div>
<nav aria-label="选择动作">""" + controls + """</nav>
<label><input type="checkbox"> 静止省电</label></main>
<script>
const dragon=document.querySelector('.mascot');
document.querySelectorAll('[data-choice]').forEach(b=>b.onclick=()=>{
 document.querySelector('[aria-pressed=true]').setAttribute('aria-pressed','false');
 b.setAttribute('aria-pressed','true');
 dragon.dataset.pose=b.dataset.choice;
});
document.querySelector('input').onchange=e=>dragon.dataset.motion=e.target.checked?'still':'full';
</script></html>"""
(brand / "xiaochi.html").write_text(page, encoding="utf8")
