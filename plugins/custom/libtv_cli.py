from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import shutil
import sys
import time
import uuid
import zipfile
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from tempfile import mkdtemp
from typing import Any

from kernel.models import CapabilityRequest, CapabilityResult, CapabilityType
from transports.base import BaseProvider, NonRetryableTransportError, RetryableTransportError

MIN_VIDEO_COUNT = 1
MAX_VIDEO_COUNT = 20
DEFAULT_VIDEO_MODEL_ID = "seedance_2_6_flash"
DEFAULT_VIDEO_RATIO = "9:16"
DEFAULT_VIDEO_RESOLUTION = "480p"
DEFAULT_ENABLE_SOUND = True
LIBTV_CLOUD_RECOVERY_TIMEOUT_SEC = 3600.0
LIBTV_VIDEO_DOWNLOAD_TIMEOUT_SEC = 240.0
LIBTV_LIVE_CHECK_DELAY_SEC = 60.0
LIBTV_LIVE_CHECK_INTERVAL_SEC = 20.0
LIBTV_STALE_PROGRESS_SEC = 300.0

DEFAULT_IMAGE_MODEL_ID = "general_pro"
DEFAULT_IMAGE_RATIO = "auto"
DEFAULT_IMAGE_QUALITY = "2K"

LIBTV_IMAGE_MODELS: dict[str, dict[str, Any]] = {
    "general_3": {
        "id": "general_3",
        "key": "nebula-3",
        "name": "General Image 3",
        "label": "General Image 3（Nano Banana 3 · 多轮编辑一致、精准还原布局/字体）",
        "quality_param": "resolution",
        "qualities": ["1K", "2K", "4K", "8K"],
        "default_quality": "2K",
        "ratios": ["16:9", "9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "4:5", "5:4", "21:9", "auto"],
        "counts": [1, 2, 4],
        "extra_settings": {},
    },
    "general_pro": {
        "id": "general_pro",
        "key": "nebula-ultra",
        "name": "General image Pro",
        "label": "General image Pro（人脸锁定最强 · 局部换装推荐）",
        "quality_param": "quality",
        "qualities": ["1K", "2K", "4K"],
        "default_quality": "2K",
        "ratios": ["16:9", "9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "auto"],
        "counts": [1, 2, 4],
        "extra_settings": {},
    },
    "seedream_5_0_pro": {
        "id": "seedream_5_0_pro",
        "key": "doubao-seedream-5-0-pro",
        "name": "Seedream 5.0 Pro",
        "label": "Seedream 5.0 Pro（精准局部编辑 · 高保真脸型）",
        "quality_param": "quality",
        "qualities": ["1K", "2K"],
        "default_quality": "2K",
        "ratios": ["16:9", "9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "21:9"],
        "counts": [1, 2, 4],
        "extra_settings": {},
    },
    "seedream_5_5": {
        "id": "seedream_5_5",
        "key": "doubao-seedream-5-5",
        "name": "Seedream 5.5",
        "label": "Seedream 5.5（质感换装 · 需防轻微美颜漂移）",
        "quality_param": "quality",
        "qualities": ["1.5K", "2K", "3K"],
        "default_quality": "2K",
        "ratios": ["16:9", "9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "21:9"],
        "counts": [1, 2, 4],
        "extra_settings": {"background": "auto"},
    },
    "general_v2_1": {
        "id": "general_v2_1",
        "key": "nebula-2.1",
        "name": "General image V2.1",
        "label": "General image V2.1（多图参考一致）",
        "quality_param": "quality",
        "qualities": ["1K", "2K", "4K"],
        "default_quality": "2K",
        "ratios": ["16:9", "9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "auto"],
        "counts": [1, 2, 4],
        "extra_settings": {},
    },
    "seedream_4_6": {
        "id": "seedream_4_6",
        "key": "jimeng-4.6",
        "name": "Seedream 4.6",
        "label": "Seedream 4.6（人像一致性优化）",
        "quality_param": "quality",
        "qualities": ["2K", "4K"],
        "default_quality": "2K",
        "ratios": ["9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "16:9"],
        "counts": [1, 2, 4],
        "extra_settings": {"sequential": "0"},
    },
    "genesis_f3": {
        "id": "genesis_f3",
        "key": "flux-3-image",
        "name": "Genesis F.3",
        "label": "Genesis F.3（角色稳定一致）",
        "quality_param": "quality",
        "qualities": ["1k", "2k", "4k"],
        "default_quality": "2k",
        "ratios": ["9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "16:9"],
        "counts": [1, 2, 4],
        "extra_settings": {},
    },
    "kling_image_4_0": {
        "id": "kling_image_4_0",
        "key": "kling-image-4.0",
        "name": "Kling Image 4.0",
        "label": "Kling Image 4.0（写实细腻质感）",
        "quality_param": "resolution",
        "qualities": ["2k", "4k"],
        "default_quality": "2k",
        "ratios": ["9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "16:9", "auto"],
        "counts": [1, 2, 4],
        "extra_settings": {"result_type": "single"},
    },
    "minimax_h3_image": {
        "id": "minimax_h3_image",
        "key": "minimax-h3-image",
        "name": "MiniMax H3 Image",
        "label": "MiniMax H3 Image（多图参考编辑）",
        "quality_param": "quality",
        "qualities": ["1K", "2K", "4K"],
        "default_quality": "2K",
        "ratios": ["9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "16:9", "21:9"],
        "counts": [1, 2, 4],
        "extra_settings": {},
    },
    "lib_image_2_6_pro": {
        "id": "lib_image_2_6_pro",
        "key": "lib-image-2.6-s",
        "name": "Lib Image 2.6 Pro",
        "label": "Lib Image 2.6 Pro（精细细节还原）",
        "quality_param": "resolution",
        "qualities": ["1K", "2K", "4K"],
        "default_quality": "2K",
        "ratios": ["9:16", "3:4", "2:3", "1:1", "4:3", "3:2", "16:9", "auto"],
        "counts": [1, 2, 4],
        "extra_settings": {"quality": "high"},
    },
}

VIDEO_PLATFORMS: list[dict[str, str]] = [
    {"id": "libtv", "name": "LibTV", "provider": "libtv.cli"},
    {"id": "dreamina", "name": "即梦 (Dreamina)", "provider": "dreamina.video"},
    {"id": "flova", "name": "Flova", "provider": "flova.cli"},
]

LIBTV_MODELS: dict[str, dict[str, Any]] = {
    # ---------------- LibTV 平台（主力 → 替补） ----------------
    "seedance_2_6_flash": {
        "id": "seedance_2_6_flash",
        "platform": "libtv",
        "platform_label": "LibTV",
        "provider": "libtv.cli",
        "tier": "primary",
        "key": "star-video2.6-flash",
        "name": "Seedance 2.6 Flash",
        "label": "【主力】Seedance 2.6 Flash",
        "resolutions": ["480p", "720p", "1080p"],
        "default_resolution": DEFAULT_VIDEO_RESOLUTION,
        "min_duration": 4,
        "max_duration": 30,
        "max_ref_audio_sec": 30.0,
        "ratios": ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1, 2, 4],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": True,
        "prompt_limit": 15000,
        # LibTV canvas 2026-12-24, no video input: 234 credits / 26s at 480p and 90 / 5s at 720p.
        "credits_per_sec": {"480p": 9.0, "720p": 18.0},
    },
    "seedance_2_5_flash": {
        "id": "seedance_2_5_flash",
        "platform": "libtv",
        "platform_label": "LibTV",
        "provider": "libtv.cli",
        "tier": "primary",
        "key": "star-video2.5-flash",
        "name": "Seedance 2.5 Flash",
        "label": "【主力】Seedance 2.5 Flash（高性价比）",
        "resolutions": ["480p", "720p"],
        "default_resolution": "480p",
        "min_duration": 4,
        "max_duration": 30,
        "max_ref_audio_sec": 29.0,
        "ratios": ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1, 2, 4],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": True,
        "prompt_limit": 15000,
        "credits_per_sec": {"480p": 12.0, "720p": 24.0},
    },
    "magi_2": {
        "id": "magi_2",
        "platform": "libtv",
        "platform_label": "LibTV",
        "provider": "libtv.cli",
        "tier": "primary",
        "key": "magi-2",
        "name": "MAGI-2",
        "label": "【主力】MAGI-2（1080P · 4–30s）",
        "resolutions": ["1080p"],
        "default_resolution": "1080p",
        "min_duration": 4,
        "max_duration": 30,
        "max_ref_audio_sec": 30.0,
        "ratios": ["16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1, 2, 4],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": False,
        "supports_portrait_check": False,
        "prompt_limit": 15000,
        "credits_per_sec": {"1080p": 35.0},
    },
    "happywan": {
        "id": "happywan",
        "platform": "libtv",
        "platform_label": "LibTV",
        "provider": "libtv.cli",
        "tier": "primary",
        "key": "happywan",
        "name": "HappyWan",
        "label": "【主力】HappyWan（480P/720P/1080P · 2–45s）",
        "resolutions": ["480P", "720P", "1080P"],
        "default_resolution": "480P",
        "min_duration": 2,
        "max_duration": 45,
        "max_ref_audio_sec": 44.0,
        "ratios": ["adaptive", "21:9", "16:9", "9:16", "4:3", "1:1", "3:4"],
        "counts": [1, 2, 4],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": False,
        "prompt_limit": 25000,
        "credits_per_sec": {"480p": 10.0, "720p": 20.0, "1080p": 35.0},
    },
    "happywan_prime": {
        "id": "happywan_prime",
        "platform": "libtv",
        "platform_label": "LibTV",
        "provider": "libtv.cli",
        "tier": "primary",
        "key": "happywan-prime",
        "name": "HappyWan-Prime",
        "label": "【主力】HappyWan-Prime（更快 · 2–45s）",
        "resolutions": ["480P", "720P", "1080P"],
        "default_resolution": "480P",
        "min_duration": 2,
        "max_duration": 45,
        "max_ref_audio_sec": 44.0,
        "ratios": ["adaptive", "21:9", "16:9", "9:16", "4:3", "1:1", "3:4"],
        "counts": [1, 2, 4],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": False,
        "prompt_limit": 25000,
        "credits_per_sec": {"480p": 8.0, "720p": 16.0, "1080p": 28.0},
    },
    "seedance_2_5": {
        "id": "seedance_2_5",
        "platform": "libtv",
        "platform_label": "LibTV",
        "provider": "libtv.cli",
        "tier": "backup",
        "key": "star-video2.5",
        "name": "Seedance 2.5",
        "label": "【替补】Seedance 2.5（全能参考）",
        "resolutions": ["480p", "720p", "1080p", "4k"],
        "default_resolution": "480p",
        "min_duration": 4,
        "max_duration": 30,
        "max_ref_audio_sec": 29.0,
        "ratios": ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1, 2, 4],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": True,
        "prompt_limit": 15000,
        "credits_per_sec": {"480p": 20.0, "720p": 40.0, "1080p": 70.0, "4k": 120.0},
    },
    "seedance_2_5_draft": {
        "id": "seedance_2_5_draft",
        "platform": "libtv",
        "platform_label": "LibTV",
        "provider": "libtv.cli",
        "tier": "backup",
        "key": "star-video2.5-draft",
        "name": "Seedance 2.5（样片模式）",
        "label": "【替补】Seedance 2.5 样片（480P）",
        "resolutions": ["480p"],
        "default_resolution": "480p",
        "min_duration": 4,
        "max_duration": 30,
        "max_ref_audio_sec": 29.0,
        "ratios": ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1, 2, 4],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": True,
        "prompt_limit": 15000,
        "credits_per_sec": {"480p": 6.0},
    },
    "wan_3_0": {
        "id": "wan_3_0",
        "platform": "libtv",
        "platform_label": "LibTV",
        "provider": "libtv.cli",
        "tier": "backup",
        "key": "wanx3.0",
        "name": "Wan 3.0",
        "label": "【替补】Wan 3.0（480P/720P/1080P · 2–30s）",
        "resolutions": ["480P", "720P", "1080P"],
        "default_resolution": "480P",
        "min_duration": 2,
        "max_duration": 30,
        "max_ref_audio_sec": 14.0,
        "ratios": ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4"],
        "counts": [1, 2, 4],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": False,
        "prompt_limit": 20000,
        "credits_per_sec": {"480p": 5.0, "720p": 20.0, "1080p": 35.0},
    },
    # ---------------- 即梦 (Dreamina) 平台 ----------------
    "dreamina_happywan": {
        "id": "dreamina_happywan",
        "platform": "dreamina",
        "platform_label": "即梦 (Dreamina)",
        "provider": "dreamina.video",
        "key": "dreamina_happywan",
        "name": "HappyWan",
        "label": "HappyWan（480P/720P/1080P · 4–45s）",
        "resolutions": ["480P", "720P", "1080P"],
        "default_resolution": "480P",
        "min_duration": 4,
        "max_duration": 45,
        "max_ref_audio_sec": 44.0,
        "ratios": ["21:9", "16:9", "9:16", "4:3", "1:1", "3:4"],
        "counts": [1, 2, 4],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": False,
        "supports_portrait_check": False,
        "prompt_limit": 20000,
    },
    "dreamina_seedance_2_5": {
        "id": "dreamina_seedance_2_5",
        "platform": "dreamina",
        "platform_label": "即梦 (Dreamina)",
        "provider": "dreamina.video",
        "key": "seedance_2.5",
        "name": "Seedance 2.5",
        "label": "Seedance 2.5（全能参考 · 4–30s）",
        "resolutions": ["480p", "720p", "1080p", "4k"],
        "default_resolution": "480p",
        "min_duration": 4,
        "max_duration": 30,
        "max_ref_audio_sec": 29.0,
        "ratios": ["21:9", "16:9", "9:16", "4:3", "1:1", "3:4"],
        "counts": [1, 2, 4],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": False,
        "supports_portrait_check": False,
        "prompt_limit": 20000,
    },
    "dreamina_seedance_2_5_flash": {
        "id": "dreamina_seedance_2_5_flash",
        "platform": "dreamina",
        "platform_label": "即梦 (Dreamina)",
        "provider": "dreamina.video",
        "key": "seedance_2.5_flash",
        "name": "Seedance 2.5 Flash",
        "label": "Seedance 2.5 Flash（高性价比 · 4–30s）",
        "resolutions": ["480p", "720p"],
        "default_resolution": "480p",
        "min_duration": 4,
        "max_duration": 30,
        "max_ref_audio_sec": 29.0,
        "ratios": ["21:9", "16:9", "9:16", "4:3", "1:1", "3:4"],
        "counts": [1, 2, 4],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": False,
        "supports_portrait_check": False,
        "prompt_limit": 20000,
    },
    "dreamina_seedance_2_5_draft": {
        "id": "dreamina_seedance_2_5_draft",
        "platform": "dreamina",
        "platform_label": "即梦 (Dreamina)",
        "provider": "dreamina.video",
        "key": "seedance_2.5_draft",
        "name": "Seedance 2.5（样片模式）",
        "label": "Seedance 2.5 样片（480P）",
        "resolutions": ["480p"],
        "default_resolution": "480p",
        "min_duration": 4,
        "max_duration": 30,
        "max_ref_audio_sec": 29.0,
        "ratios": ["21:9", "16:9", "9:16", "4:3", "1:1", "3:4"],
        "counts": [1, 2, 4],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": False,
        "supports_portrait_check": False,
        "prompt_limit": 20000,
    },
    "dreamina_wan_3_0": {
        "id": "dreamina_wan_3_0",
        "platform": "dreamina",
        "platform_label": "即梦 (Dreamina)",
        "provider": "dreamina.video",
        "key": "wan_3.0",
        "name": "Wan 3.0",
        "label": "Wan 3.0（720P/1080P · 4–15s）",
        "resolutions": ["720P", "1080P"],
        "default_resolution": "720P",
        "min_duration": 4,
        "max_duration": 15,
        "max_ref_audio_sec": 14.0,
        "ratios": ["16:9", "9:16", "4:3", "1:1", "3:4"],
        "counts": [1, 2, 4],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": False,
        "supports_portrait_check": False,
        "prompt_limit": 20000,
    },
    "dreamina_wan_3_0_prime": {
        "id": "dreamina_wan_3_0_prime",
        "platform": "dreamina",
        "platform_label": "即梦 (Dreamina)",
        "provider": "dreamina.video",
        "key": "wan_3.0_prime",
        "name": "Wan 3.0 Prime",
        "label": "Wan 3.0 Prime（720P/1080P · 4–15s）",
        "resolutions": ["720P", "1080P"],
        "default_resolution": "720P",
        "min_duration": 4,
        "max_duration": 15,
        "max_ref_audio_sec": 14.0,
        "ratios": ["21:9", "16:9", "9:16", "4:3", "1:1", "3:4"],
        "counts": [1, 2, 4],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": False,
        "supports_portrait_check": False,
        "prompt_limit": 20000,
    },
    # ---------------- Flova 平台 ----------------
    "flova_happywan": {
        "id": "flova_happywan",
        "platform": "flova",
        "platform_label": "Flova",
        "provider": "flova.cli",
        "key": "happywan",
        "name": "HappyWan",
        "label": "HappyWan（480P/720P/1080P · 4–45s）",
        "resolutions": ["480P", "720P", "1080P"],
        "default_resolution": "480P",
        "min_duration": 4,
        "max_duration": 45,
        "max_ref_audio_sec": 44.0,
        "ratios": ["16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": False,
        "prompt_limit": 20000,
    },
    "flova_wan_3_0": {
        "id": "flova_wan_3_0",
        "platform": "flova",
        "platform_label": "Flova",
        "provider": "flova.cli",
        "key": "wan_3_0",
        "name": "Wan 3.0",
        "label": "Wan 3.0（480P/720P/1080P · 4–30s）",
        "resolutions": ["480P", "720P", "1080P"],
        "default_resolution": "480P",
        "min_duration": 4,
        "max_duration": 30,
        "max_ref_audio_sec": 14.0,
        "ratios": ["16:9", "9:16", "4:3", "1:1", "3:4"],
        "counts": [1],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": False,
        "prompt_limit": 20000,
    },
    "flova_seedance_2_5": {
        "id": "flova_seedance_2_5",
        "platform": "flova",
        "platform_label": "Flova",
        "provider": "flova.cli",
        "key": "seedance_2_5",
        "name": "Seedance 2.5",
        "label": "Seedance 2.5（480P/720P/1080P · 4–30s）",
        "resolutions": ["480P", "720P", "1080P"],
        "default_resolution": "480P",
        "min_duration": 4,
        "max_duration": 30,
        "max_ref_audio_sec": 29.0,
        "ratios": ["16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": False,
        "prompt_limit": 20000,
    },
    "flova_seedance_2_5_flash": {
        "id": "flova_seedance_2_5_flash",
        "platform": "flova",
        "platform_label": "Flova",
        "provider": "flova.cli",
        "key": "seedance_2_5_flash",
        "name": "Seedance 2.5 Flash",
        "label": "Seedance 2.5 Flash（480P/720P · 4–30s）",
        "resolutions": ["480P", "720P"],
        "default_resolution": "480P",
        "min_duration": 4,
        "max_duration": 30,
        "max_ref_audio_sec": 29.0,
        "ratios": ["16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1],
        "min_count": MIN_VIDEO_COUNT,
        "max_count": MAX_VIDEO_COUNT,
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": False,
        "prompt_limit": 20000,
    },
}


# Candidates only. Both a video-specific offer and a compatible live CLI model
# schema must be present before the workflow can attach a reference video.
LIBTV_VIDEO_REFERENCE_MODELS = frozenset(
    mid for mid, spec in LIBTV_MODELS.items() if spec.get("platform") == "libtv"
)


DEFAULT_CREDIT_UNIT_PRICE_CNY: dict[str, float] = {
    "libtv": 0.008,
    "dreamina": 0.01,
    "flova": 0.05,
}


def default_model_credit_rates() -> dict[str, dict[str, float]]:
    rates: dict[str, dict[str, float]] = {}
    for mid, spec in LIBTV_MODELS.items():
        raw = spec.get("credits_per_sec")
        if isinstance(raw, dict) and raw:
            rates[mid] = {str(k).lower(): float(v) for k, v in raw.items()}
        else:
            rates[mid] = {str(r).lower(): 12.0 for r in (spec.get("resolutions") or ["480p"])}
    return rates


def default_model_discounts() -> dict[str, float]:
    return {mid: 1.0 for mid in LIBTV_MODELS}


def estimate_video_credits(
    model_id: str,
    resolution: str,
    duration_sec: float,
    count: int = 1,
    *,
    model_credit_rates: dict[str, dict[str, float]] | None = None,
    model_discounts: dict[str, float] | None = None,
    credit_unit_price_cny: dict[str, float] | None = None,
    automatic_discount: float | None = None,
    discounted_rate: float | None = None,
) -> dict[str, Any]:
    spec = LIBTV_MODELS.get(model_id) or LIBTV_MODELS.get(DEFAULT_VIDEO_MODEL_ID) or {}
    platform = str(spec.get("platform") or "libtv")
    res_key = str(resolution or spec.get("default_resolution") or "480p").strip().lower()
    rates_map = (model_credit_rates or {}).get(model_id) or spec.get("credits_per_sec") or {}
    raw_rate = rates_map.get(res_key, rates_map.get(res_key.upper()))
    raw_disc = (model_discounts or {}).get(model_id, 1.0)
    try:
        discount = max(0.0, min(1.0, float(raw_disc)))
    except (TypeError, ValueError):
        discount = 1.0
    dur = max(1.0, float(duration_sec or 15.0))
    cnt = max(1, int(count or 1))
    if raw_rate is None and model_id == "seedance_2_6_flash" and not discounted_rate:
        return {
            "platform": platform, "credits": None, "credits_per_sec": None,
            "discount": automatic_discount or 1.0, "cost_cny": None,
            "unit_price_cny": (credit_unit_price_cny or {}).get(platform, DEFAULT_CREDIT_UNIT_PRICE_CNY[platform]),
        }
    per_sec = float(raw_rate if raw_rate is not None else next(iter(rates_map.values()), 12.0))
    if platform == "libtv" and automatic_discount is not None and 0 < automatic_discount <= 1:
        discount = automatic_discount
        effective_rate = Decimal(str(per_sec)) * Decimal(str(discount))
        if discounted_rate is not None and discounted_rate > 0:
            effective_rate = Decimal(str(discounted_rate))
        per_video = effective_rate * Decimal(str(dur))
        credits = float(per_video.quantize(Decimal(1), rounding=ROUND_HALF_UP)) * cnt
    else:
        credits = round(per_sec * dur * cnt * discount, 1)
    unit_price = float((credit_unit_price_cny or {}).get(platform, DEFAULT_CREDIT_UNIT_PRICE_CNY.get(platform, 0.01)))
    cost_cny = round(credits * unit_price, 2)
    return {
        "platform": platform,
        "credits": credits,
        "credits_per_sec": per_sec,
        "discount": discount,
        "unit_price_cny": unit_price,
        "cost_cny": cost_cny,
    }


def safe_error(text: str) -> str:
    cleaned = re.sub(r"https?://\S+", "[link]", str(text))
    cleaned = re.sub(r"(?:Bearer|token)[ =:]+\S+", "[redacted]", cleaned, flags=re.I)
    return cleaned.strip()[-500:]


def resolve_libtv_binary() -> str | None:
    env_bin = os.environ.get("LIBTV_BIN", "").strip()
    candidates = [
        env_bin,
        str(Path(sys.prefix) / "bin" / "libtv") if sys.prefix != sys.base_prefix else "",
        str(Path.home() / ".libtv" / "libtv"),
        shutil.which("libtv") or "",
        "/opt/homebrew/bin/libtv",
        "/usr/local/bin/libtv",
    ]
    for c in candidates:
        if not c:
            continue
        try:
            if Path(c).is_file() and os.access(c, os.X_OK):
                return c
        except OSError:
            continue
    return None


def _clean_env() -> dict[str, str]:
    allowed = {
        "HOME",
        "USERPROFILE",
        "PATH",
        "TMPDIR",
        "TEMP",
        "TMP",
        "LANG",
        "LC_ALL",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "LIBTV_CONFIG_DIR",
        "LIBTV_API_BASE_URL",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    extra = f"{Path.home() / '.libtv'}:{Path.home() / '.local' / 'bin'}:/opt/homebrew/bin:/usr/local/bin"
    env["PATH"] = f"{extra}:{env.get('PATH', '/usr/bin:/bin')}"
    return env


def normalize_resolution(model_id: str, resolution: str) -> str:
    spec = LIBTV_MODELS.get(model_id)
    if not spec:
        raise ValueError(f"不支持的 LibTV 模型：{model_id}")
    for r in spec["resolutions"]:
        if r.lower() == resolution.lower():
            return r
    return str(spec["default_resolution"])


def normalize_ratio(model_id: str, ratio: str) -> str:
    spec = LIBTV_MODELS.get(model_id)
    if not spec:
        raise ValueError(f"不支持的 LibTV 模型：{model_id}")
    cleaned = "adaptive" if ratio.strip().lower() in ("auto", "adaptive", "自适应") else ratio.strip()
    if cleaned in spec["ratios"]:
        return cleaned
    return "9:16" if "9:16" in spec["ratios"] else str(spec["ratios"][0])


def plan_libtv_count_chunks(total_count: int, allowed: list[int] | None = None) -> list[int]:
    """Decompose a linear 1..20 count into optimal LibTV single-node chunks (e.g. [4, 2, 1])."""
    remaining = max(MIN_VIDEO_COUNT, min(MAX_VIDEO_COUNT, int(total_count)))
    valid = sorted({int(c) for c in (allowed or [1, 2, 4]) if int(c) > 0}, reverse=True)
    if 1 not in valid:
        valid.append(1)
    chunks: list[int] = []
    while remaining > 0:
        picked = next((c for c in valid if c <= remaining), 1)
        chunks.append(picked)
        remaining -= picked
    return chunks


def _extract_downloaded_media(dl_dir: Path, exts: set[str]) -> list[Path]:
    """Collect direct media files and safely unpack any ZIP bundles."""
    for zip_path in sorted(dl_dir.glob("*.zip")):
        extract_dir = dl_dir / f"unzipped_{zip_path.stem}"
        extract_dir.mkdir(parents=True, exist_ok=True)
        base_resolved = extract_dir.resolve()
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                target = (extract_dir / member.filename).resolve()
                if not target.is_relative_to(base_resolved):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src_f, open(target, "wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f)
    return sorted(
        p
        for p in dl_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in exts and not p.name.startswith("._")
    )


def _extract_downloaded_videos(dl_dir: Path) -> list[Path]:
    """Collect direct video files and safely unpack any ZIP bundles created for count > 1."""
    return _extract_downloaded_media(dl_dir, {".mp4", ".mov", ".webm"})


def _extract_downloaded_audios(dl_dir: Path) -> list[Path]:
    """Collect direct audio files generated by Seed Audio 1.5."""
    return _extract_downloaded_media(dl_dir, {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"})


def _extract_downloaded_images(dl_dir: Path) -> list[Path]:
    """Collect direct image files generated by LibTV image models (Seedream / General / Kling / etc.)."""
    return _extract_downloaded_media(dl_dir, {".png", ".jpg", ".jpeg", ".webp"})


def detect_image_aspect_ratio(
    width: int | None,
    height: int | None,
    allowed_ratios: list[str] | None = None,
    *,
    fallback: str = "16:9",
) -> str:
    """Detect the closest standard aspect ratio string (e.g. '16:9', '9:16', '3:4') from pixel dimensions."""
    candidates = [
        r for r in (allowed_ratios or ["16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "1:1", "21:9"]) if ":" in str(r)
    ]
    if not candidates:
        return fallback
    if not width or not height or width <= 0 or height <= 0:
        return fallback if fallback in candidates else candidates[0]

    actual = float(width) / float(height)
    best_ratio = candidates[0]
    best_err = float("inf")
    for r in candidates:
        parts = str(r).split(":")
        if len(parts) != 2:
            continue
        try:
            rw, rh = float(parts[0]), float(parts[1])
            if rw <= 0 or rh <= 0:
                continue
        except ValueError:
            continue
        err = abs(math.log(actual / (rw / rh)))
        if err < best_err:
            best_err = err
            best_ratio = str(r)
    return best_ratio


def normalize_image_ratio(
    model_id: str,
    ratio: str,
    *,
    source_width: int | None = None,
    source_height: int | None = None,
) -> str:
    spec = LIBTV_IMAGE_MODELS.get(model_id) or LIBTV_IMAGE_MODELS[DEFAULT_IMAGE_MODEL_ID]
    cleaned = (ratio or "").strip().lower()
    if not cleaned or cleaned in ("auto", "adaptive", "自适应", "自动"):
        if source_width and source_height and source_width > 0 and source_height > 0:
            return detect_image_aspect_ratio(source_width, source_height, spec["ratios"])
        if "auto" in spec["ratios"]:
            return "auto"
        return "16:9" if "16:9" in spec["ratios"] else str(spec["ratios"][0])
    for r in spec["ratios"]:
        if r.lower() == cleaned:
            return str(r)
    if source_width and source_height and source_width > 0 and source_height > 0:
        return detect_image_aspect_ratio(source_width, source_height, spec["ratios"])
    return "16:9" if "16:9" in spec["ratios"] else str(spec["ratios"][0])


def normalize_image_quality(model_id: str, quality: str) -> str:
    spec = LIBTV_IMAGE_MODELS.get(model_id) or LIBTV_IMAGE_MODELS[DEFAULT_IMAGE_MODEL_ID]
    cleaned = quality.strip().lower()
    for q in spec["qualities"]:
        if str(q).lower() == cleaned:
            return str(q)
    return str(spec["default_quality"])


def build_image_node_args(
    *,
    model_id: str,
    prompt: str,
    project_id: str,
    node_name: str,
    ratio: str = DEFAULT_IMAGE_RATIO,
    quality: str = DEFAULT_IMAGE_QUALITY,
    count: int = 1,
    ref_node_keys: list[str] | None = None,
) -> list[str]:
    """Build exact `libtv node create` args for LibTV image generation / virtual try-on models."""
    spec = LIBTV_IMAGE_MODELS.get(model_id)
    if not spec:
        raise ValueError(f"不支持的 LibTV 生图模型：{model_id}")
    clean_prompt = prompt.strip()
    if not clean_prompt:
        raise ValueError("生图提示词不能为空")
    norm_ratio = normalize_image_ratio(model_id, ratio)
    norm_quality = normalize_image_quality(model_id, quality)
    valid_counts = spec.get("counts") or [1, 2, 4]
    eff_count = count if count in valid_counts else 1
    refs = [str(k) for k in (ref_node_keys or []) if str(k)]

    args = [
        "node",
        "create",
        node_name,
        "-p",
        project_id,
        "-t",
        "image",
        "--prompt",
        clean_prompt,
        "-s",
        f"model={spec['name']}",
        "-s",
        "modeType=image2image",
        "-s",
        f"{spec['quality_param']}={norm_quality}",
        "-s",
        f"ratio={norm_ratio}",
        "-s",
        f"count={eff_count}",
    ]
    for extra_k, extra_v in (spec.get("extra_settings") or {}).items():
        args.extend(["-s", f"{extra_k}={extra_v}"])
    for ref_key in refs:
        args.extend(["--left", ref_key])
    return args


def build_seed_audio_node_args(
    *,
    prompt: str,
    project_id: str,
    node_name: str,
    audio_tool: str = "speech",
    mode_type: str = "text2audio",
    ref_node_keys: list[str] | None = None,
    expression: str = "自然",
    language: str = "zh",
    speed: int = 0,
    pitch: int = 0,
    vol: int = 0,
) -> list[str]:
    """Build exact `libtv node create` args for LibTV Seed Audio 1.5 (`seed-audio-1.5`)."""
    clean_prompt = prompt.strip()
    if not clean_prompt:
        raise ValueError("Seed Audio 1.5 提示词/台词不能为空")
    if len(clean_prompt) > 2000:
        clean_prompt = clean_prompt[:2000]

    tool_map = {
        "speech": "Text-to-Speech",
        "soundEffect": "Sound-Effect",
        "sfx": "Sound-Effect",
        "music": "Music",
    }
    scene = tool_map.get(audio_tool, "Text-to-Speech")
    valid_modes = {"text2audio", "audio2audio", "video2audio"}
    eff_mode = mode_type if mode_type in valid_modes else "text2audio"
    refs = [str(k) for k in (ref_node_keys or []) if str(k)]
    if eff_mode != "text2audio" and not refs:
        eff_mode = "text2audio"

    args = [
        "node",
        "create",
        node_name,
        "-p",
        project_id,
        "-t",
        "audio",
        "--prompt",
        clean_prompt,
        "-s",
        "model=Seed Audio 1.5",
        "-s",
        f"modeType={eff_mode}",
        "-s",
        f"scene={scene}",
    ]
    if scene == "Text-to-Speech":
        exp = expression if expression in {"平静", "自然", "丰富"} else "自然"
        args.extend(
            [
                "-s",
                f"expression={exp}",
                "-s",
                f"language={language or 'zh'}",
                "-s",
                f"speed={max(-50, min(100, int(speed)))}",
                "-s",
                f"pitch={max(-12, min(12, int(pitch)))}",
                "-s",
                f"vol={max(-50, min(100, int(vol)))}",
            ]
        )
    elif scene == "Music":
        args.extend(["-s", "force_instrumental=1"])

    for ref_key in refs:
        args.extend(["--left", ref_key])
    return args


def build_subtitle_removal_args(
    *,
    project_id: str,
    node_name: str,
    source_video_node_key: str,
    resolution: str = "480p",
    enable_sound: bool = True,
    model_id: str = "seedance_2_5_flash",
    custom_prompt: str = "",
) -> list[str]:
    """Build exact `libtv node create` args for LibTV AI subtitle/watermark removal (`videoEdit2video`)."""
    spec = LIBTV_MODELS.get(model_id) or LIBTV_MODELS["seedance_2_5_flash"]
    norm_res = normalize_resolution(spec["id"], resolution)
    prompt = custom_prompt.strip() or (
        "智能精准抹除原视频画面中的全部硬字幕、文字标签与角落水印，自然无缝修复原背景纹理与光影，"
        "严格保持人物五官神态、动作节奏、商品细节与画面构图100%原样不变。"
    )
    args = [
        "node",
        "create",
        node_name,
        "-p",
        project_id,
        "-t",
        "video",
        "--prompt",
        prompt,
        "-s",
        f"model={spec['name']}",
        "-s",
        "modeType=videoEdit2video",
        "-s",
        f"resolution={norm_res}",
        "-s",
        "ratio_auto=adaptive",
        "-s",
        "duration_auto=0",
        "--left",
        source_video_node_key,
    ]
    if spec.get("supports_sound_toggle", False):
        args.extend(["-s", f"enableSound={'on' if enable_sound else 'off'}"])
    if spec.get("supports_portrait_check", False):
        args.extend(["-s", "enablePortraitCheck=1"])
    return args


def mixed_video_prompt(prompt: str, refs: list[str], kinds: list[str] | None = None) -> str:
    """Bind @图片1 etc. to actual incoming media and keep literal @N like the successful canvas task."""
    if kinds is not None and len(kinds) != len(refs):
        raise ValueError("素材类型与上传节点数量不一致。")

    def tag(match: re.Match[str]) -> str:
        label = match[1] or ""
        index = int(match[2])
        if label:
            if not kinds:
                return match[0]
            kind = {"图": "image", "圖": "image", "视": "video", "視": "video", "音": "audio"}[label[0]]
            slots = [i for i, item in enumerate(kinds, start=1) if item == kind]
            if 1 <= index <= len(slots):
                index = slots[index - 1]
            elif kind == "audio" and len(slots) == 1 and index in (3, 4):
                index = slots[0]  # Legacy three- and four-input scripts.
            elif kind == "image" or index not in slots:
                raise ValueError(f"找不到对应素材 {match[0]}，已停止提交。")
        if not 1 <= index <= len(refs):
            raise ValueError(f"素材引用 @{index} 超出实际输入数量 {len(refs)}。")
        return f"@{index}"

    return re.sub(r"(?<![A-Za-z0-9._])@([图圖]片|[视視][频頻]|音[频頻])?([0-9]+)(?![0-9A-Za-z_])", tag, prompt)


def check_mixed_inputs(params: dict, prompt: str, refs: list[str], kinds: list[str]) -> None:
    """Check the uploaded node IDs, not just the visible labels, before spending any credits."""
    expected = mixed_video_prompt(prompt, refs, kinds)
    if len(set(refs)) != len(refs) or len(refs) != len(kinds):
        raise NonRetryableTransportError("参考节点重复或不完整，已停止生成。")
    for kind in ("image", "audio", "video"):
        ids = [key for key, media in zip(refs, kinds, strict=True) if media == kind]
        actual = [v.get("nodeId") for v in params.get(kind + "List") or []]
        if ids != actual:
            raise NonRetryableTransportError(f"LibTV 的 {kind} 参考节点绑定与任务不符，已停止生成。")
    order = params.get("mixedListOrder") or [v.get("nodeId") for v in params.get("mixedList") or []]
    if order and order != refs:
        raise NonRetryableTransportError("LibTV 的素材顺序已变化，已停止生成以免引用错位。")
    if str(params.get("prompt") or "").split() != expected.split():
        raise NonRetryableTransportError("LibTV 节点提示词或素材引用已变化，已停止生成。")


def build_video_node_args(
    *,
    model_id: str,
    prompt: str,
    resolution: str,
    ratio: str,
    duration: int,
    project_id: str,
    node_name: str,
    ref_node_keys: list[str],
    ref_kinds: list[str] | None = None,
    enable_sound: bool = True,
    count: int = 1,
    enable_portrait_check: bool = True,
) -> list[str]:
    spec = LIBTV_MODELS.get(model_id)
    if not spec:
        raise ValueError(f"不支持的 LibTV 模型：{model_id}")
    norm_res = normalize_resolution(model_id, resolution)
    norm_ratio = normalize_ratio(model_id, ratio)
    if not isinstance(duration, int) or duration < spec["min_duration"] or duration > spec["max_duration"]:
        raise ValueError(f"{spec['name']} 时长须在 {spec['min_duration']}–{spec['max_duration']} 秒之间")
    allowed_counts = spec.get("counts", [1, 2, 4])
    norm_count = count if count in allowed_counts else 1
    clean_prompt = prompt.strip()
    if not clean_prompt or len(clean_prompt) > spec["prompt_limit"]:
        raise ValueError(f"提示词为空或超过 {spec['prompt_limit']} 字符限制")
    if not ref_node_keys:
        raise ValueError("全能参考模式至少需要 1 个上传的参考节点")
    if ref_kinds is not None or model_id in {"magi_2", "seedance_2_5_flash", "seedance_2_6_flash"}:
        clean_prompt = mixed_video_prompt(clean_prompt, ref_node_keys, ref_kinds)
        if len(clean_prompt) > spec["prompt_limit"]:
            raise ValueError("素材引用转换后提示词超过 LibTV 字符上限")

    args = [
        "node",
        "create",
        node_name,
        "-p",
        project_id,
        "-t",
        "video",
        "--prompt",
        clean_prompt,
        "-s",
        f"model={spec['name']}",
        "-s",
        "modeType=mixed2video",
        "-s",
        f"resolution={norm_res}",
        "-s",
        f"ratio={norm_ratio}",
        "-s",
        f"duration={duration}",
        "-s",
        f"count={norm_count}",
    ]
    if spec.get("supports_sound_toggle", False):
        args.extend(["-s", f"enableSound={'on' if enable_sound else 'off'}"])
    if spec.get("supports_portrait_check", False):
        args.extend(["-s", f"enablePortraitCheck={1 if enable_portrait_check else 0}"])
    for node_key in ref_node_keys:
        args.extend(["--left", node_key])
    return args


def _parse_json_lenient(raw: str) -> dict[str, Any]:
    text = raw.strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {"result": parsed}
    except json.JSONDecodeError:
        idx = text.find("{")
        if idx >= 0:
            try:
                parsed = json.loads(text[idx:])
                return parsed if isinstance(parsed, dict) else {"result": parsed}
            except json.JSONDecodeError:
                pass
    raise RetryableTransportError(f"LibTV CLI 未返回有效 JSON：{safe_error(text)}")


class LibTvCliTimeoutError(RetryableTransportError):
    """The local CLI stopped waiting, without a terminal cloud result."""


class LibTvUnacceptedError(LibTvCliTimeoutError):
    """Two successful reads found no receipt or output on the original node."""


class LibTvWritebackError(LibTvCliTimeoutError):
    """The CLI lost its connection while handling a run. Never repeat --run."""
    def __init__(self, message: str, task_id: str = ""):
        super().__init__(message)
        self.task_id = task_id


def _is_interrupted_run(message: str) -> bool:
    return bool(re.search(
        r"nodesBatch.*(?:写回失败|timeout)|画布写回失败|ECONNRESET|ETIMEDOUT|fetch failed|"
        r"network socket disconnected|ENOTFOUND|ECONNREFUSED|EAI_AGAIN|request fail: timeout|API 请求超时|轮询超时|连接中断",
        message, re.I,
    )) and not re.search(r"业务失败|\bstatus=[346]\b|不符合平台规则", message)


_canvas_visits: dict[str, float] = {}


async def _sync_canvas(project_id: str, cwd: str | Path) -> bool:
    """Let the signed-in web client refresh a stale canvas. No direct platform API or credentials."""
    if sys.platform != "darwin" or not re.fullmatch(r"[0-9a-f]{32}", project_id):
        return False
    # Concurrent videos can share a project. Reserve the visit before awaiting I/O.
    now = time.monotonic()
    for key, started in list(_canvas_visits.items()):
        if now - started >= LIBTV_STALE_PROGRESS_SEC:
            del _canvas_visits[key]
    if project_id in _canvas_visits:
        return True
    _canvas_visits[project_id] = now
    opened = False
    try:
        listing = await run_libtv_cli(["project", "list", "-s", "100"], cwd=cwd, timeout_sec=30)
        matches = [item for item in listing["projectMetaList"] if item.get("uuid") == project_id]
        if len(matches) != 1:
            return False
        space = str(matches[0].get("projectSpaceId") or "")
        if not re.fullmatch(r"[1-9][0-9]{0,19}", space):
            return False
        url = f"https://www.libtv.com/canvas?spaceId={space}&projectId={project_id}"
        args = ["-g"]
        if Path("/Applications/Google Chrome.app").is_dir():
            args.extend(["-b", "com.google.Chrome"])
        proc = await asyncio.create_subprocess_exec(
            "/usr/bin/open", *args, url, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        opened = await asyncio.wait_for(proc.wait(), 10) == 0
        return opened
    except (OSError, TimeoutError, KeyError, TypeError, AttributeError,
            RetryableTransportError, NonRetryableTransportError):
        logging.getLogger(__name__).warning("LibTV 画布同步暂不可用，继续只读核对原节点")
        return False
    finally:
        if not opened:
            _canvas_visits.pop(project_id, None)


async def _download_watermark_args(cwd: str | Path) -> list[str]:
    """Newer CLI versions require the download flag to match the active account."""
    help_text = await run_libtv_cli(["download", "--help"], cwd=cwd, expect_json=False, timeout_sec=10)
    if "--watermark " not in help_text:
        return []
    account = await run_libtv_cli(["account", "info"], cwd=cwd, timeout_sec=15)
    active = account.get("activeAccount") or {}
    member = (active.get("memberAccount") or {}).get("effective") is True
    return ["--watermark", "false" if member else "true"]


async def run_libtv_cli(
    args: list[str],
    *,
    cwd: str | Path,
    expect_json: bool = True,
    timeout_sec: float | None = 600.0,
) -> Any:
    """Invoke the official `~/.libtv/libtv` binary as a subprocess (never reads credential files)."""
    bin_path = resolve_libtv_binary()
    if not bin_path:
        raise NonRetryableTransportError("未找到 LibTV CLI（~/.libtv/libtv），请先安装 LibTV CLI")
    if args[:1] == ["download"] and "-n" in args and "--watermark" not in args:
        args = [*args, *await _download_watermark_args(cwd)]
    proc = await asyncio.create_subprocess_exec(
        bin_path,
        *args,
        cwd=str(cwd),
        env=_clean_env(),
        # With piped JSON stdin, even a parameterless "node ID" can create canvas edges.
        stdin=asyncio.subprocess.DEVNULL if args[:1] == ["node"] else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    try:
        if timeout_sec is None:
            stdout_b, stderr_b = await proc.communicate()
        else:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.communicate(), timeout=3.0)
            except TimeoutError:
                proc.kill()
                await proc.communicate()
        raise
    except TimeoutError as exc:
        proc.kill()
        await proc.communicate()
        duration = f"（>{timeout_sec:g}s）" if timeout_sec is not None else ""
        raise LibTvCliTimeoutError(f"LibTV CLI 超时{duration}") from exc

    stdout = stdout_b.decode("utf-8", errors="replace")
    stderr = stderr_b.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        msg = safe_error(stderr or stdout)
        if "--run" in args and (_is_interrupted_run(stderr or stdout) or re.search(r"\bstatus=[346]\b", stderr)):
            # Preserve only the receipt, before safe_error truncates the CLI progress lines.
            receipt = re.search(r"\[run\]\s+task=([a-zA-Z0-9_-]+)", stderr + "\n" + stdout)
            if "轮询超时" in stderr:
                msg = "LibTV CLI 等待超时，保留原节点并查询云端状态"
            raise LibTvWritebackError(msg, receipt[1] if receipt else "")
        if any(tok in msg.lower() for tok in ("401", "10001", "未登录", "未授权", "未授權", "登录", "unauthorized")):
            raise NonRetryableTransportError(f"LibTV 登录态已过期或未授权，请点击右上角「登录 LibTV」完成授权：{msg}")
        raise RetryableTransportError(msg or f"LibTV CLI 退出码 {proc.returncode}")
    if not expect_json:
        return stdout
    return _parse_json_lenient(stdout)


async def _download_libtv_video_node(node_id: str, project_id: str, work_dir: Path) -> list[Path]:
    """Download an existing render, giving each attempt an empty directory."""
    node_dir = work_dir / f"dl_{node_id}"
    node_dir.mkdir(parents=True, exist_ok=True)
    for attempt in range(2):
        download_dir = Path(mkdtemp(prefix="attempt_", dir=node_dir))
        complete = False
        try:
            await run_libtv_cli(
                ["download", "-n", node_id, "-p", project_id, "-o", str(download_dir)],
                cwd=work_dir,
                expect_json=False,
                timeout_sec=LIBTV_VIDEO_DOWNLOAD_TIMEOUT_SEC,
            )
            videos = [path for path in _extract_downloaded_videos(download_dir) if path.stat().st_size > 0]
            if not videos:
                raise RetryableTransportError("下载目录未找到有效视频文件")
            complete = True
            return videos
        except (RetryableTransportError, zipfile.BadZipFile) as exc:
            if attempt == 1:
                raise RetryableTransportError(f"LibTV 云端成片已生成，下载两次未成功：{exc}") from exc
        finally:
            if not complete:
                shutil.rmtree(download_dir, ignore_errors=True)
        await asyncio.sleep(1.0)
    raise AssertionError("unreachable LibTV download state")


async def check_libtv_auth(cwd: str | Path) -> dict[str, Any]:
    bin_path = resolve_libtv_binary()
    if not bin_path:
        return {"installed": False, "logged_in": False, "path": None, "detail": "未安装 ~/.libtv/libtv"}
    try:
        info = await run_libtv_cli(["account", "info"], cwd=cwd, expect_json=True, timeout_sec=15.0)
        return {
            "installed": True,
            "logged_in": True,
            "path": bin_path,
            "account": info,
            "detail": "已登录 LibTV",
        }
    except Exception as exc:
        return {
            "installed": True,
            "logged_in": False,
            "path": bin_path,
            "detail": str(exc),
        }


async def run_libtv_login(cwd: str | Path) -> dict[str, Any]:
    try:
        await run_libtv_cli(["login", "web", "--open"], cwd=cwd, expect_json=False, timeout_sec=240.0)
    except Exception as exc:
        msg = str(exc).lower()
        if "unknown command" in msg or "unknown option" in msg or "未知命令" in msg:
            await run_libtv_cli(["login"], cwd=cwd, expect_json=False, timeout_sec=240.0)
        else:
            raise
    return await check_libtv_auth(cwd)


async def fetch_libtv_node_failure_reason(node_id: str, project_id: str, cwd: str | Path) -> str | None:
    """Best-effort read-only lookup of `data.taskInfo.failedReason` when a LibTV node finishes with status=3."""
    if not node_id or not project_id:
        return None
    try:
        detail = await run_libtv_cli(["node", node_id, "-p", project_id], cwd=cwd, expect_json=True, timeout_sec=20.0)
        if isinstance(detail, dict):
            task_info = (detail.get("data") or {}).get("taskInfo") or {}
            reason = str(task_info.get("failedReason") or task_info.get("errorMsg") or "").strip()
            if reason:
                return reason
    except Exception:
        return None
    return None


def _read_ckpt(ckpt_file: Path | None) -> dict[str, Any] | None:
    if ckpt_file is None or not ckpt_file.is_file():
        return None
    try:
        data = json.loads(ckpt_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_ckpt(ckpt_file: Path | None, data: dict[str, Any]) -> None:
    if ckpt_file is None:
        return
    try:
        ckpt_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = ckpt_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, ckpt_file)
    except Exception:
        pass


def _clear_ckpt(ckpt_file: Path | None) -> None:
    if ckpt_file is not None and ckpt_file.is_file():
        try:
            ckpt_file.unlink()
        except Exception:
            pass


def find_libtv_checkpoints(
    work_dir: str | Path | None,
    *,
    project_id: str = "",
    model_id: str = "",
) -> list[dict[str, Any]]:
    """Inspect local `ckpt_*.json` files in `work_dir` (pure disk read, 0 credits)."""
    if not work_dir:
        return []
    base = Path(work_dir)
    if not base.is_dir():
        return []
    found: list[dict[str, Any]] = []
    for p in sorted(base.glob("ckpt_*.json"), key=lambda item: item.stat().st_mtime, reverse=True):
        data = _read_ckpt(p)
        if not data:
            continue
        pid = str(data.get("project_id") or "").strip()
        nid = str(data.get("node_id") or "").strip()
        mid = str(data.get("model_id") or "").strip()
        if not pid or not nid:
            continue
        if project_id and pid != project_id:
            continue
        if model_id and mid and mid != model_id:
            continue
        found.append({**data, "_path": str(p)})
    return found


def _resolve_chunk_checkpoint(
    work_dir: Path,
    *,
    ckpt_key: str,
    chunk_idx: int,
    project_id: str,
    model_id: str,
    job_id: str = "",
    allow_single_job_fallback: bool = False,
) -> tuple[Path | None, dict[str, Any] | None]:
    """
    Locate an existing LibTV cloud checkpoint for this chunk without re-billing.
    Lookup order:
      1. Exact fingerprint file `ckpt_{ckpt_key}_c{chunk_idx}.json`
      2. Same `job_id` + `project_id` + `model_id` in `ckpt_*_c{chunk_idx}.json`
      3. Isolated single-job `work_dir` fallback (`ckpt_*_c{chunk_idx}.json` matching `project_id` + `model_id`)
    """
    suffix = f"_c{chunk_idx}.json"
    if ckpt_key:
        exact = work_dir / f"ckpt_{ckpt_key}{suffix}"
        saved = _read_ckpt(exact)
        if (
            saved
            and saved.get("project_id") == project_id
            and saved.get("model_id") == model_id
            and saved.get("node_id")
        ):
            return (exact, saved)

    candidates = [
        item
        for item in find_libtv_checkpoints(work_dir, project_id=project_id, model_id=model_id)
        if str(item.get("_path") or "").endswith(suffix)
        and bool(item.get("submitted", True))
    ]
    if job_id:
        for item in candidates:
            if str(item.get("job_id") or "").strip() == job_id:
                return (Path(str(item["_path"])), item)

    if allow_single_job_fallback and candidates:
        candidates.sort(key=lambda item: (bool(item.get("submitted", True)), float(item.get("updated_at") or 0.0)), reverse=True)
        chosen = candidates[0]
        return (Path(str(chosen["_path"])), chosen)

    return (None, None)


async def find_existing_cloud_video_node(
    project_id: str,
    cwd: str | Path,
    *,
    node_name: str = "",
    allow_any_video_in_project: bool = False,
) -> tuple[str, str, dict[str, Any] | None]:
    """
    Read-only cloud lookup via `libtv node list -p <project_id>` (0 credits).
    Checks whether a matching video node already exists on LibTV cloud so restart
    recovery / Retry never creates a duplicate paid node even if local `ckpt_*.json` is missing.

    Returns:
      - ("done", node_id, detail)     when an existing cloud video node already finished (status == 2 + url)
      - ("running", node_id, detail)  when an existing cloud video node is still rendering (loading / status 0|1)
      - ("none", "", None)            when no reusable video node exists (or all prior ones failed status == 3)
    """
    pid = str(project_id or "").strip()
    if not pid:
        return ("none", "", None)
    try:
        listed = await run_libtv_cli(
            ["node", "list", "-p", pid],
            cwd=cwd,
            expect_json=True,
            timeout_sec=20.0,
        )
    except Exception:
        return ("none", "", None)
    nodes = listed.get("nodes") if isinstance(listed, dict) else None
    if not isinstance(nodes, list):
        return ("none", "", None)

    video_nodes = [
        n for n in nodes
        if isinstance(n, dict) and str(n.get("type") or "").strip().lower() == "video" and str(n.get("id") or "").strip()
    ]
    if not video_nodes:
        return ("none", "", None)

    target_name = str(node_name or "").strip()
    prioritized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    if target_name:
        for n in video_nodes:
            nid = str(n["id"]).strip()
            nm = str(n.get("name") or "").strip()
            if nm == target_name and nid not in seen_ids:
                prioritized.append(n)
                seen_ids.add(nid)
        for n in video_nodes:
            nid = str(n["id"]).strip()
            nm = str(n.get("name") or "").strip()
            if nm.startswith(f"{target_name}-") and nid not in seen_ids:
                prioritized.append(n)
                seen_ids.add(nid)
    if allow_any_video_in_project or not target_name:
        for n in video_nodes:
            nid = str(n["id"]).strip()
            if nid not in seen_ids:
                prioritized.append(n)
                seen_ids.add(nid)

    running_candidate: tuple[str, dict[str, Any]] | None = None
    for n in prioritized:
        nid = str(n["id"]).strip()
        try:
            detail = await run_libtv_cli(
                ["node", nid, "-p", pid],
                cwd=cwd,
                expect_json=True,
                timeout_sec=20.0,
            )
        except Exception:
            continue
        if not isinstance(detail, dict) or not isinstance(detail.get("data"), dict):
            continue
        data_obj = detail["data"]
        task_info = data_obj.get("taskInfo") or {}
        status_val = task_info.get("status")
        has_media_url = bool(data_obj.get("url") or data_obj.get("urls") or data_obj.get("videoUrl"))
        if str(status_val) == "2" and has_media_url:
            return ("done", nid, detail)
        if running_candidate is None and (
            bool(task_info.get("loading")) or str(status_val) in {"0", "1"}
        ):
            running_candidate = (nid, detail)

    if running_candidate is not None:
        return ("running", running_candidate[0], running_candidate[1])
    return ("none", "", None)


async def _poll_existing_libtv_node(
    node_id: str,
    project_id: str,
    cwd: str | Path,
    *,
    timeout_sec: float = 600.0,
    poll_interval_sec: float = 6.0,
    submitted: bool = False,
    checkpoint: Path | None = None,
    expected_task: str = "",
    count: int = 1,
) -> tuple[str, dict[str, Any]]:
    """
    Read-only cloud status check/poll for an already-created LibTV node (0 credits).
    Returns:
      - ("done", detail)        when cloud rendering succeeded (status == 2 with urls)
      - ("failed", detail)      on a terminal cloud failure, timeout or stop
      - ("not_started", detail) when node exists but has never been submitted for run
    """
    deadline = time.monotonic() + max(30.0, timeout_sec)
    failed_reads = empty_reads = sync_attempts = 0
    synced = False
    record = _read_ckpt(checkpoint) or {}
    if record and (record.get("node_id") != node_id or record.get("project_id") != project_id):
        raise NonRetryableTransportError("LibTV 原节点记录不匹配，已停止同步")
    if expected_task and record.get("task_id") and expected_task != record["task_id"]:
        raise NonRetryableTransportError("LibTV 受理号不匹配，已停止同步")
    expected_task = expected_task or str(record.get("task_id") or "")
    if submitted and record:
        record.update(recovering=True, task_id=expected_task)
        _write_ckpt(checkpoint, record)
    while True:
        try:
            detail = await run_libtv_cli(
                ["node", node_id, "-p", project_id],
                cwd=cwd,
                expect_json=True,
                timeout_sec=30.0,
            )
        except (RetryableTransportError, TimeoutError):
            detail = None
        if (not isinstance(detail, dict) or not isinstance(detail.get("data"), dict)
                or not isinstance(detail["data"].get("taskInfo") or {}, dict)):
            failed_reads += 1
            if failed_reads >= 2:
                raise LibTvCliTimeoutError("LibTV 原节点连续查询失败，已保留记录，未重新生成")
        else:
            failed_reads = 0
            data_obj = detail["data"]
            task_info = data_obj.get("taskInfo") or {}
            current = str(task_info.get("taskId") or "").strip()
            if ((detail.get("nodeKey") or detail.get("id") or node_id) != node_id
                    or detail.get("projectUuid", project_id) != project_id
                    or (detail.get("nodeType") or data_obj.get("type") or "video") != "video"
                    or (expected_task and current and expected_task != current)):
                raise NonRetryableTransportError("LibTV 返回的任务与原节点不一致，已阻止错误关联")
            if current and record.get("previous_task_id") == current:
                raise NonRetryableTransportError("LibTV 补交后仍返回旧任务号，已停止重复提交")
            if current and not expected_task:
                expected_task = current
                if record:
                    record.update(task_id=current, recovering=True)
                    _write_ckpt(checkpoint, record)
            status_val = task_info.get("status")
            urls = data_obj.get("url") or data_obj.get("urls") or data_obj.get("videoUrl") or []
            if isinstance(urls, str):
                urls = [urls]
            ready = {url.strip() for url in urls if isinstance(url, str) and url.strip()}
            if (str(status_val) == "2" and not task_info.get("loading")
                    and len(ready) >= count and (not expected_task or current == expected_task)):
                return ("done", detail)
            if str(status_val) in {"3", "4"} or (str(status_val) == "6" and task_info.get("loading") is False):
                return ("failed", detail)
            if not submitted and not task_info.get("taskId") and not task_info.get("loading") and status_val is None:
                return ("not_started", detail)
            if not expected_task and status_val is None and not task_info.get("loading") and not urls:
                empty_reads += 1
                if empty_reads >= 2:
                    raise LibTvUnacceptedError("LibTV 尚无受理记录，已保留原节点")
            else:
                empty_reads = 0
            # A dead CLI writer cannot update the canvas even if the render succeeds.
            # Only an accepted, still-unresolved task needs a background canvas visit.
            if expected_task and not synced and sync_attempts < 2:
                sync_attempts += 1
                synced = await _sync_canvas(project_id, cwd)
        if time.monotonic() >= deadline:
            raise LibTvCliTimeoutError(f"LibTV 云端尚未返回成片（>{int(timeout_sec)}s），已保留原节点 {node_id}")
        await asyncio.sleep(poll_interval_sec)


# Keep a strong reference until communicate() drains the original writer, even when
# the canvas exposed a completed result before the blocking --run process exited.
_live_writers: set[asyncio.Task] = set()


def _release_writer(task: asyncio.Task) -> None:
    _live_writers.discard(task)
    if not task.cancelled():
        task.exception()  # An error after a verified result must not trigger a second submission.


async def _observe_video_result(node_id: str, project_id: str, cwd: Path, count: int,
                                checkpoint: Path | None = None) -> dict | None:
    """Only accept a complete result from the exact submitted video node; never run it."""
    await asyncio.sleep(LIBTV_LIVE_CHECK_DELAY_SEC)
    task_id = ""
    failed_reads = sync_attempts = 0
    synced = False
    last_progress = None
    changed = time.monotonic()
    while True:
        try:
            detail = await run_libtv_cli(["node", node_id, "-p", project_id], cwd=cwd, timeout_sec=30.0)
        except (RetryableTransportError, TimeoutError):
            failed_reads += 1
            if failed_reads >= 2:
                return None  # The original --run remains authoritative.
        else:
            failed_reads = 0
            if not isinstance(detail, dict) or not isinstance(detail.get("data"), dict):
                return None
            data = detail["data"]
            info = data.get("taskInfo") or {}
            if not isinstance(info, dict):
                return None
            # The installed CLI identifies a node using nodeKey/nodeType. Older releases
            # return id/type. No result may be accepted on an unbound identity.
            if (str(detail.get("nodeKey") or detail.get("id") or "") != node_id
                    or (detail.get("nodeType") or detail.get("type") or data.get("type")) != "video"
                    or str(detail.get("projectUuid", project_id)) != project_id):
                return None
            current = str(info.get("taskId") or "").strip()
            if task_id and current and current != task_id:
                return None
            if current and not task_id:
                task_id = current
                record = _read_ckpt(checkpoint) or {}
                if record.get("node_id") == node_id and record.get("project_id") == project_id:
                    record.update(task_id=current)
                    _write_ckpt(checkpoint, record)
            if current and str(info.get("status")) == "2" and not info.get("loading"):
                urls = data.get("url") or data.get("urls") or data.get("videoUrl")
                if isinstance(urls, str):
                    urls = [urls]
                if isinstance(urls, list):
                    ready = {u.strip() for u in urls if isinstance(u, str) and u.strip()}
                    if len(ready) >= count:
                        return detail
            progress = (current, str(info.get("status")), info.get("progressPercent"))
            if progress != last_progress:
                last_progress, changed = progress, time.monotonic()
            elif (current and progress[1] in {"0", "1", "2"} and not synced and sync_attempts < 2
                  and time.monotonic() - changed >= LIBTV_STALE_PROGRESS_SEC):
                # Even a live writer can be stuck waiting for a stale canvas.
                sync_attempts += 1
                synced = await _sync_canvas(project_id, cwd)
                if synced:
                    record = _read_ckpt(checkpoint) or {}
                    if record.get("node_id") == node_id and record.get("task_id") == current:
                        record.update(recovering=True)
                        _write_ckpt(checkpoint, record)
        await asyncio.sleep(LIBTV_LIVE_CHECK_INTERVAL_SEC)


async def _run_video_node(node_id: str, project_id: str, cwd: Path, count: int,
                          checkpoint: Path | None = None) -> dict:
    """Run once. Either the writer exits or its completed canvas content becomes readable first."""
    writer = asyncio.create_task(run_libtv_cli(
        ["node", node_id, "-p", project_id, "--run"], cwd=cwd, expect_json=True, timeout_sec=None,
    ))
    _live_writers.add(writer)
    writer.add_done_callback(_release_writer)
    observer = asyncio.create_task(_observe_video_result(node_id, project_id, cwd, count, checkpoint))
    try:
        await asyncio.wait({writer, observer}, return_when=asyncio.FIRST_COMPLETED)
        if writer.done():
            return writer.result()
        if observer.exception() is None and (found := observer.result()):
            return found
        return await asyncio.shield(writer)
    finally:
        observer.cancel()
        await asyncio.gather(observer, return_exceptions=True)


async def _confirm_missing_video(node: str, project: str, work: Path, checkpoint: Path,
                                 create_args: list[str], failed_task: str) -> bool:
    """Recheck the exact, freshly created node. Uncertainty never permits another charge."""
    if failed_task:
        await _sync_canvas(project, work)
        await asyncio.sleep(10)
    detail = await run_libtv_cli(["node", node, "-p", project], cwd=work, timeout_sec=30)
    if (detail.get("nodeKey") != node or detail.get("nodeType") != "video"
            or detail.get("projectUuid", project) != project or detail.get("name") != create_args[2]):
        return False
    data = detail.get("data") or {}
    info = data.get("taskInfo") or {}
    if (info.get("loading") or any(data.get(k) for k in ("url", "urls", "videoUrl"))
            or str(info.get("taskId") or "") != failed_task):
        return False
    if failed_task:
        if info.get("loading") is not False or str(info.get("status")) not in {"3", "4"}:
            return False
        reason = str(info.get("failedReason") or info.get("errorMsg") or "")
        if re.search(r"审核|合规|违规|规则|敏感|安全|版权|拒绝|余额|积分|取消|停止|参数|403|policy|moderation|cancel|blocked", reason, re.I):
            return False
    elif info.get("status") is not None:
        return False
    # A person could have changed the node on the canvas while the CLI was offline.
    params = data.get("params") or {}
    settings = params.get("settings") or {}
    if str(params.get("prompt") or "").split() != create_args[create_args.index("--prompt") + 1].split():
        return False
    refs = [create_args[i + 1] for i, arg in enumerate(create_args) if arg == "--left"]
    order = params.get("mixedListOrder") or [item.get("nodeId") for item in params.get("mixedList") or []]
    if not refs or refs != order:
        return False
    for i, arg in enumerate(create_args):
        if arg == "-s":
            key, value = create_args[i+1].split("=", 1)
            if str(params.get(key, settings.get(key))) != value:
                return False
    record = _read_ckpt(checkpoint) or {}
    if (record.get("node_id") != node or record.get("project_id") != project
            or record.get("replacement_attempted") or record.get("cloud_completed")
            or record.get("task_id") not in (None, "", failed_task)):
        return False
    record.update(replacement_attempted=True, previous_task_id=failed_task,
                  task_id="", recovering=False, updated_at=time.time())
    _write_ckpt(checkpoint, record)
    return _read_ckpt(checkpoint) == record


async def _submit_video(node: str, project: str, work: Path, count: int, checkpoint: Path | None,
                        replacement_args: list[str] | None, timeout: float) -> dict:
    # Only a fresh Studio submission can make up one missing result. Resuming an
    # old checkpoint, a second interruption, or a failed download is read-only.
    previous_task = ""
    for attempt in range(2):
        missing = False
        can_replace = attempt == 0 and bool(replacement_args) and checkpoint is not None
        try:
            result = await _run_video_node(node, project, work, count, checkpoint)
        except RetryableTransportError as exc:
            terminal = re.search(r"\bstatus=[346]\b", str(exc))
            if not terminal and not isinstance(exc, (LibTvCliTimeoutError, LibTvWritebackError)) and not _is_interrupted_run(str(exc)):
                raise
            try:
                _, result = await _poll_existing_libtv_node(
                    node, project, work, timeout_sec=timeout, submitted=True,
                    checkpoint=checkpoint, count=count, expected_task=getattr(exc, "task_id", ""),
                )
            except LibTvUnacceptedError:
                # A lost response after sending a request may still incur a charge.
                if not can_replace or terminal or not re.search(
                    r"before secure TLS connection was established|ENOTFOUND|ECONNREFUSED|EAI_AGAIN", str(exc), re.I
                ):
                    raise
                result, missing = {}, True
        info = (result.get("data") or {}).get("taskInfo") or {}
        task = str(result.get("taskId") or info.get("taskId") or "")
        status = str(result.get("status", info.get("status")))
        if previous_task and task == previous_task:
            raise NonRetryableTransportError("LibTV 补交后仍返回旧任务号，已停止重复提交")
        if not missing and (not can_replace or not task or status not in {"3", "4"}):
            return result
        if not await _confirm_missing_video(node, project, work, checkpoint, replacement_args, task):
            # A receipt or result could arrive during the final check. Resume that node only.
            _, found = await _poll_existing_libtv_node(
                node, project, work, timeout_sec=timeout, submitted=True, checkpoint=checkpoint,
                count=count, expected_task=task,
            )
            return found
        previous_task = task
    raise AssertionError("unexpected LibTV attempt")


class LibTvCliProvider(BaseProvider):
    """
    Sanctioned thin custom plugin wrapping the official `~/.libtv/libtv` CLI for mixed2video
    multi-reference batch generation (`Seedance 2.5`, `Flash`, `Draft`, `MAGI-2`, `Wan 3.0`).
    Zero credential extraction; all status checks & downloads use official CLI subcommands.
    """

    def __init__(self, name: str = "libtv.cli") -> None:
        self.name = name

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        payload = req.payload
        action = str(payload.get("action") or "").strip().lower()
        work_dir = Path(str(payload.get("work_dir") or Path.cwd()))
        work_dir.mkdir(parents=True, exist_ok=True)

        if action == "account_info":
            info = await check_libtv_auth(work_dir)
            return CapabilityResult(status="completed", provider=self.name, data=info)

        if action == "upload_refs":
            batch_name = str(payload.get("batch_name") or req.run_id)
            project_id = str(payload.get("project_id") or "").strip()
            if not project_id:
                created = await run_libtv_cli(
                    ["project", "create", f"FVideo · {batch_name}"],
                    cwd=work_dir,
                    expect_json=True,
                    timeout_sec=60.0,
                )
                project_id = str((created.get("projectMeta") or {}).get("uuid") or "")
                if not project_id:
                    raise RetryableTransportError("LibTV 项目创建未返回有效项目 ID")

            uploaded: dict[str, str] = dict(payload.get("existing_uploaded_refs") or {})
            uploaded_hashes: dict[str, str] = dict(payload.get("existing_uploaded_ref_hashes") or {})
            refs: list[dict[str, str]] = list(payload.get("refs") or [])
            for idx, ref in enumerate(refs, start=1):
                slot = str(ref["slot"])
                cur_sha = str(ref.get("sha256") or "")
                if slot in uploaded and cur_sha and uploaded_hashes.get(slot) == cur_sha:
                    continue
                if slot in uploaded and not cur_sha and slot != "reference_audio":
                    continue
                upload_label = (
                    f"参考{idx}-{ref['label']}-{cur_sha[:6] or uuid.uuid4().hex[:4]}"
                    if slot in uploaded
                    else f"参考{idx}-{ref['label']}"
                )
                res = await run_libtv_cli(
                    ["upload", upload_label, "-p", project_id, "-f", ref["path"], "-t", ref["kind"]],
                    cwd=work_dir,
                    expect_json=True,
                    timeout_sec=120.0,
                )
                node_key = str(res.get("nodeKey") or "")
                if not node_key:
                    raise RetryableTransportError(f"LibTV 上传「{ref['label']}」未返回节点 key")
                uploaded[slot] = node_key
                if cur_sha:
                    uploaded_hashes[slot] = cur_sha
            data = {"project_id": project_id, "uploaded_refs": uploaded, "uploaded_ref_hashes": uploaded_hashes}
            cover_slot = payload.get("cover_slot")
            if cover_slot and cover_slot in uploaded:
                node = uploaded[cover_slot]
                if node != payload.get("previous_cover_node"):
                    try:
                        detail = await run_libtv_cli(["node", node, "-p", project_id], cwd=work_dir, timeout_sec=20)
                        image = detail.get("data") or {}
                        urls = image.get("url") or []
                        if image.get("type") != "image" or not isinstance(urls, list) or not urls or not str(urls[0]).startswith("https://"):
                            raise ValueError("穿搭节点未返回封面图")
                        result = await run_libtv_cli(
                            ["project", "update", project_id, "--cover-url", urls[0]], cwd=work_dir, timeout_sec=30,
                        )
                        if not result.get("ok") or result.get("projectUuid") != project_id:
                            raise ValueError("画布未确认更新")
                        data["cover_node"] = node
                    except (RetryableTransportError, NonRetryableTransportError, ValueError, OSError):
                        # Preserve the project and uploaded keys. A cosmetic failure must not duplicate a canvas.
                        data["cover_warning"] = "LibTV 未确认封面更新，已保留本条穿搭图作为画布首图"
            return CapabilityResult(status="completed", provider=self.name, data=data)

        if action in {"seed_audio_15", "audio_generate"} or req.capability in {
            CapabilityType.AUDIO_GENERATE,
            CapabilityType.AUDIO_DUB,
        }:
            project_id = str(payload.get("project_id") or "").strip()
            if not project_id:
                created = await run_libtv_cli(
                    ["project", "create", f"FVideo Audio · {req.run_id}"],
                    cwd=work_dir,
                    expect_json=True,
                    timeout_sec=60.0,
                )
                project_id = str((created.get("projectMeta") or {}).get("uuid") or "")
                if not project_id:
                    raise RetryableTransportError("LibTV 音频项目创建未返回有效项目 ID")

            ref_node_keys: list[str] = [str(k) for k in (payload.get("ref_node_keys") or []) if str(k)]
            video_path = str(payload.get("video_path") or "").strip()
            ref_audio_path = str(payload.get("ref_audio_path") or "").strip()
            mode_type = str(payload.get("mode_type") or "").strip()

            if not ref_node_keys:
                if video_path and Path(video_path).is_file() and mode_type in {"", "video2audio"}:
                    up = await run_libtv_cli(
                        ["upload", f"视频参考-{req.node_name[:12]}", "-p", project_id, "-f", video_path, "-t", "video"],
                        cwd=work_dir,
                        expect_json=True,
                        timeout_sec=120.0,
                    )
                    vk = str(up.get("nodeKey") or "")
                    if not vk:
                        raise RetryableTransportError("LibTV 上传参考视频失败，未返回节点 key")
                    ref_node_keys.append(vk)
                    mode_type = "video2audio"
                elif ref_audio_path and Path(ref_audio_path).is_file() and mode_type in {"", "audio2audio"}:
                    up = await run_libtv_cli(
                        [
                            "upload",
                            f"音色参考-{req.node_name[:12]}",
                            "-p",
                            project_id,
                            "-f",
                            ref_audio_path,
                            "-t",
                            "audio",
                        ],
                        cwd=work_dir,
                        expect_json=True,
                        timeout_sec=120.0,
                    )
                    ak = str(up.get("nodeKey") or "")
                    if not ak:
                        raise RetryableTransportError("LibTV 上传参考音频失败，未返回节点 key")
                    ref_node_keys.append(ak)
                    mode_type = "audio2audio"
                else:
                    mode_type = mode_type or "text2audio"

            audio_node_name = str(payload.get("node_name") or f"SeedAudio15-{req.node_name[:18]}")
            audio_args = build_seed_audio_node_args(
                prompt=str(payload.get("prompt") or ""),
                project_id=project_id,
                node_name=audio_node_name,
                audio_tool=str(payload.get("audio_tool") or "speech"),
                mode_type=mode_type,
                ref_node_keys=ref_node_keys,
                expression=str(payload.get("expression") or "自然"),
                language=str(payload.get("language") or "zh"),
                speed=int(payload.get("speed", 0)),
                pitch=int(payload.get("pitch", 0)),
                vol=int(payload.get("vol", 0)),
            )
            created_node = await run_libtv_cli(audio_args, cwd=work_dir, expect_json=True, timeout_sec=60.0)
            audio_node_id = str(created_node.get("newNodeKey") or "")
            if not audio_node_id:
                raise RetryableTransportError("Seed Audio 1.5 创建音频节点未返回有效 ID")

            run_res = await run_libtv_cli(
                ["node", audio_node_id, "-p", project_id, "--run"],
                cwd=work_dir,
                expect_json=True,
                timeout_sec=max(300.0, float(req.timeout_sec or 300.0)),
            )
            task_info = (run_res.get("data") or {}).get("taskInfo") or {}
            status_val = run_res.get("status")
            if status_val is None:
                status_val = task_info.get("status")
            if status_val == 3:
                raise RetryableTransportError("Seed Audio 1.5 远端音频生成失败（status=3）")

            dl_dir = work_dir / f"dl_audio_{audio_node_id}"
            dl_dir.mkdir(parents=True, exist_ok=True)
            await run_libtv_cli(
                ["download", "-n", audio_node_id, "-p", project_id, "-o", str(dl_dir)],
                cwd=work_dir,
                expect_json=False,
                timeout_sec=180.0,
            )
            audios = _extract_downloaded_audios(dl_dir)
            if not audios:
                raise RetryableTransportError("Seed Audio 1.5 下载目录未找到音频文件")

            src_audio = audios[0]
            dest_audio = Path(
                str(payload.get("output_path") or (work_dir / f"{req.node_name}{src_audio.suffix}"))
            )
            if dest_audio.suffix.lower() != src_audio.suffix.lower():
                dest_audio = dest_audio.with_suffix(src_audio.suffix)
            dest_audio.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_audio, dest_audio)
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={
                    "output_path": str(dest_audio),
                    "project_id": project_id,
                    "node_id": audio_node_id,
                    "task_id": str(run_res.get("taskId") or task_info.get("taskId") or ""),
                    "model": "Seed Audio 1.5",
                    "mode_type": mode_type,
                    "audio_tool": str(payload.get("audio_tool") or "speech"),
                },
                artifact_uri=str(dest_audio),
            )

        if action == "remove_subtitles":
            src_video_path = str(payload.get("video_path") or "").strip()
            if not src_video_path or not Path(src_video_path).is_file():
                raise NonRetryableTransportError("智能去字幕缺少有效源视频文件")
            project_id = str(payload.get("project_id") or "").strip()
            if not project_id:
                created = await run_libtv_cli(
                    ["project", "create", f"FVideo CleanSub · {req.run_id}"],
                    cwd=work_dir,
                    expect_json=True,
                    timeout_sec=60.0,
                )
                project_id = str((created.get("projectMeta") or {}).get("uuid") or "")
                if not project_id:
                    raise RetryableTransportError("LibTV 去字幕项目创建未返回有效项目 ID")

            up = await run_libtv_cli(
                ["upload", f"去字幕源片-{req.node_name[:12]}", "-p", project_id, "-f", src_video_path, "-t", "video"],
                cwd=work_dir,
                expect_json=True,
                timeout_sec=180.0,
            )
            src_node_key = str(up.get("nodeKey") or "")
            if not src_node_key:
                raise RetryableTransportError("LibTV 上传待去字幕视频未返回节点 key")

            edit_args = build_subtitle_removal_args(
                project_id=project_id,
                node_name=str(payload.get("node_name") or f"CleanSub-{req.node_name[:14]}"),
                source_video_node_key=src_node_key,
                resolution=str(payload.get("resolution") or "480p"),
                enable_sound=bool(payload.get("enable_sound", True)),
                model_id=str(payload.get("model_id") or "seedance_2_5_flash"),
                custom_prompt=str(payload.get("prompt") or ""),
            )
            created_edit = await run_libtv_cli(edit_args, cwd=work_dir, expect_json=True, timeout_sec=60.0)
            edit_node_id = str(created_edit.get("newNodeKey") or "")
            if not edit_node_id:
                raise RetryableTransportError("LibTV 智能去字幕未返回有效节点 ID")

            run_res = await run_libtv_cli(
                ["node", edit_node_id, "-p", project_id, "--run"],
                cwd=work_dir,
                expect_json=True,
                timeout_sec=max(600.0, float(req.timeout_sec or 600.0)),
            )
            task_info = (run_res.get("data") or {}).get("taskInfo") or {}
            status_val = run_res.get("status")
            if status_val is None:
                status_val = task_info.get("status")
            if status_val == 3:
                raise RetryableTransportError("LibTV 智能去字幕远端任务失败（status=3）")

            dl_dir = work_dir / f"dl_cleansub_{edit_node_id}"
            dl_dir.mkdir(parents=True, exist_ok=True)
            await run_libtv_cli(
                ["download", "-n", edit_node_id, "-p", project_id, "-o", str(dl_dir)],
                cwd=work_dir,
                expect_json=False,
                timeout_sec=240.0,
            )
            videos = _extract_downloaded_videos(dl_dir)
            if not videos:
                raise RetryableTransportError("LibTV 智能去字幕下载目录未找到视频文件")
            dest_mp4 = Path(str(payload.get("output_path") or (work_dir / f"{req.node_name}_clean.mp4")))
            dest_mp4.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(videos[0], dest_mp4)
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={
                    "output_path": str(dest_mp4),
                    "project_id": project_id,
                    "node_id": edit_node_id,
                    "task_id": str(run_res.get("taskId") or task_info.get("taskId") or ""),
                },
                artifact_uri=str(dest_mp4),
            )

        if action == "image_generate" or req.capability == CapabilityType.IMAGE_GENERATE:
            img_model_id = str(payload.get("model_id") or DEFAULT_IMAGE_MODEL_ID)
            if img_model_id not in LIBTV_IMAGE_MODELS:
                raise NonRetryableTransportError(f"不支持的 LibTV 生图模型：{img_model_id}")
            img_spec = LIBTV_IMAGE_MODELS[img_model_id]
            project_id = str(payload.get("project_id") or "").strip()
            if not project_id:
                created = await run_libtv_cli(
                    ["project", "create", f"FVideo Wardrobe · {req.run_id}"],
                    cwd=work_dir,
                    expect_json=True,
                    timeout_sec=60.0,
                )
                project_id = str((created.get("projectMeta") or {}).get("uuid") or "")
                if not project_id:
                    raise RetryableTransportError("LibTV 试衣间项目创建未返回有效项目 ID")

            ref_node_keys: list[str] = [str(k) for k in (payload.get("ref_node_keys") or []) if str(k)]
            if not ref_node_keys:
                ref_paths = [str(p).strip() for p in (payload.get("ref_image_paths") or []) if str(p).strip()]
                for r_idx, r_path in enumerate(ref_paths, start=1):
                    if not Path(r_path).is_file():
                        raise NonRetryableTransportError(f"生图参考文件不存在：{r_path}")
                    up = await run_libtv_cli(
                        [
                            "upload",
                            f"参考图{r_idx}-{req.node_name[:12]}-{uuid.uuid4().hex[:4]}",
                            "-p",
                            project_id,
                            "-f",
                            r_path,
                            "-t",
                            "image",
                        ],
                        cwd=work_dir,
                        expect_json=True,
                        timeout_sec=120.0,
                    )
                    nk = str(up.get("nodeKey") or "")
                    if not nk:
                        raise RetryableTransportError(f"LibTV 上传参考图 {r_idx} 未返回节点 key")
                    ref_node_keys.append(nk)

            img_node_name = str(payload.get("node_name") or f"Wardrobe-{req.node_name[:18]}-{uuid.uuid4().hex[:4]}")
            img_ratio = normalize_image_ratio(img_model_id, str(payload.get("ratio") or DEFAULT_IMAGE_RATIO))
            img_quality = normalize_image_quality(
                img_model_id, str(payload.get("quality") or img_spec["default_quality"])
            )
            img_count = int(payload.get("count", 1))
            img_args = build_image_node_args(
                model_id=img_model_id,
                prompt=str(payload.get("prompt") or ""),
                project_id=project_id,
                node_name=img_node_name,
                ratio=img_ratio,
                quality=img_quality,
                count=img_count,
                ref_node_keys=ref_node_keys,
            )
            created_img = await run_libtv_cli(img_args, cwd=work_dir, expect_json=True, timeout_sec=60.0)
            img_node_id = str(created_img.get("newNodeKey") or "")
            if not img_node_id:
                raise RetryableTransportError(f"{img_spec['name']} 创建生图节点未返回有效 ID")

            run_res = await run_libtv_cli(
                ["node", img_node_id, "-p", project_id, "--run"],
                cwd=work_dir,
                expect_json=True,
                timeout_sec=max(240.0, float(req.timeout_sec or 240.0)),
            )
            task_info = (run_res.get("data") or {}).get("taskInfo") or {}
            status_val = run_res.get("status")
            if status_val is None:
                status_val = task_info.get("status")
            if status_val == 3:
                raise RetryableTransportError(f"{img_spec['name']} 远端生图失败（status=3）")

            dl_dir = work_dir / f"dl_img_{img_node_id}"
            dl_dir.mkdir(parents=True, exist_ok=True)
            await run_libtv_cli(
                ["download", "-n", img_node_id, "-p", project_id, "-o", str(dl_dir)],
                cwd=work_dir,
                expect_json=False,
                timeout_sec=180.0,
            )
            images = _extract_downloaded_images(dl_dir)
            if not images:
                raise RetryableTransportError(f"{img_spec['name']} 下载目录未找到图片文件")

            base_dest = Path(str(payload.get("output_path") or (work_dir / f"{req.node_name}{images[0].suffix}")))
            base_dest.parent.mkdir(parents=True, exist_ok=True)
            saved_paths: list[str] = []
            for i_idx, src_img in enumerate(images, start=1):
                if i_idx == 1:
                    target_img = (
                        base_dest
                        if base_dest.suffix.lower() == src_img.suffix.lower()
                        else base_dest.with_suffix(src_img.suffix)
                    )
                else:
                    target_img = base_dest.with_name(f"{base_dest.stem}_v{i_idx}{src_img.suffix}")
                shutil.copy2(src_img, target_img)
                saved_paths.append(str(target_img))

            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={
                    "output_path": saved_paths[0],
                    "output_paths": saved_paths,
                    "project_id": project_id,
                    "node_id": img_node_id,
                    "task_id": str(run_res.get("taskId") or task_info.get("taskId") or ""),
                    "model_id": img_model_id,
                    "model_name": img_spec["name"],
                    "ratio": img_ratio,
                    "quality": img_quality,
                },
                artifact_uri=saved_paths[0],
            )

        if req.capability != CapabilityType.VIDEO_GENERATE:
            raise NonRetryableTransportError(f"{self.name}: unsupported capability {req.capability.value}")

        project_id = str(payload.get("project_id") or "").strip()
        if not project_id:
            raise NonRetryableTransportError(f"{self.name}: project_id is required")

        # Older recovery requests omitted model_id. Resolve their exact cloud
        # node before applying a new default so a download cannot create a job.
        model_id = str(payload.get("model_id") or "")
        if not model_id and payload.get("checkpoint_key"):
            first = _read_ckpt(work_dir / f"ckpt_{payload['checkpoint_key']}_c1.json")
            if first and first.get("project_id") == project_id and first.get("node_id"):
                model_id = str(first.get("model_id") or "")
        model_id = model_id or DEFAULT_VIDEO_MODEL_ID
        spec = LIBTV_MODELS.get(model_id)
        if not spec:
            raise NonRetryableTransportError(f"不支持的 LibTV 模型：{model_id}")
        prompt = str(payload.get("prompt") or "")
        resolution = str(payload.get("resolution") or spec.get("default_resolution", DEFAULT_VIDEO_RESOLUTION))
        ratio = str(payload.get("ratio") or DEFAULT_VIDEO_RATIO)
        duration = int(payload.get("duration", 21))
        node_name = str(payload.get("node_name") or f"FVideo-{req.node_name}")
        ref_node_keys = [str(k) for k in (payload.get("ref_node_keys") or []) if str(k)]
        dest_path = Path(str(payload.get("output_path") or (work_dir / f"{req.node_name}.mp4")))
        enable_sound = bool(payload.get("enable_sound", DEFAULT_ENABLE_SOUND))
        requested_count = max(MIN_VIDEO_COUNT, min(MAX_VIDEO_COUNT, int(payload.get("count", 1))))
        enable_portrait_check = bool(payload.get("enable_portrait_check", True))

        chunks = plan_libtv_count_chunks(requested_count, spec.get("counts"))
        existing_node_id = str(payload.get("existing_node_id") or "").strip() if len(chunks) == 1 else ""
        ckpt_key = str(payload.get("checkpoint_key") or "").strip()
        job_id = str(payload.get("job_id") or "").strip()
        single_job_work_dir = bool(payload.get("single_job_work_dir", False))
        node_ids: list[str] = []
        task_ids: list[str] = []
        downloaded_videos: list[Path] = []
        chunk_ckpts: list[Path | None] = []
        recovery_timeout = LIBTV_CLOUD_RECOVERY_TIMEOUT_SEC

        for c_idx, chunk_count in enumerate(chunks, start=1):
            chunk_node_name = node_name if len(chunks) == 1 else f"{node_name}-b{c_idx}"
            ckpt_file = (work_dir / f"ckpt_{ckpt_key}_c{c_idx}.json") if ckpt_key else None
            matched_ckpt_file: Path | None = None
            chunk_ckpts.append(ckpt_file)
            chunk_node_id = existing_node_id if c_idx == 1 and existing_node_id else ""
            submitted = bool(chunk_node_id)
            cloud_completed = False
            saved_task_id = ""
            if not chunk_node_id or ckpt_file:
                matched_ckpt_file, saved = _resolve_chunk_checkpoint(
                    work_dir,
                    ckpt_key=ckpt_key,
                    chunk_idx=c_idx,
                    project_id=project_id,
                    model_id=model_id,
                    job_id=job_id,
                    allow_single_job_fallback=single_job_work_dir,
                )
                if saved and saved.get("node_id") and chunk_node_id in ("", str(saved["node_id"])):
                    if matched_ckpt_file is not None and matched_ckpt_file != ckpt_file:
                        chunk_ckpts.append(matched_ckpt_file)
                    chunk_node_id = str(saved["node_id"])
                    submitted = submitted or bool(saved.get("submitted", True))
                    cloud_completed = saved.get("cloud_completed") is True
                    saved_task_id = str(saved.get("task_id") or "")
                else:
                    matched_ckpt_file = None

            replacement_args = None
            run_res: dict[str, Any] | None = None
            if chunk_node_id and not cloud_completed:
                cloud_state, cloud_detail = await _poll_existing_libtv_node(
                    chunk_node_id,
                    project_id,
                    work_dir,
                    timeout_sec=recovery_timeout,
                    submitted=submitted,
                    checkpoint=matched_ckpt_file, expected_task=saved_task_id, count=chunk_count,
                )
                # A terminal failure on a submitted node is not permission to bill
                # for another render. Handle it just like a failed --run below.
                if cloud_state != "not_started":
                    run_res = cloud_detail

            if not chunk_node_id:
                cloud_lookup_state, cloud_lookup_nid, cloud_lookup_detail = await find_existing_cloud_video_node(
                    project_id,
                    work_dir,
                    node_name=chunk_node_name,
                    allow_any_video_in_project=single_job_work_dir and len(chunks) == 1,
                )
                if cloud_lookup_state == "done" and cloud_lookup_nid and cloud_lookup_detail is not None:
                    chunk_node_id = cloud_lookup_nid
                    run_res = cloud_lookup_detail
                elif cloud_lookup_state == "running" and cloud_lookup_nid:
                    chunk_node_id = cloud_lookup_nid
                    submitted = True
                    _, run_res = await _poll_existing_libtv_node(
                        chunk_node_id,
                        project_id,
                        work_dir,
                        timeout_sec=recovery_timeout,
                        submitted=True, count=chunk_count,
                        expected_task=str(((cloud_lookup_detail or {}).get("data", {}).get("taskInfo") or {}).get("taskId") or ""),
                    )

            if not chunk_node_id:
                create_args = build_video_node_args(
                    model_id=model_id,
                    prompt=prompt,
                    resolution=resolution,
                    ratio=ratio,
                    duration=duration,
                    project_id=project_id,
                    node_name=chunk_node_name,
                    ref_node_keys=ref_node_keys,
                    ref_kinds=payload.get("ref_kinds"),
                    enable_sound=enable_sound,
                    count=chunk_count,
                    enable_portrait_check=enable_portrait_check,
                )
                try:
                    created = await run_libtv_cli(create_args, cwd=work_dir, expect_json=True, timeout_sec=60.0)
                except RetryableTransportError as exc:
                    if any(tok in str(exc).lower() for tok in ("exist", "duplicate", "已存在", "重名", "唯一")):
                        # Before creating a renamed node, check if the colliding cloud node is already done or running!
                        col_state, col_nid, col_detail = await find_existing_cloud_video_node(
                            project_id,
                            work_dir,
                            node_name=chunk_node_name,
                            allow_any_video_in_project=single_job_work_dir and len(chunks) == 1,
                        )
                        if col_state == "done" and col_nid and col_detail is not None:
                            chunk_node_id = col_nid
                            run_res = col_detail
                            created = {}
                        elif col_state == "running" and col_nid:
                            chunk_node_id = col_nid
                            _, run_res = await _poll_existing_libtv_node(
                                chunk_node_id,
                                project_id,
                                work_dir,
                                timeout_sec=recovery_timeout,
                                submitted=True,
                            )
                            created = {}
                        else:
                            retry_args = list(create_args)
                            retry_args[2] = f"{chunk_node_name}-{uuid.uuid4().hex[:4]}"
                            created = await run_libtv_cli(retry_args, cwd=work_dir, expect_json=True, timeout_sec=60.0)
                    else:
                        raise
                if not chunk_node_id:
                    if (payload.get("replace_missing_once") is True and requested_count == 1
                            and ckpt_file and not dest_path.exists() and not matched_ckpt_file):
                        replacement_args = create_args
                    chunk_node_id = str(created.get("newNodeKey") or "")
                    if not chunk_node_id:
                        raise RetryableTransportError(f"LibTV 第 {c_idx}/{len(chunks)} 批未返回有效视频节点 ID")
                    _write_ckpt(
                        ckpt_file,
                        {
                            "project_id": project_id,
                            "node_id": chunk_node_id,
                            "model_id": model_id,
                            "job_id": job_id,
                            "submitted": False,
                            "updated_at": time.time(),
                        },
                    )
            node_ids.append(chunk_node_id)

            if run_res is None and not cloud_completed:
                if payload.get("ref_kinds"):
                    detail = await run_libtv_cli(
                        ["node", chunk_node_id, "-p", project_id], cwd=work_dir, timeout_sec=30.0,
                    )
                    try:
                        check_mixed_inputs(
                            detail["data"]["params"], prompt, ref_node_keys, payload["ref_kinds"],
                        )
                    except Exception:
                        if not submitted:
                            _clear_ckpt(ckpt_file)
                            if matched_ckpt_file is not None and matched_ckpt_file != ckpt_file:
                                _clear_ckpt(matched_ckpt_file)
                        raise
                _write_ckpt(
                    ckpt_file,
                    {
                        "project_id": project_id,
                        "node_id": chunk_node_id,
                        "model_id": model_id,
                        "job_id": job_id,
                        "submitted": True,
                        "updated_at": time.time(),
                    },
                )
                run_res = await _submit_video(
                    chunk_node_id, project_id, work_dir, chunk_count, ckpt_file, replacement_args, recovery_timeout,
                )
            run_res = run_res or {}
            task_info = (run_res.get("data") or {}).get("taskInfo") or {}
            chunk_task_id = str(run_res.get("taskId") or task_info.get("taskId") or saved_task_id)
            if chunk_task_id:
                task_ids.append(chunk_task_id)
            status_val = run_res.get("status")
            if status_val is None:
                status_val = task_info.get("status")
            if str(status_val) in {"3", "4", "6"}:
                _clear_ckpt(ckpt_file)
                if matched_ckpt_file is not None and matched_ckpt_file != ckpt_file:
                    _clear_ckpt(matched_ckpt_file)
                reason = str(task_info.get("failedReason") or "").strip() or (
                    await fetch_libtv_node_failure_reason(chunk_node_id, project_id, work_dir)
                )
                if reason:
                    raise NonRetryableTransportError(f"LibTV {spec['name']} 生成失败：{reason}")
                if str(status_val) == "4":
                    raise NonRetryableTransportError("LibTV 云端生成超时，已停止等待，未自动重新生成。")
                if str(status_val) == "6":
                    raise NonRetryableTransportError("LibTV 节点已停止且未返回成片，请在画布核对任务和积分明细。")
                raise RetryableTransportError(f"LibTV 第 {c_idx}/{len(chunks)} 批远端任务生成失败（status=3）")

            if cloud_completed or str(status_val) == "2" or str(task_info.get("status")) == "2":
                _write_ckpt(
                    ckpt_file,
                    {
                        "project_id": project_id,
                        "node_id": chunk_node_id,
                        "model_id": model_id,
                        "job_id": job_id,
                        "task_id": chunk_task_id,
                        "submitted": True,
                        "cloud_completed": True,
                        "updated_at": time.time(),
                    },
                )
            downloaded_videos.extend(await _download_libtv_video_node(chunk_node_id, project_id, work_dir))

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        saved_paths: list[str] = []
        for idx, src_video in enumerate(downloaded_videos, start=1):
            target_path = (
                dest_path
                if idx == 1
                else dest_path.with_name(f"{dest_path.stem}_{idx:02d}{dest_path.suffix}")
            )
            tmp_path = target_path.with_suffix(target_path.suffix + ".partial")
            shutil.copy2(src_video, tmp_path)
            os.replace(tmp_path, target_path)
            saved_paths.append(str(target_path))
        for ckpt_f in chunk_ckpts:
            _clear_ckpt(ckpt_f)

        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "output_path": saved_paths[0],
                "output_paths": saved_paths,
                "project_id": project_id,
                "node_id": node_ids[0],
                "node_ids": node_ids,
                "task_id": task_ids[0] if task_ids else "",
                "task_ids": task_ids,
                "model_id": model_id,
                "requested_count": requested_count,
                "generated_count": len(saved_paths),
                "chunks": chunks,
            },
            artifact_uri=saved_paths[0],
        )


def build_providers() -> list[BaseProvider]:
    return [LibTvCliProvider()]
