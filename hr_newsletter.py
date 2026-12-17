"""Generate the daily CHRO strategic HR newsletter."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from datetime import date, timedelta

import requests

from hr_sources import HRArticle, fetch_hr_articles, format_sources_for_prompt

logger = logging.getLogger(__name__)

# Must match adaptive-card button count in hr_main.py
REFERENCE_ARTICLE_LIMIT = 3

# Daily knowledge angles — HR professional + general management/leadership
# capability. Rotate so the same focus is not reused within THEME_LOOKBACK_DAYS.
DAILY_THEMES: tuple[str, ...] = (
    # HR 專業
    "人才密度與關鍵職能缺口",
    "招募漏斗與雇主品牌體驗",
    "績效管理與即時回饋",
    "薪酬哲學與內部公平（觀念，非算薪）",
    "高潛人才辨識與接班",
    "學習發展與技能再造",
    "員工體驗與留任",
    "多元共融與公平（文化面，非法規）",
    # 管理／領導能力
    "教練式領導與一對一對話",
    "向上溝通、跨部門協作與影響力",
    "決策品質、授權與課責",
    "團隊心理安全與高效能團隊",
    "AI 時代的工作設計、人效與個人生產力",
    "遠距與混合團隊的協作節奏",
    "變革管理與組織轉型",
    "難對話與衝突處理",
    "主管的時間與精力管理",
    "創新文化與實驗精神",
)

THEME_LOOKBACK_DAYS = 14
MAX_THEME_USES_IN_WINDOW = 1

# A rotating "lens" layered on top of the theme so the same topic reads
# differently on different days (picked independently of the theme).
LENSES: tuple[str, ...] = (
    "一個數據或研究發現（用一則具體數字或研究開場，再帶出它的意義）",
    "一個反直覺觀點（挑戰一個常見但其實有問題的做法）",
    "一個可馬上套用的工具或框架（給一個具體方法、模板或步驟）",
    "一個常見錯誤的拆解（點出主管／HR 常犯的一個地雷與修正方式）",
    "一個真實案例的深掘（把一個做法講深，講清楚它為什麼有效）",
    "一份自我檢核清單（給 3-5 個可自評的問題或徵兆）",
    "一個經典概念的新解（用新角度或情境重講一個耳熟能詳的管理概念）",
    "一個好問題（以一個發人深省的提問收束，讓讀者帶走思考）",
)

# Friday breaks the daily rhythm; the kind rotates by ISO week number.
FRIDAY_FORMATS: tuple[str, ...] = ("框架日", "自我檢核", "選書")

_THEME_KEYWORDS: dict[str, tuple[str, ...]] = {
    "人才密度與關鍵職能缺口": (
        "skill", "workforce", "talent density", "capability", "職能", "人才缺口", "關鍵人才", "技能",
    ),
    "招募漏斗與雇主品牌體驗": (
        "recruiting", "hiring", "employer brand", "candidate experience", "招募", "徵才", "雇主品牌", "面試",
    ),
    "績效管理與即時回饋": (
        "performance management", "feedback", "okrs", "goal setting", "績效", "回饋", "目標",
    ),
    "薪酬哲學與內部公平（觀念，非算薪）": (
        "compensation", "pay equity", "total rewards", "薪酬", "薪資", "內部公平", "加薪",
    ),
    "高潛人才辨識與接班": (
        "succession", "high potential", "hi-po", "talent review", "接班", "高潛", "人才盤點",
    ),
    "教練式領導與一對一對話": (
        "coaching", "one-on-one", "1:1", "manager", "教練", "一對一", "帶人", "主管",
    ),
    "向上溝通、跨部門協作與影響力": (
        "communication", "influence", "stakeholder", "collaboration", "cross-functional",
        "溝通", "協作", "跨部門", "影響力", "向上管理",
    ),
    "決策品質、授權與課責": (
        "decision", "delegation", "accountability", "empower", "決策", "授權", "課責", "當責",
    ),
    "團隊心理安全與高效能團隊": (
        "psychological safety", "team", "engagement", "trust", "心理安全", "團隊", "信任", "敬業",
    ),
    "AI 時代的工作設計、人效與個人生產力": (
        "generative ai", "automation", "ai job", "productivity", "人效", "工作設計", "自動化", "生產力",
    ),
    "學習發展與技能再造": (
        "learning and development", "l&d", "reskilling", "upskilling", "training",
        "學習", "培訓", "技能再造", "人才發展",
    ),
    "員工體驗與留任": (
        "employee experience", "retention", "onboarding", "turnover", "attrition",
        "員工體驗", "留任", "離職", "到職",
    ),
    "多元共融與公平（文化面，非法規）": (
        "diversity", "inclusion", "belonging", "equity", "多元", "共融", "包容", "歸屬感",
    ),
    "遠距與混合團隊的協作節奏": (
        "remote", "hybrid", "distributed team", "return to office",
        "遠距", "混合", "遠端", "回辦公室",
    ),
    "變革管理與組織轉型": (
        "change management", "transformation", "reorg", "restructuring",
        "變革", "轉型", "改組", "組織重整",
    ),
    "難對話與衝突處理": (
        "difficult conversation", "conflict", "confrontation", "negotiation",
        "難對話", "衝突", "談判", "化解",
    ),
    "主管的時間與精力管理": (
        "time management", "energy", "focus", "burnout", "prioritization",
        "時間管理", "精力", "專注", "過勞", "優先",
    ),
    "創新文化與實驗精神": (
        "innovation", "experiment", "creativity", "試錯",
        "創新", "實驗", "創意", "實驗精神",
    ),
}

CASE_LINK_LIMIT = 2  # 國內 + 國外

_CASE_LINKS_BLOCK = re.compile(
    r"^CASE_LINKS:\s*\n(.*?)(?:\n---|\Z)",
    re.MULTILINE | re.DOTALL,
)
_CASE_LINK_LINE = re.compile(
    r"^(國內|國外)[｜|](.+?)[｜|](https?://\S+)\s*$",
    re.MULTILINE,
)
_REFERENCE_SECTION = re.compile(
    r"(?:\n---\s*)?\n📌\s*今日(?:延伸閱讀|參考來源)[^\n]*\n.*",
    re.DOTALL,
)

DOMESTIC_SOURCES = frozenset(
    {"Google News 台灣", "Google News 經理人", "Google News 職場領導"}
)
INTL_SOURCES = frozenset(
    {
        "Josh Bersin",
        "McKinsey Insights",
        "HR Dive",
        "MIT Sloan MR",
        "Google News HR",
        "Google News HBR",
        "Google News Gallup",
    }
)


@dataclass(frozen=True)
class CaseLink:
    region: str
    title: str
    url: str


NEWSLETTER_SYSTEM_PROMPT = """你是一位資深的 HR 與管理發展顧問，擁有國際視野。
你每天為「想持續精進人力資源與管理能力」的專業工作者，編寫一封簡短好讀的【HR ✕ 管理新知】。

寫作要求：
- 定位是「每日新知／學習」，不是決策指令，也不是寫給某家公司執行長的報告
- 嚴格依照指定結構輸出
- 正文（不含主旨、連結區與 CASE_LINKS）控制在 380-460 字
- 語氣中性、專業、好吸收；像一位樂於分享的前輩，而非下指令的長官
- 緊扣「今日主題」與當日素材；勿每天套用同一組話術
- 內容可同時涵蓋人資專業與通用管理／領導能力兩大面向
- 絕對不要提及考勤、勞健保、薪資申報、罰則等行政或合規瑣事
- 「心理安全」若出現，僅指可發聲、互信的團隊氛圍，勿寫成勞檢或工安
- 使用繁體中文
"""


def _format_source_ref_lines(
    articles: list[HRArticle],
    limit: int = REFERENCE_ARTICLE_LIMIT,
) -> str:
    if not articles:
        return (
            "- （請依今日趨勢列出 HBR / McKinsey / Josh Bersin 等文章標題，"
            "勿輸出網址或來源 feed 名稱）"
        )
    return "\n".join(f"- {article.title}" for article in articles[:limit])


def _strip_raw_urls(text: str) -> str:
    """Remove raw http(s) URLs if the model still emits them."""
    cleaned = re.sub(r"https?://\S+", "", text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.rstrip()


def _resolve_case_url(title: str, url: str, articles: list[HRArticle]) -> str:
    url = url.strip()
    if url.startswith("http"):
        return url
    title_key = title.strip().lower()
    for article in articles:
        if title_key in article.title.lower() or article.title.lower() in title_key:
            return article.url
    return url


def _parse_case_links(raw: str, articles: list[HRArticle]) -> list[CaseLink]:
    block = _CASE_LINKS_BLOCK.search(raw)
    if not block:
        return []

    cases: list[CaseLink] = []
    seen_urls: set[str] = set()
    for match in _CASE_LINK_LINE.finditer(block.group(1)):
        region, title, url = match.group(1), match.group(2).strip(), match.group(3).strip()
        resolved = _resolve_case_url(title, url, articles)
        if not resolved.startswith("http"):
            logger.warning("Skipping case link without URL: %s / %s", region, title)
            continue
        url_key = resolved.split("?")[0].rstrip("/").lower()
        if url_key in seen_urls:
            continue
        seen_urls.add(url_key)
        cases.append(CaseLink(region=region, title=title, url=resolved))
        if len(cases) >= CASE_LINK_LIMIT:
            break
    return cases


def _remove_case_links_block(text: str) -> str:
    cleaned = _CASE_LINKS_BLOCK.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _strip_reference_section(text: str) -> str:
    return _REFERENCE_SECTION.sub("", text).rstrip()


def _build_reference_section(articles: list[HRArticle]) -> str:
    if not articles:
        return ""
    lines = _format_source_ref_lines(articles)
    return f"\n\n---\n📌 今日延伸閱讀：\n{lines}"


def _ensure_reference_section(body: str, articles: list[HRArticle]) -> str:
    body = _strip_reference_section(body)
    return body + _build_reference_section(articles)


def _pick_article(
    articles: list[HRArticle],
    sources: frozenset[str],
    exclude_urls: set[str],
) -> HRArticle | None:
    for article in articles:
        if article.source in sources and article.url not in exclude_urls:
            return article
    return None


def _pick_domestic_article(
    articles: list[HRArticle],
    exclude_urls: set[str],
) -> HRArticle | None:
    article = _pick_article(articles, DOMESTIC_SOURCES, exclude_urls)
    if article:
        return article
    for article in articles:
        if article.url in exclude_urls:
            continue
        if re.search(r"[\u4e00-\u9fff]", article.title):
            return article
    return None


def _pick_intl_article(
    articles: list[HRArticle],
    exclude_urls: set[str],
) -> HRArticle | None:
    return _pick_article(articles, INTL_SOURCES, exclude_urls)


def _fallback_case_links(
    articles: list[HRArticle],
    existing: list[CaseLink],
) -> list[CaseLink]:
    if len(existing) >= CASE_LINK_LIMIT or not articles:
        return existing

    result = list(existing)
    used_urls = {case.url for case in result}
    regions = {case.region for case in result}

    if "國內" not in regions:
        domestic = _pick_domestic_article(articles, used_urls)
        if domestic:
            result.append(
                CaseLink(region="國內", title=domestic.title, url=domestic.url)
            )
            used_urls.add(domestic.url)

    if len(result) < CASE_LINK_LIMIT and "國外" not in regions:
        intl = _pick_intl_article(articles, used_urls)
        if intl:
            result.append(CaseLink(region="國外", title=intl.title, url=intl.url))

    return result[:CASE_LINK_LIMIT]


def finalize_newsletter(raw: str, articles: list[HRArticle]) -> tuple[str, list[CaseLink]]:
    """Strip machine-readable link blocks and ensure reference links are present."""
    case_links = _parse_case_links(raw, articles)
    body = _remove_case_links_block(raw)
    body = _strip_raw_urls(body)
    case_links = _fallback_case_links(articles, case_links)
    body = _ensure_reference_section(body, articles)
    return body, case_links


def _calendar_theme(day: date) -> str:
    return DAILY_THEMES[day.toordinal() % len(DAILY_THEMES)]


def _lens_for_date(day: date) -> str:
    """Rotate the presentation lens independently of the theme."""
    return LENSES[day.toordinal() % len(LENSES)]


def _friday_kind_for_date(day: date) -> str:
    """Pick which special format a Friday uses (rotates by ISO week)."""
    return FRIDAY_FORMATS[day.isocalendar()[1] % len(FRIDAY_FORMATS)]


def _recent_calendar_themes(today: date) -> set[str]:
    used: set[str] = set()
    for offset in range(1, THEME_LOOKBACK_DAYS):
        used.add(_calendar_theme(today - timedelta(days=offset)))
    return used


def _score_theme(theme: str, articles: list[HRArticle]) -> int:
    keywords = _THEME_KEYWORDS.get(theme, ())
    if not keywords or not articles:
        return 0
    score = 0
    for article in articles:
        haystack = f"{article.title} {article.summary}".lower()
        for keyword in keywords:
            if keyword.lower() in haystack:
                score += 1
                break
    return score


def focus_theme_for_date(
    today: date,
    articles: list[HRArticle] | None = None,
) -> str:
    """Pick today's angle; the same theme is used at most once per THEME_LOOKBACK_DAYS."""
    blocked = _recent_calendar_themes(today)
    calendar = _calendar_theme(today)
    if not articles:
        return calendar

    ranked = sorted(
        (
            (theme, _score_theme(theme, articles))
            for theme in DAILY_THEMES
            if theme not in blocked
        ),
        key=lambda row: row[1],
        reverse=True,
    )
    if ranked and ranked[0][1] > 0:
        return ranked[0][0]
    return calendar if calendar not in blocked else ranked[0][0]


def _build_user_prompt(today: date, source_block: str, articles: list[HRArticle]) -> str:
    focus_theme = focus_theme_for_date(today, articles)
    lens = _lens_for_date(today)

    return f"""今日日期：{today.isoformat()}

以下是系統抓取的全球 HR / 管理媒體與社群趨勢素材：
{source_block}

今日主題（必須作為主軸，勿改寫成與主題無關的套話）：{focus_theme}
今日呈現視角（請用這個視角來寫「今日新知」與「帶走的重點」，讓每天讀起來不一樣）：{lens}
- 同一主題 {THEME_LOOKBACK_DAYS} 天內最多使用 {MAX_THEME_USES_IN_WINDOW} 次
- 「今日新知」段須點到上方實際素材中的 1-2 則（用標題或現象，勿寫網址）
- 內容以「讀者能學到、能帶走」為目標，可涵蓋人資專業或通用管理／領導能力
- 請讓今日的寫法貼合上面的「呈現視角」，不要每天都用同一種開場與句型
- 實作參考的產業或做法須貼近今日主題；避免反覆使用同一間公司或同一套故事

請嚴格依照以下格式輸出（不要加任何前言或結語）：
- 連結將由系統以 Teams 按鈕呈現，請勿在本文輸出任何 http/https 網址
- 「心理安全」若出現，僅指可發聲、互信的團隊氛圍，勿寫成勞檢或工安罰則

主旨：【HR ✕ 管理新知】[今日主題關鍵字] ✕ [讀者可帶走的收穫]

📈 今日新知（What）
[2-3 句，點出今天值得知道的一則趨勢／研究／觀念，緊扣今日素材與主題]

💡 為什麼重要（Why）
[點破背後的 HR／管理本質，說明為什麼這對讀者的工作有意義]

🎯 帶走的重點（How）
[1-2 個讀者可以「學起來」或「明天就能試用」的具體做法或心法；以分享口吻，勿寫成對某家公司的決策指令，避免「建議貴公司／我們應」等命令句]
【實作參考】
（標題僅輸出「【實作參考】」五字，勿附帶括號說明；其下國內／國外各 1 則，每則 1-2 句：公司/組織＋做法＋可借鑑之處，勿寫網址）
· 國內｜[台灣或亞太的真實做法]
· 國外｜[國際企業的真實做法]

CASE_LINKS:
國內｜[來源文章標題]｜[必須從上方素材複製的完整 URL]
國外｜[來源文章標題]｜[必須從上方素材複製的完整 URL]
（CASE_LINKS 區塊由系統轉為 Teams 按鈕，勿出現在正文；若未提供，系統會自動從素材補上）

（📌 今日延伸閱讀區塊由系統自動附加，AI 無需輸出）
"""


_FRIDAY_BODIES: dict[str, str] = {
    "框架日": """主旨：【HR ✕ 管理新知·週五框架日】[框架名稱] ✕ [它幫你解決的問題]

🧰 本週框架
[挑一個經典 HR／管理框架或工具，如 GROW 教練模型、SBI 回饋法、Eisenhower 矩陣、RACI、情境領導、OKR… 擇一；一句話說明它是什麼、解決什麼問題]

🔍 怎麼運作
[用 2-4 個步驟或要素拆解這個框架，讓讀者看得懂、記得住]

🎯 這週試試看
[給一個「本週就能在工作中套用一次」的小練習]""",
    "自我檢核": """主旨：【HR ✕ 管理新知·週五自我檢核】[主題] ✕ 花 3 分鐘自評

🪞 本週自我檢核
[挑一個管理／HR 面向；一句話說明為什麼值得花 3 分鐘檢視]

✅ 檢核清單
[列 5 個可以 yes/no 自評的問題或徵兆，每行一題]

🎯 如果你中了 2 題以上
[給一個具體、可馬上開始的下一步]""",
    "選書": """主旨：【HR ✕ 管理新知·週五選書】[書名] ✕ [核心收穫]

📖 本週選書
[挑一本管理／HR／組織行為的好書，中外皆可；一句話說明它在講什麼、適合誰讀]

💡 三個帶走的重點
[用 3 點摘出書中最實用的觀念，條列]

🎯 讀前先想
[給一個讀這本書前可以先問自己的問題]""",
}


def _build_friday_prompt(
    today: date, source_block: str, articles: list[HRArticle], kind: str
) -> str:
    body = _FRIDAY_BODIES[kind]
    return f"""今日日期：{today.isoformat()}（週五{kind}特別版）

以下是系統抓取的全球 HR / 管理媒體與社群趨勢素材（可當延伸閱讀或靈感，不必全用）：
{source_block}

今日為「週五{kind}」特別版，請跳脫平日的三段式，改用下方指定格式，讓讀者週末前換換口味。

請嚴格依照以下格式輸出（不要加任何前言或結語）：
- 請勿在本文輸出任何 http/https 網址（連結由系統另外以 Teams 按鈕呈現）
- 使用繁體中文，正文控制在 350-450 字
- 「心理安全」若出現僅指互信、可發聲的團隊氛圍，勿寫成勞檢或工安
- 不需輸出 CASE_LINKS 或參考來源區塊，系統會自動附加延伸閱讀

{body}
"""


def _call_openai(prompt: str) -> str:
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("需要設定 OPENAI_API_KEY 才能生成 HR 快報")

    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    response = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": NEWSLETTER_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 900,
            "temperature": 0.8,
        },
        timeout=60,
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"].strip()


def _extract_gemini_text(data: dict) -> str:
    candidate = data.get("candidates", [{}])[0]
    finish_reason = candidate.get("finishReason")
    if finish_reason == "MAX_TOKENS":
        logger.warning("Gemini response truncated (finishReason=MAX_TOKENS)")

    parts = candidate.get("content", {}).get("parts", [])
    text = "".join(
        part["text"]
        for part in parts
        if part.get("text") and not part.get("thought")
    ).strip()
    if not text:
        raise RuntimeError(
            f"Gemini returned empty text (finishReason={finish_reason})"
        )
    return text


def _gemini_generation_config() -> dict:
    model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")
    config: dict = {
        "temperature": 0.8,
        "maxOutputTokens": 2048,
    }
    # thinkingConfig is only valid on Gemini 3.x; omit for 2.x to avoid 400 errors.
    if model.startswith("gemini-3"):
        config["thinkingConfig"] = {"thinkingLevel": "minimal"}
    return config


def _call_gemini(prompt: str) -> str:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("需要設定 GEMINI_API_KEY 才能生成 HR 快報")

    model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={api_key}"
    )
    combined = f"{NEWSLETTER_SYSTEM_PROMPT}\n\n{prompt}"

    def _post(generation_config: dict) -> requests.Response:
        return requests.post(
            url,
            headers={"Content-Type": "application/json"},
            json={
                "contents": [{"parts": [{"text": combined}]}],
                "generationConfig": generation_config,
            },
            timeout=60,
        )

    config = _gemini_generation_config()
    response = _post(config)

    # Some models (e.g. gemini-3.8-flash) reject thinkingConfig/thinkingLevel
    # with HTTP 400; retry once without it so changing GEMINI_MODEL never
    # silently breaks the daily send.
    if (
        response.status_code == 400
        and "thinking" in response.text.lower()
        and "thinkingConfig" in config
    ):
        logger.warning(
            "Gemini rejected thinkingConfig for model %s; retrying without it (%s)",
            model,
            response.text[:200],
        )
        config = {k: v for k, v in config.items() if k != "thinkingConfig"}
        response = _post(config)

    if not response.ok:
        logger.error("Gemini API error %s: %s", response.status_code, response.text[:500])
        response.raise_for_status()
    return _extract_gemini_text(response.json())


def _extract_subject(newsletter: str) -> str:
    match = re.search(r"^主旨[：:]\s*(.+)$", newsletter, flags=re.MULTILINE)
    if match:
        return match.group(1).strip()
    return "【HR ✕ 管理新知】"


def generate_hr_newsletter(today: date) -> tuple[str, str, list[HRArticle], list[CaseLink]]:
    """Return (newsletter_text, subject_line, source_articles, case_links)."""
    articles = fetch_hr_articles()
    source_block = format_sources_for_prompt(articles)

    if today.weekday() == 4:  # Friday — special edition to break the daily rhythm
        friday_kind = _friday_kind_for_date(today)
        prompt = _build_friday_prompt(today, source_block, articles, friday_kind)
        logger.info("Friday special edition: kind=%s", friday_kind)
    else:
        prompt = _build_user_prompt(today, source_block, articles)
        logger.info(
            "Daily edition: theme=%s | lens=%s",
            focus_theme_for_date(today, articles),
            _lens_for_date(today).split("（")[0],
        )

    provider = os.environ.get("AI_PROVIDER", "gemini").lower()
    if provider == "gemini":
        logger.info(
            "AI generation: provider=gemini, model=%s",
            os.environ.get("GEMINI_MODEL", "gemini-3.5-flash"),
        )
        raw = _call_gemini(prompt)
    else:
        logger.info(
            "AI generation: provider=openai, model=%s",
            os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
        )
        raw = _call_openai(prompt)

    newsletter, case_links = finalize_newsletter(raw, articles)
    subject = _extract_subject(newsletter)
    logger.info(
        "HR newsletter generated (%s chars, %s case links)",
        len(newsletter),
        len(case_links),
    )
    return newsletter, subject, articles, case_links
