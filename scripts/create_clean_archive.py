#!/usr/bin/env python3
"""
Secure Project Archive Generator.
Packages the project into a clean ZIP archive while strictly excluding:
- .env and secret files
- node_modules directories
- .git metadata
- __pycache__ and build artifacts
"""

import os
import zipfile
from pathlib import Path

EXCLUDED_PATTERNS = {
    ".env", ".git", "node_modules", "__pycache__", ".sf",
    ".vscode", ".idea", ".pytest_cache", "dist", "build"
}

def is_excluded(path: Path, root: Path) -> bool:
    rel_parts = path.relative_to(root).parts
    for part in rel_parts:
        if part in EXCLUDED_PATTERNS or part.endswith(".pyc") or part.endswith(".log") or part.endswith(".env"):
            return True
        if part.startswith(".env"):
            return True
    return False

def create_archive(output_filename: str = "project_clean_archive.zip"):
    root = Path(__file__).resolve().parent.parent
    output_path = root / output_filename

    print(f"📦 Generating clean project archive at: {output_path}")
    count = 0
    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for file_path in root.rglob("*"):
            if file_path.is_file() and not is_excluded(file_path, root) and file_path != output_path:
                rel_path = file_path.relative_to(root)
                zip_file.write(file_path, rel_path)
                count += 1

    size_mb = output_path.stat().st_size / (1024 * 1024)
    print(f"✅ Created archive containing {count} files ({size_mb:.2f} MB).")
    print(f"🔒 Excluded all .env files, node_modules, .git metadata, and build caches.")

if __name__ == "__main__":
    create_archive()

