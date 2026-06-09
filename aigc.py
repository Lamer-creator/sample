import os
import json
import re
import time
import requests
import asyncio
import edge_tts
import gradio as gr
from volcenginesdkarkruntime import Ark
from moviepy import *
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# ===================== 【核心配置】 =====================
# 请确保你的环境变量 ARK_API_KEY 已配置
client = Ark(
    base_url="https://ark.cn-beijing.volces.com/api/v3",
    api_key=os.environ.get("ARK_API_KEY"),
)

TEXT_MODEL = "doubao-seed-2-0-mini-260215"
VIDEO_MODEL = "doubao-seedance-1-5-pro-251215"


# --------------------
# 【核心逻辑函数封装】
# --------------------

def generate_video_script(prompt):
    system_prompt = """
    你是一个电影导演。请生成一个 15 秒的脚本，分为 3 个场景，每幕 5 秒。
    要求：极致写实电影质感，4K超清，不带动漫感。每一幕需要主角台词(dialogue)，无旁白，无字幕。
    输出格式必须是严格的 JSON：
    {
      "title": "视频标题",
      "scenes": [
        {"scene": 1, "content": "画面描述...", "duration": 5, "dialogue": "台词内容"}
      ]
    }
    """
    try:
        response = client.chat.completions.create(
            model=TEXT_MODEL,
            messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": prompt}],
            temperature=0.7
        )
        content = re.sub(r"```json\n|\n```|```", "", response.choices[0].message.content).strip()
        return json.loads(content)
    except Exception as e:
        return f"脚本生成失败: {e}"


async def generate_voice(text, path):
    communicate = edge_tts.Communicate(text, "zh-CN-YunxiNeural")
    await communicate.save(path)


# --------------------
# 【视频比例配置】
# 用户未在描述中指定比例时，默认输出 16:9 横屏
# --------------------
RATIO_PRESETS = {
    "16:9": (1920, 1080),
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "4:3": (1440, 1080),
    "3:4": (1080, 1440),
    "21:9": (2560, 1080),
}


def detect_ratio(prompt):
    """从用户描述里识别画面比例；没有任何比例关键词时默认 16:9。"""
    text = (prompt or "").lower().replace("：", ":")
    if any(k in text for k in ["9:16", "竖屏", "竖版", "vertical", "portrait"]):
        return "9:16"
    if any(k in text for k in ["1:1", "方形", "square"]):
        return "1:1"
    if "4:3" in text:
        return "4:3"
    if "3:4" in text:
        return "3:4"
    if any(k in text for k in ["21:9", "宽银幕", "cinemascope"]):
        return "21:9"
    # 用户没特殊指定 → 默认横屏 16:9
    return "16:9"


def generate_video_task(scene_content, scene_num, ratio="16:9", max_retries=2):
    """生成单幕视频。成功返回文件名；彻底失败返回 None，但失败原因会打印到控制台。"""
    video_filename = f"ui_scene_{scene_num}.mp4"
    # 把比例显式传给视频模型，让它原生按该比例生成（不显式指定是出现 9:16 的根因之一）
    full_prompt = f"{scene_content} --duration 5 --ratio {ratio} --watermark false"

    for attempt in range(1, max_retries + 1):
        try:
            create_result = client.content_generation.tasks.create(
                model=VIDEO_MODEL,
                content=[{"type": "text", "text": full_prompt}]
            )
            task_id = create_result.id

            # 轮询，最多等约 5 分钟，超时即放弃，避免任务卡住导致死循环
            deadline = time.time() + 300
            while time.time() < deadline:
                get_result = client.content_generation.tasks.get(task_id=task_id)
                status = get_result.status
                if status == "succeeded":
                    result_str = str(get_result)
                    match = re.search(r"url=['\"](https?://[^'\"]+)['\"]", result_str)
                    if not match:
                        match = re.search(r"['\"]url['\"]\s*:\s*['\"](https?://[^'\"]+)['\"]", result_str)
                    if match:
                        video_url = match.group(1)
                        with open(video_filename, 'wb') as f:
                            f.write(requests.get(video_url).content)
                        print(f"[第{scene_num}幕] ✅ 生成成功（第 {attempt} 次尝试，比例 {ratio}）")
                        return video_filename
                    # 成功却没解析到 URL：跳出去重试，不再死循环
                    print(f"[第{scene_num}幕] ⚠️ 任务成功但未解析到视频 URL，返回片段：{result_str[:300]}")
                    break
                elif status == "failed":
                    err = getattr(get_result, "error", None) or getattr(get_result, "message", "")
                    print(f"[第{scene_num}幕] ❌ 任务失败（第 {attempt}/{max_retries} 次），原因：{err}")
                    break
                # 其它状态（排队/运行中）继续等
                time.sleep(5)
            else:
                print(f"[第{scene_num}幕] ⏰ 轮询超时（第 {attempt}/{max_retries} 次）")
        except Exception as e:
            print(f"[第{scene_num}幕] 💥 异常（第 {attempt}/{max_retries} 次）：{e}")

        if attempt < max_retries:
            time.sleep(5)  # 重试前稍等

    print(f"[第{scene_num}幕] 🚫 多次尝试后仍失败，放弃该幕")
    return None


# --------------------
# 【UI 调用的主函数】
# --------------------

def start_generation(user_prompt, progress=gr.Progress(), ratio=None):
    progress(0, desc="🚀 正在构思电影剧本...")
    script = generate_video_script(user_prompt)
    if isinstance(script, str): return None, script

    # 比例优先用前端显式选择的；没传或非法时再从描述里识别，仍没有就默认 16:9
    if ratio not in RATIO_PRESETS:
        ratio = detect_ratio(user_prompt)
    target_w, target_h = RATIO_PRESETS[ratio]
    print(f"🎯 本次输出比例：{ratio}（{target_w}x{target_h}）")

    scenes = script["scenes"]
    total = len(scenes)
    video_paths = []
    audio_paths = []

    # 生成视频和音频
    for i, scene in enumerate(scenes):
        progress((i + 1) / (total + 2), desc=f"🎬 正在生成第 {i + 1}/{total} 幕视频及配音...")
        # 音频
        audio_path = f"ui_voice_{i + 1}.mp3"
        asyncio.run(generate_voice(scene["dialogue"], audio_path))
        audio_paths.append(audio_path)
        # 视频
        v_path = generate_video_task(scene["content"], i + 1, ratio=ratio)
        video_paths.append(v_path)

    progress(0.85, desc="🎞️ 正在进行后期音画合成...")
    output_file = "final_output_ui.mp4"
    clips = []
    temp_files = video_paths + audio_paths
    failed_scenes = [i + 1 for i, p in enumerate(video_paths) if not p]

    try:
        for i, v_path in enumerate(video_paths):
            if not v_path:
                continue
            clip = VideoFileClip(v_path)
            seg = min(5, clip.duration)  # 素材若短于 5s 则按实际时长，避免越界报错
            # 用 new_size 强制精确尺寸：moviepy 2.x 同时传 width/height 只会等比缩放，锁不死比例
            if hasattr(clip, 'subclipped'):
                clip = clip.subclipped(0, seg).resized(new_size=(target_w, target_h))
            else:
                clip = clip.subclip(0, seg).resize(newsize=(target_w, target_h))

            # 混音逻辑
            audio_list = []
            if clip.audio:
                # 兼容 MoviePy 2.0 调音量
                bg_aud = clip.audio
                if hasattr(bg_aud, 'multiply_volume'):
                    bg_aud = bg_aud.multiply_volume(0.4)
                elif hasattr(bg_aud, 'volumex'):
                    bg_aud = bg_aud.volumex(0.4)
                audio_list.append(bg_aud)

            voice_aud = AudioFileClip(audio_paths[i])
            audio_list.append(voice_aud)

            final_aud = CompositeAudioClip(audio_list)
            clip = clip.with_audio(final_aud) if hasattr(clip, 'with_audio') else clip.set_audio(final_aud)
            clips.append(clip)

        # 全部失败时明确报错，而不是默默产出空片
        if not clips:
            return None, "❌ 所有分镜视频均生成失败（多为内容审核或网络问题），请查看控制台日志"

        final_video = concatenate_videoclips(clips, method="compose")
        final_video.write_videofile(output_file, fps=24, codec="libx264")

        # 清理
        final_video.close()
        for c in clips: c.close()
        for f in temp_files:
            if f and os.path.exists(f): os.remove(f)

        msg = f"✅ 成功生成电影：《{script['title']}》（{ratio}，约 {len(clips) * 5}s）"
        if failed_scenes:
            msg += f"｜⚠️ 第 {failed_scenes} 幕生成失败已跳过"
        return output_file, msg
    except Exception as e:
        return None, f"❌ 合成失败: {e}"


# --------------------
# 【Web 服务：前后端连接】
# 原 Gradio 界面已删除，前端改用同目录下的 index.html，
# 通过 FastAPI 暴露 /generate 接口调用上面的 start_generation。
# --------------------

app = FastAPI(title="AI 影视创作平台")

# 允许前端跨域访问
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# 把当前文件夹挂成静态目录，供 index.html 引用本地视频（模板库预览）
app.mount("/media", StaticFiles(directory="."), name="media")


class GenerateRequest(BaseModel):
    prompt: str
    ratio: str | None = None  # 前端选择的画面比例，如 "16:9"/"9:16"/"1:1"；不传则后端默认 16:9


# 给 start_generation 用的空进度回调，替代原来的 gr.Progress()
def _noop_progress(*args, **kwargs):
    return None


# 前端首页
@app.get("/")
def index():
    # 加 no-cache，避免浏览器用旧缓存导致页面不刷新
    return FileResponse("index.html", headers={"Cache-Control": "no-cache, no-store, must-revalidate"})


# 核心生成接口：前端 index.html 调用
@app.post("/generate")
def generate(req: GenerateRequest):
    prompt = (req.prompt or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt 不能为空")

    output_file, message = start_generation(prompt, progress=_noop_progress, ratio=req.ratio)

    # start_generation 失败时 output_file 为 None，message 为错误描述
    if not output_file or not os.path.exists(output_file):
        raise HTTPException(status_code=500, detail=message or "视频生成失败")

    return FileResponse(output_file, media_type="video/mp4", filename="ai_movie.mp4")


if __name__ == "__main__":
    import uvicorn

    # 启动后用浏览器访问 http://localhost:8000/
    uvicorn.run(app, host="0.0.0.0", port=8000)