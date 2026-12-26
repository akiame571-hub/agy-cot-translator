# Antigravity 离线思维链汉化插件 (`agy-cot-translator`)

为 Google Antigravity 桌面端打造的 **纯离线、零 API 费用、0 显存占用、极低内存** 的思维链（`thinking`）中文实时翻译右侧边栏插件（官方合规 **原生 Sidecar UI 面板 + 轻量级 MCP 精翻工具** 混合架构，不开启 `--remote-debugging-port`，不篡改宿主 DOM）。

同时提供完整可复现的 **隐私脱敏 → 垂域蒸馏 → 全量微调 → CT2 INT8 导出 → 本地纯 CPU 验收 → 精翻/校正语料双轨增量微调** 管线，支持直接下载 Release 中的 `v1_full` 满血版预训练权重开箱使用，或基于自己的历史思维链与日常校正语料持续迭代热替换。

---

## 核心特性

- **0 显存 / 极低常驻内存**：
  - 纯 Python 标准库原生 Sidecar 回环服务（零第三方 Web 框架），独占唯一懒加载 CPU 翻译子进程（CTranslate2 INT8 + SentencePiece，Windows 峰值工作集 **~163–165 MiB**，**0 MB GPU 显存**）；
  - 配套 `--mcp-tools-only` 轻量 MCP 仅暴露 `cot_save_refined` 供后台 AI 精翻回写共享 SQLite WAL，零重复 `+` 入口、零重复 Worker；
  - 支持 **Windows Job Object (`KILL_ON_JOB_CLOSE`)** 防僵尸进程、空闲 **75 秒自动退出归零**、隐藏/`0×0` 预热帧零轮询与侧边栏**一键卸载 Worker**。
- **单对话精确绑定 + 历史零排队**：
  - 通过 Antigravity 原生 `SIDECAR_UI_ENTRYPOINT_AUX_PANE` 协议在打开侧边栏时**精确注入当前宿主 `conversationId`**，即使多对话并发运行也绝不串台、不被后台对话抢断（支持真实对话标题与非侵入式顶部活跃切换条）；
  - **打开哪个对话只翻译哪个，别的不管**：切换对话、隐藏、`0×0` 折叠或关闭面板时立即暂停轮询并取消无人观看对话的排队任务；
  - **历史包袱零排队**：打开/切换包含大量历史思考的对话时，已缓存译文通过只读 SQLite 水合直接显示，仅第一时间译出眼前**最新 1 条**思考块（历史旧块 0 排队）；实时新思考按**最新优先**翻译，主动向上翻阅历史时再按视口（有效重叠 ≥24 px、防抖 300 ms、单次最多 6 条）懒翻。
- **0 损坏代码 / 公式 / 路径**：
  - 采用 `[T0]`, `[T1]` 先保护再分句 → 掩码联合微调 → `beam=2` 优先解码 → 占位符多重集校验（失败自动单句升 `beam=4` 重试或回退原文）→ 单遍还原；
  - 运行时结构保护覆盖代码块（含未闭合流式围栏）、LaTeX 公式（`$...$` / `$$...$$` / `\(...\)` / `\[...\]`）、CLI 标志、路径与驼峰/下划线标识符。
- **AI 精翻保底 + 增量微调飞轮**：
  - 对单条离线译文不满意时，支持一键触发 **「✨ AI 精翻」**（自动拉起隔离的后台子对话精准重翻并回写，防递归过滤）或行内手动 **「校正」**；
  - 精翻与手动校正结果自动沉淀至 SQLite 反馈库（永久隔离留出测试会话），随时通过 **`cot-tune`** 在本机 GPU（如 RTX 3060 6 GB，峰值显存仅 ~1.45 GB）或 Google Colab 上增量微调并无缝热替换模型。

---

## 实测基准（`v1.0.0` 全量 `v1_full` vs Pilot，Windows 纯 CPU）

基座：`Helsinki-NLP/opus-mt-en-zh`（77M → 80 MB CT2 INT8），由 `tencent/Hy-MT3-7B` 蒸馏 **20,085** 条精确 4:1 配比语料（16,070 条脱敏垂域句 + 4,015 条通用回放句 + 长尾术语增强）全量微调（`lr=3e-5`，FP `45.86` → INT8 `45.81`，量化掉点仅 `-0.05`）：

| 配置 | 磁盘体积 | 峰值工作集 (Windows) | 700 字块 P50 / P95 | 287 句 Dev `chrF++` (同口径) | 472 句全量 Dev `chrF++` | 500 句占位符精确率 | 8 封存留出集 (7,635 句) | 代码/公式损坏 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 零样本 `opus-mt` (beam=4) | 80.3 MB | 170.0 MiB | 482 / 549 ms | 24.29 | — | 90.6% | — | 0（回退 9.4%） |
| Pilot `v0.1.0-pilot` (beam=2) | 80.3 MB | 162.9 MiB | 314 / 401 ms | 36.16 (+11.87) | — | 98.2% | — | 0（回退 1.8%） |
| Pilot `v0.1.0-pilot` (beam=4) | 80.3 MB | 170.2 MiB | 385 / 477 ms | 37.17 (+12.88) | — | 98.6% | — | 0（回退 1.4%） |
| **`v1_full` (beam=2，默认)** | 81.0 MB | **164.4 MiB** | **316 / 387 ms** | **44.00 (+19.71)** | **45.60** | **99.4%** | **99.97%** (100% 于 6/8 会话) | **0**（回退 0.6%） |
| **`v1_full` (beam=4，精准)** | 81.0 MB | **164.5 MiB** | **427 / 501 ms** | **44.00 (+19.71)** | **45.92** | **99.6%** | **99.97%** | **0**（回退 0.4%） |

> 注：8 份约 700 字的封存留出测试集长样张（共 37 句）在 `v1_full` 下实现 **100.00% 占位符精确、0 次回退、0 损坏**；日常实时推理按 ≤128 SentencePiece token 预算安全切分，稳压 ≤175 MiB 峰值工作集与 0 MB 显存红线。

---

## 快速安装与使用

### 1. 准备环境

要求 Python `>= 3.10`（构建前端 UI 时需 Node.js `>= 20`；仓库已附带预构建的 `dist/panel.html`，可直接 `--skip-build` 部署）。

```powershell
git clone https://github.com/akiame571-hub/agy-cot-translator.git
cd agy-cot-translator
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[cpu,test]"
```

### 2. 下载离线模型权重（或自行微调）

从本仓库的 [Releases](https://github.com/akiame571-hub/agy-cot-translator/releases) 下载 `opus-mt-en-zh-cot-v1-full-ct2-int8.zip`（~71 MB），解压至：

```text
models/v1_full/opus-mt-en-zh-cot-ct2-int8/
```

默认 `auto` 模式会自动优先热切换 `v1_full`（若不存在则回退至 `pilot_lr2e5`），并按模型 SHA-256 指纹自动隔离 SQLite 缓存。

### 3. 安装至 Antigravity 插件目录

```powershell
# 使用预构建的 dist/panel.html 直接部署（推荐）
.\.venv\Scripts\python.exe scripts/install_plugin.py --skip-build

# 若修改了 ui/ 源码，先在 ui/ 安装依赖再构建部署
cd ui && npm ci && cd ..
.\.venv\Scripts\python.exe scripts/install_plugin.py
```

脚本会将插件部署到 `~/.gemini/config/plugins/cot-translator/`，打开 Antigravity 右侧边栏 `+` → **「思维链翻译」** 或左侧全局入口即可使用。

---

## 日常反馈与双轨增量微调 (`cot-tune`)

在侧边栏中对不满意的译文点击 **「✨ AI 精翻」** 或 **「校正」** 后，译文会立即生效并沉淀至本地 `feedback_pairs` 表，可随时增量微调你的专属模型：

```powershell
# 1) 导出经脱敏审计的增量训练语料（自动与全量蒸馏回放配比防遗忘）
.\.venv\Scripts\python.exe -m cot_translator.incremental_tune export `
  --cache-db "$env:USERPROFILE\.gemini\antigravity\plugin_data\cot-translator\cache.sqlite3" `
  --output data/incremental

# 2A) 本地 GPU 增量微调（如 RTX 3060 6 GB，峰值显存 ~1.45 GB，自动导出 CT2 INT8）
.\.venv\Scripts\python.exe -m cot_translator.incremental_tune local `
  --base-model models/v1_full/best-fp `
  --cache-db "$env:USERPROFILE\.gemini\antigravity\plugin_data\cot-translator\cache.sqlite3" `
  --output models/v1_inc

# 2B) 或打包脱敏增量包，上传 Google Colab 运行
.\.venv\Scripts\python.exe -m cot_translator.incremental_tune colab-bundle `
  --cache-db "$env:USERPROFILE\.gemini\antigravity\plugin_data\cot-translator\cache.sqlite3" `
  --output artifacts/colab_incremental_bundle.zip
```

---

## 从零复现全量蒸馏与微调流水线

如果你想基于自己的历史 Antigravity 思维链语料从头蒸馏与微调：

### Step 1：本地抽取、隐私脱敏审计与零泄漏划分

```powershell
.\.venv\Scripts\python.exe -m cot_translator.corpus --profile full --output data/full --seed 42
```

默认读取 `~/.gemini/antigravity/brain/` 下各会话的 `thinking` 字段（支持 `--brain-dir` 指定目录）。在任何长度切分前执行敏感信息审查，完成占位符保护、去重、长尾术语补强、跨会话零泄漏划分，并输出 `export/sanitization_audit.json`；**请仅上传经过审计的 `export/` 目录与 `pyproject.toml` / `src/`，严禁上传 `local/` 与原始对话日志**。

### Step 2：在 GPU（如 Colab L4）上蒸馏与全量微调

```bash
# 1) 教师对比与断点续传批量蒸馏（需 transformers >= 5.6）
python -m pip install ".[teachers]"
cot-compare --data export --output comparison --batch-size 8
cot-distill --data export --teacher hy-mt3 --output distilled --batch-size 16

# 2) 全量微调 Marian 并导出 CT2 INT8（建议使用独立训练环境，transformers 4.x）
python -m pip install ".[train]"
cot-finetune --data distilled --output models/v1_full --lr 3e-5 --epochs 5 --batch-size 16 --eval-batch-size 64
```

### Step 3：本地纯 CPU 验收

```powershell
.\.venv\Scripts\python.exe -m cot_translator.eval_local `
  --model models/v1_full/opus-mt-en-zh-cot-ct2-int8 `
  --pilot data/full `
  --distilled-dev artifacts/distilled_full/distilled_dev.jsonl `
  --benchmark-dir artifacts/baselines `
  --intra-threads 4 `
  --output artifacts/stage2a_v1_full_eval.json
```

---

## 测试

```powershell
# Python 后端、预处理、脱敏、Sidecar、队列隔离、Worker、增量微调与打包单测（288 项）
.\.venv\Scripts\python.exe -m pytest -q

# 前端 XSS 渲染、双传输适配、绑定隔离、防抖回翻与生命周期单测（41 项）
cd ui && npm test
```

---

## 架构概览

```text
Antigravity Host (Sidecar AUX_PANE + MCP stdio)
  ├── dist/panel.html              # 单文件双模 UI（原生 Sidecar / MCP App 自动适配，304 KB 零外链）
  ├── cot_translator.sidecar_server # 纯 Python stdlib 回环 Sidecar（精确绑定 conversationId，唯一 Worker 宿主）
  │     ├── transcript.py          # Windows 共享只读增量尾追 + 截断回查 + ConversationService 标题/精翻调度
  │     ├── cache.py               # SQLite WAL 掩码句级缓存（只读水合 peek_many）+ 精翻反馈库 + 原子配置
  │     ├── model_registry.py      # SHA-256 指纹热替换模型注册表（auto 优先 v1_full）
  │     ├── runtime_text.py        # 保护层包装 + <=128 SentencePiece token 安全切分
  │     └── worker_manager.py      # 三级优先级调度（显式 > 最新实时 > 回翻）+ Job Object + 凭据剥离 + 75s 回收
  │           └── worker.py        # 独立懒加载 CPU INT8 子进程（<=165 MiB，0 VRAM）
  └── cot_translator.mcp_server --mcp-tools-only
        └── cot_save_refined       # 轻量 MCP 仅处理后台「✨ AI 精翻」回写共享 SQLite WAL（零 Worker）
```

---

## 致谢与协议

- 代码与插件本体采用 [MIT License](LICENSE)。
- 离线翻译基座模型基于 [Helsinki-NLP/opus-mt-en-zh](https://huggingface.co/Helsinki-NLP/opus-mt-en-zh)（Apache-2.0），推理引擎采用 [CTranslate2](https://github.com/OpenNMT/CTranslate2)，蒸馏教师采用 [tencent/Hy-MT3-7B](https://huggingface.co/tencent/Hy-MT3-7B)。
