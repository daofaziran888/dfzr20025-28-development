"""运行配置：端口、跨域、运行环境。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class Settings:
    app_name: str = "矿产资源开采审批调度服务"
    env: str = "local"
    port: int = 8000
    allowed_origins: list[str] = field(
        default_factory=lambda: [
            "http://127.0.0.1:5173",
            "http://localhost:5173",
        ]
    )
    page_size_default: int = 20
    page_size_max: int = 200


settings = Settings()


def current_date() -> date:
    """业务当前日期：默认取运行环境的基准日，可用 WORKBENCH_DATE 覆盖（测试用）。"""
    raw = os.environ.get("WORKBENCH_DATE", "2026-12-07")
    return date.fromisoformat(raw[:10])
