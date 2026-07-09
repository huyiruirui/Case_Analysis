# -*- coding: utf-8 -*-

from __future__ import annotations

import json
from pathlib import Path

_CONFIG_PATH = Path(__file__).resolve().parent / "config.json"


def load_config() -> dict:
    return json.loads(_CONFIG_PATH.read_text(encoding="utf-8-sig"))


def get_config() -> dict:
    """每次调用都重新读取 config.json，保证维护界面改动无需重启服务即可生效。

    各调用方模块在导入时会把这里返回的值拆出来存成自己的模块级常量
    （如 RELIABLE_TITLE_THRESHOLD），那部分是一次性快照；真正的热更新
    由各模块自己的 reload_config() 函数负责，在每次 /api/analyze 请求开始时
    统一调用（见 case_service.generate_case_nodes()）。
    """
    return load_config()
