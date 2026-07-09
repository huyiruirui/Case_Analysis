# -*- coding: utf-8 -*-

from __future__ import annotations

from pathlib import Path
from typing import Any

from batch_analyze_rapidocr import (
    analyze_image_header_only,
    collect_rapidocr_blocks,
    create_rapidocr,
    create_rapidocr_v5_mobile,
    create_rapidocr_v6_tiny,
)
from config_loader import get_config

_cfg = get_config()

# v6 tiny 置信度低于此值时触发 v5 mobile 复核（来自 config.json: ocr.fallback_threshold）
_HYBRID_FALLBACK_THRESHOLD: float = _cfg["ocr"]["fallback_threshold"]
# 直接上传图片（非PDF）裁剪表头前的预降采样宽度上限，PDF页面不使用这个值
_UPLOADED_IMAGE_MAX_WIDTH: int = _cfg["ocr"]["uploaded_image_max_width"]


def reload_config() -> None:
    """重新读取 config.json 并刷新本模块的阈值常量，供每次分析开始前调用。"""
    global _cfg, _HYBRID_FALLBACK_THRESHOLD, _UPLOADED_IMAGE_MAX_WIDTH
    _cfg = get_config()
    _HYBRID_FALLBACK_THRESHOLD = _cfg["ocr"]["fallback_threshold"]
    _UPLOADED_IMAGE_MAX_WIDTH = _cfg["ocr"]["uploaded_image_max_width"]


def _get_final_confidence(result: dict) -> float:
    cls = result.get("classification", {})
    return (
        cls.get("confidence_detail", {}).get("final_confidence")
        or cls.get("confidence", 0.0)
        or 0.0
    )


class RapidOCREngine:
    """项目统一OCR入口：v6 tiny 为主，置信度不足时自动回退 v5 mobile 复核。"""

    def __init__(
        self,
        quick_max_side: int | None = None,
        quick_crop_ratio: float | None = None,
    ):
        # 默认值不用参数默认表达式（那样只在类定义时求值一次，等于又缓存了旧配置），
        # 改成在 __init__ 内部读取当前的 _cfg（由 reload_config() 负责在每次
        # 分析开始前刷新），保证不传参数时也能拿到最新配置。
        self.quick_max_side = quick_max_side if quick_max_side is not None else _cfg["ocr"]["max_side"]
        self.quick_crop_ratio = quick_crop_ratio if quick_crop_ratio is not None else _cfg["ocr"]["header_crop_ratio"]
        self._ocr_primary = create_rapidocr_v6_tiny()
        self._ocr_fallback = create_rapidocr_v5_mobile()

    def analyze_page(self, page: dict[str, Any]) -> dict:
        img_path = Path(page["image_path"])
        pnum = int(page["page_number"])
        # 只有直接上传的图片才需要预降采样；PDF渲染出来的页面分辨率已经受
        # pdf_scale 控制，不传这个参数（None），行为和之前完全一样
        pre_resize_width = _UPLOADED_IMAGE_MAX_WIDTH if page.get("source_type") == "image" else None
        kwargs = {
            "page_number": pnum,
            "quick_max_side": self.quick_max_side,
            "quick_crop_ratio": self.quick_crop_ratio,
            "pre_resize_width": pre_resize_width,
        }

        result = analyze_image_header_only(img_path, ocr=self._ocr_primary, **kwargs)
        conf = _get_final_confidence(result)

        if conf < _HYBRID_FALLBACK_THRESHOLD:
            fallback = analyze_image_header_only(img_path, ocr=self._ocr_fallback, **kwargs)
            fallback_conf = _get_final_confidence(fallback)
            if fallback_conf > conf:
                result = fallback
                result["ocr_model"] = "v5_mobile_fallback"
            else:
                result["ocr_model"] = "v6_tiny_fallback_miss"
        else:
            result["ocr_model"] = "v6_tiny"

        result["page_id"] = page["page_id"]
        result["source_type"] = page["source_type"]
        result["source_file_id"] = page["source_file_id"]
        result["original_file_path"] = page["original_file_path"]
        return result

    def analyze_pages(self, pages: list[dict], cancel_event=None) -> list[dict]:
        results = []
        for page in pages:
            if cancel_event is not None and cancel_event.is_set():
                raise AnalysisCancelledError("识别已被用户取消")
            results.append(self.analyze_page(page))
        return results


class AnalysisCancelledError(Exception):
    """用户主动取消识别任务时抛出。"""


__all__ = [
    "RapidOCREngine",
    "AnalysisCancelledError",
    "analyze_image_header_only",
    "collect_rapidocr_blocks",
    "create_rapidocr",
    "create_rapidocr_v5_mobile",
    "create_rapidocr_v6_tiny",
]
