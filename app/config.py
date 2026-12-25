from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
import shutil
import subprocess

from dotenv import load_dotenv


def resolve_binary(name: str, project_root: Path) -> str | None:
    """Resolve binary from project bin/{name}.exe first, then system PATH."""
    local_bin = project_root / "bin" / f"{name}.exe"
    if local_bin.is_file():
        return str(local_bin)
    return shutil.which(name)


@lru_cache(maxsize=4)
def probe_nvenc(ffmpeg_path: str | None) -> bool:
    """Return True if the resolved ffmpeg binary lists h264_nvenc."""
    if not ffmpeg_path:
        return False
    try:
        proc = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return proc.returncode == 0 and "h264_nvenc" in proc.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def probe_cuda() -> bool:
    """Return True if ctranslate2 detects at least one CUDA device."""
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


@dataclass
class Settings:
    """Application paths, external binary locations, and runtime configuration."""

    project_root: Path
    data_dir: Path
    outputs_dir: Path
    ffmpeg_path: str | None = None
    ffprobe_path: str | None = None
    gemini_api_key: str = ""
    whisper_model: str = "medium"
    port: int = 8000
    youtube_client_id: str = ""
    youtube_client_secret: str = ""
    tiktok_client_key: str = ""
    tiktok_client_secret: str = ""
    meta_app_id: str = ""
    meta_app_secret: str = ""
    oauth_base_url: str = "http://127.0.0.1:8000"
    ytdlp_cookies_file: str = ""
    ytdlp_cookies_from_browser: str = ""

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def secrets_dir(self) -> Path:
        return self.data_dir / "secrets"

    @property
    def ffmpeg_ready(self) -> bool:
        return bool(self.ffmpeg_path)

    @property
    def nvenc_available(self) -> bool:
        return probe_nvenc(self.ffmpeg_path)

    @property
    def cuda_available(self) -> bool:
        return probe_cuda()

    @property
    def gemini_configured(self) -> bool:
        return bool(self.gemini_api_key.strip())

    def ensure_dirs(self) -> None:
        """Create required runtime storage directories."""
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.outputs_dir.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load environment configuration and resolve runtime paths and binaries."""
    project_root = Path(__file__).resolve().parents[1]
    load_dotenv(project_root / ".env", override=False)

    port_raw = os.getenv("PORT", "8000")
    try:
        port = int(port_raw)
    except ValueError:
        port = 8000

    return Settings(
        project_root=project_root,
        data_dir=project_root / "data",
        outputs_dir=project_root / "outputs",
        ffmpeg_path=resolve_binary("ffmpeg", project_root),
        ffprobe_path=resolve_binary("ffprobe", project_root),
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        whisper_model=os.getenv("WHISPER_MODEL", "medium") or "medium",
        port=port,
        youtube_client_id=os.getenv("YOUTUBE_CLIENT_ID", ""),
        youtube_client_secret=os.getenv("YOUTUBE_CLIENT_SECRET", ""),
        tiktok_client_key=os.getenv("TIKTOK_CLIENT_KEY", ""),
        tiktok_client_secret=os.getenv("TIKTOK_CLIENT_SECRET", ""),
        meta_app_id=os.getenv("META_APP_ID", ""),
        meta_app_secret=os.getenv("META_APP_SECRET", ""),
        oauth_base_url=os.getenv("OAUTH_BASE_URL", "http://127.0.0.1:8000")
        or "http://127.0.0.1:8000",
        ytdlp_cookies_file=os.getenv("YTDLP_COOKIES_FILE", "").strip(),
        ytdlp_cookies_from_browser=os.getenv("YTDLP_COOKIES_FROM_BROWSER", "").strip(),
    )
