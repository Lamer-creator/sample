# AI 影视创作平台

一句话描述生成一部 15 秒的短视频。输入文字创意后，平台自动完成**分镜脚本编写 → 视频画面生成 → AI 配音 → 音画合成**全流程，输出成片。

基于 **FastAPI** 后端 + 原生 HTML 前端，调用**火山方舟（豆包）**大模型生成画面与脚本，使用 **edge-tts** 配音、**MoviePy + ffmpeg** 做音画合成，并已**容器化（Docker）**一键部署。

## 仓库结构

```
sample/
├── aigc.py            # FastAPI 后端 + 视频生成核心逻辑
├── index.html         # 前端页面（创作界面 + 模板库）
├── Dockerfile         # 容器构建配置（内置国内源加速）
├── requirements.txt   # Python 依赖
├── .env.example       # 环境变量模板（复制为 .env 后填入 Key）
├── .gitignore         # 忽略 .env、缓存、运行时产物
└── .dockerignore      # 构建镜像时排除的文件
```

## 技术栈

| 模块 | 技术栈 | 默认端口 | 说明 |
|------|--------|----------|------|
| **Web 后端** | FastAPI、Uvicorn | **8000** | 提供 `/` 页面与 `/generate` 生成接口 |
| **前端** | 原生 HTML + Tailwind | — | 创作界面、模板库预览 |
| **脚本生成** | 火山方舟 `doubao-seed` | — | 把创意拆成 3 幕分镜脚本（JSON） |
| **视频生成** | 火山方舟 `doubao-seedance` | — | 按分镜与画面比例生成视频片段 |
| **配音** | edge-tts（zh-CN-YunxiNeural） | — | 为每幕台词合成语音 |
| **音画合成** | MoviePy + ffmpeg | — | 裁剪、混音、拼接为成片 |

## 系统架构

```
┌──────────────────────────────────────────────┐
│  前端 index.html （创作界面 / 模板库）          │
└───────────────────────┬──────────────────────┘
                        │ HTTP  POST /generate
                        ▼
┌──────────────────────────────────────────────┐
│  FastAPI 后端 aigc.py  (:8000)                 │
│  ① 生成分镜脚本  ② 逐幕生成视频  ③ 逐幕配音    │
│  ④ MoviePy + ffmpeg 音画合成 → 输出 MP4        │
└───────────────────────┬──────────────────────┘
                        │
                        ▼
┌──────────────────────────────────────────────┐
│  火山方舟 Ark API                              │
│  doubao-seed（文本） / doubao-seedance（视频） │
└──────────────────────────────────────────────┘
```

## 功能概述

- **一句话生成**：输入创意，自动产出含台词、分镜的 15 秒短视频
- **画面比例自适应**：支持 16:9 / 9:16 / 1:1 / 4:3 / 3:4 / 21:9，可前端选择或从描述中智能识别
- **AI 配音**：edge-tts 为每幕台词合成中文语音并混入背景音
- **模板库预览**：前端内置多个示例视频，直观展示效果
- **容错重试**：单幕生成失败自动重试并跳过，避免整体阻塞

---

## ⚠️ 运行前必读：配置 API Key

本项目需要**火山方舟（Volcengine Ark）API Key** 才能运行。出于安全考虑，仓库中**不包含真实 Key**，请自行填写：

1. 前往 [火山方舟控制台](https://console.volcengine.com/ark) 开通服务并创建 API Key
2. 复制项目里的 `.env.example`，重命名为 `.env`
3. 把 `.env` 里的占位符替换成你自己的 Key：

   ```env
   ARK_API_KEY=你的真实Key
   ```

> `.env` 已被 `.gitignore` 排除，不会上传到 GitHub，可放心填写本地真实 Key。

## 环境要求

- **Docker**（推荐，免装 Python / ffmpeg）
- 或：**Python 3.11+** 且本机已安装 **ffmpeg**
- **火山方舟 API Key**（脚本生成 + 视频生成）

## 快速开始

### 方式一：Docker 运行（推荐）

```bash
# 1. 构建镜像
docker build -t aigc-app:latest .

# 2. 运行容器（自动读取 .env 中的 Key）
docker run -d --name aigc --env-file .env -p 8000:8000 aigc-app:latest
```

启动后浏览器访问： <http://localhost:8000>

> 国内拉取基础镜像 / 依赖较慢时，Dockerfile 已内置清华 apt 源与 pip 源加速。

### 方式二：本地直接运行

```bash
# 需提前安装 ffmpeg，并配置好 .env
pip install -r requirements.txt
uvicorn aigc:app --host 0.0.0.0 --port 8000
```

访问 <http://localhost:8000>

## API 速查

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/` | 前端创作页面 |
| `POST` | `/generate` | 生成视频，返回 MP4 文件流 |
| `GET` | `/media/{file}` | 模板库视频静态资源 |

**生成请求示例：**

```bash
curl -X POST "http://localhost:8000/generate" \
  -H "Content-Type: application/json" \
  -d "{\"prompt\": \"夕阳下的海边漫步\", \"ratio\": \"16:9\"}" \
  --output ai_movie.mp4
```

## 实现要点

- **分镜脚本**：要求模型严格输出 JSON（title + 3 幕 scenes），正则清洗后解析
- **画面比例**：把 `--ratio` 显式传给视频模型原生生成，再用 MoviePy 强制精确尺寸，避免比例漂移
- **生成轮询**：视频任务异步创建后轮询，单幕最长等约 5 分钟，超时即重试 / 放弃
- **音画合成**：背景音降至 0.4 倍 + 台词配音混合，逐幕裁剪 5 秒后拼接，导出 H.264 / 24fps
- **健壮性**：兼容 MoviePy 2.x 新旧 API，全部失败时返回明确错误而非空片

## 使用的模型

- 文本（脚本生成）：`doubao-seed-2-0-mini`
- 视频生成：`doubao-seedance-1-5-pro`
- 配音：`edge-tts`（zh-CN-YunxiNeural）
