# Antigravity 离线思维链汉化插件 (`agy-cot-translator`)

为 Google Antigravity 桌面端打造的 **纯离线、零 API 费用、0 显存占用、极低内存** 的思维链（`thinking`）中文实时翻译右侧边栏插件（官方合规 MCP App，不开启 `--remote-debugging-port`，不篡改宿主 DOM）。

同时提供完整可复现的 **隐私脱敏 → 垂域蒸馏 → 全量微调 → CT2 INT8 导出 → 本地纯 CPU 验收** 训练管线，支持直接下载 Release 中的预训练权重开箱使用，或基于自己的历史思维链语料继续微调并无缝热替换。

---

## 核心特性

- **0 显存 / 极低常驻内存**：
  - 薄纯 Python 标准库 MCP Server（零第三方服务端依赖），常驻工作集仅 **~26–32 MiB**；
  - 独立 CPU 翻译子进程（CTranslate2 INT8 + SentencePiece）**仅在缓存未命中时懒加载**，实测 Windows 峰值工作集 **~163–170 MiB**，**0 MB GPU 显存**；
  - 支持 **Windows Job Object (`KILL_ON_JOB_CLOSE`)** 防僵尸进程、空闲 **75 秒自动退出归零** 与侧边栏**一键卸载 Worker**。
- **0 损坏代码 / 公式 / 路径**：
  - 采用 `[T0]`, `[T1]` 先保护再分句 → 掩码联合微调 → `beam=2` 优先解码 → 占位符多重集校验（失败自动单句升 `beam=4` 重试或回退原文）→ 单遍还原；
  - 运行时结构保护覆盖代码块（含未闭合流式围栏）、LaTeX 公式（`$...$` / `$$...$$` / `\(...\)` / `\[...\]`）、CLI 标志、路径与驼峰/下划线标识符。
- **原生体验的 Antigravity MCP App 侧边栏**：
  - 官方 `@modelcontextprotocol/ext-apps` 单文件内联打包（~293 KB，零外链，适配宿主亮/暗色主题）；
  - 自动跟随当前对话（离线识别并过滤子 Agent）或搜索切换历史会话；
  - 支持 **双语对照 / 纯中文 / 纯英文**、**自动跟随译 / 按需点翻**、**Beam 2 极速 / Beam 4 精准**、SQLite WAL 掩码句级缓存与模型无缝热替换。

---

## 实测基准（Pilot `v0.1.0-pilot`，Windows 纯 CPU）

基座：`Helsinki-NLP/opus-mt-en-zh`（77M → 80 MB CT2 INT8），由 `tencent/Hy-MT3-7B` 蒸馏 1,948 条脱敏垂域句 + 483 条通用回放句全量微调（`lr=2e-5`）：

| 配置 | 磁盘体积 | 峰值工作集 (Windows) | 700 字块 P50 / P95 | 287 句 Dev `chrF++` | 500 句占位符精确率 | 代码/公式损坏 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| 零样本 `opus-mt` (beam=4) | 80.3 MB | 170.0 MiB | 482 / 549 ms | 24.29 | 90.6% | 0（回退 9.4%） |
| **Pilot `lr=2e-5` (beam=2)** | 80.3 MB | **162.9 MiB** | **314 / 401 ms** | **36.16 (+12.53)** | **98.2%** | **0**（回退 1.8%） |
| **Pilot `lr=2e-5` (beam=4)** | 80.3 MB | **170.2 MiB** | **385 / 477 ms** | **37.17 (+12.88)** | **98.6%** | **0**（回退 1.4%） |

> 注：FP32 `36.99` → INT8 `37.04`（`+0.04`，零量化掉点）；日常实时推理按 ≤128 SentencePiece token 预算安全切分，稳压 ≤175 MiB 峰值工作集红线。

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

从本仓库的 [Releases](https://github.com/akiame571-hub/agy-cot-translator/releases) 下载 `opus-mt-en-zh-cot-pilot-ct2-int8.zip`（~80 MB），解压至：

```text
models/pilot_lr2e5/opus-mt-en-zh-cot-ct2-int8/
```

（若后续放入全量训练权重至 `models/v1_full/opus-mt-en-zh-cot-ct2-int8/`，默认 `auto` 模式会自动优先热切换并按模型指纹隔离缓存。）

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

## 自行构建语料与微调模型（可复现流水线）

如果你想用自己的历史 Antigravity 思维链语料微调专属模型（支持在 Google Colab L4 / A100 上完成蒸馏与全量微调）：

### Step 1：本地抽取、脱敏与零泄漏划分

```powershell
.\.venv\Scripts\python.exe -m cot_translator.corpus --output data/pilot --seed 42
```

默认读取 `~/.gemini/antigravity/brain/` 下各会话的 `thinking` 字段（支持 `--brain-dir` 指定快照目录）。在任何长度切分前执行敏感信息审查，完成占位符保护、去重、跨会话零泄漏划分，并输出 `export/sanitization_audit.json`；**请仅上传经过审计的 `export/` 目录与 `pyproject.toml` / `src/`，严禁上传 `local/` 与原始对话日志**。

### Step 2：在 GPU（如 Colab L4 / A100）上蒸馏与全量微调

```bash
# 1) 教师对比与断点续传批量蒸馏（需要 transformers >= 5.6）
python -m pip install ".[teachers]"
cot-compare --data export --output comparison --batch-size 8
cot-distill --data export --teacher hy-mt3 --output distilled --batch-size 8

# 2) 全量微调 Marian 并导出 CT2 INT8（建议使用独立训练环境，transformers 4.x）
python -m pip install ".[train]"
cot-finetune --data distilled --output models/v1_full --lr 2e-5 --epochs 5
```

### Step 3：本地纯 CPU 验收

```powershell
.\.venv\Scripts\python.exe -m cot_translator.eval_local `
  --model models/v1_full/opus-mt-en-zh-cot-ct2-int8 `
  --pilot data/pilot `
  --distilled-dev artifacts/distilled/distilled_dev.jsonl `
  --benchmark-dir artifacts/baselines `
  --intra-threads 4 `
  --output artifacts/local_eval.json
```

---

## 测试

```powershell
# Python 后端、预处理、脱敏、Worker 与打包单测
.\.venv\Scripts\python.exe -m pytest -q

# 前端 XSS 渲染、状态合并与轮询控制单测
cd ui && npm test
```

---

## 架构概览

```text
Antigravity Host (MCP stdio / iframe)
  ├── dist/panel.html              # 单文件 MCP App UI（@modelcontextprotocol/ext-apps）
  └── cot_translator.mcp_server    # ~30 MiB 纯 Python stdlib MCP Server
        ├── transcript.py          # Windows 共享只读增量尾追 + 截断回查 + 离线子 Agent 过滤
        ├── cache.py               # SQLite WAL 掩码句级缓存 + 原子 settings.json
        ├── model_registry.py      # SHA-256 指纹热替换模型注册表
        ├── runtime_text.py        # 保护层包装 + <=128 SentencePiece token 安全切分
        └── worker_manager.py      # Windows Job Object 门禁 + 75s 空闲回收调度器
              └── worker.py        # 独立懒加载 CPU INT8 子进程（<=170 MiB，0 VRAM）
```

---

## 致谢与协议

- 代码与插件本体采用 [MIT License](LICENSE)。
- 离线翻译基座模型基于 [Helsinki-NLP/opus-mt-en-zh](https://huggingface.co/Helsinki-NLP/opus-mt-en-zh)（Apache-2.0），推理引擎采用 [CTranslate2](https://github.com/OpenNMT/CTranslate2)，蒸馏教师采用 [tencent/Hy-MT3-7B](https://huggingface.co/tencent/Hy-MT3-7B)。
