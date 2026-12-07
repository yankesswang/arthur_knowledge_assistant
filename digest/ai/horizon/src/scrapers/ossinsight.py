"""GitHub 新爆紅 repo scraper（設定區塊沿用 `ossinsight` 這個名字）。

原本打 api.ossinsight.io 的 24 小時 star 排行，但那個排行 2026-03-01 起停止
服務（API 回 data_quality.status=unavailable、rows 永遠是空的），這個來源
從那時起就靜默空轉。現在改用 GitHub 官方搜尋：在 `period` 期間內新建、
名稱／描述／topics 命中 `keywords`、星數 ≥ `min_stars` 的 repo，依星數排序。
新建沒幾天就衝上高星數，正是「新爆紅專案」的訊號。

設定欄位與 portal 的來源設定頁相容，意思改為：
  period     新建時間窗：past_24_hours / past_7_days / past_28_days
  languages  GitHub language 篩選；"All" 代表不限語言，每個語言各查一次
  keywords   以 OR 串成搜尋條件（GitHub 一次最多 5 個 OR，超過會分批查）
  min_stars  最低星數；max_items 最多輸出幾個

source_type 仍是 ossinsight，因為 analyzer / summarizer / 分組都靠它辨識 repo 類內容。
有設 GITHUB_TOKEN 會帶上（未登入每分鐘 10 次搜尋，平常夠用）。
"""

import os
from datetime import datetime, timedelta, timezone
from typing import List, Optional

import httpx

from ..models import ContentItem, OSSInsightConfig, SourceType
from .base import BaseScraper

PERIOD_DAYS = {"past_24_hours": 1, "past_7_days": 7, "past_week": 7, "past_28_days": 28, "past_month": 28}
MAX_OR_TERMS = 5


class OSSInsightScraper(BaseScraper):
    """GitHub search-based scraper for newly created, fast-rising repos."""

    SEARCH_URL = "https://api.github.com/search/repositories"

    def __init__(self, config: OSSInsightConfig, http_client: httpx.AsyncClient):
        super().__init__(config, http_client)
        self.cfg: OSSInsightConfig = config
        self._keywords = [kw.strip() for kw in self.cfg.keywords if kw and kw.strip()]

    async def fetch(self, since: datetime) -> List[ContentItem]:
        if not self.cfg.enabled:
            return []

        days = PERIOD_DAYS.get(self.cfg.period, 7)
        created_after = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
        keyword_groups = [self._keywords[i:i + MAX_OR_TERMS] for i in range(0, len(self._keywords), MAX_OR_TERMS)] or [[]]

        items: List[ContentItem] = []
        seen: set[str] = set()
        for lang in self.cfg.languages or ["All"]:
            for group in keyword_groups:
                for repo in await self._search(created_after, lang, group):
                    item = self._repo_to_item(repo)
                    if item is None or item.id in seen:
                        continue
                    seen.add(item.id)
                    items.append(item)

        items.sort(key=lambda x: x.metadata.get("stars_gained", 0), reverse=True)
        return items[: self.cfg.max_items]

    async def _search(self, created_after: str, language: str, keywords: List[str]) -> List[dict]:
        q = [f"created:>{created_after}", f"stars:>={max(self.cfg.min_stars, 1)}"]
        if language and language.lower() != "all":
            q.append(f"language:{language}")
        if keywords:
            q.append(" OR ".join(keywords) + " in:name,description,topics")
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "Horizon/1.0"}
        if os.environ.get("GITHUB_TOKEN"):
            headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
        try:
            resp = await self.client.get(
                self.SEARCH_URL,
                params={"q": " ".join(q), "sort": "stars", "order": "desc", "per_page": min(self.cfg.max_items, 50)},
                headers=headers,
                timeout=20.0,
            )
            resp.raise_for_status()
        except httpx.HTTPError:
            return []
        return resp.json().get("items") or []

    def _repo_to_item(self, repo: dict) -> Optional[ContentItem]:
        name = repo.get("full_name")
        repo_id = repo.get("id")
        if not name or not repo_id:
            return None

        stars = self._int(repo.get("stargazers_count"))
        description = (repo.get("description") or "").strip()
        language = repo.get("language") or "Unknown"
        created = (repo.get("created_at") or "")[:10]
        topics = repo.get("topics") or []

        content_lines = [
            f"Newly created GitHub repo rising fast: {name}",
            f"Stars: {stars} (created {created})",
            f"Forks: {self._int(repo.get('forks_count'))}",
            f"Language: {language}",
        ]
        if topics:
            content_lines.append(f"Topics: {', '.join(topics[:10])}")
        if description:
            content_lines += ["", description]

        try:
            published = datetime.fromisoformat((repo.get("created_at") or "").replace("Z", "+00:00"))
        except ValueError:
            published = datetime.now(timezone.utc)

        return ContentItem(
            id=self._generate_id(SourceType.OSSINSIGHT.value, "trending", str(repo_id)),
            source_type=SourceType.OSSINSIGHT,
            title=f"{name} (★{stars}，{created} 新建)",
            url=repo.get("html_url") or f"https://github.com/{name}",
            content="\n".join(content_lines),
            author=name.split("/")[0],
            published_at=published,
            metadata={
                "repo": name,
                # 新建不到 period 天，總星數 ≈ 這段期間的增量；沿用 stars_gained 讓排序與舊資料相容
                "stars_gained": stars,
                "forks_gained": self._int(repo.get("forks_count")),
                "primary_language": language,
                "period": self.cfg.period,
                "created_at": created,
                "topics": topics,
                "description": description,
            },
        )

    @staticmethod
    def _int(value) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0
