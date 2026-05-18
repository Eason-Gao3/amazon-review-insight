"""Generate taxonomy expansion suggestions from unmatched keywords.

This script is intentionally read-only for taxonomy files. It asks the LLM to
propose candidate domains, then writes suggestions to output for manual review.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
from pathlib import Path

from openai import AsyncOpenAI

from taxonomy import load_taxonomy


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT_JSON = PROJECT_ROOT / "output" / "20260511_女士内裤_reviews_5551_语义关键词_聚合.json"
DEFAULT_OUTPUT_JSON = PROJECT_ROOT / "output" / "taxonomy_suggestions_generic.json"
MAX_UNMATCHED_KEYWORDS = 80


def _load_env() -> None:
    env_path = PROJECT_ROOT / ".env"
    if not env_path.exists():
        return
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip())


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Suggest new taxonomy domains from unmatched keywords.")
    parser.add_argument("--category", default="generic", help="taxonomy category name, default: generic")
    parser.add_argument("--input-json", type=Path, default=DEFAULT_INPUT_JSON)
    parser.add_argument("--output-json", type=Path, default=DEFAULT_OUTPUT_JSON)
    parser.add_argument("--max-keywords", type=int, default=MAX_UNMATCHED_KEYWORDS)
    return parser.parse_args()


def extract_json(text: str):
    s = text.strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        pass
    m = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", s, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            pass
    m = re.search(r"\{.*\}", s, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    return {}


def compact_existing_taxonomy(problem_domains: dict[str, list[str]], cluster_labels: dict[str, str]) -> list[dict]:
    return [
        {
            "domain": domain,
            "cluster_label": cluster_labels.get(domain, domain),
            "patterns": patterns[:12],
        }
        for domain, patterns in problem_domains.items()
    ]


async def suggest_domains(
    client: AsyncOpenAI,
    model: str,
    category: str,
    unmatched_keywords: list[dict],
    existing_taxonomy: list[dict],
) -> dict:
    prompt = f"""你是电商评论 taxonomy 设计专家。请基于未匹配关键词，建议是否需要新增问题域。

要求：
1. 只输出 JSON，不要解释。
2. 不要自动修改 taxonomy，只给候选建议。
3. 避免和 existing_taxonomy 重复；能合并到已有域的，放到 merge_into_existing。
4. suggested_domains 数量控制在 0-8 个，宁缺毋滥。
5. patterns 要可用于关键词包含匹配，包含中英文常见表达。

输出 JSON 结构：
{{
  "category": "{category}",
  "suggested_domains": [
    {{
      "domain": "新增问题域",
      "cluster_label": "对外展示名称",
      "patterns": ["关键词pattern"],
      "matched_keywords": ["来自未匹配列表的关键词"],
      "reason": "为什么需要新增"
    }}
  ],
  "merge_into_existing": [
    {{
      "existing_domain": "已有问题域",
      "add_patterns": ["建议加入已有域的pattern"],
      "matched_keywords": ["来自未匹配列表的关键词"],
      "reason": "为什么应合并到已有域"
    }}
  ],
  "ignore_keywords": [
    {{"keyword": "无需处理的关键词", "reason": "原因"}}
  ]
}}

existing_taxonomy:
{json.dumps(existing_taxonomy, ensure_ascii=False, indent=2)}

unmatched_keywords:
{json.dumps(unmatched_keywords, ensure_ascii=False, indent=2)}
"""
    resp = await client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": "只输出 JSON。"},
            {"role": "user", "content": prompt},
        ],
        temperature=0,
        max_tokens=3000,
    )
    parsed = extract_json(resp.choices[0].message.content or "")
    return parsed if isinstance(parsed, dict) else {}


async def main() -> None:
    args = parse_args()
    _load_env()

    with open(args.input_json, encoding="utf-8") as f:
        agg = json.load(f)

    unmatched = agg.get("unmatched_keywords", [])[: args.max_keywords]
    problem_domains, cluster_labels, _ = load_taxonomy(args.category)
    existing_taxonomy = compact_existing_taxonomy(problem_domains, cluster_labels)

    if not unmatched:
        result = {
            "category": args.category,
            "input_json": str(args.input_json),
            "message": "No unmatched keywords found. No taxonomy suggestions needed.",
            "suggested_domains": [],
            "merge_into_existing": [],
            "ignore_keywords": [],
        }
    else:
        api_key = os.environ.get("DEEPSEEK_API_KEY", "")
        if not api_key:
            raise RuntimeError("DEEPSEEK_API_KEY 未配置")
        base_url = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
        model = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
        client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=120)
        result = await suggest_domains(client, model, args.category, unmatched, existing_taxonomy)
        result.setdefault("category", args.category)
        result["input_json"] = str(args.input_json)
        result["unmatched_keywords_analyzed"] = len(unmatched)

    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    with open(args.output_json, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(f"完成: {args.output_json}")
    print(f"  category: {args.category}")
    print(f"  unmatched analyzed: {len(unmatched)}")
    print(f"  suggested domains: {len(result.get('suggested_domains', []))}")


if __name__ == "__main__":
    asyncio.run(main())
