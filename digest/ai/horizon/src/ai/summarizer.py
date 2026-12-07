"""Daily summary generation — pure programmatic rendering."""

import re
from typing import List, Dict

from ..models import ContentItem


_CJK = r"[\u4e00-\u9fff\u3400-\u4dbf]"
_ASCII = r"[A-Za-z0-9]"


def _pangu(text: str) -> str:
    """Insert a space between CJK and ASCII letters/digits (Pangu spacing)."""
    text = re.sub(rf"({_CJK})({_ASCII})", r"\1 \2", text)
    text = re.sub(rf"({_ASCII})({_CJK})", r"\1 \2", text)
    return text


LABELS = {
    "en": {
        "header": "Horizon Daily",
        "source": "Source",
        "background": "Background",
        "discussion": "Discussion",
        "references": "References",
        "full_article": "📖 Full article (Chinese)",
        "tags": "Tags",
        "selected_items": "From {total} items, {selected} important content pieces were selected",
        "empty_analyzed": "Analyzed {total} items, but none met the importance threshold.",
        "empty_body": (
            "No significant developments today. This might indicate:\n"
            "- A quiet day in your tracked sources\n"
            "- The AI score threshold is too high\n"
            "- Your information sources need expansion\n\n"
            "Consider:\n"
            "1. Lowering the `ai_score_threshold` in config.json\n"
            "2. Adding more diverse information sources\n"
            "3. Checking if the AI model is working correctly\n"
        ),
    },
    "zh": {
        "header": "Horizon 每日速递",
        "source": "来源",
        "background": "背景",
        "discussion": "社区讨论",
        "references": "参考链接",
        "full_article": "📖 原文全文（中文）",
        "tags": "标签",
        "selected_items": "从 {total} 条内容中筛选出 {selected} 条重要资讯。",
        "empty_analyzed": "已分析 {total} 条内容，但没有达到重要性阈值的条目。",
        "empty_body": (
            "今日暂无重要动态，可能原因：\n"
            "- 今天关注的信息源较平静\n"
            "- AI 评分阈值设置过高\n"
            "- 信息源种类有待扩充\n\n"
            "建议：\n"
            "1. 在 config.json 中降低 `ai_score_threshold`\n"
            "2. 添加更多多样化的信息源\n"
            "3. 检查 AI 模型是否正常工作\n"
        ),
    },
    "zh-tw": {
        "header": "Horizon 每日精選",
        "source": "來源",
        "background": "背景",
        "discussion": "社群討論",
        "references": "參考連結",
        "full_article": "📖 原文全文（繁中）",
        "tags": "標籤",
        "selected_items": "從 {total} 則內容中精選出 {selected} 則重要資訊。",
        "empty_analyzed": "已分析 {total} 則內容，但無內容達到重要性門檻。",
        "empty_body": (
            "今日暫無重要動態，可能原因：\n"
            "- 今天關注的資訊來源較平靜\n"
            "- AI 評分門檻設置過高\n"
            "- 資訊來源種類有待擴充\n\n"
            "建議：\n"
            "1. 在 config.json 中降低 `ai_score_threshold`\n"
            "2. 新增更多多樣化的資訊來源\n"
            "3. 確認 AI 模型是否正常運作\n"
        ),
    },
}

# Source-based category routing
_GITHUB_RELEASE_FEEDS = {
    "vllm releases", "sglang releases", "ollama releases", "langgraph releases",
    "unsloth releases", "autogen releases", "browser-use releases",
    "opencode releases", "cline releases", "roo code releases", "continue releases",
    "llamaindex releases", "composio releases", "mastra releases", "pydantic ai releases",
}
_OFFICIAL_FEEDS = {
    "openai news", "google research", "hugging face blog", "meta ai engineering",
    "nvidia developer", "cohere blog", "deepmind",
}
_ARXIV_FEEDS = {"arxiv cs.ai", "arxiv cs.cl", "arxiv cs.lg", "arxiv cs.se", "arxiv cs.ro"}
_PRODUCT_FEEDS = {"product hunt"}
_STARTUP_SUBS = {"r/sideproject"}
_LOCAL_LLM_SUBS = {"r/localllama"}
_CODING_AGENT_SUBS = {"r/claudeai", "r/chatgptcoding", "r/vibecoding"}
_MLOPS_SUBS = {"r/mlops", "r/selfhosted"}

_AGENT_KEYWORDS = ["agent", "coding agent", "mcp", "model-context-protocol",
                   "model context protocol", "tool use", "tool-use", "function calling",
                   "harness", "agentic", "multi-agent", "subagent", "autonomous",
                   "claude code", "codex", "cursor", "copilot", "langgraph", "langchain",
                   "autogen", "crewai", "browser use", "computer use", "workflow automation"]
_LOCAL_LLM_KEYWORDS = ["local llm", "quantization", "gguf", "ollama", "llama.cpp",
                        "inference", "vllm", "sglang", "on-device", "unsloth", "fine-tun",
                        "open-weight", "open weights", "open-weights", "lora", "kv cache",
                        "tensorrt", "mlx", "context window"]
_PAPER_KEYWORDS = ["paper", "arxiv", "iclr", "neurips", "icml", "benchmark", "evaluation",
                   "dataset", "formal", "theorem", "proof", "ablation", "state-of-the-art",
                   "pretraining", "rlhf", "reasoning model", "chain-of-thought"]
_PRODUCT_KEYWORDS = ["startup", "saas", "side project", "indie", "build in public",
                     "revenue", "mrr", "arr", "product hunt", "y combinator"]
# AI industry / official news: lab & company names, model families, AI business
# events. Routes general AI announcements (that aren't from an official feed) to
# 產業 / 官方動態 instead of letting them fall through to 其他.
_INDUSTRY_KEYWORDS = ["openai", "anthropic", "deepmind", "google ai", "meta ai",
                      "mistral", "cohere", "xai", "hugging face", "perplexity",
                      "stability ai", "scale ai", "databricks", "nvidia", "midjourney",
                      "gpt-", "gpt-5", "chatgpt", "gemini", "claude", "llama", "grok",
                      "qwen", "deepseek", "glm-", "phi-", "sora", "veo",
                      "frontier model", "foundation model", "large language model",
                      "ai funding", "ai startup", "ai chip", "ai regulation", "ai policy",
                      "ai safety", "ai lawsuit", "ai acquisition", "ai investment"]

_SECTION_ORDER = [
    "🔥 今日必追",
    "🤖 Agent / Coding Agent",
    "💻 Local LLM / Inference",
    "📚 Research / Papers",
    "🐙 Open-source Repos",
    "🚀 Product / Startup 信號",
    "📡 產業 / 官方動態",
    "📝 其他",
]


def _get_section_zh_tw(item: "ContentItem") -> str:
    """Route item to the correct section based on source + content."""
    source_type = item.source_type.value if item.source_type else ""
    feed_name = (item.metadata.get("feed_name") or "").lower()
    subreddit = "r/" + (item.metadata.get("subreddit") or "").lower() if item.metadata.get("subreddit") else ""
    combined = " ".join(item.ai_tags or []).lower() + " " + (item.title or "").lower()

    # GitHub Releases → Open-source Repos
    if feed_name in _GITHUB_RELEASE_FEEDS or source_type == "ossinsight":
        return "🐙 Open-source Repos"

    # arXiv → Research / Papers
    if feed_name in _ARXIV_FEEDS:
        return "📚 Research / Papers"

    # Product Hunt / SideProject → Product / Startup
    if feed_name in _PRODUCT_FEEDS or subreddit in _STARTUP_SUBS:
        return "🚀 Product / Startup 信號"

    # Official feeds → 產業 / 官方動態
    if feed_name in _OFFICIAL_FEEDS:
        return "📡 產業 / 官方動態"

    # Coding agent subreddits → Agent
    if subreddit in _CODING_AGENT_SUBS:
        return "🤖 Agent / Coding Agent"

    # Local LLM subreddits → Local LLM
    if subreddit in _LOCAL_LLM_SUBS:
        return "💻 Local LLM / Inference"

    # MLOps → 其他（infra）
    if subreddit in _MLOPS_SUBS:
        return "📝 其他"

    # Content keyword fallback (order matters: specific buckets before the
    # broad industry net, so "Claude Code agent" → Agent, not 產業動態).
    if any(k in combined for k in _AGENT_KEYWORDS):
        return "🤖 Agent / Coding Agent"
    if any(k in combined for k in _LOCAL_LLM_KEYWORDS):
        return "💻 Local LLM / Inference"
    if any(k in combined for k in _PAPER_KEYWORDS):
        return "📚 Research / Papers"
    if any(k in combined for k in _INDUSTRY_KEYWORDS):
        return "📡 產業 / 官方動態"
    if any(k in combined for k in _PRODUCT_KEYWORDS):
        return "🚀 Product / Startup 信號"

    return "📝 其他"


class DailySummarizer:
    """Generates daily Markdown summaries from pre-analyzed content items."""

    def __init__(self):
        pass

    async def generate_summary(
        self,
        items: List[ContentItem],
        date: str,
        total_fetched: int,
        language: str = "en",
    ) -> str:
        """Generate daily summary in Markdown format.

        Items are rendered in score-descending order (already sorted by orchestrator).

        Args:
            items: High-scoring content items (already enriched)
            date: Date string (YYYY-MM-DD)
            total_fetched: Total number of items fetched before filtering
            language: Output language, either "en" or "zh"

        Returns:
            str: Markdown formatted summary
        """
        labels = LABELS.get(language, LABELS["en"])

        if not items:
            return self._generate_empty_summary(date, total_fetched, labels)

        header = (
            f"# {labels['header']} - {date}\n\n"
            f"> {labels['selected_items'].format(total=total_fetched, selected=len(items))}\n\n"
            "---\n\n"
        )

        if language == "zh-tw":
            return header + self._generate_grouped_zh_tw(items, labels, date)

        # TOC
        toc_entries = []
        for i, item in enumerate(items):
            _t = item.metadata.get(f"title_{language}") or item.title
            t = str(_t).replace("[", "(").replace("]", ")")
            if language in ("zh", "zh-tw"):
                t = _pangu(t)
            score = item.ai_score or "?"
            toc_entries.append(f"{i + 1}. [{t}](#item-{i + 1}) \u2b50\ufe0f {score}/10")
        toc = "\n".join(toc_entries) + "\n\n---\n\n"

        parts = [self._format_item(item, labels, language, i + 1) for i, item in enumerate(items)]

        return header + toc + "".join(parts)

    def _generate_grouped_zh_tw(self, items: List[ContentItem], labels: dict, date: str) -> str:
        """Generate zh-tw summary grouped by section with Top 5 lead."""
        from collections import defaultdict

        # Top 5 by score (already sorted descending by orchestrator)
        top5 = items[:5]
        top5_ids = {id(item) for item in top5}

        # Route remaining items to sections
        groups: dict = defaultdict(list)
        for item in items:
            if id(item) in top5_ids:
                continue
            groups[_get_section_zh_tw(item)].append(item)

        parts = []
        global_index = 1

        # --- Top 5 section ---
        parts.append("## \ud83d\udd25 \u4eca\u65e5\u5fc5\u8ffd\n\n")
        for item in top5:
            parts.append(self._format_item(item, labels, "zh-tw", global_index))
            global_index += 1

        # --- Other sections in order ---
        for section in _SECTION_ORDER[1:]:  # skip \ud83d\udd25 already done
            sec_items = groups.get(section, [])
            if not sec_items:
                continue
            parts.append(f"## {section}\n\n")
            for item in sec_items:
                parts.append(self._format_item(item, labels, "zh-tw", global_index))
                global_index += 1

        return "".join(parts)

    async def save_category_folder(
        self,
        items: List[ContentItem],
        filtered_items: List[ContentItem],
        date: str,
        total_fetched: int,
    ) -> None:
        """Save per-category .md files to data/summaries/{date}/ folder."""
        import re as _re
        from pathlib import Path
        from collections import defaultdict

        labels = LABELS["zh-tw"]
        folder = Path("data/summaries") / date
        folder.mkdir(parents=True, exist_ok=True)

        # Route passed items to sections
        top5 = items[:5]
        top5_ids = {id(item) for item in top5}
        groups: dict = defaultdict(list)
        for item in items:
            if id(item) not in top5_ids:
                groups[_get_section_zh_tw(item)].append(item)

        # Route filtered items to sections
        filtered_groups: dict = defaultdict(list)
        for item in filtered_items:
            filtered_groups[_get_section_zh_tw(item)].append(item)

        def _stats_block(items: List[ContentItem], total_fetched: int) -> str:
            from collections import Counter
            # Category distribution
            cat_counts: Counter = Counter()
            for item in items:
                cat_counts[_get_section_zh_tw(item)] += 1

            pie_lines = []
            for cat, cnt in cat_counts.most_common():
                label = cat.split(" ", 1)[-1]  # strip emoji prefix
                pie_lines.append(f'    "{cat}" : {cnt}')

            # Top keywords from tags
            tag_counts: Counter = Counter()
            for item in items:
                for tag in (item.ai_tags or []):
                    tag_counts[tag.lower()] += 1
            top_tags = [t for t, _ in tag_counts.most_common(12)]
            tag_values = [str(tag_counts[t]) for t in top_tags]

            # Today's summary sentence
            top_cats = ", ".join(f"{cat} {cnt} 篇" for cat, cnt in cat_counts.most_common(3))
            top_kws = "、".join(top_tags[:6])

            stats = f"""## 📝 今日看點

今日精選共 **{len(items)} 篇**，主要集中在 {top_cats}。高頻話題包括 {top_kws}。

---

## 📊 數據概覽

| 抓取量 | 時間範圍 | 過門檻 | 最終精選 |
|:---:|:---:|:---:|:---:|
| {total_fetched} 篇 | 48h | {len(items) + len(filtered_items)} 篇 | **{len(items)} 篇** |

### 分類分佈

```mermaid
pie showData
    title "文章分類分佈"
{chr(10).join(pie_lines)}
```

### 高頻關鍵詞

```mermaid
xychart-beta horizontal
    title "高頻關鍵詞"
    x-axis {str(top_tags)}
    y-axis "出現次數" 0 --> {max(tag_counts.values()) if tag_counts else 1}
    bar {str([tag_counts[t] for t in top_tags])}
```

---

"""
            return stats

        def _safe(text: str) -> str:
            return _re.sub(r'[\ud800-\udfff]', '', text)

        def _filtered_section(sec_filtered: List[ContentItem]) -> str:
            if not sec_filtered:
                return ""
            lines = ["\n---\n\n## 📋 被篩掉的來源（供參考）\n\n"]
            for item in sec_filtered:
                score = item.ai_score or "?"
                title = (item.title or "").replace("[", "(").replace("]", ")")
                url = str(item.url)
                reason = (item.ai_reason or "")[:80]
                feed = item.metadata.get("feed_name") or item.source_type.value
                lines.append(f"- ⭐️ {score} [{title}]({url})  \n  `{feed}` {reason}\n")
            return "".join(lines)

        # Write 🔥 今日必追
        if top5:
            content = f"# 🔥 今日必追 — {date}\n\n"
            content += _stats_block(items, total_fetched)
            for i, item in enumerate(top5, 1):
                content += self._format_item(item, labels, "zh-tw", i)
            # Add filtered from all sections to top5 file
            all_filtered = filtered_items[:20]  # top 20 filtered across all
            content += _filtered_section(all_filtered)
            path = folder / "🔥 今日必追.md"
            path.write_text(_safe(content), encoding="utf-8")

        # Write each section
        section_names = {
            "🤖 Agent / Coding Agent": "🤖 Agent.md",
            "💻 Local LLM / Inference": "💻 Local LLM.md",
            "📚 Research / Papers": "📚 Research.md",
            "🐙 Open-source Repos": "🐙 Open-source.md",
            "🚀 Product / Startup 信號": "🚀 Product.md",
            "📡 產業 / 官方動態": "📡 產業動態.md",
            "📝 其他": "📝 其他.md",
        }

        idx = len(top5) + 1
        for section, filename in section_names.items():
            sec_items = groups.get(section, [])
            sec_filtered = filtered_groups.get(section, [])
            if not sec_items and not sec_filtered:
                continue
            content = f"# {section} — {date}\n\n"
            for item in sec_items:
                content += self._format_item(item, labels, "zh-tw", idx)
                idx += 1
            content += _filtered_section(sec_filtered)
            path = folder / filename
            path.write_text(_safe(content), encoding="utf-8")

        # Dump the COMPLETE analyzed set (selected + filtered) as structured JSON
        # so the portal can show "all fetched" alongside the curated picks. The
        # markdown only keeps the top picks + top-20 filtered, so this is the
        # only lossless record of everything that was scored.
        import json as _json

        selected_ids = {id(item) for item in items}

        def _to_record(item: "ContentItem") -> dict:
            return {
                "title": item.title or "",
                "url": str(item.url),
                "score": item.ai_score,
                "summary": item.ai_summary or "",
                "reason": item.ai_reason or "",
                "tags": list(item.ai_tags or []),
                "source_type": item.source_type.value if item.source_type else None,
                "source": item.metadata.get("feed_name") or (item.source_type.value if item.source_type else None),
                "published": item.published_at.isoformat() if item.published_at else None,
                "section": _get_section_zh_tw(item),
                "selected": id(item) in selected_ids,
            }

        all_records = [_to_record(it) for it in items] + [_to_record(it) for it in filtered_items]
        all_records.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0)))
        meta = {
            "date": date,
            "total_fetched": total_fetched,
            "analyzed": len(items) + len(filtered_items),
            "selected": len(items),
            "items": all_records,
        }
        (folder / "_all_items.json").write_text(
            _json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def generate_webhook_overview(
        self,
        items: List[ContentItem],
        date: str,
        total_fetched: int,
        language: str = "en",
    ) -> str:
        """Generate a compact overview for multi-message webhook delivery."""
        labels = LABELS.get(language, LABELS["en"])
        if not items:
            return self._generate_empty_summary(date, total_fetched, labels)

        if language == "zh":
            header = (
                f"# {labels['header']} - {date}\n\n"
                f"> 从 {total_fetched} 条内容中筛选出 {len(items)} 条重要资讯。\n\n"
                "下面会按新闻逐条发送详情，你可以只看感兴趣的标题。\n\n"
            )
        else:
            header = (
                f"# {labels['header']} - {date}\n\n"
                f"> Selected {len(items)} important items from {total_fetched} fetched items.\n\n"
                "Details will be sent item by item so you can read only the topics you care about.\n\n"
            )

        entries = []
        for i, item in enumerate(items, start=1):
            title = str(item.metadata.get(f"title_{language}") or item.title).replace("[", "(").replace("]", ")")
            if language == "zh":
                title = _pangu(title)
            score = item.ai_score or "?"
            entries.append(f"{i}. [{title}]({item.url}) \u2b50\ufe0f {score}/10")

        return header + "\n".join(entries)

    def generate_webhook_item(
        self,
        item: ContentItem,
        language: str,
        index: int,
        total: int,
    ) -> str:
        """Generate one item message for multi-message webhook delivery."""
        labels = LABELS.get(language, LABELS["en"])
        prefix = f"第 {index}/{total} 条\n\n" if language == "zh" else f"Item {index}/{total}\n\n"
        return prefix + self._format_item(item, labels, language, index).rstrip("-\n ")

    def _format_item(self, item: ContentItem, labels: dict, language: str, index: int) -> str:
        """Format a single ContentItem into Markdown."""
        # zh-tw falls back to _zh fields (which are now generated in Traditional Chinese)
        meta_lang = "zh" if language == "zh-tw" else language
        _title = item.metadata.get(f"title_{meta_lang}") or item.metadata.get(f"title_{language}") or item.title
        title = str(_title).replace("[", "(").replace("]", ")")
        url = str(item.url)
        score = item.ai_score or "?"
        meta = item.metadata

        summary = (
            meta.get(f"detailed_summary_{meta_lang}")
            or meta.get(f"detailed_summary_{language}")
            or meta.get("detailed_summary")
            or item.ai_summary
            or ""
        )
        background = meta.get(f"background_{meta_lang}") or meta.get(f"background_{language}") or meta.get("background") or ""
        discussion = (
            meta.get(f"community_discussion_{meta_lang}")
            or meta.get(f"community_discussion_{language}")
            or meta.get("community_discussion")
            or ""
        )

        if language in ("zh", "zh-tw"):
            title = _pangu(title)
            summary = _pangu(summary)
            background = _pangu(background)
            discussion = _pangu(discussion)

        # Source line with parts joined by " · ", link appended at end
        source_type = item.source_type.value
        source_parts = [source_type]
        if meta.get("subreddit"):
            source_parts.append(f"r/{meta['subreddit']}")
        if meta.get("feed_name"):
            source_parts.append(meta["feed_name"])
        else:
            source_parts.append(item.author or "unknown")
        if item.published_at:
            if language == "zh":
                source_parts.append(
                    f"{item.published_at.month}月{item.published_at.day}日 "
                    f"{item.published_at:%H:%M}"
                )
            else:
                day = item.published_at.strftime("%d").lstrip("0")
                source_parts.append(item.published_at.strftime(f"%b {day}, %H:%M"))
        source_line = " \u00b7 ".join(source_parts)  # ·

        discussion_url = meta.get("discussion_url")
        if discussion_url:
            discussion_url = str(discussion_url)
            if discussion_url != url:
                source_line += f' · [{labels["discussion"]}]({discussion_url})'

        og_image = meta.get("og_image", "")

        lines = [
            f'<a id="item-{index}"></a>',
            f"## [{title}]({url}) \u2b50\ufe0f {score}/10",  # ⭐️
            "",
        ]
        if og_image:
            lines += [f"![]({og_image})", ""]
        lines += [
            summary,
            "",
            source_line,
        ]

        if background:
            lines.append("")
            lines.append(f"**{labels['background']}**: {background}")

        sources = meta.get("sources") or []
        if sources:
            items_html = "".join(f'<li><a href="{s["url"]}">{s["title"]}</a></li>\n' for s in sources)
            lines += [
                "",
                f'<details><summary>{labels["references"]}</summary>\n<ul>\n{items_html}\n</ul>\n</details>',
            ]

        if discussion:
            lines.append("")
            lines.append(f"**{labels['discussion']}**: {discussion}")

        full_zh = meta.get("full_article_zh_tw")
        if full_zh:
            if language in ("zh", "zh-tw"):
                full_zh = _pangu(full_zh)
            lines += [
                "",
                f'<details><summary>{labels["full_article"]}</summary>\n\n{full_zh}\n\n</details>',
            ]

        if item.ai_tags:
            tags_str = ", ".join([f"`#{t}`" for t in item.ai_tags])
            lines.append("")
            lines.append(f"**{labels['tags']}**: {tags_str}")

        lines.append("")
        lines.append("---")

        return "\n".join(lines) + "\n\n"

    def _generate_empty_summary(self, date: str, total_fetched: int, labels: dict) -> str:
        """Generate summary when no high-scoring items were found."""
        return (
            f"# {labels['header']} - {date}\n\n"
            f"> {labels['empty_analyzed'].format(total=total_fetched)}\n\n"
            + labels["empty_body"]
        )
