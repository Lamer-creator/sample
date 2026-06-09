FROM python:3.11-slim

# 换成国内 apt 源（清华镜像），兼容 Debian 新格式(.sources)与旧格式(.list)
RUN set -eux; \
    if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
        sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list.d/debian.sources; \
    fi; \
    if [ -f /etc/apt/sources.list ]; then \
        sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list; \
    fi

# moviepy 做音画合成需要 ffmpeg
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 先装依赖，利用 Docker 层缓存
COPY requirements.txt .
RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt

# 拷贝全部文件（aigc.py、index.html、6 个模板视频等）
COPY . .

EXPOSE 8000

# 启动 FastAPI（aigc.py 里的 app）
CMD ["uvicorn", "aigc:app", "--host", "0.0.0.0", "--port", "8000"]
