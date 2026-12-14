"""提示词覆盖层。代码里的原文是默认值；中台改过的写在 data/prompt_overrides.json。"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from .config import DATA_DIR

OVERRIDES_PATH = DATA_DIR / "prompt_overrides.json"
_lock = threading.Lock()

# 中台展示顺序。default 由调用方传入，避免和 prompts/story 循环引用。
CATALOG: list[dict[str, str]] = [
    {
        "id": "story_system",
        "group": "写故事",
        "title": "故事编剧",
        "hint": "随机生成和按灵感写故事时用。要求节奏紧、有核心冲突，不要写成纯感情。改完从下一篇生效。",
    },
    {
        "id": "title_rewrite",
        "group": "写故事",
        "title": "标题改写",
        "hint": "标题没过钩子验收时，只改标题用这一条。",
    },
    {
        "id": "split_system",
        "group": "拆分镜",
        "title": "分镜编剧",
        "hint": "故事通过后拆成每张图的旁白和场景。景别、远近切换写在这里。",
    },
    {
        "id": "split_user_rules",
        "group": "拆分镜",
        "title": "分镜补充要求",
        "hint": "跟在「卡片数量」后面、故事正文前面。不要写标题和故事，那两段由程序拼上。",
    },
    {
        "id": "caption_open",
        "group": "拆分镜",
        "title": "首卡旁白改写",
        "hint": "第 1 张旁白没过冲击开场时，只改这一张。",
    },
    {
        "id": "caption_end",
        "group": "拆分镜",
        "title": "末卡旁白改写",
        "hint": "最后一张没过共鸣疑问句时，只改这一张。",
    },
    {
        "id": "scene_enrich",
        "group": "拆分镜",
        "title": "场景精修",
        "hint": "场景太短或没写「本镜仅出现」时，补这一遍。",
    },
    {
        "id": "image_style",
        "group": "出图",
        "title": "画风",
        "hint": "每张图都会带上。改画风、笔触、色调写在这里。",
    },
    {
        "id": "image_shot",
        "group": "出图",
        "title": "景别",
        "hint": "有人物的分镜。远景、中景、近景按场景描述走，不要再锁死特写。",
    },
    {
        "id": "image_shot_still",
        "group": "出图",
        "title": "静物景别",
        "hint": "场景里写了无人物、静物或空镜时，用这一条代替上面的景别。",
    },
    {
        "id": "image_cast",
        "group": "出图",
        "title": "出场约束",
        "hint": "限制只画本镜点名的人，并说明定妆图只提供外貌、不决定景别。",
    },
    {
        "id": "image_composition",
        "group": "出图",
        "title": "构图",
        "hint": "画面比例和整体构图。单张如果另存了构图，以那张为准。",
    },
    {
        "id": "image_negative",
        "group": "出图",
        "title": "负面约束",
        "hint": "告诉模型不要画什么。出图接口的 negative_prompt 也用这一条。",
    },
    {
        "id": "lookbook",
        "group": "出图",
        "title": "定妆图",
        "hint": "生成人物定妆设定图。可使用 {count}（人数）和 {characters}（定妆串）。画风和负面约束由程序另接，不必在这里重复。",
    },
]


def _read() -> dict[str, str]:
    if not OVERRIDES_PATH.is_file():
        return {}
    try:
        data = json.loads(OVERRIDES_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, str] = {}
    for key, value in data.items():
        if isinstance(key, str) and isinstance(value, str) and value.strip():
            out[key] = value
    return out


def _write(data: dict[str, str]) -> None:
    OVERRIDES_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = OVERRIDES_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(OVERRIDES_PATH)


def resolve(key: str, default: str) -> str:
    with _lock:
        saved = _read().get(key)
    if saved and saved.strip():
        return saved
    return default


def is_custom(key: str) -> bool:
    with _lock:
        return key in _read()


def save(key: str, text: str) -> None:
    cleaned = (text or "").strip()
    with _lock:
        data = _read()
        if not cleaned:
            data.pop(key, None)
        else:
            data[key] = cleaned
        _write(data)


def reset(key: str) -> None:
    with _lock:
        data = _read()
        data.pop(key, None)
        if data:
            _write(data)
        elif OVERRIDES_PATH.is_file():
            OVERRIDES_PATH.unlink()
