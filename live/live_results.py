"""live_results.py - レース当日、終わったレースの着順・配当を Yahoo競馬から取り、ページに反映する
GitHub Actions(.github/workflows/live.yml)から土日の9:00〜17:05に10分おきに実行される。リポジトリの直下で動く。
  - 対象: preds/ の最新ファイルのうち、今日(JST)のレースで、発走から3分以上たち、まだ results.json に無いもの
  - 取得: https://sports.yahoo.co.jp/keiba/race/result/<yid> (1レースごとに2〜3秒あける)
  - 反映: settle.py(記録)と build_app.py(index.html)。新しい結果が無ければ何もしない
settle.py / build_app.py / app_template.html は毎週のクラウド実行がこのフォルダに最新版をコピーする。
  python live/live_results.py [--date YYYY-MM-DD]
"""
import sys, os, re, json, glob, time, random, datetime, tempfile, subprocess, argparse, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import yahoo_collect as YC, yahoo_build as YB  # noqa: E402
JST = datetime.timezone(datetime.timedelta(hours=9))


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--date"); ap.add_argument("--all", action="store_true", help="発走時刻を見ない")
    a = ap.parse_args()
    now = datetime.datetime.now(JST)
    day = a.date or now.date().isoformat()
    pf = sorted(glob.glob(os.path.join(REPO, "preds", "*.json")))
    if not pf: print("予想ファイルなし"); return
    pf = pf[-1]
    P = json.load(open(pf, encoding="utf-8"))
    rpath = os.path.join(REPO, "results.json")
    R = json.load(open(rpath, encoding="utf-8")) if os.path.exists(rpath) else {}
    todo = []
    for r in P["races"]:
        if r["date"] != day or r["race_id"] in R: continue
        m = re.search(r"(\d{1,2}):(\d{2})", r.get("start") or "")   # "9:40発" のような表記もある
        st = datetime.datetime.fromisoformat(r["date"]).replace(hour=int(m.group(1)), minute=int(m.group(2)), tzinfo=JST) if m else now - datetime.timedelta(hours=1)
        if a.all or now >= st + datetime.timedelta(minutes=3):
            todo.append(r)
    print(f"{os.path.basename(pf)} {day}: 確認するレース {len(todo)}")
    n_odds = update_odds(P, R, day, now)
    if not todo:
        if n_odds: build(pf, rpath)
        return
    tmp = tempfile.mkdtemp(); os.makedirs(os.path.join(tmp, "payout"))
    got = 0
    for i, r in enumerate(todo):
        yid = r["race_id"][2:]
        if i: time.sleep(2 + random.random())
        try:
            req = urllib.request.Request(YC.BASE + f"/keiba/race/result/{yid}", headers=YC.UA)
            h = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", errors="replace")
        except Exception as e:
            print(f"  {r['place']}{r['R']}R 取得失敗: {e}"); 
            if "403" in str(e) or "429" in str(e): break
            continue
        if YC.EXPECT["result"] not in h:
            print(f"  {r['place']}{r['R']}R まだ結果なし"); continue
        d = YC.parse_result(h, yid)
        if not d.get("payouts") or len(d.get("rows") or []) < len(r["horses"]) - 2:   # 速報は上位5頭だけ → 全着順が出るまで待つ
            print(f"  {r['place']}{r['R']}R 配当まだ"); continue
        YB.fill_ninki(d["rows"])          # 結果ページの人気が空のときはオッズ順で補う(狙い目の6番人気以下の判定に使う)
        pay = YB.make_payout(yid, d)
        json.dump(pay, open(os.path.join(tmp, "payout", r["race_id"] + ".json"), "w", encoding="utf-8"), ensure_ascii=False)
        got += 1; print(f"  {r['place']}{r['R']}R 結果あり")
    if got:
        subprocess.run([sys.executable, "-X", "utf8", os.path.join(HERE, "settle.py"), "--data", tmp, "--preds", pf,
                        "--ledger", os.path.join(REPO, "ledger.json"), "--results", rpath], check=True)
    if got or n_odds: build(pf, rpath)


def build(pf, rpath):
    subprocess.run([sys.executable, "-X", "utf8", os.path.join(HERE, "build_app.py"), "--preds", pf, "--ledger", os.path.join(REPO, "ledger.json"),
                    "--results", rpath, "--odds", os.path.join(REPO, "odds.json"), "--out", os.path.join(REPO, "index.html")], check=True)


def update_odds(P, R, day, now):
    """当日のオッズ・人気を出馬表ページから取り、odds.json に置く(表示と「6番人気以下」の確認用。AIには使わない)。
    発走90分前〜発走のレースは毎回、それより先のレースは1時間に1回だけ取り直す"""
    opath = os.path.join(REPO, "odds.json")
    O = json.load(open(opath, encoding="utf-8")) if os.path.exists(opath) else {}
    if O.get("day") != day: O = {"day": day, "races": {}}
    n = 0
    for r in P["races"]:
        if r["date"] != day or r["race_id"] in R: continue
        m = re.search(r"(\d{1,2}):(\d{2})", r.get("start") or "")
        st = now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0) if m else now
        if now > st + datetime.timedelta(minutes=5): continue        # 発走後は結果待ち
        prev = O["races"].get(r["race_id"], {}).get("t")
        age = (now - datetime.datetime.fromisoformat(prev)).total_seconds() / 60 if prev else 1e9
        if not (st - now <= datetime.timedelta(minutes=90) or age >= 60): continue
        time.sleep(2 + random.random())
        try:
            req = urllib.request.Request(YC.BASE + f"/keiba/race/denma/{r['race_id'][2:]}", headers=YC.UA)
            h = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", errors="replace")
        except Exception as e:
            print(f"  {r['place']}{r['R']}R オッズ取得失敗: {e}"); continue
        d = YC.parse_denma(h, r["race_id"][2:])
        o = {str(x["umaban"]): [x.get("ninki"), x.get("odds")] for x in d.get("rows", []) if x.get("odds")}
        if not o: continue
        O["races"][r["race_id"]] = {"t": now.isoformat(timespec="minutes"), "o": o}; n += 1
    if n:
        O["updated"] = now.strftime("%H:%M")
        json.dump(O, open(opath, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        print(f"  オッズ更新 {n}レース")
    return n


if __name__ == "__main__":
    main()
