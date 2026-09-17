"""
Development server launcher with reload-exclusion for runtime state data files.
Run: python run_server.py
"""
import os
import sys

# Ensure backend root directory is in sys.path and set as working directory
backend_dir = os.path.dirname(os.path.abspath(__file__))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)
os.chdir(backend_dir)

import uvicorn
from app.config import settings

if __name__ == "__main__":
    print("Starting AI Managed Services Console Backend with optimized reload filters...")
    uvicorn.run(
        "app.main:app",
        host=settings.backend_host,
        port=settings.backend_port,
        reload=True,
        reload_dirs=["app"],
        reload_excludes=["*.json", "*.tmp*", "data/*", "app/services/*.json", "backend/data/*"]
    )
