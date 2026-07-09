# -*- coding: utf-8 -*-

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
from importlib import import_module
import os
import re
from pathlib import Path
from typing import Any

from PIL import Image

from config_loader import get_config

_cfg = get_config()

PROJECT_DIR = Path(__file__).resolve().parent
PADDLEX_CACHE_DIR = PROJECT_DIR / ".paddlex_cache"
PADDLE_HOME_DIR = PROJECT_DIR / ".paddle_home"
PaddleOCR: Any = None


UNKNOWN_TYPE = "未知类型"
UNKNOWN_NAME = "未知类"

# 来自 config.json: image.landscape_aspect_ratio
LANDSCAPE_FORM_ASPECT_RATIO: float = _cfg["image"]["landscape_aspect_ratio"]

STANDARD_CATEGORIES = [
    "病案首页类",
    "入院文书类",
    "病程记录类",
    "出院文书类",
    "检验报告类",
    "检查报告类",
    "医嘱执行类",
    "护理文书类",
    "知情同意书类",
    "会诊文书类",
    "评估量表类",
    "其他行政文书类",
]

DEFAULT_doc_types = [
    {"name": "住院病案首页", "category": "病案首页类"},
    {"name": "入院证", "category": "入院文书类"},
    {"name": "住院证", "category": "入院文书类"},
    {"name": "入院记录", "category": "入院文书类"},
    {"name": "入院病历", "category": "入院文书类"},
    {"name": "入院告知书", "category": "入院文书类"},
    {"name": "出院记录", "category": "出院文书类"},
    {"name": "出院小结", "category": "出院文书类"},
    {"name": "住院病人出院病情证明书", "category": "出院文书类"},
    {"name": "出院病情证明书", "category": "出院文书类"},
    {"name": "首次病程记录", "category": "病程记录类"},
    {"name": "日常病程记录", "category": "病程记录类"},
    {"name": "上级医师查房记录", "category": "病程记录类"},
    {"name": "术前小结", "category": "病程记录类"},
    {"name": "术前讨论记录", "category": "病程记录类"},
    {"name": "手术记录", "category": "病程记录类"},
    {"name": "麻醉记录", "category": "病程记录类"},
    {"name": "术后首次病程记录", "category": "病程记录类"},
    {"name": "抢救记录", "category": "病程记录类"},
    {"name": "死亡记录", "category": "病程记录类"},
    {"name": "病程记录", "category": "病程记录类"},
    {"name": "检验报告单", "category": "检验报告类"},
    {"name": "检验报告", "category": "检验报告类"},
    {"name": "化验报告单", "category": "检验报告类"},
    {"name": "检查报告单", "category": "检查报告类"},
    {"name": "检查报告", "category": "检查报告类"},
    {"name": "影像诊断报告", "category": "检查报告类"},
    {"name": "超声检查报告单", "category": "检查报告类"},
    {"name": "心电图报告单", "category": "检查报告类"},
    {"name": "医嘱单", "category": "医嘱执行类"},
    {"name": "长期医嘱单", "category": "医嘱执行类"},
    {"name": "临时医嘱单", "category": "医嘱执行类"},
    {"name": "医嘱执行单", "category": "医嘱执行类"},
    {"name": "输液执行单", "category": "医嘱执行类"},
    {"name": "护理记录单", "category": "护理文书类"},
    {"name": "一般护理记录单", "category": "护理文书类"},
    {"name": "危重患者护理记录单", "category": "护理文书类"},
    {"name": "体温单", "category": "护理文书类"},
    {"name": "入院护理评估单", "category": "护理文书类"},
    {"name": "知情同意书", "category": "知情同意书类"},
    {"name": "手术知情同意书", "category": "知情同意书类"},
    {"name": "麻醉知情同意书", "category": "知情同意书类"},
    {"name": "特殊检查知情同意书", "category": "知情同意书类"},
    {"name": "特殊治疗知情同意书", "category": "知情同意书类"},
    {"name": "会诊记录", "category": "会诊文书类"},
    {"name": "会诊申请单", "category": "会诊文书类"},
    {"name": "院内会诊记录", "category": "会诊文书类"},
    {"name": "院外会诊记录", "category": "会诊文书类"},
    {"name": "风险评估单", "category": "评估量表类"},
    {"name": "跌倒坠床风险评估单", "category": "评估量表类"},
    {"name": "压疮风险评估单", "category": "评估量表类"},
    {"name": "疼痛评分表", "category": "评估量表类"},
    {"name": "生活自理能力评估表", "category": "评估量表类"},
    {"name": "授权委托书", "category": "其他行政文书类"},
    {"name": "病案资料复印申请书", "category": "其他行政文书类"},
    {"name": "医保审核表", "category": "其他行政文书类"},
    {"name": "住院患者身份确认表", "category": "其他行政文书类"},
]


def load_document_types() -> list[dict]:
    """从 document_types.json 加载标准文书名和别名；失败时使用内置兜底表。"""
    document_types_path = PROJECT_DIR / "document_types.json"
    if not document_types_path.exists():
        return DEFAULT_doc_types

    try:
        data = json.loads(document_types_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return DEFAULT_doc_types

    if not isinstance(data, list):
        return DEFAULT_doc_types

    document_types = []
    for item in data:
        if not isinstance(item, dict):
            continue

        name = str(item.get("name", "")).strip()
        if not name:
            continue

        aliases = item.get("aliases", [])
        if not isinstance(aliases, list):
            aliases = []

        document_types.append(
            {
                "name": name,
                "category": str(item.get("category", UNKNOWN_TYPE)).strip() or UNKNOWN_TYPE,
                "aliases": [str(alias).strip() for alias in aliases if str(alias).strip()],
            }
        )

    return document_types or DEFAULT_doc_types


# 来自 config.json: thresholds.raw_header_min_confidence
RAW_HEADER_MIN_CONFIDENCE: float = _cfg["thresholds"]["raw_header_min_confidence"]

# 来自 config.json: ocr.title_merge_gap_ratio
# 字间距拉得很宽的大标题（如"病 程 记 录"这种加了字间距的加粗标题）容易被轻量OCR模型
# 拆成单字块，merge_adjacent_horizontal_blocks() 的间距倍数阈值太小时合不回一个完整标题，
# 单字又会被 extract_title_candidate() 当成"太短不是文书名"过滤掉，导致真正的大标题
# 从一开始就进不了候选池，只能退而选中页面下方别的文字块（2026-07-08 真实病历复现过）。
TITLE_MERGE_GAP_RATIO: float = _cfg["ocr"].get("title_merge_gap_ratio", 1.5)

# 来自 config.json: patient_field_keywords
PATIENT_FIELD_KEYWORDS: list[str] = _cfg["patient_field_keywords"]

# 来自 config.json: title_filter_keywords
NON_TITLE_KEYWORDS: list[str] = _cfg["title_filter_keywords"]

INSTITUTION_SUFFIXES = [
    "医学院附属医院",
    "大学附属医院",
    "人民医院",
    "中心医院",
    "中医医院",
    "妇幼保健院",
    "卫生院",
    "医疗中心",
    "医院",
]

DOCUMENT_TITLE_SUFFIXES = [
    "病案首页",
    "首页",
    "入院证",
    "住院证",
    "记录",
    "报告单",
    "报告书",
    "报告",
    "证明书",
    "同意书",
    "告知书",
    "通知书",
    "申请单",
    "评估单",
    "评估表",
    "筛查表",
    "量表",
    "指导评估表",
    "教育评估表",
    "记录单",
    "沟通记录单",
    "医嘱单",
    "执行单",
    "治疗单",
    "注射单",
    "输液单",
    "护理单",
    "计划单",
    "体温单",
    "病历",
    "病案",
    "小结",
    "须知",
    "附页",
    "清单",
    "授权书",
    "委托书",
]

QUALITY_REVIEW_TITLES = [
    "住院病历质量评审标准",
    "住院病历评审标准",
    "病历质量评审标准",
    "病案质量评审标准",
    "病案质量评审表",
    "病历质控表",
]

OCR_TEXT_REPLACEMENTS = [
    ("医瞩", "医嘱"),
    ("人院", "入院"),
]

FALLBACK_RULES = [
    {
        "standard_name": "入院记录",
        "category": "入院文书类",
        "keywords": ["主诉", "现病史", "既往史", "体格检查"],
    },
    {
        "standard_name": "出院记录",
        "category": "出院文书类",
        "keywords": ["出院诊断", "出院医嘱", "住院经过"],
    },
    {
        "standard_name": "检验报告单",
        "category": "检验报告类",
        "keywords": ["项目", "结果", "单位", "参考范围"],
    },
    {
        "standard_name": "检查报告单",
        "category": "检查报告类",
        "keywords": ["检查所见", "影像表现", "诊断意见"],
    },
    {
        "standard_name": "医嘱单",
        "category": "医嘱执行类",
        "keywords": ["长期医嘱", "临时医嘱", "执行时间", "停止时间"],
    },
    {
        "standard_name": "护理记录单",
        "category": "护理文书类",
        "keywords": ["护理记录", "体温", "脉搏", "血压"],
    },
    {
        "standard_name": "知情同意书",
        "category": "知情同意书类",
        "keywords": ["知情同意", "风险", "患者签名", "家属签名"],
    },
    {
        "standard_name": "会诊记录",
        "category": "会诊文书类",
        "keywords": ["会诊", "申请科室", "会诊意见", "会诊医师"],
    },
    {
        "standard_name": "风险评估单",
        "category": "评估量表类",
        "keywords": ["评估", "评分", "风险", "分值"],
    },
    {
        "standard_name": "授权委托书",
        "category": "其他行政文书类",
        "keywords": ["委托人", "受托人", "身份证号", "授权"],
    },
]


def normalize_text(text: str) -> str:
    """清洗 OCR 文本，去掉空白和常见标点，方便后续匹配。"""
    text = text.strip()
    text = apply_ocr_text_replacements(text)
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[：:;；，,。.\-—_（）()【】\[\]{}<>《》|/\\]", "", text)
    return text


def apply_ocr_text_replacements(text: str) -> str:
    """修正常见 OCR 错字；只用于标题匹配和分类输出，不修改原始 OCR 文本。"""
    for old, new in OCR_TEXT_REPLACEMENTS:
        text = text.replace(old, new)
    return text


def get_image_size(image_path: Path) -> tuple[int, int]:
    """读取图片尺寸，返回图片宽度和高度。"""
    with Image.open(image_path) as image:
        return image.size


def prepare_image_for_ocr(image_path: Path, max_side: int | None = None) -> Path:
    """按最长边限制生成 OCR 临时图片；不修改原图。"""
    if max_side is None or max_side <= 0:
        return image_path

    with Image.open(image_path) as image:
        width, height = image.size
        longest_side = max(width, height)
        if longest_side <= max_side:
            return image_path

        scale = max_side / longest_side
        resized_size = (int(width * scale), int(height * scale))
        cache_key = hashlib.md5(
            f"{image_path.resolve()}:{image_path.stat().st_mtime_ns}".encode("utf-8")
        ).hexdigest()[:12]
        output_dir = PADDLEX_CACHE_DIR / "resized_images" / str(max_side)
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{image_path.stem}_{cache_key}.png"

        if output_path.exists():
            return output_path

        resized_image = image.convert("RGB").resize(resized_size, Image.Resampling.LANCZOS)
        resized_image.save(output_path)
        return output_path


def prepare_header_crop_for_ocr(
    image_path: Path,
    max_side: int | None = 1600,
    crop_ratio: float = 0.45,
    pre_resize_width: int | None = None,
) -> Path:
    """生成缩小后的页面上部临时图，用于快速表头 OCR。

    pre_resize_width：仅供直接上传的图片使用（PDF 渲染出来的页面分辨率本身受
    pdf_scale 控制，调用方不会传这个参数，行为不受影响）。直接上传的图片
    （尤其手机拍照）分辨率往往远超 PDF 渲染分辨率，原图解码本身就比 PDF 页面慢
    很多；传入此参数后，会在裁剪之前先把整张原图按宽度（不是最长边——宽度不变、
    只削减高度，才能让预降采样后的有效分辨率跟不传这个参数时基本一致，2026-07-07
    验证过按"最长边"降采样对竖版图片相当于按高度限制，会让横版检测失效，改成
    按宽度后 66 页真实病历全量测试恢复一致）缩小到这个宽度，全程只解码一次原图，
    避免"先整体降采样存一份缓存、裁剪时再读一遍再解码一次"这种多余的磁盘读写。
    """
    crop_ratio = min(max(crop_ratio, 0.1), 1.0)

    with Image.open(image_path) as image:
        if pre_resize_width and pre_resize_width > 0:
            # JPEG 支持"草图解码"：解码器可以直接在内部按 2 的幂次降分辨率解码
            # （1/2、1/4、1/8），比"全分辨率解码后再缩小"快得多；对 PNG 等不支持
            # 草图模式的格式，这行是无害的空操作（PIL 内部会忽略）。这里只要求
            # "不小于目标宽度"的近似尺寸，下面 resize 再精确缩到 pre_resize_width。
            image.draft("RGB", (pre_resize_width, pre_resize_width))
        image = image.convert("RGB")
        width, height = image.size
        if pre_resize_width and pre_resize_width > 0 and width > pre_resize_width:
            pre_scale = pre_resize_width / width
            image = image.resize(
                (pre_resize_width, max(1, int(height * pre_scale))),
                Image.Resampling.LANCZOS,
            )
            width, height = image.size

        crop_height = max(1, int(height * crop_ratio))
        cropped_image = image.crop((0, 0, width, crop_height))

        longest_side = max(cropped_image.size)
        if max_side and max_side > 0 and longest_side > max_side:
            scale = max_side / longest_side
            resized_size = (
                int(cropped_image.size[0] * scale),
                int(cropped_image.size[1] * scale),
            )
            cropped_image = cropped_image.resize(resized_size, Image.Resampling.LANCZOS)

        cache_source = (
            f"{image_path.resolve()}:{image_path.stat().st_mtime_ns}:"
            f"{max_side}:{crop_ratio}:{pre_resize_width}"
        )
        cache_key = hashlib.md5(cache_source.encode("utf-8")).hexdigest()[:12]
        output_dir = PADDLEX_CACHE_DIR / "header_crops" / str(max_side or "original")
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{image_path.stem}_{cache_key}.png"

        if output_path.exists():
            return output_path

        cropped_image.save(output_path)
        return output_path


def ensure_four_point_box(box: Any) -> list[list[float]] | None:
    """将 OCR 坐标统一成四点框格式。"""
    if hasattr(box, "tolist"):
        box = box.tolist()

    if not box:
        return None

    if len(box) == 4 and isinstance(box[0], (int, float)):
        left, top, right, bottom = box
        return [[left, top], [right, top], [right, bottom], [left, bottom]]

    return box


def box_center_x(box: list[list[float]]) -> float:
    """计算 OCR 文字框中心点的横坐标。"""
    x_values = [point[0] for point in box]
    return sum(x_values) / len(x_values)


def box_center_y(box: list[list[float]]) -> float:
    """计算 OCR 文字框中心点的纵坐标。"""
    y_values = [point[1] for point in box]
    return sum(y_values) / len(y_values)


def box_top(box: list[list[float]]) -> float:
    """计算 OCR 文字框的顶部纵坐标。"""
    return min(point[1] for point in box)


def box_bottom(box: list[list[float]]) -> float:
    """计算 OCR 文字框的底部纵坐标。"""
    return max(point[1] for point in box)


def box_height(box: list[list[float]]) -> float:
    """估算 OCR 文字框高度。"""
    y_values = [point[1] for point in box]
    return max(y_values) - min(y_values)


def box_width(box: list[list[float]]) -> float:
    """估算 OCR 文字框宽度。"""
    x_values = [point[0] for point in box]
    return max(x_values) - min(x_values)


def collect_lines_from_legacy_result(
    ocr_result: list,
    page_number: int,
) -> list[dict]:
    """整理旧版 PaddleOCR 结果，输出统一 OCR block。"""
    blocks = []
    pages = ocr_result

    if len(pages) == 1 and isinstance(pages[0], list):
        pages = pages[0]

    for item in pages:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue

        box = ensure_four_point_box(item[0])
        text_info = item[1]
        if isinstance(text_info, (list, tuple)):
            text = str(text_info[0])
            confidence = float(text_info[1]) if len(text_info) > 1 else None
        else:
            text = str(text_info)
            confidence = None

        if box and text:
            blocks.append(
                {
                    "page_number": page_number,
                    "text": text,
                    "bbox": box,
                    "confidence": confidence,
                }
            )

    return blocks


def collect_lines_from_paddlex_result(
    ocr_result: list,
    page_number: int,
) -> list[dict]:
    """整理新版 PaddleOCR/PaddleX 结果，输出统一 OCR block。"""
    blocks = []

    for page in ocr_result:
        if not isinstance(page, dict):
            continue

        texts = page.get("rec_texts")
        if texts is None:
            texts = page.get("text")
        if texts is None:
            texts = []

        boxes = page.get("rec_boxes")
        if boxes is None:
            boxes = page.get("dt_polys")
        if boxes is None:
            boxes = page.get("rec_polys")
        if boxes is None:
            boxes = []

        scores = page.get("rec_scores")
        if scores is None:
            scores = page.get("scores")
        if scores is None:
            scores = [None] * len(texts)

        for text, box, confidence in zip(texts, boxes, scores):
            box = ensure_four_point_box(box)
            if text and box:
                blocks.append(
                    {
                        "page_number": page_number,
                        "text": str(text),
                        "bbox": box,
                        "confidence": float(confidence) if confidence is not None else None,
                    }
                )

    return blocks


def collect_ocr_blocks(ocr_result: list, page_number: int) -> list[dict]:
    """根据 OCR 结果格式选择对应整理函数。"""
    if ocr_result and isinstance(ocr_result[0], dict):
        return collect_lines_from_paddlex_result(ocr_result, page_number)

    return collect_lines_from_legacy_result(ocr_result, page_number)


def extract_header_blocks(
    ocr_blocks: list[dict],
    image_height: int,
    top_ratio: float = 0.3,
) -> list[dict]:
    """提取 OCR 内容区域顶部的 block，作为表头候选区域。"""
    if not ocr_blocks:
        return []

    content_top = min(box_top(block["bbox"]) for block in ocr_blocks)
    content_bottom = max(box_bottom(block["bbox"]) for block in ocr_blocks)
    content_height = max(content_bottom - content_top, image_height * 0.1)
    max_y = content_top + content_height * top_ratio

    return [block for block in ocr_blocks if box_center_y(block["bbox"]) <= max_y]


def get_content_region(ocr_blocks: list[dict]) -> dict | None:
    """根据 OCR 坐标估算页面真实文字内容区域。"""
    if not ocr_blocks:
        return None

    left = min(point[0] for block in ocr_blocks for point in block["bbox"])
    top = min(point[1] for block in ocr_blocks for point in block["bbox"])
    right = max(point[0] for block in ocr_blocks for point in block["bbox"])
    bottom = max(point[1] for block in ocr_blocks for point in block["bbox"])

    return {
        "left": round(left, 2),
        "top": round(top, 2),
        "right": round(right, 2),
        "bottom": round(bottom, 2),
        "width": round(right - left, 2),
        "height": round(bottom - top, 2),
    }


def get_ocr_quality(ocr_blocks: list[dict]) -> dict:
    """统计 OCR 识别质量，方便后续筛选低质量图片。"""
    confidences = [
        block["confidence"]
        for block in ocr_blocks
        if isinstance(block.get("confidence"), (int, float))
    ]
    avg_confidence = sum(confidences) / len(confidences) if confidences else 0.0

    return {
        "block_count": len(ocr_blocks),
        "confidence_count": len(confidences),
        "avg_confidence": round(avg_confidence, 4),
    }


def get_aspect_ratio(width: float, height: float) -> float:
    """计算宽高比，避免高度为 0 时出错。"""
    return width / height if height else 0.0


def detect_landscape_form_layout(
    image_width: int,
    image_height: int,
    content_region: dict | None,
    ocr_blocks: list[dict],
    allow_wide_saved_form: bool = True,
    min_rotated_blocks: int = 30,
) -> dict:
    """判断页面是否为横向版式表格，横向版式交由人工标注。"""
    image_ratio = get_aspect_ratio(image_width, image_height)
    content_ratio = (
        get_aspect_ratio(content_region["width"], content_region["height"])
        if content_region
        else 0.0
    )
    tall_text_blocks = [
        block
        for block in ocr_blocks
        if box_height(block["bbox"]) >= box_width(block["bbox"]) * 1.8
        and box_height(block["bbox"]) >= 40
    ]
    tall_text_ratio = len(tall_text_blocks) / len(ocr_blocks) if ocr_blocks else 0.0
    content_occupies_page = (
        bool(content_region)
        and content_region["width"] >= image_width * 0.55
        and content_region["height"] >= image_height * 0.45
    )
    wide_saved_form = (
        allow_wide_saved_form
        and
        image_ratio >= LANDSCAPE_FORM_ASPECT_RATIO
        and content_ratio >= LANDSCAPE_FORM_ASPECT_RATIO
        and len(ocr_blocks) >= 8
    )
    rotated_landscape_form = (
        content_occupies_page
        and (
            (tall_text_ratio >= 0.35 and len(ocr_blocks) >= min_rotated_blocks)
            or (tall_text_ratio >= 0.75 and len(ocr_blocks) >= 5)
        )
    )
    is_landscape_form = wide_saved_form or rotated_landscape_form

    return {
        "is_landscape_form": is_landscape_form,
        "image_aspect_ratio": round(image_ratio, 4),
        "content_aspect_ratio": round(content_ratio, 4),
        "tall_text_block_count": len(tall_text_blocks),
        "tall_text_block_ratio": round(tall_text_ratio, 4),
        "landscape_form_threshold": LANDSCAPE_FORM_ASPECT_RATIO,
        "allow_wide_saved_form": allow_wide_saved_form,
        "reason": (
            "页面内容呈横向版式，存在大量竖向 OCR 文本框"
            if rotated_landscape_form
            else "页面和文字内容区域均呈横向展开"
            if is_landscape_form
            else "未命中横向版式表格规则"
        ),
    }


def build_landscape_form_classification(layout_info: dict) -> dict:
    """为横向版式表格生成待人工标注分类结果。"""
    return {
        "raw_title": None,
        "name": UNKNOWN_NAME,
        "display_title": UNKNOWN_NAME,
        "standard_name": UNKNOWN_TYPE,
        "matched_standard_name": None,
        "category": UNKNOWN_TYPE,
        "matched_term": None,
        "confidence": 0.0,
        "confidence_detail": {
            "final_confidence": 0.0,
            "title_score": 0.0,
            "match_score": 0.0,
            "ocr_score": 0.0,
            "penalty": 0.0,
            "reason": "landscape_form_manual_review",
            "notes": [
                "横向版式表格暂不自动判定标题，交由人工标注",
                layout_info["reason"],
            ],
        },
        "method": "landscape_form_manual_review",
    }


def join_text(blocks: list[dict]) -> str:
    """将 OCR block 文本按顺序合并。"""
    return "\n".join(block["text"] for block in blocks if block.get("text"))


def merge_adjacent_horizontal_blocks(blocks: list[dict], gap_ratio: float = 1.5) -> list[dict]:
    """合并同行中横向紧邻的 OCR 块。

    部分轻量检测模型（如 PP-OCRv6 tiny）会将大字间距汉字拆分为逐字独立框，
    导致"体温表"变成 ["体","温","表"] 三个块，无法匹配标准标题。
    本函数将同行中间距小于 gap_ratio 倍字符宽的块合并，恢复完整词语。
    """
    if len(blocks) <= 1:
        return blocks

    def _x_left(b: dict) -> float:
        return min(p[0] for p in b["bbox"])

    def _x_right(b: dict) -> float:
        return max(p[0] for p in b["bbox"])

    def _y_top(b: dict) -> float:
        return min(p[1] for p in b["bbox"])

    def _y_bottom(b: dict) -> float:
        return max(p[1] for p in b["bbox"])

    sorted_blocks = sorted(blocks, key=_y_top)
    rows: list[list[dict]] = []
    for block in sorted_blocks:
        b_top, b_bot = _y_top(block), _y_bottom(block)
        placed = False
        for row in rows:
            r_top = min(_y_top(b) for b in row)
            r_bot = max(_y_bottom(b) for b in row)
            overlap = min(r_bot, b_bot) - max(r_top, b_top)
            if overlap > (b_bot - b_top) * 0.3:
                row.append(block)
                placed = True
                break
        if not placed:
            rows.append([block])

    result: list[dict] = []
    for row in rows:
        row_sorted = sorted(row, key=_x_left)
        groups: list[list[dict]] = [[row_sorted[0]]]
        for block in row_sorted[1:]:
            prev = groups[-1][-1]
            gap = _x_left(block) - _x_right(prev)
            char_w = box_width(block["bbox"]) / max(len(block.get("text", "x")), 1)
            if gap < char_w * gap_ratio:
                groups[-1].append(block)
            else:
                groups.append([block])

        for group in groups:
            if len(group) == 1:
                result.append(group[0])
            else:
                all_x = [p[0] for b in group for p in b["bbox"]]
                all_y = [p[1] for b in group for p in b["bbox"]]
                merged_bbox = [
                    [min(all_x), min(all_y)],
                    [max(all_x), min(all_y)],
                    [max(all_x), max(all_y)],
                    [min(all_x), max(all_y)],
                ]
                result.append({
                    **group[0],
                    "text": "".join(b.get("text", "") for b in group),
                    "bbox": merged_bbox,
                    "confidence": sum(b["confidence"] for b in group) / len(group),
                })
    return result


# 来自 config.json: continuation_patterns
_CONTINUATION_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(entry["pattern"]), entry["type"])
    for entry in _cfg["continuation_patterns"]
]


def reload_config() -> None:
    """重新读取 config.json 并刷新本模块从中派生的所有常量，供每次分析开始前调用。"""
    global _cfg, LANDSCAPE_FORM_ASPECT_RATIO, RAW_HEADER_MIN_CONFIDENCE, TITLE_MERGE_GAP_RATIO
    global PATIENT_FIELD_KEYWORDS, NON_TITLE_KEYWORDS, _CONTINUATION_PATTERNS
    _cfg = get_config()
    LANDSCAPE_FORM_ASPECT_RATIO = _cfg["image"]["landscape_aspect_ratio"]
    RAW_HEADER_MIN_CONFIDENCE = _cfg["thresholds"]["raw_header_min_confidence"]
    TITLE_MERGE_GAP_RATIO = _cfg["ocr"].get("title_merge_gap_ratio", 1.5)
    PATIENT_FIELD_KEYWORDS = _cfg["patient_field_keywords"]
    NON_TITLE_KEYWORDS = _cfg["title_filter_keywords"]
    _CONTINUATION_PATTERNS = [
        (re.compile(entry["pattern"]), entry["type"])
        for entry in _cfg["continuation_patterns"]
    ]


def detect_continuation_signals(text: str) -> dict:
    """在原始 OCR 文本中查找续页标志（不做 normalize，因为括号会被去掉）。"""
    for pattern, signal_type in _CONTINUATION_PATTERNS:
        match = pattern.search(text)
        if match:
            return {
                "has_signal": True,
                "signal_type": signal_type,
                "signal_text": match.group(0),
            }
    return {"has_signal": False, "signal_type": None, "signal_text": None}


def is_patient_field(text: str) -> bool:
    """判断文本是否更像患者基础信息字段，而不是文书标题。"""
    normalized = normalize_text(text)
    return any(keyword in normalized for keyword in PATIENT_FIELD_KEYWORDS)


def is_non_title_text(text: str) -> bool:
    """判断文本是否更像医院名称、签名字段或表格字段，而不是文书标题。"""
    normalized = normalize_text(text)
    if re.match(r"^\d+", normalized):
        return True
    if re.search(r"\d+.*是.*\d+.*否", normalized):
        return True
    # "标签：值"格式（冒号前2~10字的短前缀）是表单字段，不是文书标题
    # 注意 normalize_text 会去掉冒号，这里直接检查原始参数
    if re.match(r"^.{2,10}[：:]", text):
        return True

    return any(keyword in normalized for keyword in NON_TITLE_KEYWORDS)


def looks_like_document_title(text: str) -> bool:
    """判断一段文本是否具有常见医疗文书标题结构。"""
    normalized = normalize_text(text)
    if len(normalized) < 3 or len(normalized) > 30:
        return False
    if is_patient_field(normalized):
        return False
    if re.search(r"\d+.*是.*\d+.*否", normalized):
        return False

    digit_count = sum(char.isdigit() for char in normalized)
    if digit_count >= 4 and digit_count / len(normalized) > 0.15:
        return False

    return any(suffix in normalized for suffix in DOCUMENT_TITLE_SUFFIXES)


def extract_title_after_institution_name(text: str) -> str | None:
    """从“机构名称 + 文书标题”的粘连文本中抽取后半段文书标题。"""
    compact_text = re.sub(r"\s+", "", text.strip())
    if not compact_text:
        return None

    best_title = None
    best_start = -1

    for suffix in INSTITUTION_SUFFIXES:
        start = compact_text.rfind(suffix)
        if start < 0:
            continue

        title = compact_text[start + len(suffix):].strip("：:，,。.;；-—_ ")
        if title and looks_like_document_title(title) and start > best_start:
            best_title = title
            best_start = start

    return best_title


def choose_embedded_title_text(source_text: str, match_term: str) -> str:
    """标准词嵌入命中时，尽量保留 OCR 中更完整的文书标题。"""
    normalized_source = normalize_text(source_text)
    normalized_match = normalize_text(match_term)
    corrected_source = apply_ocr_text_replacements(re.sub(r"\s+", "", source_text.strip()))

    if normalized_source == normalized_match:
        return corrected_source

    extracted_title = extract_title_after_institution_name(source_text)
    if extracted_title and normalize_text(match_term) in normalize_text(extracted_title):
        return apply_ocr_text_replacements(extracted_title)

    # looks_like_document_title() 只判断"是否含有标题后缀"，不要求后缀在末尾；
    # 如果标题后面粘连了医师姓名等无关文字（如"日常病程记录刘瑛"），"记录"作为
    # 子串仍会命中，导致整段连名字一起被当成标题保留。这里额外要求标题后缀必须
    # 出现在文本末尾，才认为这段文本是"更完整的标题"，否则说明后面粘连了不属于
    # 标题本身的内容，改为只返回干净的标准名（match_term）。
    normalized_corrected = normalize_text(corrected_source)
    ends_with_title_suffix = any(
        normalized_corrected.endswith(suffix) for suffix in DOCUMENT_TITLE_SUFFIXES
    )
    if looks_like_document_title(corrected_source) and ends_with_title_suffix:
        return corrected_source

    return apply_ocr_text_replacements(match_term)


def extract_quality_review_title(text: str) -> str | None:
    """识别病历质量评审/质控类标题，避免被表内文书名误导。"""
    normalized = normalize_text(text)
    if not normalized:
        return None

    for title in QUALITY_REVIEW_TITLES:
        if normalize_text(title) in normalized:
            return title

    has_record = "病历" in normalized or "病案" in normalized
    has_review = "评审" in normalized or "质控" in normalized or "质量" in normalized
    has_form = "标准" in normalized or "评分" in normalized or "评估" in normalized
    if has_record and has_review and has_form:
        return "住院病历质量评审标准"

    return None


def find_quality_review_title_in_header(header_blocks: list[dict]) -> dict | None:
    """在表头区域优先寻找病历质量评审类标题。"""
    for block in header_blocks:
        text = block.get("text", "")
        title = extract_quality_review_title(text)
        if title:
            return {
                "text": title,
                "bbox": block["bbox"],
                "confidence": block["confidence"],
                "score": 0.98,
                "reason": "quality_review_title_match",
                "source_text": text,
                "matched_name": title,
                "matched_term": title,
            }

    combined_text = join_text(header_blocks)
    title = extract_quality_review_title(combined_text)
    if title and header_blocks:
        first_block = header_blocks[0]
        return {
            "text": title,
            "bbox": first_block["bbox"],
            "confidence": first_block.get("confidence"),
            "score": 0.92,
            "reason": "quality_review_title_match",
            "source_text": combined_text,
            "matched_name": title,
            "matched_term": title,
        }

    return None


def find_standard_title_in_header(header_blocks: list[dict]) -> dict | None:
    """优先在表头区域里寻找标准文书标题，避免医院名称抢占标题位置。"""
    doc_types = load_document_types()
    best_candidate = None
    best_rank = 0.0

    for block in header_blocks:
        text = block.get("text", "")
        normalized_text = normalize_text(text)
        if not normalized_text:
            continue
        # 跳过"标签：值"格式的表单行（冒号前2~10字），这类文本不是文书标题
        if re.match(r"^.{2,10}[：:]", text.strip()):
            continue

        for doc_type in doc_types:
            match_terms = [doc_type["name"], *doc_type.get("aliases", [])]
            for match_term in match_terms:
                normalized_standard = normalize_text(match_term)
                if not normalized_standard:
                    continue

                if normalized_standard in normalized_text:
                    # 整块文字恰好就是标准名/别名本身（干净的独立标题块）要比"标准名只是嵌在
                    # 一大段无关文字里的一小段"更可信——不能单纯比较匹配到的别名字数长短，
                    # 否则一个嵌在别处的长别名（如"XX副主任医师查房记录"里嵌着的"主任医师查房记录"，
                    # 8字）会盖过页面上真正干净、完整的短标题块（如独立成块的"病程记录"，4字）。
                    # 这跟 build_confidence_detail() 里 source_base 区分"精确匹配"(0.92)和
                    # "嵌入更长文本"(0.86)的设计意图一致，候选排名阶段也要遵守同样的原则，
                    # 2026-07-09 用真实病历图片复现过"病程记录"被嵌入匹配抢走标题的问题。
                    is_exact_block = normalized_text == normalized_standard
                    base_rank = 1.3 if is_exact_block else 1.0
                    rank = base_rank + min(len(normalized_standard) / 100, 0.2)
                    if rank > best_rank:
                        extracted_text = choose_embedded_title_text(text, match_term)
                        best_rank = rank
                        best_candidate = {
                            "text": extracted_text,
                            "bbox": block["bbox"],
                            "confidence": block["confidence"],
                            "score": 1.0,
                            "reason": (
                                "standard_title_match"
                                if normalized_text == normalized_standard
                                else "embedded_standard_title_match"
                            ),
                            "source_text": text,
                            "matched_name": doc_type["name"],
                            "matched_term": match_term,
                        }

        extracted_title = extract_title_after_institution_name(text)
        if extracted_title:
            rank = 0.9 + min(len(normalize_text(extracted_title)) / 100, 0.1)
            if rank > best_rank:
                best_rank = rank
                best_candidate = {
                    "text": extracted_title,
                    "bbox": block["bbox"],
                    "confidence": block["confidence"],
                    "score": 0.9,
                    "reason": "institution_prefix_title_extract",
                    "source_text": text,
                    "matched_name": None,
                    "matched_term": None,
                }

        if is_patient_field(text) or is_non_title_text(text):
            continue

        for doc_type in doc_types:
            match_terms = [doc_type["name"], *doc_type.get("aliases", [])]
            for match_term in match_terms:
                normalized_standard = normalize_text(match_term)
                if not normalized_standard:
                    continue

                score = text_similarity(text, match_term)
                if score > best_rank:
                    best_rank = score
                    best_candidate = {
                        "text": text,
                        "bbox": block["bbox"],
                        "confidence": block["confidence"],
                        "score": round(score, 4),
                        "reason": "standard_title_match",
                        "matched_name": doc_type["name"],
                        "matched_term": match_term,
                    }

    combined_text = join_text(header_blocks)
    normalized_combined = normalize_text(combined_text)
    for doc_type in doc_types:
        match_terms = [doc_type["name"], *doc_type.get("aliases", [])]
        for match_term in match_terms:
            normalized_standard = normalize_text(match_term)
            if not normalized_standard or len(normalized_standard) < 3:
                continue
            match_position = normalized_combined.find(normalized_standard)
            if match_position < 0 or match_position > 60:
                continue
            # 精确文书名称无需后缀判断；其余候选仍需 looks_like_document_title 过滤
            if not (looks_like_document_title(match_term) or match_term == doc_type["name"]):
                continue
            if (
                best_candidate
                and best_candidate.get("score", 0) >= 0.75
                and len(normalize_text(best_candidate["text"])) >= len(normalized_standard)
            ):
                continue

            rank = 1.05 + min(len(normalized_standard) / 100, 0.2)
            if rank > best_rank:
                best_rank = rank
                first_block = header_blocks[0]
                best_candidate = {
                    "text": match_term,
                    "bbox": first_block["bbox"],
                    "confidence": first_block.get("confidence"),
                    "score": 0.95,
                    "reason": "combined_header_standard_title_match",
                    "source_text": combined_text,
                    "matched_name": doc_type["name"],
                    "matched_term": match_term,
                }

    if best_candidate and best_candidate["score"] >= 0.65:
        return best_candidate

    return None


def find_best_doc_type(raw_title: str) -> tuple[dict | None, float, str | None]:
    """在标准文书名和 aliases 中寻找最相似的文书类型。"""
    doc_types = load_document_types()
    best_match = None
    best_score = 0.0
    best_term = None

    for doc_type in doc_types:
        match_terms = [doc_type["name"], *doc_type.get("aliases", [])]
        for match_term in match_terms:
            if not match_term:
                continue

            normalized_title = normalize_text(raw_title)
            normalized_term = normalize_text(match_term)
            if normalized_term in normalized_title:
                # 标准词完整出现在标题中（或完全相同）→ 高置信命中
                score = 1.0
            elif normalized_title in normalized_term:
                # 标题是标准词的片段（如"麻醉"⊂"麻醉记录单"）→ 按覆盖率降分
                score = len(normalized_title) / len(normalized_term)
            else:
                score = text_similarity(raw_title, match_term)

            if score > best_score:
                best_score = score
                best_match = doc_type
                best_term = match_term

    return best_match, best_score, best_term


def analyze_standard_title_conflicts(text: str, matched_standard_name: str | None) -> dict:
    """统计文本中是否同时出现多个标准文书名，用于降低正文误命中的置信度。"""
    doc_types = load_document_types()
    normalized_text = normalize_text(text)
    matched_names = []
    matched_terms = []

    if not normalized_text:
        return {
            "conflict_count": 0,
            "matched_names": [],
            "matched_terms": [],
        }

    for doc_type in doc_types:
        terms = [doc_type["name"], *doc_type.get("aliases", [])]
        for term in terms:
            normalized_term = normalize_text(term)
            if len(normalized_term) < 4:
                continue
            if normalized_term in normalized_text:
                matched_names.append(doc_type["name"])
                matched_terms.append(term)
                break

    unique_names = sorted(set(matched_names))
    conflict_names = [
        name for name in unique_names if name != matched_standard_name
    ]

    return {
        "conflict_count": len(conflict_names),
        "matched_names": unique_names,
        "matched_terms": sorted(set(matched_terms)),
    }


def clamp_score(score: float, low: float = 0.0, high: float = 1.0) -> float:
    """将分数限制在指定范围内。"""
    return max(low, min(high, score))


def build_confidence_detail(
    title_candidate: dict | None,
    match_score: float,
    matched_standard_name: str | None,
    ocr_quality: dict | None = None,
    conflict_info: dict | None = None,
    matched_term: str | None = None,
) -> dict:
    """综合标题来源、标题形态、匹配分和 OCR 质量，生成可解释置信度。"""
    if not title_candidate:
        return {
            "final_confidence": 0.0,
            "title_score": 0.0,
            "match_score": 0.0,
            "ocr_score": round((ocr_quality or {}).get("avg_confidence", 0.0), 4),
            "penalty": 0.0,
            "reason": "no_title",
            "notes": ["未找到可靠表头"],
        }

    reason = title_candidate.get("reason", "unknown")
    raw_title = title_candidate.get("text", "")
    source_text = title_candidate.get("source_text") or raw_title
    title_score = clamp_score(float(title_candidate.get("score") or 0.0))
    ocr_score = title_candidate.get("confidence")
    if not isinstance(ocr_score, (int, float)):
        ocr_score = (ocr_quality or {}).get("avg_confidence", 0.0)
    ocr_score = clamp_score(float(ocr_score or 0.0))

    has_title_structure = looks_like_document_title(raw_title)

    _source_base_cfg = _cfg["confidence_scoring"]["source_base"]
    if reason == "standard_title_match":
        source_base = _source_base_cfg["standard_title_match"]
    elif reason == "quality_review_title_match":
        source_base = _source_base_cfg["quality_review_title_match"]
    elif reason == "embedded_standard_title_match":
        source_base = _source_base_cfg["embedded_standard_title_match"]
    elif reason == "combined_header_standard_title_match":
        source_base = _source_base_cfg["combined_header_standard_title_match"]
    elif reason == "institution_prefix_title_extract":
        source_base = _source_base_cfg["institution_prefix_title_extract"]
    elif matched_standard_name:
        source_base = _source_base_cfg["matched_standard_name_fallback"]
    elif reason == "top_center_large_text" and has_title_structure:
        source_base = _source_base_cfg["top_center_large_text_with_structure"]
    else:
        source_base = _source_base_cfg["default"]

    penalty = 0.0
    notes = []
    normalized_title = normalize_text(raw_title)
    normalized_source = normalize_text(source_text)
    normalized_matched_term = normalize_text(matched_term or "")

    if reason == "embedded_standard_title_match":
        penalty += 0.03
        notes.append("标题来自粘连文本抽取")
    if reason == "combined_header_standard_title_match":
        notes.append("标题来自表头相邻文本拼接")
    if normalized_source != normalized_title and any(
        keyword in normalized_source for keyword in NON_TITLE_KEYWORDS
    ):
        penalty += 0.03
        notes.append("原始文本包含非标题字段")
    digit_count = sum(char.isdigit() for char in normalized_source)
    if digit_count >= 4:
        penalty += 0.05
        notes.append("原始文本含较多数字")
    if len(normalized_source) > 24 and normalized_source != normalized_title:
        penalty += 0.03
        notes.append("原始文本较长")
    if (
        matched_standard_name
        and len(normalized_title) <= 4
        and not has_title_structure
        and len(normalized_matched_term) <= 4
    ):
        penalty += 0.16
        notes.append("短词命中标准名但标题结构不足")
    if conflict_info and conflict_info.get("conflict_count", 0) >= 2 and reason not in {
        "quality_review_title_match",
        "combined_header_standard_title_match",
    }:
        conflict_count = conflict_info["conflict_count"]
        conflict_penalty = min(0.16, 0.04 * conflict_count)
        penalty += conflict_penalty
        notes.append(f"页面内存在多个标准文书名命中，冲突数 {conflict_count}")
    if (
        not matched_standard_name
        and reason == "top_center_large_text"
        and has_title_structure
    ):
        notes.append("标题结构命中但未命中标准文书名")
    elif not matched_standard_name and reason not in {
        "institution_prefix_title_extract",
        "quality_review_title_match",
    }:
        penalty += 0.08
        notes.append("未命中标准文书名")
    elif not matched_standard_name and reason == "quality_review_title_match":
        notes.append("评审/质控类标题结构命中")
    elif not matched_standard_name:
        notes.append("机构前缀抽取结果未命中标准文书名")

    _weights = _cfg["confidence_scoring"]["final_confidence_weights"]
    final_confidence = (
        source_base * _weights["source_base"]
        + title_score * _weights["title_score"]
        + clamp_score(match_score) * _weights["match_score"]
        + ocr_score * _weights["ocr_score"]
        - penalty
    )

    return {
        "final_confidence": round(clamp_score(final_confidence), 4),
        "source_base": round(source_base, 4),
        "title_score": round(title_score, 4),
        "match_score": round(clamp_score(match_score), 4),
        "ocr_score": round(ocr_score, 4),
        "penalty": round(penalty, 4),
        "reason": reason,
        "conflict_info": conflict_info,
        "notes": notes,
    }


def score_title_candidate(
    block: dict,
    image_width: int,
    image_height: int,
    max_block_height: float,
) -> float:
    """根据位置、居中程度、文本长度和框高度为标题候选打分。"""
    raw_text = block["text"].strip()
    # 在 normalize 之前用原始文本检查"标签：值"格式（normalize 会去掉冒号）
    if re.match(r"^.{2,10}[：:]", raw_text):
        return 0.0
    text = normalize_text(raw_text)
    if not text or is_patient_field(text) or is_non_title_text(text):
        return 0.0

    if len(text) < 3 or len(text) > 24:
        return 0.0
    digit_count = sum(char.isdigit() for char in text)
    if digit_count >= 4 and digit_count / len(text) > 0.15:
        return 0.0

    center_x = box_center_x(block["bbox"])
    center_y = box_center_y(block["bbox"])
    height = box_height(block["bbox"])

    center_score = max(0.0, 1.0 - abs(center_x - image_width / 2) / (image_width / 2))
    top_score = max(0.0, 1.0 - center_y / (image_height * 0.3))
    height_score = height / max_block_height if max_block_height else 0.0
    length_score = 1.0 if 3 <= len(text) <= 14 else 0.6

    return center_score * 0.35 + top_score * 0.25 + height_score * 0.25 + length_score * 0.15


def extract_title_candidate(
    header_blocks: list[dict],
    image_width: int,
    image_height: int,
    min_score: float = 0.45,
) -> dict | None:
    """从表头区域中选择最可能的文书标题。"""
    if not header_blocks:
        return None

    quality_review_title = find_quality_review_title_in_header(header_blocks)
    if quality_review_title:
        return quality_review_title

    # 同时用原始块和合并块做标准标题匹配，取评分更高者。
    # 合并块修复：轻量检测模型将"入院证"拆成["入","院证"]时，合并后能直接命中。
    # 原始块保留：当"体温表"被拆成三个单字但与相邻表格内容行合并错误时，
    #             combined_text（全文拼接）仍能在原始块上找到完整词语。
    merged_blocks = merge_adjacent_horizontal_blocks(header_blocks, gap_ratio=TITLE_MERGE_GAP_RATIO)
    title_from_merged   = find_standard_title_in_header(merged_blocks)
    title_from_original = find_standard_title_in_header(header_blocks)
    if title_from_merged or title_from_original:
        if not title_from_merged:
            return title_from_original
        if not title_from_original:
            return title_from_merged
        score_m = title_from_merged.get("score", 0)
        score_o = title_from_original.get("score", 0)
        return title_from_merged if score_m >= score_o else title_from_original

    max_block_height = max(box_height(block["bbox"]) for block in header_blocks)
    candidates = []

    for block in header_blocks:
        score = score_title_candidate(block, image_width, image_height, max_block_height)
        if score >= min_score:
            candidates.append(
                {
                    "text": block["text"],
                    "bbox": block["bbox"],
                    "confidence": block["confidence"],
                    "score": round(score, 4),
                    "reason": "top_center_large_text",
                }
            )

    if not candidates:
        return None

    return max(candidates, key=lambda item: item["score"])


def text_similarity(left: str, right: str) -> float:
    """使用 difflib 计算两个文本的相似度。"""
    return difflib.SequenceMatcher(None, normalize_text(left), normalize_text(right)).ratio()


def normalize_doc_type(
    title_candidate: dict | str | None,
    threshold: float = 0.65,
    ocr_quality: dict | None = None,
    context_text: str | None = None,
) -> dict:
    """将标题候选整理为目录节点，并保留标准词典匹配作为辅助信息。"""
    if isinstance(title_candidate, dict):
        raw_title = title_candidate.get("text")
    else:
        raw_title = title_candidate
        if raw_title:
            title_candidate = {
                "text": raw_title,
                "score": 0.65,
                "confidence": None,
                "reason": "manual_raw_title",
            }

    if raw_title:
        raw_title = apply_ocr_text_replacements(raw_title)
        if isinstance(title_candidate, dict):
            title_candidate = {**title_candidate, "text": raw_title}

    if not raw_title:
        confidence_detail = build_confidence_detail(None, 0.0, None, ocr_quality)
        return {
            "raw_title": None,
            "name": UNKNOWN_NAME,
            "display_title": UNKNOWN_NAME,
            "standard_name": UNKNOWN_TYPE,
            "matched_standard_name": None,
            "category": UNKNOWN_TYPE,
            "matched_term": None,
            "confidence": 0.0,
            "confidence_detail": confidence_detail,
            "method": "no_title",
        }

    best_match, best_score, matched_term = find_best_doc_type(raw_title)
    matched_standard_name = best_match["name"] if best_match and best_score >= threshold else None
    category = best_match["category"] if matched_standard_name else UNKNOWN_TYPE
    method = "header_match" if matched_standard_name else "raw_header"
    conflict_info = analyze_standard_title_conflicts(
        context_text or raw_title,
        matched_standard_name,
    )
    confidence_detail = build_confidence_detail(
        title_candidate if isinstance(title_candidate, dict) else None,
        best_score,
        matched_standard_name,
        ocr_quality,
        conflict_info=conflict_info,
        matched_term=matched_term,
    )

    if method == "raw_header" and confidence_detail["final_confidence"] < RAW_HEADER_MIN_CONFIDENCE:
        confidence_detail["notes"].append(
            f"raw_header 置信度低于 {RAW_HEADER_MIN_CONFIDENCE}，归入未知类"
        )
        return {
            "raw_title": None,
            "name": UNKNOWN_NAME,
            "display_title": UNKNOWN_NAME,
            "standard_name": UNKNOWN_TYPE,
            "matched_standard_name": None,
            "category": UNKNOWN_TYPE,
            "matched_term": matched_term,
            "confidence": 0.0,
            "confidence_detail": confidence_detail,
            "method": "low_confidence_raw_header",
            "rejected_title": raw_title,
        }

    if method == "header_match" and confidence_detail["final_confidence"] < RAW_HEADER_MIN_CONFIDENCE:
        confidence_detail["notes"].append(
            f"header_match 置信度低于 {RAW_HEADER_MIN_CONFIDENCE}，归入未知类"
        )
        return {
            "raw_title": None,
            "name": UNKNOWN_NAME,
            "display_title": UNKNOWN_NAME,
            "standard_name": UNKNOWN_TYPE,
            "matched_standard_name": None,
            "category": UNKNOWN_TYPE,
            "matched_term": matched_term,
            "confidence": 0.0,
            "confidence_detail": confidence_detail,
            "method": "low_confidence_header_match",
            "rejected_title": raw_title,
        }

    result = {
        "raw_title": raw_title,
        "name": raw_title,
        "display_title": raw_title,
        "standard_name": raw_title,
        "matched_standard_name": matched_standard_name,
        "category": category,
        "matched_term": matched_term,
        "confidence": confidence_detail["final_confidence"],
        "confidence_detail": confidence_detail,
        "method": method,
    }
    return result


def fallback_classify_text(full_text: str) -> dict:
    """标题匹配失败时，用整页文本关键词做简单兜底判断。"""
    normalized = normalize_text(full_text)

    for rule in FALLBACK_RULES:
        hit_count = sum(1 for keyword in rule["keywords"] if keyword in normalized)
        if hit_count >= 2:
            confidence = min(0.6 + hit_count * 0.08, 0.85)
            return {
                "raw_title": None,
                "name": rule["standard_name"],
                "standard_name": rule["standard_name"],
                "category": rule["category"],
                "confidence": round(confidence, 4),
                "confidence_detail": {
                    "final_confidence": round(confidence, 4),
                    "title_score": 0.0,
                    "match_score": 0.0,
                    "ocr_score": 0.0,
                    "penalty": 0.0,
                    "reason": "text_fallback",
                    "notes": ["整页文本关键词兜底判断"],
                },
                "method": "text_fallback",
            }

    return {
        "raw_title": None,
        "name": UNKNOWN_NAME,
        "standard_name": UNKNOWN_TYPE,
        "category": UNKNOWN_TYPE,
        "confidence": 0.0,
        "confidence_detail": {
            "final_confidence": 0.0,
            "title_score": 0.0,
            "match_score": 0.0,
            "ocr_score": 0.0,
            "penalty": 0.0,
            "reason": "unknown",
            "notes": ["未能通过标题或文本规则判断"],
        },
        "method": "unknown",
    }


def classify_page(
    title_candidate: dict | None,
    full_text: str,
    threshold: float = 0.65,
    ocr_quality: dict | None = None,
) -> dict:
    """根据标题候选得到页面级目录节点；无可靠表头则进入未知类。"""
    classification = normalize_doc_type(
        title_candidate,
        threshold=threshold,
        ocr_quality=ocr_quality,
        context_text=full_text,
    )

    return classification


def create_ocr() -> Any:
    """创建旧版 PaddleOCR 实例；新主流程使用 RapidOCR。"""
    global PaddleOCR
    if PaddleOCR is None:
        try:
            PaddleOCR = getattr(import_module("paddleocr"), "PaddleOCR")
        except (ImportError, AttributeError) as exc:
            raise RuntimeError(
                "当前环境未安装可选依赖 PaddleOCR。"
                "请运行 batch_analyze_rapidocr.py；只有兼容旧流程时才需要安装 PaddleOCR。"
            ) from exc

    PADDLEX_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    PADDLE_HOME_DIR.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(PADDLEX_CACHE_DIR))
    os.environ["USERPROFILE"] = str(PADDLE_HOME_DIR)
    return PaddleOCR(
        lang="ch",
        text_detection_model_name="PP-OCRv4_mobile_det",
        text_recognition_model_name="PP-OCRv4_mobile_rec",
        device="cpu",
        enable_mkldnn=False,
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
    )


def run_ocr(
    image_path: Path,
    page_number: int,
    ocr: Any | None = None,
) -> list[dict]:
    """调用 PaddleOCR 识别图片文字，并整理成统一 OCR block。"""
    ocr = ocr or create_ocr()

    if hasattr(ocr, "predict"):
        raw_result = ocr.predict(str(image_path))
    else:
        raw_result = ocr.ocr(str(image_path), cls=True)

    return collect_ocr_blocks(raw_result, page_number)


def analyze_image(
    image_path: Path,
    page_number: int = 1,
    top_ratio: float = 0.3,
    ocr: Any | None = None,
    max_side: int | None = None,
) -> dict:
    """分析单张病历图片，完成 OCR、标题候选提取和页面级分类。"""
    ocr_image_path = prepare_image_for_ocr(image_path, max_side=max_side)
    image_width, image_height = get_image_size(ocr_image_path)
    ocr_blocks = run_ocr(ocr_image_path, page_number=page_number, ocr=ocr)
    header_blocks = extract_header_blocks(ocr_blocks, image_height, top_ratio=top_ratio)
    content_region = get_content_region(ocr_blocks)
    ocr_quality = get_ocr_quality(ocr_blocks)
    layout_info = detect_landscape_form_layout(
        image_width,
        image_height,
        content_region,
        ocr_blocks,
    )
    full_text = join_text(ocr_blocks)
    header_text = join_text(header_blocks)
    title_candidate = extract_title_candidate(header_blocks, image_width, image_height)
    classification = classify_page(title_candidate, full_text, ocr_quality=ocr_quality)
    if layout_info["is_landscape_form"]:
        classification = build_landscape_form_classification(layout_info)
        title_candidate = None

    return {
        "page": page_number,
        "image": str(image_path),
        "ocr_image": str(ocr_image_path),
        "image_width": image_width,
        "image_height": image_height,
        "layout_info": layout_info,
        "content_region": content_region,
        "ocr_quality": ocr_quality,
        "ocr_blocks": ocr_blocks,
        "header_text": header_text,
        "full_text": full_text,
        "title_candidate": title_candidate,
        "classification": classification,
        "continuation_signals": detect_continuation_signals(full_text),
    }


def analyze_image_header_only(
    image_path: Path,
    page_number: int = 1,
    ocr: Any | None = None,
    quick_max_side: int | None = 1600,
    quick_crop_ratio: float = 0.45,
) -> dict:
    """只 OCR 缩小后的页面上部区域，用于快速寻找可靠表头。"""
    ocr_image_path = prepare_header_crop_for_ocr(
        image_path,
        max_side=quick_max_side,
        crop_ratio=quick_crop_ratio,
    )
    image_width, image_height = get_image_size(ocr_image_path)
    ocr_blocks = run_ocr(ocr_image_path, page_number=page_number, ocr=ocr)
    content_region = get_content_region(ocr_blocks)
    ocr_quality = get_ocr_quality(ocr_blocks)
    layout_info = detect_landscape_form_layout(
        image_width,
        image_height,
        content_region,
        ocr_blocks,
        allow_wide_saved_form=False,
    )
    header_text = join_text(ocr_blocks)
    title_candidate = extract_title_candidate(
        ocr_blocks,
        image_width,
        image_height,
        min_score=_cfg["thresholds"]["title_candidate_min_score"],
    )
    classification = normalize_doc_type(
        title_candidate,
        threshold=_cfg["thresholds"]["standard_name_match"],
        ocr_quality=ocr_quality,
        context_text=header_text,
    )
    if layout_info["is_landscape_form"]:
        classification = build_landscape_form_classification(layout_info)
        title_candidate = None

    return {
        "page": page_number,
        "image": str(image_path),
        "ocr_image": str(ocr_image_path),
        "image_width": image_width,
        "image_height": image_height,
        "layout_info": layout_info,
        "content_region": content_region,
        "ocr_quality": ocr_quality,
        "ocr_blocks": ocr_blocks,
        "header_text": header_text,
        "full_text": header_text,
        "title_candidate": title_candidate,
        "classification": classification,
        "stage": "quick_header",
    }


def has_reliable_header_match(page_result: dict, threshold: float = 0.85) -> bool:
    """判断快速表头 OCR 是否已经得到足够可靠的文书名称。"""
    classification = page_result["classification"]
    return (
        classification["method"] == "header_match"
        and classification["confidence"] >= threshold
    )


def render_pdf_pages(
    pdf_path: Path,
    scale: float = 2.0,
    max_pages: int | None = None,
) -> list[Path]:
    """将 PDF 逐页渲染为图片，返回每一页图片的路径列表。"""
    import pypdfium2 as pdfium

    output_dir = PROJECT_DIR / ".paddlex_cache" / "rendered_pages" / pdf_path.stem
    output_dir.mkdir(parents=True, exist_ok=True)

    pdf = pdfium.PdfDocument(str(pdf_path))
    image_paths = []
    page_count = len(pdf) if max_pages is None else min(len(pdf), max_pages)

    for index in range(page_count):
        page = pdf[index]
        bitmap = page.render(scale=scale)
        image = bitmap.to_pil()
        image_path = output_dir / f"page_{index + 1:04d}.png"
        image.save(image_path)
        image_paths.append(image_path)

    return image_paths


def is_new_document_start(page_result: dict, is_first_page: bool) -> bool:
    """判断当前页是否是新文书开始页。"""
    if is_first_page:
        return True

    classification = page_result["classification"]
    title_candidate = page_result["title_candidate"]

    return (
        title_candidate is not None
        and classification["method"] == "header_match"
        and classification["confidence"] >= 0.65
    )


def segment_pages(page_results: list[dict]) -> list[dict]:
    """按新文书开始页判断结果合并跨页文书。"""
    documents = []
    current_doc = None

    for index, page_result in enumerate(page_results):
        page_number = page_result["page"]
        classification = page_result["classification"]
        new_document = is_new_document_start(page_result, is_first_page=(index == 0))

        if new_document:
            if current_doc:
                documents.append(current_doc)

            current_doc = {
                "start_page": page_number,
                "end_page": page_number,
                "raw_title": classification["raw_title"],
                "name": classification["name"],
                "standard_name": classification["standard_name"],
                "category": classification["category"],
                "confidence": classification["confidence"],
                "confidence_detail": classification.get("confidence_detail"),
                "method": classification["method"],
            }
        elif current_doc:
            current_doc["end_page"] = page_number
        else:
            current_doc = {
                "start_page": page_number,
                "end_page": page_number,
                "raw_title": None,
                "name": UNKNOWN_NAME,
                "standard_name": UNKNOWN_TYPE,
                "category": UNKNOWN_TYPE,
                "confidence": 0.0,
                "confidence_detail": build_confidence_detail(None, 0.0, None),
                "method": "unknown",
            }

    if current_doc:
        documents.append(current_doc)

    return documents


def simplify_page_result(page_result: dict) -> dict:
    """压缩页面结果，避免默认输出过多 OCR block。"""
    return {
        "page": page_result["page"],
        "image": page_result["image"],
        "ocr_image": page_result["ocr_image"],
        "image_width": page_result.get("image_width"),
        "image_height": page_result.get("image_height"),
        "layout_info": page_result.get("layout_info"),
        "content_region": page_result["content_region"],
        "ocr_quality": page_result["ocr_quality"],
        "header_text": page_result["header_text"],
        "title_candidate": page_result["title_candidate"],
        "classification": page_result["classification"],
        "stage": page_result.get("stage", "full_page"),
        "continuation_signals": page_result.get("continuation_signals"),
    }


def analyze_pdf(
    pdf_path: Path,
    top_ratio: float = 0.3,
    scale: float = 2.0,
    max_pages: int | None = None,
    ocr: Any | None = None,
    max_side: int | None = None,
) -> dict:
    """分析 PDF 病历：逐页 OCR、页面级分类，并合并为文书段。"""
    page_images = render_pdf_pages(pdf_path, scale=scale, max_pages=max_pages)
    ocr = ocr or create_ocr()
    page_results = []

    for index, image_path in enumerate(page_images, start=1):
        page_results.append(
            analyze_image(
                image_path,
                page_number=index,
                top_ratio=top_ratio,
                ocr=ocr,
                max_side=max_side,
            )
        )

    return {
        "file": str(pdf_path),
        "page_count": len(page_results),
        "documents": segment_pages(page_results),
        "pages": [simplify_page_result(page) for page in page_results],
    }


def analyze_file(
    file_path: Path,
    top_ratio: float = 0.3,
    scale: float = 2.0,
    max_pages: int | None = None,
    ocr: Any | None = None,
    max_side: int | None = None,
) -> dict:
    """根据输入文件类型选择分析方式：PDF 走多页流程，图片走单页流程。"""
    if file_path.suffix.lower() == ".pdf":
        return analyze_pdf(
            file_path,
            top_ratio=top_ratio,
            scale=scale,
            max_pages=max_pages,
            ocr=ocr,
            max_side=max_side,
        )

    page_result = analyze_image(file_path, top_ratio=top_ratio, ocr=ocr, max_side=max_side)
    return {
        "file": str(file_path),
        "page_count": 1,
        "documents": segment_pages([page_result]),
        "pages": [simplify_page_result(page_result)],
    }


def parse_args() -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(description="识别病历表头，并用关键词做初步类别分类。")
    parser.add_argument("file", help="PDF 或图片路径，例如 ./record.pdf")
    parser.add_argument(
        "--top-ratio",
        type=float,
        default=0.3,
        help="取页面顶部多少比例作为表头区域，默认 0.3。",
    )
    parser.add_argument(
        "--scale",
        type=float,
        default=2.0,
        help="PDF 渲染比例，数值越大越清晰但越慢，默认 2.0。",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="最多分析 PDF 前多少页，默认不限制。",
    )
    return parser.parse_args()


def main() -> None:
    """脚本入口，校验文件路径并输出 JSON 分析结果。"""
    args = parse_args()
    file_path = Path(args.file).expanduser().resolve()

    if not file_path.exists():
        raise FileNotFoundError(f"找不到文件：{file_path}")

    result = analyze_file(
        file_path,
        top_ratio=args.top_ratio,
        scale=args.scale,
        max_pages=args.max_pages,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()




