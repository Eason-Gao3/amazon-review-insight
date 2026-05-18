"""LLM semantic merge + engineering fallback clustering (v0.7.0)

输入:
    output/*_语义关键词.csv

输出:
    output/*_语义关键词_聚合.json

流程:
    1) 每条评论拆为问题样本（keyword + evidence + star）
    2) Python 统计关键词频次/严重度/证据/属性，不做硬性过滤
    3) DeepSeek Pro 读取 confirmed_clusters.json 做语义归并
    4) 程序校验并写入 pending_review.json
    5) Pro 失败时回退到 taxonomy 分组 + LLM 产品建议
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import re
from collections import Counter, defaultdict
from importlib import import_module
from pathlib import Path

from openai import AsyncOpenAI

from cluster_manager import (
    get_cluster_names_for_prompt,
    load_confirmed_clusters,
    save_pending_clusters,
)
from taxonomy import load_taxonomy

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_CSV = PROJECT_ROOT / "output" / "20260511_女士内裤_reviews_5551_语义关键词.csv"
OUTPUT_JSON = PROJECT_ROOT / "output" / "20260511_女士内裤_reviews_5551_语义关键词_聚合.json"

VERSION = "v0.7.0"
CATEGORY = "generic"
PROBLEM_DOMAINS, CLUSTER_LABELS, DEFAULT_CLUSTER = load_taxonomy(CATEGORY)
CANONICAL_KEYWORDS: dict[str, list[str]] = {}
TOP_KEYWORDS_FOR_MERGE = 300
MIN_NEW_CLUSTER_PROBLEM_COUNT = 5
MERGE_TIMEOUT_SEC = 360

SEVERITY_SCORE = {"low": 1.0, "medium": 2.0, "high": 3.0, "critical": 4.0}

CALIBRATED_DISSATISFACTION = {1: 3.175, 2: 2.794, 3: 2.42, 4: 1.885, 5: 1.549}
"""基于 4769 个关键词-星级-严重度三元组（Achiou+男士内裤+手套5k）的校准值：
   1星：P(high)=63.8%, P(critical)=26.9% → 加权 3.175
   2星：P(high)=69.2%, P(medium)=23.2%  → 加权 2.794
   3星：P(medium)=51.5%, P(high)=44.2%   → 加权 2.420
   4星：P(medium)=61.3%, P(low)=25.2%    → 加权 1.885
   5星：P(low)=55.1%, P(medium)=35.7%    → 加权 1.549
"""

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
    parser = argparse.ArgumentParser(description="Cluster extracted review keywords by taxonomy.")
    parser.add_argument("--category", default="generic", help="taxonomy category module name, default: generic")
    parser.add_argument("--input", type=Path, default=INPUT_CSV, help="input semantic keyword CSV path")
    parser.add_argument("--output", type=Path, default=OUTPUT_JSON, help="output aggregate JSON path")
    parser.add_argument(
        "--pending-output",
        type=Path,
        default=PROJECT_ROOT / "pending_review.json",
        help="pending review JSON path for newly created clusters",
    )
    return parser.parse_args()


def load_canonical_keywords(category: str) -> dict[str, list[str]]:
    """Load optional category-specific keyword normalization rules."""
    safe_category = category.strip().replace("-", "_") or "generic"
    module = import_module(f"taxonomy.{safe_category}")
    rules = getattr(module, "CANONICAL_KEYWORDS", {})
    return rules if isinstance(rules, dict) else {}


def read_rows(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def split_semicolon(text: str) -> list[str]:
    return [x.strip() for x in (text or "").split("；") if x.strip()]


def split_semicolon_keep_empty(text: str) -> list[str]:
    return [x.strip() for x in (text or "").split("；")]


def normalize_keyword(keyword: str) -> str:
    """Normalize verbose LLM phrases to stable business-readable keywords."""
    kw = keyword.strip()
    kwl = kw.lower()
    for canonical, patterns in CANONICAL_KEYWORDS.items():
        if any(pattern.lower() in kwl for pattern in patterns):
            return canonical
    return kw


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


def parse_attributes(text: str) -> list[dict[str, str]]:
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    attrs: list[dict[str, str]] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        attr_type = str(item.get("type") or "").strip()
        attr_value = str(item.get("value") or "").strip()
        if attr_type and attr_value:
            attrs.append({"type": attr_type, "value": attr_value})
    return attrs


def severity_from_text(text: str) -> float:
    return SEVERITY_SCORE.get((text or "").strip().lower(), 2.0)


def dissatisfaction(star: int) -> float:
    """星级 → 校准后不满意度得分。基于 4769 个关键词对实证。"""
    return CALIBRATED_DISSATISFACTION.get(star, 2.42)


def star_from_row(row: dict) -> int:
    """从 CSV 行提取星级整数，失败返回 3"""
    try:
        return int(float(row.get("星级", "3").strip()))
    except (ValueError, TypeError):
        return 3


def _match_domain(keyword: str) -> str | None:
    kwl = keyword.lower()
    for domain, patterns in PROBLEM_DOMAINS.items():
        if any(p.lower() in kwl for p in patterns):
            return domain
    return None


def _build_domain_clusters(
    problem_items: list[dict],
    rows: list[dict],
) -> tuple[list[dict], dict[str, str], list[dict], list[dict]]:
    """用 PROBLEM_DOMAINS taxonomy 直接将问题样本分组为标准问题簇。

    Returns:
        standard_clusters, keyword_to_cluster, review_cluster_map, unmatched_keywords
    """
    min_per_cluster = 2 if len(problem_items) >= 30 else 1
    domain_items: dict[str, list[dict]] = defaultdict(list)
    other_items: list[dict] = []

    for p in problem_items:
        domain = _match_domain(p["keyword"])
        if domain:
            domain_items[domain].append(p)
        else:
            other_items.append(p)

    for domain in list(domain_items.keys()):
        if len(domain_items[domain]) < min_per_cluster:
            other_items.extend(domain_items.pop(domain))

    standard_clusters = []
    domain_list = sorted(domain_items.keys(), key=lambda d: -len(domain_items[d]))
    cluster_id = 0

    for domain in domain_list:
        items = domain_items[domain]
        cluster_name = CLUSTER_LABELS.get(domain, domain)
        reviews = set(p["review_index"] for p in items)

        dissat_scores = [dissatisfaction(p["star"]) for p in items]
        avg_sev = sum(dissat_scores) / len(dissat_scores)
        priority = round(len(reviews) * avg_sev, 2)
        kw_counter = Counter(p["keyword"] for p in items)
        top_kws = kw_counter.most_common(10)
        reps = list(dict.fromkeys(p["evidence"] for p in items if p["evidence"]))[:3]

        standard_clusters.append({
            "cluster_id": cluster_id,
            "cluster_name": cluster_name,
            "domain": domain,
            "description": "",
            "total_reviews": len(reviews),
            "problem_count": len(items),
            "severity_score": round(avg_sev, 3),
            "priority_score": priority,
            "top_keywords": top_kws,
            "representative_evidence": reps,
            "product_action": "",
        })
        cluster_id += 1

    if other_items:
        cluster_name = DEFAULT_CLUSTER
        reviews = set(p["review_index"] for p in other_items)
        dissat_scores = [dissatisfaction(p["star"]) for p in other_items]
        avg_sev = sum(dissat_scores) / len(dissat_scores)
        priority = round(len(reviews) * avg_sev, 2)
        kw_counter = Counter(p["keyword"] for p in other_items)
        top_kws = kw_counter.most_common(10)
        reps = list(dict.fromkeys(p["evidence"] for p in other_items if p["evidence"]))[:3]

        standard_clusters.append({
            "cluster_id": cluster_id,
            "cluster_name": cluster_name,
            "domain": "_other",
            "description": "未匹配已有 taxonomy domain 的问题",
            "total_reviews": len(reviews),
            "problem_count": len(other_items),
            "severity_score": round(avg_sev, 3),
            "priority_score": priority,
            "top_keywords": top_kws,
            "representative_evidence": reps,
            "product_action": "",
        })

    standard_clusters.sort(key=lambda x: x["priority_score"], reverse=True)

    keyword_to_cluster: dict[str, str] = {}
    for domain, items in domain_items.items():
        cn = CLUSTER_LABELS.get(domain, domain)
        for p in items:
            if p["keyword"] not in keyword_to_cluster:
                keyword_to_cluster[p["keyword"]] = cn
    for p in other_items:
        if p["keyword"] not in keyword_to_cluster:
            keyword_to_cluster[p["keyword"]] = DEFAULT_CLUSTER

    unmatched_keywords = build_unmatched_keywords(other_items)

    review_cluster_map: list[dict] = []
    for ridx in range(len(rows)):
        cids = set()
        cnames = set()
        for p in problem_items:
            if p["review_index"] == ridx:
                domain = _match_domain(p["keyword"])
                if domain and domain in domain_items:
                    cn = CLUSTER_LABELS.get(domain, domain)
                    for sc in standard_clusters:
                        if sc["cluster_name"] == cn:
                            cids.add(sc["cluster_id"])
                            cnames.add(cn)
                            break
                else:
                    cnames.add(DEFAULT_CLUSTER)
        review_cluster_map.append({
            "row_index": ridx,
            "cluster_ids": sorted(cids) if cids else [],
            "cluster_names": sorted(cnames) if not (len(cnames) == 1 and DEFAULT_CLUSTER in cnames and len(standard_clusters) > 1) else sorted(cnames),
        })

    return standard_clusters, keyword_to_cluster, review_cluster_map, unmatched_keywords


def build_unmatched_keywords(other_items: list[dict]) -> list[dict]:
    """Aggregate keywords not matched by current taxonomy for manual review."""
    grouped: dict[str, dict] = {}
    for item in other_items:
        keyword = item["keyword"]
        if keyword not in grouped:
            grouped[keyword] = {
                "keyword": keyword,
                "count": 0,
                "stars": [],
                "evidence": [],
            }
        entry = grouped[keyword]
        entry["count"] += 1
        entry["stars"].append(item["star"])
        if item.get("evidence") and item["evidence"] not in entry["evidence"]:
            entry["evidence"].append(item["evidence"])

    result = []
    for entry in grouped.values():
        stars = entry["stars"]
        result.append({
            "keyword": entry["keyword"],
            "count": entry["count"],
            "avg_star": round(sum(stars) / len(stars), 2) if stars else None,
            "stars": stars[:20],
            "evidence": entry["evidence"][:5],
        })
    return sorted(result, key=lambda x: (-x["count"], x["keyword"]))


def build_problem_items(rows: list[dict[str, str]]) -> list[dict]:
    """Split extracted review rows into keyword-level problem samples."""
    problem_items: list[dict] = []
    for ridx, row in enumerate(rows):
        kws = split_semicolon(row.get("语义关键词", ""))
        evds = split_semicolon_keep_empty(row.get("证据原文", ""))
        severities = split_semicolon_keep_empty(row.get("严重度", ""))
        attrs_list = split_semicolon_keep_empty(row.get("语义属性", ""))
        star_val = star_from_row(row)

        for i, kw in enumerate(kws):
            if not kw:
                continue
            evd = evds[i] if i < len(evds) else ""
            severity = severities[i] if i < len(severities) else "medium"
            attrs = parse_attributes(attrs_list[i]) if i < len(attrs_list) else []
            canonical_kw = normalize_keyword(kw)
            problem_items.append({
                "problem_id": len(problem_items),
                "review_index": ridx,
                "keyword": canonical_kw,
                "raw_keyword": kw,
                "evidence": evd,
                "star": star_val,
                "severity": severity,
                "severity_score": severity_from_text(severity),
                "attributes": attrs,
            })
    return problem_items


def build_keyword_stats(problem_items: list[dict]) -> list[dict]:
    """Aggregate keyword stats without hard frequency filtering, then soft-cap top K."""
    grouped: dict[str, dict] = {}
    for item in problem_items:
        keyword = item["keyword"]
        if keyword not in grouped:
            grouped[keyword] = {
                "keyword": keyword,
                "count": 0,
                "severity_scores": [],
                "evidence_samples": [],
                "raw_variants": Counter(),
                "attributes": [],
            }
        entry = grouped[keyword]
        entry["count"] += 1
        entry["severity_scores"].append(item.get("severity_score", 2.0))
        if item.get("evidence") and item["evidence"] not in entry["evidence_samples"]:
            entry["evidence_samples"].append(item["evidence"])
        entry["raw_variants"][item.get("raw_keyword") or keyword] += 1
        entry["attributes"].extend(item.get("attributes", []))

    stats = []
    for entry in grouped.values():
        scores = entry["severity_scores"]
        attr_counter = Counter(
            f"{a.get('type')}={a.get('value')}"
            for a in entry["attributes"]
            if a.get("type") and a.get("value")
        )
        stats.append({
            "keyword": entry["keyword"],
            "count": entry["count"],
            "avg_severity_score": round(sum(scores) / len(scores), 2) if scores else 2.0,
            "evidence_samples": entry["evidence_samples"][:2],
            "raw_variants": [kw for kw, _ in entry["raw_variants"].most_common(8)],
            "top_attributes": attr_counter.most_common(10),
        })

    stats.sort(key=lambda x: (-x["count"], x["keyword"]))
    total = len(stats)
    truncated = stats[:TOP_KEYWORDS_FOR_MERGE]
    if total > TOP_KEYWORDS_FOR_MERGE:
        tail_count = truncated[-1]["count"] if truncated else 0
        print(f"关键词总数 {total}，软截断至 top {TOP_KEYWORDS_FOR_MERGE}（末位频次={tail_count}）")
        if tail_count > 1:
            print(f"  ⚠ 截断位频次={tail_count} > 1，建议提高 TOP_KEYWORDS_FOR_MERGE")
    return truncated


CLUSTER_MERGE_SYSTEM = """你是一位专业的消费品用户体验分析师，擅长从用户反馈中归纳产品问题。

你将收到一份关键词统计表（关键词、频次、证据片段、属性分布），需要将语义相近的关键词归并为标准问题簇。

关键词已经过初步归一化处理（中文、去程度词、去码号并保留属性），但仍可能存在少量同义变体，请在归并时识别并合并它们。

## 已确认的簇名（优先复用）
{confirmed_clusters}

## 归并规则

### 通用拆解原则
1. 每个簇必须代表同一种产品问题或信息问题，不能把不同根因混成一个大类。
2. 先判断问题方向和根因，再判断是否只是属性不同。
3. 尺码、颜色、部位、场景、使用阶段、程度等属性用于下钻分析，不要因为属性不同就拆簇。
4. 如果属性差异代表不同根因，可以拆簇，例如“尺码系统性偏小”和“尺码表推荐不准”必须分开。

### 优先级规则
1. 优先将关键词归入已确认簇名，不要为已有簇创建新名称。
2. 只有确实找不到匹配簇时，才创建新簇名。
3. 新簇名要求：中文、4-12个字、描述性，避免“质量问题”“体验差”等泛词。

### 归并逻辑
- 同义变体合并：尺码偏小 / 尺寸偏小 / 码数偏小 → 同一簇。
- 去程度词：尺码严重偏小 → 归入“尺码系统性偏小”。
- 去码号：XL码偏小 → 归入“尺码系统性偏小”，码号保留在属性或证据中。
- 区分方向 vs 标注：版型偏小（产品问题）vs 尺码表不准（信息问题）→ 不同簇。
- 区分部位：腿口问题 vs 腰口问题 → 不同簇。
- 发货错误/标签错误/包装错误/批次品控 → 单独成簇，不能混入产品版型问题。

### 低频词处理
- 传入关键词无硬性频次过滤，包含低频变体。
- 低频词（频次 1-2）若与高频词语义相同 → 合并进对应簇，累加频次。
- 低频词若语义独立且总归并后频次 < 5 → 放入 unmatched_keywords。
- 不允许为低频词单独创建新簇。

### 不允许的操作
- 不允许一个关键词归入多个簇。
- 不允许簇名与已确认簇名相似但不同。
- 不允许仅因为尺码/颜色/场景不同就拆成多个问题簇。

## 输出格式（严格 JSON，不要有任何多余内容）
{
  "clusters": [
    {
      "cluster_name": "已确认或新创建的簇名",
      "is_new": false,
      "included_keywords": ["关键词1", "关键词2"],
      "merged_variants": {"主词": ["变体1", "变体2"]},
      "root_cause": "一句话描述产品根因",
      "product_action": "一句话描述建议的产品动作"
    }
  ],
  "unmatched_keywords": ["真正无法归类或频次过低的关键词"]
}"""


CLUSTER_MERGE_HUMAN = """请对以下 {keyword_count} 个关键词进行语义归并：

{keyword_table}

注意：
- 已确认簇共 {confirmed_count} 个，请优先复用。
- 关键词按频次降序排列，低频词在列表末尾。
- 低频词（频次1-2）大概率是高频词的同义变体，请优先尝试合并而非放入 unmatched。
- 属性分布只用于判断下钻条件和根因，不要直接把属性写进簇名。
"""


def _format_keyword_table(keyword_stats: list[dict]) -> str:
    lines = []
    for ks in keyword_stats:
        evidence = " | ".join(ks.get("evidence_samples", []))[:180]
        raw_variants = " / ".join(ks.get("raw_variants", [])[:5])
        attrs = " / ".join(f"{k}:{v}" for k, v in ks.get("top_attributes", [])[:5])
        lines.append(
            f"- {ks['keyword']}（频次={ks['count']}, 均严重度={ks['avg_severity_score']}）\n"
            f"  原始变体: {raw_variants}\n"
            f"  属性: {attrs}\n"
            f"  证据: {evidence}"
        )
    return "\n".join(lines)


async def merge_clusters_with_pro(
    client: AsyncOpenAI,
    model: str,
    keyword_stats: list[dict],
    problem_items: list[dict],
    confirmed_path: Path,
    pending_path: Path,
) -> tuple[list[dict], dict[str, str], list[dict], list[dict]]:
    """Use DeepSeek Pro to semantically merge keyword stats into stable clusters."""
    confirmed = load_confirmed_clusters(confirmed_path)
    confirmed_names = {str(c.get("name", "")).strip() for c in confirmed if c.get("name")}
    system = CLUSTER_MERGE_SYSTEM.replace(
        "{confirmed_clusters}",
        get_cluster_names_for_prompt(confirmed) or "（无，请自由创建，但保持簇名清晰稳定）",
    )
    human = CLUSTER_MERGE_HUMAN.format(
        keyword_count=len(keyword_stats),
        keyword_table=_format_keyword_table(keyword_stats),
        confirmed_count=len(confirmed),
    )

    merge_timeout = int(os.environ.get("DEEPSEEK_MERGE_TIMEOUT_SEC", MERGE_TIMEOUT_SEC))
    resp = await asyncio.wait_for(
        client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": human},
            ],
            temperature=0,
            max_tokens=8000,
        ),
        timeout=merge_timeout,
    )
    raw_content = resp.choices[0].message.content or ""
    parsed = extract_json(raw_content)
    clusters_in = parsed.get("clusters", []) if isinstance(parsed, dict) else []
    unmatched_raw = parsed.get("unmatched_keywords", []) if isinstance(parsed, dict) else []
    if not isinstance(clusters_in, list) or not clusters_in:
        debug_path = PROJECT_ROOT / "output" / "last_cluster_merge_response.txt"
        debug_path.parent.mkdir(parents=True, exist_ok=True)
        debug_path.write_text(raw_content, encoding="utf-8")
        raise RuntimeError("Pro 归并未返回 clusters")

    kw_stat = {ks["keyword"]: ks for ks in keyword_stats}
    kw_to_items: dict[str, list[dict]] = defaultdict(list)
    for item in problem_items:
        if item["keyword"] in kw_stat:
            kw_to_items[item["keyword"]].append(item)

    assigned: set[str] = set()
    standard_clusters: list[dict] = []
    keyword_to_cluster: dict[str, str] = {}
    new_clusters: list[dict] = []

    for cluster_id, c in enumerate(clusters_in):
        if not isinstance(c, dict):
            continue
        cluster_name = str(c.get("cluster_name") or "").strip()
        if not cluster_name:
            continue

        included = [str(x).strip() for x in c.get("included_keywords", []) if str(x).strip()]
        merged_variants = c.get("merged_variants", {}) if isinstance(c.get("merged_variants"), dict) else {}
        all_keywords = list(dict.fromkeys(included))
        for variants in merged_variants.values():
            if isinstance(variants, list):
                for variant in variants:
                    variant = str(variant).strip()
                    if variant and variant not in all_keywords:
                        all_keywords.append(variant)
        all_keywords = [kw for kw in all_keywords if kw in kw_stat and kw not in assigned]
        if not all_keywords:
            continue

        items = [item for kw in all_keywords for item in kw_to_items.get(kw, [])]
        reviews = {item["review_index"] for item in items}
        severity_values = [item.get("severity_score", 2.0) for item in items]
        avg_sev = sum(severity_values) / len(severity_values) if severity_values else 2.0
        priority = round(len(reviews) * avg_sev, 2)
        kw_counter = Counter(item["keyword"] for item in items)
        top_kws = kw_counter.most_common(10)
        reps = list(dict.fromkeys(item["evidence"] for item in items if item.get("evidence")))[:3]
        attr_counter = Counter(
            f"{a.get('type')}={a.get('value')}"
            for item in items
            for a in item.get("attributes", [])
            if a.get("type") and a.get("value")
        )

        is_new = bool(c.get("is_new", False)) and cluster_name not in confirmed_names
        if is_new and len(items) < MIN_NEW_CLUSTER_PROBLEM_COUNT:
            # 工程兜底：冷启动时模型可能把低频独立词也建成新簇。
            # 低于阈值的新簇不进入排行/审核库，留在 unmatched 供后续累计观察。
            continue

        cluster = {
            "cluster_id": cluster_id,
            "cluster_name": cluster_name,
            "domain": "llm_semantic_merge",
            "description": c.get("root_cause", ""),
            "total_reviews": len(reviews),
            "problem_count": len(items),
            "severity_score": round(avg_sev, 3),
            "priority_score": priority,
            "top_keywords": top_kws,
            "representative_evidence": reps,
            "root_cause": c.get("root_cause", ""),
            "product_action": c.get("product_action", ""),
            "is_new": is_new,
            "included_keywords": all_keywords,
            "merged_variants": merged_variants,
            "top_attributes": attr_counter.most_common(10),
        }
        standard_clusters.append(cluster)
        if is_new:
            new_clusters.append({
                "cluster_name": cluster_name,
                "root_cause": cluster.get("root_cause", ""),
                "product_action": cluster.get("product_action", ""),
                "sample_keywords": [kw for kw, _ in top_kws[:5]],
                "evidence_samples": reps,
            })
        for kw in all_keywords:
            assigned.add(kw)
            keyword_to_cluster[kw] = cluster_name

    standard_clusters.sort(key=lambda x: x["priority_score"], reverse=True)
    for new_id, cluster in enumerate(standard_clusters):
        old_name = cluster["cluster_name"]
        cluster["cluster_id"] = new_id
        for kw, name in list(keyword_to_cluster.items()):
            if name == old_name:
                keyword_to_cluster[kw] = cluster["cluster_name"]

    if new_clusters:
        save_pending_clusters(new_clusters, pending_path)

    unmatched_names = [str(x).strip() for x in unmatched_raw if str(x).strip()]
    unassigned = [ks["keyword"] for ks in keyword_stats if ks["keyword"] not in assigned]
    unmatched_set = set(unmatched_names + unassigned)
    unmatched_items = [item for item in problem_items if item["keyword"] in unmatched_set]
    unmatched_keywords = build_unmatched_keywords(unmatched_items)

    review_cluster_map = build_review_cluster_map(problem_items, standard_clusters, keyword_to_cluster)
    return standard_clusters, keyword_to_cluster, review_cluster_map, unmatched_keywords


def build_review_cluster_map(
    problem_items: list[dict],
    standard_clusters: list[dict],
    keyword_to_cluster: dict[str, str],
) -> list[dict]:
    cluster_name_to_id = {c["cluster_name"]: c["cluster_id"] for c in standard_clusters}
    max_row = max((p["review_index"] for p in problem_items), default=-1)
    result = []
    for ridx in range(max_row + 1):
        names = set()
        ids = set()
        for p in problem_items:
            if p["review_index"] != ridx:
                continue
            name = keyword_to_cluster.get(p["keyword"])
            if name:
                names.add(name)
                if name in cluster_name_to_id:
                    ids.add(cluster_name_to_id[name])
        result.append({
            "row_index": ridx,
            "cluster_ids": sorted(ids),
            "cluster_names": sorted(names),
        })
    return result


ACTIONS_CHUNK_SIZE = 8
ACTIONS_TIMEOUT = 120


async def _single_action(
    client: AsyncOpenAI,
    model: str,
    cluster: dict,
) -> str:
    """为单个簇生成产品建议的 fallback。"""
    prompt = f"""你是产品开发专家。为一个标准问题簇生成一条不超过 30 字的可执行产品改进建议。

输出 JSON:
{{"product_action": "具体改进建议"}}

问题簇: {cluster["cluster_name"]}（{cluster["total_reviews"]}条评论，{cluster["problem_count"]}个问题）
Top 关键词: {[k for k, _ in cluster.get("top_keywords", [])[:5]]}
证据: {cluster.get("representative_evidence", [])[:2]}
"""
    try:
        resp = await asyncio.wait_for(
            client.chat.completions.create(
                model=model, messages=[
                    {"role": "system", "content": "只输出 JSON。"},
                    {"role": "user", "content": prompt},
                ], temperature=0, max_tokens=200,
            ), timeout=60)
        parsed = extract_json(resp.choices[0].message.content or "")
        return str(parsed.get("product_action", "")).strip() if isinstance(parsed, dict) else ""
    except Exception:
        return ""


async def generate_cluster_actions(
    client: AsyncOpenAI,
    model: str,
    clusters: list[dict],
) -> dict[int, str]:
    """分批 LLM 调用为所有标准问题簇生成产品开发建议。失败逐簇 fallback。"""
    if not clusters:
        return {}

    all_actions: dict[int, str] = {}

    for start in range(0, len(clusters), ACTIONS_CHUNK_SIZE):
        chunk = clusters[start : start + ACTIONS_CHUNK_SIZE]
        chunk_data = []
        for c in chunk:
            chunk_data.append({
                "cluster_id": c["cluster_id"],
                "cluster_name": c["cluster_name"],
                "review_count": c["total_reviews"],
                "problem_count": c["problem_count"],
                "priority_score": c["priority_score"],
                "severity_score": c["severity_score"],
                "top_keywords": [k for k, _ in c.get("top_keywords", [])[:5]],
                "representative_evidence": c.get("representative_evidence", [])[:2],
            })

        prompt = f"""你是产品开发分析师。为每个标准问题簇输出一条可执行的产品改进建议。

输出 JSON:
{{"actions": [{{"cluster_id": 0, "product_action": "不超过 30 字的具体改进建议"}}]}}

product_action: 工艺/结构/材质/品控改进方案，可直接执行。

问题簇:
{json.dumps(chunk_data, ensure_ascii=False, indent=2)}
"""
        batch_ok = False
        for attempt in range(1, 4):
            try:
                resp = await asyncio.wait_for(
                    client.chat.completions.create(
                        model=model, messages=[
                            {"role": "system", "content": "只输出 JSON。"},
                            {"role": "user", "content": prompt},
                        ], temperature=0, max_tokens=2000,
                    ), timeout=ACTIONS_TIMEOUT)
                parsed = extract_json(resp.choices[0].message.content or "")
                actions = parsed.get("actions", []) if isinstance(parsed, dict) else []
                if actions:
                    for a in actions:
                        if isinstance(a, dict) and a.get("cluster_id") is not None:
                            all_actions[a["cluster_id"]] = str(a.get("product_action", "")).strip()
                    batch_ok = True
                    break
            except Exception:
                if attempt < 3:
                    await asyncio.sleep(1.5 * attempt)

        if not batch_ok:
            print(f"  ⚠ 批次 (cluster #{chunk[0]['cluster_id']}-#{chunk[-1]['cluster_id']}) 失败，逐簇回退 ...", flush=True)
            for c in chunk:
                action = await _single_action(client, model, c)
                if action:
                    all_actions[c["cluster_id"]] = action

    return all_actions


async def main() -> None:
    global CATEGORY, PROBLEM_DOMAINS, CLUSTER_LABELS, DEFAULT_CLUSTER, CANONICAL_KEYWORDS

    args = parse_args()
    CATEGORY = args.category
    PROBLEM_DOMAINS, CLUSTER_LABELS, DEFAULT_CLUSTER = load_taxonomy(CATEGORY)
    CANONICAL_KEYWORDS = load_canonical_keywords(CATEGORY)

    _load_env()
    api_key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        raise RuntimeError("DEEPSEEK_API_KEY 未配置")
    base_url = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    agg_model = os.environ.get("DEEPSEEK_AGG_MODEL") or os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-pro")
    fallback_model = os.environ.get("DEEPSEEK_MODEL", agg_model)

    input_csv = args.input
    output_json = args.output

    rows = read_rows(input_csv)
    print(f"读取 {len(rows)} 条已提取评论: {input_csv}")

    # ============================================================
    # Step 1: 拆问题样本（keyword + evidence + severity + attributes）
    # ============================================================
    problem_items = build_problem_items(rows)

    print(f"问题级样本: {len(problem_items)} 个 (来自 {len(rows)} 条评论)")

    if not problem_items:
        print("无问题样本，跳过。")
        return

    # ============================================================
    # Step 2: 关键词统计（无硬过滤，top 300 软截断）
    # ============================================================
    keyword_stats = build_keyword_stats(problem_items)
    print(f"关键词统计: {len(keyword_stats)} 个进入 Pro 语义归并")

    # ============================================================
    # Step 3: DeepSeek Pro 语义归并；失败则 taxonomy 兜底
    # ============================================================
    client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=120)
    used_merge_mode = "llm_semantic_merge"
    try:
        print(f"DeepSeek Pro 语义归并 ... model={agg_model}", flush=True)
        standard_clusters, keyword_to_cluster, review_cluster_map, unmatched_keywords = await merge_clusters_with_pro(
            client=client,
            model=agg_model,
            keyword_stats=keyword_stats,
            problem_items=problem_items,
            confirmed_path=PROJECT_ROOT / "confirmed_clusters.json",
            pending_path=args.pending_output,
        )
        new_count = sum(1 for sc in standard_clusters if sc.get("is_new"))
        print(f"标准问题簇: {len(standard_clusters)} 个 (Pro 语义归并，新簇 {new_count} 个)")
        if new_count:
            print(f"  ⚠ 新簇已写入: {args.pending_output}")
        print(f"未匹配关键词: {len(unmatched_keywords)} 个")
    except Exception as err:
        used_merge_mode = "taxonomy_fallback"
        print(f"  ⚠ Pro 语义归并失败，回退 taxonomy 分组: {err}", flush=True)
        standard_clusters, keyword_to_cluster, review_cluster_map, unmatched_keywords = _build_domain_clusters(
            problem_items, rows
        )
        print("LLM 产品开发建议 ...", flush=True)
        actions = await generate_cluster_actions(client, fallback_model, standard_clusters)
        for sc in standard_clusters:
            sc["product_action"] = actions.get(sc["cluster_id"], "")
        print(f"  动作覆盖: {sum(1 for sc in standard_clusters if sc['product_action'])}/{len(standard_clusters)}", flush=True)

    # ============================================================
    # Step 4: 关键词词频
    # ============================================================
    keyword_freq: list[tuple[str, int]] = []
    kw_counter = Counter(p["keyword"] for p in problem_items)
    for kw, cnt in kw_counter.most_common():
        keyword_freq.append([kw, cnt])

    # ============================================================
    # Step 5: 输出 JSON
    # ============================================================
    result = {
        "version": VERSION,
        "taxonomy_category": CATEGORY,
        "taxonomy_domain_count": len(PROBLEM_DOMAINS),
        "canonical_keyword_rule_count": len(CANONICAL_KEYWORDS),
        "merge_mode": used_merge_mode,
        "keyword_stats_top_k": TOP_KEYWORDS_FOR_MERGE,
        "input_file": str(input_csv),
        "rows": len(rows),
        "problem_items": len(problem_items),
        "standard_clusters": standard_clusters,
        "merged_clusters": standard_clusters,
        "keyword_to_std_cluster": keyword_to_cluster,
        "keyword_freq": keyword_freq,
        "keyword_stats": keyword_stats,
        "unmatched_keywords": unmatched_keywords,
        "review_std_cluster_map": review_cluster_map,
        "severity_note": "严重度系数 = Σ(问题出现次数 × CALIBRATED_DISSATISFACTION(星级)) / 总问题出现次数。基于 4769 个关键词对实证概率校准(非简单6-star线性): 低星惩罚下修, 高星惩罚上修。",
        "priority_note": "优先级分 = 涉及评论数(去重) × 严重度系数",
        "clustering_note": f"v0.7.0: Flash 逐条提取标准关键词和属性；Python 统计 top {TOP_KEYWORDS_FOR_MERGE} 关键词；DeepSeek Pro 读取 confirmed_clusters.json 做语义归并，新簇写入 pending_review.json。Pro 失败时回退 taxonomy ({CATEGORY})。",
    }

    output_json.parent.mkdir(parents=True, exist_ok=True)
    with open(output_json, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(f"完成: {output_json}")
    print(f"  版本: {VERSION}")
    print(f"  问题样本: {len(problem_items)}")
    print(f"  标准问题簇: {len(standard_clusters)}")
    print(f"  未匹配关键词: {len(unmatched_keywords)}")
    print(f"  关键词→簇覆盖率: {len(keyword_to_cluster)}/{len(keyword_freq)}")


if __name__ == "__main__":
    asyncio.run(main())
