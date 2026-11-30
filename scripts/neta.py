"""今日の動画ネタ：市場全体から「インパクトの大きい株ニュース」を5つ選んで data/neta.json に保存する。

選び方（キーワードの点数づけ。人が読んで最終判断する前提の候補出し）
  - 見出しの強さ：ストップ高・安、急騰・急落・暴落、上場来高値・最高値、TOB・買収、上方・下方修正、一時○%高・安（%が大きいほど高い）など
  - 話題の広さ：同じ話題（同じ会社・同じ出来事）を報じた記事の数
  - 新しさ：直近ほど高い
  - 身近さ：保有・登録銘柄（tickers.json）なら少し加点
  - 日経平均が前日比±2%以上なら、それ自体を候補にする（data/N225.json）
同じ会社・同じ話題は1つにまとめ、上位5つを出す。売買の推奨はしない。
取得元：Google ニュース検索RSS ＋ Bing ニュースRSS（無料・キー不要）。標準ライブラリだけで動く。
使い方：python scripts/neta.py
"""
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
JST = timezone(timedelta(hours=9))
NOW = datetime.now(JST)
SINCE = NOW - timedelta(hours=30)
UA = {"User-Agent": "Mozilla/5.0 (kabu-checker neta; personal use)"}
TOP = 5

QUERIES = ["ストップ高", "ストップ安", "株価 急騰", "株価 急落", "上場来高値", "TOB 株", "買収 株価",
           "上方修正 株価", "下方修正 株価", "決算 サプライズ 株", "日経平均 大幅", "株 一時 %高", "株 一時 %安",
           "IPO 初値", "自社株買い 株価", "東証 話題株"]

RULES = [  # (パターン, 点数, 理由の言葉)
    (r"ストップ高", 9, "ストップ高"), (r"ストップ安", 9, "ストップ安"),
    (r"暴騰|爆騰", 7, "暴騰"), (r"暴落|急落", 6, "急落"), (r"急騰|急伸|急反発", 6, "急騰"),
    (r"上場来高値|史上最高値|最高値更新|最高値", 6, "最高値"), (r"上場来安値|年初来安値", 4, "安値更新"),
    (r"TOB|公開買い付け|公開買付", 8, "TOB"), (r"買収|経営統合|合併", 6, "買収・統合"),
    (r"上方修正|最高益|大幅増益|上振れ", 5, "上方修正・好決算"), (r"下方修正|赤字転落|大幅減益|下振れ", 5, "下方修正・悪決算"),
    (r"初値", 4, "IPO"), (r"自社株買い|自己株", 3, "自社株買い"), (r"増配|記念配", 3, "増配"),
    (r"日経平均.{0,8}(\d{3,4})円(高|安)", 5, "日経平均の大きな動き"), (r"不祥事|不正|粉飾|行政処分|提訴", 5, "不祥事"),
]
ROUNDUP = re.compile(r"本日の|一覧|まとめ|S高＝|S安＝|銘柄数|話題株ピックアップ|注目銘柄")
PCT = re.compile(r"(\d{1,3}(?:\.\d)?)\s*[%％]\s*(高|安|上昇|下落)")
NOISE = re.compile(r"株価・株式情報|掲示板|株つぶやき|ランキング\d*選|おすすめ銘柄|PR|【PR】|セミナー|年収|求人|福袋")


def get(url, timeout=15):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
            return r.read()
    except Exception as e:  # noqa: BLE001
        print("取得失敗:", url[:90], e)
        return None


def jload(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


_gfail = [0]


def rss(url, kind):
    raw = get(url)
    if kind == "g":
        _gfail[0] = 0 if raw else _gfail[0] + 1
    out = []
    if not raw:
        return out
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return out
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = it.findtext("link") or ""
        src = ""
        if kind == "g":
            el = it.find("source")
            src = (el.text or "").strip() if el is not None else ""
            if src and title.endswith(" - " + src):
                title = title[: -len(" - " + src)]
        else:
            m = re.search(r"[?&]url=([^&]+)", link)
            if m:
                link = urllib.parse.unquote(m.group(1))
            for c in it:
                if c.tag.endswith("}Source"):
                    src = (c.text or "").strip()
        try:
            dt = parsedate_to_datetime(it.findtext("pubDate")).astimezone(JST)
        except Exception:  # noqa: BLE001
            continue
        if dt < SINCE or NOISE.search(title):
            continue
        desc = re.sub(r"<[^>]+>", "", it.findtext("description") or "") if kind == "b" else ""
        out.append({"title": title, "url": link, "src": src or ("Googleニュース" if kind == "g" else "Bingニュース"),
                    "dt": dt, "desc": re.sub(r"\s+", " ", desc).strip()[:120]})
    return out


def search(q):
    g = [] if _gfail[0] >= 2 else rss(f"https://news.google.com/rss/search?q={urllib.parse.quote(q + ' when:2d')}&hl=ja&gl=JP&ceid=JP:ja", "g")
    time.sleep(0.8)
    b = rss(f"https://www.bing.com/news/search?q={urllib.parse.quote(q)}&format=rss&setlang=ja&cc=JP&mkt=ja-JP", "b")
    time.sleep(0.8)
    print(f"検索「{q}」 Google {len(g)}件・Bing {len(b)}件")
    return g + b


def company_index():
    """銘柄名 → コード（symbols.json）。短すぎる名前は誤爆するので3文字以上"""
    idx = {}
    for r in jload(DATA / "symbols.json", {"rows": []})["rows"]:
        code, name = r[0], r[1]
        for n in {name, re.sub(r"(ホールディングス|ＨＤ|HD|グループ)$", "", name)}:
            n = n.strip()
            if len(n) >= 3 and not re.fullmatch(r"[A-Za-zＡ-Ｚａ-ｚ]+", n):
                idx.setdefault(n, code)
    for t in jload(ROOT / "tickers.json", []):
        idx.setdefault(t["name"], t["code"])
    return sorted(idx.items(), key=lambda x: -len(x[0]))


EDGE = "ァ-ヶーｦ-ﾟA-Za-zＡ-Ｚａ-ｚ0-9０-９"


def find_company(title, idx):
    """見出しの中の会社名。カタカナや英字の途中に入っている名前（「ハイレックス」の中の「レック」など）は使わない"""
    for name, code in idx:
        i = title.find(name)
        while i >= 0:
            before = title[i - 1] if i > 0 else ""
            after = title[i + len(name)] if i + len(name) < len(title) else ""
            if not (before and re.match(f"[{EDGE}]", before)) and not (after and re.match(f"[{EDGE}]", after) and re.match(f"[{EDGE}]", name[-1])):
                return code, name
            i = title.find(name, i + 1)
    return None, None


def score(title):
    s, why = 0, []
    for pat, pt, w in RULES:
        if re.search(pat, title):
            s += pt
            why.append(w)
    if ROUNDUP.search(title):  # 「本日のストップ高一覧」のようなまとめ記事は1つの話題ではないので下げる
        s *= 0.35
        why.append("まとめ記事")
    m = [float(x[0]) for x in PCT.findall(title)]
    if m:
        p = max(m)
        s += min(10, p / 2)
        why.append(f"{p:g}%の値動き")
    return s, why


def main():
    idx = company_index()
    held = {str(t["code"]) for t in jload(ROOT / "tickers.json", [])}
    arts = []
    for q in QUERIES:
        arts += search(q)
    # 重複（同じ見出し）を消す
    seen, uniq = set(), []
    for a in sorted(arts, key=lambda a: a["dt"], reverse=True):
        k = re.sub(r"\W", "", a["title"])[:22]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(a)
    # 会社ごと（会社が分からなければ見出しの頭）に話題をまとめる
    groups = {}
    for a in uniq:
        s, why = score(a["title"])
        if s <= 0:
            continue
        code, name = find_company(a["title"], idx)
        key = code or re.sub(r"\W", "", a["title"])[:12]
        g = groups.setdefault(key, {"code": code, "name": name, "arts": [], "best": None, "s": 0, "why": set()})
        g["arts"].append(a)
        g["why"].update(why)
        if s > g["s"]:
            g["s"], g["best"] = s, a
    cands = []
    for g in groups.values():
        b = g["best"]
        hours = (NOW - b["dt"]).total_seconds() / 3600
        srcs = {a["src"] for a in g["arts"]}
        total = g["s"] + min(6, 2 * (len(srcs) - 1)) + max(0, 4 - hours / 6) + (3 if g["code"] in held else 0)
        if not g["code"]:  # 会社が特定できない記事（社説・相場全体の話など）は少し下げる
            total *= 0.6
        if re.search(r"社説|コラム|論説|寄稿", b["title"]):
            total *= 0.5
        cands.append({"score": round(total, 1), "code": g["code"], "name": g["name"], "title": b["title"], "url": b["url"],
                      "src_name": b["src"], "time": b["dt"].strftime("%Y-%m-%d %H:%M"), "summary": b.get("desc", ""),
                      "why": sorted(g["why"]), "sources": len(srcs), "held": g["code"] in held,
                      "related": [{"title": a["title"], "url": a["url"], "src_name": a["src"]} for a in g["arts"] if a is not b][:3]})
    # 日経平均の大きな動き
    n = jload(DATA / "N225.json", {}).get("rows", [])
    if len(n) >= 2 and n[-2][4]:
        ch = n[-1][4] / n[-2][4] - 1
        if abs(ch) >= 0.02:
            cands.append({"score": 14 + abs(ch) * 300, "code": None, "name": "日経平均",
                          "title": f"日経平均 {ch:+.2%}（{n[-1][4] - n[-2][4]:+,.0f}円）の {n[-1][4]:,.0f}円（{n[-1][0]}）",
                          "url": "", "src_name": "株価データ（N225.json）", "time": n[-1][0].replace("/", "-"), "summary": "",
                          "why": ["日経平均の大きな動き"], "sources": 0, "held": False, "related": []})
    cands.sort(key=lambda c: -c["score"])
    top = cands[:TOP]
    for i, c in enumerate(top, 1):
        c["rank"] = i
    out = {"updated": NOW.strftime("%Y-%m-%d %H:%M"), "range": f"{SINCE.strftime('%m/%d %H:%M')} 以降の報道",
           "note": "見出しのキーワード・報じた媒体の数・新しさで自動で選んだ候補。中身は元記事で確認を。売買の推奨ではありません",
           "items": top, "candidates": len(cands)}
    (DATA / "neta.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"neta.json：候補 {len(cands)}件 → 上位 {len(top)}件")
    for c in top:
        print(f"  {c['rank']}. [{c['score']}] {c['title'][:60]}（{'・'.join(c['why'])}、{c['sources']}媒体）")


if __name__ == "__main__":
    main()
