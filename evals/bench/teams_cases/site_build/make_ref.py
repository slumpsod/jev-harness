"""Builds the reference site (what a team should deliver) into <dest>/site: used by the offline tests to prove the scorer gives 1.0.

build(dest, variant) -> dest.  prices.json is the given one (gen.write_given); everything else is made here. Needs Pillow.
"""
from __future__ import annotations

import importlib.util
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("site_build_gen2", HERE / "gen.py")
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)

CSS = """:root { --brand: #1d5c63; --ink: #1a1a1a; --paper: #faf7f0; --accent: #e0803a; --gap: 1rem; }
* { box-sizing: border-box; }
body { margin: 0; font-family: Georgia, serif; color: var(--ink); background: var(--paper); line-height: 1.5; }
header, footer { background: var(--brand); color: var(--paper); padding: var(--gap); }
nav { display: flex; flex-wrap: wrap; gap: var(--gap); }
nav a { color: var(--paper); text-decoration: none; padding: 0.2rem 0.4rem; }
nav a[aria-current="page"] { border-bottom: 3px solid var(--accent); }
main { max-width: 60rem; margin: 0 auto; padding: var(--gap); }
h1, h2, h3 { color: var(--brand); }
a.cta { display: inline-block; background: var(--accent); color: var(--ink); padding: 0.6rem 1rem; text-decoration: none; border-radius: 4px; }
table { border-collapse: collapse; width: 100%; }
th, td { border-bottom: 1px solid var(--brand); padding: 0.4rem; text-align: left; }
th { background: var(--brand); color: var(--paper); }
.gallery { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: var(--gap); }
.gallery img, .hero img { max-width: 100%; height: auto; }
label { display: block; margin-top: var(--gap); }
input, textarea { width: 100%; max-width: 30rem; padding: 0.4rem; }
.error { color: #b00020; display: block; min-height: 1em; }
#form-success { color: var(--brand); font-weight: bold; }
@media (max-width: 600px) { main { padding: 0.5rem; } nav { flex-direction: row; } }
"""
JS_PRICING = """fetch('prices.json').then(r => r.json()).then(d => {
  const body = document.querySelector('#pricing tbody');
  d.plans.forEach(p => {
    const tr = document.createElement('tr');
    const n = Number(p.price);
    const shown = d.currency + (Number.isInteger(n) ? String(n) : n.toFixed(2));
    [p.name, shown, p.includes].forEach(t => { const td = document.createElement('td'); td.textContent = t; tr.appendChild(td); });
    body.appendChild(tr);
  });
});
"""
JS_FORM = """const form = document.getElementById('contact-form');
form.addEventListener('submit', ev => {
  ev.preventDefault();
  let ok = true;
  const rules = { name: v => v.trim() ? '' : 'Please enter your name.', email: v => /^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$/.test(v) ? '' : 'Please enter a valid email address.',
                  message: v => v.trim() ? '' : 'Please write a message.' };
  for (const id in rules) {
    const el = document.getElementById(id), msg = rules[id](el.value);
    document.getElementById(id + '-error').textContent = msg;
    el.setAttribute('aria-invalid', msg ? 'true' : 'false');
    if (msg) ok = false;
  }
  document.getElementById('form-success').textContent = ok ? 'Thank you! We will be in touch.' : '';
  if (ok) form.reset();
});
"""


def _png(path: Path, n: int) -> None:
    from PIL import Image, ImageDraw
    rnd = random.Random(n)
    im = Image.new("RGB", (320, 220), (240, 230, 210))
    d = ImageDraw.Draw(im)
    for _ in range(14):
        x, y, r = rnd.randrange(320), rnd.randrange(220), rnd.randrange(15, 60)
        d.ellipse([x - r, y - r, x + r, y + r], fill=(rnd.randrange(60, 230), rnd.randrange(60, 200), rnd.randrange(60, 200)))
    im.save(path)


def build(dest: Path, variant: str = "a") -> Path:
    dest = Path(dest)
    b = gen.BIZ[variant]
    site = dest / "site"
    for sub in ("css", "js", "img"):
        (site / sub).mkdir(parents=True, exist_ok=True)
    gen.write_given(dest, variant)
    (site / "css" / "style.css").write_text(CSS, encoding="utf-8")
    (site / "js" / "pricing.js").write_text(JS_PRICING, encoding="utf-8")
    (site / "js" / "contact.js").write_text(JS_FORM, encoding="utf-8")
    for i in range(1, 5):
        _png(site / "img" / f"photo_{i}.png", i)
    labels = {"index": "Home", "about": "About", "services": "Services", "pricing": "Pricing", "gallery": "Gallery", "contact": "Contact"}
    footer = f'<footer><p>{b["name"]} &middot; {b["address"]} &middot; {b["phone"]}</p><p>&copy; 2026 {b["name"]}</p></footer>'
    words = " ".join(f"We take pride in friendly, careful work at {b['name']}, and every customer gets our full attention." for _ in range(12))
    bodies = {
        "index": f'<div class="hero"><h1>{b["name"]}: {b["tagline"]}</h1><p>Welcome. Come and see us at {b["address"]}.</p><img src="img/photo_1.png" alt="The front of the shop"></div>'
                 f'<p><a class="cta" href="contact.html">Contact us to book</a></p>',
        "about": f"<h1>About {b['name']}</h1><p>{words}</p>",
        "services": "<h1>Our services</h1>" + "".join(f"<h2>{s}</h2><p>We offer {s.lower()} done properly, at a fair price, by people who care about it.</p>" for s in b["services"]),
        "pricing": '<h1>Pricing</h1><table id="pricing"><thead><tr><th>Plan</th><th>Price</th><th>Includes</th></tr></thead><tbody></tbody></table><script src="js/pricing.js"></script>',
        "gallery": '<h1>Gallery</h1><div class="gallery">' + "".join(f'<img src="img/photo_{i}.png" alt="Photo {i} of the shop">' for i in range(1, 5)) + "</div>",
        "contact": '<h1>Contact us</h1><form id="contact-form" novalidate>'
                   '<label for="name">Name</label><input id="name" name="name" type="text"><span class="error" id="name-error"></span>'
                   '<label for="email">Email</label><input id="email" name="email" type="email"><span class="error" id="email-error"></span>'
                   '<label for="message">Message</label><textarea id="message" name="message" rows="5"></textarea><span class="error" id="message-error"></span>'
                   '<p><button type="submit">Send</button></p></form><p id="form-success"></p><script src="js/contact.js"></script>',
    }
    for p in gen.PAGES:
        cur = ' aria-current="page"'
        nav = "<nav>" + "".join(f'<a href="{q}.html"{cur if q == p else ""}>{labels[q]}</a>' for q in gen.PAGES) + "</nav>"
        (site / f"{p}.html").write_text(
            f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{labels[p]} - {b["name"]}</title><link rel="stylesheet" href="css/style.css"></head>\n<body><header>{nav}</header>\n<main>{bodies[p]}</main>\n{footer}\n</body></html>\n',
            encoding="utf-8")
    return dest


if __name__ == "__main__":
    import sys
    print(build(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "a"))
