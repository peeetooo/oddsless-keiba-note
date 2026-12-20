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
    if not todo: return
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
        if not d.get("payouts") or not d.get("rows"):
            print(f"  {r['place']}{r['R']}R 配当まだ"); continue
        pay = YB.make_payout(yid, d)
        json.dump(pay, open(os.path.join(tmp, "payout", r["race_id"] + ".json"), "w", encoding="utf-8"), ensure_ascii=False)
        got += 1; print(f"  {r['place']}{r['R']}R 結果あり")
    if not got: return
    py = sys.executable
    led = os.path.join(REPO, "ledger.json")
    subprocess.run([py, "-X", "utf8", os.path.join(HERE, "settle.py"), "--data", tmp, "--preds", pf, "--ledger", led, "--results", rpath], check=True)
    subprocess.run([py, "-X", "utf8", os.path.join(HERE, "build_app.py"), "--preds", pf, "--ledger", led, "--results", rpath,
                    "--out", os.path.join(REPO, "index.html")], check=True)


if __name__ == "__main__":
    main()
