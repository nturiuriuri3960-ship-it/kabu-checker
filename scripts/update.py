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

    (DATA / "list.json").write_text(
        json.dumps({"updated": now, "tickers": listing}, ensure_ascii=False, indent=1), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
