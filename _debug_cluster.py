import asyncio, os, json, re
from pathlib import Path
from openai import AsyncOpenAI

env_path = Path("keywords/../.env").resolve()
if env_path.exists():
    for line in open(env_path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip())

api_key = os.environ["DEEPSEEK_API_KEY"]
base_url = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
model = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")

sample = ["裤腿口过紧勒腿", "裤腿口勒腿", "裤腿口松紧带无弹性勒大腿", "大腿开口过小勒腿", "大腿缝线无弹性勒大腿"]
kw_text = "\n".join(f"- {k}" for k in sample)
prompt = f"""你是产品评论语义归并专家。请将下面原始语义关键词归并为尽量少的标准问题簇。

要求：
1. 把同义词、近义词合并到同一簇。
2. 簇名称中文、可行动、简洁。
3. 返回 JSON：{{"mapping": [{{"keyword":"...","cluster":"..."}}]}}
4. 输出的 mapping 列表长度必须严格小于输入关键词的数量。

当前关键词列表：
{kw_text}"""

async def test():
    client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=120)
    resp = await client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": "你是严谨的语义归并专家，只输出 JSON。"},
            {"role": "user", "content": prompt},
        ],
        temperature=0.1,
        max_tokens=2000,
    )
    content = resp.choices[0].message.content or ""
    print("=== RAW ===")
    print(repr(content[:500]))
    print("=== END ===")
    print("finish_reason:", resp.choices[0].finish_reason)
    print("usage:", resp.usage)

    if content.strip():
        s = content.strip()
        # Try direct parse
        try:
            parsed = json.loads(s)
            print("Direct parse OK, keys:", list(parsed.keys()) if isinstance(parsed, dict) else "list")
            if isinstance(parsed, dict):
                for k in ["mapping", "mappings", "clusters"]:
                    items = parsed.get(k) or []
                    print(f"  {k}: {len(items)} items")
                    if items:
                        print(f"  First: {items[0]}")
        except json.JSONDecodeError as e:
            print("Direct parse failed:", e)
            m = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", s, re.DOTALL)
            if m:
                print("Found code block:", repr(m.group(1)[:300]))
            else:
                print("No code block found")

asyncio.run(test())
