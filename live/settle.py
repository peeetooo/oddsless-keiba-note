"""
settle.py - 予想JSONと確定配当を突き合わせて記録(ledger.json)を更新する

  python settle.py --data <keiba-sim/data> --preds preds/2026-12-19_20.json [--preds ...] --ledger ledger.json

記録する馬:
  - 本命条件: 直近5走で不利(被害馬)2回以上 → 複勝・単勝 各100円
    + ワイド 本命-AI上位5頭(本命を除いて上から5頭)各100円(12/26〜。wide_opp=相手, wide_n=点数, wide=払戻の合計)
  - 参考: 各レースのAI1位 → 複勝100円
  - 騎手の狙い目(穴): 騎手×コースが狙い目 かつ AI3位以内 かつ 予想時6番人気以下 → 複勝・単勝 各100円(12/20〜)
配当が未確定のレースは「未確定」のまま残し、次回の実行で埋める。出走取消・除外は返還(集計から除く)。
"""
import argparse, json, os

def pay_of(p, kind, um):
    t = (p.get("payouts") or {}).get(kind) or {}
    return sum(int(y) for n, y in zip(t.get("nums", []), t.get("pays", [])) if str(n) == str(um))

def load_payout(a, rid, RES):
    """data/payout の配当。無ければ results.json(当日速報で取ったもの)から同じ形を作る"""
    pp = os.path.join(a.data, "payout", rid + ".json")
    if os.path.exists(pp):
        return json.load(open(pp, encoding="utf-8"))
    x = RES.get(rid)
    if not x: return None
    return {"race_id": rid, "finishers": [{"rank": f[0], "umaban": int(u), "ninki": f[1], "odds": f[2]} for u, f in x["fin"].items()],
            "payouts": {"tansho": {"nums": [n for n, y in x["tan"]], "pays": [y for n, y in x["tan"]]},
                        "fukusho": {"nums": [n for n, y in x["fuku"]], "pays": [y for n, y in x["fuku"]]},
                        "wide": {"pairs": [{"pair": [int(v) for v in n.split("-")], "pay": y} for n, y in x.get("wide", [])]}}}

WIDE_N = 5

def wide_opp(race, um):
    """ワイドの相手: 本命馬を除いたAI順位の上から WIDE_N 頭 [[馬番, 馬名, AI順位], ...]"""
    o = sorted((h for h in race["horses"] if h["umaban"] != um), key=lambda h: h["ai_rank"])[:WIDE_N]
    return [[h["umaban"], h["name"], h["ai_rank"]] for h in o]

def settle_wide(r, p):
    """本命-相手のワイドを精算。相手が取消・除外ならその1点は返還(点数から除く)"""
    fin = {f["umaban"] for f in p.get("finishers", [])}
    opp = [o[0] for o in r.get("wide_opp") or []]
    if not opp or any(u > 100 for u in opp): return
    live = [u for u in opp if u in fin]
    pays = {frozenset(int(v) for v in w["pair"]): int(w["pay"]) for w in ((p.get("payouts") or {}).get("wide") or {}).get("pairs", [])}
    hit = [[u, pays[frozenset((r["umaban"], u))]] for u in live if frozenset((r["umaban"], u)) in pays]
    r.update(wide_n=len(live), wide=sum(y for _, y in hit), wide_hit=hit)

def write_results(a):
    """予想JSONのレースのうち配当が出たものについて、全馬の着順・人気と配当をまとめる"""
    R = json.load(open(a.results, encoding="utf-8")) if os.path.exists(a.results) else {}
    for pf in a.preds:
        for race in json.load(open(pf, encoding="utf-8"))["races"]:
            pp = os.path.join(a.data, "payout", race["race_id"] + ".json")
            if not os.path.exists(pp): continue
            p = json.load(open(pp, encoding="utf-8"))
            if not p.get("payouts"): continue
            P = p["payouts"]
            def lst(k):
                t = P.get(k) or {}
                return [[str(n), int(y)] for n, y in zip(t.get("nums", []), t.get("pays", []))]
            R[race["race_id"]] = {
                "fin": {str(f["umaban"]): [f["rank"], f.get("ninki"), f.get("odds")] for f in p.get("finishers", [])},
                "tan": lst("tansho"), "fuku": lst("fukusho"),
                "umaren": [[ "-".join(P["umaren"]["nums"]), int(P["umaren"]["pays"][0])]] if (P.get("umaren") or {}).get("pays") else [],
                "wide": [["-".join(map(str, w["pair"])), int(w["pay"])] for w in (P.get("wide") or {}).get("pairs", [])],
                "sanrenpuku": [["-".join((P.get("fuku3") or {}).get("nums", [])), int(P["fuku3"]["pays"][0])]] if (P.get("fuku3") or {}).get("pays") else [],
            }
    json.dump(R, open(a.results, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"結果 {len(R)}レース → {a.results}")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True); ap.add_argument("--preds", action="append", required=True)
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--results", help="予想したレースの着順・配当を書き出すJSON(ページの結果表示用)")
    a = ap.parse_args()
    if a.results: write_results(a)
    L = json.load(open(a.ledger, encoding="utf-8")) if os.path.exists(a.ledger) else {"rows": []}
    rows = {(r["race_id"], r["umaban"]): r for r in L["rows"]}
    for pf in a.preds:
        P = json.load(open(pf, encoding="utf-8"))
        for race in P["races"]:
            # 予想をやり直した場合: このレースの未確定の行はいったん消して付け直す
            for k in [k for k, r in rows.items() if k[0] == race["race_id"] and r.get("status") == "pending"]:
                del rows[k]
            for h in race["horses"]:
                tags = []
                if h["furi5"] >= 2: tags.append("honmei")
                if h["ai_rank"] == 1: tags.append("ai1")
                try: nk = int(h.get("ninki") or 0)
                except ValueError: nk = 0
                # 予想時に人気が出ていない(日曜分を金曜に予想した等)は候補にして、確定時の人気で判定
                if h.get("nerai") and h["ai_rank"] <= 3 and (nk >= 6 or nk == 0): tags.append("nerai")
                if not tags: continue
                k = (race["race_id"], h["umaban"])
                r = rows.get(k, {})
                r.update({"race_id": race["race_id"], "date": race["date"], "place": race["place"], "R": race["R"],
                          "race_name": race["name"], "umaban": h["umaban"], "name": h["name"], "ai_rank": h["ai_rank"],
                          "prob": h["prob"], "furi5": h["furi5"], "jc": h.get("jc"), "ninki_pred": h.get("ninki"), "odds_pred": h.get("odds"),
                          "tags": tags})
                r.setdefault("status", "pending")
                if "honmei" in tags and (r["status"] == "pending" or "wide_opp" not in r): r["wide_opp"] = wide_opp(race, h["umaban"])
                rows[k] = r
    RES = json.load(open(a.results, encoding="utf-8")) if a.results and os.path.exists(a.results) else {}
    n_set = 0; drop = []
    for k, r in rows.items():
        if r.get("status") not in ("pending", "void"): continue   # 返還も、結果を取り直したら付け直す
        if r["umaban"] > 100: continue   # 馬番未定のうちに出した予想(仮番号)は照合できない → 未確定のまま
        p = load_payout(a, r["race_id"], RES)
        if p is None: continue
        fin = {f["umaban"]: f for f in p.get("finishers", [])}
        if not p.get("payouts"): continue
        f = fin.get(r["umaban"])
        if f is None:
            r.update(status="void", rank=None, fuku=0, tan=0)          # 取消・除外 → 返還
        else:
            if "nerai" in r["tags"] and not r.get("ninki_pred") and (f.get("ninki") or 0) < 6:
                r["tags"] = [t for t in r["tags"] if t != "nerai"]   # 確定の人気が5番人気以内 → 狙い目(穴)ではない
            if not r["tags"]:
                drop.append(k); continue
            r.update(status="done", rank=f["rank"], ninki=f.get("ninki"), odds=f.get("odds"),
                     fuku=pay_of(p, "fukusho", r["umaban"]), tan=pay_of(p, "tansho", r["umaban"]))
            if "honmei" in r["tags"]: settle_wide(r, p)
        n_set += 1
    for k in drop: del rows[k]
    for r in rows.values():   # 確定済みの本命で、ワイドがまだ付いていない行(相手は予想ファイルから付いたもの)
        if r.get("status") == "done" and "honmei" in r["tags"] and "wide_n" not in r and r.get("wide_opp"):
            p = load_payout(a, r["race_id"], RES)
            if p and p.get("payouts"): settle_wide(r, p)
    L["rows"] = sorted(rows.values(), key=lambda r: (r["date"], r["race_id"], r["umaban"]))
    json.dump(L, open(a.ledger, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    done = [r for r in L["rows"] if r["status"] == "done"]
    for tag, lab in (("honmei", "本命(不利2回以上)"), ("nerai", "騎手の狙い目(穴)"), ("ai1", "AI1位")):
        s = [r for r in done if tag in r["tags"]]
        if s:
            fk = sum(r["fuku"] for r in s); tn = sum(r["tan"] for r in s)
            print(f"{lab}: {len(s)}頭 複勝回収{fk/len(s):.0f}% 単勝回収{tn/len(s):.0f}%")
            w = [r for r in s if r.get("wide_n")]
            if tag == "honmei" and w: print(f"本命のワイド(本命-AI上位{WIDE_N}頭): {sum(r['wide_n'] for r in w)}点 回収{sum(r['wide'] for r in w)/sum(r['wide_n'] for r in w):.0f}%")
    print(f"確定 {n_set}件 / 記録 {len(L['rows'])}件 → {a.ledger}")

if __name__ == "__main__":
    main()
