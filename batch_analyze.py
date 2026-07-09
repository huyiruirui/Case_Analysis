# -*- coding: utf-8 -*-

import argparse
import json
from pathlib import Path

import analysis


IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
DEFAULT_OUTPUT = Path("results") / "batch_result.json"
DEFAULT_ANNOTATION_OUTPUT = Path("results") / "manual_annotations_template.json"


def collect_input_files(input_path: Path) -> list[Path]:
    """收集待分析文件；文件夹模式下只收集常见图片文件。"""
    if input_path.is_file():
        return [input_path]

    if not input_path.is_dir():
        raise FileNotFoundError(f"找不到输入路径：{input_path}")

    return sorted(
        path
        for path in input_path.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    )


def simplify_result(result: dict) -> list[dict]:
    """将 analysis.py 的结果压缩成后续可视化更容易使用的列表。"""
    items = []
    for page in result.get("pages", []):
        classification = page.get("classification", {})
        title_candidate = page.get("title_candidate")
        raw_title = classification.get("raw_title")

        items.append(
            {
                "image": page.get("image"),
                "ocr_image": page.get("ocr_image"),
                "page": page.get("page"),
                "raw_title": raw_title,
                "name": classification.get("name", "未知类"),
                "display_title": classification.get("display_title", classification.get("name", "未知类")),
                "standard_name": classification.get("standard_name"),
                "matched_standard_name": classification.get("matched_standard_name"),
                "category": classification.get("category"),
                "matched_term": classification.get("matched_term"),
                "rejected_title": classification.get("rejected_title"),
                "confidence": classification.get("confidence", 0.0),
                "confidence_detail": classification.get("confidence_detail"),
                "method": classification.get("method", "unknown"),
                "layout_info": page.get("layout_info"),
                "content_region": page.get("content_region"),
                "ocr_quality": page.get("ocr_quality"),
                "header_text": page.get("header_text", ""),
                "title_candidate": title_candidate,
                "stage": page.get("stage", "full_page"),
            }
        )

    return items


def build_manual_annotation_items(items: list[dict]) -> list[dict]:
    """生成全量人工标注模板，支持标题修正、新文书名、续页和忽略。"""
    annotation_items = []
    last_known_item = None
    last_document_id = ""

    for index, item in enumerate(items, start=1):
        suggested_parent_image = last_known_item.get("image") if last_known_item else ""
        suggested_parent_name = last_known_item.get("name") if last_known_item else ""
        suggested_document_id = last_document_id
        document_id = ""
        document_root_image = ""
        document_root_name = ""
        relation_type = ""

        if item.get("name") != "未知类":
            last_document_id = f"doc_{index:04d}"
            suggested_document_id = last_document_id
            document_id = last_document_id
            document_root_image = item.get("image") or ""
            document_root_name = item.get("name") or ""
            relation_type = "root"

        annotation_items.append(
            {
                "id": index,
                "image": item.get("image"),
                "raw_title": item.get("raw_title"),
                "current_name": item.get("name"),
                "manual_type": "",
                "manual_name": "",
                "parent_image": "",
                "parent_name": "",
                "relation_type": relation_type,
                "document_id": document_id,
                "document_root_image": document_root_image,
                "document_root_name": document_root_name,
                "suggested_parent_image": suggested_parent_image,
                "suggested_parent_name": suggested_parent_name,
                "suggested_document_id": suggested_document_id,
                "suggested_document_root_image": suggested_parent_image,
                "suggested_document_root_name": suggested_parent_name,
                "review_status": "pending",
                "note": "",
                "confidence": item.get("confidence", 0.0),
                "confidence_detail": item.get("confidence_detail"),
                "method": item.get("method", "unknown"),
                "layout_info": item.get("layout_info"),
                "header_text": item.get("header_text", ""),
                "ocr_quality": item.get("ocr_quality"),
            }
        )

        if item.get("name") != "未知类":
            last_known_item = item

    return annotation_items


def build_unknown_annotation_items(items: list[dict]) -> list[dict]:
    """兼容旧接口：只返回未知类人工标注项。"""
    return [
        item
        for item in build_manual_annotation_items(items)
        if item.get("current_name") == "未知类"
    ]


def save_unknown_annotation_template(
    items: list[dict],
    annotation_output_path: Path,
) -> dict:
    """保存人工标注模板文件。"""
    annotation_output_path.parent.mkdir(parents=True, exist_ok=True)
    annotation_result = {
        "description": "人工标注文件：manual_type 可填 correct_title、new_name、continuation 或 ignore；correct_title/new_name 填 manual_name，continuation 使用 document_root_image/document_root_name 表示所属文书根节点。",
        "manual_type_options": {
            "correct_title": "系统已识别出标题，但 OCR 有错字、漏字或标题需要人工修正；请填写 manual_name。",
            "new_name": "图片有表头，但系统未识别；请填写 manual_name。",
            "continuation": "图片无独立表头，是某份文书续页；请填写 document_root_image/document_root_name，或采用 suggested_document_root_image/suggested_document_root_name。",
            "ignore": "空白页、无效页或暂不处理页面。"
        },
        "count": len(items),
        "items": items,
    }
    annotation_output_path.write_text(
        json.dumps(annotation_result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return annotation_result


def analyze_batch(
    input_path: Path,
    output_path: Path,
    annotation_output_path: Path | None = DEFAULT_ANNOTATION_OUTPUT,
    limit: int | None = None,
    max_side: int | None = None,
    fast_header: bool = True,
    quick_max_side: int | None = 1200,
    quick_crop_ratio: float = 0.35,
    full_on_miss: bool = False,
) -> dict:
    """批量分析单个文件或图片文件夹，并保存 JSON 结果。"""
    files = collect_input_files(input_path)
    if limit is not None:
        files = files[:limit]

    output_path.parent.mkdir(parents=True, exist_ok=True)

    ocr = analysis.create_ocr()
    all_items = []
    annotation_file = str(annotation_output_path) if annotation_output_path is not None else None

    def save_current_result(status: str) -> dict:
        unknown_items = [item for item in all_items if item["name"] == "未知类"]
        annotation_items = build_manual_annotation_items(all_items)

        if annotation_output_path is not None:
            save_unknown_annotation_template(annotation_items, annotation_output_path)

        batch_result = {
            "input": str(input_path),
            "limit": limit,
            "max_side": max_side,
            "fast_header": fast_header,
            "quick_max_side": quick_max_side,
            "quick_crop_ratio": quick_crop_ratio,
            "full_on_miss": full_on_miss,
            "status": status,
            "processed_count": len(all_items),
            "total_files": len(files),
            "count": len(all_items),
            "items": all_items,
            "unknown_count": len(unknown_items),
            "unknown_items": unknown_items,
            "annotation_file": annotation_file,
        }

        output_path.write_text(
            json.dumps(batch_result, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return batch_result

    for index, file_path in enumerate(files, start=1):
        print(f"[{index}/{len(files)}] analyzing {file_path}", flush=True)
        if fast_header and file_path.suffix.lower() != ".pdf":
            quick_page = analysis.analyze_image_header_only(
                file_path,
                ocr=ocr,
                quick_max_side=quick_max_side,
                quick_crop_ratio=quick_crop_ratio,
            )
            if analysis.has_reliable_header_match(quick_page) or not full_on_miss:
                result = {
                    "file": str(file_path),
                    "page_count": 1,
                    "documents": analysis.segment_pages([quick_page]),
                    "pages": [analysis.simplify_page_result(quick_page)],
                }
            else:
                result = analysis.analyze_file(file_path, ocr=ocr, max_side=max_side)
        else:
            result = analysis.analyze_file(file_path, ocr=ocr, max_side=max_side)

        all_items.extend(simplify_result(result))
        save_current_result("running")

    return save_current_result("complete")


def parse_args() -> argparse.Namespace:
    """解析批处理命令行参数。"""
    parser = argparse.ArgumentParser(description="批量分析病历图片或单个 PDF。")
    parser.add_argument("input", help="图片文件夹、单张图片或 PDF 路径")
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="结果 JSON 输出路径，默认 results/batch_result.json",
    )
    parser.add_argument(
        "--annotation-output",
        default=str(DEFAULT_ANNOTATION_OUTPUT),
        help="未知类人工标注模板输出路径，默认 results/unknown_annotations.json",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="最多处理前多少个输入文件，默认处理全部文件。",
    )
    parser.add_argument(
        "--max-side",
        type=int,
        default=None,
        help="OCR 前将图片最长边缩放到该尺寸，默认不主动缩放。",
    )
    parser.add_argument(
        "--full-page-first",
        action="store_true",
        help="关闭默认快速表头流程，直接使用全页 OCR。",
    )
    parser.add_argument(
        "--quick-max-side",
        type=int,
        default=1200,
        help="快速表头 OCR 临时图的最长边，默认 1200。",
    )
    parser.add_argument(
        "--quick-crop-ratio",
        type=float,
        default=0.35,
        help="快速表头 OCR 裁剪原图顶部比例，默认 0.35。",
    )
    parser.add_argument(
        "--full-on-miss",
        action="store_true",
        help="快速表头未命中时回退全页 OCR；默认直接归为未知类。",
    )
    return parser.parse_args()


def main() -> None:
    """批处理入口。"""
    args = parse_args()
    result = analyze_batch(
        Path(args.input),
        Path(args.output),
        Path(args.annotation_output),
        limit=args.limit,
        max_side=args.max_side,
        fast_header=not args.full_page_first,
        quick_max_side=args.quick_max_side,
        quick_crop_ratio=args.quick_crop_ratio,
        full_on_miss=args.full_on_miss,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
