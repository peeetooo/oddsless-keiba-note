"""yahoo_collect.py - Yahoo競馬(スポーツナビ)から結果・出馬表を収集する (netkeibaは使わない)
  python -X utf8 scripts/yahoo_collect.py            # 本番(中断→再実行で続きから)
  python -X utf8 scripts/yahoo_collect.py --reparse  # 通信なしでキャッシュから解析だけやり直す
  python -X utf8 scripts/yahoo_collect.py --test <yid> ...  # 指定レースの結果/出馬表だけ取得・解析

順番:
  1) 月間日程 2023年1月〜今月 (開催日IDと日付の一覧)
  2) 結果: 中山・阪神・京都・中京 の 2026→2025→2024年
  3) 出馬表: 上の4場2024〜2026のうち data/raw に無いレース (出走馬全員の血統が既知ならスキップ)
  4) 結果: 残り (他6場の2026→2023年 と 上の4場の2023年)

アクセスのルール: 直列・1リクエストごとに 2.0秒+0〜1秒。取得HTMLは data/yahoo_cache/<種別>/<id>.html.gz に保存し、
キャッシュにあるものは二度と取りに行かない。HTTP 400/403/429/5xx で即3時間休止、4回続いたら終了。
404 は「存在しない」として記録 (<id>.404) し再試行しない。期待する表が無いページが3回続いたら同じく休止。
出力: data/yahoo_result/<yid>.json, data/yahoo_denma/<yid>.json, data/yahoo_days.json
ログ: data/yahoo_collect.log  進捗: data/yahoo_collect_progress.json
"""
import sys, re, json, time, gzip, random, datetime, html as htmllib
import urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CACHE = DATA / "yahoo_cache"
RES_DIR, DEN_DIR = DATA / "yahoo_result", DATA / "yahoo_denma"
LOG = DATA / "yahoo_collect.log"
PROG = DATA / "yahoo_collect_progress.json"
DAYS = DATA / "yahoo_days.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}
BASE = "https://sports.yahoo.co.jp"
PLACES = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京",
          "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉"}
MAIN4 = ["06", "09", "08", "07"]
OTHER6 = ["05", "10", "04", "03", "01", "02"]
SLEEP_BASE, SLEEP_JITTER = 2.0, 1.0
HALT_SEC = 3 * 3600
EXPECT = {"result": "競走成績", "denma": "denma_list", "monthly": "hr-tableSchedule"}
JST = datetime.timezone(datetime.timedelta(hours=9))

def today():
    return datetime.datetime.now(JST).date()

def log(msg):
    line = f"{datetime.datetime.now():%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")

# ---------------------------------------------------------------- 通信
class Halt(Exception):
    pass

STATS = {"req": 0, "ok": 0, "bad_streak": 0}
_last = [0.0]

def cache_path(kind, key):
    return CACHE / kind / f"{key}.html.gz"

def cached(kind, key):
    p = cache_path(kind, key)
    if p.exists():
        return gzip.decompress(p.read_bytes()).decode("utf-8", errors="replace")
    return None

def is_cancel(kind, key):
    return (CACHE / kind / f"{key}.cancel").exists()

def is_404(kind, key):
    return (CACHE / kind / f"{key}.404").exists()

def get(kind, key, url):
    """キャッシュ優先で取得。存在しない(404)なら None。異常なら Halt。"""
    h = cached(kind, key)
    if h is not None:
        return h
    if is_404(kind, key) or is_cancel(kind, key):
        return None
    wait = SLEEP_BASE + random.random() * SLEEP_JITTER - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    STATS["req"] += 1
    try:
        r = urllib.request.urlopen(urllib.request.Request(BASE + url, headers=UA), timeout=30)
        body = r.read(); final = r.geturl()
    except urllib.error.HTTPError as e:
        _last[0] = time.time()
        if e.code == 404:
            (CACHE / kind).mkdir(parents=True, exist_ok=True)
            (CACHE / kind / f"{key}.404").write_text("404")
            return None
        raise Halt(f"HTTP {e.code} {url}")
    except Exception as e:
        _last[0] = time.time()
        raise Halt(f"{type(e).__name__}: {e} {url}")
    _last[0] = time.time()
    h = body.decode("utf-8", errors="replace")
    if "/error/notfound" in final:
        (CACHE / kind).mkdir(parents=True, exist_ok=True)
        (CACHE / kind / f"{key}.404").write_text("notfound")
        return None
    if EXPECT[kind] not in h and "hr-predictRaceInfo" in h:
        # レースページとしては正常(ヘッダあり)だが結果表が無い = 中止・不成立。記録して取り直さない。連続カウントにも入れない
        m = re.search(r"([^<>]{0,20}中止[^<>]{0,10})", h)
        (CACHE / kind).mkdir(parents=True, exist_ok=True)
        (CACHE / kind / f"{key}.cancel").write_text(m.group(1).strip() if m else "no table", encoding="utf-8")
        log(f"  中止・不成立として記録: {url} ({m.group(1).strip() if m else '表なし'})")
        return None
    if EXPECT[kind] not in h:
        STATS["bad_streak"] += 1
        log(f"  期待する表が無いページ ({STATS['bad_streak']}回連続) {url}")
        if STATS["bad_streak"] >= 3:
            STATS["bad_streak"] = 0
            raise Halt(f"表の無いページが3回連続 {url}")
        bad = PROG_DATA.setdefault("bad", {})
        bad[f"{kind}/{key}"] = bad.get(f"{kind}/{key}", 0) + 1
        return None
    STATS["bad_streak"] = 0; STATS["ok"] += 1
    (CACHE / kind).mkdir(parents=True, exist_ok=True)
    cache_path(kind, key).write_bytes(gzip.compress(body))
    return h

# ---------------------------------------------------------------- 解析
def strip(s):
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()

def clean(h):
    return re.sub(r"<script.*?</script>|<style.*?</style>|<svg.*?</svg>", "", h, flags=re.S)

def num(s, f=int):
    try:
        return f(str(s).replace(",", ""))
    except Exception:
        return None

def parse_header(h, yid):
    d = {"yid": yid, "race_id": "20" + yid, "place": PLACES.get(yid[2:4]),
         "kai": int(yid[4:6]), "day": int(yid[6:8]), "r": int(yid[8:10])}
    i = h.find("hr-predictRaceInfo__date"); j = h.find("hr-predictRaceInfo__title", i)
    texts = [strip(t) for t in re.findall(r'hr-predictRaceInfo__text">(.*?)</div>', h[i:j], re.S)] if i >= 0 else []
    dm = re.search(r"(\d{4})年(\d+)月(\d+)日", " ".join(texts))
    d["date"] = f"{dm.group(1)}-{int(dm.group(2)):02d}-{int(dm.group(3)):02d}" if dm else None
    st = re.search(r"(\d{1,2}:\d{2})発走", " ".join(texts))
    d["start_time"] = st.group(1) if st else None
    t = re.search(r'hr-predictRaceInfo__title">(.*?)(?:<span|</h2>)', h, re.S)
    d["race_name"] = strip(t.group(1)) if t else ""
    sm = re.search(r'hr-predictRaceInfo__status">(.*?)</div>\s*</div>', h, re.S)
    spans = [strip(s) for s in re.findall(r'<span class="hr-predictRaceInfo__text">(.*?)</span>', sm.group(1), re.S)] if sm else []
    d["course_text"] = spans[0] if spans else ""
    ct = d["course_text"]
    d["course_type"] = "障" if "障害" in ct else ("ダ" if "ダート" in ct else ("芝" if "芝" in ct else None))
    dist = re.search(r"(\d{3,4})m", ct)
    d["distance"] = int(dist.group(1)) if dist else None
    d["direction"] = "右" if "右" in ct else ("左" if "左" in ct else ("直線" if "直線" in ct else None))
    d["weather"] = d["baba"] = None
    for s in spans:
        if s.startswith("天気"): d["weather"] = s.split("：", 1)[-1].strip()
        if s.startswith("馬場"): d["baba"] = s.split("：", 1)[-1].strip()
    d["conditions"] = [s for s in spans[1:] if not s.startswith(("天気", "馬場"))]
    return d

def parse_payouts(h):
    out = {}
    for tb in re.findall(r'<table[^>]*class="hr-tableLeftTop"[^>]*>(.*?)</table>', h, re.S):
        label = None
        for tr in re.findall(r"<tr>(.*?)</tr>", tb, re.S):
            th = re.search(r'scope="row"[^>]*>(.*?)</th>', tr, re.S)
            if th: label = strip(th.group(1))
            tds = [strip(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if not label or len(tds) < 2: continue
            out.setdefault(label, []).append({"nums": [num(x) for x in tds[0].split("-")],
                                              "pay": num(tds[1].replace("円", "")),
                                              "ninki": num(tds[2]) if len(tds) > 2 else None})
    return out

def parse_result(h, yid):
    h = clean(h)
    d = parse_header(h, yid)
    d["payouts"] = parse_payouts(h)
    sec = h[h.find("競走成績"):]
    rows = []
    for tr in re.findall(r'<tr class="hr-table__row">(.*?)</tr>', sec, re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if len(tds) < 9: continue
        main = lambda s: strip(re.sub(r"<p>.*?</p>", "", s, flags=re.S))
        sub = lambda s: (lambda m: strip(m.group(1)) if m else "")(re.search(r"<p>(.*?)</p>", s, re.S))
        hid = re.search(r"/directory/horse/(\d+)/", tds[3])
        jid = re.search(r"/directory/jockey/(\d+)/", tds[6])
        tid = re.search(r"/directory/trainer/(\d+)/", tds[8])
        info = sub(tds[3]).split("/")
        passage = [int(x) for x in re.findall(r"\d+", main(tds[5]))]
        odds = re.search(r"\(([\d.]+)\)", sub(tds[7]))
        wt = sub(tds[6])
        rows.append({
            "rank": main(tds[0]), "waku": num(main(tds[1])), "umaban": num(main(tds[2])),
            "horse_id": hid.group(1) if hid else None, "name": main(tds[3]),
            "sex_age": info[0] if info else "", "body_weight": info[1] if len(info) > 1 else "",
            "blinker": len(info) > 2 and info[2] == "B",
            "time": main(tds[4]), "margin": sub(tds[4]),
            "passage": passage, "agari": sub(tds[5]),
            "jockey": main(tds[6]), "jockey_id": jid.group(1) if jid else None,
            "weight": re.sub(r"[^\d.]", "", wt), "weight_mark": re.sub(r"[\d.]", "", wt),
            "ninki": num(main(tds[7])), "odds": num(odds.group(1), float) if odds else None,
            "trainer": main(tds[8]), "trainer_id": tid.group(1) if tid else None,
        })
    d["rows"] = rows
    return d

def parse_denma(h, yid):
    h = clean(h)
    d = parse_header(h, yid)
    rows = []
    for m in re.finditer(r'<tr class="hr-table__row" data-uma-ban="(\d+)"[^>]*>(.*?)</tr>', h, re.S):
        tr = m.group(2)
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if len(tds) < 8: continue
        main = lambda s: strip(re.sub(r"<p>.*?</p>", "", s, flags=re.S))
        sub = lambda s: (lambda x: strip(x.group(1)) if x else "")(re.search(r"<p>(.*?)</p>", s, re.S))
        hid = re.search(r"/directory/horse/(\d+)/", tds[2])
        jid = re.search(r"/directory/jockey/(\d+)/", tds[3])
        ped = strip(tds[5])
        f = re.search(r"父：\s*(.*?)\s*母：", ped); mo = re.search(r"(?<!\()母：\s*(.*?)\s*\(", ped)
        mf = re.search(r"母父：\s*(.*?)\s*\)", ped)
        sa = sub(tds[2]).split("/")
        wt = sub(tds[3])
        om = re.search(r"(\d+)?\s*\(\s*([\d.]+)\s*\)", strip(tds[7]))
        rows.append({
            "umaban": int(m.group(1)), "waku": num(main(tds[0])), "horse_id": hid.group(1) if hid else None,
            "name": main(tds[2]), "sex_age": sa[0] if sa else "", "color": sa[1] if len(sa) > 1 else "",
            "jockey": main(tds[3]), "jockey_id": jid.group(1) if jid else None,
            "weight": re.sub(r"[^\d.]", "", wt), "trainer": main(tds[4]), "trainer_belong": sub(tds[4]).strip("()"),
            "sire": f.group(1) if f else None, "dam": mo.group(1) if mo else None, "damsire": mf.group(1) if mf else None,
            "body_weight": strip(tds[6]), "ninki": num(om.group(1)) if om and om.group(1) else None,
            "odds": num(om.group(2), float) if om else None, "status_text": strip(tds[7]),
        })
    d["rows"] = rows
    return d

def parse_monthly(h, year, month):
    """{day_id(8桁): 'YYYY-MM-DD'}"""
    out = {}
    for m in re.finditer(r'hr-tableSchedule__data--date"[^>]*>\s*(\d+)日.*?(?=hr-tableSchedule__data--date"|</tbody>)', h, re.S):
        dd = int(m.group(1))
        for did in re.findall(r"/keiba/race/list/(\d{8})", m.group(0)):
            out[did] = f"{year}-{month:02d}-{dd:02d}"
    return out

# ---------------------------------------------------------------- 処理
PROG_DATA = {}

def save_prog():
    PROG_DATA["requests_total"] = PROG_DATA.get("requests_base", 0) + STATS["req"]
    PROG_DATA["updated"] = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}"
    json.dump(PROG_DATA, open(PROG, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

def write_json(p, d):
    p.parent.mkdir(parents=True, exist_ok=True)
    json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

def do_result(yid):
    """戻り値: 'ok' / 'none'(存在しない) / 'bad'"""
    if (RES_DIR / f"{yid}.json").exists():
        return "ok"
    if PROG_DATA.get("bad", {}).get(f"result/{yid}", 0) >= 2:
        return "bad"
    h = get("result", yid, f"/keiba/race/result/{yid}")
    if h is None:
        return "none" if is_404("result", yid) or is_cancel("result", yid) else "bad"
    d = parse_result(h, yid)
    if not d["rows"]:
        log(f"  {yid} 結果表を解析できず"); return "bad"
    write_json(RES_DIR / f"{yid}.json", d)
    return "ok"

def do_denma(yid):
    if (DEN_DIR / f"{yid}.json").exists():
        return "ok"
    if PROG_DATA.get("bad", {}).get(f"denma/{yid}", 0) >= 2:
        return "bad"
    h = get("denma", yid, f"/keiba/race/denma/{yid}")
    if h is None:
        return "none" if is_404("denma", yid) or is_cancel("denma", yid) else "bad"
    d = parse_denma(h, yid)
    if not d["rows"]:
        log(f"  {yid} 出馬表を解析できず"); return "bad"
    write_json(DEN_DIR / f"{yid}.json", d)
    return "ok"

def load_days():
    return json.load(open(DAYS, encoding="utf-8")) if DAYS.exists() else {}

def step_monthly():
    days = load_days()
    t = today()
    y, mth = 2023, 1
    while (y, mth) <= (t.year, t.month):
        key = f"{y}-{mth:02d}"
        h = get("monthly", key, f"/keiba/schedule/monthly?year={y}&month={mth}")
        if h:
            days.update(parse_monthly(clean(h), y, mth))
        y, mth = (y + 1, 1) if mth == 12 else (y, mth + 1)
    json.dump(dict(sorted(days.items())), open(DAYS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    log(f"開催日一覧: {len(days)}日")
    return days

def target_days(days, places, years):
    """過去(今日より前)の開催日だけ、場→年(新しい順)→日付順"""
    t = today().isoformat()
    out = []
    for pc in places:
        for y in years:
            ds = sorted((did for did, dt in days.items() if did[2:4] == pc and dt.startswith(str(y)) and dt < t),
                        key=lambda x: days[x])
            out += [(pc, y, ds)]
    return out

def step_results(days, places, years, label):
    for pc, y, ds in target_days(days, places, years):
        key = f"res:{pc}:{y}"
        if key in PROG_DATA.get("done", []):
            continue
        n = 0
        for did in ds:
            got = 0; r0 = STATS["req"]
            for r in range(1, 13):
                st = do_result(f"{did}{r:02d}")
                got += st == "ok"
                if st == "none" and r == 1:
                    break
            n += got
            if STATS["req"] > r0:
                log(f"[{label}] 結果 {PLACES[pc]} {y} {int(did[4:6])}回{int(did[6:8])}日 ({days[did]}): {got}R  累計リクエスト{PROG_DATA.get('requests_base',0)+STATS['req']}")
                save_prog()
        PROG_DATA.setdefault("done", []).append(key)
        PROG_DATA.setdefault("counts", {})[key] = n
        save_prog()
        log(f"=== [{label}] 結果 {PLACES[pc]} {y}年 計{n}R ===")

def known_sires():
    known = {}
    for p in (DATA / "raw").glob("*.json"):
        try:
            for hh in json.load(open(p, encoding="utf-8")).get("horses", []):
                if hh.get("horse_id") and hh.get("sire"):
                    known[hh["horse_id"]] = 1
        except Exception:
            pass
    for p in DEN_DIR.glob("*.json"):
        for rr in json.load(open(p, encoding="utf-8")).get("rows", []):
            if rr.get("horse_id") and rr.get("sire"):
                known[rr["horse_id"]] = 1
    return known

def step_denma(days, places, years):
    known = known_sires()
    for pc, y, ds in target_days(days, places, years):
        key = f"den:{pc}:{y}"
        if key in PROG_DATA.get("done", []):
            continue
        n = skip = 0
        for did in ds:
            got = 0; r0 = STATS["req"]
            for r in range(1, 13):
                yid = f"{did}{r:02d}"
                if (DATA / "raw" / f"20{yid}.json").exists():
                    continue
                rp = RES_DIR / f"{yid}.json"
                if rp.exists():
                    ids = [x["horse_id"] for x in json.load(open(rp, encoding="utf-8"))["rows"] if x.get("horse_id")]
                    if ids and all(i in known for i in ids):
                        skip += 1; continue
                elif is_404("result", yid) or is_cancel("result", yid):
                    continue
                st = do_denma(yid)
                if st == "ok":
                    got += 1
                    for rr in json.load(open(DEN_DIR / f"{yid}.json", encoding="utf-8"))["rows"]:
                        if rr.get("horse_id") and rr.get("sire"): known[rr["horse_id"]] = 1
            n += got
            if STATS["req"] > r0:
                log(f"[出馬表] {PLACES[pc]} {y} {int(did[4:6])}回{int(did[6:8])}日: {got}R  累計リクエスト{PROG_DATA.get('requests_base',0)+STATS['req']}")
                save_prog()
        PROG_DATA.setdefault("done", []).append(key)
        PROG_DATA.setdefault("counts", {})[key] = {"got": n, "skip_known": skip}
        save_prog()
        log(f"=== [出馬表] {PLACES[pc]} {y}年 取得{n}R / 血統既知でスキップ{skip}R ===")

def run():
    days = step_monthly()
    step_results(days, MAIN4, [2026, 2025, 2024], "主要4場")
    step_denma(days, MAIN4, [2026, 2025, 2024])
    step_results(days, OTHER6, [2026, 2025, 2024, 2023], "他6場")
    step_results(days, MAIN4, [2023], "主要4場2023")
    log(f"ALL DONE  今回のリクエスト{STATS['req']}")

def reparse():
    for kind, fn, out in [("result", parse_result, RES_DIR), ("denma", parse_denma, DEN_DIR)]:
        n = 0
        for p in sorted((CACHE / kind).glob("*.html.gz")):
            yid = p.name[:10]
            d = fn(gzip.decompress(p.read_bytes()).decode("utf-8", errors="replace"), yid)
            if d["rows"]:
                write_json(out / f"{yid}.json", d); n += 1
        print(kind, n)

def main():
    global PROG_DATA
    a = sys.argv[1:]
    for d in (CACHE, RES_DIR, DEN_DIR): d.mkdir(parents=True, exist_ok=True)
    PROG_DATA = json.load(open(PROG, encoding="utf-8")) if PROG.exists() else {}
    PROG_DATA["requests_base"] = PROG_DATA.get("requests_total", 0)
    if "--reparse" in a:
        reparse(); return
    if "--recheck" in a:   # 完了済みの場・年も見直す(キャッシュ済みは通信なし。新しく過去になった開催日だけ取る)
        PROG_DATA["done"] = []
    if "--test" in a:
        for yid in a[a.index("--test") + 1:]:
            print(yid, do_result(yid), do_denma(yid))
        print("requests", STATS["req"]); save_prog(); return
    halts = 0
    while True:
        try:
            ok0 = STATS["ok"]
            run(); save_prog(); break
        except Halt as e:
            save_prog()
            halts = halts + 1 if STATS["ok"] == ok0 else 1   # 休止明けに1件も取れずに止まったら連続扱い
            log(f"停止: {e} → {'終了' if halts >= 4 else '3時間休止'} ({halts}回目)")
            if halts >= 4:
                sys.exit(2)
            time.sleep(HALT_SEC)

if __name__ == "__main__":
    main()
