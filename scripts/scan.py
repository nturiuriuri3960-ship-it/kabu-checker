"""上抜けアラート：scan_universe.json の銘柄から「25日線を上抜け＋出来高が20日平均の1.5倍以上」をさがす。

使い方：
  python scripts/scan.py am   … 朝の予想（平日10:05ごろ）。途中の5分足から1日の出来高を予想して判定
  python scripts/scan.py pm   … 夕方の確定（17:23の取得のあと）。その日の終値で判定

判定（サイン1と同じく出来高。20日平均は前日までの20営業日）
  朝：前日の終値 ≦ 前日の25日線 かつ 今の値 ＞ 25日線（今の値を最新日として計算） かつ 予想出来高 ≧ 20日平均×1.5
  夕：前日の終値 ≦ 前日の25日線 かつ 終値 ＞ 当日の25日線 かつ 出来高 ≧ 20日平均×1.5
Yahoo!ファイナンスの5分足は約20分遅れなので、データの最終時刻を asof に入れる。
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
JST = timezone(timedelta(hours=9))
RATIO = 1.5


def jload(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def jsave(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def names():
    sym = jload(DATA / "symbols.json", {"rows": []})
    out = {r[0]: r[1] for r in sym["rows"]}
    for t in jload(ROOT / "tickers.json", []):
        out.setdefault(str(t["code"]), t.get("name", ""))
    return out


def per_ticker(df, sym, multi):
    if df is None or df.empty:
        return None
    try:
        d = df[sym] if multi else df
    except KeyError:
        return None
    d = d.dropna(subset=["Close"])
    return d if not d.empty else None


def daily_of(d):
    """日足を [(日付文字列, 終値, 出来高)] に。"""
    out = []
    for idx, r in d.iterrows():
        ts = pd.Timestamp(idx)
        out.append((ts.strftime("%Y/%m/%d"), float(r["Close"]), float(r["Volume"] or 0)))
    return out


def row(code, name, price, prev_c, ma25, vol_ratio):
    return {"code": code, "name": name, "price": round(price, 1), "chg": round(price / prev_c - 1, 4),
            "ma25": round(ma25, 1), "dev": round(price / ma25 - 1, 4), "volRatio": round(vol_ratio, 2)}


def scan_pm(codes, nm, now):
    syms = [f"{c}.T" for c in codes]
    df = yf.download(syms, period="3mo", interval="1d", auto_adjust=False, group_by="ticker",
                     threads=True, progress=False)
    today = now.strftime("%Y/%m/%d")
    before_close = now.hour * 60 + now.minute < 15 * 60 + 45  # 引け前なら今日の途中の行は使わない
    rows, dates, checked = [], set(), 0
    for c, s in zip(codes, syms):
        d = per_ticker(df, s, len(syms) > 1)
        if d is None:
            continue
        D = daily_of(d)
        if before_close and D and D[-1][0] == today:
            D = D[:-1]
        if len(D) < 46:  # 前日の25日線と、前日までの20日平均に足りる分
            continue
        checked += 1
        dates.add(D[-1][0])
        closes = [x[1] for x in D]
        vols = [x[2] for x in D]
        c0, c1 = closes[-1], closes[-2]
        ma_now = sum(closes[-25:]) / 25
        ma_prev = sum(closes[-26:-1]) / 25
        avg20 = sum(vols[-21:-1]) / 20
        vr = vols[-1] / avg20 if avg20 else 0
        if c1 <= ma_prev and c0 > ma_now and vr >= RATIO:
            rows.append(row(c, nm.get(c, c), c0, c1, ma_now, vr))
    date = max(dates) if dates else today
    rows.sort(key=lambda r: -r["volRatio"])
    return {"date": date, "asof": f"{date} 15:30（終値）", "kind": "pm", "checked": checked,
            "generated": now.strftime("%Y-%m-%d %H:%M"), "rows": rows}


def scan_am(codes, nm, now):
    syms = [f"{c}.T" for c in codes]
    dfd = yf.download(syms, period="3mo", interval="1d", auto_adjust=False, group_by="ticker",
                      threads=True, progress=False)
    dfi = yf.download(syms, period="5d", interval="5m", auto_adjust=False, group_by="ticker",
                      threads=True, progress=False, prepost=False)
    today = now.strftime("%Y/%m/%d")
    rows, checked, last_ts = [], 0, None
    for c, s in zip(codes, syms):
        d = per_ticker(dfd, s, len(syms) > 1)
        it = per_ticker(dfi, s, len(syms) > 1)
        if d is None or it is None:
            continue
        D = [x for x in daily_of(d) if x[0] < today]  # 前日までの確定した日足
        if len(D) < 45:
            continue
        idx = pd.DatetimeIndex(it.index)
        idx = idx.tz_convert("Asia/Tokyo") if idx.tz is not None else idx.tz_localize("UTC").tz_convert("Asia/Tokyo")
        it = it.copy()
        it.index = idx
        it["day"] = idx.strftime("%Y/%m/%d")
        it["tod"] = idx.hour * 60 + idx.minute
        td = it[it["day"] == today]
        if td.empty:
            continue
        t_last = int(td["tod"].iloc[-1])
        ts = td.index[-1]
        last_ts = ts if last_ts is None or ts > last_ts else last_ts
        cum_today = float(td["Volume"].fillna(0).sum())
        fracs = []
        for day, g in it[it["day"] < today].groupby("day"):
            tot = float(g["Volume"].fillna(0).sum())
            if tot > 0:
                fracs.append(float(g[g["tod"] <= t_last]["Volume"].fillna(0).sum()) / tot)
        fracs = fracs[-4:]  # 直近4日（日付順なので後ろの4つ）
        fracs = [f for f in fracs if f > 0]
        if not fracs:
            continue
        checked += 1
        pred = cum_today / (sum(fracs) / len(fracs))
        closes = [x[1] for x in D]
        vols = [x[2] for x in D]
        price = float(td["Close"].iloc[-1])
        prev_c = closes[-1]
        ma_prev = sum(closes[-25:]) / 25
        ma_now = (sum(closes[-24:]) + price) / 25
        avg20 = sum(vols[-20:]) / 20
        vr = pred / avg20 if avg20 else 0
        if prev_c <= ma_prev and price > ma_now and vr >= RATIO:
            rows.append(row(c, nm.get(c, c), price, prev_c, ma_now, vr))
    rows.sort(key=lambda r: -r["volRatio"])
    asof = (last_ts + timedelta(minutes=5)).strftime("%Y/%m/%d %H:%M") if last_ts is not None else None
    return {"date": today, "asof": asof, "kind": "am", "checked": checked,
            "generated": now.strftime("%Y-%m-%d %H:%M"), "rows": rows,
            "note": "Yahoo!ファイナンスの5分足（約20分遅れ）。出来高は途中までの分から1日分を予想" + ("" if asof else "。今日の5分足がない（休場など）")}


def main():
    mode = (sys.argv[1] if len(sys.argv) > 1 else "pm").lower()
    now = datetime.now(JST)
    codes = [str(c).strip().upper() for c in jload(ROOT / "scan_universe.json", {"codes": []})["codes"]]
    nm = names()
    res = scan_am(codes, nm, now) if mode == "am" else scan_pm(codes, nm, now)
    jsave(DATA / f"scan_{mode}.json", res)
    hist = jload(DATA / "scan_history.json", {"days": {}})
    hist["days"].setdefault(res["date"], {})[mode] = {k: res[k] for k in ("asof", "checked", "rows")}
    for k in sorted(hist["days"])[:-120]:  # 直近120日分だけ残す
        del hist["days"][k]
    hist["updated"] = res["generated"]
    jsave(DATA / "scan_history.json", hist)
    print(f"{mode} {res['date']} asof={res['asof']} 調べた {res['checked']}銘柄 → 該当 {len(res['rows'])}件")
    for r in res["rows"]:
        print(f"  {r['code']} {r['name']} {r['price']} 前日比{r['chg']:+.2%} 25日線{r['dev']:+.2%} 出来高{r['volRatio']}倍")


if __name__ == "__main__":
    main()
