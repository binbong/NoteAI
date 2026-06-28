#!/usr/bin/env python3
"""NoteAI 启动入口"""

import os

import uvicorn

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8765))
    print(f"NoteAI 运行在 http://127.0.0.1:{port}")
    uvicorn.run("app.main:app", host="127.0.0.1", port=port, reload=True)
