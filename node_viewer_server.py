# -*- coding: utf-8 -*-

from __future__ import annotations

import argparse
import copy
import json
import mimetypes
import shutil
import socket
import sys
import threading
import webbrowser
from email.parser import BytesParser
from email.policy import default
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse
from uuid import uuid4

from analysis import PADDLEX_CACHE_DIR
from case_service import generate_case_nodes
from db import (
    compute_case_hash,
    delete_overrides, has_saved_overrides, init_db,
    load_case as load_case_from_db,
    load_override_dicts, save_case, save_overrides,
)
from ocr_engine import AnalysisCancelledError


PROJECT_DIR = Path(__file__).resolve().parent
VIEWER_DIR = PROJECT_DIR / "node_viewer"
UPLOAD_DIR = PROJECT_DIR / ".runtime_uploads"
ALLOWED_SUFFIXES = {".pdf", ".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
MAX_UPLOAD_BYTES = 500 * 1024 * 1024

# 可维护配置文件路径
DOCUMENT_TYPES_PATH = PROJECT_DIR / "document_types.json"
NODE_MAPPING_PATH   = PROJECT_DIR / "node_mapping.json"
CONFIG_PATH         = PROJECT_DIR / "config.json"


SERVER_STARTUP_ID = uuid4().hex


class ViewerState:
    """保存当前病例、页面图片映射和OCR任务状态。"""

    def __init__(self, pdf_scale: float):
        self.pdf_scale = pdf_scale
        self.original_case_data: dict | None = None   # OCR原始结果，永不改动
        self.case_data: dict | None = None             # 当前展示状态（含手动改动）
        self.manual_overrides: dict[str, str] = {}    # page_id → 目标节点名
        self.node_renames: dict[str, str] = {}        # node_id → 新节点名
        self.page_map: dict[str, Path] = {}
        self._upload_dir: Path | None = None           # 当前病例的上传目录，替换时清理
        self.lock = threading.RLock()
        self.analyze_lock = threading.Lock()
        self.cancel_event = threading.Event()

    def replace_case(self, case_data: dict, upload_dir: Path | None = None) -> None:
        with self.lock:
            old_upload_dir = self._upload_dir
            self.original_case_data = case_data
            self.case_data = case_data
            self.manual_overrides = {}
            self.node_renames = {}
            self.page_map = build_page_map(case_data)
            self._upload_dir = upload_dir
        # 在锁外删除旧目录，避免持锁时做 IO
        if old_upload_dir and old_upload_dir.is_dir():
            shutil.rmtree(old_upload_dir, ignore_errors=True)
            print(f"[viewer] 已清理旧上传目录：{old_upload_dir}", flush=True)

    def delete_saved_overrides(self) -> bool:
        """删除当前病历在数据库中保存的人工改动记录。返回是否有记录被删除。"""
        with self.lock:
            case_data = self.case_data
        file_hash = compute_case_hash(case_data) if case_data else None
        if not file_hash:
            return False
        result = delete_overrides(file_hash)
        if result:
            print(f"[db] 已清除改动记录：{file_hash[:8]}…", flush=True)
        return result

    def reset(self) -> None:
        with self.lock:
            old_upload_dir = self._upload_dir
            self.original_case_data = None
            self.case_data = None
            self.manual_overrides = {}
            self.node_renames = {}
            self.page_map = {}
            self._upload_dir = None
        if old_upload_dir and old_upload_dir.is_dir():
            shutil.rmtree(old_upload_dir, ignore_errors=True)
        rendered_pages_dir = PADDLEX_CACHE_DIR / "rendered_pages"
        if rendered_pages_dir.exists():
            shutil.rmtree(rendered_pages_dir, ignore_errors=True)
        print("[viewer] 已重置，等待下一份病历", flush=True)

    def case_payload(self) -> dict:
        with self.lock:
            return self.case_data or {
                "case_id": None,
                "patient": {},
                "nodes": [],
                "pages": [],
                "status": "waiting_for_upload",
            }

    def page_path(self, page_id: str) -> Path | None:
        with self.lock:
            return self.page_map.get(page_id)

    def set_manual_override(self, page_id: str, node_name: str) -> tuple[int, bool]:
        """设置或撤销页面归属改动。
        若目标节点与原始归属相同，则视为撤销并从 manual_overrides 中删除。
        返回 (pending_count, was_cleared)。
        """
        with self.lock:
            original_node = None
            if self.original_case_data:
                for node in self.original_case_data.get("nodes", []):
                    for pg in node.get("pages", []):
                        if pg.get("page_id") == page_id:
                            original_node = node.get("name")
                            break
                    if original_node is not None:
                        break
            if node_name == original_node:
                self.manual_overrides.pop(page_id, None)
                return self.pending_count(), True
            self.manual_overrides[page_id] = node_name
            return self.pending_count(), False

    def set_node_rename(self, node_id: str, new_name: str) -> int:
        with self.lock:
            self.node_renames[node_id] = new_name
            return self.pending_count()

    def set_patient_field(self, field: str, value: str | None) -> dict:
        """设置或清除患者姓名/病案号的人工修改，返回最新的 patient 字段。

        patient[field]（OCR 原始识别值）永不改动；人工修改只写入
        patient._manual[field]，前端显示时以 _manual 优先。清空即删除
        _manual 中的键，自动回退显示 OCR 原始值，不会丢失原始识别结果。

        同时写入 case_data 和 original_case_data，避免后续 apply_manual_overrides()
        以 original_case_data 重建 case_data 时，把这次患者信息编辑覆盖掉
        （与"基准状态推进"是同一类问题，见 apply_manual_overrides 的注释）。
        """
        with self.lock:
            if not self.case_data:
                raise ValueError("当前没有已加载的病历")
            for target in (self.case_data, self.original_case_data):
                if target is None:
                    continue
                patient = target.setdefault("patient", {})
                manual = patient.setdefault("_manual", {})
                if value:
                    manual[field] = value
                else:
                    manual.pop(field, None)
                if not manual:
                    patient.pop("_manual", None)
            patient_snapshot = copy.deepcopy(self.case_data.get("patient", {}))
            case_snapshot = self.case_data
        save_case(case_snapshot)
        return patient_snapshot

    def apply_manual_overrides(self) -> dict:
        with self.lock:
            if not self.original_case_data:
                return self.case_data or {}
            # 在清空前先保存快照，供锁外写数据库使用
            overrides_snapshot = dict(self.manual_overrides)
            renames_snapshot   = dict(self.node_renames)
            # 从 original_case_data 抓出改动前的归属，写入 original_value
            original_assignments: dict[str, str] = {}
            original_node_names: dict[str, str] = {}
            for node in self.original_case_data.get("nodes", []):
                original_node_names[node["node_id"]] = node["name"]
                for pg in node.get("pages", []):
                    original_assignments[pg["page_id"]] = node["name"]
            new_case = _apply_overrides(
                self.original_case_data, self.manual_overrides, self.node_renames
            )
            self.case_data = new_case
            # 应用后将基准推进到当前状态，使后续改动以新状态为比较基准。
            # 若不更新，下次 apply 仍以初始 OCR 结果重算，会导致已应用的手动改动
            # 被服务器误判为"还原到原始节点"而被清除，产生页面意外跳回的 bug。
            self.original_case_data = copy.deepcopy(new_case)
            self.manual_overrides = {}
            self.node_renames = {}
        file_hash = compute_case_hash(new_case)
        if file_hash:
            save_overrides(
                file_hash, overrides_snapshot, renames_snapshot,
                original_assignments, original_node_names,
            )
        return new_case

    def pending_count(self) -> int:
        with self.lock:
            return len(self.manual_overrides) + len(self.node_renames)


def _apply_overrides(
    original_case: dict,
    overrides: dict[str, str],
    node_renames: dict[str, str] | None = None,
) -> dict:
    """将手动改动（页面归属 + 节点改名）叠加到原始病例数据，返回新的病例快照。"""
    case = copy.deepcopy(original_case)
    if not overrides and not node_renames:
        return case

    nodes: list[dict] = case.get("nodes", [])
    pages_list: list[dict] = case.get("pages", [])
    pages_by_id = {p["page_id"]: p for p in pages_list}

    for page_id, target_name in overrides.items():
        # 从原节点中移除
        for node in nodes:
            node["pages"] = [p for p in node.get("pages", []) if p["page_id"] != page_id]

        # 找到或新建目标节点
        target = next((n for n in nodes if n["name"] == target_name), None)
        if target is None:
            target = {
                "node_id": f"node_m_{uuid4().hex[:8]}",
                "name": target_name,
                "page_count": 0,
                "page_ids": [],
                "start_page": 0,
                "end_page": 0,
                "root_page_id": page_id,
                "source_titles": [target_name],
                "confidence": 1.0,
                "status": "manually_assigned",
                "source": "manual",
                "pages": [],
            }
            nodes.append(target)

        page_info = pages_by_id.get(page_id, {})
        target["pages"].append({
            "page_id": page_id,
            "page_number": page_info.get("page_number", 0),
            "role": "manually_assigned",
            "assignment_method": "manual_override",
            "assignment_confidence": 1.0,
            "need_review": False,
        })

    # 去掉空节点
    nodes = [n for n in nodes if n.get("pages")]

    # 重算每个节点的统计字段
    for node in nodes:
        node["pages"].sort(key=lambda p: p["page_number"])
        page_nums = [p["page_number"] for p in node["pages"]]
        node["page_count"] = len(node["pages"])
        node["page_ids"] = [p["page_id"] for p in node["pages"]]
        node["start_page"] = min(page_nums)
        node["end_page"] = max(page_nums)
        node["root_page_id"] = node["pages"][0]["page_id"]
        if node.get("source") != "manual":
            still_review = any(p.get("need_review") for p in node["pages"])
            node["status"] = "need_review" if still_review else "auto_confirmed"

    # 应用节点改名
    if node_renames:
        for node in nodes:
            new_name = node_renames.get(node["node_id"])
            if new_name:
                node["name"] = new_name

    # 其他记录始终排最后
    unknown = "其他记录"
    nodes = [n for n in nodes if n["name"] != unknown] + [n for n in nodes if n["name"] == unknown]

    # 同步 pages 列表中每页的归属信息
    page_to_node: dict[str, dict] = {}
    for node in nodes:
        for rel in node["pages"]:
            page_to_node[rel["page_id"]] = {
                "node_id": node["node_id"],
                "node_name": node["name"],
                "page_role": rel["role"],
                "need_review": rel.get("need_review", False),
                "status": "manually_assigned" if rel["role"] == "manually_assigned" else (
                    "need_review" if rel.get("need_review") else "auto_confirmed"
                ),
            }
    for page in pages_list:
        if page["page_id"] in page_to_node:
            page.update(page_to_node[page["page_id"]])

    case["nodes"] = nodes
    return case


def load_case(args: argparse.Namespace) -> dict | None:
    if args.case_json:
        return json.loads(
            Path(args.case_json).resolve().read_text(encoding="utf-8-sig")
        )
    if args.inputs:
        return generate_case_nodes(args.inputs, pdf_scale=args.pdf_scale)
    return None


def build_page_map(case_data: dict) -> dict[str, Path]:
    page_map: dict[str, Path] = {}
    for page in case_data.get("pages", []):
        page_id = str(page.get("page_id", "")).strip()
        image_path = page.get("image_path")
        if page_id and image_path:
            page_map[page_id] = Path(image_path).resolve()
    return page_map


def safe_upload_name(filename: str, index: int) -> str:
    original = Path(filename.replace(chr(92), "/")).name
    suffix = Path(original).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise ValueError(f"不支持的文件类型：{original}")
    stem = "".join(
        character if character.isalnum() or character in {"-", "_"} else "_"
        for character in Path(original).stem
    ).strip("_")
    return f"{index:03d}_{stem or 'medical_record'}{suffix}"


def validate_upload_combination(paths: list[Path]) -> None:
    pdf_count = sum(path.suffix.lower() == ".pdf" for path in paths)
    if pdf_count > 1:
        raise ValueError("每次只能上传一个 PDF 文件")
    if pdf_count == 1 and len(paths) > 1:
        raise ValueError("PDF 不能与图片同时上传，请分开处理")


def parse_uploaded_files(handler: BaseHTTPRequestHandler) -> list[tuple[str, bytes]]:
    content_type = handler.headers.get("Content-Type", "")
    if "multipart/form-data" not in content_type:
        raise ValueError("请求必须使用 multipart/form-data")
    try:
        content_length = int(handler.headers.get("Content-Length", "0"))
    except ValueError as exc:
        raise ValueError("无效的上传大小") from exc
    if content_length <= 0:
        raise ValueError("没有收到上传文件")
    if content_length > MAX_UPLOAD_BYTES:
        raise ValueError("上传内容超过 500MB 限制")

    body = handler.rfile.read(content_length)
    message = BytesParser(policy=default).parsebytes(
        (f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n").encode("ascii")
        + body
    )
    files = []
    for part in message.iter_parts():
        if part.get_content_disposition() == "form-data" and part.get_filename():
            files.append((part.get_filename(), part.get_payload(decode=True) or b""))
    if not files:
        raise ValueError("没有找到 PDF 或图片文件")
    return files


def save_uploaded_files(files: list[tuple[str, bytes]]) -> list[Path]:
    request_dir = UPLOAD_DIR / uuid4().hex
    request_dir.mkdir(parents=True, exist_ok=False)
    saved_paths = []
    try:
        for index, (filename, content) in enumerate(files, start=1):
            if not content:
                raise ValueError(f"文件内容为空：{filename}")
            upload_name = safe_upload_name(filename, index)
            target = request_dir / f"{request_dir.name}_{upload_name}"
            target.write_bytes(content)
            saved_paths.append(target)
        validate_upload_combination(saved_paths)
        return saved_paths
    except Exception:
        shutil.rmtree(request_dir, ignore_errors=True)
        raise


def make_handler(state: ViewerState):
    class NodeViewerHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            route = unquote(urlparse(self.path).path)
            if route == "/api/server-id":
                self.send_json({"id": SERVER_STARTUP_ID})
                return

            if route == "/api/case":
                self.send_json(state.case_payload())
                return

            if route == "/api/pending-overrides":
                self.send_json({"pending": state.pending_count()})
                return

            if route == "/api/has-overrides":
                case_data = state.case_payload()
                file_hash = compute_case_hash(case_data) if case_data.get("pages") else None
                result = has_saved_overrides(file_hash) if file_hash else False
                self.send_json({"has_overrides": result})
                return

            if route.startswith("/api/pages/"):
                page_id = route.removeprefix("/api/pages/")
                image_path = state.page_path(page_id)
                if not image_path or not image_path.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND, "Page image not found")
                    return
                content_type = mimetypes.guess_type(image_path.name)[0] or "image/jpeg"
                self.send_bytes(image_path.read_bytes(), content_type)
                return

            if route == "/api/config/document-types":
                data = json.loads(DOCUMENT_TYPES_PATH.read_text(encoding="utf-8-sig"))
                self.send_json(data if isinstance(data, list) else [])
                return

            if route == "/api/config/node-mapping":
                data = json.loads(NODE_MAPPING_PATH.read_text(encoding="utf-8-sig"))
                self.send_json({
                    "suffix_synonyms":            data.get("suffix_synonyms", {}),
                    "suffix_normalization":        data.get("suffix_normalization", {}),
                    "exact_aliases":               data.get("exact_aliases", {}),
                    "prefix_suffix_normalization": data.get("prefix_suffix_normalization", []),
                })
                return

            if route == "/api/config/title-filters":
                data = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
                self.send_json({
                    "title_filter_keywords":  data.get("title_filter_keywords", []),
                    "patient_field_keywords": data.get("patient_field_keywords", []),
                })
                return

            self.send_static(route)

        def do_POST(self) -> None:
            route = unquote(urlparse(self.path).path)

            if route == "/api/manual-assign":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(length))
                    page_id = str(body.get("page_id", "")).strip()
                    node_name = str(body.get("node_name", "")).strip()
                    if not page_id or not node_name:
                        self.send_json({"error": "page_id 和 node_name 不能为空"}, status=HTTPStatus.BAD_REQUEST)
                        return
                    pending, was_cleared = state.set_manual_override(page_id, node_name)
                    self.send_json({"ok": True, "pending": pending, "was_cleared": was_cleared})
                except Exception as exc:
                    self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if route == "/api/patient":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(length))
                    field = str(body.get("field", "")).strip()
                    if field not in ("patient_name", "medical_record_number"):
                        self.send_json({"error": "field 必须是 patient_name 或 medical_record_number"}, status=HTTPStatus.BAD_REQUEST)
                        return
                    value = body.get("value")
                    value = str(value).strip() if value is not None else None
                    patient = state.set_patient_field(field, value or None)
                    self.send_json({"ok": True, "patient": patient})
                except ValueError as exc:
                    self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                except Exception as exc:
                    self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if route == "/api/rename-node":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(length))
                    node_id = str(body.get("node_id", "")).strip()
                    new_name = str(body.get("new_name", "")).strip()
                    if not node_id or not new_name:
                        self.send_json({"error": "node_id 和 new_name 不能为空"}, status=HTTPStatus.BAD_REQUEST)
                        return
                    pending = state.set_node_rename(node_id, new_name)
                    self.send_json({"ok": True, "pending": pending})
                except Exception as exc:
                    self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if route == "/api/apply-manual":
                new_case = state.apply_manual_overrides()
                self.send_json(new_case)
                return

            if route == "/api/reset":
                state.reset()
                self.send_json({"status": "ok"})
                return

            if route == "/api/reset-overrides":
                deleted = state.delete_saved_overrides()
                self.send_json({"deleted": deleted})
                return

            if route == "/api/cancel":
                state.cancel_event.set()
                for subdir in ("header_crops", "rotated_header_crops", "resized_images", "rendered_pages"):
                    target = PADDLEX_CACHE_DIR / subdir
                    if target.exists():
                        shutil.rmtree(target, ignore_errors=True)
                        print(f"[cancel] 已清理缓存目录：{subdir}", flush=True)
                self.send_json({"status": "cancelled"})
                return

            if route == "/api/config/document-types":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(length))
                    if not isinstance(body, list):
                        raise ValueError("格式错误：必须是数组")
                    for i, item in enumerate(body):
                        if not str(item.get("name", "")).strip():
                            raise ValueError(f"第{i+1}条文书名称不能为空")
                        if not str(item.get("category", "")).strip():
                            raise ValueError(f"第{i+1}条分类不能为空")
                        if not isinstance(item.get("aliases"), list):
                            raise ValueError(f"第{i+1}条别名必须是数组")
                    DOCUMENT_TYPES_PATH.write_text(
                        json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                    self.send_json({"ok": True})
                except Exception as exc:
                    self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if route == "/api/config/node-mapping":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(length))
                    existing = json.loads(NODE_MAPPING_PATH.read_text(encoding="utf-8-sig"))
                    for section in ("suffix_synonyms", "suffix_normalization", "exact_aliases"):
                        if section not in body:
                            continue
                        val = body[section]
                        if not isinstance(val, dict):
                            raise ValueError(f"{section} 格式错误")
                        for k, v in val.items():
                            if not str(k).strip() or not str(v).strip():
                                raise ValueError(f"{section} 中存在空的键或值")
                        existing[section] = val
                    NODE_MAPPING_PATH.write_text(
                        json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                    self.send_json({"ok": True})
                except Exception as exc:
                    self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if route == "/api/config/title-filters":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(length))
                    existing = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
                    for field in ("title_filter_keywords", "patient_field_keywords"):
                        if field not in body:
                            continue
                        words = body[field]
                        if not isinstance(words, list):
                            raise ValueError(f"{field} 格式错误：必须是数组")
                        cleaned = [str(w).strip() for w in words if str(w).strip()]
                        existing[field] = cleaned
                    CONFIG_PATH.write_text(
                        json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                    self.send_json({"ok": True})
                except Exception as exc:
                    self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if route != "/api/analyze":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            if not state.analyze_lock.acquire(blocking=False):
                self.send_json(
                    {"error": "当前已有识别任务正在运行，请稍后再试"},
                    status=HTTPStatus.CONFLICT,
                )
                return
            try:
                state.cancel_event.clear()
                # 新分析开始前，清理上次遗留的页面渲染图（前端会话已切换，旧图不再需要）
                rendered_pages_dir = PADDLEX_CACHE_DIR / "rendered_pages"
                if rendered_pages_dir.exists():
                    shutil.rmtree(rendered_pages_dir, ignore_errors=True)
                    print("[cleanup] 已清理上次渲染图：rendered_pages", flush=True)

                upload_paths = save_uploaded_files(parse_uploaded_files(self))
                print(
                    "[viewer] 开始识别：" + ", ".join(path.name for path in upload_paths),
                    flush=True,
                )
                case_data = generate_case_nodes(
                    upload_paths,
                    pdf_scale=state.pdf_scale,
                    cancel_event=state.cancel_event,
                )
                # 先把新鲜 OCR 结果存库（原始状态），再叠加改动仅用于展示
                file_hash = compute_case_hash(case_data)
                if file_hash:
                    # 患者姓名/病案号的人工修改单独存在 cases 表里（不经过
                    # manual_overrides 表），要先合并进 case_data 本身，这样下面
                    # save_case(case_data) 落盘时才不会把刚恢复出来的值又写回 None
                    saved_case = load_case_from_db(file_hash)
                    saved_manual = (saved_case or {}).get("patient", {}).get("_manual")
                    if saved_manual:
                        case_data.setdefault("patient", {})["_manual"] = saved_manual
                        print(f"[db] 已从数据库恢复患者信息人工修改", flush=True)
                display_case = case_data
                if file_hash:
                    page_overrides, node_renames = load_override_dicts(file_hash)
                    if page_overrides or node_renames:
                        # deepcopy 内部保留 image_path，无需额外补丁
                        display_case = _apply_overrides(case_data, page_overrides, node_renames)
                        print(f"[db] 已从数据库恢复历史改动", flush=True)
                state.replace_case(display_case, upload_dir=upload_paths[0].parent)
                save_case(case_data)
                self.send_json(display_case)
                print(
                    f"[viewer] 识别完成：{len(case_data.get('pages', []))} 页，"
                    f"{len(case_data.get('nodes', []))} 个节点",
                    flush=True,
                )
            except AnalysisCancelledError:
                print("[viewer] 识别已被用户取消", flush=True)
                self.send_json({"error": "识别已取消", "cancelled": True}, status=HTTPStatus.CONFLICT)
            except ValueError as exc:
                self.send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                print(f"[viewer] 识别失败：{exc}", file=sys.stderr, flush=True)
                self.send_json(
                    {"error": f"识别失败：{exc}"},
                    status=HTTPStatus.INTERNAL_SERVER_ERROR,
                )
            finally:
                state.analyze_lock.release()

        def send_static(self, route: str) -> None:
            static_name = "index.html" if route in {"", "/"} else route.lstrip("/")
            static_path = (VIEWER_DIR / static_name).resolve()
            try:
                static_path.relative_to(VIEWER_DIR.resolve())
            except ValueError:
                self.send_error(HTTPStatus.FORBIDDEN)
                return

            if not static_path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return

            content_type = mimetypes.guess_type(static_path.name)[0] or "text/plain"
            if static_path.suffix in {".html", ".css", ".js"}:
                content_type = f"{content_type}; charset=utf-8"
            self.send_bytes(static_path.read_bytes(), content_type)

        def send_json(
            self,
            payload: dict,
            status: HTTPStatus = HTTPStatus.OK,
        ) -> None:
            self.send_bytes(
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
                status=status,
            )

        def send_bytes(
            self,
            content: bytes,
            content_type: str,
            status: HTTPStatus = HTTPStatus.OK,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, format_string: str, *args) -> None:
            print(f"[viewer] {self.address_string()} - {format_string % args}")

    return NodeViewerHandler


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="识别PDF或图片并启动病案节点预览页面。"
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        help="可选：启动时预先识别一个PDF或若干图片",
    )
    parser.add_argument(
        "--case-json",
        help="直接加载已经生成的病例节点JSON，跳过OCR，主要用于调试前端",
    )
    parser.add_argument("--pdf-scale", type=float, default=2.0)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument(
        "--open",
        action="store_true",
        help="服务启动后自动在默认浏览器中打开页面",
    )
    args = parser.parse_args()
    return args


def main() -> None:
    args = parse_args()
    state = ViewerState(pdf_scale=args.pdf_scale)
    initial_case = load_case(args)
    if initial_case:
        state.replace_case(initial_case)

    init_db()
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    try:
        server = ThreadingHTTPServer(
            (args.host, args.port),
            make_handler(state),
        )
    except OSError as exc:
        if exc.errno in {98, 10048}:  # Linux EADDRINUSE / Windows
            print(
                f"启动失败：端口 {args.port} 已被其他进程占用。\n"
                f"请用 --port 指定一个空闲端口，例如：\n"
                f"  python node_viewer_server.py --port 18766",
                file=sys.stderr,
                flush=True,
            )
            sys.exit(1)
        raise
    url = f"http://{args.host}:{server.server_port}"
    print(f"病案节点系统已启动：{url}", flush=True)
    print(f"请在浏览器中打开：{url}（不要直接打开 index.html 文件）", flush=True)
    print("可在页面上传 PDF 或图片，按 Ctrl+C 停止服务", flush=True)
    if args.open:
        webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止节点预览服务...")
    finally:
        server.server_close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        raise
