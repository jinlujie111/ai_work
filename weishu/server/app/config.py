from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT / ".env"
DATA_DIR = ROOT / "data"
WORKS_DIR = DATA_DIR / "works"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_host: str = "0.0.0.0"
    app_port: int = 7104
    app_env: str = "dev"
    cors_origins: str = "*"

    weishu_token: str = "change-me-weishu-token"

    # deepseek / qwen / minimax —— 故事与分镜用；出图仍走 IMAGE_PROVIDER=wanx
    llm_provider: str = "minimax"
    llm_model: str = ""
    llm_temperature: float = 0.7
    llm_max_tokens: int = 4096
    llm_timeout: int = 90

    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_model: str = "deepseek-chat"

    qwen_api_key: str = ""
    qwen_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    qwen_model: str = "qwen-plus"

    # MiniMax 文本（OpenAI 兼容）；支持 MINIMAX_* 或 MINIMAX_PERSONAL_*
    minimax_api_key: str = ""
    minimax_personal_api_key: str = ""
    minimax_base_url: str = "https://api.minimax.cn/v1"
    minimax_personal_base_url: str = ""
    minimax_model: str = "MiniMax-M2.5"
    minimax_personal_model: str = ""

    image_provider: str = "wanx"
    # 默认 wan2.7-image：组图+参考图，角色更稳；旧款 wanx2.1-t2i-turbo 仍可用
    wanx_model: str = "wan2.7-image"
    # wan2.7 用 1K/2K；旧 wanx 用 1024*1024
    wanx_size: str = "2K"
    dashscope_api_key: str = ""
    dashscope_base_url: str = "https://dashscope.aliyuncs.com/api/v1"
    # sequential | single（wan2.7 默认组图；旧模型自动 single）
    image_mode: str = "sequential"
    sequential_batch_size: int = 12
    image_timeout: int = 360

    image_style_prefix: str = (
        "手绘绘本插画，柔和水彩晕染与轻排线阴影，线稿干净略稚拙，"
        "人物偏Q版简笔：圆脸点眼小鼻、两颊明显腮红，禁止二次元精致大眼、禁止写实摄影、禁止3D，"
        "怀旧生活场景（乡村院落/老屋/家常室内均可），色调偏暖土黄与米绿，夜景配深蓝天空与柔月光，"
        "近景情绪构图，主体占画面大半，空气安静有生活气；画面内不要出现任何文字字幕水印，竖构图，"
    )

    card_min: int = 10
    card_max: int = 18

    database_url: str = ""

    def cors_origin_list(self) -> list[str]:
        raw = (self.cors_origins or "*").strip()
        if raw == "*":
            return ["*"]
        return [x.strip() for x in raw.split(",") if x.strip()]

    def resolve_database_url(self) -> str:
        if self.database_url.strip():
            return self.database_url.strip()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        db_path = (DATA_DIR / "weishu.db").resolve()
        return f"sqlite:///{db_path.as_posix()}"

    def llm_endpoint(self) -> tuple[str, str, str]:
        provider = (self.llm_provider or "minimax").strip().lower()
        if provider in {"minimax", "minimax_personal", "mm"}:
            key = (self.minimax_api_key or self.minimax_personal_api_key).strip()
            # 优先吃 MINIMAX_PERSONAL_*（你当前 .env 写法）
            base = (
                self.minimax_personal_base_url
                or self.minimax_base_url
                or "https://api.minimax.cn/v1"
            ).rstrip("/")
            model = (
                self.llm_model
                or self.minimax_personal_model
                or self.minimax_model
                or "MiniMax-M2.5"
            ).strip()
            return key, f"{base}/chat/completions", model
        if provider in {"qwen", "dashscope", "aliyun"}:
            key = self.qwen_api_key.strip()
            base = self.qwen_base_url.rstrip("/")
            model = (self.llm_model or self.qwen_model).strip()
            return key, f"{base}/chat/completions", model
        key = self.deepseek_api_key.strip()
        base = self.deepseek_base_url.rstrip("/")
        model = (self.llm_model or self.deepseek_model).strip()
        return key, f"{base}/chat/completions", model

    def dashscope_key(self) -> str:
        return (self.dashscope_api_key or self.qwen_api_key or "").strip()

    def validate_startup(self) -> None:
        WORKS_DIR.mkdir(parents=True, exist_ok=True)
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if self.app_env == "prod" and self.weishu_token in {"", "change-me-weishu-token"}:
            raise RuntimeError("prod 环境必须设置强 WEISHU_TOKEN")


@lru_cache
def get_settings() -> Settings:
    return Settings()
