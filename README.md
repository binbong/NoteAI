# NoteAI

本地笔记工具：手动粘贴入库，SQLite 存储，阿里云百炼 AI 自动摘要与分类。

## 前置条件

1. Python 3.10+
2. 阿里云百炼 API Key，并设置环境变量：

```bash
export DASHSCOPE_API_KEY="sk-你的密钥"
```

可选配置：

```bash
export DASHSCOPE_MODEL=qwen-turbo    # 默认，速度较快
export DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
```

## 安装

```bash
cd NoteAI
pip install -r requirements.txt
```

## 启动

```bash
python run.py
```

浏览器打开 http://127.0.0.1:8765

端口被占用时：

```bash
PORT=9000 python run.py
```

## 数据位置

数据库文件：`~/.noteai/notes.db`

## 功能

- 粘贴/输入内容保存笔记
- 按日期分组展示
- 全文搜索（正文 + 摘要 + 标签，关键词高亮，相关度排序）
- 按标签筛选
- 保存后调用百炼 AI：生成摘要 + 分类建议（一次调用）
- 摘要自动展示，点击可编辑；分类需用户确认
- 标签增删改、手动重新分析
