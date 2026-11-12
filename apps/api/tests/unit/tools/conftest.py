import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(REPO_ROOT / "tools"))
# The smoke entry modules import provider_config / openai_tts / tokenhub_image
# as bare top-level names, matching a direct script invocation.
sys.path.insert(0, str(REPO_ROOT / "tools" / "video_smoke"))
