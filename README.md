# Case_Analysis — 病历表头识别与节点分类系统

把一份病历 PDF（或多张图片）自动识别成一棵"文书节点树"：逐页 OCR 识别标题、匹配标准文书类型、按页序切分归组，最终输出每一页属于哪个文书节点（入院记录 / 病程记录 / 检验报告…）。

详细的算法原理、置信度计算公式、每一步的真实测试数据，见 [系统业务逻辑说明.md](./系统业务逻辑说明.md)（这份 README 只讲"怎么跑起来、怎么对接"）。

---

## 核心能力

- **OCR 识别**：RapidOCR（PP-OCRv6 tiny 主推理 + PP-OCRv5 mobile 精度回退），只裁剪页面顶部表头区域识别，兼顾速度和准确率
- **文书类型匹配**：`document_types.json` 维护的标准文书名+别名库，模糊匹配 OCR 标题
- **节点归一化**：`node_mapping.json` 的多步映射规则，把同一类文书的不同写法（"评估记录"/"评估表"等）统一归并
- **页序切分**：按页码连续性 + 标题可靠性 + 续页信号词，自动判断哪些页属于同一份文书
- **人工复核**：识别置信度不足或页面归属存疑时标记 `need_review`，支持前端手动改归属/改节点名
- **持久化**：SQLite（`results/cases.db`）按文件组合指纹保存识别结果和人工改动，重传同一批文件可恢复

---

## 技术栈

- Python 3.12
- [RapidOCR](https://github.com/RapidAI/RapidOCR) + ONNX Runtime（CPU 推理）
- `pypdfium2`（PDF 渲染）、`Pillow`（图片处理）
- `SQLAlchemy` + SQLite（持久化）
- 后端服务：标准库 `http.server`，不依赖 Flask/FastAPI 等框架
- 前端维护界面：原生 HTML/CSS/JS（无构建步骤，直接由 Python 服务器托管静态文件）

---

## 快速开始

```bash
# 1. 创建虚拟环境并安装依赖（仓库里已有 .venv，一般不需要重新建）
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

# 2. 启动内部维护界面服务（开发时用这个，文件变化自动重启）
双击 启动服务器.bat
# 等价于：.venv\Scripts\python.exe dev_server.py

# 3.（可选）启动对外集成适配服务，给 scan-camera-demo 等外部项目调用
.venv\Scripts\python.exe api_adapter.py
```

`requirements-paddle-legacy.txt` 是旧版 PaddleOCR 流程的依赖，当前主链路（RapidOCR）不需要，只有还在跑存档的旧脚本时才需要装。

---

## 两个服务入口

系统对外暴露两个完全独立的 HTTP 服务，共用同一套核心识别逻辑（`case_service.generate_case_nodes()`），但服务对象不同：

| 服务 | 端口 | 面向对象 | 启动方式 |
|---|---|---|---|
| `node_viewer_server.py` | `127.0.0.1:18765` | 内部标注/调试用的可视化维护界面（识别结果查看、人工改归属、三个规则配置维护页面） | `启动服务器.bat`（内部跑的是 `dev_server.py`，带热重载） |
| `api_adapter.py` | `127.0.0.1:18766` | 给外部系统（如 scan-camera-demo）调用的轻量集成接口，只有一个 `POST /node-assign` | `python api_adapter.py` |

两个服务互不依赖，可以只启动其中一个。`node_viewer_server.py` 的详细接口列表见 [系统业务逻辑说明.md](./系统业务逻辑说明.md#第一步接收文件--node_viewer_serverpy)。

### 对外集成接口：`POST /node-assign`

给同事对接公司系统时最需要关注的接口。

**请求体**：

```json
{
  "files": [
    {
      "tempId": "任意唯一标识，原样透传返回",
      "fileName": "图片或PDF文件名",
      "fileKind": "image 或 pdf",
      "base64Data": "文件内容的 base64（可以带 data:xxx;base64, 前缀，也可以不带）"
    }
  ]
}
```

**响应**（成功时直接是裸数组，不包着 `{success, data}`）：

```json
[
  { "tempId": "同请求里的 tempId", "nodeCode": "bcjl", "nodeName": "病程记录" }
]
```

**当前已知限制**（交接时务必提前说明，避免对接时踩坑）：

1. **多页 PDF 只取第一页结果代表整份文件**——核心场景是"一次拍照=一张图=一页"，多页 PDF 横跨多种文书类型的正确处理方式还没定，目前是占位实现，不追求准确
2. **单张图片打不开时**（损坏、非法格式）会被单独标记 `nodeCode: "识别失败"`，不会拖累同批次其它文件的识别
3. **`nodeCode` 的编码规则是自造的**：`case_code_mapping.json` 手工维护的拼音首字母缩写（如 `bcjl` = 病程记录），不是医院/公司系统里已有的标准编码——接入真实业务系统前，需要跟对方核对编码规则是否要对齐
4. 服务只监听 `127.0.0.1`（本机回环地址），当前**没有做任何鉴权**；如果部署方式改成跨机器调用，需要先补一层鉴权（最简单是固定 Token 校验）

---

## 可维护的规则配置文件

不改代码，直接编辑这几个 JSON 文件即可调整识别行为，`node_viewer_server.py` 每次识别都会重新读取，不需要重启服务：

| 文件 | 作用 | 维护界面 |
|---|---|---|
| `document_types.json` | 标准文书名 + 别名库，OCR 标题模糊匹配的标准答案 | `node_viewer/config.html` 的"文书类型库"页签 |
| `node_mapping.json` | 节点名称归一化规则（后缀同义词/后缀归一化/精确别名/包含匹配） | 同上"节点命名规则"页签 |
| `config.json` | OCR阈值、置信度计算权重、标题过滤词黑名单、患者信息提取正则等 | 同上"标题过滤词黑名单"页签只覆盖其中两个字段，其余阈值/权重需直接改文件 |
| `case_code_mapping.json` | `api_adapter.py` 用的节点名→对外编码映射表 | 无维护界面，直接改文件 |

这三个维护界面的接口（`GET`/`POST /api/config/document-types`、`/node-mapping`、`/title-filters`）也被 `scan-camera-demo` 前端代理接入了一份，同事可以直接在那边的"节点识别规则配置"页面演示/操作，不用打开这边的 `node_viewer/config.html`。

---

## 目录结构（核心文件）

```
Case_Analysis/
├── case_service.py          识别流程统一入口 generate_case_nodes()
├── analysis.py               OCR结果→标题候选→文书类型匹配→置信度计算
├── node_generator.py         节点名称归一化 + 页序切分逻辑
├── ocr_engine.py              RapidOCR 双模级联封装
├── input_parser.py            PDF/图片→统一页面列表
├── patient_extractor.py       患者姓名/病案号提取
├── db.py                      SQLite 持久化（识别结果 + 人工改动）
├── config_loader.py            config.json 加载与缓存
├── node_viewer_server.py       内部维护界面服务（18765端口）
├── api_adapter.py               对外集成适配服务（18766端口）
├── dev_server.py                 开发用热重载包装器
├── node_viewer/                  内部维护界面前端（原生HTML/JS/CSS）
├── document_types.json            标准文书类型库
├── node_mapping.json               节点归一化规则
├── config.json                      OCR/置信度/过滤词等阈值配置
├── case_code_mapping.json            对外接口的节点编码映射表
├── results/cases.db                   识别结果与人工改动持久化数据库
└── files_for_analysis/                 人工测试用的样本病历图片/PDF
```

---

## 已知技术债 / 交接注意事项

- `ocr_engine.RapidOCREngine.analyze_pages()` 逐页循环没有 try/except，一批文件里只要有一张图片损坏就会中断整个批次——`api_adapter.py` 已经在送入识别前自己校验过一遍规避掉，但 `node_viewer_server.py` 走的是同一条核心引擎，理论上有同样的问题，还没有修
- `db.py` 的 `nodes`/`pages` 两张表虽然每次识别都会重新写入，但目前没有任何代码会反过来读取它们重建节点结构，是预留给未来"历史病历列表"功能的死代码
- `requirements-paddle-legacy.txt` 对应的旧版 PaddleOCR 流程是否还有人在用，需要跟组内确认，不确定的话不要清理
