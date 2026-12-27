import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# API keys are read through settings.py: saved in the app first, then these env vars.
# Data lives in ~/.ytiq so it stays put wherever the app is started from.
DB_PATH = Path(os.environ.get("YTIQ_DB_PATH", str(Path.home() / ".ytiq" / "ytiq.db")))
# Local copies of channel avatars. YouTube's image host rate-limits hotlinking.
AVATAR_DIR = Path(os.environ.get("YTIQ_AVATAR_DIR", str(DB_PATH.parent / "avatars")))
# On startup, skip channels refreshed within this many hours.
STARTUP_SKIP_HOURS = float(os.environ.get("YTIQ_STARTUP_SKIP_HOURS", "1"))

# YouTube gives each project 10,000 units a day. Stop short of that.
DAILY_QUOTA_LIMIT = int(os.environ.get("YTIQ_DAILY_QUOTA", "9000"))

# Disabled until acceptance of an applicable YouTube analytics amendment and its
# exact scope are independently verified. No runtime UI/env switch bypasses this.
ANALYTICS_APPROVED = False
METADATA_RETENTION_DAYS = 30

# Existing personal databases must not be scrubbed simply because a new binary
# starts. Enable only after the reviewed retention rollout is explicitly approved.
RETENTION_ENABLED = os.environ.get("YTIQ_RETENTION_ROLLOUT_APPROVED") == "1"
