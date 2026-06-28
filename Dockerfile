# 国内网络拉 docker.io 易超时，默认走 DaoCloud 镜像
ARG BASE_IMAGE=docker.m.daocloud.io/library/python:3.12-slim
FROM ${BASE_IMAGE}

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    -i https://pypi.tuna.tsinghua.edu.cn/simple

COPY app/ app/
COPY static/ static/

ENV PORT=8765
ENV NOTEAI_DATA_DIR=/data
ENV PYTHONUNBUFFERED=1

EXPOSE 8765

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8765"]
