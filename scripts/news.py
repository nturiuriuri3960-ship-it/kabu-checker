"""株ニュース：tickers.json の銘柄（保有・登録）について、その日の重要ニュースを data/news.json にまとめる。

選び方は Obsidian「Muse/株ニュースの探し方仕様書.md」に合わせる。
  ① 決算・業績修正・配当・自社株買いなどの開示（TDnet）。当日・翌営業日の決算予定は最優先
  ② 保有銘柄の目立つ値動き（前日比±4%以上 か 出来高が20日平均の2倍以上）と、その理由の候補（ニュースの見出し）
  ③ 日銀・FOMC・米CPI・米雇用統計（events.json）と、それに関するニュース
  ④ 半導体／NAND市況（マイクロン・サンディスク・サムスン電子など。キオクシアに直結）
売買の推奨はしない。事実と「見るべきポイント」まで。
コンセンサスは、ニュースの見出しに「市場予想」「コンセンサス」などがあるときだけ、その見出しを出典つきで載せる。
無いときは「コンセンサスは確認できず」と書き、数字を作らない。

取得元（どちらも無料・キー不要）
  - 適時開示：やのしん TDnet WebAPI  https://webapi.yanoshin.jp/webapi/tdnet/list/<コード>.json
  - ニュース：Google ニュースの検索RSS（日本語）
使い方：python scripts/news.py   （標準ライブラリだけで動く）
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
UA = {"User-Agent": "Mozilla/5.0 (kabu-checker news; personal use)"}

MOVE_PCT = 4.0      # 目立つ値動き：前日比 ±4% 以上
MOVE_VOL = 2.0      # または出来高が20日平均の2倍以上
PER_STOCK = 4       # 銘柄ごとに残すニュースの数
TOP_N = 10          # 全体のニュース欄に出す数（目安）

MACRO_TYPES = {"fomc": "FOMC", "boj": "日銀会合", "cpi": "米CPI", "jobs": "米雇用統計"}
SEMI_QUERIES = ["NAND 価格", "マイクロン 株価 OR 決算", "サンディスク OR SanDisk 株", "メモリー半導体 市況", "サムスン電子 メモリー"]
SEMI_WORDS = ["NAND", "メモリ", "マイクロン", "Micron", "サンディスク", "SanDisk", "サムスン", "SKハイニックス", "DRAM", "HBM"]
# 銘柄ニュースは株・業績に関係する見出しだけ残す（PR・採用・スポーツなどを外す）
FIN_WORDS = re.compile(r"株|決算|業績|増益|減益|増収|減収|最高益|赤字|黒字|配当|自社株|自己株|上方修正|下方修正|上振れ|下振れ|"
                       r"目標株価|格付|レーティング|買収|出資|提携|TOB|上場|続伸|続落|反発|反落|急騰|急落|高値|安値|ストップ|"
                       r"一時\d|%高|%安|％高|％安|売り|買い|空売り|信用|市場予想|コンセンサス|ガイダンス|見通し")
NOISE = re.compile(r"株価・株式情報|株つぶやき|掲示板|年収|口コミ|就職|採用|福袋|移籍|FA宣言|FA権")
MACRO_QUERIES = {"boj": "日銀 金融政策 OR 利上げ", "fomc": "FOMC OR パウエル OR 米利下げ", "fx": "ドル円 為替 相場"}
MACRO_WORDS = {"boj": ["日銀", "植田", "利上げ"], "fomc": ["FOMC", "FRB", "パウエル", "利下げ"], "fx": ["ドル円", "円安", "円高", "為替"]}

# 開示タイトルの分類（上から順に当てる）。None は載せない
TD_RULES = [
    (r"決算短信|四半期決算|決算説明", "earn", "決算発表"),
    (r"業績予想の修正|業績予想及び配当予想の修正|予想値と実績値との差異|業績の差異|上方修正|下方修正", "revision", "業績修正"),
    (r"配当", "dividend", "配当"),
    (r"自己株式の取得|自己株式の消却|自社株", "buyback", "自社株買い"),
    (r"株式分割|公開買付|TOB|合併|経営統合|資本業務提携|業務提携|子会社化|株式交換|譲渡|新株|第三者割当|上場", "major", "重要な開示"),
]

# 載せない開示（よくある事務的なもの）
TD_SKIP = re.compile(r"譲渡制限付株式|株式報酬|株式ユニット|転換価額の調整|連結子会社間|子会社からの配当|取得状況|払込完了|コーポレート・ガバナンス|役員|人事|定款")

CONS_WORDS = re.compile(r"市場予想|コンセンサス|予想を上回|予想を下回|予想上回|予想下回|上振れ|下振れ|予想超え|予想に届かず|会社計画を上回|会社計画を下回")


def get(url, timeout=20, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(1.5 * (i + 1))
    print("取得失敗:", url, err)
    return None


def jload(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def is_jp(code):
    return bool(re.fullmatch(r"\d[0-9A-Z]{3}", code))


def biz_day(d, step):
    """土日を飛ばして step 営業日ずらす（祝日は考えない）"""
    while True:
        d = d + timedelta(days=step)
        if d.weekday() < 5:
            return d


TODAY = NOW.date()
PREV_BIZ = biz_day(TODAY, -1)
NEXT_BIZ = biz_day(TODAY, 1) if NOW.hour >= 15 or TODAY.weekday() >= 5 else TODAY
SINCE = datetime.combine(PREV_BIZ, datetime.min.time(), JST)   # 範囲：前営業日の0時から


def norm(s):
    return re.sub(r"[\s　「」『』【】\[\]（）()、。・!！?？:：\-—–|｜]", "", s)[:24]


# ---------- Google ニュース ----------
_gn_cache = {}


_google_fail = [0]


def google_news(query, days):
    """Google ニュース。GitHub Actions からは 503 で断られることがあるので、2回続けて失敗したらその回は使わない"""
    if _google_fail[0] >= 2:
        return []
    q = urllib.parse.quote(f"{query} when:{days}d")
    raw = get(f"https://news.google.com/rss/search?q={q}&hl=ja&gl=JP&ceid=JP:ja", timeout=15, tries=1)
    _google_fail[0] = 0 if raw else _google_fail[0] + 1
    out = []
    if raw:
        try:
            root = ET.fromstring(raw)
            for it in root.iter("item"):
                title = (it.findtext("title") or "").strip()
                src_el = it.find("source")
                src = (src_el.text or "").strip() if src_el is not None else ""
                if src and title.endswith(" - " + src):
                    title = title[: -len(" - " + src)]
                try:
                    dt = parsedate_to_datetime(it.findtext("pubDate")).astimezone(JST)
                except Exception:  # noqa: BLE001
                    continue
                if dt < SINCE - timedelta(hours=9):  # 前営業日の朝より古いものは捨てる
                    continue
                out.append({"title": title, "url": it.findtext("link") or "", "src_name": src or "Googleニュース",
                            "time": dt.strftime("%Y-%m-%d %H:%M")})
        except ET.ParseError as e:
            print("RSSの読み取り失敗:", query, e)
    time.sleep(1.0)
    return out


def bing_news(query, days):
    """Bing ニュースのRSS。元記事のURLと短い要約（description）が取れる。時刻はずれることがあるので日付だけ使う"""
    q = urllib.parse.quote(query)
    raw = get(f"https://www.bing.com/news/search?q={q}&format=rss&setlang=ja&cc=JP&mkt=ja-JP")
    out = []
    if raw:
        try:
            root = ET.fromstring(raw)
            for it in root.iter("item"):
                title = (it.findtext("title") or "").strip()
                link = it.findtext("link") or ""
                m = re.search(r"[?&]url=([^&]+)", link)
                if m:
                    link = urllib.parse.unquote(m.group(1))
                src = ""
                for c in it:
                    if c.tag.endswith("}Source"):
                        src = (c.text or "").strip()
                try:
                    dt = parsedate_to_datetime(it.findtext("pubDate")).astimezone(JST)
                except Exception:  # noqa: BLE001
                    continue
                if dt < SINCE - timedelta(hours=12) or "note.com" in link:
                    continue
                desc = re.sub(r"\s+", " ", it.findtext("description") or "").strip()
                out.append({"title": title, "url": link, "src_name": src or "Bingニュース",
                            "time": dt.strftime("%Y-%m-%d"), "desc": desc[:110] + ("…" if len(desc) > 110 else "")})
        except ET.ParseError as e:
            print("Bing RSSの読み取り失敗:", query, e)
    time.sleep(1.0)
    return out


def gnews(query, days=2, limit=10):
    """Google ニュースと Bing ニュースを合わせる（GitHub Actions からは片方が空になることがあるため）"""
    key = (query, days)
    if key in _gn_cache:
        return _gn_cache[key]
    g, b = google_news(query, days), bing_news(query, days)
    print(f"検索「{query}」 Google {len(g)}件・Bing {len(b)}件")
    merged = {}
    for n in g:
        n["desc"] = ""
        merged[norm(n["title"])] = n
    for n in b:
        k = norm(n["title"].rstrip(" .…"))[:16]
        hit = next((v for kk, v in merged.items() if kk[:16] == k), None)
        if hit:
            hit["desc"] = hit["desc"] or n["desc"]
            if "news.google.com" in hit["url"]:
                hit["url"] = n["url"]
        else:
            merged[norm(n["title"])] = n
    out = sorted(merged.values(), key=lambda x: x["time"], reverse=True)[:limit]
    _gn_cache[key] = out
    return out


# ---------- TDnet ----------
def tdnet(code):
    raw = get(f"https://webapi.yanoshin.jp/webapi/tdnet/list/{code}.json?limit=30")
    if not raw:
        return []
    try:
        items = json.loads(raw).get("items", [])
    except Exception:  # noqa: BLE001
        return []
    out, kinds = [], set()
    for x in items:
        t = x.get("Tdnet", {})
        try:
            dt = datetime.strptime(t["pubdate"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=JST)
        except Exception:  # noqa: BLE001
            continue
        if dt < SINCE:
            continue
        title = t.get("title", "")
        if TD_SKIP.search(title):
            continue
        for pat, kind, label in TD_RULES:
            if re.search(pat, title):
                if (kind, dt.date()) in kinds:  # 同じ日の同じ種類（決算短信と説明会資料など）は1つに
                    break
                kinds.add((kind, dt.date()))
                url = t.get("document_url") or ""
                url = re.sub(r"^https://webapi\.yanoshin\.jp/rd\.php\?", "", url)
                out.append({"title": title, "kind": kind, "label": label, "url": url, "time": dt.strftime("%Y-%m-%d %H:%M")})
                break
    return out


def consensus_for(name):
    """見出しにコンセンサス比較がある記事を探す。無ければ None"""
    for n in gnews(f"{name} 決算", days=3, limit=15):
        if name[:3] in n["title"] and CONS_WORDS.search(n["title"]):
            return n
    return None


# ---------- 値動き ----------
def price_move(code):
    d = jload(DATA / f"{code}.json", None)
    if not d or len(d.get("rows", [])) < 22:
        return None
    rows = d["rows"]
    last, prev = rows[-1], rows[-2]
    if not prev[4] or not last[4]:
        return None
    chg = (last[4] / prev[4] - 1) * 100
    vols = [r[5] for r in rows[-21:-1] if r[5]]
    vr = (last[5] / (sum(vols) / len(vols))) if vols and last[5] else 0
    live = last[0].replace("/", "-") == TODAY.isoformat() and is_jp(code) and (NOW.hour, NOW.minute) < (15, 45)
    return {"date": last[0], "close": last[4], "chg": round(chg, 2), "volRatio": round(vr, 2), "cur": d.get("cur", "JPY"), "live": live}


def fmt_price(v, cur):
    return f"{v:,.2f}ドル" if cur == "USD" else f"{v:,.0f}円"


# ---------- まとめ ----------
def main():
    tickers = jload(ROOT / "tickers.json", [])
    events = jload(DATA / "events.json", {"events": []}).get("events", [])
    items = []

    def add(**kw):
        kw.setdefault("codes", [kw["code"]] if kw.get("code") else [])
        items.append(kw)

    def ev_date(e):
        try:
            return datetime.strptime(e["date"].replace("-", "/"), "%Y/%m/%d").date()
        except Exception:  # noqa: BLE001
            return None

    for t in tickers:
        code, name = str(t["code"]), t.get("name", "")
        short = re.sub(r"(ホールディングス|HD|ＨＤ)$", "", name) or name
        news = [n for n in gnews(f"{short} 株") if (short[:3] in n["title"] or name[:3] in n["title"])
                and FIN_WORDS.search(n["title"]) and not NOISE.search(n["title"])]

        # ① 決算予定（当日・翌営業日）…最優先
        for e in events:
            if e.get("type") == "earn" and e.get("code") == code:
                d = ev_date(e)
                if d in (TODAY, NEXT_BIZ):
                    when = "今日" if d == TODAY else f"{d.month}/{d.day}（次の営業日）"
                    est = "推定" in e.get("title", "") or e.get("src") == "yfinance"
                    add(cat="earn", prio=0, code=code, kind="event",
                        title=f"{name}：{when}に決算発表予定",
                        summary=e.get("title", "") + ("（日付はyfinanceの推定。会社の発表で要確認）" if est else ""),
                        points="発表時刻と、会社予想・コンセンサスに対して売上・営業利益がどうだったかを確認。通期予想の修正の有無も見る",
                        consensus="コンセンサスは確認できず（発表前）",
                        src_name="決算予定（events.json）", url="", time=d.strftime("%Y-%m-%d"))

        # ① 開示（国内株だけ）
        if is_jp(code):
            for x in tdnet(code):
                cons = None
                cons_text = None
                if x["kind"] in ("earn", "revision"):
                    cons = consensus_for(short)
                    cons_text = (f"報道：「{cons['title']}」（{cons['src_name']}）" if cons else "コンセンサスは確認できず")
                pts = {
                    "earn": "実績が会社予想・コンセンサスを上回ったか下回ったか、通期予想の修正、翌日の株価の反応",
                    "revision": "新しい会社予想と、発表前のコンセンサスとの差。修正の理由（一時的か続くものか）",
                    "dividend": "1株配当の増減と配当利回り、配当方針の変更の有無",
                    "buyback": "取得の上限（株数・金額）が発行済み株式の何%か、取得期間",
                    "major": "中身（相手・金額・時期）と、1株あたりの価値への影響",
                }[x["kind"]]
                add(cat="earn", prio=1 if x["kind"] in ("earn", "revision") else 2, code=code, kind="tdnet",
                    title=f"{name}：{x['title']}", summary=f"{x['label']}の適時開示（{x['time']}）",
                    points=pts, consensus=cons_text, consensus_url=(cons or {}).get("url", ""),
                    src_name="TDnet 適時開示", url=x["url"], time=x["time"])

        # ② 目立つ値動き
        mv = price_move(code)
        if mv and (abs(mv["chg"]) >= MOVE_PCT or mv["volRatio"] >= MOVE_VOL):
            reason = news[0] if news else None
            add(cat="move", prio=1.5 if abs(mv["chg"]) >= MOVE_PCT else 3, code=code, kind="price",
                title=f"{name}：{mv['chg']:+.1f}%の{fmt_price(mv['close'], mv['cur'])}（{mv['date']}{' 場中の途中値' if mv['live'] else ''}）",
                summary=(f"出来高は途中までで20日平均の{mv['volRatio']:.1f}倍。" if mv["live"] else f"出来高は20日平均の{mv['volRatio']:.1f}倍。") +
                        (f"関連ニュース：「{reason['title']}」（{reason['src_name']}）" if reason else "理由は確認できず（関連ニュースが見つからない）"),
                points="値動きが材料によるものか、市場全体（日経平均・SOX）につれたものかを見分ける。25日線との位置も確認",
                src_name=(reason or {}).get("src_name", "株価データ"), url=(reason or {}).get("url", ""),
                time=(reason or {}).get("time", mv["date"].replace("/", "-")))

        # 銘柄ごとのニュース（その銘柄の画面用）
        for n in news[:PER_STOCK]:
            c = bool(CONS_WORDS.search(n["title"]))
            add(cat="stock", prio=4, code=code, kind="news", title=n["title"],
                summary=(n.get("desc") or f"{name}に関する報道"),
                points="", consensus=("見出しに市場予想との比較あり" if c else None),
                src_name=n["src_name"], url=n["url"], time=n["time"])

    # ③ 全体に効くイベント
    for e in events:
        if e.get("type") in MACRO_TYPES and ev_date(e) in (TODAY, NEXT_BIZ):
            d = ev_date(e)
            add(cat="macro", prio=1.2, kind="event", codes=[],
                title=f"{'今日' if d == TODAY else f'{d.month}/{d.day}'}：{e['title']}",
                summary="保有全体に効くイベント。日付は日本時間で結果が出る日",
                points="結果と市場予想との差、ドル円・米金利・日経先物の反応",
                src_name="重要イベント（events.json）", url="", time=d.strftime("%Y-%m-%d"))
    for k, q in MACRO_QUERIES.items():
        for n in gnews(q, days=1, limit=8):
            if any(w in n["title"] for w in MACRO_WORDS[k]) and not NOISE.search(n["title"]):
                add(cat="macro", prio=3.5, kind="news", codes=[], title=n["title"],
                    summary=(n.get("desc") or f"{ {'boj': '日銀', 'fomc': '米金融政策', 'fx': '為替'}[k] }の報道"),
                    points="保有全体（特に半導体・輸出株）への影響", src_name=n["src_name"], url=n["url"], time=n["time"])
                break

    # ④ 半導体／NAND市況（キオクシアに直結）
    kx = [str(t["code"]) for t in tickers if str(t["code"]) in ("285A", "6857")]
    semi = 0
    for q in SEMI_QUERIES:
        for n in gnews(q, days=2, limit=8):
            if any(w in n["title"] for w in SEMI_WORDS) and not NOISE.search(n["title"]):
                add(cat="semi", prio=2.5, kind="news", codes=kx, title=n["title"],
                    summary=(n.get("desc") or "半導体・メモリー市況の報道"),
                    points="NAND・DRAMの価格や同業の決算・株価は、キオクシアの業績・株価に直結しやすい",
                    src_name=n["src_name"], url=n["url"], time=n["time"])
                semi += 1
                break
        if semi >= 3:
            break

    # 重なりを消す（見出しの頭が同じもの）
    seen, uniq = set(), []
    for it in sorted(items, key=lambda x: (x["prio"], x.get("time", "")[::-1])):
        k = norm(it["title"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(it)
    # 同じ優先度の中では新しい順
    uniq.sort(key=lambda x: (x["prio"], -int(re.sub(r"\D", "", x.get("time", "0"))[:12] or 0)))
    for i, it in enumerate(uniq):
        it["top"] = i < TOP_N and it["cat"] != "stock" or (it["cat"] == "stock" and i < TOP_N and len([u for u in uniq if u["cat"] != "stock"]) < 3)
        it.setdefault("consensus", None)
        it.setdefault("consensus_url", "")

    out = {
        "updated": NOW.strftime("%Y-%m-%d %H:%M"),
        "range": f"{SINCE.strftime('%Y-%m-%d')} 以降",
        "note": "見出し・開示の事実と見るべきポイントだけ。売買の推奨ではありません",
        "sources": ["TDnet（やのしん WebAPI）", "Google ニュース検索RSS", "events.json", "data/<コード>.json"],
        "empty": not any(it["top"] for it in uniq),
        "items": uniq,
    }
    (DATA / "news.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"news.json：{len(uniq)}件（全体欄 {sum(1 for x in uniq if x['top'])}件）")


if __name__ == "__main__":
    main()
