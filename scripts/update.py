"""登録銘柄と日経平均の日足をyfinanceで取得して data/ にJSONで保存する。

GitHub Actionsから毎営業日に実行される。取得に失敗した銘柄は、前回のファイルをそのまま残す。
"""
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
JST = timezone(timedelta(hours=9))


def fetch(symbol: str, period: str = "1y"):
    """日足を [日付, 始値, 高値, 安値, 終値, 出来高] のリストで返す。株式分割は調整済み。"""
    for attempt in range(3):
        try:
            df = yf.Ticker(symbol).history(period=period, interval="1d", auto_adjust=False, actions=False)
            if df is not None and not df.empty:
                break
        except Exception as e:  # noqa: BLE001
            print(f"  {symbol}: 取得エラー {e}")
        time.sleep(5 * (attempt + 1))
    else:
        return None
    rows = []
    for idx, r in df.iterrows():
        vals = [r.get("Open"), r.get("High"), r.get("Low"), r.get("Close")]
        if any(pd.isna(x) for x in vals):
            continue
        vol = r.get("Volume")
        rows.append([
            idx.strftime("%Y/%m/%d"),
            round(float(r["Open"]), 1),
            round(float(r["High"]), 1),
            round(float(r["Low"]), 1),
            round(float(r["Close"]), 1),
            None if pd.isna(vol) else int(vol),
        ])
    return rows or None


def save(name: str, payload: dict):
    path = DATA / f"{name}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def load(name: str):
    path = DATA / f"{name}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return None


def second_fridays(start, end):
    """毎月第2金曜（SQ）。祝日のずれは考えない。"""
    out = []
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        d = datetime(y, m, 1)
        first_fri = d + timedelta(days=(4 - d.weekday()) % 7)
        sq = first_fri + timedelta(days=7)
        if start.date() <= sq.date() <= end.date():
            major = m in (3, 6, 9, 12)
            out.append({"date": sq.strftime("%Y/%m/%d"), "type": "sq",
                        "title": "メジャーSQ（日経225先物・オプション）" if major else "SQ（日経225オプション）"})
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def earnings_from_yf(code: str):
    """yfinanceから決算発表日を取る（取れなければ空）。"""
    dates = set()
    tk = yf.Ticker(f"{code}.T")
    try:
        df = tk.get_earnings_dates(limit=12)
        if df is not None and not df.empty:
            for ts in df.index:
                dates.add(pd.Timestamp(ts).tz_convert("Asia/Tokyo").strftime("%Y/%m/%d") if pd.Timestamp(ts).tzinfo else pd.Timestamp(ts).strftime("%Y/%m/%d"))
    except Exception as e:  # noqa: BLE001
        print(f"  {code}: 決算日(get_earnings_dates)取得エラー {e}")
    try:
        cal = tk.calendar
        ed = cal.get("Earnings Date") if isinstance(cal, dict) else None
        for d in ed or []:
            dates.add(pd.Timestamp(d).strftime("%Y/%m/%d"))
    except Exception as e:  # noqa: BLE001
        print(f"  {code}: 決算日(calendar)取得エラー {e}")
    return sorted(dates)


def build_events(tickers, now):
    ev_dir = ROOT / "events"
    macro = json.loads((ev_dir / "macro.json").read_text(encoding="utf-8"))
    manual = json.loads((ev_dir / "earnings_manual.json").read_text(encoding="utf-8"))
    today = datetime.now(JST).replace(tzinfo=None)
    events = list(macro["events"])
    events += second_fridays(today - timedelta(days=400), today + timedelta(days=120))
    prev = load("events") or {}
    prev_earn = {(e["code"], e["date"]): e for e in prev.get("events", []) if e.get("type") == "earn"}
    for t in tickers:
        code, name = str(t["code"]).strip().upper(), t.get("name", "")
        got = {}
        man_dates = [datetime.strptime(m["date"], "%Y/%m/%d") for m in manual.get(code, [])]
        oldest = (today - timedelta(days=400)).strftime("%Y/%m/%d")
        for d in earnings_from_yf(code):
            if d < oldest:
                continue
            dt = datetime.strptime(d, "%Y/%m/%d")
            if any(abs((dt - md).days) <= 10 for md in man_dates):
                continue  # 手入力の日付を優先（yfinanceは日付がずれることがある）
            future = dt.date() > today.date()
            title = f"{name} 決算発表（予定・推定。会社の発表で要確認）" if future else f"{name} 決算発表"
            got[d] = {"date": d, "type": "earn", "code": code, "title": title, "src": "yfinance"}
        if not got:  # 取れなかったときは前回の自動取得分を残す
            for (c, d), e in prev_earn.items():
                if c == code and e.get("src") == "yfinance":
                    got[d] = e
        for m in manual.get(code, []):
            got[m["date"]] = {"date": m["date"], "type": "earn", "code": code, "title": f"{name} {m['title']}", "src": "manual"}
        events += got.values()
        time.sleep(1)
    events.sort(key=lambda e: (e["date"], e["type"]))
    sources = dict(macro.get("sources", {}))
    sources["earn"] = ["yfinance（Yahoo!ファイナンス）", "events/earnings_manual.json（手入力）"]
    sources["sq"] = ["毎月第2金曜を計算（祝日のずれは考えない）"]
    save("events", {"updated": now, "sources": sources, "events": events})


def main():
    DATA.mkdir(exist_ok=True)
    tickers = json.loads((ROOT / "tickers.json").read_text(encoding="utf-8"))
    now = datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    listing = []

    for t in tickers:
        code, name = str(t["code"]).strip().upper(), t.get("name", "")
        print(f"{code} {name}")
        rows = fetch(f"{code}.T")
        if rows:
            save(code, {"code": code, "name": name, "fetched": now, "rows": rows})
        else:
            print(f"  {code}: 取得できなかったので前回のデータを残します")
        cur = load(code)
        if cur and len(cur["rows"]) >= 2:
            last, prev = cur["rows"][-1], cur["rows"][-2]
            listing.append({
                "code": code, "name": name, "date": last[0], "close": last[4],
                "chg": round(last[4] / prev[4] - 1, 4), "fetched": cur.get("fetched"),
            })
        time.sleep(1)

    nk = fetch("^N225")
    if nk:
        save("N225", {"code": "N225", "name": "日経平均", "fetched": now, "rows": nk})

    try:
        build_events(tickers, now)
    except Exception as e:  # noqa: BLE001
        print(f"イベントの作成に失敗: {e}")

    (DATA / "list.json").write_text(
        json.dumps({"updated": now, "tickers": listing}, ensure_ascii=False, indent=1), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
