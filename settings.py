"""사용자 설정 저장/복원 (%APPDATA%\\KiwiTrim\\settings.json)."""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from core.cleaner import CleanOptions
from core.glove_codes import *  # noqa: F403  (없으면 무시)
