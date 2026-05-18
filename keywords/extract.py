"""语义关键词提取（轻量版）

读取 CSV -> 按 batch 调用 DeepSeek -> 生成带语义关键词的 CSV。

输出新增列：
- 语义关键词
- 证据原文
- 严重度
- 语义属性

用法：
    cd keywords/
    python extract.py
"""

from __future__ import annotations

import asyncio
import argparse
import csv
import json
import os
import re
from pathlib import Path

from openai import AsyncOpenAI

from cluster_manager import get_keyword_reference_for_prompt, load_confirmed_clusters

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_CSV = PROJECT_ROOT / "output" / "20260511_女士内裤_reviews_5551.csv"
OUTPUT_CSV = PROJECT_ROOT / "output" / "20260511_女士内裤_reviews_5551_语义关键词.csv"
PROMPT_FILE = Path(__file__).resolve().parent / "prompt.md"

BATCH_SIZE = 5
BATCH_CONCURRENCY = 20
REQUEST_TIMEOUT_SEC = 90
MAX_RETRIES = 3


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Extract semantic keywords from review CSV.")
    parser.add_argument("--input", type=Path, default=INPUT_CSV, help="input review CSV path")
    parser.add_argument("--output", type=Path, default=OUTPUT_CSV, help="output semantic CSV path")
    parser.add_argument("--limit", type=int, default=0, help="only process first N reviews for smoke tests")
    return parser.parse_args()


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


def read_reviews(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def format_review(row: dict[str, str], index: int) -> str:
    title = (row.get("标题") or "").strip()
    content_en = (row.get("内容") or "").strip()
    translation_zh = (row.get("内容(翻译)") or "").strip()
    rating = (row.get("星级") or "").strip()

    parts = [f"Review {index}: rating={rating}/5"]
    if title:
        parts.append(f"  title: {title}")
    parts.append(f"  [ENGLISH CONTENT] {content_en}")
    if translation_zh and translation_zh != content_en:
        parts.append(f"  [CHINESE TRANSLATION] {translation_zh}")
    return "\n".join(parts)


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

    m = re.search(r"\[.*\]", s, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass

    return []


def fallback_item(review_index: int) -> dict:
    return {"review_index": review_index, "semantic_keywords": []}


def normalize_attributes(value) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    attrs: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        attr_type = str(item.get("type") or "").strip()
        attr_value = str(item.get("value") or "").strip()
        if attr_type and attr_value:
            attrs.append({"type": attr_type, "value": attr_value})
    return attrs


def normalize_batch_result(parsed, actual_size: int, batch_rows: list[dict[str, str]] | None = None) -> list[dict]:
    if not isinstance(parsed, list):
        return [fallback_item(i) for i in range(actual_size)]

    normalized = []
    for i in range(actual_size):
        matched = next((x for x in parsed if x.get("review_index") == i), None)
        if not isinstance(matched, dict):
            normalized.append(fallback_item(i))
            continue

        english_content = ((batch_rows or [{}])[i].get("内容") or "").strip() if batch_rows else ""

        sk = matched.get("semantic_keywords")
        if not isinstance(sk, list):
            sk = []

        cleaned = []
        for item in sk:
            if not isinstance(item, dict):
                continue
            keyword = str(item.get("keyword") or "").strip()
            evidence = str(item.get("evidence_quote") or "").strip()
            severity = str(item.get("severity") or "").strip().lower()
            attributes = normalize_attributes(item.get("attributes"))
            if severity not in {"low", "medium", "high", "critical"}:
                severity = "medium"
            if keyword:
                # evidence must be a substring of English content
                if evidence and english_content and evidence not in english_content:
                    evidence = ""
                cleaned.append(
                    {
                        "keyword": keyword,
                        "evidence_quote": evidence,
                        "severity": severity,
                        "attributes": attributes,
                    }
                )

        normalized.append({"review_index": i, "semantic_keywords": cleaned})

    return normalized


async def main() -> None:
    args = parse_args()
    _load_env()

    api_key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        raise RuntimeError("DEEPSEEK_API_KEY 未配置")

    base_url = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    model = os.environ.get("DEEPSEEK_EXTRACT_MODEL") or os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-flash")

    input_csv = args.input
    output_csv = args.output
    rows = read_reviews(input_csv)
    if args.limit > 0:
        rows = rows[: args.limit]
    confirmed = load_confirmed_clusters(PROJECT_ROOT / "confirmed_clusters.json")
    keyword_reference = get_keyword_reference_for_prompt(confirmed)
    prompt_template = PROMPT_FILE.read_text(encoding="utf-8").replace(
        "{keyword_reference}", keyword_reference or "（冷启动暂无参考词库，请按规则创建标准中文关键词）"
    )

    print(f"读取 {len(rows)} 条评论: {input_csv}")
    client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=120)

    total_batches = (len(rows) + BATCH_SIZE - 1) // BATCH_SIZE
    all_results: list[dict] = []

    async def call_batch(batch_rows: list[dict[str, str]]) -> list[dict]:
        actual_size_local = len(batch_rows)
        reviews_text_local = "\n\n".join(
            format_review(r, i) for i, r in enumerate(batch_rows)
        )
        prompt_local = prompt_template.replace("{batch_size}", str(actual_size_local)).replace(
            "{reviews_text}", reviews_text_local
        )

        last_err: Exception | None = None
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                resp_local = await asyncio.wait_for(
                    client.chat.completions.create(
                        model=model,
                        messages=[
                            {"role": "system", "content": prompt_local},
                            {
                                "role": "user",
                                "content": f"Analyze these {actual_size_local} reviews and return a JSON array with exactly {actual_size_local} objects.",
                            },
                        ],
                        temperature=0,
                        max_tokens=2500,
                    ),
                    timeout=REQUEST_TIMEOUT_SEC,
                )
                content_local = resp_local.choices[0].message.content or ""
                parsed_local = extract_json(content_local)
                return normalize_batch_result(parsed_local, actual_size_local, batch_rows)
            except Exception as err:
                last_err = err
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(1.5 * attempt)

        raise RuntimeError(f"batch call failed after retries: {last_err}")

    semaphore = asyncio.Semaphore(BATCH_CONCURRENCY)

    async def process_one_batch(batch_num: int, batch: list[dict[str, str]]) -> tuple[int, list[dict]]:
        actual_size = len(batch)
        async with semaphore:
            print(f"  Batch {batch_num}/{total_batches}: {actual_size} 条 ...", end=" ", flush=True)
            try:
                norm = await call_batch(batch)
                tagged = sum(1 for n in norm if n.get("semantic_keywords"))
                # 整批失效时自动逐条重试
                if tagged == 0 and actual_size > 1:
                    retry_results: list[dict] = []
                    for one in batch:
                        try:
                            rr = await call_batch([one])
                            retry_results.extend(rr)
                        except Exception:
                            retry_results.extend([fallback_item(0)])
                    norm = retry_results
                    tagged = sum(1 for n in norm if n.get("semantic_keywords"))
                    print(f"RETRY ({tagged}/{actual_size} 有关键词)")
                else:
                    print(f"OK ({tagged}/{actual_size} 有关键词)")
                return batch_num, norm
            except Exception as e:
                print(f"ERROR: {e}")
                return batch_num, [fallback_item(i) for i in range(actual_size)]

    tasks: list[asyncio.Task[tuple[int, list[dict]]]] = []
    for batch_start in range(0, len(rows), BATCH_SIZE):
        batch = rows[batch_start : batch_start + BATCH_SIZE]
        batch_num = batch_start // BATCH_SIZE + 1
        tasks.append(asyncio.create_task(process_one_batch(batch_num, batch)))

    batch_results = await asyncio.gather(*tasks)
    batch_results.sort(key=lambda x: x[0])
    for _, norm in batch_results:
        all_results.extend(norm)

    assert len(all_results) == len(rows)

    extra_fields = ["语义关键词", "证据原文", "严重度", "语义属性"]
    fieldnames = [k for k in rows[0].keys() if k not in extra_fields] + extra_fields
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    with open(output_csv, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row, result in zip(rows, all_results):
            sk = result.get("semantic_keywords", [])
            row["语义关键词"] = "；".join(item.get("keyword", "") for item in sk)
            row["证据原文"] = "；".join(item.get("evidence_quote", "") for item in sk)
            row["严重度"] = "；".join(item.get("severity", "") for item in sk)
            row["语义属性"] = "；".join(
                json.dumps(item.get("attributes", []), ensure_ascii=False) for item in sk
            )
            writer.writerow(row)

    keyword_rows = sum(1 for r in all_results if r.get("semantic_keywords"))
    print(f"\n完成: {output_csv}")
    print(f"有语义关键词: {keyword_rows}/{len(rows)} 条")


if __name__ == "__main__":
    asyncio.run(main())
