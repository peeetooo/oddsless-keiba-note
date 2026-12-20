"""yahoo_build.py - 通信なし。yahoo_collect.py の解析結果から既存と同じ形式のファイルを作る
  python -X utf8 scripts/yahoo_build.py               # data/ に書き出し (既存のnetkeiba由来ファイルは上書きしない)
  python -X utf8 scripts/yahoo_build.py --out <dir>   # 別フォルダに書き出し(テスト用)
  python -X utf8 scripts/yahoo_build.py --check       # 検証だけ(書き出しなし)
作るもの:
  data/raw/<race_id>.json     中山・阪神・京都・中京 2024〜2026 で raw に無いレース ("source":"yahoo")
  data/payout/<race_id>.json  payout に無い全レース ("source":"yahoo")
  data/race_dates.json        {"<race_id先頭10桁>": "YYYY-MM-DD"}
  data/jockey_map.json        {"フルネーム": "既存の短縮名"}
最後に既存データとの一致率を表示する。
"""
import sys, re, json, collections
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RES_DIR, DEN_DIR = DATA / "yahoo_result", DATA / "yahoo_denma"
MAIN4 = {"06", "09", "08", "07"}
YEARS = {"2024", "2025", "2026"}
BABA1 = {"良": "良", "稍重": "稍", "重": "重", "不良": "不"}
NO_RUN = ("取消", "除外")

def load(p):
    return json.load(open(p, encoding="utf-8"))

def fodds(x):
    return None if x is None else (f"{x:.1f}" if isinstance(x, (int, float)) else str(x))

# ------------------------------------------------------------ 読み込み
def load_all():
    res = {p.stem: load(p) for p in RES_DIR.glob("*.json")}
    den = {p.stem: load(p) for p in DEN_DIR.glob("*.json")}
    raw = {}
    for p in (DATA / "raw").glob("*.json"):
        d = load(p)
        raw[p.stem] = d
    return res, den, raw

def fill_ninki(rows):
    """人気が '-' (None) のレースはオッズ順で補う"""
    if rows and all(r.get("ninki") is None for r in rows):
        ranked = sorted((r for r in rows if r.get("odds")), key=lambda r: r["odds"])
        for i, r in enumerate(ranked, 1):
            r["ninki"] = i
            r["ninki_from_odds"] = True

# ------------------------------------------------------------ 騎手名
def build_jockey_map(res, den, raw):
    cnt = collections.defaultdict(collections.Counter)
    for rid, d in raw.items():
        if d.get("source") == "yahoo": continue
        yid = rid[2:]
        for src in (res.get(yid), den.get(yid)):
            if not src: continue
            ym = {r["umaban"]: r for r in src["rows"]}
            for h in d.get("horses", []):
                y = ym.get(h.get("umaban"))
                if y and y.get("jockey") and h.get("jockey") and y.get("name") == h.get("name"):
                    cnt[y["jockey"]][h["jockey"]] += 1
    return {full: c.most_common(1)[0][0] for full, c in cnt.items()}

def short_jockey(full, jmap):
    if not full: return ""
    if full in jmap: return jmap[full]
    if " " in full: return full.split(" ")[0]          # 日本人: 姓のみ
    return full                                         # 外国人などはそのまま

# ------------------------------------------------------------ 血統
def build_pedigree(den, raw):
    """horse_id -> (sire, damsire)。既存raw(カタカナ)優先。Yahoo表記→既存表記の対応も作る"""
    ped_raw, ped_y = {}, {}
    for d in raw.values():
        if d.get("source") == "yahoo": continue
        for h in d.get("horses", []):
            if h.get("horse_id") and h.get("sire"):
                ped_raw[h["horse_id"]] = (h["sire"], h.get("damsire"))
    for d in den.values():
        for r in d["rows"]:
            if r.get("horse_id") and r.get("sire"):
                ped_y[r["horse_id"]] = (r["sire"], r.get("damsire"))
    name_map = collections.defaultdict(collections.Counter)
    for hid, (s, ds) in ped_y.items():
        if hid in ped_raw:
            rs, rds = ped_raw[hid]
            if s and rs: name_map[s][rs] += 1
            if ds and rds: name_map[ds][rds] += 1
    nmap = {y: c.most_common(1)[0][0] for y, c in name_map.items()}
    def get(hid, yrow=None):
        if hid in ped_raw: return ped_raw[hid]
        s, ds = (yrow.get("sire"), yrow.get("damsire")) if yrow and yrow.get("sire") else ped_y.get(hid, (None, None))
        return (nmap.get(s, s), nmap.get(ds, ds))
    return get, nmap

# ------------------------------------------------------------ 過去走
def build_history(res):
    hist = collections.defaultdict(list)
    for yid, d in res.items():
        if not d.get("date"): continue
        starters = [r for r in d["rows"] if r["rank"] not in NO_RUN]
        for r in starters:
            if not r.get("horse_id"): continue
            hist[r["horse_id"]].append((d["date"], yid, {
                "rank": r["rank"], "course_type": d.get("course_type"), "distance": d.get("distance"),
                "time": r.get("time"), "baba": BABA1.get(d.get("baba"), d.get("baba")),
                "field_size": len(starters), "ninki": r.get("ninki"), "agari": r.get("agari"),
                "passage": r.get("passage") or []}))
    for v in hist.values():
        v.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return hist

def past_runs(hist, hid, date, n=5):
    return [x[2] for x in hist.get(hid, []) if x[0] < date][:n]

# ------------------------------------------------------------ 出力
def make_info(d):
    ct = d.get("course_type") or "?"
    direc = f"({d['direction']})" if d.get("direction") else ""
    return (f"{d.get('start_time') or '?'}発走 / --> {ct}{d.get('distance') or '?'}m {direc} / "
            f"天候:{d.get('weather') or '?'} / 馬場:{BABA1.get(d.get('baba'), d.get('baba') or '?')}").replace("  ", " ")

def make_raw(yid, R, D, jmap, ped, hist):
    rows_r = {r["umaban"]: r for r in (R["rows"] if R else [])}
    base = D["rows"] if D else (R["rows"] if R else [])
    head = R or D
    horses = []
    for b in sorted(base, key=lambda x: x["umaban"] or 0):
        r = rows_r.get(b["umaban"], {})
        hid = b.get("horse_id") or r.get("horse_id")
        sire, damsire = ped(hid, b if D else None)
        odds = r.get("odds") if r.get("odds") is not None else b.get("odds")
        ninki = r.get("ninki") if r.get("ninki") is not None else b.get("ninki")
        full = b.get("jockey") or r.get("jockey")
        horses.append({
            "umaban": b["umaban"], "waku": b.get("waku") or r.get("waku"), "name": b.get("name") or r.get("name"),
            "sex_age": b.get("sex_age") or r.get("sex_age"), "weight": b.get("weight") or r.get("weight"),
            "jockey": short_jockey(full, jmap), "jockey_full": full, "horse_id": hid,
            "odds": fodds(odds), "ninki": None if ninki is None else str(ninki),
            "sire": sire, "damsire": damsire, "training": None,
            "past_runs": past_runs(hist, hid, head["date"]) if hid and head.get("date") else [],
        })
    return {"race_id": "20" + yid, "race_name": head.get("race_name", ""), "info": make_info(head),
            "horses": horses, "date": head.get("date"), "place": head.get("place"), "source": "yahoo"}

def make_payout(yid, R):
    P = R["payouts"]
    def flat(label):
        es = P.get(label, [])
        return {"nums": [str(n) for e in es for n in e["nums"]], "pays": [e["pay"] for e in es]}
    out = {"tansho": flat("単勝"), "fukusho": flat("複勝"), "fuku3": flat("3連複"), "umaren": flat("馬連"),
           "wide": {"pairs": [{"pair": sorted(e["nums"]), "pay": e["pay"]} for e in P.get("ワイド", [])]}}
    out = {k: v for k, v in out.items() if (v.get("nums") or v.get("pairs"))}
    fin = [{"rank": int(r["rank"]), "umaban": r["umaban"], "ninki": r.get("ninki"), "odds": r.get("odds")}
           for r in R["rows"] if str(r["rank"]).isdigit()]
    return {"race_id": "20" + yid, "finishers": sorted(fin, key=lambda x: (x["rank"], x["umaban"])),
            "payouts": out, "source": "yahoo"}

def writable(p):
    if not p.exists(): return True
    try: return load(p).get("source") == "yahoo"
    except Exception: return False

# ------------------------------------------------------------ 検証
def validate(res, den, raw, ped, hist, jmap):
    c = collections.Counter()
    pay_dir = DATA / "payout"
    for rid, d in raw.items():
        if d.get("source") == "yahoo": continue
        yid = rid[2:]; R = res.get(yid); D = den.get(yid)
        if not R: continue
        c["races"] += 1
        rm = {r["umaban"]: r for r in R["rows"]}
        dm = {r["umaban"]: r for r in D["rows"]} if D else {}
        for h in d.get("horses", []):
            r = rm.get(h.get("umaban"))
            if not r: continue
            c["horses"] += 1
            c["name"] += r["name"] == h.get("name")
            c["odds"] += fodds(r.get("odds")) == str(h.get("odds"))
            c["ninki"] += str(r.get("ninki")) == str(h.get("ninki"))
            c["jockey"] += short_jockey(r.get("jockey"), jmap) == h.get("jockey")
            if dm.get(h["umaban"]):
                c["ped_n"] += 1
                s, ds = ped(None, dm[h["umaban"]])
                c["sire"] += s == h.get("sire"); c["damsire"] += ds == h.get("damsire")
                c["sire0"] += dm[h["umaban"]].get("sire") == h.get("sire"); c["damsire0"] += dm[h["umaban"]].get("damsire") == h.get("damsire")
            # 過去走: Yahoo由来(JRAのみ)が既存の過去走に含まれるか
            ex = {(p.get("course_type"), p.get("distance"), p.get("time"), str(p.get("rank"))) for p in (h.get("past_runs") or [])}
            mine = past_runs(hist, h.get("horse_id"), d.get("date") or R["date"])
            if h.get("past_runs") and mine:
                lim = len(h["past_runs"])
                for p in mine[:lim]:
                    c["past_n"] += 1
                    c["past_ok"] += (p["course_type"], p["distance"], p["time"], p["rank"]) in ex
        pp = pay_dir / f"{rid}.json"
        if pp.exists() and load(pp).get("source") != "yahoo":
            old = load(pp)["payouts"]; new = make_payout(yid, R)["payouts"]
            for k in ("tansho", "fukusho", "umaren", "fuku3"):
                if k in old:
                    c[f"pay_{k}_n"] += 1; c[f"pay_{k}"] += old[k]["pays"] == new.get(k, {}).get("pays") and old[k]["nums"] == new.get(k, {}).get("nums")
            if "wide" in old:
                c["pay_wide_n"] += 1
                c["pay_wide"] += sorted((tuple(x["pair"]), x["pay"]) for x in old["wide"]["pairs"]) == \
                                 sorted((tuple(x["pair"]), x["pay"]) for x in new.get("wide", {}).get("pairs", []))
    pct = lambda a, b: f"{c[a]}/{c[b]} ({100*c[a]/c[b]:.1f}%)" if c[b] else "対象なし"
    print(f"\n=== 検証 (既存rawとYahooの両方にあるレース {c['races']}件 / {c['horses']}頭) ===")
    print("馬番↔馬名", pct("name", "horses"))
    print("オッズ", pct("odds", "horses"), " 人気", pct("ninki", "horses"), " 騎手(短縮名)", pct("jockey", "horses"))
    print("父", pct("sire0", "ped_n"), " 母父", pct("damsire0", "ped_n"), " (Yahoo表記そのまま)")
    print("父", pct("sire", "ped_n"), " 母父", pct("damsire", "ped_n"), " (表記対応表で変換後。対応表は同じ馬から作るので参考値)")
    for k, lab in [("tansho", "単勝"), ("fukusho", "複勝"), ("wide", "ワイド"), ("umaren", "馬連"), ("fuku3", "3連複")]:
        print(f"配当 {lab}", pct(f"pay_{k}", f"pay_{k}_n"))
    print("過去走(Yahoo由来が既存past_runsに含まれる率)", pct("past_ok", "past_n"))
    return c

# ------------------------------------------------------------ main
def main():
    a = sys.argv[1:]
    out = Path(a[a.index("--out") + 1]) if "--out" in a else DATA
    check_only = "--check" in a
    res, den, raw = load_all()
    for d in list(res.values()) + list(den.values()):
        fill_ninki(d["rows"])
    print(f"読み込み: yahoo_result {len(res)} / yahoo_denma {len(den)} / raw {len(raw)}")
    jmap = build_jockey_map(res, den, raw)
    ped, nmap = build_pedigree(den, raw)
    hist = build_history(res)
    validate(res, den, raw, ped, hist, jmap)
    if check_only: return
    (out / "raw").mkdir(parents=True, exist_ok=True); (out / "payout").mkdir(parents=True, exist_ok=True)
    n_raw = n_pay = 0; no_ped = 0
    for yid in sorted(set(res) | set(den)):
        rid = "20" + yid
        if yid[2:4] in MAIN4 and rid[:4] in YEARS and rid not in raw:
            d = make_raw(yid, res.get(yid), den.get(yid), jmap, ped, hist)
            no_ped += sum(1 for h in d["horses"] if not h["sire"])
            p = out / "raw" / f"{rid}.json"
            if d["horses"] and writable(p):
                json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2); n_raw += 1
        if yid in res and res[yid]["rows"]:
            p = out / "payout" / f"{rid}.json"
            if not (DATA / "payout" / f"{rid}.json").exists() or writable(DATA / "payout" / f"{rid}.json"):
                if writable(p):
                    json.dump(make_payout(yid, res[yid]), open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2); n_pay += 1
    days = load(DATA / "yahoo_days.json") if (DATA / "yahoo_days.json").exists() else {}
    dates = {"20" + k: v for k, v in days.items()}
    for d in res.values():
        if d.get("date"): dates[d["race_id"][:10]] = d["date"]
    json.dump(dict(sorted(dates.items())), open(out / "race_dates.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(dict(sorted(jmap.items())), open(out / "jockey_map.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(dict(sorted(nmap.items())), open(out / "pedigree_name_map.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n書き出し先 {out}: raw {n_raw}件 (血統不明の馬 {no_ped}頭) / payout {n_pay}件 / 開催日 {len(dates)}日 / 騎手対応 {len(jmap)}人 / 血統表記対応 {len(nmap)}件")

if __name__ == "__main__":
    main()
