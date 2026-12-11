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
    # Ops 登录账号（对齐 xuexi/ops：用户名 + 密码）
    weishu_username: str = ""
    weishu_password: str = ""
    # 登录下发的会话 Token 有效期（小时）；静态 WEISHU_TOKEN 仍可作脚本备用
    weishu_session_hours: float = 168.0
    # 成片签名 URL 有效期（小时）；短于会话，降低链接泄露窗口
    weishu_media_sign_hours: float = 24.0

    # deepseek / qwen / minimax —— 故事与分镜用；出图仍走 IMAGE_PROVIDER=wanx
    llm_provider: str = "minimax"
    llm_model: str = ""
    llm_temperature: float = 0.7
    # 默认输出额度；MiniMax 等推理模型会把 reasoning 算进额度，过小会 finish_reason=length
    llm_max_tokens: int = 8192
    # 分镜 JSON（多卡 image_prompt）单独抬高，避免被推理挤爆
    llm_split_max_tokens: int = 24576
    llm_timeout: int = 120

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

    # wanx = 阿里云百炼 DashScope；mao88888 = 第三方网关（默认 OpenAI 兼容）
    image_provider: str = "wanx"
    # 默认 wan2.7-image（标准档，非 pro）；见 https://mao88888.com/apidoc#model/wan2.7-image
    wanx_model: str = "wan2.7-image"
    # 产品默认 1080*1350（4:5）。若 wan2.7 网关拒收像素尺寸，可改回 2K
    wanx_size: str = "1080*1350"
    dashscope_api_key: str = ""
    dashscope_base_url: str = "https://dashscope.aliyuncs.com/api/v1"
    # mao88888.com（或同协议聚合站）
    mao88888_api_key: str = ""
    mao88888_base_url: str = "https://mao88888.com/v1"
    # openai = POST /images/generations（默认）；dashscope = 复用百炼 multimodal 路径（渠道支持时）
    mao88888_protocol: str = "openai"
    # 计价档：standard=标准(约0.156) / hd=高质量(约0.39)；默认标准，不用 pro
    mao88888_quality: str = "standard"
    # sequential | single（wan2.7 + DashScope 协议默认组图；OpenAI 协议强制逐张）
    image_mode: str = "sequential"
    sequential_batch_size: int = 12
    image_timeout: int = 360

    # 兼容旧配置名；实际出图风格以 app.prompts 三层中文体系为准
    image_style_prefix: str = ""

    # 抖音图文默认固定 12 张（控完播）；可用 CARD_MIN/CARD_MAX 覆盖
    card_min: int = 12
    card_max: int = 12
    # 卡在 story_generating / cards_generating 超过该分钟数，启动时回收为失败
    generating_stale_minutes: int = 30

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
            # personal 与标准成套优先，避免 key/base 错配
            personal_key = (self.minimax_personal_api_key or "").strip()
            std_key = (self.minimax_api_key or "").strip()
            if personal_key:
                key = personal_key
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
            else:
                key = std_key
                base = (self.minimax_base_url or "https://api.minimax.cn/v1").rstrip("/")
                model = (self.llm_model or self.minimax_model or "MiniMax-M2.5").strip()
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

    def image_provider_name(self) -> str:
        return (self.image_provider or "wanx").strip().lower()

    def uses_mao88888(self) -> bool:
        return self.image_provider_name() in {"mao88888", "mao", "openai_image"}

    def mao88888_protocol_name(self) -> str:
        return (self.mao88888_protocol or "openai").strip().lower()

    def resolve_wanx_model(self) -> str:
        """默认 wan2.7-image；禁止把空配置落成 pro。"""
        model = (self.wanx_model or "wan2.7-image").strip()
        if not model:
            return "wan2.7-image"
        return model

    def resolve_mao88888_quality(self) -> str:
        """
        mao88888 文档按次分「标准 / 高质量」。
        统一成 OpenAI 风格 quality：standard | hd。
        """
        raw = (self.mao88888_quality or "standard").strip().lower()
        if raw in {"", "standard", "std", "normal", "标准", "标清"}:
            return "standard"
        if raw in {"hd", "high", "hq", "高质量", "高清", "premium"}:
            return "hd"
        # 未知值原样下发，便于渠道自定义
        return (self.mao88888_quality or "standard").strip()

    def image_api_key(self) -> str:
        """当前生图渠道可用的 API Key。

        mao88888 只使用 MAO88888_API_KEY，禁止回退到百炼/通义密钥，避免串渠道。
        """
        if self.uses_mao88888():
            return (self.mao88888_api_key or "").strip()
        return self.dashscope_key()

    def image_dashscope_base(self) -> str:
        """百炼 multimodal / 旧 text2image 的 base（含 /api/v1）。"""
        if self.uses_mao88888() and self.mao88888_protocol_name() in {
            "dashscope",
            "wanx",
            "aliyun",
        }:
            raw = (self.mao88888_base_url or "").strip().rstrip("/")
            # 允许填 https://mao88888.com 或 .../v1 或 .../api/v1
            if raw.endswith("/v1"):
                raw = raw[: -len("/v1")]
            if raw.endswith("/api"):
                return f"{raw}/v1"
            if "/api/v1" in raw:
                return raw
            return f"{raw}/api/v1"
        return self.dashscope_base_url.rstrip("/")

    def image_openai_base(self) -> str:
        """OpenAI / media 兼容接口 base（应含且仅含一层 /v1）。"""
        raw = (self.mao88888_base_url or "https://mao88888.com/v1").strip().rstrip("/")
        if raw.endswith("/images"):
            raw = raw[: -len("/images")]
        # https://host/api/v1 → 去掉 /api 再统一补 /v1，避免 /api/v1/v1
        if raw.endswith("/api/v1"):
            raw = raw[: -len("/api/v1")]
        elif raw.endswith("/api"):
            raw = raw[: -len("/api")]
        if raw.endswith("/v1"):
            return raw
        return f"{raw}/v1"

    def resolve_image_mode(self) -> str:
        raw = (self.image_mode or "sequential").strip().lower()
        if raw in {"single", "one", "逐张"}:
            return "single"
        if raw in {"sequential", "seq", "group", "batch", "组图"}:
            return "sequential"
        # 未知值：偏安全走逐张，避免误开组图
        return "single"

    def supports_sequential_images(self) -> bool:
        """组图只在百炼协议 + wan2.7 下启用；mao OpenAI 协议走逐张。"""
        if self.uses_mao88888() and self.mao88888_protocol_name() in {
            "openai",
            "oai",
            "images",
        }:
            return False
        return True

    def validate_startup(self) -> None:
        WORKS_DIR.mkdir(parents=True, exist_ok=True)
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        weak_tokens = {"", "change-me-weishu-token", "jinjinjin218"}
        weak_passwords = {"", "change-me-password", "jinlujie", "123456", "password"}
        if self.app_env == "prod":
            token = (self.weishu_token or "").strip()
            pwd = (self.weishu_password or "").strip()
            if token in weak_tokens or len(token) < 24:
                raise RuntimeError("prod 环境必须设置足够长的随机 WEISHU_TOKEN（≥24）")
            if pwd in weak_passwords or len(pwd) < 12:
                raise RuntimeError("prod 环境必须设置强 WEISHU_PASSWORD（≥12，勿用常见弱口令）")
            if (self.cors_origins or "").strip() == "*":
                raise RuntimeError("prod 环境请将 CORS_ORIGINS 设为具体域名，勿用 *")


@lru_cache
def get_settings() -> Settings:
    return Settings()
