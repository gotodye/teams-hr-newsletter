#!/usr/bin/env python3
"""Send a real-format HR newsletter test message to Teams immediately."""

from __future__ import annotations

import os
import sys
from datetime import date, datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

if sys.platform == "win32":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

from hr_main import get_hr_webhook_urls, get_today, send_hr_newsletter_to_teams
from hr_newsletter import CaseLink, generate_hr_newsletter
from hr_sources import HRArticle

TZ_TAIWAN = ZoneInfo("Asia/Taipei")

SAMPLE_ARTICLES = [
    HRArticle(
        title="3 Forces Are Redefining the Transition from Manager to Leader",
        url="https://hbr.org/2026/06/3-forces-are-redefining-the-transition-from-manager-to-leader",
        published=datetime.now(TZ_TAIWAN),
        source="HBR Leadership",
    ),
    HRArticle(
        title="Prevent Team Friction from Turning into Dysfunction",
        url="https://hbr.org/2026/06/prevent-team-friction-from-turning-into-dysfunction",
        published=datetime.now(TZ_TAIWAN),
        source="HBR Leadership",
    ),
    HRArticle(
        title="The Josh Bersin Institute, HR 2030, and the Global HR Excellence Certification",
        url="https://joshbersin.com/2026/06/the-josh-bersin-institute-hr-2030-and-the-global-hr-excellence-certification/",
        published=datetime.now(TZ_TAIWAN),
        source="Josh Bersin",
    ),
]

SAMPLE_CASE_LINKS = [
    CaseLink(
        region="國內",
        title="Prevent Team Friction from Turning into Dysfunction",
        url="https://hbr.org/2026/06/prevent-team-friction-from-turning-into-dysfunction",
    ),
    CaseLink(
        region="國外",
        title="3 Forces Are Redefining the Transition from Manager to Leader",
        url="https://hbr.org/2026/06/3-forces-are-redefining-the-transition-from-manager-to-leader",
    ),
]

SAMPLE_NEWSLETTER = """主旨：【HR ✕ 管理新知】從主管到領導者 ✕ 把一對一變成「成長對話」

💡 今日新知
HBR 近期指出，頂尖團隊不是「零衝突」，而是懂得把摩擦變成可討論的議題；壓下去的衝突才會升級成功能失調，默默吞掉人效。Josh Bersin 也提到，管理者的價值正從「控管績效」轉向「把人養起來」——這正是從主管邁向領導者的分水嶺。

🎯 怎麼用
下次一對一，別一開頭就盤問進度（對方只會報喜）。先把前五分鐘留給成長，問一句就好：「你最近卡在哪？有什麼障礙是我可以幫你移開的？」聽完再談進度。你會發現，當人覺得你在幫他掃路、而不是查勤，真正的問題才會提早浮出來。

---
📌 今日延伸閱讀：
- 3 Forces Are Redefining the Transition from Manager to Leader
- Prevent Team Friction from Turning into Dysfunction
- The Josh Bersin Institute, HR 2030, and the Global HR Excellence Certification"""


def main() -> int:
    today = get_today()
    urls = get_hr_webhook_urls()
    if not urls:
        print(
            "ERROR: Set HR_TEAMS_WEBHOOK_URL in .env "
            "(Power Automate DM webhook — not a Teams channel webhook)"
        )
        return 1

    if any("sig=" not in u for u in urls):
        print("WARN: One or more URLs missing sig= — may get 401.")

    use_ai = os.environ.get("USE_AI", "").lower() in ("1", "true", "yes")
    api_key = os.environ.get("OPENAI_API_KEY") or os.environ.get("GEMINI_API_KEY")

    articles: list[HRArticle] = SAMPLE_ARTICLES
    case_links: list[CaseLink] = SAMPLE_CASE_LINKS

    if use_ai and api_key:
        print("Generating live HR newsletter with AI...")
        try:
            newsletter, subject, articles, case_links = generate_hr_newsletter(today)
            print(f"Sources: {', '.join(a.source for a in articles)}")
            print(f"Case links: {len(case_links)}")
        except Exception as exc:
            print(f"AI failed ({exc}), using sample newsletter.")
            newsletter = SAMPLE_NEWSLETTER
            subject = "【HR ✕ 管理新知】從主管到領導者 ✕ 把「做事強」養成「帶人強」"
            articles = SAMPLE_ARTICLES
            case_links = SAMPLE_CASE_LINKS
    else:
        print("Sending sample HR newsletter (set USE_AI=true + OPENAI_API_KEY for live AI).")
        newsletter = SAMPLE_NEWSLETTER
        subject = "【HR ✕ 管理新知】從主管到領導者 ✕ 把「做事強」養成「帶人強」"
        articles = SAMPLE_ARTICLES
        case_links = SAMPLE_CASE_LINKS

    print("Sending to Teams...")
    try:
        send_hr_newsletter_to_teams(newsletter, subject, today, articles, case_links)
        print("SUCCESS — check Teams chat with Flow bot.")
        return 0
    except Exception as exc:
        print(f"FAILED: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
