from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

# python-api/services/mail_extraction/config.py → python-api root
ROOT = Path(__file__).resolve().parents[2]
PIPELINE_ROOT = Path(__file__).resolve().parent / "pipeline"
REPO_ROOT = ROOT.parent
if (REPO_ROOT / ".env").exists():
    load_dotenv(REPO_ROOT / ".env", override=False)
load_dotenv(ROOT / ".env", override=False)


def _env(name: str, default: str = "") -> str:
    return str(os.environ.get(name, default) or "").strip()


class Settings:
    port: int = int(_env("PORT", "8000") or "8000")
    api_key: str = _env("PYTHON_API_KEY")
    mail_extraction_dir: str = _env("MAIL_EXTRACTION_DIR")
    mail_extraction_python: str = _env("MAIL_EXTRACTION_PYTHON")
    metaforge_api_url: str = _env("METAFORGE_API_URL", "http://127.0.0.1:3001")
    metaforge_requirements_endpoint: str = _env(
        "METAFORGE_REQUIREMENTS_ENDPOINT",
        "api/v1/requirements/ingest-email",
    )
    metaforge_api_key: str = _env("METAFORGE_API_KEY")
    timeout_minutes: int = max(1, int(_env("MAIL_EXTRACTION_TIMEOUT_MINUTES", "20") or "20"))


settings = Settings()


def resolve_mail_runtime() -> tuple[Path, Path, Path] | None:
    """
    Locate scripts/sync_to_backend.py and a Python interpreter inside python-api.
    """
    candidates = [
        settings.mail_extraction_dir or None,
        str(PIPELINE_ROOT / "devloper" / "devloper"),
        str(PIPELINE_ROOT / "Auto_email_extraction"),
    ]
    for raw in candidates:
        if not raw:
            continue
        dir_path = Path(raw)
        script = dir_path / "scripts" / "sync_to_backend.py"
        if not script.is_file():
            continue
        python_candidates = [
            settings.mail_extraction_python or None,
            str(dir_path / ".venv" / "Scripts" / "python.exe"),
            str(dir_path / ".venv" / "bin" / "python"),
            sys.executable,
        ]
        for py in python_candidates:
            if py and Path(py).is_file():
                return dir_path, Path(py), script
    return None
