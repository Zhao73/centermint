#!/usr/bin/env python3
"""Generate the CenterMint site (GitHub Pages, static).

    python3 tools/build.py

What it writes:
  - index.html and <lang>/index.html for 11 languages, from tools/templates/home.html
    plus tools/content/<lang>.json (page copy, SEO fields, JSON-LD) and tools/content/ui.json
    (interface strings added in the 2026-09 redesign).
  - guides/**/index.html, calculator pages: the article content lives in tools/src/pages/
    (edit it there); this script wraps it in the new header/footer and stylesheet.
  - guides/centering-standards/ in en, ja, de, fr, es, it from tools/content/standards.json (one table of the PSA, BGS
    and CGC figures for every language) and tools/templates/src_standards.html.
  - sitemap.xml (lastmod = today only for pages whose HTML changed in this run) and llms-full.txt (generated facts;
    llms.txt stays hand-written).
  - RELEASES below: copy for unreleased app versions lives in tools/content/drafts/<version>/ and is merged in only
    when switched on.
Needs: Python 3.10+, jinja2, beautifulsoup4, segno.
Assets are built separately: tools/make_assets.py, tools/import_shots.py, tools/render_og.py,
tools/p5-video/ (see its README).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path

import segno
from bs4 import BeautifulSoup, Tag
from bs4.dammit import EntitySubstitution
from bs4.formatter import HTMLFormatter
from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
BASE = "https://centermint.app/"
LANGS = ["en", "zh-Hans", "zh-Hant", "ja", "ko", "vi", "de", "fr", "es", "it", "pt-BR"]
NAMES = {"en": "English", "zh-Hans": "简体中文", "zh-Hant": "繁體中文", "ja": "日本語", "ko": "한국어",
         "vi": "Tiếng Việt", "de": "Deutsch", "fr": "Français", "es": "Español", "it": "Italiano", "pt-BR": "Português"}
OG_LOCALES = {"en": "en_US", "zh-Hans": "zh_CN", "zh-Hant": "zh_TW", "ja": "ja_JP", "ko": "ko_KR", "vi": "vi_VN",
              "de": "de_DE", "fr": "fr_FR", "es": "es_ES", "it": "it_IT", "pt-BR": "pt_BR"}
# The app itself is localized in these six languages; other pages show the English screenshots.
SHOT_LANGS = {"en", "ja", "zh-Hans", "zh-Hant", "ko", "vi", "de", "fr", "es", "it", "pt-BR"}
SHOTS = ["result", "guide", "value", "closeups", "ledger", "share", "prices", "styles"]
TODAY = dt.date.today().isoformat()

env = Environment(loader=FileSystemLoader(TOOLS / "templates"), autoescape=True, trim_blocks=False)


def sample_card() -> dict:
    """Geometry of the real sample card from the measured scan (tools/make_real_card.py); ratios from the app (charizard-app.json).

    Overlays use a card that is 1040 units wide, so line widths, labels and marks keep one scale in CSS.
    """
    m = json.loads((TOOLS / "src/art/real/charizard-measure.json").read_text())
    w, h = m["size"]
    b = m["border_px"]
    k = 1040 / w
    vw, vh = 1040, round(h * k, 1)
    edge = round(0.2 * w * k, 1)                 # close-up square: 20 % of the card width (make_real_card.py)
    span = round((0.2 * w + 0.16 * w) * k, 1)     # edge close-ups also reach 16 % of the width into the mat
    app = json.loads((TOOLS / "src/art/real/charizard-app.json").read_text())
    lr, tb = app["lr"], app["tb"]           # the app's own reading, so the page matches the App screenshots
    card = dict(
        tex_w=w, tex_h=h, vw=vw, vh=vh,
        l=round(b["l"] * k, 1), r=round((w - b["r"]) * k, 1), t=round(b["t"] * k, 1), b=round((h - b["b"]) * k, 1),
        lr=f"{lr[0]:.1f} / {lr[1]:.1f}", tb=f"{tb[0]:.1f} / {tb[1]:.1f}",
        lr_a=f"{lr[0]:.1f}", lr_b=f"{lr[1]:.1f}", tb_a=f"{tb[0]:.1f}", tb_b=f"{tb[1]:.1f}",
        # PSA 10 front reference gauge: 50/50 at x=10, 55/45 at x=130, 60/40 at x=250.
        gauge_x=round(10 + (max(lr[0], lr[1]) - 50) * 24, 1),
        within=max(lr[0], lr[1]) <= 55 and max(tb[0], tb[1]) <= 55,
        close=[(0, 0, edge, edge), ((vw - span) / 2, 0, span, edge), (vw - edge, 0, edge, edge),
               (0, (vh - span) / 2, edge, span), (vw - edge, (vh - span) / 2, edge, span),
               (0, vh - edge, edge, edge), ((vw - span) / 2, vh - edge, span, edge), (vw - edge, vh - edge, edge, edge)],
    )
    # For the WebGL stage: the same lines in texture pixels.
    card["json"] = json.dumps({"w": w, "h": h, "l": b["l"], "r": w - b["r"], "t": b["t"], "b": h - b["b"], "lr": lr, "tb": tb,
                               "close": [[round(x / k), round(y / k), round(cw / k), round(ch / k)] for x, y, cw, ch in card["close"]]})
    assert card["within"], "the sample card must sit inside the PSA 10 front reference the page claims"
    return card


CARD = sample_card()


def page_url(lang: str) -> str:
    return BASE if lang == "en" else f"{BASE}{lang}/"


# Pages whose HTML changed in this run. Only these get a new <lastmod> in sitemap.xml: stamping every page with the
# build date on each deploy tells crawlers that nothing is ever stable, and Google then ignores lastmod.
CHANGED: set[str] = set()


def write_page(out: Path, html: str) -> None:
    if not out.exists() or out.read_text(encoding="utf-8") != html:
        out.write_text(html, encoding="utf-8")
        rel = out.parent.relative_to(ROOT)
        CHANGED.add(BASE if str(rel) == "." else f"{BASE}{rel}/")


def version(path: str) -> str:
    p = ROOT / path
    return hashlib.md5(p.read_bytes()).hexdigest()[:8] if p.exists() else "0"


def badge_width(lang: str) -> str:
    svg = (ROOT / f"assets/badges/app-store-{lang}.svg").read_text()
    width = float(re.search(r'width="([\d.]+)"', svg).group(1))
    return f"{width:.2f}".rstrip("0").rstrip(".")


def qr_svg(url: str, label: str) -> Markup:
    raw = segno.make(url, error="m").svg_inline(scale=1, border=2, dark="#14161A")
    size = re.search(r'width="(\d+)"', raw).group(1)
    raw = re.sub(r'<svg width="\d+" height="\d+" class="segno">',
                 f'<svg viewBox="0 0 {size} {size}" role="img" aria-label="{label}" shape-rendering="crispEdges">'
                 f'<rect width="{size}" height="{size}" fill="#fff"/>', raw)
    return Markup(raw)


def verification_meta(raw: str) -> Markup:
    """Search-console verification tags, re-emitted as plain void <meta> elements."""
    tag = BeautifulSoup(raw, "html.parser").meta
    return Markup('<meta name="{}" content="{}">').format(tag["name"], tag["content"])


def markup_tree(value):
    """Page copy in content/<lang>.json is already HTML (entities escaped), so mark it safe."""
    if isinstance(value, str):
        return Markup(value)
    if isinstance(value, list):
        return [markup_tree(v) for v in value]
    if isinstance(value, dict):
        return {k: markup_tree(v) for k, v in value.items()}
    return value


# Screenshots that show a card. The first App Store set (raw-v3) used a drawn sample card; the site only shows
# real cards, so for these a raw-v3 image is replaced by the English raw-site one until the language's own arrives.
CARD_SHOTS = {"result", "guide", "closeups", "share"}


def shots_for(lang: str) -> dict:
    src_lang = lang if lang in SHOT_LANGS else "en"
    manifest_path = ROOT / "assets/shots/sources.json"
    sources = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    out = {}
    for name in SHOTS:
        for cand in (src_lang, "en"):
            p = ROOT / f"assets/shots/{cand}/{name}.webp"
            if not p.exists() or (name in CARD_SHOTS and sources.get(f"{cand}/{name}") != "raw-site"):
                continue
            out[name] = {"path": f"assets/shots/{cand}/{name}.webp", "real": True}
            break
        else:
            out[name] = {"path": "assets/shots/placeholder.webp", "real": False}
    return out


def jsonld_blocks(content: dict, shots: dict) -> list[Markup]:
    blocks = []
    for block in content["jsonld"]:
        block = json.loads(json.dumps(block))
        if block.get("@type") == "MobileApplication":
            block["image"] = f"{BASE}assets/img/og.png"
            real = [f"{BASE}{s['path']}" for s in shots.values() if s["real"]]
            if real:
                block["screenshot"] = real
        text = json.dumps(block, ensure_ascii=False, separators=(", ", ": "))
        blocks.append(Markup(text.replace("</", "<\\/")))
    return blocks


def worth_guide_url(lang: str) -> str:
    if lang in ("ja", "zh-Hans"):
        return f"{BASE}{lang}/guides/worth-grading/"
    if lang == "zh-Hant":
        return f"{BASE}zh-Hans/guides/worth-grading/"
    return f"{BASE}guides/worth-grading/"


# ---------------------------------------------------------------- section pages and navigation
SECTIONS = ["features", "pricing", "guides", "faq"]
HOME_FAQ = [0, 1, 3, 7]          # the FAQ items the home page keeps (sleeves, accuracy, PSA 10, Free vs Pro); item 2 (mm) was inserted in 1.11


def prefix(lang: str) -> str:
    return "" if lang == "en" else f"{lang}/"


def section_url(lang: str, key: str) -> str:
    return f"{BASE}{prefix(lang)}{key}/"


def tabs_for(lang: str, ui: dict) -> list[dict]:
    return [{"key": k, "href": section_url(lang, k), "text": ui["site"]["nav"][k]} for k in SECTIONS]


# CenterMint Pro prices as the App Store shows them (read from App Store Connect; new prices take effect 2026-10-30,
# existing subscribers keep theirs). Monthly and yearly auto-renewing subscriptions only; the yearly plan starts with a
# 1-week free trial. There is no lifetime purchase.
PRICES = {
    "US": ("USD", "4.99", "29.99"), "GB": ("GBP", "4.99", "29.99"), "CA": ("CAD", "6.99", "39.99"), "AU": ("AUD", "7.99", "49.99"),
    "JP": ("JPY", "800", "5000"), "CN": ("CNY", "38", "198"), "TW": ("TWD", "150", "990"), "HK": ("HKD", "38", "228"),
    "KR": ("KRW", "7700", "49000"), "VN": ("VND", "149000", "999000"), "EU": ("EUR", "5.99", "34.99"),
    "MX": ("MXN", "99", "599"), "BR": ("BRL", "29.90", "199.90"),
}
EU_COUNTRIES = ["DE", "FR", "ES", "IT"]   # same euro price in these four storefronts
REGIONS_BY_LANG = {"en": ["US", "GB", "CA", "AU"], "ja": ["JP"], "zh-Hans": ["CN"], "zh-Hant": ["TW", "HK"], "ko": ["KR"],
                   "vi": ["VN"], "de": ["EU"], "fr": ["EU"], "es": ["EU", "MX"], "it": ["EU"], "pt-BR": ["BR"]}


def money(cur: str, amount: str, lang: str) -> str:
    """Format a price the way the App Store shows it in that storefront."""
    n = float(amount)
    def grp(x, sep):                      # 29000 -> 29,000 / 599000 -> 599.000
        return f"{int(round(x)):,}".replace(",", sep)
    if cur == "EUR":
        return f"{amount.replace('.', ',')}\u00a0€"
    if cur == "BRL":
        return f"R$\u00a0{amount.replace('.', ',')}"
    if cur == "VND":
        return f"{grp(n, '.')}\u00a0₫"
    sym = {"USD": "$", "GBP": "£", "CAD": "CA$", "AUD": "A$", "JPY": "¥", "CNY": "¥", "TWD": "NT$", "HKD": "HK$", "KRW": "₩", "MXN": "MX$"}[cur]
    return f"{sym}{grp(n, ',')}" if cur in ("JPY", "KRW", "TWD", "HKD", "CNY", "MXN") and n == int(n) else f"{sym}{amount}"


def prices_for(lang: str, ui: dict) -> dict:
    rows = []
    for r in REGIONS_BY_LANG[lang]:
        cur, m, y = PRICES[r]
        rows.append({"region": r, "name": ui["site"]["pricing"]["regions"][r], "cur": cur, "m_raw": m, "y_raw": y,
                     "m": money(cur, m, lang), "y": money(cur, y, lang)})
    main = rows[0]
    return {"rows": rows, "main": main, "zero": money(main["cur"], "0", lang)}


def pricing_jsonld(lang: str, prices: dict, ui: dict) -> dict:
    offers = [{"@type": "Offer", "name": "CenterMint", "price": "0", "priceCurrency": prices["main"]["cur"], "category": "free"}]
    for r in prices["rows"]:
        region = [{"@type": "Country", "name": c} for c in (EU_COUNTRIES if r["region"] == "EU" else [r["region"]])]
        for key, dur, amount in (("monthly", "P1M", r["m_raw"]), ("yearly", "P1Y", r["y_raw"])):
            offers.append({"@type": "Offer", "name": f"CenterMint Pro ({ui['site']['pricing'][key]})", "price": amount,
                           "priceCurrency": r["cur"], "eligibleRegion": region,
                           "priceSpecification": {"@type": "UnitPriceSpecification", "price": amount, "priceCurrency": r["cur"],
                                                  "billingDuration": dur}})
    block = {"@context": "https://schema.org", "@type": "SoftwareApplication", "name": "CenterMint", "url": BASE,
             "operatingSystem": "iOS 17.0 or later", "applicationCategory": "UtilitiesApplication",
             "downloadUrl": "https://apps.apple.com/app/id6760965068", "offers": offers}
    if app_version():
        block["softwareVersion"] = app_version()
    return block


def faq_jsonld(lang: str, items: list, url: str) -> dict:
    return {"@context": "https://schema.org", "@type": "FAQPage", "inLanguage": lang, "url": url,
            "mainEntity": [{"@type": "Question", "name": BeautifulSoup(q["q"], "html.parser").get_text(),
                            "acceptedAnswer": {"@type": "Answer", "text": BeautifulSoup(q["a"], "html.parser").get_text()}} for q in items]}


def breadcrumb_jsonld(lang: str, name: str, url: str) -> dict:
    return {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "CenterMint", "item": page_url(lang)},
        {"@type": "ListItem", "position": 2, "name": name, "item": url}]}


def as_script(block: dict) -> Markup:
    return Markup(json.dumps(block, ensure_ascii=False, separators=(", ", ": ")).replace("</", "<\\/"))


# Copy for app releases that are not in the App Store yet. Each name maps to tools/content/drafts/<name>/<lang>.json,
# a partial copy of content/<lang>.json merged over it only when the release is switched on here. Switch a release
# on the day it is live, never before: the site must not describe features people cannot download.
# "2.2-photo-lookup" is the catalog's snap-to-price entry; it may ship after 2.2, so it has its own switch and only
# applies when "2.2" is on too. Guide paragraphs that belong to it carry data-release="2.2-photo-lookup".
RELEASES = {"2.0": True, "2.2": True, "2.2-photo-lookup": True}
DRAFTS = TOOLS / "content/drafts"


def release_live(name: str) -> bool:
    """A sub-release such as "2.2-photo-lookup" is live only when its parent "2.2" is live as well."""
    parent = name.split("-", 1)[0]
    return bool(RELEASES.get(name)) and (parent == name or bool(RELEASES.get(parent, True)))


def live_releases() -> list[str]:
    return [name for name in RELEASES if release_live(name)]


def merge_over(base, over):
    """Dicts merge key by key; a dict with numeric keys patches those list items; anything else replaces."""
    if isinstance(base, list) and isinstance(over, dict):
        for k, v in sorted(over.items(), key=lambda kv: int(kv[0])):
            i = int(k)
            if i == len(base):            # the next free index appends (new FAQ questions)
                base.append(v)
            else:
                base[i] = merge_over(base[i], v)
        return base
    if isinstance(base, dict) and isinstance(over, dict):
        for k, v in over.items():
            if not k.startswith("_"):
                base[k] = merge_over(base[k], v) if k in base else v
        return base
    return over


def load_content(lang: str) -> dict:
    content = json.loads((TOOLS / f"content/{lang}.json").read_text(encoding="utf-8"))
    for name in live_releases():
        draft = DRAFTS / f"{name}/{lang}.json"
        if draft.exists():
            merge_over(content, json.loads(draft.read_text(encoding="utf-8")))
    return content


def load_ui() -> dict:
    """content/ui.json plus drafts/<release>/ui.json ({lang: partial ui}) of the releases that are switched on."""
    ui_all = json.loads((TOOLS / "content/ui.json").read_text(encoding="utf-8"))
    for name in live_releases():
        draft = DRAFTS / f"{name}/ui.json"
        if draft.exists():
            for lang, over in json.loads(draft.read_text(encoding="utf-8")).items():
                if not lang.startswith("_"):
                    merge_over(ui_all[lang], over)
    return ui_all


def app_version() -> str | None:
    """The newest switched-on release with a version number (for softwareVersion in JSON-LD); None keeps old pages."""
    versions = [n for n in live_releases() if re.fullmatch(r"\d+\.\d+", n) and n != "2.0"]
    return versions[-1] if versions else None


def base_ctx(lang: str, ui_all: dict, v: dict, rel: str) -> dict:
    """Everything the shared header/footer and the macros need."""
    content = load_content(lang)
    ui = ui_all[lang]
    shots = shots_for(lang)
    for s in shots.values():
        s["src"] = rel + s["path"]
    app_url = BeautifulSoup(content["hero"]["app_url"], "html.parser").text if "&amp;" in content["hero"]["app_url"] else content["hero"]["app_url"]
    prices = prices_for(lang, ui)
    return dict(
        content=content, lang=lang, langs=LANGS, names=NAMES, page_url=page_url, base=BASE, rel=rel, v=v,
        og_locale=OG_LOCALES[lang], og_alternates=[OG_LOCALES[l] for l in LANGS if l != lang],
        nav_label=content["nav_label"], ui=ui, shots=shots, app_url=app_url, badge_w=badge_width(lang),
        qr_foot=qr_svg(app_url, ui["badge_alt"]), worth_guide=worth_guide_url(lang), card=CARD,
        home_url=page_url(lang), tabs=tabs_for(lang, ui), page_href=lambda k: section_url(lang, k), prices=prices,
        **{k: markup_tree(content[k]) for k in ("hero", "new", "measure", "pricing", "limits", "howto", "faq", "tools", "footer")},
        sources_label=Markup(content["sources_label"]),
    )


def build_home(lang: str, ui_all: dict, v: dict) -> Path:
    ctx = base_ctx(lang, ui_all, v, "" if lang == "en" else "../")
    content = ctx["content"]
    faq_items = content["faq"]["items"]
    home_faq = [faq_items[i] for i in HOME_FAQ]
    # Stored JSON-LD minus the full FAQ; the home FAQPage lists only the questions shown on the page.
    blocks = [b for b in jsonld_blocks(content, ctx["shots"]) if '"FAQPage"' not in str(b)]
    blocks.append(as_script(faq_jsonld(lang, home_faq, page_url(lang) + "#faq")))
    ctx.update(
        url=page_url(lang), title=content["title"], description=content["description"],
        og_title=content["og_title"], og_description=content["og_description"],
        extra_head=[verification_meta(m) for m in content["extra_head"]], jsonld=blocks,
        qr=qr_svg(ctx["app_url"], ctx["ui"]["badge_alt"]), current_tab="",
        alternates=[{"lang": l, "href": page_url(l)} for l in LANGS], home_faq=markup_tree(home_faq),
    )
    html = env.get_template("home.html").render(**ctx)
    out = ROOT / ("index.html" if lang == "en" else f"{lang}/index.html")
    out.parent.mkdir(parents=True, exist_ok=True)
    write_page(out, html)
    return out


SRC = TOOLS / "src/pages"


# ---------------------------------------------------------------- centering standards (generated guide sources)
STANDARDS_SLUG = "guides/centering-standards"


def standards_sources() -> list[tuple[Path, str]]:
    """The 'centering standards' guide in every language of tools/content/standards.json.

    One table of PSA, BGS and CGC figures feeds every language (and llms-full.txt), so the numbers cannot drift
    apart. The pages are rendered in the same source format as tools/src/pages and then wrapped by build_guide.
    """
    data = json.loads((TOOLS / "content/standards.json").read_text(encoding="utf-8"))
    tpl = env.get_template("src_standards.html")
    out = []
    for lang, raw in data["langs"].items():
        s = {k: (v if k in ("title", "description") else markup_tree(v)) for k, v in raw.items()}

        def cell(v: str) -> str:
            star = v.endswith("*")
            v = v.rstrip("*")
            v = {"ONE_WAY": raw["one_way"], "NOT_STATED": raw["not_stated"], "OFFCUT": raw["offcut"]}.get(v, v)
            v = "≈ " + v[1:] if v.startswith("~") else v
            return v + (" *" if star else "")

        def rows(key):
            return [(g, cell(f), cell(b)) for g, f, b in data["tables"][key]]

        def mm(x: float) -> str:
            return f"{x:.2f}".replace(".", raw["decimal"])

        total = data["mm_total"]
        mm_rows = [{"ratio": f"{r}/{100 - r}", "wide": mm(total * r / 100), "narrow": mm(total * (100 - r) / 100),
                    "off": mm(total * (r - 50) / 100)} for r in data["mm_ratios"]]

        def own_or_en(slug: str) -> tuple[str, bool]:
            own = SRC / lang / slug / "index.html"
            if lang != "en" and own.exists():
                return f"{BASE}{lang}/{slug}/", True
            return f"{BASE}{slug}/", lang == "en"

        calc, calc_own = own_or_en("calculator")
        measure, measure_own = own_or_en("guides/measure-card-centering")
        links = {"calculator": calc, "measure": measure}
        more = []
        for slug in ("calculator", "guides/measure-card-centering", "guides/full-art-borders", "guides/worth-grading"):
            href, own = own_or_en(slug)
            src_html = (SRC / (slug if not own or lang == "en" else f"{lang}/{slug}") / "index.html").read_text(encoding="utf-8")
            title = BeautifulSoup(src_html, "html.parser").h1.get_text(" ", strip=True)
            more.append({"href": href, "text": title + ("" if own else raw["en_suffix"]), "hreflang": None if own else "en"})
        url = f"{BASE}{prefix(lang)}{STANDARDS_SLUG}/"
        src_urls = data["sources"]
        faq_ld = {"@context": "https://schema.org", "@type": "FAQPage", "inLanguage": lang, "url": url + "#faq",
                  "mainEntity": [{"@type": "Question", "name": f["q"], "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in raw["faq"]]}
        article_ld = {"@context": "https://schema.org", "@type": "Article", "headline": raw["h1"], "name": raw["h1"],
                      "description": raw["description"], "url": url, "inLanguage": lang,
                      "datePublished": "2026-10-22", "dateModified": data["checked"],
                      "author": {"@type": "Person", "name": "JIAPENG Zhao"},
                      "publisher": {"@type": "Organization", "name": "CenterMint", "url": BASE},
                      "about": ["Card centering", "PSA grading", "BGS grading", "CGC grading"],
                      "citation": [src_urls["psa"], src_urls["bgs"], src_urls["cgc"]]}
        html = tpl.render(
            lang=lang, s=s, url=url, home=page_url(lang), links=links, more=more,
            compare=rows("compare"), mm=mm_rows,
            tables=[("psa", rows("psa"), s["psa_note"]), ("bgs", rows("bgs"), s["bgs_note"]), ("cgc", rows("cgc"), s["cgc_note"])],
            measure=[Markup(str(m).replace("{calculator}", calc).replace("{measure}", measure)) for m in s["measure"]],
            sources=list(zip([src_urls["psa"], src_urls["bgs"], src_urls["cgc"], src_urls["psa_2024"]], s["sources"])),
            app_url=f"https://apps.apple.com/app/apple-store/id6760965068?pt=128550180&mt=8&ct={lang}_standards_202610",
            jsonld=[as_script(article_ld), as_script(faq_ld)],
        )
        out.append((Path(prefix(lang) + STANDARDS_SLUG), html))
    return out


def popular_cards_sources() -> list[tuple[Path, str]]:
    """Programmatic SEO/AEO pages for iconic high-value Pokémon cards (EN, JA, ZH-Hans)."""
    cards_file = TOOLS / "content/popular_cards.json"
    if not cards_file.exists():
        return []
    data = json.loads(cards_file.read_text(encoding="utf-8"))
    cards = data.get("cards", [])
    updated = data.get("updated", TODAY)
    hub_tpl = env.get_template("src_cards_hub.html")
    card_tpl = env.get_template("src_card_page.html")

    border_labels = {
        "full-art-silver": {"en": "Full-art thin silver border", "ja": "フルアート細銀枠（SA/HR）", "zh-Hans": "全画细银边框（SA/异画）"},
        "sv-silver": {"en": "Scarlet & Violet silver border", "ja": "スカーレット&バイオレット銀枠", "zh-Hans": "朱紫银色边框（SAR/大师球闪）"},
        "full-art-promo": {"en": "Full-art promotional border", "ja": "フルアート・プロモ枠", "zh-Hans": "全画限定活动卡边框"},
        "full-art-gold": {"en": "Textured gold-trimmed EX border", "ja": "EX テクスチャ金枠", "zh-Hans": "EX 浮雕金边装饰框"},
        "vintage-yellow": {"en": "Classic vintage yellow border", "ja": "旧裏・クラシック黄枠", "zh-Hans": "经典老版黄色宽边框"},
        "vintage-e": {"en": "Classic VS / e-Series border", "ja": "VS / eシリーズ枠", "zh-Hans": "经典 VS / e 系列边框"},
    }
    border_tips = {
        "full-art-silver": {
            "en": "Full-art V/VMAX borders are narrow and textured foil can reflect overhead light. Photograph flat in diffused lighting and verify all four lines in CenterMint's loupe.",
            "ja": "SA・VMAX などのフルアートは余白が細く、レリーフ加工が照明を反射しやすいのが特徴です。拡散光の下で真上から撮影し、CenterMint の拡大鏡で四辺を1本ずつ確認してください。",
            "zh-Hans": "全画 V/VMAX 异画边框较窄且浮雕容易反光，建议在柔和漫射光下垂直俯拍，并用 CenterMint 放大镜逐条复核内框线。",
        },
        "sv-silver": {
            "en": "Scarlet & Violet Japanese silver borders are cleaner than classic yellow borders, but foil print lines and tiny edge silvering still separate a PSA 10 from a 9.",
            "ja": "スカーレット&バイオレット世代の銀枠は比較的見やすい一方、横線・縦線（プリントライン）や四隅の微細な白欠けが PSA 10 と 9 の分かれ目になります。",
            "zh-Hans": "朱紫系列银色边框较清晰，但卡面印刷线与四边细微掉银依然是区分 PSA 10 与 PSA 9 的关键，测完居中后务必放大检查四角。",
        },
        "full-art-promo": {
            "en": "High-value Japanese promo cards have steep PSA 10 premiums over PSA 9. Measure both front (55/45) and back (75/25) carefully before paying expedited grading tiers.",
            "ja": "高額プロモは PSA 10 と PSA 9 の価格差が非常に大きいため、高額プランで提出する前に表面 55/45・裏面 75/25 の両方を正確に確認することが重要です。",
            "zh-Hans": "高价限定活动卡的 PSA 10 与 PSA 9 差价巨大，支付高阶加急评级费前务必同时测清正面 55/45 与背面 75/25。",
        },
        "full-art-gold": {
            "en": "Decorative gold inner trim on XY/CP6 EX cards can fool eye judgment. Align the inner guide to the true printed frame rather than internal gold accents.",
            "ja": "XY / CP6 の EX カードは内側の装飾金線が多く目視で錯覚しやすいため、イラスト装飾ではなく外周の印刷枠を基準に測定してください。",
            "zh-Hans": "XY / CP6 EX 卡牌内部金色装饰线较多，肉眼极易看偏，测居中时应以最外圈印刷主框为准，而非插画装饰金线。",
        },
        "vintage-yellow": {
            "en": "Vintage Japanese cards frequently show heavier print shifts and back-edge whitening. Even a 54/46 front needs spotless back corners and holo surface to reach top grades.",
            "ja": "旧裏・初期カードは裁断ズレや裏面の白欠けが多く、表面が 55/45 以内でも裏面四隅とホロ面の微細な擦り傷チェックが欠かせません。",
            "zh-Hans": "经典老卡裁切偏移与背面磨白普遍较多，即便正面达到 55/45 以内，仍需重点放大检查背面四角白点与闪面划痕。",
        },
        "vintage-e": {
            "en": "VS and e-Series cards have asymmetric left/bottom border layouts by design—standard equal-border centering intuition does not apply directly; measure against the series reference.",
            "ja": "VS / e シリーズはデザイン上、枠幅が通常弾と異なる箇所があります。見た目だけで判断せず、基準枠と裏面のバランスを丁寧に見比べてください。",
            "zh-Hans": "VS / e 系列在版式设计上与常规系列边框宽窄有差异，不能直接按现代卡直觉估算，建议结合背面居中与实测像素核对。",
        },
    }

    hub_copy = {
        "en": {
            "title": "Popular Pokémon Cards PSA 10 Centering & Pre-Grading Guides | CenterMint",
            "description": "PSA 10 (55/45 front, 75/25 back) centering requirements, border tips and live price check workflow for 20 iconic Japanese and English Pokémon cards.",
            "h1": "Popular Pokémon cards: PSA 10 centering & pre-grading guides",
            "crumb": "Popular cards PSA 10",
            "lede": "Before paying PSA, BGS or CGC grading fees on a high-value Pokémon card, check whether its front centering sits inside 55/45 and back inside 75/25. Pick a card below for border-specific inspection tips, then measure your own photo and view live Japan, US and Europe prices in CenterMint.",
            "byline": f"By JIAPENG Zhao · CenterMint developer<br>Updated {updated}",
            "table_h": "20 iconic cards collectors pre-grade most",
            "table_note": "Each guide pairs the card's set code, number and border style with PSA 10 / PSA 9 / BGS 9.5 / CGC 10 tolerances.",
            "table_head": ["Card", "Set & Number", "Expansion", "Border Style"],
            "checklist_h": "What to verify before submitting any high-value card",
            "checklist": [
                "Measure front centering on both axes (PSA 10 ≈ 55/45, PSA 9 ≈ 60/40) on a raw card outside sleeves and top loaders.",
                "Measure the back separately (PSA 10 75/25, BGS 9.5 60/40) — a bad back cut caps the ceiling even if the front is 50/50.",
                "Inspect all four corners and edge midpoints under magnification for whitening, dents or factory silvering.",
                "Compare current raw, PSA 9 and PSA 10 market prices against grading + shipping + selling fees so you never lose money on a 9."
            ],
            "faq_h": "Frequently asked questions",
            "faq": [
                {"q": "Do chase cards like Umbreon VMAX or Charizard 151 have different PSA 10 centering rules?", "a": "No. PSA applies the same published scale (approximately 55/45 front and 75/25 back for Gem Mint 10) to every Pokémon card regardless of market value."},
                {"q": "How can I check both centering and live market prices from one photo?", "a": "Take a straight-down photo in the free CenterMint iPhone app. It measures left/right and top/bottom centering, recognizes the card among 59,000+ Japanese and English Pokémon cards, and shows live Japan, US and Europe prices."}
            ],
            "more_h": "Related tools and guides",
            "cta": "Measure your card & check live prices in CenterMint",
            "nav": ["Home", "Centering standards", "Calculator"],
            "nav_label": "Navigation",
            "foot": ["Privacy", "Terms", "Contact"],
            "one_way": "50/50 one way, 55/45 other",
        },
        "ja": {
            "title": "人気ポケカ PSA10 センタリング・鑑定前チェック一覧 | CenterMint",
            "description": "ブラッキーVMAX・リザードンex(151)・マリオピカチュウなど人気高額ポケカ20枚のPSA10センタリング基準（表55/45・裏75/25）と枠タイプ別の注意点を解説。",
            "h1": "人気ポケモンカード別：PSA 10 センタリングと鑑定前チェック",
            "crumb": "人気カード PSA10 ガイド",
            "lede": "高額ポケカを PSA・BGS・CGC 鑑定に出す前に、表面 55/45・裏面 75/25 のセンタリング基準と枠ごとの注意点をカード別に確認できます。CenterMint なら写真1枚でセンタリング測定と日米欧の最新相場チェックが同時に完了します。",
            "byline": f"執筆：JIAPENG Zhao · CenterMint 開発者<br>更新日：{updated}",
            "table_h": "鑑定前の相談が多い代表的な高額ポケカ 20 選",
            "table_note": "各ページで弾コード・型番・枠タイプごとの測定ポイントと PSA 10 / 9 / BGS 9.5 の許容差（mm）を確認できます。",
            "table_head": ["カード名", "弾・型番", "収録弾", "枠の特徴"],
            "checklist_h": "高額カードを鑑定に出す前の4ステップ",
            "checklist": [
                "スリーブやローダーから外し、表面の左右・上下が PSA 10 目安の 55/45 以内か測定する。",
                "裏面も忘れずに測る（PSA 10 は 75/25、BGS 9.5 は 60/40）。表面が 50/50 でも裏面ズレで減点されることがあります。",
                "四隅と四辺を拡大し、微細な白欠け・裁断の荒れ・ホロの縦横線を確認する。",
                "素体・PSA 9・PSA 10 の最新相場と鑑定料を比べ、PSA 9 になった場合の損益も計算してから提出する。"
            ],
            "faq_h": "よくある質問",
            "faq": [
                {"q": "ブラッキーVMAX や 151 リザードンなど高額カードは PSA 10 基準が厳しくなりますか？", "a": "PSA の公開基準はカード価格に関係なく共通（表およそ 55/45・裏 75/25）です。ただし高額カードほど 10 と 9 の価格差が大きいため、事前チェックの価値が高まります。"},
                {"q": "写真1枚でセンタリングと最新相場を両方調べる方法は？", "a": "無料 iPhone アプリ CenterMint で裸カードを真上から撮ると、センタリング比率を測りつつ 59,000 枚以上の日英ポケカから自動判別して日・米・欧の相場を表示します。"}
            ],
            "more_h": "関連ツール・ガイド",
            "cta": "CenterMint で写真から測定・相場チェック",
            "nav": ["ホーム", "センタリング基準", "比率計算機"],
            "nav_label": "ナビゲーション",
            "foot": ["プライバシー", "利用規約", "お問い合わせ"],
            "one_way": "片軸 50/50・もう片軸 55/45",
        },
        "zh-Hans": {
            "title": "热门高价宝可梦卡 PSA 10 居中标准与送评前预检指南 | CenterMint",
            "description": "精选月亮伊布 VMAX、151 喷火龙 ex、马力欧皮卡丘等 20 张热门高价宝可梦卡，详解 PSA 10（正面 55/45、背面 75/25）居中门槛、边框特点与送评回本预检。",
            "h1": "热门高价宝可梦卡：PSA 10 居中标准与送评预检指南",
            "crumb": "热门卡 PSA10 指南",
            "lede": "送评一张高价宝可梦卡前，先确认正面居中是否在 55/45 以内、背面是否在 75/25 以内，能直接避开昂贵的盲送亏损。点击下方任意热门卡查看边框特点与毫米公差，并用 CenterMint 一拍完成居中测量与日美欧实时查价。",
            "byline": f"作者：JIAPENG Zhao · CenterMint 开发者<br>更新于 {updated}",
            "table_h": "收藏家最常送评的 20 张高价代表卡",
            "table_note": "每页均列出准确系列代号、卡号、边框类型以及 PSA 10 / PSA 9 / BGS 9.5 / CGC 10 的居中毫米公差。",
            "table_head": ["卡牌名称", "系列与卡号", "所属系列", "边框类型"],
            "checklist_h": "高价卡送评前必查的 4 项清单",
            "checklist": [
                "从卡套/卡砖取出裸卡，同时测量正面左右与上下比例（PSA 10 约 55/45，PSA 9 约 60/40）。",
                "单独测量背面居中（PSA 10 为 75/25，BGS 9.5 为 60/40），避免正面 50/50 却因背面偏心丢分。",
                "放大检查四个圆角与四边中段，排查白点、裁切毛边与闪面印刷线。",
                "对照日/美/欧实时裸卡价、PSA 9 与 PSA 10 成交价及评级运费，算清拿到 9 分会不会亏本。"
            ],
            "faq_h": "常见问题",
            "faq": [
                {"q": "月亮伊布 VMAX、151 喷火龙这类高价卡的 PSA 10 居中标准会更严吗？", "a": "PSA 公开标准对所有价格的卡牌统一适用（正面约 55/45、背面 75/25），但高价卡的 10 分与 9 分差价极大，送评前精确预检最能省钱。"},
                {"q": "如何拍一张照片同时测居中并查这张卡的日美欧行情？", "a": "使用免费 iPhone 应用 CenterMint 俯拍裸卡，自动测出左右/上下比例，并从 59,000+ 张日/英宝可梦卡库中识别该卡，直接弹出日美欧实时行情。"}
            ],
            "more_h": "相关工具与指南",
            "cta": "用 CenterMint 拍卡测居中并查实时卡价",
            "nav": ["首页", "居中标准表", "居中计算器"],
            "nav_label": "导航",
            "foot": ["隐私政策", "使用条款", "联系开发者"],
            "one_way": "一轴 50/50，另一轴 55/45",
        },
    }

    out = []
    for lang in ("en", "ja", "zh-Hans"):
        s = hub_copy[lang]
        pre = prefix(lang)
        hub_rel = Path(f"{pre}guides/popular-cards-psa10")
        hub_url = f"{BASE}{hub_rel}/"
        standards_url = f"{BASE}{pre}guides/centering-standards/"
        calc_url = f"{BASE}{pre}calculator/"
        worth_url = f"{BASE}{pre}guides/worth-grading/"

        card_links = []
        for c in cards:
            c_rel = Path(f"{pre}cards/{c['slug']}")
            card_links.append({
                "href": f"{BASE}{c_rel}/",
                "rel": c_rel,
                "name": c["name"][lang],
                "set_code": c["set_code"],
                "set_name": c["set_name"][lang],
                "number": c["number"],
                "rarity": c["rarity"],
                "border_type": c["border_type"],
                "border_label": border_labels[c["border_type"]][lang],
            })

        hub_article_ld = {
            "@context": "https://schema.org", "@type": "Article",
            "headline": s["h1"], "name": s["h1"], "description": s["description"],
            "url": hub_url, "inLanguage": lang, "datePublished": updated, "dateModified": updated,
            "author": {"@type": "Person", "name": "JIAPENG Zhao"},
            "publisher": {"@type": "Organization", "name": "CenterMint", "url": BASE},
        }
        hub_list_ld = {
            "@context": "https://schema.org", "@type": "ItemList",
            "itemListElement": [{"@type": "ListItem", "position": i + 1, "url": cl["href"], "name": f"{cl['name']} ({cl['set_code']} {cl['number']})"} for i, cl in enumerate(card_links)],
        }
        hub_faq_ld = {
            "@context": "https://schema.org", "@type": "FAQPage", "inLanguage": lang, "url": hub_url + "#faq",
            "mainEntity": [{"@type": "Question", "name": f["q"], "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in s["faq"]],
        }
        more_links = [
            {"href": standards_url, "text": s["nav"][1]},
            {"href": calc_url, "text": s["nav"][2]},
            {"href": worth_url, "text": "Worth grading? Profit calculator" if lang == "en" else ("鑑定に出す価値はある？損益計算" if lang == "ja" else "值不值得送评？回本计算器")},
        ]
        hub_html = hub_tpl.render(
            lang=lang, s=s, url=hub_url, home=page_url(lang),
            links={"standards": standards_url, "calculator": calc_url},
            cards=card_links, more=more_links,
            app_url=f"https://apps.apple.com/app/apple-store/id6760965068?pt=128550180&mt=8&ct={lang.lower().replace('-', '_')}_popular_cards_202612",
            jsonld=[as_script(hub_article_ld), as_script(hub_list_ld), as_script(hub_faq_ld)],
        )
        out.append((hub_rel, hub_html))

        for idx, cl in enumerate(card_links):
            cname = cl["name"]
            scode = cl["set_code"]
            num = cl["number"]
            sname = cl["set_name"]
            btype = cl["border_type"]
            if lang == "en":
                title = f"{cname} ({scode} {num}) PSA 10 Centering & Pre-Grade Guide | CenterMint"
                desc = f"Check PSA 10 (55/45 front, 75/25 back) centering requirements, mm border tolerances and live market price lookup for {cname} ({sname} {scode} {num})."
                h1 = f"{cname} ({scode} {num}): PSA 10 centering & pre-grading guide"
                lede = f"Evaluating {cname} ({sname}, {scode} {num}) before grading? PSA 10 requires about 55/45 or better front centering and 75/25 back centering. Use this reference with CenterMint to measure your card's exact borders and check live Japan, US and Europe prices from one photo."
                labels = {"card": "Card name", "set": "Set", "number": "Card number", "rarity": "Rarity", "border": "Border type"}
                spec_h, thresholds_h = "Card reference", "Centering limits for this card"
                thresholds_intro = "Assuming typical 4.0 mm combined left + right borders, the difference between PSA 10 (55/45) and PSA 9 (60/40) is only 0.20 mm per side:"
                thresholds_head = ["Target grade", "Front limit", "Back limit", "Max centre shift (4 mm borders)"]
                steps_h = f"How to pre-grade {cname} with CenterMint"
                steps = [
                    f"Remove your {cname} from any sleeve or top loader and place it on a plain contrasting surface under diffused light.",
                    "Open CenterMint on iPhone and shoot straight down; the app finds cut edges and printed borders and displays left/right & top/bottom ratios.",
                    "Check any flagged border in the loupe, then review the auto-recognized card price in Japan, the US and Europe (plus PSA 10 / PSA 9 multiples in Pro).",
                    "Inspect the four corner and edge close-ups and run Worth Grading? before paying grading fees."
                ]
                faq = [
                    {"q": f"What centering does {cname} ({scode} {num}) need for a PSA 10?", "a": f"Like all Pokémon cards under PSA's current scale, {cname} needs approximately 55/45 or better front centering on both axes and 75/25 or better on the back, plus clean corners, edges and surface."},
                    {"q": f"How can I check {cname} ({scode} {num}) live prices?", "a": f"CenterMint automatically identifies {cname} from your centering photo across 59,000+ Japanese and English Pokémon cards and displays reference prices in Japan, the US and Europe."}
                ]
                cta = f"Measure {cname} & check live price in CenterMint"
                related_h, hub_link_text, standards_link_text = "More popular cards & guides", "All 20 popular Pokémon card guides", "Full PSA, BGS & CGC centering table"
                nav = ["Home", "Popular cards"]
            elif lang == "ja":
                title = f"{cname}（{scode} {num}）PSA10 センタリング基準と鑑定前チェック | CenterMint"
                desc = f"{cname}（{sname} {scode} {num}）の PSA 10 センタリング目安（表 55/45・裏 75/25）、mm 単位の許容差、枠の注意点と写真1枚での相場確認方法を解説。"
                h1 = f"{cname}（{scode} {num}）：PSA 10 センタリング・鑑定前チェック"
                lede = f"{cname}（{sname} / {scode} {num}）を PSA・BGS・CGC 鑑定に出す前の確認ガイドです。PSA 10 は表面およそ 55/45 以内・裏面 75/25 以内が目安。CenterMint なら写真1枚でセンタリング測定と日米欧の最新相場を同時に確認できます。"
                labels = {"card": "カード名", "set": "収録弾", "number": "型番", "rarity": "レアリティ", "border": "枠タイプ"}
                spec_h, thresholds_h = "カード基本情報", "このカードの主なセンタリング基準"
                thresholds_intro = "左右余白の合計が 4.0 mm のカードでは、PSA 10（55/45）と PSA 9（60/40）の差は片側わずか 0.20 mm です："
                thresholds_head = ["目標グレード", "表面基準", "裏面基準", "中心ズレ目安（合計4mm時）"]
                steps_h = f"CenterMint で {cname} を事前チェックする手順"
                steps = [
                    f"{cname} をスリーブ・ローダーから取り出し、背景と縁の色が分かれる無地の場所に置きます。",
                    "iPhone の CenterMint で真上から撮影し、左右・上下のセンタリング比率を自動測定します。",
                    "拡大鏡で四辺のラインを微調整し、自動判別された日・米・欧の最新相場（Pro では PSA 10 / PSA 9 相場と倍率も）を確認します。",
                    "四隅・四辺クローズアップで白欠けを確認し、鑑定損益計算で提出価値を判断します。"
                ]
                faq = [
                    {"q": f"{cname}（{scode} {num}）で PSA 10 を狙うにはどの程度のセンタリングが必要？", "a": f"PSA 公式基準どおり、表面の左右・上下ともおよそ 55/45 以内、裏面 75/25 以内が目安です。四隅の白欠けやホロ傷も合わせて確認してください。"},
                    {"q": f"{cname} の最新相場（素体・PSA 10）はどうやって確認できますか？", "a": f"CenterMint でカードを撮影すると 59,000 枚以上の日英図鑑から {cname} を自動判別し、日本・アメリカ・ヨーロッパの参考相場をそのまま表示します。"}
                ]
                cta = f"CenterMint で {cname} を測って相場を見る"
                related_h, hub_link_text, standards_link_text = "ほかの人気カード・ガイド", "人気ポケカ 20 選一覧へ戻る", "PSA・BGS・CGC 全グレード基準一覧"
                nav = ["ホーム", "人気カード一覧"]
            else:
                title = f"{cname}（{scode} {num}）PSA 10 居中标准与送评预检指南 | CenterMint"
                desc = f"送评 {cname}（{sname} {scode} {num}）前必看：PSA 10 正面 55/45、背面 75/25 居中标准与毫米公差、边框检查要点以及一拍查日美欧行情方法。"
                h1 = f"{cname}（{scode} {num}）：PSA 10 居中标准与送评预检"
                lede = f"准备把 {cname}（{sname}，{scode} {num}）送去 PSA、BGS 或 CGC 评级？PSA 10 要求正面两轴约 55/45 以内、背面 75/25 以内。用 CenterMint 拍一张照片，即可同时测出准确居中比例并查到这张卡在日、美、欧三地的实时行情。"
                labels = {"card": "卡牌名称", "set": "所属系列", "number": "卡号", "rarity": "稀有度", "border": "边框类型"}
                spec_h, thresholds_h = "卡牌基础信息", "目标等级居中门槛与毫米公差"
                thresholds_intro = "以左右边框总宽 4.0 mm 计算，PSA 10（55/45）与 PSA 9（60/40）单侧差距仅有 0.20 mm："
                thresholds_head = ["目标等级", "正面要求", "背面要求", "中心最大偏移（按4mm计）"]
                steps_h = f"用 CenterMint 给 {cname} 做送评预检的步骤"
                steps = [
                    f"将 {cname} 从卡套和卡砖中取出，平放在高对比纯色桌面并在均匀柔和光线下垂直俯拍。",
                    "打开 CenterMint 自动识别外框与印刷内框，查看左右与上下精确百分比。",
                    "用放大镜复核关键边线，并直接查看自动认出的日、美、欧实时裸卡价（Pro 可直接看 PSA 10 / PSA 9 价与溢价倍数）。",
                    "点开四角四边高清特写检查白点与印刷线，最后用送评回本计算器决定是否送评。"
                ]
                faq = [
                    {"q": f"{cname}（{scode} {num}）拿 PSA 10 需要怎样的居中？", "a": f"按 PSA 官方现行标准，正面左右与上下均需约 55/45 以内、背面 75/25 以内，同时四角、四边与表面须无明显瑕疵。"},
                    {"q": f"怎么查 {cname} 的日美欧实时裸卡价与 PSA 10 价格？", "a": f"使用 CenterMint 拍摄该卡，App 会从 59,000+ 张日/英宝可梦卡库中自动识别 {cname} 并展示日美欧实时行情，Pro 会员可直接查看 PSA 10 与 PSA 9 评级价。"}
                ]
                cta = f"用 CenterMint 测 {cname} 居中并查实时卡价"
                related_h, hub_link_text, standards_link_text = "更多热门卡与指南", "返回全部 20 张热门宝可梦卡指南", "查看 PSA / BGS / CGC 完整居中标准表"
                nav = ["首页", "热门卡指南"]

            related = [card_links[(idx + offset) % len(card_links)] for offset in (1, 2, 3)]
            c_article_ld = {
                "@context": "https://schema.org", "@type": "Article",
                "headline": h1, "name": h1, "description": desc, "url": cl["href"],
                "inLanguage": lang, "datePublished": updated, "dateModified": updated,
                "author": {"@type": "Person", "name": "JIAPENG Zhao"},
                "publisher": {"@type": "Organization", "name": "CenterMint", "url": BASE},
                "about": [cname, f"{scode} {num}", "PSA 10 centering", "Pokémon card grading"],
            }
            c_faq_ld = {
                "@context": "https://schema.org", "@type": "FAQPage", "inLanguage": lang, "url": cl["href"] + "#faq",
                "mainEntity": [{"@type": "Question", "name": f["q"], "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in faq],
            }
            c_html = card_tpl.render(
                lang=lang, title=title, description=desc, url=cl["href"], home=page_url(lang),
                hub_url=hub_url, standards_url=standards_url, nav_label=s["nav_label"], nav=nav, crumb=f"{cname} {scode}",
                h1=h1, lede=lede, byline=s["byline"], spec_h=spec_h, labels=labels,
                card_name=cname, set_name=sname, set_code=scode, number=num, rarity=cl["rarity"],
                border_label=cl["border_label"], thresholds_h=thresholds_h, thresholds_intro=thresholds_intro,
                thresholds_head=thresholds_head, one_way=s["one_way"], border_tip=border_tips[btype][lang],
                steps_h=steps_h, steps=steps, faq_h=s["faq_h"], faq=faq, cta=cta,
                app_url=f"https://apps.apple.com/app/apple-store/id6760965068?pt=128550180&mt=8&ct={lang.lower().replace('-', '_')}_card_{c['slug'].replace('-', '_')[:24]}_202612",
                related_h=related_h, related=related, hub_link_text=hub_link_text, standards_link_text=standards_link_text,
                foot=s["foot"], jsonld=[as_script(c_article_ld), as_script(c_faq_ld)],
            )
            out.append((cl["rel"], c_html))
    return out


def guide_sources() -> list[tuple[Path, str]]:
    """(page path, source html) for every article page: the files in tools/src/pages plus generated standards and card guides."""
    files = [(src.relative_to(SRC).parent, src.read_text(encoding="utf-8")) for src in SRC.rglob("index.html")]
    # Guides written for an unreleased version live in drafts/<release>/pages/ (same layout) until it is switched on.
    for name in live_releases():
        pages = DRAFTS / f"{name}/pages"
        files += [(src.relative_to(pages).parent, src.read_text(encoding="utf-8")) for src in pages.rglob("index.html")]
    return sorted(files + standards_sources() + popular_cards_sources(), key=lambda s: str(s[0]))


def slug_of(rel_path: Path) -> str:
    parts = rel_path.parts
    return "/".join(parts[1:] if parts[0] in LANGS else parts)


def guide_catalog(sources: list[tuple[Path, str]]) -> list[dict]:
    """Every article page (guides and calculators) with its language, title and description."""
    out = []
    for rel_path, text in sources:
        soup = BeautifulSoup(text, "html.parser")
        lang = soup.html.get("lang", "en")
        desc = soup.find("meta", attrs={"name": "description"})
        out.append({"slug": slug_of(rel_path), "lang": lang, "href": BASE + str(rel_path) + "/", "title": soup.h1.get_text(" ", strip=True).replace("\xad", ""),
                    "description": desc["content"] if desc else ""})
    return out


GUIDE_ORDER = [STANDARDS_SLUG, "guides/popular-cards-psa10", "guides/scan-card-price", "guides/measure-card-centering", "guides/full-art-borders", "guides/worth-grading", "guides/check-corners-edges", "calculator"]


def build_section(lang: str, key: str, ui_all: dict, v: dict, catalog: list[dict]) -> Path:
    rel = "../" if lang == "en" else "../../"
    ctx = base_ctx(lang, ui_all, v, rel)
    ui, content = ctx["ui"], ctx["content"]
    S = ui["site"][key]
    url = section_url(lang, key)
    blocks = [breadcrumb_jsonld(lang, S["h1"], url)]
    extra = {}
    if key == "pricing":
        blocks.append(pricing_jsonld(lang, ctx["prices"], ui))
    elif key == "faq":
        blocks.append(faq_jsonld(lang, content["faq"]["items"], url))
    elif key == "guides":
        guides = []
        for slug in GUIDE_ORDER:
            if not any(g["slug"] == slug for g in catalog):     # a draft guide whose release is still off
                continue
            own = [g for g in catalog if g["slug"] == slug and g["lang"] == lang]
            guides.append(own[0] if own else next(g for g in catalog if g["slug"] == slug and g["lang"] == "en"))
        extra["guides"] = guides
        blocks.append({"@context": "https://schema.org", "@type": "ItemList", "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "url": g["href"], "name": g["title"]} for i, g in enumerate(guides)]})
    ctx.update(url=url, title=S["title"], description=S["description"], h1=S["h1"], intro=S["intro"], current_tab=key,
               alternates=[{"lang": l, "href": section_url(l, key)} for l in LANGS], jsonld=[as_script(b) for b in blocks], **extra)
    html = env.get_template(f"{key}.html").render(**ctx)
    out = ROOT / f"{prefix(lang)}{key}/index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    write_page(out, html)
    return out


# ---------------------------------------------------------------- guides
GUIDE_LANG_BY_PREFIX = {"ja": "ja", "zh-Hans": "zh-Hans"}


class SourceOrderFormatter(HTMLFormatter):
    """Re-serialize guide <head> tags as written: bs4's default sorts attributes alphabetically and closes void
    tags with "/>", which turned <link rel="canonical" href> into <link href rel="canonical"/> and hid canonical and
    description tags from crawlers and audit tools that match the usual attribute order."""

    def attributes(self, tag):
        return list(tag.attrs.items()) if tag.attrs else []


SOURCE_ORDER = SourceOrderFormatter(entity_substitution=EntitySubstitution.substitute_xml, void_element_close_prefix="")


def guide_breadcrumb_jsonld(lang: str, guides_label: str, crumb: str, url: str) -> dict:
    """BreadcrumbList that mirrors the visible trail on guide pages: CenterMint / Guides / this page."""
    trail = [("CenterMint", page_url(lang)), (guides_label, section_url(lang, "guides")), (crumb, url)]
    return {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "name": name, "item": item} for i, (name, item) in enumerate(trail)]}


def build_guide(rel_dir: Path, text: str, ui_all: dict, v: dict, catalog: list[dict]) -> Path:
    rel_path = rel_dir / "index.html"
    soup = BeautifulSoup(text, "html.parser")
    # Paragraphs about a feature from a release that is still off are removed; live ones lose the marker.
    for el in soup.find_all(attrs={"data-release": True}):
        if release_live(el["data-release"]):
            del el["data-release"]
        else:
            el.decompose()
    lang = soup.html.get("lang", "en")
    ui = ui_all[lang]
    depth = len(rel_path.parts) - 1
    rel = "../" * depth
    page = BASE + str(rel_dir) + "/"

    head = soup.head
    for tag in head.find_all(["link", "script"]):
        if tag.name == "link" and tag.get("rel") == ["stylesheet"]:
            tag.decompose()
        elif tag.name == "script" and tag.get("src"):
            tag.decompose()
    for tag in head.find_all("meta", attrs={"charset": True}) + head.find_all("meta", attrs={"name": "viewport"}):
        tag.decompose()
    card = head.find("meta", attrs={"name": "twitter:card"})
    if card:
        card["content"] = "summary_large_image"
    # Language versions come from the catalog (every source page with the same slug), not from each page's own
    # list, so a new translation is linked from all its siblings and hreflang always stays reciprocal.
    for tag in head.find_all("link", rel="alternate"):
        tag.decompose()
    siblings = sorted((g for g in catalog if g["slug"] == slug_of(rel_dir)), key=lambda g: LANGS.index(g["lang"]))
    alternates = [{"lang": g["lang"], "href": g["href"]} for g in siblings]
    x_default = next((a["href"] for a in alternates if a["lang"] == "en"), page)
    hreflang = "".join(f'<link rel="alternate" hreflang="{a["lang"]}" href="{a["href"]}">' for a in alternates)
    hreflang += f'<link rel="alternate" hreflang="x-default" href="{x_default}">'
    og_extra = ""
    if not head.find("meta", attrs={"property": "og:site_name"}):
        og_extra += '<meta property="og:site_name" content="CenterMint">'
    if not head.find("meta", attrs={"property": "og:locale"}):
        og_extra += f'<meta property="og:locale" content="{OG_LOCALES[lang]}">'
    if not card:
        og_extra += '<meta name="twitter:card" content="summary_large_image">'
    # Keep the page's own JSON-LD except any BreadcrumbList; one that matches the visible trail is added below.
    jsonld_blocks = [s.string for s in head.find_all("script", type="application/ld+json")
                     if json.loads(s.string).get("@type") != "BreadcrumbList"]
    for s in head.find_all("script", type="application/ld+json"):
        s.decompose()
    canonical = head.find("link", rel="canonical")
    for node in reversed(list(BeautifulSoup(hreflang, "html.parser").contents)):
        canonical.insert_after(node)
    head_meta = "".join(c.decode(formatter=SOURCE_ORDER) if isinstance(c, Tag) else str(c)
                        for c in head.contents if str(c).strip()) + og_extra

    # Links with a lang attribute in a source page's nav are its old hand-made language switcher; the catalog
    # (above) replaces them.
    nav_links = [{"href": a["href"], "text": a.get_text(), "current": a.has_attr("aria-current")}
                 for a in soup.header.nav.find_all("a") if not a.get("lang")]
    home = nav_links[0]["href"]
    crumb = next((a["text"] for a in nav_links if a["current"]), soup.h1.get_text())
    jsonld_blocks.append(as_script(guide_breadcrumb_jsonld(lang, ui["site"]["nav"]["guides"], crumb, page)))
    jsonld = "".join(f'<script type="application/ld+json">{b}</script>' for b in jsonld_blocks)

    main = soup.main
    eyebrow = main.find("p", class_="eyebrow")
    if eyebrow:
        eyebrow.decompose()
    cta = main.find("a", attrs={"data-app-link": True})
    app_url = cta["href"] if cta else "https://apps.apple.com/app/id6760965068"
    main_html = "".join(str(c) for c in main.contents)

    foot = soup.footer
    byline_el = foot.find("p", class_="byline")
    byline = Markup(byline_el.decode_contents()) if byline_el else None
    foot_links = [{"href": a["href"], "text": a.get_text()} for a in foot.find_all("a")]
    copy = foot.find_all("p")[-1].get_text()

    html = env.get_template("guide.html").render(
        home_url=page_url(lang if lang in LANGS else "en"), tabs=tabs_for(lang, ui), current_tab="guides",
        guides_url=section_url(lang, "guides"),
        lang=lang, names=NAMES, ui=ui, rel=rel, v=v, base=BASE, head_meta=Markup(head_meta), jsonld=Markup(jsonld),
        alternates=alternates, nav=nav_links, nav_label=soup.header.nav.get("aria-label", "Navigation"),
        home=home, crumb=crumb, main_html=Markup(main_html), app_url=app_url, badge_w=badge_width(lang),
        foot_links=foot_links, byline=byline, copy=copy,
    )
    out = ROOT / rel_path
    out.parent.mkdir(parents=True, exist_ok=True)
    write_page(out, html)
    return out


def build_sitemap(pages: list[str]) -> None:
    old = (ROOT / "sitemap.xml").read_text(encoding="utf-8")
    locs = re.findall(r"<loc>(.*?)</loc><lastmod>(.*?)</lastmod>", old)
    touched = CHANGED
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    seen = set()
    for loc, lastmod in locs:
        lines.append(f"<url><loc>{loc}</loc><lastmod>{TODAY if loc in touched else lastmod}</lastmod></url>")
        seen.add(loc)
    for loc in pages:
        if loc not in seen:
            lines.append(f"<url><loc>{loc}</loc><lastmod>{TODAY}</lastmod></url>")
    lines.append("</urlset>")
    (ROOT / "sitemap.xml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_llms_full(catalog: list[dict]) -> None:
    """llms-full.txt: the facts an AI answer engine needs, in plain text, generated from the same sources as the pages
    (English copy, the standards table, the price table and the page catalog), so it cannot disagree with them.
    llms.txt stays hand-written and short and points here."""
    en = load_content("en")
    std = json.loads((TOOLS / "content/standards.json").read_text(encoding="utf-8"))
    s = std["langs"]["en"]

    def text(html: str) -> str:
        return re.sub(r"\s+([.,;:!?])", r"\1", BeautifulSoup(html, "html.parser").get_text(" ", strip=True))

    def cell(v: str) -> str:
        v = v.rstrip("*") + (" (sports and non-sports cards)" if v.endswith("*") else "")
        v = {"ONE_WAY": s["one_way"], "NOT_STATED": s["not_stated"], "OFFCUT": s["offcut"]}.get(v, v)
        return "approximately " + v[1:] if v.startswith("~") else v

    L = ["# CenterMint: full reference", "",
         "> " + text(en["hero"]["intro"]), "",
         f"Short summary: https://centermint.app/llms.txt · App Store: https://apps.apple.com/app/id6760965068 · Generated {TODAY}.", "",
         "## Card centering standards (PSA, BGS, CGC)", "",
         text(s["lede"]), "",
         f"Figures copied from the official grading scales, checked {std['checked']}: PSA {std['sources']['psa']} · Beckett {std['sources']['bgs']} · CGC {std['sources']['cgc']}. "
         "Grading companies change their pages; the official page wins. Centering is one of several criteria and meeting a figure does not guarantee a grade.", ""]
    for key, name in (("psa", "PSA"), ("bgs", "BGS (Beckett)"), ("cgc", "CGC Cards")):
        L += [f"### {name}", "", "| Grade | Front | Back |", "|---|---|---|"]
        L += [f"| {g} | {cell(f)} | {cell(b)} |" for g, f, b in std["tables"][key]]
        L += ["", text(s[f"{key}_note"]), ""]
    total = std["mm_total"]
    L += ["### What a ratio like 55/45 means", "", text(s["ratio_p1"]), "",
          f"Example, left + right borders = {total:.1f} mm:", "", "| Ratio | Wider border | Narrower border | Artwork off centre by |", "|---|---|---|---|"]
    L += [f"| {r}/{100 - r} | {total * r / 100:.2f} mm | {total * (100 - r) / 100:.2f} mm | {total * (r - 50) / 100:.2f} mm |" for r in std["mm_ratios"]]
    L += ["", text(s["ratio_p3"]), "", "### Measuring at home", ""]
    L += ["- " + text(m.replace("{calculator}", "").replace("{measure}", "")) for m in s["measure"]]
    L += ["", "### Questions", ""]
    for f in s["faq"]:
        L += [f"**{f['q']}** {f['a']}", ""]
    L += ["## The CenterMint app", "", "### What it does", ""]
    L += ["- " + text(m) for m in en["measure"]["items"]]
    v20 = [g for f in en["new"].get("v20", []) for g in [f] + f.get("more", [])]
    L += ["- " + text(f["title"]) + " (" + text(f["plan"]) + "): " + text(f["body"]) for f in v20]
    L += ["- " + text(f["title"]) + ": " + text(f["body"]) for f in en["new"]["features"]]
    L += ["", "### What it does not do", ""] + ["- " + text(m) for m in en["limits"]["items"]]
    L += ["", text(en["limits"]["privacy"]), "", text(en["limits"]["languages"]), "",
          "### How to measure with the app", ""] + [f"{i + 1}. {text(st)}" for i, st in enumerate(en["howto"]["steps"])]
    L += ["", "### Free and Pro", "", "Free: " + "; ".join(text(x) for x in en["pricing"]["free"]) + ".",
          "Pro: " + "; ".join(text(x) for x in en["pricing"]["pro"]) + ".", "", text(en["pricing"]["note"]), "",
          "| App Store region | Pro monthly | Pro yearly |", "|---|---|---|"]
    for r in ("US", "GB", "CA", "AU", "EU", "JP"):
        cur, m, y = PRICES[r]
        region = "Germany, France, Spain, Italy" if r == "EU" else r
        L.append(f"| {region} | {cur} {m} | {cur} {y} |")
    L += ["", "There is no lifetime purchase. Prices as shown in the App Store when the site was built; the App Store price at purchase applies.", "",
          "### FAQ", ""]
    for q in en["faq"]["items"]:
        L += [f"**{text(q['q'])}** {text(q['a'])}", ""]
    L += ["## Pages", ""]
    for lang in LANGS:
        own = [g for g in catalog if g["lang"] == lang]
        links = [f"[Home]({page_url(lang)})"] + [f"[{'FAQ' if k == 'faq' else k.title()}]({section_url(lang, k)})" for k in SECTIONS]
        links += [f"[{g['title']}]({g['href']})" for g in sorted(own, key=lambda g: GUIDE_ORDER.index(g["slug"]) if g["slug"] in GUIDE_ORDER else 99)]
        L.append(f"- {NAMES[lang]} ({lang}): " + " · ".join(links))
    L += ["", "Independent app by JIAPENG Zhao. Not affiliated with PSA, Beckett (BGS), CGC, Nintendo, Creatures, GAME FREAK or The Pokémon Company. "
          "Contact: qwe911291860@gmail.com.", ""]
    (ROOT / "llms-full.txt").write_text("\n".join(L), encoding="utf-8")
    # llms.txt is hand-written; a release that changes what it says ships its own copy.
    for name in live_releases():
        draft = DRAFTS / f"{name}/llms.txt"
        if draft.exists():
            (ROOT / "llms.txt").write_text(draft.read_text(encoding="utf-8"), encoding="utf-8")


def build_og_source() -> None:
    """tools/og/og.html (rendered to assets/img/og.png by tools/render_og.py) shows the measured sample card."""
    (TOOLS / "og/og.html").write_text(env.get_template("og.html").render(card=CARD), encoding="utf-8")


def main() -> None:
    ui_all = load_ui()
    v = {"css": version("site.css"), "js": version("site.js"), "home": version("assets/js/home.js"), "stage": version("assets/js/stage3d.js"), "flow": version("assets/js/flow.js")}
    pages = []
    for lang in LANGS:
        out = build_home(lang, ui_all, v)
        pages.append(page_url(lang))
        print("home ", out.relative_to(ROOT))
    sources = guide_sources()
    catalog = guide_catalog(sources)
    for lang in LANGS:
        for key in SECTIONS:
            out = build_section(lang, key, ui_all, v, catalog)
            pages.append(section_url(lang, key))
            print("page ", out.relative_to(ROOT))
    for rel_dir, text in sources:
        out = build_guide(rel_dir, text, ui_all, v, catalog)
        pages.append(BASE + str(out.parent.relative_to(ROOT)) + "/")
        print("guide", out.relative_to(ROOT))
    build_sitemap(pages)
    print("sitemap.xml", len(pages), "pages,", len(CHANGED), "changed")
    build_llms_full(catalog)
    print("llms-full.txt")
    build_og_source()
    print("tools/og/og.html")


if __name__ == "__main__":
    main()
