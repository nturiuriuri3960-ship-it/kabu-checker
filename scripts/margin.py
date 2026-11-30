"""JPXの「銘柄別信用取引残高」（日次PDF、2026/9/18〜）から、登録銘柄の信用残を取り出して保存する。

data/margin_<コード>.json = {code, updated, rows:[[申込日, 売残株数, 買残株数, 売残金額, 買残金額, 売残前日比, 買残前日比], ...]}
- 毎営業日16:00ごろに前営業日分が公開される
- まだ取っていない日を新しい順に取りに行く（1回の実行は最大 TIME_BUDGET 秒まで）
"""
import json
import re
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pdfplumber

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
JST = timezone(timedelta(hours=9))
URL = "https://www.jpx.co.jp/markets/statistics-equities/margin/tvdivq0000001rnl-att/{d}_mtall.pdf"
START = date(2026, 9, 18)  # 日次公表の開始
TIME_BUDGET = 25 * 60
CODE_RE = re.compile(r"\b(\d{3}[0-9A-Z]0) JP\d")
TOK_RE = re.compile(r"▲\s*[\d,\.]+%?|[\d,\.]+%?|\*|-")


def download(d: str):
    req = urllib.request.Request(URL.format(d=d), headers={"User-Agent": "Mozilla/5.0 kabu-checker"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except Exception as e:  # noqa: BLE001
        print(f"  {d}: 取得できず {e}")
        return None


def nums(tail: str):
    out = []
    for t in TOK_RE.findall(tail):
        if t in ("*", "-") or t.endswith("%"):
            out.append(None)
            continue
        neg = t.startswith("▲")
        v = float(t.replace("▲", "").replace(",", "").strip())
        out.append(-v if neg else v)
    return out


class Doc:
    def __init__(self, doc):
        self.doc, self.cache = doc, {}

    def text(self, i):
        if i not in self.cache:
            self.cache[i] = self.doc.pages[i].extract_text() or ""
        return self.cache[i]

    def span(self, i):
        codes = CODE_RE.findall(self.text(i))
        return (codes[0], codes[-1]) if codes else (None, None)

    def find(self, code):
        """コード順に並んでいるので二分探索でページを探す。"""
        lo, hi = 0, len(self.doc.pages) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            f, l = self.span(mid)
            if f is None:
                lo = mid + 1
                continue
            if code < f:
                hi = mid - 1
            elif code > l:
                lo = mid + 1
            else:
                return self.parse(mid, code)
        for i in (lo - 1, lo, lo + 1):  # 境目にある場合
            if 0 <= i < len(self.doc.pages):
                r = self.parse(i, code)
                if r:
                    return r
        return None

    def parse(self, i, code):
        shs = val = None
        for line in self.text(i).splitlines():
            if f"{code} JP" not in line:
                continue
            if "株数" in line and "Shs." in line:
                shs = nums(line.split("Shs.", 1)[1])
            elif "金額" in line and "Val." in line:
                val = nums(line.split("Val.", 1)[1])
        if not shs or len(shs) < 6 or shs[0] is None or shs[3] is None:
            return None
        sell_amt = val[0] if val and len(val) > 3 else None
        buy_amt = val[3] if val and len(val) > 3 else None
        return [shs[0], shs[3], sell_amt, buy_amt, shs[1], shs[4]]


def biz_days(start: date, end: date):
    d = end
    while d >= start:
        if d.weekday() < 5:
            yield d
        d -= timedelta(days=1)


def main():
    t0 = time.time()
    tickers = json.loads((ROOT / "tickers.json").read_text(encoding="utf-8"))
    codes = [c for c in (str(t["code"]).strip().upper() for t in tickers) if re.match(r"^\d[0-9A-Z]{2}[0-9A-Z]$", c)]
    store, missing_path = {}, DATA / "margin_missing.json"
    missing = set(json.loads(missing_path.read_text())) if missing_path.exists() else set()
    for c in codes:
        p = DATA / f"margin_{c}.json"
        store[c] = {r[0]: r for r in json.loads(p.read_text(encoding="utf-8"))["rows"]} if p.exists() else {}
    today = datetime.now(JST).date()
    for d in biz_days(START, today):
        ds, key = d.strftime("%Y%m%d"), d.strftime("%Y/%m/%d")
        if ds in missing or all(key in store[c] for c in codes):
            continue
        if time.time() - t0 > TIME_BUDGET:
            print("時間切れ。残りは次回")
            break
        pdf = download(ds)
        if not pdf:
            if (today - d).days > 7:
                missing.add(ds)  # 祝日などで公表がない日
            continue
        tmp = DATA / "_tmp.pdf"
        tmp.write_bytes(pdf)
        try:
            with pdfplumber.open(tmp) as doc:
                D = Doc(doc)
                for c in codes:
                    if key in store[c]:
                        continue
                    r = D.find(c + "0")
                    if r:
                        store[c][key] = [key] + r
                        print(f"  {key} {c}: 売残 {r[0]:,.0f} 買残 {r[1]:,.0f}")
                    else:
                        print(f"  {key} {c}: 見つからず")
        finally:
            tmp.unlink(missing_ok=True)
        time.sleep(1)
    now = datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    for c in codes:
        rows = sorted(store[c].values(), key=lambda r: r[0])
        for k, r in enumerate(rows):  # 前日比がない古い行は、ひとつ前の行との差で補う
            if len(r) < 7:
                p = rows[k - 1] if k else None
                r[5:] = [r[1] - p[1], r[2] - p[2]] if p else [None, None]
        (DATA / f"margin_{c}.json").write_text(
            json.dumps({"code": c, "updated": now, "source": URL.format(d="YYYYMMDD"), "rows": rows},
                       ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    missing_path.write_text(json.dumps(sorted(missing)), encoding="utf-8")
    (DATA / "margin_raw.txt").unlink(missing_ok=True)


if __name__ == "__main__":
    main()
