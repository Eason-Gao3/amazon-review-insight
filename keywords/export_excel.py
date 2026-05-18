"""导出最终多 Sheet Excel（v0.7.0）

输入:
  - output/*_语义关键词.csv
  - output/*_语义关键词_聚合.json

输出:
  - output/*_产品洞察_v0.7.0.xlsx

Sheet:
  1) 原始记录_已提炼
  2) 标准问题簇汇总
  3) 关键词_主题映射
  4) 版本说明
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

VERSION = "v0.7.0"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_CSV = PROJECT_ROOT / "output" / "20260511_女士内裤_reviews_5551_语义关键词.csv"
INPUT_JSON = PROJECT_ROOT / "output" / "20260511_女士内裤_reviews_5551_语义关键词_聚合.json"
OUTPUT_XLSX = PROJECT_ROOT / "output" / f"20260511_女士内裤_reviews_5551_产品洞察_{VERSION}.xlsx"

HEADER_FILL = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
THIN_BORDER = Border(
    left=Side(style="thin"), right=Side(style="thin"),
    top=Side(style="thin"), bottom=Side(style="thin"),
)
NOTE_FILL = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")


def style_header(ws, cols: int) -> None:
    for c in range(1, cols + 1):
        cell = ws.cell(row=1, column=c)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = THIN_BORDER


def style_body(ws, max_row: int, max_col: int) -> None:
    for r in range(2, max_row + 1):
        for c in range(1, max_col + 1):
            cell = ws.cell(row=r, column=c)
            cell.border = THIN_BORDER
            cell.alignment = Alignment(vertical="top", wrap_text=True)


def split_semicolon(text: str) -> list[str]:
    return [x.strip() for x in (text or "").split("；") if x.strip()]


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def main() -> None:
    parser = argparse.ArgumentParser(description="Export review insight to multi-sheet Excel.")
    parser.add_argument("--input-csv", type=Path, default=INPUT_CSV, help="semantic keyword CSV path")
    parser.add_argument("--input-json", type=Path, default=INPUT_JSON, help="aggregate JSON path")
    parser.add_argument("--output", type=Path, default=OUTPUT_XLSX, help="output Excel path")
    args = parser.parse_args()

    input_csv = args.input_csv
    input_json = args.input_json
    output_xlsx = args.output

    rows = read_csv_rows(input_csv)
    with open(input_json, encoding="utf-8") as f:
        agg = json.load(f)

    standard_clusters = agg.get("standard_clusters", [])
    review_std_cluster_map = agg.get("review_std_cluster_map", [])
    keyword_freq = agg.get("keyword_freq", [])
    keyword_to_std_cluster = agg.get("keyword_to_std_cluster", {})

    # Build lookups
    rst_map = {item["row_index"]: item for item in review_std_cluster_map}

    wb = openpyxl.Workbook()

    # ==========================================
    # Sheet 1: 原始记录_已提炼
    # ==========================================
    ws1 = wb.active
    ws1.title = "原始记录_已提炼"
    orig_headers = list(rows[0].keys()) if rows else []
    headers1 = [h for h in orig_headers if h not in ("语义关键词", "证据原文", "严重度", "语义属性")]
    extra_cols = ["语义关键词", "证据原文", "严重度", "语义属性", "标准问题簇编号", "标准问题簇名称"]
    full_headers1 = headers1 + extra_cols
    for c, h in enumerate(full_headers1, 1):
        ws1.cell(row=1, column=c, value=h)
    style_header(ws1, len(full_headers1))

    n_base = len(headers1)
    for r_idx, row in enumerate(rows):
        r = r_idx + 2
        for c_idx, h in enumerate(headers1, 1):
            ws1.cell(row=r, column=c_idx, value=row.get(h, ""))
        ws1.cell(row=r, column=n_base + 1, value=row.get("语义关键词", ""))
        ws1.cell(row=r, column=n_base + 2, value=row.get("证据原文", ""))
        ws1.cell(row=r, column=n_base + 3, value=row.get("严重度", ""))
        ws1.cell(row=r, column=n_base + 4, value=row.get("语义属性", ""))
        rst = rst_map.get(r_idx, {})
        sc_ids = [str(x) for x in rst.get("cluster_ids", [])]
        sc_names = rst.get("cluster_names", [])
        ws1.cell(row=r, column=n_base + 5, value="; ".join(sc_ids) if sc_ids else "")
        ws1.cell(row=r, column=n_base + 6, value="; ".join(sc_names) if sc_names else "")

    style_body(ws1, len(rows) + 1, len(full_headers1))
    for c_idx in range(1, len(full_headers1) + 1):
        if c_idx in (n_base + 1, n_base + 2, n_base + 4):
            ws1.column_dimensions[get_column_letter(c_idx)].width = 45
        elif c_idx <= 6:
            ws1.column_dimensions[get_column_letter(c_idx)].width = 45
        else:
            ws1.column_dimensions[get_column_letter(c_idx)].width = 18

    # ==========================================
    # Sheet 2: 标准问题簇汇总
    # ==========================================
    ws2 = wb.create_sheet("标准问题簇汇总")
    headers2 = [
        "排名", "簇编号", "标准问题簇名称", "问题域", "涉及评论数", "问题出现次数", "优先级分",
        "严重度系数", "高频关键词 Top10", "属性分布 Top10", "代表英文证据", "根因判断",
        "产品开发建议",
    ]
    for c, h in enumerate(headers2, 1):
        ws2.cell(row=1, column=c, value=h)
    style_header(ws2, len(headers2))

    for i, sc in enumerate(standard_clusters):
        r = i + 2
        ws2.cell(row=r, column=1, value=i + 1)
        ws2.cell(row=r, column=2, value=sc.get("cluster_id", ""))
        ws2.cell(row=r, column=3, value=sc.get("cluster_name", ""))
        ws2.cell(row=r, column=4, value=sc.get("domain", ""))
        ws2.cell(row=r, column=5, value=sc.get("total_reviews", 0))
        ws2.cell(row=r, column=6, value=sc.get("problem_count", 0))
        ws2.cell(row=r, column=7, value=sc.get("priority_score", 0))
        ws2.cell(row=r, column=8, value=sc.get("severity_score", 0))
        ws2.cell(row=r, column=9, value="；".join(k for k, _ in sc.get("top_keywords", [])))
        ws2.cell(row=r, column=10, value="；".join(k for k, _ in sc.get("top_attributes", [])))
        ws2.cell(row=r, column=11, value="\n".join(sc.get("representative_evidence", [])))
        ws2.cell(row=r, column=12, value=sc.get("root_cause", ""))
        ws2.cell(row=r, column=13, value=sc.get("product_action", ""))
    style_body(ws2, len(standard_clusters) + 1, len(headers2))

    widths2 = [8, 10, 30, 18, 12, 14, 10, 12, 48, 42, 55, 45, 50]
    for c, w in enumerate(widths2, 1):
        ws2.column_dimensions[get_column_letter(c)].width = w

    # ==========================================
    # Sheet 3: 关键词_主题映射
    # ==========================================
    ws3 = wb.create_sheet("关键词_主题映射")
    headers3 = ["语义关键词", "出现次数", "所属标准问题簇"]
    for c, h in enumerate(headers3, 1):
        ws3.cell(row=1, column=c, value=h)
    style_header(ws3, len(headers3))

    r = 2
    for kw, cnt in keyword_freq:
        ws3.cell(row=r, column=1, value=kw)
        ws3.cell(row=r, column=2, value=cnt)
        ws3.cell(row=r, column=3, value=keyword_to_std_cluster.get(kw, ""))
        r += 1
    style_body(ws3, r - 1, len(headers3))
    ws3.column_dimensions["A"].width = 40
    ws3.column_dimensions["B"].width = 10
    ws3.column_dimensions["C"].width = 30

    # ==========================================
    # Sheet 4: 版本说明
    # ==========================================
    ws4 = wb.create_sheet("版本说明")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    problem_items_count = agg.get("problem_items", 0)
    cluster_version = agg.get("version", VERSION)
    taxonomy_category = agg.get("taxonomy_category", "generic")
    taxonomy_domain_count = agg.get("taxonomy_domain_count", "")
    unmatched_keywords = agg.get("unmatched_keywords", [])
    notes = [
        ["项目", "值"],
        ["版本", cluster_version],
        ["生成时间", now_str],
        ["评论总数", str(len(rows))],
        ["问题样本数", str(problem_items_count)],
        ["标准问题簇数", str(len(standard_clusters))],
        ["聚类方式", "Flash 标准关键词+属性提取 → Python top300 关键词统计 → DeepSeek Pro 语义归并；Pro 失败时 taxonomy 兜底。"],
        ["taxonomy 类目", str(taxonomy_category)],
        ["taxonomy 问题域数", str(taxonomy_domain_count)],
        ["未匹配关键词数", str(len(unmatched_keywords))],
        ["簇名稳定方式", "confirmed_clusters.json 提供已确认簇名锚点；Pro 新建簇写入 pending_review.json，人工确认后复用。"],
        ["", ""],
        ["严重度得分公式", "CALIBRATED_DISSATISFACTION(星级) 加权平均"],
        ["  查表", "1星→3.175 | 2星→2.794 | 3星→2.420 | 4星→1.885 | 5星→1.549"],
        ["  依据", "基于 4769 个关键词-星级-严重度三元组（Achiou+男士内裤+手套5k）概率校准。"],
        ["  原理", "低星惩罚下修，高星惩罚上修，避免简单 6-star 过度放大极端星级。"],
        ["", ""],
        ["严重度系数公式", "Σ(问题_i出现次数 × CALIBRATED_DISSATISFACTION(星_i)) / 总问题出现次数"],
        ["", "对每个问题样本按所属评论的不满意度得分加权平均，反映该簇的总体用户不满意程度。"],
        ["优先级分公式", "涉及评论数(去重) × 严重度系数"],
        ["", "同时衡量问题影响广度（评论数）和严重程度，越高越需优先解决。"],
        ["", ""],
        ["证据原文引用规则", "evidence_quote 必须引自评论英文原文（'内容' 字段），不得引用中文翻译或自行改写。"],
        ["", ""],
        ["输入 CSV", str(input_csv.name)],
        ["输入 JSON", str(input_json.name)],
        ["", ""],
        ["Pipeline", "extract.py → cluster.py (v0.7.0 LLM semantic merge + fallback) → export_excel.py"],
        ["关键升级（v0.7.0）", "关键词归一化不丢信息：标准问题用于聚合，语义属性用于尺码/颜色/部位/场景等下钻分析。"],
    ]
    for r_idx, row_data in enumerate(notes, 1):
        for c_idx, val in enumerate(row_data, 1):
            cell = ws4.cell(row=r_idx, column=c_idx, value=val)
            cell.border = THIN_BORDER
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if r_idx == 1:
                cell.fill = HEADER_FILL
                cell.font = HEADER_FONT
    ws4.column_dimensions["A"].width = 24
    ws4.column_dimensions["B"].width = 80

    wb.save(output_xlsx)
    print(f"完成: {output_xlsx}")
    print(f"  版本: {VERSION}")
    print(f"  评论数: {len(rows)}")
    print(f"  标准问题簇数: {len(standard_clusters)}")


if __name__ == "__main__":
    main()
