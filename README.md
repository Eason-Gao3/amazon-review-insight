# Amazon Review Product Insight

**当前版本: v0.7.0**

用 Flash 逐条阅读评论，提炼标准问题关键词、证据、严重度和属性；再由 DeepSeek Pro 做语义归并，结合 `confirmed_clusters.json` 保持簇名稳定，最终输出多 Sheet Excel。

## 架构（v0.7.0）

```
输入 CSV
  │
  ▼
【extract.py】           Flash v4, temperature=0
  │                      → 标准问题关键词 + 证据 + 严重度 + 语义属性
  │
  ▼
【cluster.py】           Python 统计关键词频次/严重度/属性（top 300 软截断）
  │                      → DeepSeek Pro 语义归并 → 新簇写入 pending_review.json
  ▼
【export_excel.py】       输出多 Sheet Excel（含属性下钻和版本说明）
```

核心原则：归一化不是丢信息。`keyword` 用于聚合，尺码、颜色、部位、场景、程度等限定信息进入 `语义属性`，用于后续下钻判断。

## 快速开始

```bash
# 1. 安装依赖
pip install openai scikit-learn numpy openpyxl

# 2. 配置 API Key
cp .env.example .env
# 编辑 .env，填入 DEEPSEEK_API_KEY

# 3. 提取语义关键词
python keywords/extract.py

# 4. 聚类 + 归并 + 建议
python keywords/cluster.py --category women_underwear

# 5. 导出 Excel
python keywords/export_excel.py
```

## 输入

任意 CSV，须包含列：`标题` `内容` `星级`（中英文均可）

## 输出

| 文件 | 内容 |
|------|------|
| `*_语义关键词.csv` | 原始列 + 语义关键词 + 证据原文 + 严重度 + 语义属性 |
| `*_语义关键词_聚合.json` | 含 standard_clusters / merged_clusters / keyword_stats / keyword_freq |
| `*_产品洞察_v0.7.0.xlsx` | 4 Sheet（详见下方） |

### Excel Sheet 说明

| Sheet | 内容 |
|-------|------|
| 原始记录_已提炼 | 原始记录 + 关键词/证据/严重度 + 所属标准问题簇 |
| 标准问题簇汇总 | 业务可读的问题维度，含优先级、严重度、属性分布、根因、产品建议 |
| 关键词_主题映射 | 标准化语义关键词 → 所属标准问题簇的明细映射 |
| 版本说明 | v0.7.0 参数说明、严重度权重、计算方法 |

## 效果展示

**1. 标准问题簇汇总（洞察层）**
![标准问题簇汇总](docs/assets/insight-summary.png)

**2. 原始记录提炼（数据层）**
![原始记录提炼](docs/assets/extracted-records.png)

## 簇名审核流程

冷启动时 `confirmed_clusters.json` 可以为空。首次运行后，Pro 新创建的问题簇会写入 `pending_review.json`。

```bash
# 查看待审核新簇
cat pending_review.json

# 全部确认
python keywords/cluster_manager.py confirm --all

# 或只确认指定簇名
python keywords/cluster_manager.py confirm --names '尺码系统性偏小' '腿口过紧'
```

确认后的簇名会进入 `confirmed_clusters.json`，后续运行 Pro 会优先复用，避免同一问题跨批次名称漂移。

## 版本历史

| 版本 | 亮点 |
|------|------|
| v0.7.0 | A+C 架构：Flash 低温标准化提取 + 属性保留；Python top300 软截断；DeepSeek Pro 语义归并；confirmed/pending 簇名审核机制 |
| v0.6.1 | 新增 `women_underwear` 品类 taxonomy；支持关键词标准化，减少长句关键词和其他类 |
| v0.6.0 | 拆分 taxonomy 模块，支持 `--category` 和 unmatched keyword 建议 |
| v0.2.0 | 评论级 KMeans 聚类 + silhouette 自动选 K + 标准问题簇归并 |
| v0.1.0 | 初始版本，LLM 关键词提取 + Excel 输出 |
