"""Fetch recent HR / leadership articles from trusted management media feeds."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Iterable
from urllib.parse import quote
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger(__name__)

TZ_TAIWAN = ZoneInfo("Asia/Taipei")
DEFAULT_LOOKBACK_HOURS = 48
EXTENDED_LOOKBACK_HOURS = 168  # 7 days — fallback when default window yields nothing


def _google_news_zh_tw(terms: tuple[str, ...], when: str = "2d") -> str:
    """Build a Google News zh-TW RSS search URL from plain keywords."""
    query = "+OR+".join(quote(term) for term in terms) + f"+when:{when}"
    return (
        f"https://news.google.com/rss/search?q={query}"
        "&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
    )


# HR 專業 + 通用管理／領導能力關鍵字（兩者並重）。
TW_SEARCH_TERMS: tuple[str, ...] = (
    "人力資源", "人才發展", "人才招募", "雇主品牌", "員工體驗", "員工留任",
    "主管領導", "團隊管理", "績效管理", "職場文化", "教練式領導", "向上管理",
    "接班計畫", "組織變革", "人才培訓", "心理安全",
)

# Second zh query — distinct emphasis (leadership / workplace psychology) to
# widen the pool and reduce the same Taiwan headlines recurring.
ZH2_SEARCH_TERMS: tuple[str, ...] = (
    "領導力", "職場心理", "當責", "變革管理", "學習發展", "人才發展", "團隊管理",
)

HR_FEEDS: dict[str, str] = {
    "Josh Bersin": "https://joshbersin.com/feed/",
    "McKinsey Insights": "https://www.mckinsey.com/insights/rss",
    "HR Dive": "https://www.hrdive.com/feeds/news/",
    "MIT Sloan MR": "https://sloanreview.mit.edu/feed/",
}

HR_TOPIC_FEEDS: dict[str, str] = {
    "Google News HBR": (
        "https://news.google.com/rss/search?"
        "q=site:hbr.org+leadership+OR+workplace+OR+skills+OR+AI+OR+organization+when:7d"
        "&hl=en-US&gl=US&ceid=US:en"
    ),
    "Google News 經理人": (
        "https://news.google.com/rss/search?"
        "q=site:managertoday.com.tw+when:7d"
        "&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
    ),
    "Google News HR": (
        "https://news.google.com/rss/search?"
        "q=workforce+planning+OR+skills+gap+OR+manager+coaching+OR+leadership+development"
        "+OR+org+design+OR+decision+making+OR+delegation+OR+feedback+culture"
        "+OR+succession+OR+AI+at+work+OR+employer+brand+OR+employee+engagement"
        "+OR+psychological+safety+when:2d"
        "&hl=en-US&gl=US&ceid=US:en"
    ),
    "Google News 台灣": _google_news_zh_tw(TW_SEARCH_TERMS),
    "Google News 職場領導": _google_news_zh_tw(ZH2_SEARCH_TERMS, when="3d"),
    "Google News Gallup": (
        "https://news.google.com/rss/search?"
        "q=site:gallup.com+workplace+OR+manager+OR+engagement+OR+employee+when:14d"
        "&hl=en-US&gl=US&ceid=US:en"
    ),
}

# Blog-style feeds publish less frequently — allow a longer window per source.
FEED_LOOKBACK_HOURS: dict[str, int] = {
    "Josh Bersin": 168,
    "McKinsey Insights": 168,
    "HR Dive": 96,
    "MIT Sloan MR": 168,
    "Google News HBR": 168,
    "Google News 經理人": 168,
    "Google News 職場領導": 168,
    "Google News Gallup": 336,
}

NEWS_AGGREGATOR_SOURCES = frozenset(
    {
        "Google News HR",
        "Google News 台灣",
        "Google News HBR",
        "Google News 經理人",
        "Google News 職場領導",
        "Google News Gallup",
    }
)

_RETRYABLE_HTTP = frozenset({429, 502, 503, 504})

# All feeds — admin, compliance, or clearly off-topic for CHRO briefings.
GLOBAL_TITLE_EXCLUDE: tuple[str, ...] = (
    "懶人包",
    "勞基法",
    "勞健保",
    "薪資申報",
    "考勤",
    "加班費",
    "特休計算",
    "函釋",
    "最高罰",
    "罰款",
    "新制一次看",
    "新制將上路",
    "法規正式上路",
    "世界盃",
    "FIFA",
    "駕照大改革",
    "醫療補助升級",
    "FMLA",
    "EEOC",
    "GINA",
)

# News aggregators — repetitive policy / lawsuit headlines.
AGGREGATOR_TITLE_EXCLUDE: tuple[str, ...] = (
    "職場霸凌",
    "職安法",
    "職災",
    "勞檢",
    "申訴",
    "起訴",
    "罰鍰",
    "違反勞基法",
    "討論牆",
    "涉職場霸凌",
    # 政治新聞雜訊（寬鬆關鍵字偶爾會抓到政黨/選舉報導）
    "下台",
    "國民黨",
    "民進黨",
    "立法院",
    "立委",
    "總統",
    "彈劾",
    "選舉",
)

_TITLE_EXCLUDE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"罰\d+萬"),
    re.compile(r"新制[｜|]"),
)


@dataclass(frozen=True)
class HRArticle:
    title: str
    url: str
    published: datetime
    source: str
    summary: str = ""


def _parse_published(value: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=TZ_TAIWAN)
        return parsed.astimezone(TZ_TAIWAN)
    except (TypeError, ValueError):
        return None


def _strip_html(text: str) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", cleaned).strip()


def _fetch_rss(url: str, source: str) -> list[HRArticle]:
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            response = requests.get(
                url,
                timeout=20,
                headers={"User-Agent": "teams-hr-newsletter/1.0"},
            )
            response.raise_for_status()
            return _parse_rss_content(response.content, source)
        except requests.HTTPError as exc:
            last_error = exc
            status = exc.response.status_code if exc.response is not None else None
            if status in _RETRYABLE_HTTP and attempt < 2:
                time.sleep(2**attempt)
                continue
            raise
        except Exception as exc:
            last_error = exc
            raise
    if last_error:
        raise last_error
    return []


def _parse_rss_content(content: bytes, source: str) -> list[HRArticle]:
    root = ElementTree.fromstring(content)
    channel = root.find("channel")
    if channel is None:
        return []

    items: list[HRArticle] = []
    for item in channel.findall("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        published = _parse_published(item.findtext("pubDate") or "")
        summary = _strip_html(item.findtext("description") or "")
        if not title or not link or published is None:
            continue
        items.append(
            HRArticle(
                title=title,
                url=link,
                published=published,
                source=source,
                summary=summary[:280],
            )
        )
    return items


def _within_lookback(item: HRArticle, cutoff: datetime) -> bool:
    return item.published >= cutoff


def _title_exclusion_reason(title: str, source: str) -> str | None:
    text = title.strip()
    if not text:
        return "empty"

    lowered = text.lower()
    for keyword in GLOBAL_TITLE_EXCLUDE:
        if keyword.lower() in lowered or keyword in text:
            return keyword

    for pattern in _TITLE_EXCLUDE_PATTERNS:
        if pattern.search(text):
            return pattern.pattern

    if source in NEWS_AGGREGATOR_SOURCES:
        for keyword in AGGREGATOR_TITLE_EXCLUDE:
            if keyword in text:
                return keyword

    return None


def _filter_by_title(articles: Iterable[HRArticle], source: str) -> list[HRArticle]:
    kept: list[HRArticle] = []
    for article in articles:
        reason = _title_exclusion_reason(article.title, source)
        if reason:
            logger.info(
                "Excluded [%s] %s (keyword: %s)",
                source,
                article.title[:80],
                reason,
            )
            continue
        kept.append(article)
    return kept


def _dedupe_articles(articles: Iterable[HRArticle]) -> list[HRArticle]:
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    unique: list[HRArticle] = []

    for article in articles:
        url_key = article.url.split("?")[0].rstrip("/").lower()
        title_key = re.sub(r"\s+", " ", article.title.lower()).strip()
        if url_key in seen_urls or title_key in seen_titles:
            continue
        seen_urls.add(url_key)
        seen_titles.add(title_key)
        unique.append(article)

    unique.sort(key=lambda row: row.published, reverse=True)
    return unique


def _diversify_by_source(
    articles: list[HRArticle], limit: int, per_source: int = 2
) -> list[HRArticle]:
    """Spread the selection across feeds so one high-volume source can't dominate.

    `articles` is assumed sorted by recency (newest first). Take up to
    `per_source` from each source in recency order, then fill any remaining
    slots by recency regardless of source.
    """
    picked: list[HRArticle] = []
    counts: dict[str, int] = {}
    for article in articles:
        if len(picked) >= limit:
            break
        if counts.get(article.source, 0) < per_source:
            picked.append(article)
            counts[article.source] = counts.get(article.source, 0) + 1

    if len(picked) < limit:
        chosen = {id(a) for a in picked}
        for article in articles:
            if len(picked) >= limit:
                break
            if id(article) not in chosen:
                picked.append(article)
    return picked[:limit]


def _collect_articles(
    lookback_hours: int,
    per_feed_lookback: dict[str, int] | None = None,
) -> list[HRArticle]:
    """Fetch and filter articles using per-source lookback windows."""
    per_feed_lookback = per_feed_lookback or {}
    now = datetime.now(TZ_TAIWAN)
    collected: list[HRArticle] = []

    for source, feed_url in {**HR_FEEDS, **HR_TOPIC_FEEDS}.items():
        source_hours = per_feed_lookback.get(source, lookback_hours)
        cutoff = now - timedelta(hours=source_hours)
        try:
            fetched = _fetch_rss(feed_url, source)
            recent = [item for item in fetched if _within_lookback(item, cutoff)]
            recent = _filter_by_title(recent, source)
            collected.extend(recent)
            logger.info(
                "Kept %s items from %s after title filter (lookback %sh)",
                len(recent),
                source,
                source_hours,
            )
        except Exception:
            logger.warning("Failed to fetch feed: %s", source, exc_info=True)

    return collected


def fetch_hr_articles(
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    limit: int = 8,
) -> list[HRArticle]:
    """Return recent HR-relevant articles from configured feeds."""
    per_feed_lookback = {
        source: FEED_LOOKBACK_HOURS.get(source, lookback_hours)
        for source in {**HR_FEEDS, **HR_TOPIC_FEEDS}
    }
    collected = _collect_articles(lookback_hours, per_feed_lookback)

    if not collected:
        logger.warning(
            "No articles in default lookback; retrying with %sh window",
            EXTENDED_LOOKBACK_HOURS,
        )
        extended = {
            source: max(hours, EXTENDED_LOOKBACK_HOURS)
            for source, hours in per_feed_lookback.items()
        }
        collected = _collect_articles(EXTENDED_LOOKBACK_HOURS, extended)

    articles = _diversify_by_source(_dedupe_articles(collected), limit)
    logger.info(
        "Selected %s HR articles for newsletter (sources: %s)",
        len(articles),
        ", ".join(sorted({a.source for a in articles})),
    )
    return articles


def format_sources_for_prompt(articles: list[HRArticle]) -> str:
    """Serialize article list for the LLM prompt."""
    if not articles:
        return "（今日暫無可抓取之新文章，請依 HR 戰略趨勢常識撰寫，並在連結區註明來源待補）"

    lines: list[str] = []
    for index, article in enumerate(articles, start=1):
        lines.append(
            f"{index}. [{article.source}] {article.title}\n"
            f"   URL: {article.url}\n"
            f"   摘要: {article.summary or '（無摘要）'}"
        )
    return "\n".join(lines)
