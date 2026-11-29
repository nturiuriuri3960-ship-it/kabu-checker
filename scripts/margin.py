"""JPXの「銘柄別信用取引残高」（日次PDF）から、登録銘柄の信用残を取り出す。

まずは形式確認用：見つかった行と見出しを data/margin_raw.txt に書き出す。
"""
import json
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pdfplumber

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
JST = timezone(timedelta(hours=9))
URL = "https://www.jpx.co.jp/markets/statistics-equities/margin/tvdivq0000001rnl-att/{d}_mtall.pdf"


def download(d: str):
    req = urllib.request.Request(URL.format(d=d), headers={"User-Agent": "Mozilla/5.0 kabu-checker"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except Exception as e:  # noqa: BLE001
        print(f"  {d}: {e}")
        return None


def main():
    tickers = json.loads((ROOT / "tickers.json").read_text(encoding="utf-8"))
    codes = [str(t["code"]).upper() + "0" for t in tickers]
    out = []
    today = datetime.now(JST)
    got = 0
    for back in range(0, 10):
        d = (today - timedelta(days=back)).strftime("%Y%m%d")
        pdf = download(d)
        if not pdf:
            continue
        p = DATA / "_tmp.pdf"
        p.write_bytes(pdf)
        with pdfplumber.open(p) as doc:
            out.append(f"=== {d} pages={len(doc.pages)}")
            first = doc.pages[0].extract_text() or ""
            out.append("--- page1 head ---")
            out += first.splitlines()[:25]
            for i, page in enumerate(doc.pages):
                txt = page.extract_text() or ""
                for line in txt.splitlines():
                    if any(c in line for c in codes):
                        out.append(f"[p{i+1}] {line}")
        p.unlink()
        got += 1
        if got >= 1:
            break
        time.sleep(1)
    (DATA / "margin_raw.txt").write_text("\n".join(out), encoding="utf-8")


if __name__ == "__main__":
    main()
