#!/usr/bin/env python3
"""HAN SECTOR LOG — daily sector move & reason updater.

Run by GitHub Actions every day at 22:10 UTC (07:10 KST) after the US close,
or manually via workflow_dispatch.

What it does
------------
1. Pulls 2 years of daily closes for 8 liquid US sector ETFs from Yahoo Finance (yfinance).
2. Writes data/sectors.json  (latest close: 1D / 5D / YTD %, 20-day sparkline, latest reason).
3. Appends to data/history.json (permanent log, deduped by date+ticker, never overwritten):
     - first run  : seeds the last 20 real trading days with ACTUAL price moves only
                    (no fabricated reasons — days without live news are labelled
                     "가격 변동 기록 · 당일 뉴스 미수집").
     - every run  : logs every significant move (|1D| >= 1.5%) for the latest session
                    plus a top-mover / top-loser pair on quiet days, with a
                    rule-based headline reason classification (honestly labelled).
4. Reason sources: yfinance news for the ETF + its top constituents, with a
   Google News RSS fallback (stdlib). If GEMINI_API_KEY is set, the headline
   classification is refined with gemini-2.5-flash (falls back silently to rules).

Honesty & privacy: price data and public news headlines only. No personal data.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

try:
    import yfinance as yf
except Exception as exc:  # pragma: no cover
    print(f"[fatal] yfinance import failed: {exc!r}", file=sys.stderr)
    sys.exit(2)

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
SECTORS_PATH = DATA_DIR / "sectors.json"
HISTORY_PATH = DATA_DIR / "history.json"

KST = dt.timezone(dt.timedelta(hours=9))
UTC = dt.timezone.utc

SIG_THRESHOLD = 1.5      # |1D %| that counts as a "significant move"
SEED_DAYS = 20           # trading days in history after the initial seed (incl. as_of)
SPARK_LEN = 20           # sparkline points
PRICE_ONLY_REASON = "가격 변동 기록 · 당일 뉴스 미수집"
PRICE_ONLY_CATEGORY = "가격 변동 기록"

# ───────────────────────────── tracked sectors ─────────────────────────────
SECTORS: list[dict[str, Any]] = [
    {
        "id": "spy", "name": "S&P 500", "sub": "시장 기준", "ticker": "SPY",
        "constituents": ["NVDA", "MSFT", "AAPL", "GOOGL", "AMZN", "META"],
        "theme": ["s&p 500", "wall street", "stock market", "stocks", "index futures", "futures"],
        "rss": "S&P 500 stocks",
    },
    {
        "id": "xlk", "name": "빅테크", "sub": "성장 · M7", "ticker": "XLK",
        "constituents": ["AAPL", "MSFT", "NVDA", "AVGO", "GOOGL", "META", "AMZN", "TSLA", "PLTR"],
        "theme": ["big tech", "magnificent seven", "mega-cap", "megacap", "tech stocks", "nvidia", "apple", "microsoft", "alphabet", "meta", "amazon", "tesla", "palantir", "artificial intelligence"],
        "rss": "big tech stocks Magnificent Seven",
    },
    {
        "id": "smh", "name": "반도체 / AI", "sub": "칩 · AI 인프라", "ticker": "SMH",
        "constituents": ["NVDA", "TSM", "AVGO", "AMD", "ASML", "MU", "AMAT", "LRCX"],
        "theme": ["semiconductor", "semiconductors", "chip", "chips", "chipmaker", "foundry", "wafer", "nvidia", "tsmc", "amd", "broadcom", "asml", "micron", "artificial intelligence", "ai"],
        "rss": "semiconductor stocks chips AI",
    },
    {
        "id": "xlf", "name": "금융", "sub": "은행 · 브로커", "ticker": "XLF",
        "constituents": ["JPM", "BAC", "GS", "WFC", "C", "BRK-B", "MS"],
        "theme": ["bank", "banks", "banking", "jpmorgan", "goldman", "financials", "wall street banks", "lender", "credit"],
        "rss": "bank stocks financials",
    },
    {
        "id": "xlv", "name": "헬스케어 / 제약", "sub": "빅파마", "ticker": "XLV",
        "constituents": ["LLY", "UNH", "JNJ", "ABBV", "MRK", "PFE", "TMO"],
        "theme": ["health care", "healthcare", "pharma", "pharmaceutical", "drugmaker", "eli lilly", "unitedhealth", "johnson & johnson", "pfizer", "merck", "abbvie"],
        "rss": "healthcare pharma stocks",
    },
    {
        "id": "xbi", "name": "바이오", "sub": "혁신제약 · 바이오텍", "ticker": "XBI",
        "constituents": ["MRNA", "VRTX", "REGN", "GILD", "AMGN", "ALNY", "BIIB", "INSM"],
        "theme": ["biotech", "biotechnology", "clinical", "fda", "drug trial", "moderna", "vertex", "regeneron", "gilead", "amgen", "gene therapy"],
        "rss": "biotech stocks FDA clinical trial",
    },
    {
        "id": "xlp", "name": "소비재", "sub": "필수소비재", "ticker": "XLP",
        "constituents": ["PG", "KO", "PEP", "WMT", "COST", "MDLZ", "PM"],
        "theme": ["consumer staples", "procter & gamble", "coca-cola", "pepsico", "walmart", "costco", "mondelez", "retail sales", "consumer"],
        "rss": "consumer staples stocks retail",
    },
    {
        "id": "xle", "name": "산업 / 에너지", "sub": "오일 · 산업재", "ticker": "XLE",
        "constituents": ["XOM", "CVX", "COP", "SLB", "EOG", "GE", "CAT"],
        "theme": ["oil", "crude", "opec", "exxon", "chevron", "energy stocks", "natural gas", "refiner", "industrial stocks", "caterpillar", "general electric"],
        "rss": "oil energy stocks crude",
    },
]
SECTOR_BY_TICKER = {s["ticker"]: s for s in SECTORS}
THEME_QUERY = {s["id"]: s["rss"] for s in SECTORS}

# ───────────────────────────── reason categories ─────────────────────────────
CATEGORIES: list[tuple[str, list[str]]] = [
    ("실적/가이던스", [
        "earnings", "guidance", "outlook", "forecast", "beats", "misses", "revenue",
        "profit", "eps", "quarterly", "quarter", "results", "raises guidance", "cuts guidance",
        "margins", "sales", "dividend", "buyback", "buybacks", "upgrade", "upgrades", "downgrade",
        "downgrades", "price target", "analyst", "analysts", "estimates", "estimate", "backlog",
        "orders", "profit warning",
    ]),
    ("금리/연준", [
        "fed", "fomc", "powell", "rate cut", "rate cuts", "rate hike", "rate hikes", "interest rates",
        "interest rate", "yields", "yield", "treasury", "treasuries", "10-year", "bond", "bonds",
        "inflation", "cpi", "pce", "payrolls", "jobs report", "jobless", "unemployment", "hawkish",
        "dovish", "central bank", "ecb", "boj", "dollar", "fed minutes", "rate decision",
    ]),
    ("정책/관세", [
        "tariff", "tariffs", "trade deal", "trade war", "trade truce", "export control", "export controls",
        "sanctions", "regulation", "regulatory", "antitrust", "ban", "bans", "white house", "trump",
        "congress", "subsidy", "subsidies", "tax", "taxes", "lawsuit", "probe", "investigation",
        "sec", "policy", "government", "entity list", "stimulus", "spending bill", "curb", "curbs",
        "export bill", "veto", "executive order", "bill",
    ]),
    ("신약/임상", [
        "fda", "clinical", "trial", "trials", "phase 1", "phase 2", "phase 3", "drug", "drugs",
        "approval", "approved", "pipeline", "patent", "label", "therapy", "obesity", "weight loss",
        "weight-loss", "biotech", "vaccine", "readout", "data readout", "advisory panel", "acquisition",
    ]),
    ("수급/차익실현", [
        "profit-taking", "profit taking", "selloff", "sell-off", "rebound", "rebounds", "rally",
        "rallies", "record high", "all-time high", "rotation", "inflow", "inflows", "outflow", "outflows",
        "flows", "short interest", "buy the dip", "dip", "volatility", "vix", "momentum", "hedge",
        "futures", "bubble", "valuation", "overbought", "oversold", "correction", "priced in",
        "year-end", "santa claus rally",
    ]),
]
CATEGORY_NAMES = [c[0] for c in CATEGORIES]
OTHER_CATEGORY = "일반/확인필요"


def _kw_regex(kws: list[str]) -> list[re.Pattern[str]]:
    out = []
    for kw in kws:
        pat = r"(?<![a-z0-9])" + re.escape(kw.lower()) + r"(?![a-z0-9])"
        out.append(re.compile(pat))
    return out


CATEGORY_RES = [(name, _kw_regex(kws)) for name, kws in CATEGORIES]

COMPANY_NAMES = {
    "AAPL": ["apple"], "MSFT": ["microsoft"], "NVDA": ["nvidia"], "AVGO": ["broadcom"],
    "GOOGL": ["alphabet", "google"], "META": ["meta"], "AMZN": ["amazon"], "TSLA": ["tesla"],
    "PLTR": ["palantir"], "TSM": ["tsmc", "taiwan semiconductor"], "AMD": ["amd"],
    "ASML": ["asml"], "MU": ["micron"], "AMAT": ["applied materials"], "LRCX": ["lam research"],
    "JPM": ["jpmorgan", "jp morgan"], "BAC": ["bank of america"], "GS": ["goldman sachs"],
    "WFC": ["wells fargo"], "C": ["citigroup"], "BRK-B": ["berkshire"], "MS": ["morgan stanley"],
    "LLY": ["eli lilly", "lilly"], "UNH": ["unitedhealth", "unitedhealth group"], "JNJ": ["johnson & johnson", "johnson and johnson"],
    "ABBV": ["abbvie"], "MRK": ["merck"], "PFE": ["pfizer"], "TMO": ["thermo fisher"],
    "MRNA": ["moderna"], "VRTX": ["vertex"], "REGN": ["regeneron"], "GILD": ["gilead"],
    "AMGN": ["amgen"], "ALNY": ["alnylam"], "BIIB": ["biogen"], "INSM": ["insmed"],
    "PG": ["procter & gamble", "procter and gamble"], "KO": ["coca-cola", "coca cola"],
    "PEP": ["pepsico"], "WMT": ["walmart"], "COST": ["costco"], "MDLZ": ["mondelez"], "PM": ["philip morris"],
    "XOM": ["exxon"], "CVX": ["chevron"], "COP": ["conocophillips"], "SLB": ["schlumberger", "s lb"],
    "EOG": ["eog"], "GE": ["general electric"], "CAT": ["caterpillar"], "XLE": ["energy select"],
    "XLK": ["technology select"], "SMH": ["vanecksemiconductor", "vaneck semiconductor"], "XLF": ["financial select"],
    "XLV": ["health care select", "healthcare select"], "XBI": ["spdr s&p biotech"], "XLP": ["consumer staples select"],
    "SPY": ["spdr s&p 500"],
}

# ───────────────────────────── helpers ─────────────────────────────


def log(msg: str) -> None:
    print(msg, flush=True)


def safe_round(x: Any, nd: int = 2) -> float | None:
    try:
        v = float(x)
    except Exception:
        return None
    if v is None or math.isnan(v) or math.isinf(v):
        return None
    return round(v, nd)


def now_utc() -> dt.datetime:
    return dt.datetime.now(UTC)


def iso_z(t: dt.datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def date_to_epoch_utc(d: str) -> float:
    return dt.datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=UTC).timestamp()


# ───────────────────────────── price data ─────────────────────────────


def fetch_closes(ticker: str, retries: int = 3) -> dict[str, float]:
    """Return {YYYY-MM-DD: close} using yfinance with retry/backoff."""
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            t = yf.Ticker(ticker)
            hist = t.history(period="2y", interval="1d", auto_adjust=False, timeout=25)
            if hist is None or len(hist) == 0 or "Close" not in hist.columns:
                raise RuntimeError("empty history")
            out: dict[str, float] = {}
            for idx, row in hist.iterrows():
                close = safe_round(row.get("Close"), 4)
                if close is None or close <= 0:
                    continue
                try:
                    d = idx.tz_localize(None).strftime("%Y-%m-%d") if idx.tzinfo else idx.strftime("%Y-%m-%d")
                except Exception:
                    d = str(idx)[:10]
                out[d] = close
            if len(out) < 30:
                raise RuntimeError(f"too few bars ({len(out)})")
            return out
        except Exception as exc:
            last_err = exc
            log(f"[warn] history {ticker} attempt {attempt} failed: {exc!r}")
            time.sleep(2 * attempt)
    raise RuntimeError(f"history fetch failed for {ticker}: {last_err!r}")


def pct(a: float, b: float) -> float | None:
    if b is None or b == 0:
        return None
    return safe_round((a / b - 1.0) * 100.0, 2)


# ───────────────────────────── news ─────────────────────────────


def parse_news_items(raw: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not raw:
        return items
    for r in raw:
        if not isinstance(r, dict):
            continue
        c = r.get("content") if isinstance(r.get("content"), dict) else r
        title = (c.get("title") or "").strip()
        if not title:
            continue
        url = ""
        cu = c.get("canonicalUrl")
        if isinstance(cu, dict):
            url = cu.get("url") or ""
        if not url:
            ctu = c.get("clickThroughUrl")
            if isinstance(ctu, dict):
                url = ctu.get("url") or ""
        if not url:
            url = c.get("link") or ""
        pub = c.get("pubDate") or c.get("displayTime") or ""
        ts = None
        if pub:
            try:
                ts = dt.datetime.fromisoformat(str(pub).replace("Z", "+00:00")).timestamp()
            except Exception:
                ts = None
        if ts is None and c.get("providerPublishTime"):
            try:
                ts = float(c["providerPublishTime"])
            except Exception:
                ts = None
        prov = c.get("provider")
        publisher = ""
        if isinstance(prov, dict):
            publisher = prov.get("displayName") or ""
        elif isinstance(prov, str):
            publisher = prov
        publisher = publisher or c.get("publisher") or ""
        tickers: list[str] = []
        fin = c.get("finance")
        if isinstance(fin, dict):
            for st in fin.get("stockTickers") or []:
                if isinstance(st, dict) and st.get("symbol"):
                    tickers.append(str(st["symbol"]).upper())
        for st in c.get("relatedTickers") or r.get("relatedTickers") or []:
            if st:
                tickers.append(str(st).upper())
        summary = (c.get("summary") or c.get("description") or "")
        if summary == "None":
            summary = ""
        items.append({
            "title": title,
            "summary": str(summary)[:600],
            "url": url,
            "publisher": publisher,
            "published": str(pub)[:25] if pub else "",
            "ts": ts,
            "tickers": tickers,
        })
    return items


def fetch_yf_news(ticker: str, retries: int = 2) -> list[dict[str, Any]]:
    for attempt in range(1, retries + 1):
        try:
            raw = yf.Ticker(ticker).news or []
            return parse_news_items(raw)
        except Exception as exc:
            log(f"[warn] news {ticker} attempt {attempt} failed: {exc!r}")
            time.sleep(1.5 * attempt)
    return []


def fetch_google_news_rss(query: str, limit: int = 12) -> list[dict[str, Any]]:
    q = urllib.parse.quote(f"{query} when:4d")
    url = f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; HanSectorLog/1.0)"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read()
    except Exception as exc:
        log(f"[warn] rss failed ({query}): {exc!r}")
        return []
    items: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(body)
    except Exception as exc:
        log(f"[warn] rss parse failed: {exc!r}")
        return []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        src_el = it.find("source")
        publisher = (src_el.text or "").strip() if src_el is not None else ""
        pub = (it.findtext("pubDate") or "").strip()
        ts = None
        if pub:
            try:
                ts = dt.datetime.strptime(pub, "%a, %d %b %Y %H:%M:%S %Z").replace(tzinfo=UTC).timestamp()
            except Exception:
                try:
                    ts = dt.datetime.fromisoformat(pub).timestamp()
                except Exception:
                    ts = None
        # Google News titles end with " - Publisher"
        if publisher and title.endswith(" - " + publisher):
            title = title[: -(len(publisher) + 3)].strip()
        if not title:
            continue
        items.append({
            "title": title,
            "summary": "",
            "url": link,
            "publisher": publisher or "Google News",
            "published": dt.datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else "",
            "ts": ts,
            "tickers": [],
        })
        if len(items) >= limit:
            break
    return items


def _text_has(text_l: str, token: str) -> bool:
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(token.lower()) + r"(?![a-z0-9])", text_l))


# Publishers: wire services / major news rank above ETF-analysis sites, while
# stock-pick / listicle mills are pushed down (they rarely explain a session move).
PUBLISHER_A = ("reuters", "bloomberg", "cnbc", "wall street journal", "wsj", "marketwatch", "barron",
               "associated press", "ap news", "financial times", "yahoo finance", "mt newswires",
               "business insider", "investopedia", "thestreet", "benzinga", "axios", "cnn", "fortune",
               "forbes", "newsweek", "morningstar")
PUBLISHER_B = ("etf.com", "investing.com", "tipranks", "stocktwits", "barchart", "nasdaq",
               "kiplinger", "schaeffer")
PUBLISHER_C = ("motley fool", "24/7 wall st", "simply wall st", "insider monkey", "gurufocus", "tikr",
               "trefis", "investors business daily", "seeking alpha", "valuewalk", "zacks")
NOISE_RES = [re.compile(p, re.I) for p in [
    r"^(prediction|opinion)\b", r"\bto buy\b", r"\bbuy the dip\b", r"\bshould you buy\b", r"\ba buy\b",
    r"\bbuy ahead\b", r"\bbetter buy\b", r"\bcould\b", r"\bwill be worth\b", r"\bworth more than\b",
    r"\bworth this much\b", r"^\d+ (best|top|stocks|etfs|things)", r"\b\d+ (stocks|etfs|things|ways|reasons)\b",
    r"\bmy\b", r"\bshould i\b", r"\bworth buying\b",
    # stock-pick / filler columns that rarely explain a session move
    r"\banalyst picks?\b", r"\bsingle best idea\b", r"\btop (semiconductor |bank |tech |biotech )?stocks?\b",
    r"what you (should|need) to know", r"surpasses? (the )?(stock )?market", r"outpaces? (the )?(stock )?market",
    r"laps the (stock )?market", r"attracting investor attention", r"strong etf right now",
    r"should you invest in", r"facts worth knowing", r"is .* a (strong|good|great) (buy|etf)",
    r"\bbeyond why\b", r"\btrending\b", r"what\u2019s driving", r"what's driving",
    r"\bto watch\b", r"\b\d+ (banks|picks|names)\b",
]]

# Broad market-wrap headlines (S&P 500 / Nasdaq weekly recaps) say little about a
# single sector ETF, so they get half weight outside the S&P 500 row itself.
MARKET_WRAP_RE = re.compile(r"\b(s&p 500|nasdaq|dow jones|dow|wall street|stock market|stocks)\b", re.I)
MARKET_MOVE_RE = re.compile(r"\b(gains?|gained|rises?|rose|falls?|fell|slips?|closes?|ends?|week|rally|record|higher|lower)\b", re.I)


def is_market_wrap(title: str) -> bool:
    return bool(MARKET_WRAP_RE.search(title)) and bool(MARKET_MOVE_RE.search(title))


def publisher_tier(publisher: str) -> int:
    p = (publisher or "").lower()
    if any(a in p for a in PUBLISHER_A):
        return 3
    if any(c in p for c in PUBLISHER_C):
        return -2
    if any(b in p for b in PUBLISHER_B):
        return 1
    return 0


def relevance_score(item: dict[str, Any], sector: dict[str, Any]) -> int:
    """0 = irrelevant. Ticker/constituent mentions weigh more than theme words."""
    title_l = item["title"].lower()
    sum_l = (item.get("summary") or "").lower()
    score = 0
    tk = sector["ticker"]
    tickers = set(item.get("tickers") or [])
    if tk in tickers:
        score += 2
    if _text_has(title_l, tk):
        score += 4
    hit_title = False
    hit_summary = False
    for c in sector["constituents"]:
        names = COMPANY_NAMES.get(c, [])
        if any(_text_has(title_l, nm) for nm in names) or _text_has(title_l, c):
            hit_title = True
        if any(_text_has(sum_l, nm) for nm in names) or _text_has(sum_l, c):
            hit_summary = True
    if hit_title:
        score += 4
    elif hit_summary:
        score += 1
    elif any(c in tickers for c in sector["constituents"]):
        score += 1
    if any(_text_has(title_l, th) for th in sector["theme"]):
        score += 2
    elif any(_text_has(sum_l, th) for th in sector["theme"]):
        score += 1
    return score


def session_weight(ts: float | None, as_of: str) -> int:
    """How well a headline's publish time fits the as_of trading session."""
    if ts is None:
        return 0
    base = date_to_epoch_utc(as_of)
    pre_start = base - 12 * 3600           # previous day 12:00 UTC
    open_ts = base + 13.5 * 3600           # approx. US market open
    next_open = base + 24 * 3600 + 13.5 * 3600
    if pre_start <= ts < open_ts:
        return 2
    if open_ts <= ts < next_open:
        return 3
    if ts >= next_open:
        return -3
    return -6


def rank_news(items: list[dict[str, Any]], sector: dict[str, Any], as_of: str) -> list[dict[str, Any]]:
    """Score, filter and sort candidate headlines for the as_of session."""
    scored: list[tuple[int, float, dict[str, Any]]] = []
    for it in items:
        rel = relevance_score(it, sector)
        if rel < 2:
            continue
        title = it["title"]
        noise = sum(1 for r in NOISE_RES if r.search(title))
        rank = rel + publisher_tier(it.get("publisher", "")) + session_weight(it.get("ts"), as_of) - min(noise, 2) * 3
        if rank <= 0:
            continue
        scored.append((rank, it.get("ts") or 0.0, it))
    scored.sort(key=lambda x: (-x[0], -x[1]))
    return [it for _, _, it in scored]


def classify(items: list[dict[str, Any]], sector: dict[str, Any]) -> tuple[str, dict[str, int], list[dict[str, Any]]]:
    """Keyword-rule classification over the ranked headlines.

    Returns (category, scores, matched_items_for_winning_cat).
    """
    scores: dict[str, int] = {name: 0 for name, _ in CATEGORY_RES}
    title_hits: dict[str, int] = {name: 0 for name, _ in CATEGORY_RES}
    cat_hits: dict[str, list[dict[str, Any]]] = {name: [] for name, _ in CATEGORY_RES}
    for idx, it in enumerate(items[:4]):
        w = max(1, 4 - idx)  # higher-ranked headlines weigh more
        if sector["id"] != "spy" and is_market_wrap(it["title"]):
            w = max(1, w // 2)
        title_l = it["title"].lower()
        sum_l = (it.get("summary") or "").lower()
        for name, regs in CATEGORY_RES:
            th = sum(1 for r in regs if r.search(title_l))
            sh = sum(1 for r in regs if r.search(sum_l))
            if th or sh:
                s = (th * 3 + min(sh, 3)) * w
                if sector["id"] in ("xbi", "xlv") and name == "신약/임상":
                    s = int(round(s * 1.25))
                if sector["id"] == "xlf" and name == "금리/연준":
                    s = int(round(s * 1.1))
                if sector["id"] == "xle" and name == "정책/관세":
                    s = int(round(s * 1.1))
                scores[name] += s
                if th:
                    title_hits[name] += 1
                    cat_hits[name].append(it)
    # A category only wins when a headline TITLE actually carries its keywords.
    eligible = [(n, sc) for n, sc in scores.items() if title_hits[n] > 0 and sc >= 3]
    if eligible:
        name, _ = max(eligible, key=lambda kv: kv[1])
        matched = cat_hits[name][:2] or []
        return name, scores, matched
    # weak signal → honest "일반/확인필요"
    return OTHER_CATEGORY, scores, []


REASON_LEAD = {
    "실적/가이던스": "실적·가이던스 기대 반영",
    "금리/연준": "금리·연준 기대 변화에 반응",
    "정책/관세": "정책·관세 헤드라인 영향",
    "신약/임상": "임상·FDA 뉴스 반영",
    "수급/차익실현": "수급·차익실현 흐름",
    OTHER_CATEGORY: "뚜렷한 단일 원인은 확인 안 됨",
}


def short_title(t: str, n: int = 96) -> str:
    t = " ".join(t.split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def build_reason(category: str, sources: list[dict[str, Any]], chg: float | None) -> str:
    if not sources:
        return PRICE_ONLY_REASON
    lead = REASON_LEAD.get(category, REASON_LEAD[OTHER_CATEGORY])
    if chg is None or abs(chg) < 0.05:
        arrow = "보합"
    else:
        arrow = "상승" if chg > 0 else "하락"
    if category == OTHER_CATEGORY:
        return f"{lead} · 관련 헤드라인 — \"{short_title(sources[0]['title'])}\""
    return f"{arrow} — {lead}: \"{short_title(sources[0]['title'])}\""


# ───────────────────────────── optional Gemini upgrade ─────────────────────────────


def gemini_refine(sector: dict[str, Any], chg1d: float, items: list[dict[str, Any]]) -> dict[str, str] | None:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not items:
        return None
    headlines = "\n".join(f"- {it['title']} ({it['publisher']})" for it in items[:6])
    prompt = (
        "You are a careful sell-side sector note writer. For the US sector ETF below, decide which ONE "
        "driver category best explains the session move based ONLY on the headlines, and write ONE short "
        "Korean sentence (<= 60 Korean chars) stating the likely reason. Do NOT invent facts not in the "
        "headlines. If headlines do not clearly explain the move, choose '일반/확인필요'.\n"
        f"Category must be exactly one of: {', '.join(CATEGORY_NAMES)}, {OTHER_CATEGORY}.\n"
        f"Sector: {sector['name']} ({sector['ticker']}), 1D move: {chg1d:+.2f}%\n"
        f"Headlines:\n{headlines}\n"
        'Return strict JSON: {"category": "...", "reason": "..."}'
    )
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key="
        + urllib.parse.quote(api_key)
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json", "maxOutputTokens": 300},
    }
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        txt = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(txt)
        cat = str(parsed.get("category", "")).strip()
        reason = str(parsed.get("reason", "")).strip()
        if cat not in CATEGORY_NAMES + [OTHER_CATEGORY] or not reason:
            return None
        return {"category": cat, "reason": reason[:140]}
    except Exception as exc:
        log(f"[warn] gemini refine failed for {sector['ticker']}: {exc!r}")
        return None


# ───────────────────────────── main build ─────────────────────────────


def compute_sector_metrics(ticker: str, closes: dict[str, float], as_of: str) -> dict[str, Any] | None:
    dates = sorted(d for d in closes.keys() if d <= as_of)
    if as_of not in closes or len(dates) < 7:
        return None
    i = dates.index(as_of)
    last = closes[as_of]
    prev = closes[dates[i - 1]]
    chg1d = pct(last, prev)
    chg5d = pct(last, closes[dates[i - 5]]) if i >= 5 else None
    year = as_of[:4]
    base_date = None
    for d in dates:
        if d < f"{year}-01-01":
            base_date = d
    ytd = pct(last, closes[base_date]) if base_date else None
    spark_dates = dates[max(0, i - SPARK_LEN + 1): i + 1]
    return {
        "last": safe_round(last, 2),
        "as_of_ticker": as_of,
        "chg1d": chg1d,
        "chg5d": chg5d,
        "ytd": ytd,
        "spark": [safe_round(closes[d], 2) for d in spark_dates],
        "spark_start": spark_dates[0] if spark_dates else None,
        "spark_end": spark_dates[-1] if spark_dates else None,
    }


def load_json(path: Path) -> Any:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def price_only_entry(date: str, sector: dict[str, Any], chg: float | None, close: float | None,
                     significant: bool, logged_at: str, tag: str = "seed") -> dict[str, Any]:
    return {
        "date": date,
        "sector_id": sector["id"],
        "sector": sector["name"],
        "ticker": sector["ticker"],
        "chg1d": chg,
        "close": close,
        "significant": bool(significant),
        "category": PRICE_ONLY_CATEGORY,
        "reason": PRICE_ONLY_REASON,
        "sources": [],
        "ai_mode": "price-only",
        "origin": tag,
        "logged_at": logged_at,
    }


def pick_daily_entries(chg_map: dict[str, float | None], threshold: float = SIG_THRESHOLD) -> list[tuple[str, bool, str]]:
    """Return [(ticker, significant, tag)] for one trading day.

    All significant moves (|chg| >= threshold) + a top-mover/top-loser pair when the
    day is quiet (0 significant) or has only one significant move.
    """
    ranked = [(t, v) for t, v in chg_map.items() if v is not None]
    ranked.sort(key=lambda tv: tv[1], reverse=True)
    picked: dict[str, tuple[bool, str]] = {}
    for t, v in ranked:
        if abs(v) >= threshold:
            picked[t] = (True, "significant")
    if len(picked) == 0 and ranked:
        top, bot = ranked[0], ranked[-1]
        picked.setdefault(top[0], (False, "top-mover"))
        picked.setdefault(bot[0], (False, "top-loser"))
    elif len(picked) == 1 and len(ranked) >= 2:
        top, bot = ranked[0], ranked[-1]
        if top[0] not in picked:
            picked[top[0]] = (False, "top-mover")
        if bot[0] not in picked:
            picked[bot[0]] = (False, "top-loser")
    return [(t, sig, tag) for t, (sig, tag) in picked.items()]


def main() -> int:
    t_start = now_utc()
    logged_at = iso_z(t_start)
    log(f"[start] {logged_at} (KST {t_start.astimezone(KST).strftime('%Y-%m-%d %H:%M')})")

    tickers = [s["ticker"] for s in SECTORS]
    closes_by_ticker: dict[str, dict[str, float]] = {}
    for tk in tickers:
        closes_by_ticker[tk] = fetch_closes(tk)
        log(f"[price] {tk}: {len(closes_by_ticker[tk])} bars, last {max(closes_by_ticker[tk])}")

    # as_of = latest date present for a majority of ETFs
    date_counts: dict[str, int] = {}
    for tk in tickers:
        d = max(closes_by_ticker[tk])
        date_counts[d] = date_counts.get(d, 0) + 1
    as_of = sorted(d for d, c in date_counts.items() if c >= max(2, len(tickers) // 2 + 1))[-1]
    log(f"[as_of] {as_of}")

    # common trading calendar
    common_dates: list[str] | None = None
    for tk in tickers:
        ds = set(d for d in closes_by_ticker[tk] if d <= as_of)
        common_dates = ds if common_dates is None else (common_dates & ds)
    cal = sorted(common_dates or [])
    if not cal or cal[-1] != as_of:
        log("[fatal] trading calendar does not include as_of")
        return 1
    log(f"[calendar] {len(cal)} common days, {cal[0]} .. {cal[-1]}")

    metrics: dict[str, dict[str, Any] | None] = {}
    for s in SECTORS:
        m = compute_sector_metrics(s["ticker"], closes_by_ticker[s["ticker"]], as_of)
        metrics[s["ticker"]] = m
        log(f"[metric] {s['ticker']}: 1d={m and m['chg1d']} 5d={m and m['chg5d']} ytd={m and m['ytd']}")

    # ── news for the latest session ──
    window_start = date_to_epoch_utc(as_of) - 12 * 3600 - 24 * 3600  # as_of-1d 12:00 UTC
    window_end = t_start.timestamp() + 3600

    news_by_sector: dict[str, list[dict[str, Any]]] = {}
    for s in SECTORS:
        seen: set[str] = set()
        pool: list[dict[str, Any]] = []
        sources_tickers = [s["ticker"]] + s["constituents"][:4]
        for tk in sources_tickers:
            for it in fetch_yf_news(tk):
                key = (it["url"] or it["title"]).lower()
                if key in seen:
                    continue
                seen.add(key)
                pool.append(it)
            time.sleep(0.15)
        in_window = [it for it in pool
                     if it.get("ts") is None or (window_start <= it["ts"] <= window_end)]
        items = rank_news(in_window, s, as_of)
        if len(items) < 2:
            # Google News RSS fallback (stdlib)
            rss_items = []
            for it in fetch_google_news_rss(THEME_QUERY[s["id"]]):
                key = (it["url"] or it["title"]).lower()
                if key in seen:
                    continue
                seen.add(key)
                ts = it.get("ts")
                if ts is not None and not (window_start <= ts <= window_end):
                    continue
                rss_items.append(it)
            items = rank_news(in_window + rss_items, s, as_of)
            log(f"[news] {s['ticker']}: yfinance pool {len(pool)} → ranked {len(items)} (with RSS fallback)")
        else:
            log(f"[news] {s['ticker']}: yfinance pool {len(pool)} → ranked {len(items)}")
        for it in items[:3]:
            log(f"    · [{it.get('publisher','')}] {it['title'][:88]}")
        news_by_sector[s["ticker"]] = items

    # ── classify reasons for each sector (latest session) ──
    reasons: dict[str, dict[str, Any]] = {}
    for s in SECTORS:
        tk = s["ticker"]
        m = metrics[tk]
        items = news_by_sector[tk]
        chg = m["chg1d"] if m else None
        category, scores, matched = classify(items, s)
        srcs = []
        for it in matched:
            if it.get("url"):
                srcs.append({"title": short_title(it["title"], 160), "url": it["url"],
                             "publisher": it.get("publisher") or "", "published": it.get("published") or ""})
        if not srcs:
            for it in items[:2]:
                if it.get("url"):
                    srcs.append({"title": short_title(it["title"], 160), "url": it["url"],
                                 "publisher": it.get("publisher") or "", "published": it.get("published") or ""})
        srcs = srcs[:2]
        reason = build_reason(category, srcs, chg)
        ai_mode = "rule-based"
        if items:
            refined = gemini_refine(s, chg or 0.0, items)
            if refined:
                category = refined["category"]
                reason = refined["reason"]
                ai_mode = "gemini-2.5-flash"
        reasons[tk] = {"category": category, "reason": reason, "sources": srcs,
                       "ai_mode": ai_mode, "news_count": len(items)}
        log(f"[reason] {tk} {chg:+.2f}% → [{category}] {reason[:80]}")

    # ── sectors.json ──
    prev_sectors = load_json(SECTORS_PATH) or {}
    sectors_out = []
    for s in SECTORS:
        tk = s["ticker"]
        m = metrics[tk] or {}
        r = reasons[tk]
        sectors_out.append({
            "id": s["id"], "name": s["name"], "sub": s["sub"], "ticker": tk,
            "last": m.get("last"), "chg1d": m.get("chg1d"), "chg5d": m.get("chg5d"), "ytd": m.get("ytd"),
            "spark": m.get("spark") or [], "spark_start": m.get("spark_start"), "spark_end": m.get("spark_end"),
            "significant": bool(m.get("chg1d") is not None and abs(m["chg1d"]) >= SIG_THRESHOLD),
            "category": r["category"], "reason": r["reason"], "sources": r["sources"],
            "ai_mode": r["ai_mode"], "news_count": r["news_count"],
            "constituents": s["constituents"],
        })
    ranked = sorted([x for x in sectors_out if x["chg1d"] is not None], key=lambda x: x["chg1d"], reverse=True)
    top, bottom = (ranked[0], ranked[-1]) if ranked else (None, None)
    as_of_dt = dt.date.fromisoformat(as_of)
    weekday_kr = ["월", "화", "수", "목", "금", "토", "일"][as_of_dt.weekday()]
    sectors_doc = {
        "schema": "han-sector-log/sectors@1",
        "as_of": as_of,
        "as_of_kr": f"{as_of} ({weekday_kr})",
        "generated_at": logged_at,
        "generated_at_kr": t_start.astimezone(KST).strftime("%Y-%m-%d %H:%M KST"),
        "source": "Yahoo Finance (yfinance) 종가 · 뉴스 헤드라인 규칙 기반 분류",
        "threshold_pct": SIG_THRESHOLD,
        "top": {"ticker": top["ticker"], "name": top["name"], "chg1d": top["chg1d"]} if top else None,
        "bottom": {"ticker": bottom["ticker"], "name": bottom["name"], "chg1d": bottom["chg1d"]} if bottom else None,
        "sectors": sectors_out,
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(SECTORS_PATH, "w", encoding="utf-8") as fh:
        json.dump(sectors_doc, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    log(f"[write] {SECTORS_PATH.relative_to(ROOT)} ({SECTORS_PATH.stat().st_size} bytes)")

    # ── history.json ──
    hist = load_json(HISTORY_PATH)
    if not isinstance(hist, dict) or not isinstance(hist.get("entries"), list):
        hist = None
    entries: list[dict[str, Any]] = list(hist["entries"]) if hist else []
    have = {(e["date"], e["ticker"]) for e in entries}
    added = 0

    # helper for chg on a calendar date (index i>=1)
    def chg_on(idx: int) -> dict[str, float | None]:
        d, pd_ = cal[idx], cal[idx - 1]
        out: dict[str, float | None] = {}
        for s in SECTORS:
            c = closes_by_ticker[s["ticker"]]
            out[s["ticker"]] = pct(c[d], c[pd_]) if (d in c and pd_ in c) else None
        return out

    # 1) initial seed: last (SEED_DAYS-1) trading days before as_of, price-only, honest label
    if hist is None:
        seed_idx = list(range(max(1, len(cal) - SEED_DAYS), len(cal) - 1))  # excludes as_of (last)
        for idx in seed_idx:
            d = cal[idx]
            chg_map = chg_on(idx)
            for tk, sig, tag in pick_daily_entries(chg_map):
                s = SECTOR_BY_TICKER[tk]
                if (d, tk) in have:
                    continue
                entries.append(price_only_entry(d, s, chg_map[tk], closes_by_ticker[tk].get(d),
                                                sig, logged_at, tag="seed"))
                have.add((d, tk))
                added += 1
        log(f"[seed] {len(seed_idx)} trading days seeded (price-only)")

    # 2) backfill any trading days missing between last logged date and as_of (price-only)
    last_logged = max((e["date"] for e in entries), default=None)
    if last_logged:
        for idx in range(1, len(cal) - 1):
            d = cal[idx]
            if last_logged < d < as_of:
                chg_map = chg_on(idx)
                for tk, sig, tag in pick_daily_entries(chg_map):
                    if (d, tk) in have:
                        continue
                    s = SECTOR_BY_TICKER[tk]
                    entries.append(price_only_entry(d, s, chg_map[tk], closes_by_ticker[tk].get(d),
                                                    sig, logged_at, tag="backfill"))
                    have.add((d, tk))
                    added += 1

    # 3) latest session (as_of) with news-derived reasons
    chg_map_now = {s["ticker"]: (metrics[s["ticker"]] or {}).get("chg1d") for s in SECTORS}
    for tk, sig, tag in pick_daily_entries(chg_map_now):
        if (as_of, tk) in have:
            continue  # never overwrite existing logged entries
        s = SECTOR_BY_TICKER[tk]
        r = reasons[tk]
        entries.append({
            "date": as_of,
            "sector_id": s["id"],
            "sector": s["name"],
            "ticker": tk,
            "chg1d": chg_map_now[tk],
            "close": (metrics[tk] or {}).get("last"),
            "significant": bool(sig),
            "category": r["category"] if r["sources"] else PRICE_ONLY_CATEGORY,
            "reason": r["reason"],
            "sources": r["sources"],
            "ai_mode": r["ai_mode"] if r["sources"] else "price-only",
            "origin": "live",
            "logged_at": logged_at,
        })
        have.add((as_of, tk))
        added += 1
    log(f"[history] +{added} new entries")

    order = {s["ticker"]: i for i, s in enumerate(SECTORS)}
    entries.sort(key=lambda e: (e["date"], order.get(e.get("ticker"), 99)))
    dates_all = sorted({e["date"] for e in entries})
    with_sources = sum(1 for e in entries if e.get("sources"))
    history_doc = {
        "schema": "han-sector-log/history@1",
        "updated_at": logged_at,
        "as_of": as_of,
        "threshold_pct": SIG_THRESHOLD,
        "stats": {
            "entries": len(entries),
            "days": len(dates_all),
            "first_date": dates_all[0] if dates_all else None,
            "last_date": dates_all[-1] if dates_all else None,
            "with_sources": with_sources,
            "price_only": len(entries) - with_sources,
        },
        "entries": entries,
    }
    with open(HISTORY_PATH, "w", encoding="utf-8") as fh:
        json.dump(history_doc, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    log(f"[write] {HISTORY_PATH.relative_to(ROOT)} ({HISTORY_PATH.stat().st_size} bytes) · entries={len(entries)} days={len(dates_all)}")
    log("[done]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
