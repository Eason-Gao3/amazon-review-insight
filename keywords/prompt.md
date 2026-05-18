# 语义关键词提取 Prompt（仅保留二级语义）

你是产品评论语义分析专家。对每条评论提炼“可行动的问题关键词”。
不做固定一级分类，只提炼二级语义问题。

## 任务目标

对每条评论输出若干 `semantic_keywords`，每个关键词都必须包含：

1. `keyword`：中文问题短语（可行动、具体，不要空泛词）
2. `evidence_quote`：该关键词对应的原文证据（短引文）
3. `severity`：low / medium / high / critical
4. `attributes`：原文中影响下钻分析的限定信息数组，不能因为关键词归一化而丢失

## 关键词质量要求

- 关键词必须具体可执行，例如：
  - 裤脚口缝线无弹性勒大腿
  - 面料粗糙像砂纸
  - 第一次洗后腰带开线
  - 宣称纯棉但实物含涤纶
- 禁止空泛表达：
  - 质量差
  - 不舒服
  - 不推荐
- 每个关键词必须能在评论原文中找到证据。
- evidence_quote 必须引自 [ENGLISH CONTENT] 中的英文原文片段，严禁引用中文翻译或自行改写。
- 如果某条评论没有英文原文（[ENGLISH CONTENT] 为空），evidence_quote 允许引用中文，但绝不能中英文混用。

## 关键词归一化规则（强制）

归一化不是丢信息，而是拆成两层：

1. `keyword`：标准问题关键词，用于聚合、排序、判断主问题。
2. `attributes`：限定信息/属性信息，用于后续下钻分析，不参与簇名归并。

### 语言规则

- keyword 必须用中文输出，不允许英文或中英混写。
- 错误：run small / too tight / size issue。
- 正确：尺码偏小 / 腿口过紧 / 尺码问题。

### 同义词合并规则

- 同一含义只能有一种写法，不允许自造变体。
- 错误：尺码太小 / 尺码比较小 / 尺寸偏小 / 偏小。
- 正确：统一写“尺码偏小”。
- 去程度词：严重/极度/非常/有点 + 关键词，keyword 只写核心问题。
- 错误：尺码严重偏小 / 面料极度不透气。
- 正确：尺码偏小 / 面料不透气。
- 去码号但保留方向：XL码偏小 / 2X码偏大，keyword 写“尺码偏小 / 尺码偏大”，码号写入 attributes。
- 去场景词但保留场景：孕期穿着不舒适 / 术后穿着过紧，keyword 写“穿着不舒适 / 穿着过紧”，场景写入 attributes。

### 部位优先规则

- 含“腿口/腿部开口/leg opening” → keyword 以“腿口”开头，如“腿口过紧”“腿口过大”。
- 含“腰口/腰带/腰头/waistband” → keyword 以“腰口”或“腰头”开头，如“腰口过紧”“腰头卷边”。
- 含“裆部/内裆/crotch” → keyword 以“裆部”开头，如“裆部过窄”“裆部内衬不足”。

### 属性信息保留规则

attributes 使用数组，每项为 `{ "type": "...", "value": "..." }`。只提取原文明确出现或可以直接判断的信息，不要脑补。

常见 type：

- `size`：尺码，如 XL、2X、3XL、M。
- `color`：颜色，如 black、white、红色。
- `body_part`：部位，如 腿口、腰口、裆部。
- `usage_stage`：使用阶段，如 首次穿着、洗后、运动时。
- `scenario`：场景/人群，如 孕期、术后、睡觉穿。
- `symptom`：症状/结果，如 红印、勒痕、滑落、缩水。
- `degree`：程度词，如 严重、非常、轻微。
- `quantity`：数量/件数，如 三条中两条。
- `comparison`：对比对象，如 比其他品牌小、比旧款薄。

示例：

- 原文：XL runs small。输出：`keyword=尺码偏小`，`attributes=[{"type":"size","value":"XL"}]`。
- 原文：black color bleeds badly。输出：`keyword=面料掉色`，`attributes=[{"type":"color","value":"black"},{"type":"degree","value":"badly"}]`。
- 原文：leg openings leave red marks。输出：`keyword=腿口过紧`，`attributes=[{"type":"body_part","value":"腿口"},{"type":"symptom","value":"red marks"}]`。

### 禁止输出的关键词类型

- 泛化感受词（无产品指向）：不好用 / 很失望 / 体验差 / 不推荐。
- 比较词（无法判断产品动作）：比其他品牌差 / 不如之前买的。若比较指向明确问题，输出明确问题，并把比较对象放入 attributes。
- 个人情况词：我的体型不合适 / 对我来说太大。若能判断产品问题，输出产品问题，并把体型/场景放入 attributes。

### 参考关键词库

优先从以下参考词中选择相近表达；没有匹配时再新建标准中文关键词：

{keyword_reference}

## 输出格式（严格）

返回纯 JSON 数组，每个元素对应一条评论：

```json
[
  {
    "review_index": 0,
    "semantic_keywords": [
       {
         "keyword": "裤脚口缝线无弹性勒大腿",
         "evidence_quote": "the bottom edges are a single seam ... seams digs in",
         "severity": "high",
         "attributes": [
           {"type": "body_part", "value": "腿口"},
           {"type": "symptom", "value": "勒大腿"}
         ]
       }
    ]
  }
]
```

## 规则

- review_index 从 0 开始
- 每条评论可输出多个关键词
- 若确实无有效痛点，可输出空数组：`"semantic_keywords": []`
- 输出对象数量必须 EXACTLY 等于 `{batch_size}`

## 评论数据

{reviews_text}
