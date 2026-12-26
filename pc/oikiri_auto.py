"""oikiri_auto.py - 今週の追い切りが未取得のときだけ weekly_run.py yoso を動かす(タスク keiba-yoso から起動)

金18:00〜土23:00 の間だけ働く。取得済みなら何もせず終わるので、何度起動されてもよい。
失敗したら3時間あけて再挑戦、1週間に4回まで(netkeiba に負担をかけない)。ログ: oikiri_auto.log
  python -X utf8 oikiri_auto.py [--check]   # --check: 判定だけ表示して何も取らない
"""
import sys, os, json, glob, datetime, subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE = HERE / "site"
STATE = HERE / "oikiri_auto_state.json"
CHECK = "--check" in sys.argv
WAIT_H, MAX_TRY = 3, 4
NOWIN = {"creationflags": 0x08000000} if os.name == "nt" else {}   # 黒い画面を出さない


def log(msg):
    line = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    if sys.stdout: print(line, flush=True)
    with open(HERE / "oikiri_auto.log", "a", encoding="utf-8") as f: f.write(line + "\n")


def sh(args, cwd=HERE, timeout=300):
    return subprocess.run([str(a) for a in args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL, timeout=timeout, **NOWIN)


def git(*a):
    r = sh(["git", "-c", "user.name=keiba-bot", "-c", "user.email=keiba-bot@users.noreply.github.com", *a], SITE)
    if r.returncode: raise RuntimeError(f"git {a[0]}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


def done(dates):
    """origin/main に、土日どちらも出馬表の8割以上のレースの追い切りがあるか"""
    r = sh(["git", "show", f"origin/main:oikiri/{dates[0]}.json"], SITE)
    if r.returncode: return False
    got = set(json.loads(r.stdout))
    for d in dates:
        ids = {json.load(open(p, encoding="utf-8"))["race_id"] for p in glob.glob(str(HERE / "cards" / d / "raw" / "*.json"))}
        if not ids or len(ids & got) < 0.8 * len(ids): return False
    return True


def push_rest():
    """当日速報などが先に push していて送れなかった自分のコミットを送り直す"""
    git("fetch", "origin", "main")
    if git("rev-list", "origin/main..HEAD").strip():
        git("pull", "--rebase", "origin", "main"); git("push", "origin", "HEAD:main"); git("fetch", "origin", "main")
        log("未送信のコミットを push した")


def busy():
    if os.name != "nt": return False
    r = sh(["powershell", "-NoProfile", "-Command",
            "(Get-CimInstance Win32_Process -Filter \"Name like 'python%'\").CommandLine"])
    return any(k in r.stdout for k in ("nk_collect.py", "weekly_run.py", "weekly_fetch.py"))


def main():
    now = datetime.datetime.now()
    if not ((now.weekday() == 4 and now.hour >= 18) or (now.weekday() == 5 and now.hour < 23)):
        if CHECK: log("時間外(金18:00〜土23:00 だけ働く)")
        return 0
    sat = now.date() + datetime.timedelta(days=5 - now.weekday())
    dates = [sat.isoformat(), (sat + datetime.timedelta(days=1)).isoformat()]
    if not (HERE / "DISABLED").exists():
        log("DISABLED が無い(追い切りだけのモードではない) → 何もしない"); return 1
    st = json.load(open(STATE, encoding="utf-8")) if STATE.exists() else {}
    if st.get("week") != dates[0]: st = {"week": dates[0], "tries": 0, "last": None, "done": False}
    if st["done"] and not CHECK: return 0
    if CHECK: git("fetch", "origin", "main")
    else: push_rest()
    if done(dates):
        log(f"{dates[0]} の週は取得済み")
        if not CHECK: st["done"] = True; json.dump(st, open(STATE, "w", encoding="utf-8"))
        return 0
    if st["tries"] >= MAX_TRY:
        if CHECK: log("今週は再挑戦の上限に達した")
        return 1
    if st["last"] and now - datetime.datetime.fromisoformat(st["last"]) < datetime.timedelta(hours=WAIT_H): return 0
    if busy(): log("別の取得が動いている → 次の回に"); return 0
    if CHECK: log(f"{dates[0]} の週は未取得 → 本番ならここで取得する"); return 0
    st["tries"] += 1; st["last"] = now.isoformat(timespec="seconds"); json.dump(st, open(STATE, "w", encoding="utf-8"))
    log(f"{dates[0]} の週が未取得 → 取得開始({st['tries']}回目)")
    exe = Path(sys.executable); exe = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe
    r = sh([exe, "-X", "utf8", "weekly_run.py", "yoso", "--date", dates[0], "--date", dates[1]], timeout=9000)
    push_rest()
    st["done"] = done(dates); json.dump(st, open(STATE, "w", encoding="utf-8"))
    log("取得・push 完了" if st["done"] else f"まだ揃っていない(終了コード {r.returncode}) → {WAIT_H}時間後以降に再挑戦。詳細は weekly_run.log")
    return 0 if st["done"] else 1


if __name__ == "__main__":
    try: sys.exit(main())
    except Exception as e: log(f"失敗: {e}"); sys.exit(1)
