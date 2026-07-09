# -*- coding: utf-8 -*-

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Iterable
from uuid import uuid4

import analysis
import batch_analyze_rapidocr
import node_generator
import ocr_engine
import patient_extractor
from analysis import PADDLEX_CACHE_DIR
from input_parser import prepare_pages
from node_generator import generate_document_nodes
from ocr_engine import AnalysisCancelledError, RapidOCREngine
from patient_extractor import extract_patient_info


def _reload_all_config() -> None:
    """每次分析开始前重新读取 config.json，让维护界面里的改动无需重启服务即可生效。

    各模块在导入时把 config.json 的值拆成了自己的模块级常量（阈值、正则、关键词表等），
    这里逐个调用它们的 reload_config() 重新赋值，而不是指望重新赋值 config_loader 内部
    的缓存就能自动传播——Python 的模块级常量是值拷贝，不会跟着源头字典变化。
    """
    analysis.reload_config()
    node_generator.reload_config()
    ocr_engine.reload_config()
    patient_extractor.reload_config()
    batch_analyze_rapidocr.reload_config()

# 分析完成后立即删除的中间文件目录（前端不需要访问这些文件）
_OCR_INTERMEDIATE_DIRS = ("header_crops", "rotated_header_crops", "resized_images")


def cleanup_ocr_intermediates() -> None:
    """清理本次分析产生的 OCR 中间文件（表头裁剪图、旋转图、缩放图）。

    这些文件在分析完成后不再被访问，直接删除整个子目录。
    由于 node_viewer_server.py 的 analyze_lock 保证同时只有一个分析任务，
    删除整个目录不存在并发冲突。
    """
    for subdir in _OCR_INTERMEDIATE_DIRS:
        target = PADDLEX_CACHE_DIR / subdir
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
            print(f"[cleanup] 已清理中间文件目录：{subdir}", flush=True)


def generate_case_nodes(
    input_files: str | Path | Iterable[str | Path],
    pdf_scale: float = 2.0,
    cancel_event=None,
) -> dict:
    """统一入口：接收PDF或图片并返回患者、节点和页面结果。"""
    _reload_all_config()
    pages = prepare_pages(input_files, pdf_scale=pdf_scale)
    engine = RapidOCREngine()
    try:
        page_results = engine.analyze_pages(pages, cancel_event=cancel_event)
    finally:
        cleanup_ocr_intermediates()
    patient = extract_patient_info(page_results)
    nodes = generate_document_nodes(page_results)

    page_assignments = {}
    for node in nodes:
        for relation in node.get("pages", []):
            page_assignments[relation["page_id"]] = {
                **relation,
                "node_id": node["node_id"],
                "node_name": node["name"],
            }

    simplified_pages = []
    for page, result in zip(pages, page_results):
        classification = result["classification"]
        assignment = page_assignments.get(page["page_id"], {})
        simplified_pages.append(
            {
                **page,
                "raw_title": classification.get("raw_title"),
                "recognized_name": classification.get("name"),
                "matched_standard_name": classification.get("matched_standard_name"),
                "classification_method": classification.get("method"),
                "rejected_title": classification.get("rejected_title"),
                "node_id": assignment.get("node_id"),
                "node_name": assignment.get("node_name"),
                "page_role": assignment.get("role", "unassigned"),
                "assignment_method": assignment.get("assignment_method"),
                "assignment_confidence": assignment.get("assignment_confidence", 0.0),
                "need_review": assignment.get("need_review", True),
                "rotation_applied": result.get("orientation_info", {}).get("rotation_applied", 0),
                "ocr_model": result.get("ocr_model"),
                "stage": result.get("stage"),
                "ocr_seconds": result.get("timing", {}).get("ocr_seconds"),
                "confidence": classification.get("confidence_detail", {}).get(
                    "final_confidence", classification.get("confidence", 0.0)
                ),
                "status": (
                    "need_review"
                    if assignment.get("need_review", True)
                    else "auto_confirmed"
                ),
            }
        )

    return {
        "case_id": f"case_{uuid4().hex}",
        "patient": patient,
        "nodes": nodes,
        "pages": simplified_pages,
    }

