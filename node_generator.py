# -*- coding: utf-8 -*-

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from analysis import (
    INSTITUTION_SUFFIXES,
    load_document_types,
    looks_like_document_title,
    normalize_text,
)
from config_loader import get_config

_cfg = get_config()


DEFAULT_MAPPING_PATH = Path(__file__).resolve().parent / "node_mapping.json"
TRAILING_PARENTHESES_PATTERN = re.compile(r"\s*[（(][^（）()]*[）)]\s*$")
# 来自 config.json: thresholds.reliable_title / thresholds.suspicious_title
RELIABLE_TITLE_THRESHOLD: float = _cfg["thresholds"]["reliable_title"]
# 低置信度候选只有达到此阈值才视为可疑新文书边界，低于此值按续页处理
SUSPICIOUS_TITLE_CONFIDENCE: float = _cfg["thresholds"]["suspicious_title"]


def reload_config() -> None:
    """重新读取 config.json 并刷新本模块的阈值常量，供每次分析开始前调用。"""
    global _cfg, RELIABLE_TITLE_THRESHOLD, SUSPICIOUS_TITLE_CONFIDENCE
    _cfg = get_config()
    RELIABLE_TITLE_THRESHOLD = _cfg["thresholds"]["reliable_title"]
    SUSPICIOUS_TITLE_CONFIDENCE = _cfg["thresholds"]["suspicious_title"]


def load_node_mapping(path: Path = DEFAULT_MAPPING_PATH) -> dict:
    """读取节点命名配置，兼容Windows UTF-8 BOM。"""
    return json.loads(path.read_text(encoding="utf-8-sig"))


def get_classification(page: dict[str, Any]) -> dict:
    return page.get("classification", page)


def get_final_confidence(page: dict[str, Any]) -> float:
    classification = get_classification(page)
    value = classification.get("confidence_detail", {}).get(
        "final_confidence",
        classification.get("confidence", 0.0),
    )
    return float(value or 0.0)


def get_detected_title(page: dict[str, Any]) -> str | None:
    """优先返回OCR检测到的原始表头，其次使用识别名称。"""
    classification = get_classification(page)
    raw_title = classification.get("raw_title") or page.get("raw_title")
    recognized_name = classification.get("name") or page.get("name")
    if raw_title:
        return str(raw_title).strip()
    if recognized_name and recognized_name != "未知类":
        return str(recognized_name).strip()
    return None


def _strip_brackets(text: str) -> str:
    """去掉括号和空白，用于后缀匹配（不改变原文）。"""
    return re.sub(r"[（）()\s]", "", text)


def remove_trailing_parenthetical(title: str) -> str:
    """去掉标题末尾的科室、用途等括号说明，用于同名节点归并。"""
    previous = title.strip()
    while True:
        current = TRAILING_PARENTHESES_PATTERN.sub("", previous).strip()
        if current == previous or not current:
            return previous
        previous = current


def _strip_institution_prefix(title: str) -> str:
    """去掉标题前的医院/机构名称前缀，例如"XX医院护理计划单"→"护理计划单"。"""
    compact = re.sub(r"\s+", "", title)
    for suffix in INSTITUTION_SUFFIXES:
        idx = compact.rfind(suffix)
        if idx <= 0:
            continue
        after = compact[idx + len(suffix):].strip("：:，,。.;；-—_ ")
        if after:
            return after
    return title


def resolve_node_name(recognized_name: str | None, mapping: dict) -> str:
    """保留识别表头，仅按配置处理明确同名变体和末尾括号说明。"""
    if not recognized_name or recognized_name == "未知类":
        return mapping.get("unknown_node", "其他记录")

    title = _strip_institution_prefix(str(recognized_name).strip())
    aliases = mapping.get("exact_aliases", {})

    after = aliases.get(title, title)
    alias_fired = after != title
    title = after

    # 前缀归一：标题以某个 alias key 开头且后接分隔符时，归入对应节点。
    # 处理轻量 OCR 模型将副标题/水印读入表头的情况（如"检验报告单-STATAUT0..."）。
    if not alias_fired:
        _SEPARATORS = set("-—–_/（( \t")
        for key in sorted(aliases, key=len, reverse=True):
            klen = len(key)
            if title.startswith(key) and len(title) > klen and title[klen] in _SEPARATORS:
                title = aliases[key]
                alias_fired = True
                break

    if mapping.get("strip_trailing_parenthetical", True):
        title = remove_trailing_parenthetical(title)

    after = aliases.get(title, title)
    if after != title:
        alias_fired = True
    title = after

    # 后缀同义词归一：将各医院的词形变体（评估表/评估记录等）统一为规范后缀词，
    # 再交由 suffix_normalization 完成节点名映射。
    # exact_alias 已命中时跳过，避免覆盖已规范化的节点名。
    suffix_synonyms = mapping.get("suffix_synonyms", {})
    if suffix_synonyms and not alias_fired:
        best_len = 0
        best_canonical = None
        for variant, canonical in suffix_synonyms.items():
            if title.endswith(variant) and title != variant and len(variant) > best_len:
                best_len = len(variant)
                best_canonical = canonical
        if best_canonical:
            title = title[:-best_len] + best_canonical

    # 前缀/后缀模式归一：将特定前缀或后缀的文书名归入对应父节点。
    # exact_alias 已命中时跳过，避免将 alias 后的结果再次归类。
    # 在 suffix_normalization 之前运行，优先级高于通用后缀规则。
    if not alias_fired:
        for rule in mapping.get("prefix_suffix_normalization", []):
            pattern = rule.get("pattern", "")
            target = rule.get("target", "")
            if not pattern or not target or title == target:
                continue
            rtype = rule.get("type", "contains")
            if rtype == "prefix" and title.startswith(pattern) and len(title) > len(pattern):
                return target
            if rtype == "suffix" and title.endswith(pattern) and len(title) > len(pattern):
                return target
            if rtype == "contains" and pattern in title and len(title) > len(pattern):
                return target

    # 后缀归一：长标题以已知文书类型后缀结尾时归入对应标准节点
    # 取最长匹配后缀，避免短后缀提前截断
    suffix_norms = mapping.get("suffix_normalization", {})
    if suffix_norms:
        norm_title = _strip_brackets(title)
        best_len = 0
        best_name = None
        for suffix, standard_name in suffix_norms.items():
            norm_suffix = _strip_brackets(suffix)
            if (
                norm_title.endswith(norm_suffix)
                and norm_title != norm_suffix
                and len(norm_suffix) > best_len
            ):
                best_len = len(norm_suffix)
                best_name = standard_name
        if best_name:
            return best_name

    # 最终过滤：既不符合文书标题结构、又不是已知标准文书名的识别结果归入"其他记录"。
    # 避免非标题内容（如"次住院"）单独成为节点名，同时保留无标准后缀的合法文书
    # （如"麻醉风险监测与调控"）。
    known_doc_names = frozenset(normalize_text(dt["name"]) for dt in load_document_types())
    if not looks_like_document_title(title) and normalize_text(title) not in known_doc_names:
        return mapping.get("unknown_node", "其他记录")

    return title


def _is_reasonable_chinese_title(text: str) -> bool:
    """判断 rejected_title 是否是合理的中文文书标题，用于决定是否用它命名节点。
    排除纯数字/英文/符号噪声，要求至少含2个汉字且总长度≥3。
    """
    cleaned = re.sub(r"\s+", "", text)
    if len(cleaned) < 3:
        return False
    chinese_count = sum(1 for ch in cleaned if "一" <= ch <= "鿿")
    return chinese_count >= 2


def get_page_number(page: dict[str, Any]) -> int:
    return int(page.get("page", page.get("page_number", 0)))


def get_page_id(page: dict[str, Any]) -> str:
    return page.get("page_id", f"page_{get_page_number(page):04d}")


def has_reliable_title(page: dict[str, Any]) -> bool:
    """只有达到阈值的正式标题才允许创建自动文书节点。"""
    classification = get_classification(page)
    method = classification.get("method", "")
    name = classification.get("name")
    title = get_detected_title(page)
    # ≤2字的标题是表单区域标签（如"麻醉"、"手术"），不作为文书边界
    if title and len(re.sub(r"\s+", "", title)) <= 2:
        return False
    return (
        bool(title)
        and name not in (None, "未知类")
        and method not in {
            "no_title",
            "low_confidence_raw_header",
            "low_confidence_header_match",
            "landscape_form_manual_review",
        }
        and get_final_confidence(page) >= RELIABLE_TITLE_THRESHOLD
    )


def has_suspicious_title(page: dict[str, Any]) -> bool:
    """判断页面是否存在足够可信的新文书边界证据。

    横向版式页无条件可疑；低置信度候选只有达到 SUSPICIOUS_TITLE_CONFIDENCE
    才触发，低于阈值的噪声不应打断续页链。
    """
    classification = get_classification(page)
    method = classification.get("method", "")
    if method == "landscape_form_manual_review":
        return True
    if method in {"low_confidence_raw_header", "low_confidence_header_match"}:
        return get_final_confidence(page) >= SUSPICIOUS_TITLE_CONFIDENCE
    return False


def can_be_continuation(page: dict[str, Any]) -> bool:
    """没有可靠表头，且置信度不足以构成新文书边界，可作为前一节点的续页候选。

    涵盖两种情况：纯无标题页（no_title）、低置信度噪声页（低于阈值的
    low_confidence_raw_header / low_confidence_header_match）。
    """
    return not has_reliable_title(page) and not has_suspicious_title(page)


def get_continuation_signals(page: dict[str, Any]) -> dict:
    """从页面结果中读取续页信号，兼容旧 JSON（无此字段时返回无信号）。"""
    signals = page.get("continuation_signals")
    if isinstance(signals, dict):
        return signals
    classification = get_classification(page)
    signals = classification.get("continuation_signals")
    if isinstance(signals, dict):
        return signals
    return {"has_signal": False, "signal_type": None, "signal_text": None}


def make_page_relation(page: dict, role: str, method: str, need_review: bool) -> dict:
    return {
        "page_id": get_page_id(page),
        "page_number": get_page_number(page),
        "role": role,
        "assignment_method": method,
        "assignment_confidence": get_final_confidence(page),
        "need_review": need_review,
    }


def create_node_record(
    node_name: str,
    page: dict,
    role: str,
    assignment_method: str,
    need_review: bool,
) -> dict:
    title = get_detected_title(page)
    return {
        "name": node_name,
        "pages_raw": [page],
        "page_relations": [
            make_page_relation(page, role, assignment_method, need_review)
        ],
        "source_titles": [title] if title else [],
        "need_review": need_review,
    }


def append_page_to_node(
    node: dict,
    page: dict,
    role: str,
    assignment_method: str,
    need_review: bool,
) -> None:
    node["pages_raw"].append(page)
    node["page_relations"].append(
        make_page_relation(page, role, assignment_method, need_review)
    )
    title = get_detected_title(page)
    if title and title not in node["source_titles"]:
        node["source_titles"].append(title)
    node["need_review"] = node["need_review"] or need_review


def finalize_node(node: dict, index: int, unknown_node: str) -> dict:
    pages = node["pages_raw"]
    page_ids = [get_page_id(page) for page in pages]
    page_numbers = [get_page_number(page) for page in pages]
    confidences = [get_final_confidence(page) for page in pages]
    return {
        "node_id": f"node_{index:04d}",
        "name": node["name"],
        "page_count": len(pages),
        "page_ids": page_ids,
        "start_page": min(page_numbers),
        "end_page": max(page_numbers),
        "root_page_id": page_ids[0],
        "source_titles": node["source_titles"],
        "confidence": round(sum(confidences) / len(confidences), 4),
        "status": (
            "need_review"
            if node["need_review"] or node["name"] == unknown_node
            else "auto_confirmed"
        ),
        "source": "auto",
        "pages": node["page_relations"],
    }


def is_ordered_pdf(page_results: list[dict[str, Any]]) -> bool:
    """只有同一个PDF来源的页面才能自动使用前页继承规则。"""
    if not page_results:
        return False
    source_file_ids = {page.get("source_file_id") for page in page_results}
    return (
        all(page.get("source_type") == "pdf" for page in page_results)
        and len(source_file_ids) == 1
        and None not in source_file_ids
    )


def generate_pdf_nodes(page_results: list[dict[str, Any]], mapping: dict) -> list[dict]:
    """按PDF页序切分节点，低置信疑似表头绝不继承上一节点。"""
    unknown_node = mapping.get("unknown_node", "其他记录")
    ordered_pages = sorted(page_results, key=get_page_number)
    nodes: list[dict] = []
    current_node: dict | None = None
    previous_page_number: int | None = None

    for page in ordered_pages:
        page_number = get_page_number(page)
        is_contiguous = (
            previous_page_number is not None
            and page_number == previous_page_number + 1
        )

        if has_reliable_title(page):
            node_name = resolve_node_name(get_detected_title(page), mapping)
            if current_node and is_contiguous and current_node["name"] == node_name:
                append_page_to_node(
                    current_node,
                    page,
                    role="repeated_header",
                    assignment_method="same_header_continuation",
                    need_review=False,
                )
            else:
                current_node = create_node_record(
                    node_name,
                    page,
                    role="root",
                    assignment_method="reliable_header",
                    need_review=False,
                )
                nodes.append(current_node)
        elif has_suspicious_title(page):
            # 低置信度命中与当前节点同名的文书类型时，作为续页而非新节点
            rejected_title = get_classification(page).get("rejected_title")
            if (
                current_node
                and is_contiguous
                and rejected_title
                and resolve_node_name(rejected_title, mapping) == current_node["name"]
            ):
                append_page_to_node(
                    current_node,
                    page,
                    role="continuation_candidate",
                    assignment_method="low_confidence_same_type",
                    need_review=True,
                )
            else:
                # rejected_title 是合理的中文标题时，用它命名节点而非"其他记录"，
                # 保留 need_review=True 供人工确认
                node_name = unknown_node
                if rejected_title and _is_reasonable_chinese_title(rejected_title):
                    node_name = resolve_node_name(rejected_title, mapping)
                current_node = create_node_record(
                    node_name,
                    page,
                    role="suspected_root",
                    assignment_method="low_confidence_boundary",
                    need_review=True,
                )
                nodes.append(current_node)
        elif can_be_continuation(page) and current_node and is_contiguous:
            signals = get_continuation_signals(page)
            if signals.get("has_signal"):
                append_page_to_node(
                    current_node,
                    page,
                    role="confirmed_continuation",
                    assignment_method="continuation_signal",
                    need_review=False,
                )
            else:
                append_page_to_node(
                    current_node,
                    page,
                    role="continuation_candidate",
                    assignment_method="previous_node_inherit",
                    need_review=True,
                )
        else:
            current_node = create_node_record(
                unknown_node,
                page,
                role="unassigned",
                assignment_method="no_previous_node",
                need_review=True,
            )
            nodes.append(current_node)

        previous_page_number = page_number

    return [
        finalize_node(node, index, unknown_node)
        for index, node in enumerate(nodes, start=1)
    ]


def generate_unordered_image_nodes(
    page_results: list[dict[str, Any]],
    mapping: dict,
) -> list[dict]:
    """无序图片不继承上一页，只按同名表头归并。"""
    unknown_node = mapping.get("unknown_node", "其他记录")
    grouped: dict[str, list[dict]] = {}
    for page in page_results:
        node_name = resolve_node_name(get_detected_title(page), mapping)
        grouped.setdefault(node_name, []).append(page)

    ordered_groups = sorted(
        grouped.items(),
        key=lambda item: min(get_page_number(page) for page in item[1]),
    )
    nodes = []
    for index, (node_name, pages) in enumerate(ordered_groups, start=1):
        record = create_node_record(
            node_name,
            pages[0],
            role="root" if node_name != unknown_node else "unassigned",
            assignment_method="same_title_group" if node_name != unknown_node else "unknown_image",
            need_review=node_name == unknown_node,
        )
        for page in pages[1:]:
            append_page_to_node(
                record,
                page,
                role="same_title_page",
                assignment_method="same_title_group",
                need_review=node_name == unknown_node,
            )
        nodes.append(finalize_node(record, index, unknown_node))
    return nodes


def merge_same_name_nodes(nodes: list[dict]) -> list[dict]:
    """将所有同名节点合并为单个节点，页面按页码重新排序。

    非连续合并（中间夹有其他文书）的节点自动标记为 need_review。
    保留同名节点中第一个出现的 node_id。
    """
    grouped: dict[str, list[dict]] = {}
    order: list[str] = []
    for node in nodes:
        name = node["name"]
        if name not in grouped:
            grouped[name] = []
            order.append(name)
        grouped[name].append(node)

    merged: list[dict] = []
    for name in order:
        group = grouped[name]
        if len(group) == 1:
            merged.append(group[0])
            continue

        all_page_relations: list[dict] = []
        for node in group:
            all_page_relations.extend(node["pages"])
        all_page_relations.sort(key=lambda p: p["page_number"])

        page_ids = [p["page_id"] for p in all_page_relations]
        page_numbers = [p["page_number"] for p in all_page_relations]

        seen: set[str] = set()
        merged_titles: list[str] = []
        for node in group:
            for t in node["source_titles"]:
                if t not in seen:
                    seen.add(t)
                    merged_titles.append(t)

        avg_confidence = round(
            sum(node["confidence"] for node in group) / len(group), 4
        )

        any_need_review = any(node["status"] == "need_review" for node in group)
        is_contiguous = all(
            page_numbers[i + 1] == page_numbers[i] + 1
            for i in range(len(page_numbers) - 1)
        )

        merged.append({
            "node_id": group[0]["node_id"],
            "name": name,
            "page_count": len(all_page_relations),
            "page_ids": page_ids,
            "start_page": page_numbers[0],
            "end_page": page_numbers[-1],
            "root_page_id": page_ids[0],
            "source_titles": merged_titles,
            "confidence": avg_confidence,
            "status": "need_review" if (any_need_review or not is_contiguous) else "auto_confirmed",
            "source": "auto",
            "pages": all_page_relations,
        })

    return merged


def generate_document_nodes(
    page_results: list[dict[str, Any]],
    mapping_path: Path = DEFAULT_MAPPING_PATH,
) -> list[dict]:
    """PDF按页序切分；无序图片仅按同名表头归并；同名节点最终合并。"""
    mapping = load_node_mapping(mapping_path)
    if is_ordered_pdf(page_results):
        nodes = generate_pdf_nodes(page_results, mapping)
    else:
        nodes = generate_unordered_image_nodes(page_results, mapping)
    nodes = merge_same_name_nodes(nodes)
    unknown_node = mapping.get("unknown_node", "其他记录")
    regular = [n for n in nodes if n["name"] != unknown_node]
    unknown = [n for n in nodes if n["name"] == unknown_node]
    return regular + unknown



