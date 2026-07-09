# -*- coding: utf-8 -*-

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

import analysis


IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}


@dataclass
class PageInput:
    """PDF页面或独立图片转换后的统一内部页面对象。"""

    page_id: str
    page_number: int
    source_type: str
    source_file_id: str
    image_path: str
    original_file_path: str
    file_hash: str

    def to_dict(self) -> dict:
        return asdict(self)


def file_sha1(path: Path) -> str:
    """计算文件哈希，便于识别重复输入并建立稳定关联。"""
    digest = hashlib.sha1()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect_input_paths(input_value: str | Path | Iterable[str | Path]) -> list[Path]:
    """收集PDF、单张图片或多张图片输入。"""
    values = [input_value] if isinstance(input_value, (str, Path)) else list(input_value)
    paths: list[Path] = []
    for value in values:
        path = Path(value).resolve()
        if path.is_dir():
            paths.extend(
                sorted(
                    item
                    for item in path.iterdir()
                    if item.is_file() and item.suffix.lower() in IMAGE_SUFFIXES | {".pdf"}
                )
            )
        elif path.is_file():
            paths.append(path)
        else:
            raise FileNotFoundError(f"找不到输入路径：{path}")
    return paths


def prepare_pages(
    input_value: str | Path | Iterable[str | Path],
    pdf_scale: float = 2.0,
) -> list[dict]:
    """将PDF和图片统一转换为页面对象；PDF自动逐页渲染。"""
    pages: list[PageInput] = []
    page_number = 1
    for file_index, path in enumerate(collect_input_paths(input_value), start=1):
        source_file_id = f"file_{file_index:04d}"
        source_hash = file_sha1(path)
        if path.suffix.lower() == ".pdf":
            rendered_paths = analysis.render_pdf_pages(path, scale=pdf_scale)
            for rendered_path in rendered_paths:
                pages.append(
                    PageInput(
                        page_id=f"page_{page_number:04d}",
                        page_number=page_number,
                        source_type="pdf",
                        source_file_id=source_file_id,
                        image_path=str(rendered_path),
                        original_file_path=str(path),
                        file_hash=source_hash,
                    )
                )
                page_number += 1
        else:
            # 直接上传的图片，分辨率控制交给 OCR 阶段的裁剪步骤统一处理
            # （见 batch_analyze_rapidocr.analyze_image_header_only 的 pre_resize_width 参数），
            # 这里不做任何预处理，image_path 就是原图路径
            pages.append(
                PageInput(
                    page_id=f"page_{page_number:04d}",
                    page_number=page_number,
                    source_type="image",
                    source_file_id=source_file_id,
                    image_path=str(path),
                    original_file_path=str(path),
                    file_hash=source_hash,
                )
            )
            page_number += 1
    return [page.to_dict() for page in pages]
