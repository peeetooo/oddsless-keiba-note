"""track_bias.py - その日の枠・脚質の偏りを、場×芝ダごとにまとめる(報告用。モデルには入れない)

  python3 track_bias.py --data /tmp/keiba/keiba-sim-work/keiba-sim/data --date 2026-12-26

枠   : 内=1〜3枠 / 中=4〜6枠 / 外=7〜8枠
脚質 : 最後のコーナーの通過順位で 先行=前から25%未満 / 中団=60%未満 / 後方=それ以降
       (当日はYahooの馬ごとの通過順が空で、数日後に入る。そのため結果ページの「コーナー通過順位」表を読む)
指数 : 実際の3着内頭数 ÷ 頭数どおりなら入るはずの頭数(各馬 3/出走頭数 の合計)。100=頭数どおり。障害は除く。
普段 : 手元の2023年以降の結果から、同じ場・芝ダの同じ指数。先行はいつも高いので、必ず普段と比べて読む。
"""
import argparse, collections, glob, json, os, re, time, urllib.request

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

def corner_positions(html):
    """最後のコーナーの {馬番: 前から何番手}。並走(カッコ内)は同じ順位"""
    i = html.find("コーナー通過順位</h2>")
    if i < 0: return {}
    cells = re.findall(r'hr-table__data--rank">(.*?)</td>', html[i:html.find("</table>", i)], re.S)
    cells = [re.sub(r"<[^>]+>|\s", "", c) for c in cells]
    cells = [c for c in cells if re.search(r"\d", c)]
    if not cells: return {}
    pos, n = {}, 1
    for group, single in re.findall(r"\(([^)]*)\)|(\d+)", cells[-1]):
        ums = [int(x) for x in re.findall(r"\d+", group or single)]
        for u in ums: pos[u] = n
        n += len(ums)
    return pos

def cats_of(x, n, p):
    c = [("枠", "内" if x["waku"] <= 3 else "中" if x["waku"] <= 6 else "外")]
    if p:
        rel = (p - 1) / (n - 1)
        c.append(("脚質", "先行" if rel < .25 else "中団" if rel < .6 else "後方"))
    return c

def starters(r):
    return [x for x in r["rows"] if x.get("waku") and (str(x["rank"]).isdigit() or "中止" in str(x["rank"]))]

def is_hit(x): return str(x["rank"]).isdigit() and int(x["rank"]) <= 3

def usual(data, keys, before):
    B = collections.defaultdict(lambda: [0, 0.0])
    for p in glob.glob(os.path.join(data, "yahoo_result", "*.json")):
        r = json.load(open(p, encoding="utf-8")); key = (r["place"], r["course_type"])
        if key not in keys or r["date"] >= before: continue
        rows = starters(r); n = len(rows)
        if n < 4: continue
        for x in rows:
            for c in cats_of(x, n, x["passage"][-1] if x.get("passage") else None):
                v = B[key + c]; v[0] += is_hit(x); v[1] += 3 / n
    return {k: v[0] / v[1] * 100 for k, v in B.items() if v[1]}

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--data", required=True); ap.add_argument("--date", required=True)
    a = ap.parse_args()
    S = collections.defaultdict(lambda: [0, 0, 0.0]); races = collections.Counter(); baba = collections.defaultdict(set); nopos = 0
    for p in sorted(glob.glob(os.path.join(a.data, "yahoo_result", a.date[2:4] + "*.json"))):
        r = json.load(open(p, encoding="utf-8"))
        if r["date"] != a.date or r["course_type"] == "障": continue
        rows = starters(r)
        n = len(rows)
        if n < 4: continue
        key = (r["place"], r["course_type"]); races[key] += 1; baba[key].add(r["baba"])
        time.sleep(3.5)
        try:
            req = urllib.request.Request(f"https://sports.yahoo.co.jp/keiba/race/result/{r['yid']}", headers={"User-Agent": UA})
            pos = corner_positions(urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace"))
        except Exception as e:
            print(f"{r['yid']} 通過順を取得できず: {e}"); pos = {}
        if not pos: nopos += 1
        for x in rows:
            hit = is_hit(x)
            cats = cats_of(x, n, pos.get(x["umaban"]))
            for c in cats:
                v = S[key + c]; v[0] += 1; v[1] += hit; v[2] += 3 / n
    if not races: print("対象レースなし"); return
    U = usual(a.data, set(races), a.date)
    print(f"{a.date} の偏り 指数(普段) [3着内頭数/出走頭数]")
    for key in sorted(races):
        print(f"■ {key[0]} {key[1]} {races[key]}レース 馬場:{'・'.join(sorted(map(str, baba[key])))}")
        for kind, names in (("枠", ("内", "中", "外")), ("脚質", ("先行", "中団", "後方"))):
            print("  " + kind + ": " + "  ".join(f"{m} {S[key+(kind,m)][1]/S[key+(kind,m)][2]*100:.0f}({U.get(key+(kind,m), 0):.0f}) [{S[key+(kind,m)][1]}/{S[key+(kind,m)][0]}]"
                                              for m in names if S[key + (kind, m)][2]))
    if nopos: print(f"通過順が取れなかったレース: {nopos}")

if __name__ == "__main__":
    main()
