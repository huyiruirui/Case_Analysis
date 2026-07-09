# -*- coding: utf-8 -*-
"""节点识别结果适配服务：给 scan-camera-demo 的第三方节点预分派接口提供后端支持。

暴露 `POST /node-assign`，接收 scan-camera-demo 上传的一批文件（base64），
调用 case_service.generate_case_nodes() 做识别，把结果翻译成
scan-camera-demo 期望的 {tempId, nodeCode, nodeName} 格式返回。

核心场景是"单张图片"（对应高拍仪一次拍照产出一张图），这种情况下一个文件正好
对应一个识别页面，映射关系没有歧义。

多页 PDF（一份文件里可能横跨多个不同文书类型）的正确处理方式还没有和组长确认，
暂时只做"取第一页结果代表整份文件"的占位处理，不追求这部分的准确性——
等结论定了再回来完善（见 scan-camera-demo/NODE_INTEGRATION_TODO.md 第2步）。

用法：python api_adapter.py
"""
from __future__ import annotations

import base64
import json
import shutil
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from PIL import Image

from case_service import generate_case_nodes

PROJECT_DIR = Path(__file__).resolve().parent
CODE_MAPPING_PATH = PROJECT_DIR / "case_code_mapping.json"
HOST = "127.0.0.1"
PORT = 18766


def load_code_mapping() -> dict[str, str]:
    with CODE_MAPPING_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def resolve_node_code(page: dict, code_mapping: dict[str, str]) -> tuple[str, str]:
    """把识别结果翻译成 nodeCode/nodeName。

    统一用 `page['node_name']` 做判定依据——这是 node_generator.resolve_node_name() 跑完
    node_mapping.json 整套归纳规则（机构前缀剥离 → 精确别名 → 别名前缀匹配 → 去括号说明 →
    后缀同义词 → 前后缀模式 → 后缀归一 → 兜底其他记录）算出来的最终结果，这套规则是
    业务侧精心整理、并且有历史bug记录验证过的（比如"首次病程记录"要归并显示成"病程记录"），
    不能只用 analysis.matched_standard_name（那个只覆盖 document_types.json 里置信度达标的
    39种标准类型，命中不了 node_mapping.json 那些归纳/合并规则，会漏掉大量业务侧已经定好的分类）。

    `code_mapping`（case_code_mapping.json）现在同时覆盖两类 key：
    ① document_types.json 的39种标准名（如"入院记录"）
    ② node_mapping.json 归纳规则产出的类别名（如"病程记录"、"同意书通知书"、"查房记录"）——
    这些是 resolve_node_name() 实际最常产出的字符串，比39种标准名本身更常被命中。

    node_name 在 code_mapping 里找不到对应 code 的（比如真的落到"其他记录"，或者是一段
    resolve_node_name() 保留下来的原始表头文字），直接把这段文字本身当 nodeCode 和 nodeName。
    """
    node_name = page.get("node_name") or "其他记录"
    if node_name in code_mapping:
        return code_mapping[node_name], node_name

    return node_name, node_name


def decode_upload(base64_data: str) -> bytes:
    if "," in base64_data and base64_data.strip().lower().startswith("data:"):
        base64_data = base64_data.split(",", 1)[1]
    return base64.b64decode(base64_data)


def is_valid_image(path: Path) -> bool:
    """检查图片能不能正常解码。

    ocr_engine.RapidOCREngine.analyze_pages() 逐页循环处理，中间没有 try/except——
    一批文件里只要有一张损坏/格式不对，会直接抛异常中断整个循环，前后其它页面的
    识别结果全部丢失（这是 Case_Analysis 核心引擎本身的行为，node_viewer_server.py
    走同一条链路应该也有这个问题，但改核心引擎超出这次集成的范围）。
    这里在送进 generate_case_nodes() 之前先自己校验一遍，把打不开的文件摘出去
    单独标记，不让它连累同批次里其它能正常处理的文件。
    """
    try:
        with Image.open(path) as image:
            image.load()
        return True
    except Exception:
        return False


class NodeAssignHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if urlparse(self.path).path != "/node-assign":
            self._send_json({"success": False, "error": "接口不存在"}, status=404)
            return

        try:
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self._send_json({"success": False, "error": "请求体不是合法 JSON"}, status=400)
            return

        files = body.get("files") or []
        if not files:
            # 成功响应直接返回裸数组：对应 scan-camera-demo 侧 mapThirdPartyResponse()
            # 兼容的两种格式之一（另一种是 {data:{assignments:[...]}}），选裸数组更简单
            self._send_json([])
            return

        tmp_dir = Path(tempfile.mkdtemp(prefix="node_assign_"))
        try:
            data = self._run_assignment(files, tmp_dir)
            self._send_json(data)
        except Exception as exc:  # noqa: BLE001 — 适配层统一兜底，避免把内部堆栈暴露给调用方
            print(f"[api_adapter] 识别失败：{exc}", flush=True)
            # 错误响应用非 2xx 状态码表达失败，scan-camera-demo 只看 response.ok，
            # 不会用 mapThirdPartyResponse 解析这个 body，格式不用对齐
            self._send_json({"success": False, "error": f"节点识别失败：{exc}"}, status=500)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _run_assignment(self, files: list[dict], tmp_dir: Path) -> list[dict]:
        temp_id_by_path: dict[str, str] = {}
        input_paths: list[Path] = []
        assignments: dict[str, dict] = {}

        for item in files:
            temp_id = item["tempId"]
            file_name = item.get("fileName") or temp_id
            raw_bytes = decode_upload(item["base64Data"])
            dest = tmp_dir / f"{temp_id}_{file_name}"
            dest.write_bytes(raw_bytes)
            temp_id_by_path[str(dest.resolve())] = temp_id

            # 图片打不开（损坏、根本不是图片）时不要送进 generate_case_nodes()——
            # 见 is_valid_image() 的说明，一张坏文件会拖垮整批文件的识别结果。
            # 直接标记成"识别失败"，跳过这个文件，剩下的文件正常走识别流程。
            if item.get("fileKind") == "image" and not is_valid_image(dest):
                assignments[temp_id] = {
                    "tempId": temp_id,
                    "nodeCode": "识别失败",
                    "nodeName": "识别失败",
                }
                continue

            input_paths.append(dest)

        code_mapping = load_code_mapping()

        if input_paths:
            result = generate_case_nodes(input_paths)

            # 单图场景：一个文件正好一页，直接按 original_file_path 一一对应。
            # 多页 PDF 场景：同一个 original_file_path 会出现多次，这里先取遇到的第一页代表整份文件
            # （占位处理，见文件顶部说明），后续页面忽略。
            for page in result["pages"]:
                original_path = str(Path(page["original_file_path"]).resolve())
                temp_id = temp_id_by_path.get(original_path)
                if not temp_id or temp_id in assignments:
                    continue
                node_code, node_name = resolve_node_code(page, code_mapping)
                assignments[temp_id] = {
                    "tempId": temp_id,
                    "nodeCode": node_code,
                    "nodeName": node_name,
                }
                # 详细诊断日志：以后再遇到分类结果对不上的情况，直接查日志就能看到
                # 每张图的原始标题、标准类型匹配情况、最终判定依据，不用重新要图片复现
                print(
                    f"[api_adapter] tempId={temp_id} raw_title={page.get('raw_title')!r} "
                    f"matched_standard_name={page.get('matched_standard_name')!r} "
                    f"node_name={page.get('node_name')!r} confidence={page.get('confidence')!r} "
                    f"=> nodeCode={node_code!r} nodeName={node_name!r}",
                    flush=True,
                )

        return [assignments[tid] for tid in temp_id_by_path.values() if tid in assignments]

    def _send_json(self, payload: dict | list, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format_string: str, *args) -> None:  # noqa: D401 — 复用标准库签名
        print(f"[api_adapter] {format_string % args}", flush=True)


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), NodeAssignHandler)
    print(f"[api_adapter] 节点分派适配服务已启动 → http://{HOST}:{PORT}/node-assign", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[api_adapter] 停止", flush=True)


if __name__ == "__main__":
    main()
