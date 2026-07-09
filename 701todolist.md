# 701 任务清单（组长需求）

## ✅ ~~Bug F — 标准文书名匹配阈值不读配置文件~~（已解决，2026-07-02）

**问题**：`batch_analyze_rapidocr.py` 里真正跑在线上的 `evaluate_header_crop()` 函数（被
`analyze_image_header_only()` → `ocr_engine.RapidOCREngine` 调用，是 `node_viewer_server.py`
实际使用的识别路径）调用 `normalize_doc_type()` 时把标准文书名匹配阈值硬编码为字面量
`threshold=0.85`，没有读取 `config.json` 里的 `thresholds.standard_name_match`；同一个函数里
`extract_title_candidate()` 的 `min_score=0.55` 也是同样问题，没有读 `thresholds.title_candidate_min_score`。

**排查结果（第二项）**：`normalize_doc_type()` 在项目里一共被调用 3 处，另外两处
（`analysis.classify_page()` 和 `analysis.analyze_image_header_only()`，均在 `analysis.py`）
分别用参数默认值 0.65 和正确读取 `_cfg["thresholds"]["standard_name_match"]`——但这两处都不在
实际调用链上（没有任何地方调用 `analysis.analyze_image_header_only`，`classify_page` 只被
`analysis.analyze_image()` 调用，而 `analyze_image()` 本身也没人调用），确认是历史遗留的
未使用代码路径，不影响线上识别，本次未做改动。

**修复**：
- [x] `batch_analyze_rapidocr.py` 顶部新增 `from config_loader import get_config` + `_cfg = get_config()`
- [x] `evaluate_header_crop()` 里 `min_score=0.55` 改为 `min_score=_cfg["thresholds"]["title_candidate_min_score"]`
- [x] `evaluate_header_crop()` 里 `threshold=0.85` 改为 `threshold=_cfg["thresholds"]["standard_name_match"]`
- [x] 验证：`import batch_analyze_rapidocr` / `import ocr_engine` 均正常，无循环引用；
      `_cfg["thresholds"]["standard_name_match"]` 取值仍为 0.85，跟修复前数值一致，不影响现有识别效果

---

## ✅ ~~Bug G — `config.json` 修改后不会热生效，需重启整个服务~~（已解决，2026-07-02）

**问题**：`config_loader.py` 里 `_cfg = load_config()` 在模块**导入时执行一次**并缓存为模块级变量，
`ocr_engine.py` / `analysis.py` / `node_generator.py` / `patient_extractor.py` 全部在各自模块导入时
读取这份缓存（`_cfg = get_config()`）。`node_viewer_server.py` 是长期运行的进程，不会重新导入这些
模块，所以运行期间修改 `config.json` 不会生效，必须重启才能让新配置生效，跟 `config.json` 自身
`_how_to_use` 字段承诺的"重新点击【开始识别】即可生效"矛盾。

**采用方案①**（按需读取，代价是每次分析多一次文件 IO，可忽略不计）：

- [x] `config_loader.get_config()` 去掉模块级缓存，改为每次调用都重新读取 `config.json`
- [x] 给 `analysis.py` / `node_generator.py` / `ocr_engine.py` / `patient_extractor.py` /
      `batch_analyze_rapidocr.py` 五个模块各自新增 `reload_config()` 函数，重新读取配置并刷新
      自己模块级的阈值/正则/关键词表常量（这些常量是导入时从 config 拆出来的值拷贝，只重新赋值
      `config_loader` 内部缓存不会传播过去，必须每个模块自己重新赋值）
- [x] 顺带修了 `ocr_engine.RapidOCREngine.__init__` 的另一个隐藏坑：原来 `quick_max_side`/
      `quick_crop_ratio` 用参数默认表达式 `= _cfg["ocr"]["max_side"]`，这种写法只在函数**定义时**
      （也就是模块导入时）求值一次，等于又缓存了一份旧配置——即使调用方重新实例化 `RapidOCREngine()`
      也拿不到新值。改成在 `__init__` 内部读取当前 `_cfg`。
- [x] `case_service.py` 新增 `_reload_all_config()`，在 `generate_case_nodes()`（也就是每次
      `POST /api/analyze` 的入口）开始时统一调用上述五个模块的 `reload_config()`
- [x] 端到端验证：先导入模块拿到基准值 0.65 → 直接改 `config.json` 到 0.42，模块仍读到旧值 0.65
      （证明不会自动感知文件变化）→ 调用 `_reload_all_config()` 后正确读到 0.42 → 恢复原配置文件后
      重新验证所有六个阈值（`reliable_title`/`suspicious_title`/`landscape_aspect_ratio`/
      `fallback_threshold`/`max_side`/`header_crop_ratio`）全部还原正确

**注意**：`document_types.json` / `node_mapping.json` 本来就不受这个问题影响（按需读取，不是模块级
缓存），不需要改动。

---

## Bug E — 临时文件自动清理

**问题**：每次分析 PDF 产生的临时文件（渲染图、表头裁剪图、旋转图、缩放图）从不清理，
长期运行后 `.paddlex_cache/` 累计超过 **11 GB**，且全部是一次性中间产物，无任何保留价值。

**数据现状（实测）**：

| 子目录 | 文件数 | 大小 |
|---|---|---|
| `rendered_pages` | 8450个 | 7.9 GB |
| `header_crops` | 8609个 | 2.9 GB |
| `rotated_header_crops` | 1181个 | 236 MB |
| `resized_images` | 97个 | 139 MB |

**清理策略**：
- `header_crops` / `rotated_header_crops` / `resized_images`：分析完成后**立即删除**（前端不需要访问）
- `rendered_pages`：前端通过 `/api/pages/:id` 访问，需保留至会话结束；**下次新分析开始时**统一删除上次残留

- [x] 在 `case_service.py` 的 `generate_case_nodes()` 末尾添加 OCR 中间文件清理逻辑
- [x] 在 `node_viewer_server.py` 的分析入口处，新分析开始前清理上一次的 `rendered_pages`
- [x] 手动清空当前已累积的 `.paddlex_cache/` 目录

---

## 1. 整体数据流图框架

**目标**：梳理从文件输入到前端展示的完整数据流，绘制模块关系图。

- [x] 梳理当前各模块的输入输出格式（`input_parser` → `ocr_engine` → `node_generator` → `case_service` → `node_viewer_server` → 前端）
- [x] 确定每个模块之间传递的数据结构字段定义（已写入"模块间数据接口（字段级定义）"一节，覆盖5个边界）
- [x] 绘制数据流图（已用 Mermaid 绘制，含 `.paddlex_cache/` 落盘节点和 `analyze_lock` 标注）
- [x] 标注哪些环节有缓存、哪些环节有异步处理（已在 Mermaid 图中以黄色节点标注4个磁盘缓存位置）

---

## 2. 算法的 Action 具体定义

**目标**：明确算法对每一张图片/每一页 PDF 具体执行了哪些动作，形成文档。

- [x] 列出每一步 action 的名称、输入、输出和触发条件：
  - PDF 渲染（`pypdfium2` 逐页转图）
  - 表头裁剪（`prepare_header_crop_for_ocr`）
  - v6 tiny 主推理
  - v5 mobile 回退推理（触发条件：置信度 < 0.75）
  - 横向旋转检测（触发条件：宽高比 ≥ 1.2 或 OCR 块数异常）
  - 标题候选提取（`extract_title_candidate`）
  - 节点名称归一化（`resolve_node_name` 五阶段链路）
  - 续页信号检测（`detect_continuation_signals`）
  - 节点切分与归并（`generate_document_nodes`）
- [x] 说明每个 action 的耗时量级（参考已有计时日志）
- [x] 说明每个 action 可能的失败模式和兜底行为

---

## 3. 为每个 Action 添加可供人工维护的 Interface

**目标**：让非开发人员（如标注员、业务同事）能够通过配置文件或前端界面干预每个关键决策，而无需修改代码。

- [x] **节点命名规则维护界面**：`node_mapping.json` 的可视化编辑入口（当前需手动改文件）
  - exact_aliases 的增删改查
  - suffix_normalization / suffix_synonyms 的增删改查
  - prefix_suffix_normalization contains 规则的增删改查
- [x] **文书类型库维护界面**：`document_types.json` 的可视化编辑入口
  - 新增文书类型、添加别名、删除废弃类型
- [x] **算法参数配置文件**：将当前分散在各模块中硬编码的关键阈值统一提取到独立配置文件（`config.json`），无需改代码即可调整。需覆盖以下全部参数：
  - `ocr_fallback_threshold`（当前 0.75）：v6_tiny 置信度低于此值时触发 v5_mobile 回退
  - `standard_name_match_threshold`（当前 0.85）：`match_score` 高于此值才认为命中标准文书名
  - `raw_header_min_confidence`（当前 0.65）：未命中标准名但置信度低于此值→降为无标题页处理
  - `reliable_title_threshold`（当前 0.65）：置信度低于此值不自动创建新节点
  - `suspicious_title_confidence`（当前 0.60）：低于此值不创建疑似节点，按续页继承处理
  - `rotated_title_accept_threshold`（当前 0.85）：旋转后置信度需高于此值才采用旋转结果
  - `landscape_aspect_ratio`（当前 1.2）：图片宽高比超过此值才触发横版旋转路径
  - `header_crop_ratio`（当前 0.35）：只对页面顶部此比例区域做 OCR
  - `ocr_max_side`（当前 1200px）：裁剪图最长边上限，控制 OCR 速度
- [x] **续页信号词维护**：续页关键词列表（"第X页""续页"等）可通过配置文件扩充，无需改代码
- [x] **患者信息提取规则维护**：`patient_extractor.py` 中以下两类规则目前写死在代码里，换医院时需改代码；应提取到配置文件：
  - 姓名/病案号的正则提取格式（不同医院可能用"患者：""姓名："等不同前缀）
  - 字段过滤词列表（"性别""科室""床号"等不应被误识别为姓名的字段名）
- [x] **标题过滤词黑名单维护**：`extract_title_candidate()` 中有一张写死的黑名单，包含"医院""签名""医师""编码"等词——OCR 识别出的文字块如包含这些词就被跳过，不参与标题评选。应提取到配置文件，方便针对不同医院格式增删词条
  - `title_filter_keywords`、`patient_field_keywords` 已提取到 `config.json`（此前完成）；2026-07-03 补齐"维护配置规则"页面的可视化编辑面板（新增 Tab「🚫 标题过滤词黑名单」，两个标签式词条列表，支持增删），此前该子项误标记为已完成但实际未做界面，现已补上
- [x] **人工覆盖持久化**：前端的手动改动（节点改名、页面归属调整）在重启后能自动恢复（按文件哈希持久化到 JSON）

---

## 3.5 人工标注反哺机制

**目标**：将前端用户的手动改动（节点改名、页面归属调整）自动反哺回 `document_types.json` 和 `node_mapping.json`，使算法随使用积累越来越准确。

**背景**：原有 `annotation_feedback.py` 是离线命令行工具，只服务于旧的批处理标注流程，已删除。当前 Web 前端的手动改动不会影响任何配置文件，改动在重启后全部丢失，与词典的闭环完全断开。本任务在任务 3（人工维护 Interface）完成后接着做，依赖其提供的词典编辑能力。

**核心逻辑**：

用户在前端手动改动后，系统能自动判断：

| 改动类型 | 系统建议的反哺动作 |
|---|---|
| 把某页从节点 A 改到节点 B | 说明 OCR 识别出的标题被错误归类，建议把该页原始标题加入节点 B 对应文书的 `aliases` |
| 把节点名从"手术记录"改为"手术记录单" | 说明"手术记录单"是一种合法变体名，建议加入 `node_mapping.json` 的 `exact_aliases` |
| 多次把同一种识别结果改为同一个目标 | 出现频次达到阈值时，自动提升为"建议入库"候选，推送给管理员确认 |

**实现步骤**：

- [ ] 在 `POST /api/apply-manual` 处理完改动后，记录每条改动的"原始OCR标题 → 人工目标节点名"映射
- [ ] 设计反哺候选数据结构，存入本地 JSON 文件（`results/feedback_candidates.json`）
- [ ] 在任务 3 的维护界面中新增"反哺候选"列表页，展示待确认的候选项及出现频次
- [ ] 管理员在界面上点击"确认入库"后：
  - 自动将新别名写入 `document_types.json` 对应文书的 `aliases`，或
  - 自动将映射规则写入 `node_mapping.json` 的 `exact_aliases`
- [ ] 点击"忽略"则将该候选标记为已忽略，不再重复提示
- [ ] 在任务 6（数据库）完成后，将反哺记录从本地 JSON 迁移到数据库持久化

---

## 4. 开发 GPU 线程算法

**目标**：在有 GPU 的环境下，将 OCR 推理切换到 GPU 加速，大幅降低单页耗时。

**调研结论**：RapidOCR 底层用的是 onnxruntime，GPU 加速不是靠切换 `engine_type`（那个枚举只有
`ONNXRUNTIME`/`OPENVINO`/`PADDLE`/`TORCH`/`TENSORRT`/`MNN` 几种推理框架，不是"CPU/GPU"的区分），
而是通过 `EngineConfig.onnxruntime.use_cuda` 这个开关控制。RapidOCR 内部（`provider_config.py`）
本来就自带"检测不到 CUDA 就自动回退 CPU"的保护逻辑（检查 `onnxruntime.get_device()=="GPU"` 且
`CUDAExecutionProvider` 在可用列表里），不会因为开了 `use_cuda=True` 但环境没GPU就报错崩溃。

- [x] 调研 ONNXRuntime GPU（CUDA ExecutionProvider）在当前模型上的兼容性——确认走
      `EngineConfig.onnxruntime.use_cuda` 开关，RapidOCR 自带优雅降级
- [x] 调研 RapidOCR 是否支持直接切换到 GPU 推理——不是切 `engine_type`，是设 `use_cuda`（见上）
- [x] 实现 GPU/CPU 自动切换逻辑（`batch_analyze_rapidocr.py`）：新增 `_detect_gpu()`，通过
      `"CUDAExecutionProvider" in onnxruntime.get_available_providers()` 检测，检测异常也吞掉
      返回 False；`create_rapidocr_v6_tiny()`/`create_rapidocr_v5_mobile()` 都加上
      `"EngineConfig.onnxruntime.use_cuda": _GPU_AVAILABLE`；启动时打印一行当前用的是 GPU 还是 CPU
- [x] 本机（无 GPU）验证不影响现有功能：单页 OCR 结果、66 页完整流程（页数/节点数/患者姓名/病案号）
      均跟改动前完全一致，`_GPU_AVAILABLE` 正确检测为 `False`，等效于原来什么都没传（yaml 默认值
      本来就是 `use_cuda: false`），是纯粹的新增能力，不改变任何现有行为
- [ ] **仍需在真实 GPU 环境验证**：本机没有 GPU，只验证了"检测到无GPU→正确回退CPU、不影响现有功能"
      这一半；"检测到有GPU→真的启用CUDA、且确实提速"这一半还没有条件验证。需要短租云GPU实例
      （几块钱/小时的量级）或者问组长要一台内部GPU机器测一下，跑一遍同样的 66 页 PDF 对比耗时
- [ ] 确认运行环境是否有可用 GPU 及 CUDA 版本——留到有 GPU 环境时一并做
- [ ] 在 GPU 模式下重新评估双模级联策略的必要性（GPU 单模推理可能已足够快）——留到有 GPU 环境时再看
- [ ] 对 GPU 模式进行速度基准测试，与 CPU 对比——留到有 GPU 环境时再测

---

## 5. 泛化能力提升

**目标**：提升算法在不同医院、不同版式、不同图像质量下的识别准确率。

> 暂记，后续展开讨论具体方向。

- [ ] 待定

---

## 6. 数据库保存内容

**目标**：将当前存在内存/JSON 文件中的病历数据、识别结果、人工修正持久化到数据库。

- [x] 与组长确认数据库类型（MySQL / PostgreSQL / SQLite / 其他）→ **先用 SQLite 本地开发，后续接入总系统时迁移到公司数据库；用 SQLAlchemy 统一接口，切换时只改连接字符串**

### 前置设计决策

- [x] **渲染图不进数据库**：渲染图是从 PDF 派生的缓存，原始 PDF 在手随时可重新生成，无需永久保存。继续按现有策略作为临时缓存处理，`pages` 表不存 `image_path`。用户查看历史病历的图片时需重新上传 PDF，系统自动恢复节点结构和人工改动。
- [x] **稳定主键**：`case_id` 每次上传都重新生成，不稳定。以 `file_hash`（SHA1 文件指纹）作为 `cases` 表唯一键，同一份 PDF 无论上传多少次指纹不变，数据库始终能认出来。

### 表结构设计

- [x] **`cases` 表**：一份 PDF 对应一条记录，`file_hash` 唯一
  - `file_hash` TEXT UNIQUE — SHA1，跨会话稳定标识
  - `case_id` TEXT — 最近一次识别生成的 UUID，用于前端
  - `source_filename` TEXT — 原始文件名
  - `total_pages` INTEGER
  - `patient_name` TEXT — OCR 自动提取（可空）
  - `record_number` TEXT — 病案号（可空）
  - `patient_name_manual` TEXT — 用户手动填写（覆盖自动值）
  - `record_number_manual` TEXT
  - `created_at` DATETIME — 首次上传时间
  - `updated_at` DATETIME — 最近一次保存时间

- [x] **`nodes` 表**：一个节点对应一条记录
  - `node_id` TEXT — "node_0001" 或手动创建的 "node_m_<hex>"
  - `file_hash` TEXT FK → cases
  - `name` TEXT — 节点显示名称
  - `source` TEXT — "auto" | "manual"
  - `status` TEXT — "auto_confirmed" | "need_review" | "manually_assigned"
  - `page_count` INTEGER
  - `start_page` INTEGER
  - `end_page` INTEGER
  - `root_page_id` TEXT
  - `confidence` REAL
  - `source_titles` TEXT — JSON 数组序列化（SQLite 无原生数组）
  - `display_order` INTEGER — 节点在前端的排列顺序

- [x] **`pages` 表**：一页对应一条记录
  - `page_id` TEXT PK — "page_0001"
  - `file_hash` TEXT FK → cases
  - `node_id` TEXT FK → nodes
  - `page_number` INTEGER
  - `source_type` TEXT — "pdf" | "image"
  - `raw_title` TEXT — OCR 识别出的原始表头
  - `recognized_name` TEXT — 标准文书匹配名称
  - `page_role` TEXT — root/repeated_header/confirmed_continuation/continuation_candidate/suspected_root/unassigned
  - `assignment_method` TEXT — reliable_header/continuation_signal/previous_node_inherit 等
  - `assignment_confidence` REAL
  - `confidence` REAL — OCR 置信度
  - `need_review` BOOLEAN
  - `status` TEXT — "auto_confirmed" | "need_review" | "manually_assigned"
  - `rotation_applied` INTEGER — 旋转角度（0/90/270）
  - `ocr_model` TEXT — "v6_tiny" | "v5_mobile"
  - `ocr_seconds` REAL

- [x] **`manual_overrides` 表**：记录每一条人工改动（替换当前整份快照存储）
  - `id` INTEGER PK AUTOINCREMENT
  - `file_hash` TEXT FK → cases
  - `change_type` TEXT — "page_reassign" | "node_rename"
  - `target_id` TEXT — 被改动的 page_id 或 node_id
  - `original_value` TEXT — 改动前的节点名或节点 id
  - `new_value` TEXT — 改动后的值
  - `applied_at` DATETIME
  - `operator` TEXT — 预留操作人字段（多用户阶段填入）

### 接口实现

- [x] 用 **SQLAlchemy ORM** 封装数据库操作，放在新文件 `db.py`（四张表：cases / nodes / pages / manual_overrides）
- [x] 服务器启动时调用 `init_db()` 自动建表（已接入 `main()` 函数）
- [x] 识别完成后调用 `save_case(case_data)` 写入 cases / nodes / pages 三张表（已接入 `/api/analyze` 路由）
- [x] apply 改动时调用 `save_overrides()` 写入 manual_overrides 表（已接入 `apply_manual_overrides()`）
- [x] 实现 `db.load_case(file_hash)` — 查询并重建完整 case_data，替换当前 `load_case_overrides()` 的文件读取逻辑
- [x] **替换任务3的临时方案**：`results/saved_cases/<hash>.json` 文件读写全部迁移到数据库，`save_case_overrides()` 和 `load_case_overrides()` 两个函数删除，业务逻辑不变

### 其他事项

- [x] 在 `db.py` 中实现 `get_case_list()` — 返回所有历史病历摘要（file_hash、文件名、患者名、上传时间），供后续"历史病历"功能使用（函数已实现，API 路由留至任务7接入）
- [x] 确认隐私合规要求：数据端由其他同事负责，本模块不处理数据脱敏；图片脱敏作为独立新业务单独立项（见《图片脱敏任务清单.md》）

---

## 7. 生成程序算法 API（接入总系统）

**目标**：将当前本地工具封装为标准 HTTP API，供医院总系统调用。

- [ ] 确认接口调用方式（同步返回 / 异步回调 / 消息队列）
- [ ] 设计 API 端点：
  - `POST /api/v1/analyze`：上传 PDF 或图片，返回 case_id 和识别结果
  - `GET /api/v1/cases/{case_id}`：查询指定病历的节点和页面结构
  - `GET /api/v1/cases/{case_id}/pages/{page_id}/image`：获取页面图片
  - `POST /api/v1/cases/{case_id}/overrides`：提交人工修正
  - `GET /api/v1/health`：服务健康检查
- [ ] 补充响应结构中的元数据字段：错误码、模型版本、规则版本、处理耗时
- [ ] 编写 API 文档（请求格式、响应字段说明、错误码列表）
- [ ] 实现认证机制（token 或 API key）
- [ ] 对并发请求进行压测，确认最大 QPS 和超时策略
- [ ] **重构为多用户架构**（当前 `ViewerState` 是全局单例，多个浏览器共享同一份状态，会互相覆盖数据）：
  - 用 Flask / FastAPI 替换当前原生 `HTTPServer`，支持 session 管理
  - 每次打开页面分配唯一 `session_id`，所有 API 请求携带它
  - `ViewerState` 从单例改为 `dict[session_id → ViewerState]`，实现状态隔离
  - 每个 session 的上传文件和渲染图放在独立目录，防止互相覆盖
  - OCR 任务引入队列机制，同时只跑 N 个（视 CPU 核数），其余排队等待（当前 `analyze_lock` 只是单用户防双击，不是多用户队列）
  - session 数据持久化依赖任务 6（数据库），用户关闭浏览器再打开可恢复历史病历

---

## 8. 日志输出与前端置信度展示

**目标**：在前端每张图片下方显示 OCR 置信度和识别耗时，同时完善后端日志。

**前端部分（`node_viewer/app.js` / `style.css`）：**
- [x] 在每张病历图片的标题栏或底部新增信息栏，显示：
  - 识别置信度（`confidence`，保留一位小数百分比）
  - 使用的 OCR 模型（`ocr_model`：快速模型 / 精准模型(回退) / 快速模型(回退无改善)）
  - 该页 OCR 推理耗时（`ocr_seconds`，保留三位小数）
  - 是否触发旋转（`rotation_applied` 非 0 时显示）
- [x] 对置信度按区间用颜色区分（绿色 ≥ 0.85、橙色 0.6–0.85、红色 < 0.6）
- [x] 在病历顶部 caseSummary 显示汇总信息：总耗时（挂钟时间）+ OCR 推理时间（用户要求去掉回退页数）

**后端部分（`case_service.py` / `ocr_engine.py`）：**
- [x] 在 `simplified_pages` 中补充 `ocr_seconds` 字段（从 `result["timing"]["ocr_seconds"]` 取）
- [ ] 在 `case_service.py` 中统计并输出全局耗时摘要日志（总耗时、单页均值、回退率）——留至任务 7 API 阶段一并处理
- [ ] 完善结构化日志格式，方便后续接入日志系统（ELK / Loki 等）——留至任务 7 API 阶段一并处理

---

## 9. 末尾无表头页归属优化（"其他内容"兜底节点）

**目标**：修复当前逻辑将 PDF 末尾连续无表头页全部归入最后一个节点续页的问题，改为归入独立的"其他内容"兜底节点。

**问题描述**：

当前 `generate_document_nodes`（[`node_generator.py`](node_generator.py)）的续页判断逻辑为：
- 如果一页没有可识别的表头（`raw_title` 为 None 或置信度过低），则视为前一个节点的续页。
- 对于 PDF 末尾的若干页（如纯图像、签名页、空白页、附加材料），它们同样没有表头，
  但既不属于前面任何已识别节点的内容，也不应自动续接最后一个正式节点。
- 当前结果：这些页面会被归入最后一个识别到的节点，造成节点页数虚高。

**期望行为**：

若某页：
1. 无可识别表头（`raw_title` 为 None 且置信度低于可靠阈值），**且**
2. 与前一个节点的续页信号弱（无"第X页""续"等关键词，非表格延续型文书），**且**
3. 位于 PDF 末段（或夹在两个正式节点之间但与两者均无关联）

则将其归入一个名为**"其他内容"**的兜底节点，而非强制续接上一个节点。

**建议实现思路**：

- [ ] 在 `generate_document_nodes` 的续页判断中，增加"弱关联检测"：
  - 若前一个节点的类型是非续页型文书（如"病程记录"这类通常一张表一页），而当前页无表头且续页信号弱，则不归入该节点
  - 如果当前页的续页信号词检测得分为 0（无任何关键词匹配），判定为弱关联
- [ ] 引入**"其他内容"节点**作为兜底：
  - 节点名称：`其他内容`（固定），或可配置
  - 不参与正常节点排序，放在最后
  - 在前端以灰色或特殊样式标注，与正式文书节点区分
- [ ] 对末尾连续无表头页额外加强判断：
  - 如果最后 N 页（N 可配置，默认 5）都没有被正式节点续接信号覆盖，强制拆出至"其他内容"
- [ ] 在 `node_mapping.json` 或配置文件中新增参数：
  - `fallback_node_name`：兜底节点名称（默认 `"其他内容"`）
  - `tail_orphan_threshold`：末尾孤立页判定的最低连续页数（默认 3）

**涉及文件**：
- [`node_generator.py`](node_generator.py) — 续页归并逻辑（`generate_document_nodes` 或 `detect_continuation_signals`）
- [`node_mapping.json`](node_mapping.json) — 可配置参数入口
- [`node_viewer/app.js`](node_viewer/app.js) — 前端对"其他内容"节点的特殊渲染

---

## 建议执行顺序

### 第一阶段：打地基（先做，后续一切依赖于此）

| 顺序 | 任务 | 理由 |
|---|---|---|
| 1 | **任务 1 — 数据流图** | 所有人对系统的理解必须对齐，API 设计、数据库建表、接口维护都以此为基准，没有它后面的工作容易走偏 |
| 2 | **任务 2 — Action 文档** | 在数据流清楚之后，把每一步算法动作写成文档，是任务 3（界面）、任务 7（API）、任务 8（日志）的共同输入 |

### 第二阶段：可见成果（改动小、上线快、立即有用）

| 顺序 | 任务 | 理由 |
|---|---|---|
| 3 | **任务 8 — 前端日志与置信度展示** | 后端字段（`ocr_seconds`、`ocr_model`）已基本就绪，只需前端显示层改动；效果直接可见，演示价值高，且不依赖数据库或 API |
| 4 | **任务 9 — 末尾无表头页归属优化** | 纯逻辑修复，不依赖数据库和 API；归类错误直接影响病历结构准确性，早修早收益；与任务 8 可并行 |
| 5 | **任务 3 — 人工维护 Interface** | `node_mapping.json` 和 `document_types.json` 的可视化编辑能力可以大幅降低日常运营成本，不需要数据库就可以先做前端配置页 |
| 6 | ~~**任务 3.5 — 人工标注反哺机制**~~ | 依赖多用户上线后有足够样本量才有意义；暂缓，在任务 9 完成后再评估是否推进 |

### 第三阶段：系统集成（核心目标，工作量最大）

| 顺序 | 任务 | 理由 |
|---|---|---|
| 5 | **任务 6 — 数据库** | API 的持久化依赖数据库，必须先于 API 完成；建表前需要数据流图（任务 1）和 Action 文档（任务 2）确认字段 |
| 6 | **任务 7 — API** | 数据库就绪后才能实现完整的 API（写入 + 查询）；这是接入总系统的最终交付物，放在数据库之后 |

### 第四阶段：性能与长期能力（视资源和需求推进）

| 顺序 | 任务 | 理由 |
|---|---|---|
| 7 | **任务 4 — GPU 线程** | 取决于部署环境是否配备 GPU；在系统集成完成后再优化速度更合理，避免优化方向随架构调整而作废 |
| 8 | **任务 5 — 泛化能力** | 长期方向，需要积累真实错误案例后针对性展开，不适合在系统未稳定前投入 |

### 依赖关系总览

```
任务1（数据流图）
    └── 任务2（Action文档）
            ├── 任务3（人工Interface）
            │       └── 任务3.5（反哺机制）← 暂缓，任务9完成后再评估
            ├── 任务6（数据库）
            │       └── 任务7（API）
            ├── 任务8（日志展示）← 可与任务3/9并行
            └── 任务9（末尾归属兜底）← 可与任务3/8并行

任务4（GPU）← 独立，任何阶段均可启动，建议第三阶段后
任务5（泛化）← 独立长期项
```
