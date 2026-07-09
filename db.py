# -*- coding: utf-8 -*-
"""
数据库模块：定义表结构，提供识别结果和人工改动的存取接口。

当前使用 SQLite（本地单文件数据库），后续接入总系统时只需修改
get_engine() 中的连接字符串，其余代码不变。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import (
    Boolean, Column, DateTime, Integer, Float, Text,
    create_engine, delete,
)
from sqlalchemy.orm import DeclarativeBase, Session

# 数据库文件存放位置：results/cases.db
_DB_PATH = Path(__file__).resolve().parent / "results" / "cases.db"
_engine = None


def get_engine():
    """返回全局数据库引擎（懒加载，第一次调用时创建）。"""
    global _engine
    if _engine is None:
        _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(
            f"sqlite:///{_DB_PATH}",
            echo=False,
            connect_args={"timeout": 15},  # DB Browser 等外部工具占锁时最多等15秒
        )
    return _engine


# ── 表结构定义 ────────────────────────────────────────────────────────────────
#
# SQLAlchemy 用 Python 类来描述数据库里的表。
# 每个类 = 一张表，每个 Column = 表里的一列。
# 类里的属性名就是列名，Column() 里写的是数据类型。

class Base(DeclarativeBase):
    pass


class CaseRecord(Base):
    """
    cases 表：每上传一份不同的 PDF，就在这里存一条记录。

    用 file_hash（文件指纹）作为主键，而不是 case_id。
    原因：case_id 每次识别都重新生成，不稳定；
          file_hash 由文件内容决定，同一份 PDF 永远相同。
    """
    __tablename__ = "cases"

    file_hash            = Column(Text, primary_key=True)  # SHA1 文件指纹，唯一标识一份 PDF
    case_id              = Column(Text)                    # 最近一次识别生成的 UUID，供前端使用
    source_filename      = Column(Text)                    # 原始文件名，如"张三病历.pdf"
    total_pages          = Column(Integer)                 # 总页数
    patient_name         = Column(Text)                    # OCR 自动识别的患者姓名（可能为空）
    record_number        = Column(Text)                    # OCR 自动识别的病案号（可能为空）
    patient_name_manual  = Column(Text)                    # 用户手动填写的姓名（优先显示）
    record_number_manual = Column(Text)                    # 用户手动填写的病案号
    created_at           = Column(DateTime)                # 第一次上传时间
    updated_at           = Column(DateTime)                # 最近一次保存时间


class NodeRecord(Base):
    """
    nodes 表：每个病案节点（如"入院记录"、"手术记录"）存一条记录。

    同一份 PDF 可能有多个节点，所以主键是 (file_hash + node_id) 的组合，
    单独一个 node_id 并不唯一（不同 PDF 都会有 node_0001）。
    """
    __tablename__ = "nodes"

    file_hash     = Column(Text, primary_key=True)   # 关联到 cases 表
    node_id       = Column(Text, primary_key=True)   # 如 "node_0001"，与 file_hash 合起来才唯一
    name          = Column(Text)                     # 节点显示名称，如"入院记录"
    source        = Column(Text)                     # "auto"=算法生成 / "manual"=用户新建
    status        = Column(Text)                     # "auto_confirmed" / "need_review" / "manually_assigned"
    page_count    = Column(Integer)                  # 该节点包含的页数
    start_page    = Column(Integer)                  # 起始页码
    end_page      = Column(Integer)                  # 结束页码
    root_page_id  = Column(Text)                     # 节点第一页的 page_id
    confidence    = Column(Float)                     # 该节点的平均置信度（0~1）
    source_titles = Column(Text)                     # OCR 识别到的原始标题列表，JSON 格式存储
    display_order = Column(Integer)                  # 节点在前端的显示顺序


class PageRecord(Base):
    """
    pages 表：每一页存一条记录，记录这页的 OCR 结果和节点归属。

    主键同样是 (file_hash + page_id) 的组合。
    注意：不存图片路径——渲染图是临时缓存，不在数据库里管理。
    """
    __tablename__ = "pages"

    file_hash             = Column(Text, primary_key=True)  # 关联到 cases 表
    page_id               = Column(Text, primary_key=True)  # 如 "page_0003"
    node_id               = Column(Text)                    # 所属节点的 node_id
    page_number           = Column(Integer)                 # 页码（从1开始）
    source_type           = Column(Text)                    # "pdf" 或 "image"
    raw_title             = Column(Text)                    # OCR 识别出的原始表头文字
    recognized_name       = Column(Text)                    # 匹配到的标准文书名
    page_role             = Column(Text)                    # 在节点中的角色：root/continuation_candidate 等
    assignment_method     = Column(Text)                    # 归属方式：reliable_header/continuation_signal 等
    assignment_confidence = Column(Float)                    # 归属时的置信度
    confidence            = Column(Float)                    # OCR 识别置信度
    need_review           = Column(Boolean)                 # 是否需要人工复核
    status                = Column(Text)                    # "auto_confirmed" / "need_review" / "manually_assigned"
    rotation_applied      = Column(Integer)                 # 旋转了多少度（0/90/270）
    ocr_model             = Column(Text)                    # 使用的 OCR 模型："v6_tiny" 或 "v5_mobile"
    ocr_seconds           = Column(Float)                    # 本页 OCR 耗时（秒）


class ManualOverrideRecord(Base):
    """
    manual_overrides 表：记录每一条人工改动的操作日志。

    当前系统把改动存成整份 JSON 快照，接入数据库后改为逐条记录，
    这样可以追溯改动历史，也更容易支持后续的"撤销"功能。

    change_type 有两种：
      - "page_reassign"：把某页从一个节点移到另一个节点
      - "node_rename"  ：把某个节点改名
    """
    __tablename__ = "manual_overrides"

    id             = Column(Integer, primary_key=True, autoincrement=True)  # 自增主键
    file_hash      = Column(Text)     # 关联到 cases 表
    change_type    = Column(Text)     # "page_reassign" 或 "node_rename"
    target_id      = Column(Text)     # 被改动的 page_id 或 node_id
    original_value = Column(Text)     # 改动前的值（节点名或 node_id）
    new_value      = Column(Text)     # 改动后的值
    applied_at     = Column(DateTime) # 改动发生时间
    operator       = Column(Text)     # 操作人（多用户阶段填入，当前留空）


# ── 数据库初始化 ──────────────────────────────────────────────────────────────

def init_db() -> None:
    """创建所有表（如果已存在则跳过，不会删除现有数据）。"""
    Base.metadata.create_all(get_engine())
    print(f"[db] 数据库就绪：{_DB_PATH}", flush=True)


def compute_case_hash(case_data: dict) -> str | None:
    """计算这一整批上传文件的组合指纹，作为一份"案例"在数据库里的唯一身份。

    不能只取第一页的 file_hash 代表整批文件：多张图片一起上传时，每一页的
    file_hash 只是它自己所属的原始文件的指纹，取第一页在语义上是错的——换个
    上传顺序、或者这批文件增减一张，都应该被数据库当成不同的案例，不能相互
    覆盖，也不能借用彼此的历史人工改动。这里把这批文件各自的 file_hash 去重
    排序后拼接，再统一算一次哈希，实现"文件集合不变（不论上传顺序）→ 同一个
    案例"的语义。

    单文件（单 PDF / 单张图片，目前绝大多数场景）时直接返回那个文件本身的
    file_hash，不再额外包一层 sha1——曾经在这里对单文件也重新算一次 sha1，
    导致这里的返回值和旧版本、以及数据库里已有的历史记录的主键对不上，
    表现为"明明是同一份之前测过的 PDF，重新上传后数据库却新建了一条记录"，
    历史人工改动全部找不到。只有真正涉及 2 个及以上不同文件时，才需要
    合并成一个新的组合指纹（因为多文件批次的"稳定身份"本来就不存在单个
    文件的 file_hash 可以直接复用）。
    """
    pages = case_data.get("pages") or []
    unique_hashes = sorted({p["file_hash"] for p in pages if p.get("file_hash")})
    if not unique_hashes:
        return None
    if len(unique_hashes) == 1:
        return unique_hashes[0]
    combined = "|".join(unique_hashes)
    return hashlib.sha1(combined.encode("utf-8")).hexdigest()


# ── 写入接口 ──────────────────────────────────────────────────────────────────

def save_case(case_data: dict) -> None:
    """
    将一次识别结果写入数据库。

    同一批文件（文件集合完全相同，不论上传顺序）重复识别时，nodes 和 pages
    会先清空再重新写入（刷新识别结果），cases 表只更新变化的字段（保留
    created_at 不变）。
    """
    pages = case_data.get("pages", [])
    if not pages:
        return
    file_hash = compute_case_hash(case_data)
    if not file_hash:
        return

    patient = case_data.get("patient", {})
    manual  = patient.get("_manual", {})
    now     = datetime.now(timezone.utc)

    # 从文件完整路径里只取文件名部分（如 "张三病历.pdf"）；
    # 多文件批次（如多张图片一起上传）用"首个文件名+张数"标注，避免只显示
    # 第一个文件的名字、让人误以为这批案例只有一个文件
    source_file_ids = {p.get("source_file_id") for p in pages if p.get("source_file_id")}
    raw_path = pages[0].get("original_file_path", "")
    first_filename = Path(raw_path).name if raw_path else ""
    source_filename = (
        f"{first_filename} 等{len(source_file_ids)}个文件"
        if len(source_file_ids) > 1
        else first_filename
    )

    with Session(get_engine()) as session:

        # ① cases 表：已有记录则更新，否则新建
        existing = session.get(CaseRecord, file_hash)
        if existing:
            existing.case_id              = case_data.get("case_id")
            existing.total_pages          = len(pages)
            existing.patient_name         = patient.get("patient_name")
            existing.record_number        = patient.get("medical_record_number")
            existing.patient_name_manual  = manual.get("patient_name")
            existing.record_number_manual = manual.get("medical_record_number")
            existing.updated_at           = now
        else:
            session.add(CaseRecord(
                file_hash            = file_hash,
                case_id              = case_data.get("case_id"),
                source_filename      = source_filename,
                total_pages          = len(pages),
                patient_name         = patient.get("patient_name"),
                record_number        = patient.get("medical_record_number"),
                patient_name_manual  = manual.get("patient_name"),
                record_number_manual = manual.get("medical_record_number"),
                created_at           = now,
                updated_at           = now,
            ))

        # ② 清空该文件旧的 nodes 和 pages，再重新写入
        #    （重新识别同一 PDF 时，识别结果以最新的为准）
        session.execute(delete(NodeRecord).where(NodeRecord.file_hash == file_hash))
        session.execute(delete(PageRecord).where(PageRecord.file_hash == file_hash))

        for order, node in enumerate(case_data.get("nodes", [])):
            session.add(NodeRecord(
                file_hash     = file_hash,
                node_id       = node["node_id"],
                name          = node["name"],
                source        = node.get("source", "auto"),
                status        = node.get("status"),
                page_count    = node.get("page_count", 0),
                start_page    = node.get("start_page"),
                end_page      = node.get("end_page"),
                root_page_id  = node.get("root_page_id"),
                confidence    = node.get("confidence"),
                source_titles = json.dumps(node.get("source_titles", []), ensure_ascii=False),
                display_order = order,
            ))

        for page in pages:
            session.add(PageRecord(
                file_hash             = file_hash,
                page_id               = page["page_id"],
                node_id               = page.get("node_id"),
                page_number           = page.get("page_number"),
                source_type           = page.get("source_type"),
                raw_title             = page.get("raw_title"),
                recognized_name       = page.get("recognized_name"),
                page_role             = page.get("page_role"),
                assignment_method     = page.get("assignment_method"),
                assignment_confidence = page.get("assignment_confidence"),
                confidence            = page.get("confidence"),
                need_review           = page.get("need_review"),
                status                = page.get("status"),
                rotation_applied      = page.get("rotation_applied", 0),
                ocr_model             = page.get("ocr_model"),
                ocr_seconds           = page.get("ocr_seconds"),
            ))

        session.commit()
    print(f"[db] 已保存识别结果：{file_hash[:8]}…（{len(pages)} 页，{len(case_data.get('nodes', []))} 个节点）", flush=True)


def save_overrides(
    file_hash: str,
    overrides: dict[str, str],
    node_renames: dict[str, str],
    original_assignments: dict[str, str] | None = None,
    original_node_names: dict[str, str] | None = None,
) -> None:
    """
    将本次 apply 的人工改动逐条写入 manual_overrides 表。

    overrides            : {page_id → 目标节点名}     （页面归属改动）
    node_renames         : {node_id → 新节点名}        （节点改名）
    original_assignments : {page_id → 改动前节点名}   （用于填充 original_value）
    original_node_names  : {node_id → 改动前节点名}   （用于填充 original_value）
    """
    if not overrides and not node_renames:
        return

    now     = datetime.now(timezone.utc)
    records = []

    for page_id, new_node in overrides.items():
        records.append(ManualOverrideRecord(
            file_hash      = file_hash,
            change_type    = "page_reassign",
            target_id      = page_id,
            original_value = (original_assignments or {}).get(page_id),
            new_value      = new_node,
            applied_at     = now,
        ))

    for node_id, new_name in node_renames.items():
        records.append(ManualOverrideRecord(
            file_hash      = file_hash,
            change_type    = "node_rename",
            target_id      = node_id,
            original_value = (original_node_names or {}).get(node_id),
            new_value      = new_name,
            applied_at     = now,
        ))

    with Session(get_engine()) as session:
        session.add_all(records)
        session.commit()
    print(f"[db] 已记录 {len(records)} 条人工改动", flush=True)


# ── 查询接口 ──────────────────────────────────────────────────────────────────

def has_saved_overrides(file_hash: str) -> bool:
    """判断这份案例在数据库里是否存在任何可清除的人工改动
    （页面归属/节点改名 + 患者姓名/病案号）。

    供前端"清除改动"按钮判断是否应该可点——避免在数据库里其实什么都没存过的
    情况下，按钮一直显示可用，点了却提示"此文件暂无已保存的改动"，造成误导。
    """
    with Session(get_engine()) as session:
        has_manual_overrides = (
            session.query(ManualOverrideRecord)
            .filter_by(file_hash=file_hash)
            .first()
            is not None
        )
        case_rec = session.get(CaseRecord, file_hash)
        has_patient_manual = bool(
            case_rec and (case_rec.patient_name_manual or case_rec.record_number_manual)
        )
    return has_manual_overrides or has_patient_manual

def delete_overrides(file_hash: str) -> bool:
    """
    删除指定病历在数据库中的所有人工改动记录：页面归属/节点改名（manual_overrides 表）
    以及患者姓名/病案号的人工修改（cases 表的 _manual 两列）。
    对应前端"清除改动"按钮的数据库侧操作。
    返回是否实际删除/清除了数据。
    """
    with Session(get_engine()) as session:
        result = session.execute(
            delete(ManualOverrideRecord).where(ManualOverrideRecord.file_hash == file_hash)
        )
        deleted_overrides = result.rowcount > 0

        case_rec = session.get(CaseRecord, file_hash)
        cleared_patient = False
        if case_rec and (case_rec.patient_name_manual or case_rec.record_number_manual):
            case_rec.patient_name_manual = None
            case_rec.record_number_manual = None
            cleared_patient = True

        session.commit()
    deleted = deleted_overrides or cleared_patient
    if deleted:
        print(f"[db] 已清除人工改动记录：{file_hash[:8]}…", flush=True)
    return deleted


def load_override_dicts(file_hash: str) -> tuple[dict, dict]:
    """
    从数据库读取指定病历的所有人工改动，还原成两个字典。
    返回 (page_overrides, node_renames)，格式与 ViewerState 中的一致。
    """
    page_overrides: dict[str, str] = {}
    node_renames:   dict[str, str] = {}
    with Session(get_engine()) as session:
        records = (
            session.query(ManualOverrideRecord)
            .filter_by(file_hash=file_hash)
            .order_by(ManualOverrideRecord.applied_at)
            .all()
        )
        for r in records:
            if r.change_type == "page_reassign":
                page_overrides[r.target_id] = r.new_value
            elif r.change_type == "node_rename":
                node_renames[r.target_id] = r.new_value
    return page_overrides, node_renames


def load_case(file_hash: str) -> dict | None:
    """
    从数据库重建完整的 case_data（原始 OCR 状态，不含人工改动）。

    注意：重建后的 pages 中没有 image_path，
    调用方需要用本次会话的渲染路径补齐（见 node_viewer_server.py 的使用处）。
    """
    with Session(get_engine()) as session:
        case_rec = session.get(CaseRecord, file_hash)
        if not case_rec:
            return None

        nodes_rows = (
            session.query(NodeRecord)
            .filter_by(file_hash=file_hash)
            .order_by(NodeRecord.display_order)
            .all()
        )
        pages_rows = (
            session.query(PageRecord)
            .filter_by(file_hash=file_hash)
            .order_by(PageRecord.page_number)
            .all()
        )

    # ── 重建 patient 字段 ──────────────────────────────────────────────────
    patient: dict = {
        "patient_name":          case_rec.patient_name,
        "medical_record_number": case_rec.record_number,
    }
    manual_patient: dict = {}
    if case_rec.patient_name_manual:
        manual_patient["patient_name"] = case_rec.patient_name_manual
    if case_rec.record_number_manual:
        manual_patient["medical_record_number"] = case_rec.record_number_manual
    if manual_patient:
        patient["_manual"] = manual_patient

    # ── 重建 nodes 列表 ────────────────────────────────────────────────────
    node_list: list[dict] = []
    node_by_id: dict[str, dict] = {}
    for n in nodes_rows:
        node_dict = {
            "node_id":      n.node_id,
            "name":         n.name,
            "source":       n.source,
            "status":       n.status,
            "page_count":   n.page_count,
            "start_page":   n.start_page,
            "end_page":     n.end_page,
            "root_page_id": n.root_page_id,
            "confidence":   n.confidence,
            "source_titles": json.loads(n.source_titles or "[]"),
            "pages": [],    # page_relations，下面从 pages 表填充
        }
        node_list.append(node_dict)
        node_by_id[n.node_id] = node_dict

    # ── 重建 pages 列表，同时填充 node["pages"] ────────────────────────────
    page_list: list[dict] = []
    for p in pages_rows:
        node_name = node_by_id.get(p.node_id or "", {}).get("name")
        page_dict = {
            "page_id":             p.page_id,
            "page_number":         p.page_number,
            "file_hash":           file_hash,       # _get_file_hash() 需要此字段
            "source_type":         p.source_type,
            "node_id":             p.node_id,
            "node_name":           node_name,
            "raw_title":           p.raw_title,
            "recognized_name":     p.recognized_name,
            "page_role":           p.page_role,
            "assignment_method":   p.assignment_method,
            "assignment_confidence": p.assignment_confidence,
            "confidence":          p.confidence,
            "need_review":         p.need_review,
            "status":              p.status,
            "rotation_applied":    p.rotation_applied,
            "ocr_model":           p.ocr_model,
            "ocr_seconds":         p.ocr_seconds,
            # image_path 不在数据库中，由调用方用本次渲染路径填充
        }
        page_list.append(page_dict)

        # 同时把这一页加入对应 node 的 pages（page_relations）
        if p.node_id and p.node_id in node_by_id:
            node_by_id[p.node_id]["pages"].append({
                "page_id":             p.page_id,
                "page_number":         p.page_number,
                "role":                p.page_role,
                "assignment_method":   p.assignment_method,
                "assignment_confidence": p.assignment_confidence,
                "need_review":         p.need_review,
            })

    # 补全 page_ids（方便 _apply_overrides 和未来的合并逻辑直接读取）
    for node in node_list:
        node["page_ids"] = [p["page_id"] for p in node["pages"]]

    return {
        "case_id": case_rec.case_id,
        "patient": patient,
        "nodes":   node_list,
        "pages":   page_list,
    }


def get_case_list() -> list[dict]:
    """
    返回所有历史病历的摘要列表，按最近更新时间倒序排列。
    用于后续"历史病历"功能的列表页展示。
    """
    with Session(get_engine()) as session:
        cases = session.query(CaseRecord).order_by(CaseRecord.updated_at.desc()).all()
        return [
            {
                "file_hash":      c.file_hash,
                "case_id":        c.case_id,
                "source_filename": c.source_filename,
                "patient_name":   c.patient_name_manual or c.patient_name,
                "record_number":  c.record_number_manual or c.record_number,
                "total_pages":    c.total_pages,
                "updated_at":     c.updated_at.isoformat() if c.updated_at else None,
            }
            for c in cases
        ]
