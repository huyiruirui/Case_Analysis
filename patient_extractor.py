# -*- coding: utf-8 -*-

from __future__ import annotations

import re
from typing import Any

from config_loader import get_config

_cfg = get_config()["patient_info"]

# 来自 config.json: patient_info.name_regex
PATIENT_NAME_PATTERN = re.compile(_cfg["name_regex"])

# 来自 config.json: patient_info.record_number_patterns
RECORD_NUMBER_PATTERNS = [re.compile(p) for p in _cfg["record_number_patterns"]]

# 来自 config.json: patient_info.name_blocklist
# 这些词可能紧跟在"姓名："之后（下一字段的标签），不是真实姓名
_NAME_BLOCKLIST = frozenset(_cfg["name_blocklist"])

# 3个及以上连续相同字符（OCR对涂黑区域的典型噪声输出）
_REPEATED_CHAR = re.compile(r"(.)\1{2,}")

# 病案号不应以 YYYY-MM-DD 日期格式开头（OCR误读入院/出院时间的常见错误）
_DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}")


def reload_config() -> None:
    """重新读取 config.json 并刷新本模块从 patient_info 派生的所有常量，供每次分析开始前调用。"""
    global _cfg, PATIENT_NAME_PATTERN, RECORD_NUMBER_PATTERNS, _NAME_BLOCKLIST
    _cfg = get_config()["patient_info"]
    PATIENT_NAME_PATTERN = re.compile(_cfg["name_regex"])
    RECORD_NUMBER_PATTERNS = [re.compile(p) for p in _cfg["record_number_patterns"]]
    _NAME_BLOCKLIST = frozenset(_cfg["name_blocklist"])


def _is_plausible_name(text: str) -> bool:
    """姓名合理性校验：过滤表单标签和OCR噪声字符。"""
    if not text:
        return False
    # 中文姓名通常2-5字，少数民族含中间点可到6字
    if not (2 <= len(text) <= 6):
        return False
    # 精确命中或包含已知表单字段标签（涂抹后OCR会把相邻标签拼入姓名字段）
    if text in _NAME_BLOCKLIST or any(kw in text for kw in _NAME_BLOCKLIST):
        return False
    # 3+连续相同字符 → 涂黑噪声
    if _REPEATED_CHAR.search(text):
        return False
    return True


def _is_plausible_record_number(text: str) -> bool:
    """病案号合理性校验：必须含数字，不能是全相同字符，不能是日期格式。"""
    if not text:
        return False
    # 全为同一字符（涂黑噪声或填充符）
    if len(set(text)) <= 1:
        return False
    # 至少含一个数字
    if not any(c.isdigit() for c in text):
        return False
    # YYYY-MM-DD 开头 → 入院/出院时间被误读为病案号
    if _DATE_PREFIX.match(text):
        return False
    return True


def extract_patient_info(page_results: list[dict[str, Any]]) -> dict:
    """从高可信页面的OCR文本中初步提取姓名和病案号。"""
    name_candidates: list[dict] = []
    number_candidates: list[dict] = []

    for page in page_results:
        text = page.get("header_text") or page.get("full_text") or ""
        page_number = page.get("page", page.get("page_number"))

        name_match = PATIENT_NAME_PATTERN.search(text)
        if name_match:
            value = name_match.group(1)
            if _is_plausible_name(value):
                name_candidates.append({"value": value, "source_page": page_number})

        for pattern in RECORD_NUMBER_PATTERNS:
            number_match = pattern.search(text)
            if number_match:
                value = number_match.group(1)
                if _is_plausible_record_number(value):
                    number_candidates.append({"value": value, "source_page": page_number})
                break

    names = {item["value"] for item in name_candidates}
    numbers = {item["value"] for item in number_candidates}
    name = name_candidates[0] if name_candidates else None
    number = number_candidates[0] if number_candidates else None

    return {
        "patient_name": name["value"] if name else None,
        "medical_record_number": number["value"] if number else None,
        "source_page": name["source_page"] if name else (number["source_page"] if number else None),
        "confidence": 1.0 if len(names) <= 1 and len(numbers) <= 1 and (name or number) else 0.0,
        "need_review": len(names) > 1 or len(numbers) > 1 or not (name and number),
        "name_candidates": name_candidates,
        "number_candidates": number_candidates,
    }
