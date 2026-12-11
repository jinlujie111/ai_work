"""微述出图三层中文提示词系统。

最终提示词 =
  固定基础风格
  + 中文画风细节补充
  + 人物外观设定
  + 具体场景描述
  + 人物动作与情绪
  + 构图与画面比例
  + 中文负面提示词

全部中文，禁止在接口层擅自翻译成英文。
"""

from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# 1. 固定基础风格（每次完整传入，不允许模型改写成其他风格）
# ---------------------------------------------------------------------------
BASE_STYLE_PROMPT = """温暖怀旧的日常生活手绘绘本插画，采用日系怀旧儿童绘本的视觉表现方式，具有传统纸质绘本的自然质感。

整体采用彩色铅笔、蜡笔、干性水彩相结合的混合手绘技法，保留明显的人工绘画痕迹和自然的涂色笔触。

画面使用黑色手绘轮廓线，线条自然、不规则，粗细略有变化，带有轻微的稚拙感，不追求机械般的精准和完美。

人物采用简约可爱的绘本造型，五官简单自然，人物比例符合生活常识，表情细腻克制，不夸张，不追求照片级写实。

整体采用低饱和度配色，以米白色、灰蓝色、浅棕色、淡粉色、浅绿色为主要颜色，色彩柔和、温暖、协调。

画面保留轻微的纸张纹理、铅笔线条、蜡笔涂色痕迹和自然叠色效果。背景为米白色纸张纹理质感。

场景以真实普通人的日常生活为基础，画面简洁、自然、有生活气息，避免过度复杂的背景。

整体具有温暖、怀旧、治愈、细腻、朴素的情绪氛围，像一本记录普通人生活和家庭回忆的私人手绘绘本。

画面重点突出人物、动作和情绪，通过日常生活中的细节表达故事。""".strip()

# ---------------------------------------------------------------------------
# 2. 中文画风细节补充（按场景关键词选用）
# ---------------------------------------------------------------------------
DETAIL_LINE = (
    "线条表现：黑色铅笔手绘线条，自然随意，线条不完全平滑，"
    "局部存在轻微断续和粗细变化，保留手工绘制的真实感。"
)
DETAIL_COLOR = (
    "色彩表现：低饱和度的灰蓝色、米白色、浅棕色、淡粉色、浅绿色，"
    "色彩柔和，不使用过于鲜艳的颜色，局部允许出现自然的颜色叠加。"
)
DETAIL_MATERIAL = (
    "材质表现：纸张表面具有轻微颗粒感，能够看见彩色铅笔的排线、"
    "蜡笔的颗粒和水彩的淡淡晕染。"
)
DETAIL_CHARACTER = (
    "人物表现：人物采用儿童绘本式造型，面部简单，五官自然，"
    "头发通过简单的手绘线条表现，服装具有普通家庭日常生活的特点。"
)
DETAIL_BACKGROUND = (
    "背景表现：卧室、厨房、客厅、乡村院子、街道、学校、公司办公区等普通生活场景，"
    "背景适当简化，但保留能够体现故事内容的关键物品。"
)
DETAIL_LIGHT = (
    "光线表现：采用柔和自然的环境光，可以是清晨阳光、傍晚夕阳、夜晚室内灯光，"
    "不使用电影级强烈光影。"
)
DETAIL_MOOD = (
    "情绪表现：通过人物动作、眼神、姿态和环境细节表达温情、怀旧、感动、遗憾、心酸等情绪，"
    "不使用夸张的戏剧化表现。"
)

DETAIL_ALWAYS = [
    DETAIL_LINE,
    DETAIL_COLOR,
    DETAIL_MATERIAL,
    DETAIL_CHARACTER,
    DETAIL_LIGHT,
    DETAIL_MOOD,
]

# 场景关键词 → 额外细节（可叠加）
DETAIL_BY_SCENE: list[tuple[tuple[str, ...], str]] = [
    (
        ("水果", "切好", "果肉", "果块"),
        "道具补充：若出现袋子/手递物，袋内须是切开的水果块（可见果肉），禁止画成整包饼干或密封零食袋。",
    ),
    (
        ("厨房", "柜子", "锅", "灶", "菜", "碗", "饼干", "铁皮盒"),
        "背景补充：家常厨房或柜橱一角，保留柜门、铁皮盒、食品袋等关键道具，背景简化。",
    ),
    (
        ("卧室", "床", "被窝", "枕头", "台灯"),
        "背景补充：朴素卧室一角，床铺或床头柜清晰，背景简化。",
    ),
    (
        ("客厅", "沙发", "电视", "茶几"),
        "背景补充：普通家庭客厅，沙发或茶几等关键物，避免豪华装修。",
    ),
    (
        ("院子", "院门", "竹床", "篱笆", "土砖", "乡村"),
        "背景补充：乡村院子或老屋门前，竹床、院门、篱笆等生活物件点到为止。",
    ),
    (
        ("公司", "办公", "工位", "电脑", "写字楼"),
        "背景补充：普通办公室或工位一角，简洁，不要科技感霓虹。",
    ),
    (
        ("街道", "马路", "公交", "商店", "摊"),
        "背景补充：日常街巷一角，招牌与人群弱化，突出主体。",
    ),
    (
        ("学校", "教室", "操场", "书包"),
        "背景补充：校园日常一角，课桌或操场边缘即可，背景简化。",
    ),
    (
        ("夜", "月光", "灯", "深夜"),
        "光线补充：夜晚柔和灯光或月光，阴影轻，不要强烈戏剧光。",
    ),
    (
        ("晨", "清晨", "早上", "阳光"),
        "光线补充：清晨柔和自然光，温暖但不刺眼。",
    ),
    (
        ("傍晚", "黄昏", "夕阳"),
        "光线补充：傍晚柔和暖光，低饱和，不要电影级逆光大片感。",
    ),
]

# ---------------------------------------------------------------------------
# 3. 中文负面提示词（每次必须传入）
# ---------------------------------------------------------------------------
NEGATIVE_PROMPT = (
    "不要照片写实风格，不要真人摄影效果，不要三维建模，不要3D渲染，不要塑料质感，"
    "不要光滑的数字绘画，不要商业广告插画，不要过度精致的商业美术风格，"
    "不要动漫风格，不要日式赛璐璐动画风格，不要二次元精致大眼，"
    "不要矢量插画，不要扁平化图标风格，不要过度锐化，不要强烈对比光影，"
    "不要高饱和度颜色，不要荧光色，不要金属质感，不要复杂杂乱的背景，"
    "不要过度夸张的人物表情，不要不自然的人体比例，不要畸形的手指，"
    "不要多余肢体，不要重复人物，不要模糊的人物五官，"
    "不要把定妆设定图里的全员都画进本镜，不要无关路人凑热闹，不要未点名角色，"
    "不要远景，不要全景，不要大场面，不要人物很小，不要全身站在画面中央的远摄，"
    "不要大面积留白把人挤到角落，不要航拍俯视，不要广角把人拍得很远，"
    "不要水印，不要Logo，不要乱码，不要错误文字，不要英文文字，"
    "不要画面内出现任何字幕条、对话框或可读文字，"
    "不要把旁白里的切开水果画成饼干袋或整包零食，不要偷换场景关键道具。"
)

# 带定妆/参考图出分镜时追加，抑制「全员 lookbook 塞进单镜」+ 抄全身站姿
CAST_CONTROL_PROMPT = (
    "【出场硬约束】定妆/参考图只提供外貌（五官发型服装年龄），不是群像构图模板，"
    "也不是站姿/景别模板：禁止照搬定妆图的全身并排、禁止把人画得很小。"
    "本镜只画「具体场景描述」里点名出场的人；未点名的角色一律不要画进画面，"
    "也不要擅自增加小孩、同事、路人等凑人数。静物/空镜则不要出现人物。"
    "禁止换脸换装换年龄段；场景文案只改变姿势、表情、环境；景别必须按本镜「中近景胸像」执行。"
)

# 景别锁：放在提示词靠前位置，权重高于长场景描写
CLOSEUP_LOCK_PROMPT = (
    "【景别锁·最高优先级】本镜是手机图文特写卡。"
    "有人物时：必须中近景胸像（胸部以上），镜头极近，头与双肩撑满画面中上部，"
    "人物占比约 60%～80%，背景只留一角环境暗示，禁止看见双腿/全身/大房间。"
    "参考观感：副驾看司机、面对面看对方上半身。静物镜则物件特写占满画面。"
)

COMPOSITION_DEFAULT = (
    "构图与画面比例：竖构图 4:5（约 1080×1350）。"
    "再次强调：人物胸像特写，头肩巨大、贴近镜头；禁止远景全身小人。"
    "静物/空镜物件特写占画面大半。背景简洁弱化，米白纸张纹理底感。"
)


def select_detail_supplements(scene: str = "", action: str = "") -> list[str]:
    blob = f"{scene} {action}"
    details = list(DETAIL_ALWAYS)
    for keys, extra in DETAIL_BY_SCENE:
        if any(k in blob for k in keys):
            details.append(extra)
    # 有人物描述时强调人物细节已在 ALWAYS；静物空镜可弱化人物句但仍保留基础人物约束
    return details


def build_image_prompt(
    *,
    characters: str = "",
    scene: str = "",
    action: str = "",
    mood: str = "",
    composition: str = "",
    include_negative: bool = True,
    max_chars: int = 4800,
) -> dict[str, Any]:
    """组合最终中文提示词，并拆分各层便于前端展示/编辑。"""
    scene = (scene or "").strip()
    action = (action or "").strip()
    mood = (mood or "").strip()
    characters = (characters or "").strip()
    composition = (composition or COMPOSITION_DEFAULT).strip()
    still = bool(
        scene
        and (("无人物" in scene) or ("静物" in scene) or ("空镜" in scene))
    )
    closeup_lock = (
        "【景别锁·最高优先级】本镜为静物/空镜物件特写，主体占画面大半，背景弱化。"
        if still
        else CLOSEUP_LOCK_PROMPT
    )

    # 若旧数据把人物+场景揉在一条 scene 里，仍可工作
    details = select_detail_supplements(scene=scene, action=action or mood)
    detail_text = "\n".join(details)

    # 顺序：风格 → 景别锁（靠前）→ 定妆 → 场景 → 出场 → 动作 → 构图复述 → 负面
    parts: list[str] = [BASE_STYLE_PROMPT, closeup_lock, detail_text]
    if characters:
        parts.append(f"人物外观设定（本故事定妆，须保持一致）：{characters}")
    if scene:
        parts.append(f"具体场景描述：{scene}")
        parts.append(CAST_CONTROL_PROMPT)
    if action or mood:
        am = "；".join(x for x in (action, mood) if x)
        parts.append(f"人物动作与情绪：{am}")
    parts.append(composition)
    if include_negative:
        parts.append(f"负面约束：{NEGATIVE_PROMPT}")

    final = "\n\n".join(parts).strip()
    if len(final) > max_chars:
        # 优先保住风格 + 景别锁 + 场景 + 出场 + 负面
        core = "\n\n".join(
            [
                BASE_STYLE_PROMPT,
                closeup_lock,
                f"人物外观设定：{characters}" if characters else "",
                f"具体场景描述：{scene}" if scene else "",
                CAST_CONTROL_PROMPT if scene else "",
                f"人物动作与情绪：{action or mood}" if (action or mood) else "",
                composition,
                f"负面约束：{NEGATIVE_PROMPT}" if include_negative else "",
            ]
        )
        final = "\n\n".join(p for p in core.split("\n\n") if p).strip()[:max_chars]

    return {
        "base_style": BASE_STYLE_PROMPT,
        "closeup_lock": closeup_lock,
        "detail_supplements": details,
        "detail_text": detail_text,
        "characters": characters,
        "scene": scene,
        "action": action,
        "mood": mood,
        "composition": composition,
        "negative": NEGATIVE_PROMPT if include_negative else "",
        "final_prompt": final,
    }


def build_sequential_prompt(
    *,
    characters: str,
    scenes: list[str],
    max_chars: int = 4800,
) -> dict[str, Any]:
    """组图：共用基础风格/细节/负面，逐张只列场景。"""
    details = select_detail_supplements(scene=" ".join(scenes[:3]))
    detail_text = "\n".join(details)
    lines = [
        BASE_STYLE_PROMPT,
        CLOSEUP_LOCK_PROMPT,
        detail_text,
        f"人物外观设定（全组必须一致）：{characters or '保持主要人物外貌服装年龄一致'}",
        "父亲若出现：中年人，禁止白发苍苍老翁形象。",
        CAST_CONTROL_PROMPT,
        f"请按顺序生成连贯组图共 {len(scenes)} 张，画风完全一致，画面内不要任何文字或字幕。"
        "每张只画该张场景点名的人，勿全员出场；人物镜一律中近景胸像特写。",
        COMPOSITION_DEFAULT,
    ]
    for i, scene in enumerate(scenes, start=1):
        lines.append(f"第{i}张场景：{(scene or '').strip()}")
    lines.append(f"负面约束：{NEGATIVE_PROMPT}")
    final = "\n\n".join(lines).strip()[:max_chars]
    return {
        "base_style": BASE_STYLE_PROMPT,
        "detail_text": detail_text,
        "characters": characters,
        "negative": NEGATIVE_PROMPT,
        "final_prompt": final,
        "scene_count": len(scenes),
    }


def default_templates() -> dict[str, Any]:
    return {
        "base_style": {"enabled": True, "text": BASE_STYLE_PROMPT},
        "detail_supplements": {
            "enabled": True,
            "always": DETAIL_ALWAYS,
            "by_scene": [
                {"keys": list(keys), "text": text} for keys, text in DETAIL_BY_SCENE
            ],
        },
        "negative": {"enabled": True, "text": NEGATIVE_PROMPT},
        "composition_default": COMPOSITION_DEFAULT,
        "image_params": {
            "width": 1080,
            "height": 1350,
            "ratio": "4:5",
            "format": "PNG",
            "style": "怀旧手绘绘本",
            "color": "低饱和度",
            "background": "米白色纸张纹理",
        },
    }
