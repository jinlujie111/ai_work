from __future__ import annotations

import logging
import random
import re
from typing import Any

from .config import get_settings
from .llm import LLMError, chat_json


logger = logging.getLogger("weishu.story")

# 标题/正文鸡汤禁词（命中即验收失败）
_SOUP_WORDS = (
    "珍惜父母",
    "父爱如山",
    "母爱如水",
    "感恩",
    "别等失去",
    "其实爱一直都在",
    "家是温暖的港湾",
    "陪伴是最长情",
    "岁月静好",
    "孝顺",
    "多陪陪",
    "要珍惜",
    "人间值得",
)

# 标题钩子信号：对比/反转/异常时刻/半截悬念（满足 ≥1）
_TITLE_HOOK_MARKERS = (
    "却",
    "才发现",
    "原来",
    "没想到",
    "半夜",
    "凌晨",
    "突然",
    "竟然",
    "偏偏",
    "居然",
    "以为",
    "第一次",
    "最后一次",
    "再也",
    "还在",
    "替我",
    "喊醒",
    "叫醒",
    "偷偷",
    "差点",
    "反过来",
    "？",
    "?",
    "…",
    "...",
)

_TIMELINE_MARKERS = (
    "小时候",
    "那年",
    "那时",
    "童年",
    "记得",
    "如今",
    "现在",
    "后来",
    "那天",
    "以前",
    "长大",
    "当年",
    "那会儿",
    "昨天",
    "今晚",
    "昨夜",
    "清晨",
)

STORY_SYSTEM = """你是今日头条/抖音「亲情怀旧图文微故事」编剧。
目标：写出让人忍不住在评论区接自己经历的短故事，而不是讲道理。

硬性规则：
1. 口语、有画面、像真人回忆；适度虚构可以，但要像真事。
2. 结构必须带钩子（优先用「双时间线」）：
   - 现在：一件不合时宜/好笑/心酸的小事（买水果、深夜分享、叫醒家人…）
   - 闪回：童年同源记忆（同一动作换道具/场景）
   - 收束：身份对调后，用「未说尽的想象」收尾，不要下结论
3. 标题必须是发布钩子（硬性，会程序验收）：
   - 20字以内；必须含具体物件/动作或异常时刻，让人想点开
   - 至少带一种钩子信号：反转（却/原来/没想到）、异常时间（半夜/凌晨）、半截悬念（…/？）、身份错位
   - 禁止鸡汤抽象标题与禁词：珍惜父母、父爱如山、感恩、别等失去、其实爱一直都在、岁月静好…
   - 正例：半夜被老爸的水果电话叫醒；买水果时忽然想起铁皮盒；他把我喊醒，像很多年前
   - 反例：父爱如山；要珍惜父母；温暖的家；一份迟到的理解
4. 禁止鸡汤说教：不要写上述禁词；不要口号、金句排比。
5. 结尾必须「画面留白 + 共鸣疑问句」（硬性，会程序验收）：
   - 最后一段停在具体感官/物件上，并以带「？」的短问句收束，方便评论区接自己的经历
   - 问物件/画面/记忆，勿问道德：正例「你家那盏灯，还亮着吗？」「铁皮盒里，你放的是什么？」
   - 禁止说教问：你呢？你会懂吗？请珍惜…是不是该多回家…
   - 不要把情感解释满，不要给道德答案
6. 平台友好：不涉政、不猎奇虐待、不贩卖极端苦难；温暖、克制、可转发。
7. 只输出 JSON，不要 Markdown。

JSON 字段：
{
  "title": "带钩子的悬念标题，20字内，含物件/动作/反转，忌鸡汤词",
  "story": "完整故事正文，400～900字，分段用\\n\\n；必须含现在与过去线索；最后一段须含共鸣疑问句（带？）",
  "topics": ["话题1", "话题2", "话题3"],
  "hook": "一句话说明评论区可能被勾起的共鸣点（必填，给编辑看，不要写进正文）",
  "ending_image": "结尾留给读者想象的那一帧画面（必填一句，勿说教）"
}
"""

TITLE_REWRITE_SYSTEM = """你是头条/抖音图文标题编辑。只改写标题，使它成为强点击钩子。
硬性：20字内；含具体物件或动作或异常时刻；带反转/悬念信号（却/原来/半夜/？/…等）；
禁止鸡汤词（父爱如山、珍惜父母、感恩、别等失去、岁月静好等）。
只输出 JSON：{"title":"..."}
"""

CAPTION_END_REWRITE_SYSTEM = """你是图文末卡旁白编辑。只改写最后一张 caption，使它以共鸣疑问句收尾。
硬性：1～2 句；须含「？」；问具体物件/画面/记忆，方便评论区接自己的经历；
禁止说教问（你呢？你会懂吗？请珍惜…）；禁止鸡汤口号。
关键词：用 **词** 包住 1～3 处具体物件/动作（后期压字暗红标亮），勿整句加粗。
正例：门口的**灯**还亮着。你家那盏，还**亮着**吗？
只输出 JSON：{"caption":"..."}
"""

SPLIT_SYSTEM = """你是图文分镜编剧。把已审定的故事拆成手机轮播卡：版式是「上字下图」。
字由后期压在上方；图只要干净画面，禁止在图里画字幕条/对话框/任何文字。

画风由出图系统固定注入「怀旧手绘绘本」中文风格层，你不要在 image_prompt 里再写画风/技法/禁止二次元等套话。
你只写：人物定妆 + 每镜的具体场景与动作情绪（中文）。

要求：
1. 卡片数量在给定上下限之间（含）；优先 12～14 张，非必要不要顶到上限（输出过长会被截断）。
2. characters：一条定妆串，全组复用。必须写清每人：称呼｜年龄段｜发型发色｜脸型体型｜上衣颜色款式｜裤子/裙子｜标志道具。
   - 当代「父亲」默认中年（约 45～55），短发微白即可，禁止白发苍苍、驼背老翁。
   - 「我」若成年：定妆称呼统一用「成年我」（勿写成年儿子）；童年闪回用「童年我」，两套写清，勿混用。
   - 例：父亲｜约50｜短寸微白｜圆脸｜旧蓝夹克灰裤；成年我｜约28｜短黑发｜灰T恤；童年我｜约8｜黑发微翘｜白背心短裤。
   - 分镜「本镜仅出现」里的称呼必须与 characters 定妆称呼一致（可用别名：爸爸=父亲，但优先写定妆原名）。
3. caption：1～2 句旁白（极少 3 句），口语、具体、有情绪；像回忆口述，不要长段落。
   - 禁止鸡汤说教口号；前几镜抛日常异常；中段可闪回。
   - 关键词标红（硬性）：每张用 **词** 包住 2～4 处「具体物件/动作/感官词」（如 **切洋葱**、**创可贴**、**铁皮盒**）；
     只包词不包整句；勿滥用；无物件时可标关键动词短语（如 **还留着**）。后期压字会暗红+下划线。
   - 最后一张 caption（硬性）：须以共鸣疑问句收尾（带「？」），问具体物件/画面，勾评论区续写；
     正例：「门口的**灯**还亮着。你家那盏，还**亮着**吗？」；
     反例：「你呢？」「你会懂吗？」「请珍惜父母」。倒数第二张可只留感官余韵。
4. image_prompt（只写场景内容，中文一句，约 40～100 字）：
   必须写清：谁（必须用定妆称呼）+ 一个主动作姿态 + 具体地点与关键道具 + 光线时间（清晨/傍晚/室内灯等）。
   - 句首用「本镜仅出现：A」或「本镜仅出现：A、B」点名出场者；称呼与 characters 一致；未点名者本镜不要出现。
   - 必须匹配 caption 空间（说公司就画办公室/工位，说柜子就画柜橱，勿改成无关精装客厅）。
   - 道具≤3；末镜可空镜/背影/静物（静物写「本镜仅出现：无人物」）。
   - 禁止空词：温馨/感人/好看/氛围感/亲情满满。
   - 禁止写画风技法词（水彩/排线/二次元等）——画风由系统另加。
   - 正例：「本镜仅出现：成年我、主管。成年我穿灰T恤坐在工位，主管站在身后轻按肩膀，室内日光灯」
5. 穿插 2～4 张静物/空镜（铁皮盒、柜顶、饼干袋、竹床、院门、门缝暖光等）。
6. 只输出 JSON：
{
  "characters": "…",
  "cards": [
    {"index": 1, "caption": "...", "image_prompt": "..."}
  ]
}
"""


def _find_soup(text: str) -> str | None:
    for w in _SOUP_WORDS:
        if w in (text or ""):
            return w
    return None


_CONCRETE_HOOK_WORDS = (
    "电话",
    "水果",
    "盒子",
    "饼干",
    "柜子",
    "竹床",
    "门口",
    "灯",
    "钥匙",
    "饭盒",
    "拖鞋",
    "闹钟",
    "微信",
    "语音",
    "买",
    "喊",
    "醒",
    "寄",
    "翻",
    "打开",
    "煮",
    "等",
    "拉链",
    "行李",
    "洋葱",
    "指甲",
    "筷子",
    "鞋",
    "粥",
    "压岁钱",
    "甘蔗",
)

_PREACHY_Q = re.compile(r"(你呢\s*[？?]|你会懂吗|请珍惜|一定要陪|是不是该|多回家看看)")


def _title_has_hook_signal(title: str) -> bool:
    t = (title or "").strip()
    if any(m in t for m in _TITLE_HOOK_MARKERS):
        return True
    # 具体物件/动作的弱信号：含常见生活名词或动词叠用
    return sum(1 for c in _CONCRETE_HOOK_WORDS if c in t) >= 2


def validate_resonance_question(text: str, *, label: str = "结尾") -> list[str]:
    """共鸣疑问句：须有？、禁说教问、尽量落到物件/画面。"""
    from .compose import strip_caption_marks

    issues: list[str] = []
    t = strip_caption_marks(text or "").strip()
    if not t:
        issues.append(f"缺少{label}")
        return issues
    if "？" not in t and "?" not in t:
        issues.append(f"{label}须含「？」共鸣疑问句（问物件/画面，勿说教）")
        return issues
    if _PREACHY_Q.search(t):
        issues.append(f"{label}含说教式提问（禁用你呢/你会懂吗/请珍惜等）")
    if not any(w in t for w in _CONCRETE_HOOK_WORDS) and not re.search(
        r"(还|哪|什么|谁).{0,12}[？?]", t
    ):
        issues.append(f"{label}疑问句宜落到具体物件或画面")
    return issues


def validate_story_payload(
    title: str,
    story: str,
    hook: str = "",
    ending_image: str = "",
) -> list[str]:
    """返回未通过项；空列表表示通过。供生成验收与单测。"""
    issues: list[str] = []
    title = (title or "").strip()
    story = (story or "").strip()
    hook = (hook or "").strip()
    ending_image = (ending_image or "").strip()

    if not title:
        issues.append("缺少标题")
    else:
        if len(title) > 20:
            issues.append(f"标题超过20字（{len(title)}）")
        soup = _find_soup(title)
        if soup:
            issues.append(f"标题含鸡汤词「{soup}」")
        if not _title_has_hook_signal(title):
            issues.append("标题缺少钩子信号（反转/异常时刻/悬念/具体物件动作）")

    if not story:
        issues.append("缺少正文")
    else:
        if len(story) < 280:
            issues.append(f"正文过短（{len(story)}字，至少约280）")
        if len(story) > 1200:
            issues.append(f"正文过长（{len(story)}字，建议≤900）")
        soup = _find_soup(story)
        if soup:
            issues.append(f"正文含鸡汤词「{soup}」")
        if not any(m in story for m in _TIMELINE_MARKERS):
            issues.append("正文缺少双时间线线索（现在/过去标记）")
        last = story.split("\n\n")[-1].strip() if story else ""
        last_soup = _find_soup(last)
        if last_soup:
            issues.append(f"结尾段含鸡汤词「{last_soup}」")
        issues.extend(validate_resonance_question(last, label="故事结尾段"))

    if not hook or len(hook) < 6:
        issues.append("缺少可用的 hook（编辑共鸣点）")
    if not ending_image or len(ending_image) < 4:
        issues.append("缺少 ending_image（结尾留白画面）")

    return issues


# 随机一篇时抽一条由头，再交给生成；不是成品故事
RANDOM_SPARKS = (
    "小时候爸深夜带回一截甘蔗，当了爸爸后我才懂那晚",
    "妈妈把剩菜热了三遍，说等我回来再吃",
    "柜顶铁皮盒里只剩两块发潮的饼干",
    "凌晨三点，老爸的语音说水果到了，让我下楼拿",
    "搬家时翻出小学的旧饭盒，盖子还是弯的",
    "下雨天，奶奶把我的布鞋塞进灶膛边烤",
    "爸把电视音量拧到几乎听不见，说怕吵醒我",
    "过年那晚，妈妈把压岁钱又塞回我枕头下",
    "工位上忽然想起小时候竹床的吱呀声",
    "门口的灯一直亮着，像很多年前等我放学",
    "弟弟把我小时候的拖鞋洗了，晾在阳台",
    "菜市场收摊，爸还在挑那袋最便宜的苹果",
    "出差前一晚，妈妈把切好的水果装进我的包",
    "旧闹钟响了，爸已经在厨房把粥熬上",
)


def pick_random_spark() -> str:
    return random.choice(RANDOM_SPARKS)


def normalize_manual_story(
    title: str,
    story: str,
    topics: list[str] | None = None,
) -> dict[str, Any]:
    """手工录入：不走钩子机器验收，只卡住空稿和超长。"""
    story = (story or "").replace("\r\n", "\n").strip()
    if len(story) < 40:
        raise ValueError("故事至少 40 字")
    if len(story) > 4000:
        raise ValueError("故事不超过 4000 字")
    title = (title or "").strip()
    if not title:
        first = story.split("\n", 1)[0].strip()
        title = first[:20] or "未命名"
    if len(title) > 40:
        raise ValueError("标题不超过 40 字")
    clean_topics: list[str] = []
    for raw in topics or []:
        item = str(raw).strip().lstrip("#")
        if not item:
            continue
        clean_topics.append(item[:24])
        if len(clean_topics) >= 6:
            break
    return {
        "title": title,
        "story": story,
        "topics": clean_topics,
        "hook": "手工录入，待人工审核",
    }


def _parse_story_data(data: dict[str, Any]) -> dict[str, Any]:
    title = str(data.get("title") or "").strip()
    story = str(data.get("story") or "").strip()
    topics = data.get("topics") or []
    if not isinstance(topics, list):
        topics = []
    topics = [str(t).strip() for t in topics if str(t).strip()][:6]
    return {
        "title": title,
        "story": story,
        "topics": topics,
        "hook": str(data.get("hook") or "").strip(),
        "ending_image": str(data.get("ending_image") or "").strip(),
    }


async def _rewrite_title_only(inspiration: str, story: str, bad_title: str, issues: list[str]) -> str:
    data = await chat_json(
        system=TITLE_REWRITE_SYSTEM,
        user=(
            f"原标题不合格：{bad_title}\n"
            f"原因：{'；'.join(issues)}\n"
            f"用户灵感：{inspiration.strip()}\n"
            f"故事正文（供提炼钩子，勿改写正文）：\n{story[:1200]}"
        ),
        purpose="story_title",
    )
    return str(data.get("title") or "").strip()


async def _rewrite_last_caption(
    title: str,
    story: str,
    old_caption: str,
    issues: list[str],
) -> str:
    data = await chat_json(
        system=CAPTION_END_REWRITE_SYSTEM,
        user=(
            f"原末卡旁白不合格：{old_caption}\n"
            f"原因：{'；'.join(issues)}\n"
            f"标题：{title}\n"
            f"故事（供提炼物件问句，勿复述全文）：\n{story[:800]}"
        ),
        purpose="caption_end",
    )
    return str(data.get("caption") or "").strip()


async def generate_story(inspiration: str) -> dict[str, Any]:
    """生成故事；标题/钩子硬验收，整篇最多 3 次，标题可再单改 1 次。"""
    inspiration = (inspiration or "").strip()
    last_issues: list[str] = ["未生成"]
    result: dict[str, Any] | None = None

    for attempt in range(1, 4):
        retry_hint = ""
        if attempt > 1 and last_issues:
            retry_hint = (
                f"\n\n【第{attempt}次，上次未过验收】必须修正：\n- "
                + "\n- ".join(last_issues)
                + "\n标题务必带钩子信号；最后一段须含共鸣疑问句（带？）；hook 与 ending_image 必填。"
            )
        data = await chat_json(
            system=STORY_SYSTEM,
            user=f"用户灵感：\n{inspiration}{retry_hint}",
            purpose="story",
        )
        parsed = _parse_story_data(data)
        issues = validate_story_payload(
            parsed["title"],
            parsed["story"],
            parsed["hook"],
            parsed["ending_image"],
        )
        if not issues:
            logger.info("story accepted attempt=%s title=%s", attempt, parsed["title"][:24])
            return parsed
        last_issues = issues
        result = parsed
        logger.warning("story reject attempt=%s issues=%s", attempt, issues)

    # 正文/hook 已可用时，只抢救标题（省一次整篇）
    assert result is not None
    title_only = [
        i
        for i in last_issues
        if i.startswith("标题") or i.startswith("缺少标题")
    ]
    non_title = [i for i in last_issues if i not in title_only]
    if result["story"] and result["hook"] and result["ending_image"] and not non_title:
        try:
            new_title = await _rewrite_title_only(
                inspiration, result["story"], result["title"], title_only or last_issues
            )
            if new_title:
                result["title"] = new_title
            issues = validate_story_payload(
                result["title"],
                result["story"],
                result["hook"],
                result["ending_image"],
            )
            if not issues:
                logger.info("story title rewrite accepted title=%s", result["title"][:24])
                return result
            last_issues = issues
        except Exception as exc:  # noqa: BLE001
            logger.warning("title rewrite failed: %s", exc)

    raise LLMError("故事未过钩子验收：" + "；".join(last_issues[:6]))


_EMPTY_SCENE_WORDS = ("温馨", "感人", "好看", "氛围感", "亲情满满", "岁月静好", "充满爱")


def _scene_needs_enrich(scene: str) -> bool:
    s = (scene or "").strip()
    if len(s) < 48:
        return True
    return any(w in s for w in _EMPTY_SCENE_WORDS)


def _has_cast_prefix(scene: str) -> bool:
    s = (scene or "").strip()
    return bool(re.match(r"^本镜仅出现\s*[:：]", s))


async def _enrich_thin_scenes(characters: str, cards: list[dict]) -> list[dict]:
    """对过短/空泛/缺出场点名的 image_prompt 二次加细，不动 caption。"""
    thin_idx = [
        i
        for i, c in enumerate(cards)
        if _scene_needs_enrich(str(c.get("scene_prompt") or ""))
        or not _has_cast_prefix(str(c.get("scene_prompt") or ""))
    ]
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
                "你是出图场景描述精修器。只改 image_prompt 的场景内容，不要写画风技法词。"
                "每条必须以「本镜仅出现：A」或「本镜仅出现：A、B」或「本镜仅出现：无人物」开头，"
                "再写：谁(定妆缩写)+一个主动作姿态+具体地点道具+光线时间。"
                "禁止温馨/感人/好看/氛围感等空词；禁止画面内文字/字幕条；中文，约40～110字。"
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
            f"上字下图：caption 短、有钩子、不说教；最后一张 caption 必须带「？」共鸣疑问句。\n"
            f"每条 image_prompt 只写场景：谁+动作+地点道具+光线；不要写画风技法；"
            f"禁止温馨/感人等空词；禁止图内字幕；长度大约 40～100 字。\n"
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
    if not cards:
        raise LLMError("未能解析出有效分镜")
    if len(cards) < lo:
        # 再要一次足量分镜；仍不足则失败，避免 4 张也当可发布
        logger.warning("cards below min, retry once: got=%s min=%s", len(cards), lo)
        data2 = await chat_json(
            system=SPLIT_SYSTEM,
            user=(
                f"上次只拆出 {len(cards)} 张，不合格。必须拆出 {lo}～{hi} 张（优先 12～14）。\n"
                f"上字下图：caption 短、有钩子、不说教；最后一张 caption 必须带「？」共鸣疑问句。\n"
                f"每条 image_prompt 只写场景：谁+动作+地点道具+光线；不要写画风技法。\n"
                f"标题：{title}\n\n故事：\n{story}"
            ),
            purpose="split",
        )
        characters = str(data2.get("characters") or characters or "").strip()
        raw2 = data2.get("cards") or []
        cards = []
        if isinstance(raw2, list):
            for item in raw2[:hi]:
                if not isinstance(item, dict):
                    continue
                caption = str(item.get("caption") or "").strip()
                prompt = str(item.get("image_prompt") or "").strip()
                if not caption:
                    continue
                scene = prompt or f"与旁白相关的极简生活场景：{caption[:40]}"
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
            raise LLMError(f"分镜数量不足：得到 {len(cards)} 张，至少需要 {lo} 张")
    if not characters or "｜" not in characters and "|" not in characters:
        raise LLMError("人物定妆串缺失或格式不对（需含称呼｜年龄｜外观）")
    cards = await _enrich_thin_scenes(characters, cards)
    missing_cast = [
        int(c["index"])
        for c in cards
        if not _has_cast_prefix(str(c.get("scene_prompt") or ""))
    ]
    if missing_cast:
        logger.warning("cards still missing cast prefix after enrich: %s", missing_cast[:8])

    # 末卡旁白：共鸣疑问句硬验收，失败则单改一次
    last_cap = str(cards[-1].get("caption") or "")
    end_issues = validate_resonance_question(last_cap, label="末卡旁白")
    if end_issues:
        logger.warning("last caption reject: %s | %s", end_issues, last_cap[:40])
        try:
            new_cap = await _rewrite_last_caption(title, story, last_cap, end_issues)
            if new_cap and not validate_resonance_question(new_cap, label="末卡旁白"):
                cards[-1]["caption"] = new_cap
                logger.info("last caption rewrite ok: %s", new_cap[:40])
            else:
                still = validate_resonance_question(new_cap or last_cap, label="末卡旁白")
                raise LLMError("末卡旁白未过共鸣疑问验收：" + "；".join(still[:4]))
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise LLMError(f"末卡旁白改写失败：{exc}") from exc

    return characters, cards
