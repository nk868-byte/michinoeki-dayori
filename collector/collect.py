#!/usr/bin/env python3
"""道の駅だより データ収集スクリプト

北海道・東北の道の駅（OpenStreetMap）と、各道県の公式観光サイトに載っている
イベント情報を集めて app/data/*.json に書き出します。標準ライブラリだけで動きます。

安全のためのルール
- 各サイトの robots.txt を守る（禁止されているサイトは取りに行かない）
- 1サイトあたり 1.2 秒以上あけて、1日1回だけ実行する
- 取り込むのは「名前・日付・場所・元ページのURL」などの事実だけ。説明文や写真は保存しない
- 一度読んだページはキャッシュして、同じページを何度も読まない
"""
import calendar, datetime as dt, hashlib, html, json, math, pathlib, re, sys, time
import urllib.error, urllib.parse, urllib.request, urllib.robotparser

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT.parent / "app" / "data"
CACHE = ROOT / "cache"
UA = "michinoeki-dayori/1.0 (personal family calendar; runs once a day)"
DELAY = 1.2
JST = dt.timezone(dt.timedelta(hours=9))
NOW = dt.datetime.now(JST)
TODAY = NOW.date()
HORIZON = TODAY + dt.timedelta(days=150)
MAX_DETAILS = 260   # 1サイトあたりの詳細ページ上限（python collect.py 100 のように変更可）

PREF_FULL = {"北海道": "北海道", "青森": "青森県", "岩手": "岩手県", "宮城": "宮城県", "秋田": "秋田県", "山形": "山形県", "福島": "福島県"}
LOG = []
def log(msg):
    LOG.append(msg)
    print(msg, flush=True)

# ---------------------------------------------------------------- fetching
_robots, _last = {}, {}

def allowed(url):
    p = urllib.parse.urlsplit(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            req = urllib.request.Request(base + "/robots.txt", headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as r:
                rp.parse(r.read().decode("utf-8", "replace").splitlines())
        except urllib.error.HTTPError as e:
            rp.parse([] if e.code in (404, 410) else ["User-agent: *", "Disallow: /"])
        except Exception:
            rp.parse(["User-agent: *", "Disallow: /"])
        _robots[base] = rp
    return _robots[base].can_fetch(UA, url)

def fetch(url, max_age_days=0, binary=False):
    key = hashlib.sha1(url.encode()).hexdigest()
    f = CACHE / key
    if max_age_days and f.exists() and time.time() - f.stat().st_mtime < max_age_days * 86400:
        return f.read_bytes() if binary else f.read_text("utf-8")
    if not allowed(url):
        log(f"  robots.txt で禁止されているため取得しません: {url}")
        return None
    host = urllib.parse.urlsplit(url).netloc
    wait = DELAY - (time.time() - _last.get(host, 0))
    if wait > 0:
        time.sleep(wait)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja"})
        with urllib.request.urlopen(req, timeout=45) as r:
            body = r.read()
            charset = r.headers.get_content_charset() or "utf-8"
    except Exception as e:
        _last[host] = time.time()
        log(f"  取得失敗 {url}: {e}")
        return None
    _last[host] = time.time()
    CACHE.mkdir(parents=True, exist_ok=True)
    if binary:
        f.write_bytes(body)
        return body
    text = body.decode(charset, "replace")
    f.write_text(text, "utf-8")
    return text

# ---------------------------------------------------------------- text helpers
ZEN = str.maketrans("０１２３４５６７８９／．：～〜－―‐−（）　", "0123456789/.:~~----() ")

def clean(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()

def norm(s):
    return (s or "").translate(ZEN)

def keyname(s):
    s = norm(clean(s))
    return re.sub(r"[\s「」『』・･\-()【】]|道の駅", "", s)

def kv_pairs(h):
    out = {}
    for m in re.finditer(r"(?s)<(dt|th)[^>]*>(.*?)</\1>\s*<(dd|td)[^>]*>(.*?)</\3>", h or ""):
        k, v = clean(m.group(2)), clean(m.group(4))
        if k and len(k) <= 20 and k not in out:
            out[k] = v
    return out

DATE_KEYS = r"開催期間|開催日時|開催日|日\s*時|期\s*間|日\s*程"
PLACE_KEYS = r"開催場所|会\s*場|場\s*所"

def text_field(h, keys):
    """本文に「◆開催日／○○」のように書かれている項目を取り出す"""
    t = html.unescape(re.sub(r"<br\s*/?>|</p>|</li>|</div>", "\n", h or ""))
    t = norm(re.sub(r"<[^>]+>", " ", t))
    m = re.search(r"(?:^|[\n◆■●・【\[])\s*(?:" + keys + r")\s*[】\]]?\s*[／/:：]\s*([^\n]{2,80})", t)
    return m.group(1).strip() if m else ""

def pick(kv, *keys):
    for k, v in kv.items():
        if v and any(x in k for x in keys):
            return v
    return ""

def num(x):
    try:
        v = float(x)
        return v if v else None
    except (TypeError, ValueError):
        return None

DATE_RE = re.compile(r"(?:(?P<y>\d{4})\s*[年/]\s*)?(?:(?P<m>\d{1,2})\s*(?:月|/)\s*)?(?P<d>\d{1,2})(?P<j>\s*日(?![間本曜]))?")
YM_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月(?!\s*\d)")

def parse_range(text, today=TODAY):
    """日本語の開催期間を (開始日, 終了日) にする。読めなければ None。"""
    t = norm(text or "")
    t = re.sub(r"'(\d{2})\.(\d{1,2})\.(\d{1,2})", lambda m: f"20{m[1]}年{m[2]}月{m[3]}日", t)
    t = re.sub(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", r"\1年\2月\3日", t)
    t = re.sub(r"\d{1,2}:\d{2}", " ", t)
    dates, y, mo = [], None, None
    for m in DATE_RE.finditer(t):
        if not (m["m"] or m["j"]):
            continue
        if m["m"] is None and mo is None:
            continue
        mm = int(m["m"]) if m["m"] else mo
        dd = int(m["d"])
        if m["y"]:
            yy = int(m["y"])
        elif y is None:
            yy = today.year if mm >= today.month - 4 else today.year + 1
        else:
            yy = y + 1 if (mo and mm < mo) else y
        try:
            d = dt.date(yy, mm, dd)
        except ValueError:
            continue
        y, mo = yy, mm
        dates.append(d)
    for m in YM_RE.finditer(t):
        yy, mm = int(m[1]), int(m[2])
        if 1 <= mm <= 12:
            dates.append(dt.date(yy, mm, calendar.monthrange(yy, mm)[1]))
    if not dates:
        return None
    return min(dates), max(dates)

CAT_RULES = [
    ("light", r"イルミ|ライトアップ|ツリー|クリスマス|光|灯|キャンドル|ランタン|ストーブ列車"),
    ("festival", r"祭|まつり|フェスティバル|フェス|花火|どんど|神事|踊|かまくら|雪像|カーニバル"),
    ("market", r"朝市|マルシェ|物産|即売|フリマ|フリーマーケット|直売|売り出し|初売|よ市|市場|市$|市[（(【 ]"),
    ("food", r"グルメ|食|フェア|そば|蕎麦|ラーメン|鍋|ワイン|酒|カフェ|スイーツ|牡蠣|かき|味覚|ジンギスカン|カレー|寿司|海鮮|ビール"),
]
def categorize(title):
    for cat, rx in CAT_RULES:
        if re.search(rx, title):
            return cat
    return "other"

# ---------------------------------------------------------------- geocoding (国土地理院)
def geocode(q):
    if not q:
        return None
    txt = fetch("https://msearch.gsi.go.jp/address-search/AddressSearch?q=" + urllib.parse.quote(q), max_age_days=365)
    try:
        arr = json.loads(txt or "[]")
    except ValueError:
        return None
    for a in arr[:5]:
        title = (a.get("properties") or {}).get("title", "")
        if title in PREF_FULL.values():   # 県名だけの一致は位置が粗すぎるので使わない
            continue
        lon, lat = a["geometry"]["coordinates"]
        if 36.7 <= lat <= 45.8 and 139.0 <= lon <= 146.2:
            return round(lat, 5), round(lon, 5)
    return None

def locate(ev):
    if ev.get("lat") and ev.get("lon"):
        return
    full = PREF_FULL[ev["pref"]]
    cands = []
    if ev.get("addr"):
        a = re.sub(r"〒?\d{3}-?\d{4}", "", norm(ev["addr"])).strip()
        cands.append(a if a.startswith(full) else full + a)
    for v in re.findall(r"[(（]([^)）]{2,30})[)）]", norm(ev.get("venue", ""))):
        cands.append(v if v.startswith(full) else full + v)
    if ev.get("venue"):
        v = re.sub(r"[(（].*?[)）]", "", norm(ev["venue"])).split(" ")[0][:30]
        if v:
            cands.append(full + v)
    if ev.get("area") and re.search(r"[市町村区郡]$", ev["area"]):
        cands.append(full + ev["area"])
    for q in cands:
        r = geocode(q)
        if r:
            ev["lat"], ev["lon"] = r
            return

# ---------------------------------------------------------------- 道の駅（OpenStreetMap / ODbL）
OVERPASS = ("https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter")

def overpass(i):
    """1県分の「道の駅」を取得。7日間はキャッシュを使う。"""
    f = CACHE / f"osm-{i}.json"
    if f.exists() and time.time() - f.stat().st_mtime < 7 * 86400:
        return json.loads(f.read_text("utf-8"))
    q = f'[out:json][timeout:90];area["ISO3166-2"="JP-0{i}"]->.a;nwr["name"~"道の駅"](area.a);out center tags;'
    for n in range(6):
        try:
            req = urllib.request.Request(OVERPASS[n % 2], data=urllib.parse.urlencode({"data": q}).encode(), headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=110) as r:
                els = json.load(r)["elements"]
            if els:
                CACHE.mkdir(parents=True, exist_ok=True)
                f.write_text(json.dumps(els, ensure_ascii=False), "utf-8")
                return els
        except Exception as e:
            log(f"  Overpass 再試行 ({i}): {e}")
        time.sleep(10)
    return None

def load_stations():
    prev = OUT / "stations.json"
    old = json.loads(prev.read_text("utf-8")) if prev.exists() else []
    out = []
    for i, pref in enumerate(PREF_FULL, 1):
        els = overpass(i)
        if els is None:      # 取れなかった県は前回のデータを使う
            out += [s for s in old if s["pref"] == pref and s["id"].startswith("o")]
            continue
        pts = []
        for e in els:
            g = e["tags"]
            name = norm(g["name"]).strip()
            core = g.get("highway") in ("services", "rest_area")
            if g.get("highway") in ("bus_stop", "traffic_signals") or g.get("public_transport") or "旧" in name[:2]:
                continue
            if re.search(r"予定|建設中|閉館|駐車場|トイレ|前$|入口|交差点", name) or keyname(name) == "":
                continue
            if not core and not name.startswith("道の駅"):
                continue
            c = e.get("center") or e
            base = re.sub(r"\s+", " ", re.sub(r"^道の駅\s*", "", name)).translate(str.maketrans("", "", "「」『』")).strip()
            pts.append({"core": core, "name": base, "lat": c["lat"], "lon": c["lon"], "url": g.get("website") or "", "oid": e["type"][0] + str(e["id"])})
        pts.sort(key=lambda p: (not p["core"], len(p["name"])))
        kept = []
        for p in pts:
            k = keyname(p["name"])
            dup = None
            for q in kept:
                d = math.hypot((p["lat"] - q["lat"]) * 111, (p["lon"] - q["lon"]) * 85)
                kq = keyname(q["name"])
                if d < 0.6 or (d < 3 and (k in kq or kq in k)):
                    dup = q
                    break
            if dup:
                dup["url"] = dup["url"] or p["url"]
            else:
                kept.append(p)
        out += [{"id": "o" + p["oid"], "name": p["name"], "pref": pref, "city": "", "lat": round(p["lat"], 5),
                 "lon": round(p["lon"], 5), "url": p["url"], "f": []} for p in kept]
        log(f"  {pref}: 道の駅 {len(kept)}")
    out = list({s["id"]: s for s in out}.values())   # 県境で重複して返る駅をまとめる
    log(f"道の駅: {len(out)} か所")
    return out

# ---------------------------------------------------------------- event sources
def ev_base(src, pref, **kw):
    d = {"src": src, "pref": pref, "venue": "", "addr": "", "area": "", "lat": None, "lon": None, "dtext": ""}
    d.update(kw)
    return d

def src_iwate():
    """いわての旅：サイトが公開しているイベントAPI（The Events Calendar REST API）"""
    out, page = [], 1
    while page <= 40:
        q = urllib.parse.urlencode({"start_date": TODAY.isoformat(), "end_date": HORIZON.isoformat(), "per_page": 50, "page": page})
        txt = fetch("https://iwatetabi.jp/wp-json/tribe/events/v1/events?" + q)
        if not txt:
            break
        try:
            data = json.loads(txt)
        except ValueError:
            break
        for e in data.get("events", []):
            v = e.get("venue") or {}
            if isinstance(v, list):
                v = v[0] if v else {}
            s = (e.get("start_date") or "")[:10]
            en = (e.get("end_date") or "")[:10] or s
            out.append(ev_base("いわての旅", "岩手", t=clean(e.get("title")), s=s, e=en, url="",   # リンクには事前の届け出が必要なため付けない
                              
                               venue=clean(v.get("venue")), addr=clean(" ".join(x for x in [v.get("city"), v.get("address")] if x)),
                               area=clean(v.get("city")), lat=num(v.get("geo_lat")), lon=num(v.get("geo_lng"))))
        if page >= int(data.get("total_pages") or 1):
            break
        page += 1
    return out

def src_lsc(label, pref, start_url, link_to=None):
    """北海道・青森・山形の公式観光サイト（同じ仕組みの一覧ページ＋詳細ページ）"""
    items, seen, url, pages = [], set(), start_url, 0
    while url and pages < 60:
        h = fetch(url)
        pages += 1
        if not h:
            break
        prev = 0
        for m in re.finditer(r'href="((?:https?://[^"]+/)?(?:event/)?detail_(\d+)\.html)"[^>]*?title="([^"]*)"', h):
            seg, prev = h[prev:m.start()], m.end()
            if m.group(2) in seen:
                continue
            seen.add(m.group(2))
            tm = re.findall(r"(?s)<time[^>]*>(.*?)</time>", seg)
            ar = re.findall(r"<li[^>]*>([^<]{1,20})</li>", seg)
            items.append({"url": urllib.parse.urljoin(url, m.group(1)), "t": clean(m.group(3)),
                          "ltime": clean(tm[-1]) if tm else "", "area": clean(ar[-1]) if ar else ""})
        nm = re.search(r'<a[^>]+href="([^"]+)"[^>]*rel="next"', h) or re.search(r'<a[^>]+rel="next"[^>]*href="([^"]+)"', h)
        nxt = urllib.parse.urljoin(url, nm.group(1)) if nm else None
        url = nxt if nxt and nxt != url else None
    log(f"  {label}: 一覧 {len(items)} 件（{pages} ページ）")
    out, details = [], 0
    for it in items:
        r = parse_range(it["ltime"])
        if r and (r[0] > HORIZON or r[0] < TODAY - dt.timedelta(days=400)):
            continue
        if r and r[1] < TODAY and "…" not in it["ltime"]:   # 一覧の日付だけで終了済みとわかるもの
            continue
        if details >= MAX_DETAILS:
            break
        h = fetch(it["url"], max_age_days=7)
        details += 1
        kv = kv_pairs(h)
        dtext = pick(kv, "開催期間", "開催日", "期間", "日時", "日程") or text_field(h, DATE_KEYS) or it["ltime"]
        rr = parse_range(dtext) or r
        if not rr or rr[1] < TODAY:
            continue
        out.append(ev_base(label, pref, t=it["t"], s=rr[0].isoformat(), e=rr[1].isoformat(), url=link_to or it["url"],
                           venue=pick(kv, "開催場所", "会場", "場所"), addr=pick(kv, "所在地", "住所"),
                           area=it["area"], dtext=dtext[:80]))
    return out

def src_hokkaido_station_news(stations):
    """北の道の駅（北海道地区「道の駅」連絡会）：各駅のお知らせ（WordPress の公開API）"""
    cats = {}
    for p in range(1, 10):
        txt = fetch(f"https://hokkaido-michinoeki.jp/wp-json/wp/v2/categories?per_page=100&page={p}&_fields=id,name")
        if not txt:
            break
        arr = json.loads(txt)
        for c in arr:
            cats[c["id"]] = html.unescape(c["name"])
        if len(arr) < 100:
            break
    txt = fetch("https://hokkaido-michinoeki.jp/wp-json/wp/v2/posts?per_page=100&_fields=id,date,link,title,categories")
    posts = json.loads(txt or "[]")
    hk = [(keyname(s["name"]), s["id"]) for s in stations if s["pref"] == "北海道"]
    hk.sort(key=lambda x: -len(x[0]))
    out = []
    for p in posts:
        date = p["date"][:10]
        if date < (TODAY - dt.timedelta(days=45)).isoformat():
            continue
        names = [cats.get(c, "") for c in p.get("categories", [])]
        title = clean(p["title"]["rendered"])
        sid = None
        for n in names:
            if n.endswith("からのお知らせ"):
                k = keyname(n[: -len("からのお知らせ")])
                sid = next((i for nm, i in hk if nm and (nm in k or k in nm)), None)
                if sid:
                    break
        if not sid:
            k = keyname(title)
            sid = next((i for nm, i in hk if len(nm) >= 2 and nm in k), None)
        if not sid:
            continue
        kind = "closed" if ("営業時間・休館情報" in names or re.search(r"休|閉鎖|営業時間", title)) else "info"
        out.append({"st": sid, "t": title, "date": date, "url": p["link"], "kind": kind})
    log(f"  北の道の駅: お知らせ {len(out)} 件")
    return out

# ---------------------------------------------------------------- main
def link_station(ev, stations_by_pref):
    text = keyname(ev["t"] + " " + ev.get("venue", "") + " " + ev.get("addr", ""))
    raw = ev["t"] + ev.get("venue", "") + ev.get("addr", "")
    if "道の駅" not in raw:
        return None
    for k, s in stations_by_pref.get(ev["pref"], []):
        if len(k) >= 2 and k in text:
            return s
    return None

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    stations = load_stations()
    by_pref = {}
    for s in stations:
        by_pref.setdefault(s["pref"], []).append((keyname(s["name"]), s))
    for v in by_pref.values():
        v.sort(key=lambda x: -len(x[0]))

    sources = [
        ("いわての旅", "", src_iwate),
        ("HOKKAIDO LOVE!", "https://www.visit-hokkaido.jp/event/", lambda: src_lsc("HOKKAIDO LOVE!", "北海道", "https://www.visit-hokkaido.jp/event/index.html")),
        ("Amazing AOMORI", "https://aomori-tourism.com/event/", lambda: src_lsc("Amazing AOMORI", "青森", "https://aomori-tourism.com/event/index.html")),
        ("やまがたへの旅", "https://yamagatakanko.com/", lambda: src_lsc("やまがたへの旅", "山形", "https://yamagatakanko.com/festivals/", link_to="https://yamagatakanko.com/")),
    ]
    events, meta_sources = [], []
    old = lambda n: json.loads((OUT / n).read_text("utf-8")) if (OUT / n).exists() else []
    for name, home, fn in sources:
        log(f"[{name}]")
        try:
            got = fn()
        except Exception as e:
            log(f"  エラー: {e}")
            got = []
        if not got:   # 取得できなかった日は、前回の分のうち終わっていないものを残す
            got = [e for e in old("events.json") if e["src"] == name and e["e"] >= TODAY.isoformat()]
            log("  取得できなかったため前回の分を使います")
        log(f"  → {len(got)} 件")
        meta_sources.append({"name": name, "url": home, "count": len(got)})
        events += got

    # 重複を除く・道の駅との紐づけ・ジャンル・位置
    seen, final = set(), []
    for ev in events:
        if not ev.get("t") or not ev.get("s") or re.search(r"中止|延期", ev["t"]):
            continue
        k = (keyname(ev["t"]), ev["s"])
        if k in seen:
            continue
        seen.add(k)
        st = link_station(ev, by_pref)
        ev["st"] = st["id"] if st else None
        if st and not ev.get("lat"):
            ev["lat"], ev["lon"] = st["lat"], st["lon"]
        ev["cat"] = categorize(ev["t"])
        final.append(ev)
    log(f"位置を調べています（{len(final)} 件）…")
    for ev in final:
        locate(ev)
    final.sort(key=lambda e: (e["s"], e["e"], e["t"]))
    for i, ev in enumerate(final):
        ev["id"] = "e" + hashlib.sha1(((ev["url"] or "") + ev["s"] + ev["t"]).encode()).hexdigest()[:8]
        ev["long"] = (dt.date.fromisoformat(ev["e"]) - dt.date.fromisoformat(ev["s"])).days > 45
        ev["dtext"] = ""   # 元の文章は保存しない
        for k in ("lat", "lon"):
            if ev[k] is not None:
                ev[k] = round(ev[k], 5)

    news = []
    try:
        news = src_hokkaido_station_news(stations)
    except Exception as e:
        log(f"  北の道の駅 エラー: {e}")
    news = news or old("news.json")
    meta_sources.append({"name": "北の道の駅（お知らせ）", "url": "https://hokkaido-michinoeki.jp/", "count": len(news)})

    meta = {
        "updated": NOW.strftime("%Y-%m-%dT%H:%M:%S+09:00"),
        "sources": meta_sources,
        "stations_source": "© OpenStreetMap contributors (ODbL)",
        "skipped": [{"name": "ふくしまの旅（福島県観光物産交流協会）", "url": "https://www.tif.ne.jp/", "reason": "robots.txt で自動取得が禁止されているため"},
                    {"name": "アキタファン（秋田県）", "url": "https://akita-fun.jp/", "reason": "個別ページへのリンクに申請が必要なため"},
                    {"name": "宮城まるごと探訪（宮城県観光連盟）", "url": "https://www.miyagi-kankou.or.jp/", "reason": "掲載に連絡が必要なため"}],
        "geocoder": "国土地理院 地名・住所検索API",
    }
    dump = lambda name, obj: (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), "utf-8")
    dump("stations.json", stations)
    dump("events.json", final)
    dump("news.json", news)
    dump("meta.json", meta)
    located = sum(1 for e in final if e["lat"])
    log(f"完了: イベント {len(final)} 件（地図に出せるもの {located} 件）・道の駅 {len(stations)} か所・お知らせ {len(news)} 件")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        MAX_DETAILS = int(sys.argv[1])
    main()
