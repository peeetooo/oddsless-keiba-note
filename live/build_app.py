"""build_app.py - 予想JSON・記録JSONをテンプレートに埋め込んで1枚のHTMLにする
  python build_app.py --preds preds/2026-12-19_20.json --ledger ledger.json --out app/index.html
"""
import argparse, json, os, datetime
HERE = os.path.dirname(os.path.abspath(__file__))

# 過去の検証(統合・不利+傾向版、ウォークフォワード、2024-12〜2026-12-12 4,325R)。頭数,3着内率,複勝,単勝
BACKTEST = [
    ["本命: 直近5走で不利2回以上を全部", 243, 35.4, 111.3, 146.2],
    ["本命のうちAI1位", 36, 75.0, 105.3, 75.3],
    ["本命のうちAI2位以内", 60, 66.7, 100.2, 82.3],
    ["本命のうちAI3位以内", 79, 58.2, 91.0, 72.5],
    ["本命のうちAI6位以下", 136, 21.3, 129.9, 203.8],
    ["(参考)AI1位を全部", 4325, None, 81.9, 75.8],
    ["騎手の狙い目(穴): 騎手×コース20戦以上・複回収100%以上 かつ AI3位以内・6番人気以下 ※2025/7〜の2,851R", 122, 20.5, 102, 135],
    ["(参考)騎手の狙い目を全部 ※同上", 4541, 25.0, 84, 110],
    ["(参考)全馬", 52949, 22.0, 71.5, None],
]

def load_near(path, name):
    """path と同じフォルダの name を読む(無ければ空)。トラックバイアス(bias.json は当日速報が作る)用"""
    if not path: return {}
    p = os.path.join(os.path.dirname(os.path.abspath(path)), name)
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preds"); ap.add_argument("--ledger"); ap.add_argument("--out", required=True); ap.add_argument("--note"); ap.add_argument("--results"); ap.add_argument("--odds")
    a = ap.parse_args()
    D = {"preds": json.load(open(a.preds, encoding="utf-8")) if a.preds else None,
         "ledger": json.load(open(a.ledger, encoding="utf-8")) if a.ledger and os.path.exists(a.ledger) else {"rows": []},
         "results": json.load(open(a.results, encoding="utf-8")) if a.results and os.path.exists(a.results) else {},
         "built": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).strftime("%m/%d %H:%M"),
         "odds": json.load(open(a.odds, encoding="utf-8")) if a.odds and os.path.exists(a.odds) else {},
         "bias": load_near(a.results, "bias.json"), "bias_usual": next((json.load(open(q, encoding="utf-8")) for q in [os.path.join(HERE, "bias_usual.json"), os.path.join(HERE, "live", "bias_usual.json"),
                       os.path.join(os.path.dirname(os.path.abspath(a.results or ".")), "live", "bias_usual.json")] if os.path.exists(q)), {}),
         "note": a.note, "backtest": [[b[0], f"{b[1]:,}", "-" if b[2] is None else b[2], b[3], "-" if b[4] is None else b[4]] for b in BACKTEST]}
    s = json.dumps(D, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = open(os.path.join(HERE, "app_template.html"), encoding="utf-8").read().replace("/*DATA*/", s)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    open(a.out, "w", encoding="utf-8").write(html)
    print(a.out, f"{len(html)/1024:.0f}KB")

if __name__ == "__main__":
    main()
