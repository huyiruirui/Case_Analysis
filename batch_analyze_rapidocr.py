# -*- coding: utf-8 -*-

import argparse
import hashlib
import json
import re
import time
from pathlib import Path

import onnxruntime
from PIL import Image
from rapidocr import (
    EngineType,
    LangDet,
    LangRec,
    ModelType,
    OCRVersion,
    RapidOCR,
)

import analysis
import batch_analyze
from config_loader import get_config

_cfg = get_config()


def _detect_gpu() -> bool:
    """检测当前环境是否有可用的 CUDA GPU 加速。

    只有 onnxruntime 的可用 execution provider 列表里出现 CUDAExecutionProvider
    才返回 True（意味着装的是 onnxruntime-gpu 且能找到匹配的 CUDA/cuDNN）。
    没有 GPU、装的是普通 onnxruntime、或检测过程本身出错，一律返回 False 走 CPU，
    绝不会因为这个检测失败而导致程序崩溃或行为改变。
    """
    try:
        return "CUDAExecutionProvider" in onnxruntime.get_available_providers()
    except Exception:
        return False


_GPU_AVAILABLE = _detect_gpu()
print(
    f"[ocr] 推理设备：{'GPU (CUDA)' if _GPU_AVAILABLE else 'CPU'}"
    + ("" if _GPU_AVAILABLE else "（未检测到可用 CUDA，使用 CPU 推理，不影响正常识别）"),
    flush=True,
)


def reload_config() -> None:
    """重新读取 config.json，供每次分析开始前调用。"""
    global _cfg
    _cfg = get_config()


DEFAULT_OUTPUT = Path("results") / "rapidocr_v5_mobile_batch_result.json"
DEFAULT_ANNOTATION_OUTPUT = (
    Path("results") / "manual_annotations_rapidocr_v5_mobile.json"
)


def create_rapidocr_v6_tiny() -> RapidOCR:
    """创建 PP-OCRv6 tiny ONNXRuntime OCR 实例（主模型，速度优先）。
    有可用 GPU 时自动走 CUDA 加速，没有则跟以前一样用 CPU（详见 _detect_gpu）。"""
    return RapidOCR(
        params={
            "Det.engine_type": EngineType.ONNXRUNTIME,
            "Det.lang_type": LangDet.CH,
            "Det.model_type": ModelType.TINY,
            "Det.ocr_version": OCRVersion.PPOCRV6,
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Rec.lang_type": LangRec.CH,
            "Rec.model_type": ModelType.TINY,
            "Rec.ocr_version": OCRVersion.PPOCRV6,
            "EngineConfig.onnxruntime.use_cuda": _GPU_AVAILABLE,
        }
    )


def create_rapidocr_v5_mobile() -> RapidOCR:
    """创建 PP-OCRv5 mobile ONNXRuntime OCR 实例（备用模型，精度优先）。
    有可用 GPU 时自动走 CUDA 加速，没有则跟以前一样用 CPU（详见 _detect_gpu）。"""
    return RapidOCR(
        params={
            "Det.engine_type": EngineType.ONNXRUNTIME,
            "Det.lang_type": LangDet.CH,
            "Det.model_type": ModelType.MOBILE,
            "Det.ocr_version": OCRVersion.PPOCRV5,
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Rec.lang_type": LangRec.CH,
            "Rec.model_type": ModelType.MOBILE,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "EngineConfig.onnxruntime.use_cuda": _GPU_AVAILABLE,
        }
    )


def create_rapidocr() -> RapidOCR:
    """向后兼容入口，返回 PP-OCRv5 mobile 实例。"""
    return create_rapidocr_v5_mobile()


def collect_rapidocr_blocks(result, page_number: int) -> list[dict]:
    """将 RapidOCR 输出转换为 analysis.py 使用的统一 OCR block。"""
    if result.boxes is None or result.txts is None or result.scores is None:
        return []

    return [
        {
            "page_number": page_number,
            "text": str(text),
            "bbox": box.tolist(),
            "confidence": float(confidence),
        }
        for box, text, confidence in zip(
            result.boxes,
            result.txts,
            result.scores,
        )
    ]


def prepare_rotated_header_crop_for_ocr(
    image_path: Path,
    clockwise_degrees: int,
    max_side: int,
    crop_ratio: float,
    pre_resize_width: int | None = None,
) -> Path:
    """旋转整页后提取顶部区域，避免从错误方向裁掉真实表头。

    pre_resize_width：同 analysis.prepare_header_crop_for_ocr()，仅供直接上传的
    大分辨率图片使用，PDF 页面不传这个参数，行为不受影响。在旋转之前、按原图
    （未旋转时）的宽度限制，全程只解码一次原图。
    """
    cache_dir = analysis.PROJECT_DIR / ".paddlex_cache" / "rotated_header_crops"
    cache_dir.mkdir(parents=True, exist_ok=True)
    stat = image_path.stat()
    cache_key = hashlib.sha1(
        f"{image_path.resolve()}|{stat.st_mtime_ns}|{clockwise_degrees}|"
        f"{max_side}|{crop_ratio}|{pre_resize_width}".encode("utf-8")
    ).hexdigest()[:12]
    output_path = cache_dir / f"{image_path.stem}_{clockwise_degrees}_{cache_key}.png"
    if output_path.exists():
        return output_path

    with Image.open(image_path) as image:
        if pre_resize_width and pre_resize_width > 0:
            image.draft("RGB", (pre_resize_width, pre_resize_width))
        image = image.convert("RGB")
        if pre_resize_width and pre_resize_width > 0 and image.width > pre_resize_width:
            pre_scale = pre_resize_width / image.width
            image = image.resize(
                (pre_resize_width, max(1, round(image.height * pre_scale))),
                Image.Resampling.LANCZOS,
            )
        if clockwise_degrees == 90:
            image = image.transpose(Image.Transpose.ROTATE_270)
        elif clockwise_degrees == 270:
            image = image.transpose(Image.Transpose.ROTATE_90)
        else:
            raise ValueError("clockwise_degrees 只支持 90 或 270")
        crop_height = max(1, round(image.height * crop_ratio))
        image = image.crop((0, 0, image.width, crop_height))
        longest_side = max(image.size)
        if max_side and longest_side > max_side:
            scale = max_side / longest_side
            image = image.resize(
                (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                Image.Resampling.LANCZOS,
            )
        image.save(output_path)
    return output_path


def evaluate_header_crop(
    original_image_path: Path,
    ocr_image_path: Path,
    ocr: RapidOCR,
    page_number: int,
    stage: str,
) -> dict:
    """识别已准备好的表头裁剪图，并复用现有标题和置信度规则。"""
    image_width, image_height = analysis.get_image_size(ocr_image_path)
    ocr_started = time.perf_counter()
    rapid_result = ocr(str(ocr_image_path), use_cls=False)
    ocr_seconds = time.perf_counter() - ocr_started
    postprocess_started = time.perf_counter()
    ocr_blocks = collect_rapidocr_blocks(rapid_result, page_number)
    if not ocr_blocks:
        print(f"[OCR] 第 {page_number} 页表头区域未检测到文字块（stage={stage}）", flush=True)
    content_region = analysis.get_content_region(ocr_blocks)
    ocr_quality = analysis.get_ocr_quality(ocr_blocks)
    layout_info = analysis.detect_landscape_form_layout(
        image_width, image_height, content_region, ocr_blocks,
        allow_wide_saved_form=False,
    )
    header_text = analysis.join_text(ocr_blocks)
    title_candidate = analysis.extract_title_candidate(
        ocr_blocks, image_width, image_height,
        min_score=_cfg["thresholds"]["title_candidate_min_score"],
    )
    classification = analysis.normalize_doc_type(
        title_candidate, threshold=_cfg["thresholds"]["standard_name_match"],
        ocr_quality=ocr_quality,
        context_text=header_text,
    )
    continuation_signals = analysis.detect_continuation_signals(header_text)
    postprocess_seconds = time.perf_counter() - postprocess_started
    return {
        "page": page_number,
        "image": str(original_image_path),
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
        "continuation_signals": continuation_signals,
        "stage": stage,
        "timing": {
            "ocr_seconds": round(ocr_seconds, 4),
            "postprocess_seconds": round(postprocess_seconds, 4),
        },
    }


def orientation_candidate_score(page_result: dict) -> float:
    """综合标题可靠性、OCR 质量和正常横排文本比例评价旋转方向。"""
    classification = page_result["classification"]
    confidence = classification.get("confidence_detail", {}).get(
        "final_confidence", classification.get("confidence", 0.0)
    ) or 0.0
    reliable_title = classification.get("method") == "header_match" and confidence >= 0.85
    blocks = page_result["ocr_blocks"]
    horizontal_blocks = 0
    for block in blocks:
        box = block["bbox"]
        width = max(point[0] for point in box) - min(point[0] for point in box)
        height = max(point[1] for point in box) - min(point[1] for point in box)
        if width >= height * 1.2:
            horizontal_blocks += 1
    horizontal_ratio = horizontal_blocks / len(blocks) if blocks else 0.0
    meaningful_chars = len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", page_result["header_text"]))
    return (
        (100.0 if reliable_title else 0.0)
        + confidence * 20.0
        + page_result["ocr_quality"].get("avg_confidence", 0.0) * 10.0
        + horizontal_ratio * 5.0
        + min(meaningful_chars, 200) / 100.0
    )


def has_reliable_rotated_title(page_result: dict) -> bool:
    """只接受高置信标准标题，失败时继续保留人工复核兜底。"""
    classification = page_result["classification"]
    confidence = classification.get("confidence_detail", {}).get(
        "final_confidence", classification.get("confidence", 0.0)
    ) or 0.0
    return classification.get("method") == "header_match" and confidence >= 0.85

def get_orientation_trigger(page_result: dict) -> dict:
    """只有明确命中侧转版式时才尝试旋转，普通续页交由人工处理。"""
    layout_info = page_result["layout_info"]
    if layout_info["is_landscape_form"]:
        return {
            "should_try": True,
            "trigger": "landscape_layout",
            "signals": ["landscape_layout"],
            "metrics": {
                "tall_text_block_ratio": layout_info.get(
                    "tall_text_block_ratio",
                    0.0,
                ),
            },
        }

    return {
        "should_try": False,
        "trigger": (
            "reliable_header"
            if has_reliable_rotated_title(page_result)
            else "normal_or_no_header"
        ),
        "signals": [],
        "metrics": {},
    }


def analyze_image_header_only(
    image_path: Path,
    ocr: RapidOCR,
    page_number: int = 1,
    quick_max_side: int = 1200,
    quick_crop_ratio: float = 0.35,
    pre_resize_width: int | None = None,
) -> dict:
    """仅对明确侧转页面按 270 度优先、90 度兜底进行旋正。

    pre_resize_width：仅由 ocr_engine.py 针对直接上传的图片页面传入，PDF 页面
    调用时不传（保持 None），行为不受影响。
    """
    total_started = time.perf_counter()
    prepare_started = time.perf_counter()
    ocr_image_path = analysis.prepare_header_crop_for_ocr(
        image_path,
        max_side=quick_max_side,
        crop_ratio=quick_crop_ratio,
        pre_resize_width=pre_resize_width,
    )
    prepare_seconds = time.perf_counter() - prepare_started
    original_result = evaluate_header_crop(
        image_path,
        ocr_image_path,
        ocr,
        page_number,
        "quick_header_rapidocr_v5_mobile",
    )
    original_layout_info = original_result["layout_info"]
    orientation_trigger = get_orientation_trigger(original_result)
    original_score = orientation_candidate_score(original_result)
    original_result["timing"]["prepare_seconds"] = round(prepare_seconds, 4)
    original_result["orientation_info"] = {
        "orientation_status": "normal",
        "rotation_applied": 0,
        "orientation_confidence": 1.0,
        "attempted_rotations": [0],
        "candidate_scores": {"0": round(original_score, 4)},
        "rotation_trigger": orientation_trigger["trigger"],
        "trigger_signals": orientation_trigger["signals"],
        "trigger_metrics": orientation_trigger["metrics"],
    }

    if not orientation_trigger["should_try"]:
        # 对宽版面原图（横向），若标题置信度不足则标记为待人工复核
        original_page_w, original_page_h = analysis.get_image_size(image_path)
        original_is_wide = (
            original_page_w >= original_page_h * analysis.LANDSCAPE_FORM_ASPECT_RATIO
        )
        if original_is_wide:
            cls = original_result.get("classification", {})
            final_conf = (
                cls.get("confidence_detail", {}).get("final_confidence")
                or cls.get("confidence", 0.0)
                or 0.0
            )
            if final_conf < 0.65 or cls.get("method") in {"no_title"}:
                wide_layout_info = dict(original_layout_info)
                wide_layout_info["is_landscape_form"] = True
                wide_layout_info["reason"] = "原始图片为横向版式（宽高比≥1.2），标题置信度不足"
                original_result["layout_info"] = wide_layout_info
                original_result["classification"] = analysis.build_landscape_form_classification(
                    wide_layout_info
                )
        else:
            # 兜底旋转：竖向图片但 OCR 基本失败（有内容但读不到标题），
            # 可能是横版内容嵌在竖向 PDF 页里且方向分类器失效。
            # 尝试 270° 旋转，如果旋后能找到可靠标题则返回旋转结果。
            cls = original_result.get("classification", {})
            final_conf = (
                cls.get("confidence_detail", {}).get("final_confidence")
                or cls.get("confidence", 0.0)
                or 0.0
            )
            block_count = original_result.get("ocr_quality", {}).get("block_count", 0)
            if (
                not cls.get("raw_title")
                and final_conf < 0.55
                and 1 <= block_count <= 20
            ):
                for clockwise_degrees in (270, 90):
                    rotated_crop_path = prepare_rotated_header_crop_for_ocr(
                        image_path,
                        clockwise_degrees=clockwise_degrees,
                        max_side=quick_max_side,
                        crop_ratio=quick_crop_ratio,
                        pre_resize_width=pre_resize_width,
                    )
                    candidate = evaluate_header_crop(
                        image_path,
                        rotated_crop_path,
                        ocr,
                        page_number,
                        "rotated_header_rapidocr_v5_mobile",
                    )
                    if has_reliable_rotated_title(candidate):
                        confidence = candidate["classification"].get(
                            "confidence_detail", {}
                        ).get(
                            "final_confidence",
                            candidate["classification"].get("confidence", 0.0),
                        ) or 0.0
                        candidate["orientation_info"] = {
                            "orientation_status": "corrected",
                            "rotation_applied": clockwise_degrees,
                            "orientation_confidence": round(confidence, 4),
                            "attempted_rotations": [0, clockwise_degrees],
                            "candidate_scores": {
                                "0": round(original_score, 4),
                                str(clockwise_degrees): round(
                                    orientation_candidate_score(candidate), 4
                                ),
                            },
                            "original_layout_info": original_layout_info,
                            "rotation_trigger": "fallback_low_confidence",
                            "trigger_signals": ["no_title", "low_block_count"],
                            "trigger_metrics": {
                                "block_count": block_count,
                                "final_conf": round(final_conf, 4),
                            },
                        }
                        candidate["timing"]["prepare_seconds"] = round(
                            prepare_seconds, 4
                        )
                        candidate["timing"]["total_seconds"] = round(
                            time.perf_counter() - total_started, 4
                        )
                        return candidate
        original_result["timing"]["total_seconds"] = round(
            time.perf_counter() - total_started,
            4,
        )
        return original_result

    attempted_rotations = [0]
    candidate_scores = {"0": round(original_score, 4)}
    rotation_prepare_seconds = 0.0
    orientation_probe_seconds = 0.0

    for clockwise_degrees in (270, 90):
        attempted_rotations.append(clockwise_degrees)
        rotation_prepare_started = time.perf_counter()
        rotated_crop_path = prepare_rotated_header_crop_for_ocr(
            image_path,
            clockwise_degrees=clockwise_degrees,
            max_side=quick_max_side,
            crop_ratio=quick_crop_ratio,
            pre_resize_width=pre_resize_width,
        )
        rotation_prepare_seconds += time.perf_counter() - rotation_prepare_started
        candidate = evaluate_header_crop(
            image_path,
            rotated_crop_path,
            ocr,
            page_number,
            "rotated_header_rapidocr_v5_mobile",
        )
        candidate_score = orientation_candidate_score(candidate)
        candidate_scores[str(clockwise_degrees)] = round(candidate_score, 4)
        orientation_probe_seconds += (
            candidate["timing"]["ocr_seconds"]
            + candidate["timing"]["postprocess_seconds"]
        )

        if has_reliable_rotated_title(candidate):
            confidence = candidate["classification"].get(
                "confidence_detail", {}
            ).get(
                "final_confidence",
                candidate["classification"].get("confidence", 0.0),
            ) or 0.0
            candidate["orientation_info"] = {
                "orientation_status": "corrected",
                "rotation_applied": clockwise_degrees,
                "orientation_confidence": round(confidence, 4),
                "attempted_rotations": attempted_rotations,
                "candidate_scores": candidate_scores,
                "original_layout_info": original_layout_info,
                "rotation_trigger": orientation_trigger["trigger"],
                "trigger_signals": orientation_trigger["signals"],
                "trigger_metrics": orientation_trigger["metrics"],
            }
            candidate["timing"]["prepare_seconds"] = round(
                prepare_seconds + rotation_prepare_seconds,
                4,
            )
            candidate["timing"]["orientation_probe_seconds"] = round(
                orientation_probe_seconds,
                4,
            )
            candidate["timing"]["total_seconds"] = round(
                time.perf_counter() - total_started,
                4,
            )
            return candidate

    if original_layout_info["is_landscape_form"]:
        original_result["classification"] = analysis.build_landscape_form_classification(
            original_layout_info
        )
        original_result["title_candidate"] = None
    original_result["orientation_info"] = {
        "orientation_status": "manual_review",
        "rotation_applied": 0,
        "orientation_confidence": 0.0,
        "attempted_rotations": attempted_rotations,
        "candidate_scores": candidate_scores,
        "original_layout_info": original_layout_info,
        "rotation_trigger": orientation_trigger["trigger"],
        "trigger_signals": orientation_trigger["signals"],
        "trigger_metrics": orientation_trigger["metrics"],
    }
    original_result["timing"]["prepare_seconds"] = round(
        prepare_seconds + rotation_prepare_seconds,
        4,
    )
    original_result["timing"]["orientation_probe_seconds"] = round(
        orientation_probe_seconds,
        4,
    )
    original_result["timing"]["total_seconds"] = round(
        time.perf_counter() - total_started,
        4,
    )
    return original_result


def analyze_batch(
    input_path: Path,
    output_path: Path,
    annotation_output_path: Path | None,
    limit: int | None = None,
    quick_max_side: int = 1200,
    quick_crop_ratio: float = 0.35,
) -> dict:
    """批量处理图片并输出兼容现有前端的识别和人工标注 JSON。"""
    files = batch_analyze.collect_input_files(input_path)
    if limit is not None:
        files = files[:limit]

    pdf_files = [path for path in files if path.suffix.lower() == ".pdf"]
    if pdf_files:
        raise ValueError(
            "当前 RapidOCR 测试脚本先处理图片；PDF 请先转换为图片后再测试。"
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    annotation_output_path.parent.mkdir(parents=True, exist_ok=True)

    init_started = time.perf_counter()
    ocr = create_rapidocr()
    init_seconds = time.perf_counter() - init_started
    batch_started = time.perf_counter()
    items = []

    for index, file_path in enumerate(files, start=1):
        page_result = analyze_image_header_only(
            file_path,
            ocr=ocr,
            page_number=index,
            quick_max_side=quick_max_side,
            quick_crop_ratio=quick_crop_ratio,
        )
        simplified_page = analysis.simplify_page_result(page_result)
        item = batch_analyze.simplify_result(
            {
                "pages": [simplified_page],
            }
        )[0]
        item["timing"] = page_result["timing"]
        item["orientation_info"] = page_result.get("orientation_info")
        items.append(item)
        print(
            f"[{index}/{len(files)}] "
            f"{file_path.name} -> {item['name']} "
            f"({page_result['timing']['total_seconds']:.3f}s)",
            flush=True,
        )

    elapsed_seconds = time.perf_counter() - batch_started
    unknown_items = [item for item in items if item["name"] == "未知类"]
    annotation_items = batch_analyze.build_manual_annotation_items(items)
    batch_analyze.save_unknown_annotation_template(
        annotation_items,
        annotation_output_path,
    )

    result = {
        "input": str(input_path),
        "ocr_engine": "RapidOCR",
        "ocr_runtime": "ONNXRuntime CPU",
        "ocr_model": "PP-OCRv5 mobile",
        "quick_max_side": quick_max_side,
        "quick_crop_ratio": quick_crop_ratio,
        "limit": limit,
        "status": "complete",
        "count": len(items),
        "unknown_count": len(unknown_items),
        "timing": {
            "model_init_seconds": round(init_seconds, 4),
            "batch_seconds": round(elapsed_seconds, 4),
            "average_seconds": round(
                elapsed_seconds / len(items) if items else 0.0,
                4,
            ),
        },
        "items": items,
        "unknown_items": unknown_items,
        "annotation_file": str(annotation_output_path),
    }
    output_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return result


def parse_args() -> argparse.Namespace:
    """解析 RapidOCR 批处理命令行参数。"""
    parser = argparse.ArgumentParser(
        description="使用 RapidOCR PP-OCRv5 mobile 批量识别病历图片表头。"
    )
    parser.add_argument("input", help="单张图片或图片文件夹")
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="识别结果 JSON 输出路径",
    )
    parser.add_argument(
        "--annotation-output",
        default=str(DEFAULT_ANNOTATION_OUTPUT),
        help="人工标注模板 JSON 输出路径",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="最多处理前 N 张图片，默认处理全部",
    )
    parser.add_argument(
        "--quick-max-side",
        type=int,
        default=1200,
        help="顶部 OCR 临时图最长边，默认 1200",
    )
    parser.add_argument(
        "--quick-crop-ratio",
        type=float,
        default=0.35,
        help="顶部 OCR 裁剪比例，默认 0.35",
    )
    return parser.parse_args()


def main() -> None:
    """运行 RapidOCR 图片批处理。"""
    args = parse_args()
    result = analyze_batch(
        Path(args.input),
        Path(args.output),
        Path(args.annotation_output),
        limit=args.limit,
        quick_max_side=args.quick_max_side,
        quick_crop_ratio=args.quick_crop_ratio,
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "count": result["count"],
                "unknown_count": result["unknown_count"],
                "timing": result["timing"],
                "output": args.output,
                "annotation_output": args.annotation_output,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()











