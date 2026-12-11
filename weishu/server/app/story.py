from __future__ import annotations

import logging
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

STORY_SYSTEM = """你是今日头条/抖音「亲情怀旧图文微故事」编剧。
目标：写出让人忍不住在评论区接自己经历的短故事，而不是讲道理。

硬性规则：
1. 口语、有画面、像真人经历；适度虚构可以，但要像真事。
2. 结构必须带钩子（单线叙事即可，不要为了怀旧硬插「小时候」闪回）：
   - 开场：一件不合时宜/好笑/心酸的具体小事（物件+反常动作/异常时刻）
   - 推进：把怎么回事说清，情绪克制，靠细节不靠说教
   - 收束：停在未说尽的画面/物件上，用共鸣疑问句收尾，不要下结论
   - 可选：若素材本身含回忆可写，但禁止为凑结构强行童年对比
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
  "story": "完整故事正文，400～900字，分段用\\n\\n；单线叙事即可，勿强行童年闪回；最后一段须含共鸣疑问句（带？）",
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
正例：门口的**暖灯**还亮着。你家那盏，还**亮着**吗？
只输出 JSON：{"caption":"..."}
"""

CAPTION_OPEN_REWRITE_SYSTEM = """你是图文首卡旁白编辑。只改写第 1 张 caption，使它成为强冲击开场。
硬性：1 句（偶可 2 句）；直接抛具体物件+反常动作/异常时刻；口语短句。
禁止软开场（那是/记得/有一天/平常的夜晚/时光…）；禁止鸡汤。
关键词：用 **词** 包住 1～3 处物件/动作，勿整句加粗。
正例：凌晨一点，我妈往我包里塞切好的**水果**。
反例：那是一个平常的夜晚。
只输出 JSON：{"caption":"..."}
"""

SPLIT_SYSTEM = """你是图文分镜编剧。把已审定的故事拆成手机轮播卡：版式是「上字下图」。
字由后期压在上方；图只要干净画面，禁止在图里画字幕条/对话框/任何文字。

画风由出图系统固定注入「怀旧手绘绘本」中文风格层，你不要在 image_prompt 里再写画风/技法/禁止二次元等套话。
你只写：人物定妆 + 每镜的具体场景与动作情绪（中文）。

要求：
1. 卡片数量（硬性）：必须正好等于给定张数（默认 12）；不要多也不要少。
2. characters：一条定妆串，全组复用。必须写清每人：称呼｜年龄段｜发型发色｜脸型体型｜上衣颜色款式｜裤子/裙子｜标志道具。
   - 当代「父亲」默认中年（约 45～55），短发微白即可，禁止白发苍苍、驼背老翁。
   - 「我」若成年：定妆称呼统一用「成年我」（勿写成年儿子）。故事若出现儿时「我」才另写「童年我」，勿为闪回硬凑。
   - 例：父亲｜约50｜短寸微白｜圆脸｜旧蓝夹克灰裤；成年我｜约28｜短黑发｜灰T恤。
   - 分镜「本镜仅出现」里的称呼必须与 characters 定妆称呼一致（可用别名：爸爸=父亲，但优先写定妆原名）。
3. caption：1～2 句旁白（极少 3 句），口语、具体、有情绪；像当面口述，不要长段落。
   - 禁止鸡汤说教口号。
   - 第 1 张（硬性）：抛日常异常/事故钩子（物件+反常动作），字少冲击大；禁止开场抒情或环境描写。
     正例：「凌晨一点，我妈往我包里塞切好的**水果**。」；反例：「那是一个平常的夜晚。」
   - 第 2～3 张把「怎么回事」说清；中段按故事推进即可，勿强行童年闪回；倒数第二张可只留感官余韵。
   - 关键词标红（硬性）：每张用 **词** 包住 2～4 处「具体物件/动作/感官词」（如 **切洋葱**、**创可贴**、**铁皮盒**）；
     只包词不包整句；勿滥用；无物件时可标关键动词短语（如 **还留着**）。后期压字会暗红+下划线。
   - 最后一张 caption（硬性）：须以共鸣疑问句收尾（带「？」），问具体物件/画面，勾评论区续写；
     正例：「门口的**灯**还亮着。你家那盏，还**亮着**吗？」；
     反例：「你呢？」「你会懂吗？」「请珍惜父母」。
4. image_prompt（只写场景内容，中文一句，约 40～100 字）：
   必须写清：谁（必须用定妆称呼）+ 一个主动作姿态 + 具体地点与关键道具 + 光线时间（清晨/傍晚/室内灯等）。
   - 句首用「本镜仅出现：A」或「本镜仅出现：A、B」点名出场者；称呼与 characters 一致；未点名者本镜不要出现。
   - 构图（硬性）：有人物时必须写「中近景胸像」或「半身特写」，人物头肩贴近镜头、占画面大半；禁止「远景/全景/全身站在远处」。
   - 必须匹配 caption 空间（说公司就画办公室/工位，说柜子就画柜橱，勿改成无关精装客厅）。
   - 道具必须跟 caption 一致（硬性）：caption 写「切好的水果」则袋内须是切开的水果块，禁止画成整包饼干/零食袋；
     caption 里 **标红词** 对应物件须在画面中清晰可见，勿偷换道具。
   - 道具≤3；末镜可空镜/背影/静物（静物写「本镜仅出现：无人物」+「物件特写」）。
   - 禁止空词：温馨/感人/好看/氛围感/亲情满满。
   - 禁止写画风技法词（水彩/排线/二次元等）——画风由系统另加。
   - 正例：「本镜仅出现：妈妈、童年我。中近景胸像，妈妈把透明袋里切开的水果塞进童年我书包，玄关门廊灯」
5. 穿插 1～2 张静物/空镜特写（铁皮盒、柜顶、门缝暖光等，物件须来自故事）；人物镜为主。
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


_SOFT_OPENERS = (
    "那是",
    "记得",
    "有一天",
    "曾经",
    "很多年前",
    "时光",
    "岁月",
    "温暖的",
    "平常的",
)


def validate_opening_caption(text: str) -> list[str]:
    """首卡：要有具体物件/动作冲击，禁止软开场。"""
    from .compose import strip_caption_marks

    issues: list[str] = []
    t = strip_caption_marks(text or "").strip()
    if not t:
        issues.append("缺少首卡旁白")
        return issues
    if any(t.startswith(s) for s in _SOFT_OPENERS):
        issues.append("首卡勿软开场（那是/记得/有一天…），直接抛异常物件或动作")
    if not any(w in t for w in _CONCRETE_HOOK_WORDS) and not re.search(
        r"(塞|切|滑|响|翻|递|装|亮|冷|疼|哭|跪|蹲)", t
    ):
        issues.append("首卡宜含具体物件或反常动作")
    return issues


def validate_closeup_scene(scene: str, *, allow_still: bool = False) -> list[str]:
    """人物镜须点名胜近景；静物镜可豁免。"""
    s = (scene or "").strip()
    issues: list[str] = []
    if not s:
        return ["缺少场景描述"]
    still = ("无人物" in s) or ("静物" in s) or ("空镜" in s) or allow_still
    if re.search(r"(远景|全景|全身站|站在远处|大场面|航拍)", s):
        issues.append("场景禁止远景/全景/远处全身")
    if still:
        return issues
    if not re.search(r"(中近景|近景|胸像|半身|特写|贴近)", s):
        issues.append("人物镜须写明中近景胸像/半身特写")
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


FREEFORM_INSPIRATION = "（模型自由发挥）"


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
    insp = (inspiration or "").strip()
    insp_line = (
        f"来源说明：{insp}\n"
        if insp and insp != FREEFORM_INSPIRATION
        else "来源：模型自由成稿（无用户灵感）。\n"
    )
    data = await chat_json(
        system=TITLE_REWRITE_SYSTEM,
        user=(
            f"原标题不合格：{bad_title}\n"
            f"原因：{'；'.join(issues)}\n"
            f"{insp_line}"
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


async def _rewrite_opening_caption(
    title: str,
    story: str,
    old_caption: str,
    issues: list[str],
) -> str:
    data = await chat_json(
        system=CAPTION_OPEN_REWRITE_SYSTEM,
        user=(
            f"原首卡旁白不合格：{old_caption}\n"
            f"原因：{'；'.join(issues)}\n"
            f"标题：{title}\n"
            f"故事开头（供提炼事故钩子，勿复述全文）：\n{story[:600]}"
        ),
        purpose="caption_open",
    )
    return str(data.get("caption") or "").strip()


def _story_user_prompt(inspiration: str, *, freeform: bool, retry_hint: str = "") -> str:
    """有灵感则顺着灵感写；随机/自由发挥则直接让模型成稿，不经过写死由头。"""
    insp = (inspiration or "").strip()
    if freeform or not insp or insp == FREEFORM_INSPIRATION:
        return (
            "请直接写一篇符合上述规则的亲情图文微故事。"
            "不要依赖外部灵感句，也不要套用固定由头模板；"
            "自行选定具体人物关系、物件与异常时刻，单线叙事推进；"
            "题材尽量新鲜，避免千篇一律的「小时候对比」。"
            f"{retry_hint}"
        )
    return f"用户灵感：\n{insp}{retry_hint}"


async def generate_story(
    inspiration: str = "",
    *,
    freeform: bool = False,
) -> dict[str, Any]:
    """生成故事；标题/钩子硬验收，整篇最多 3 次，标题可再单改 1 次。

    freeform=True（随机一篇）：不写死灵感列表，由模型直接成稿。
    """
    inspiration = (inspiration or "").strip()
    freeform = bool(freeform) or not inspiration or inspiration == FREEFORM_INSPIRATION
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
            user=_story_user_prompt(inspiration, freeform=freeform, retry_hint=retry_hint),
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


def _parse_split_cards(raw: object, characters: str, *, hi: int) -> list[dict]:
    cards: list[dict] = []
    if not isinstance(raw, list):
        return cards
    for item in raw[:hi]:
        if not isinstance(item, dict):
            continue
        caption = str(item.get("caption") or "").strip()
        prompt = str(item.get("image_prompt") or "").strip()
        if not caption:
            continue
        scene = prompt or f"与旁白相关的极简生活场景，彩铅排线大留白：{caption[:40]}"
        scene = _ensure_closeup_scene(scene)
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
    return cards


_CLOSEUP_PHRASE = (
    "中近景胸像特写，镜头极近，头与双肩撑满画面，人物占比六成以上，看不见双腿与全身"
)


def _ensure_closeup_scene(scene: str) -> str:
    """人物镜强制写入强中近景；静物镜改为物件特写。"""
    s = (scene or "").strip()
    # 清掉远景/全身类词（含「全身站在厨房」等变体）
    s = re.sub(
        r"(远景|全景|大场面|航拍|广角|俯视|"
        r"全身站在[^，。、；\s]{0,8}|"
        r"全身站立|站在画面中央|站在远处|"
        r"小人在画面|人物很小)[，,、]?",
        "",
        s,
    )
    s = re.sub(r"(看见双腿|露出双腿|到脚|到鞋)[，,、]?", "", s)
    s = re.sub(r"[，,]{2,}", "，", s)
    s = re.sub(r"\s+", " ", s).strip(" ，,")
    if not s:
        return _CLOSEUP_PHRASE
    still = ("无人物" in s) or ("静物" in s) or ("空镜" in s)
    if still:
        if not re.search(r"(特写|近景)", s):
            if "。" in s:
                a, b = s.split("。", 1)
                return f"{a}。物件特写占满画面，{b}"
            return f"物件特写占满画面，{s}"
        return s
    # 已有弱近景词也升级成强表述，避免模型当装饰忽略
    s = re.sub(
        r"(中近景胸像特写|中近景胸像|中近景|近景胸像|半身特写|近景|胸像|特写|贴近|"
        r"镜头极近|头与双肩撑满画面|人物占比六成以上|看不见双腿与全身)[，,、]?",
        "",
        s,
    )
    s = re.sub(r"[，,]{2,}", "，", s).strip(" ，,")
    if "。" in s:
        a, b = s.split("。", 1)
        b = b.strip(" ，,")
        return f"{a}。{_CLOSEUP_PHRASE}" + (f"，{b}" if b else "")
    return f"{_CLOSEUP_PHRASE}，{s}" if s else _CLOSEUP_PHRASE


def _split_count_hint(lo: int, hi: int) -> str:
    if lo == hi:
        return f"必须正好 {lo} 张，一张不能多一张不能少"
    return f"必须在 {lo}～{hi} 张之间（含）"


async def split_story_to_cards(title: str, story: str) -> tuple[str, list[dict]]:
    settings = get_settings()
    lo, hi = settings.card_min, settings.card_max
    count_hint = _split_count_hint(lo, hi)
    data = await chat_json(
        system=SPLIT_SYSTEM,
        user=(
            f"卡片数量：{count_hint}。\n"
            f"第1张 caption 直接抛异常物件/动作；最后一张必须带「？」共鸣疑问句。\n"
            f"人物镜 image_prompt 必须含「中近景胸像」或「半身特写」，禁止远景小人。\n"
            f"上字下图：caption 短、有钩子、不说教；关键词用 **词** 标出。\n"
            f"每条 image_prompt 只写场景：谁+动作+地点道具+光线；不要写画风技法；"
            f"禁止温馨/感人等空词；禁止图内字幕；长度大约 40～100 字。\n"
            f"标题：{title}\n\n故事：\n{story}"
        ),
        purpose="split",
    )
    characters = str(data.get("characters") or "").strip()
    cards = _parse_split_cards(data.get("cards"), characters, hi=hi)
    if not cards:
        raise LLMError("分镜结果为空")

    need_retry = len(cards) < lo or (lo == hi and len(cards) != lo)
    if need_retry:
        logger.warning("cards count retry: got=%s want=%s-%s", len(cards), lo, hi)
        data2 = await chat_json(
            system=SPLIT_SYSTEM,
            user=(
                f"上次拆出 {len(cards)} 张，不合格。{count_hint}。\n"
                f"第1张直接抛异常钩子；末张「？」共鸣问；人物镜必须中近景胸像。\n"
                f"标题：{title}\n\n故事：\n{story}"
            ),
            purpose="split",
        )
        characters = str(data2.get("characters") or characters or "").strip()
        cards = _parse_split_cards(data2.get("cards"), characters, hi=hi)
        if len(cards) < lo:
            raise LLMError(f"分镜数量不足：得到 {len(cards)} 张，至少需要 {lo} 张")
        if lo == hi and len(cards) != lo:
            # 多了则截到目标张数（保留首卡与尽量靠后的末卡结构：截尾前把末卡疑问挪到新末位）
            if len(cards) > lo:
                last = cards[-1]
                head = cards[: lo - 1]
                cards = head + [last]
                for i, c in enumerate(cards, start=1):
                    c["index"] = i
            else:
                raise LLMError(f"分镜数量不对：得到 {len(cards)} 张，需要正好 {lo} 张")

    if not characters or "｜" not in characters and "|" not in characters:
        raise LLMError("人物定妆串缺失或格式不对（需含称呼｜年龄｜外观）")
    cards = await _enrich_thin_scenes(characters, cards)
    for c in cards:
        scene = _ensure_closeup_scene(str(c.get("scene_prompt") or ""))
        c["scene_prompt"] = scene
        c["image_prompt"] = f"{characters}。{scene}" if characters else scene

    missing_cast = [
        int(c["index"])
        for c in cards
        if not _has_cast_prefix(str(c.get("scene_prompt") or ""))
    ]
    if missing_cast:
        logger.warning("cards still missing cast prefix after enrich: %s", missing_cast[:8])

    # 首卡旁白：软开场硬验收，失败则单改一次
    open_cap = str(cards[0].get("caption") or "")
    open_issues = validate_opening_caption(open_cap)
    if open_issues:
        logger.warning("opening caption reject: %s | %s", open_issues, open_cap[:40])
        try:
            new_open = await _rewrite_opening_caption(title, story, open_cap, open_issues)
            if new_open and not validate_opening_caption(new_open):
                cards[0]["caption"] = new_open
                logger.info("opening caption rewrite ok: %s", new_open[:40])
            else:
                still = validate_opening_caption(new_open or open_cap)
                raise LLMError("首卡旁白未过冲击开场验收：" + "；".join(still[:4]))
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise LLMError(f"首卡旁白改写失败：{exc}") from exc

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
