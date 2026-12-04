from __future__ import annotations

import logging
from typing import Any

from .config import get_settings
from .llm import LLMError, chat_json

logger = logging.getLogger("weishu.story")

STORY_SYSTEM = """你是今日头条/抖音「亲情怀旧图文微故事」编剧。
目标：写出让人忍不住在评论区接自己经历的短故事，而不是讲道理。

硬性规则：
1. 口语、有画面、像真人回忆；适度虚构可以，但要像真事。
2. 结构必须带钩子（优先用「双时间线」）：
   - 现在：一件不合时宜/好笑/心酸的小事（买水果、深夜分享、叫醒家人…）
   - 闪回：童年同源记忆（同一动作换道具/场景）
   - 收束：身份对调后，用「未说尽的想象」收尾，不要下结论
3. 禁止鸡汤说教：不要写「要珍惜父母」「父爱如山」「感恩」「别等失去才…」「其实爱一直都在」等总结句；不要口号、金句排比、心灵鸡汤收尾。
4. 结尾必须留想象空间（硬性）：
   - 停在具体感官/画面上，让读者自己补全「后来怎样」「我也有过…」
   - 可用轻飘的未完成感：忽然想起、好像又听见、那味道还在、门口的灯还亮着…
   - 不要把情感解释满，不要道德答案，不要强行提问说教（少用「你呢？」「你会懂吗？」）
   - 目标：评论区愿意续写自己的想象与记忆
5. 平台友好：不涉政、不猎奇虐待、不贩卖极端苦难；温暖、克制、可转发。
6. 只输出 JSON，不要 Markdown。

JSON 字段：
{
  "title": "悬念感标题，20字内，忌鸡汤词",
  "story": "完整故事正文，400～900字，分段用\\n\\n；最后一段必须留白可想象",
  "topics": ["话题1", "话题2", "话题3"],
  "hook": "一句话说明评论区可能被勾起的共鸣点（给编辑看，不要写进正文）",
  "ending_image": "结尾留给读者想象的那一帧画面（一句，勿说教）"
}
"""

SPLIT_SYSTEM = """你是图文分镜编剧。把已审定的故事拆成手机轮播卡：版式是「上字下图」。
字由后期压在上方；图只要干净画面，禁止在图里画字幕条/对话框/任何文字。

画风目标（对齐爆款怀旧绘本卡）：手绘绘本水彩、轻排线、Q版简笔人物、两颊腮红；
近景情绪镜头、主体占画面大半；暖土黄/米绿生活色 + 夜景深蓝天空柔月光；像乡村院落回忆，不像精致二次元。

要求：
1. 卡片数量在给定上下限之间（含），一般 12～18 张。
2. characters：一条定妆串，全组复用。必须写清每人：称呼｜年龄段｜发型发色｜脸型体型｜上衣颜色款式｜裤子/裙子｜标志道具。
   - 人物统一「绘本简笔」：圆脸、点眼、明显腮红；童年角色可略Q版。
   - 当代「父亲」默认中年（约 45～55），短发微白即可，禁止白发苍苍、驼背老翁。
   - 「我」若成年：青年～三十多；童年闪回另写小孩定妆，两套写清，勿混用。
   - 例：父亲｜约50｜短寸微白｜圆脸腮红｜旧蓝夹克灰裤；成年儿子｜约28｜短黑发｜灰T恤；童年我｜约8｜黑发微翘｜圆脸腮红｜白背心短裤。
3. caption：1～2 句旁白（极少 3 句），口语、具体、有情绪；像回忆口述，不要长段落。
   - 禁止鸡汤说教口号；前几镜抛日常异常；中段可闪回。
   - 最后 1～2 镜只留感官余韵，不解释含义。
4. image_prompt（出图成败关键，必须「绘本卡粒度」）：
   每条用中文写满下面五段，用逗号连成一句，禁止空泛词（温馨/感人/好看/氛围感/亲情）：
   (A) 谁：定妆缩写 + 圆脸腮红（童年可写白背心等家常衣）
   (B) 一个主动作与姿态：如躺竹床双手垫脑后仰望、侧脸低机位、门口探头
   (C) 空间构图：近景为主，主体占画面大半；前景一物（竹床/草席/门槛）+ 背景一角（土砖墙/门洞/院篱）
   (D) 光与色：主光清楚（夏夜月光、门缝暖黄、手机冷光）；夜空深蓝+弯月，日景暖土黄米绿
   (E) 材质锚点：绘本水彩轻排线、柔和阴影；道具≤3；画面内不要文字/字幕条
   - 必须匹配 caption 空间（说院里就画院里，勿改成精装客厅合影）。
   - 禁止二次元精致大眼、油润厚涂、写实摄影、3D、赛博霓虹。
   - 末镜优先空镜/背影/静物（竹床、夜空、门缝光）。
   - 反例（禁止）：「小男孩在院子里很温馨」
   - 正例：「童年男孩黑发微翘圆脸腮红白背心，低机位侧脸躺在院中竹床上双手垫脑后仰望夜空，竹床纹理占画面下半，左侧土砖墙与门洞，右侧草坡篱笆，深蓝夜空一弯黄月，水彩绘本轻排线柔光，竖构图无
5. 穿插 2～4 张静物/空镜（竹床、院门、果摊、甘蔗、老屋门缝暖光、全黑手机屏等）。
6. 只输出 JSON：
{
  "characters": "…",
  "cards": [
    {"index": 1, "caption": "...", "image_prompt": "..."}
  ]
}
"""


async def generate_story(inspiration: str) -> dict[str, Any]:
    data = await chat_json(
        system=STORY_SYSTEM,
        user=f"用户灵感：\n{inspiration.strip()}",
        purpose="story",
    )
    title = str(data.get("title") or "").strip()
    story = str(data.get("story") or "").strip()
    topics = data.get("topics") or []
    if not isinstance(topics, list):
        topics = []
    topics = [str(t).strip() for t in topics if str(t).strip()][:6]
    if not title or not story:
        raise LLMError("故事生成结果缺少 title/story")
    return {
        "title": title,
        "story": story,
        "topics": topics,
        "hook": str(data.get("hook") or "").strip(),
        "ending_image": str(data.get("ending_image") or "").strip(),
    }


_EMPTY_SCENE_WORDS = ("温馨", "感人", "好看", "氛围感", "亲情满满", "岁月静好", "充满爱")


def _scene_needs_enrich(scene: str) -> bool:
    s = (scene or "").strip()
    if len(s) < 48:
        return True
    return any(w in s for w in _EMPTY_SCENE_WORDS)


async def _enrich_thin_scenes(characters: str, cards: list[dict]) -> list[dict]:
    """对过短/空泛的 image_prompt 二次加细，不动 caption。"""
    thin_idx = [i for i, c in enumerate(cards) if _scene_needs_enrich(str(c.get("scene_prompt") or ""))]
    if not thin_idx:
        return cards
    payload = [
        {
            "index": cards[i]["index"],
            "caption": cards[i]["caption"],
            "image_prompt": cards[i].get("scene_prompt") or "",
        }
        for i in thin_idx
    ]
    try:
        data = await chat_json(
            system=(
                "你是出图提示词精修器。只改 image_prompt，对齐手绘绘本怀旧卡粒度。"
                "每条必须含：谁(圆脸腮红定妆缩写)+一个主动作姿态+近景构图(主体大半)+主光冷暖色+水彩轻排线。"
                "禁止温馨/感人/好看/氛围感等空词；禁止画面内文字/字幕条；中文一句，60～140字。"
                "只输出 JSON：{\"cards\":[{\"index\":1,\"image_prompt\":\"...\"}]}"
            ),
            user=(
                f"人物定妆：{characters or '保持故事人物一致'}\n"
                f"待精修（{len(payload)}条）：\n{payload}"
            ),
            purpose="prompt_enrich",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("scene enrich skipped: %s", exc)
        return cards

    by_index: dict[int, str] = {}
    for item in data.get("cards") or []:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        prompt = str(item.get("image_prompt") or "").strip()
        if prompt:
            by_index[idx] = prompt

    for i in thin_idx:
        idx = int(cards[i]["index"])
        new_scene = by_index.get(idx, "").strip()
        if not new_scene:
            continue
        old = str(cards[i].get("scene_prompt") or "")
        # 精修后仍空泛则仅在更长时采用
        if _scene_needs_enrich(new_scene) and len(new_scene) <= len(old):
            continue
        cards[i]["scene_prompt"] = new_scene
        cards[i]["image_prompt"] = (
            f"{characters}。{new_scene}" if characters else new_scene
        )
    return cards


async def split_story_to_cards(title: str, story: str) -> tuple[str, list[dict]]:
    settings = get_settings()
    lo, hi = settings.card_min, settings.card_max
    data = await chat_json(
        system=SPLIT_SYSTEM,
        user=(
            f"卡片数量请控制在 {lo}～{hi} 张。\n"
            f"上字下图：caption 短、有钩子、不说教。\n"
            f"每条 image_prompt 必须写满：谁(腮红)+一个动作+近景构图+光色+绘本水彩；"
            f"禁止温馨/感人等空词；禁止图内字幕；长度大约 60～140 字。\n"
            f"标题：{title}\n\n故事：\n{story}"
        ),
        purpose="split",
    )
    characters = str(data.get("characters") or "").strip()
    raw = data.get("cards") or []
    if not isinstance(raw, list) or not raw:
        raise LLMError("分镜结果为空")

    cards: list[dict] = []
    for item in raw[:hi]:
        if not isinstance(item, dict):
            continue
        caption = str(item.get("caption") or "").strip()
        prompt = str(item.get("image_prompt") or "").strip()
        if not caption:
            continue
        scene = prompt or f"与旁白相关的极简生活场景，彩铅排线大留白：{caption[:40]}"
        full_prompt = f"{characters}。{scene}" if characters else scene
        cards.append(
            {
                "index": len(cards) + 1,
                "caption": caption,
                "image_prompt": full_prompt,
                "scene_prompt": scene,
                "image_url": None,
                "status": "text_ready",
            }
        )
    if len(cards) < lo:
        logger.warning("cards below min: got=%s min=%s", len(cards), lo)
    if not cards:
        raise LLMError("未能解析出有效分镜")
    if not characters:
        characters = str(cards[0].get("image_prompt") or "")[:120]
    cards = await _enrich_thin_scenes(characters, cards)
    return characters, cards
