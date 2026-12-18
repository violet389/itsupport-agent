"""Conservative, inspectable routing. Avoid assigning a mixed clause to one service."""

import re
from dataclasses import dataclass

from toolbox import KB

MARKERS = {
    "printer": r"打印|卡纸|复印机",
    "projector": r"投影|投屏|HDMI|AirPlay|大屏",
    "network": r"断网|Wi-?Fi|无线网|办公网|无法上网|连不上网",
    "audio": r"声音|话筒|音频|耳机|麦克风",
    "software": r"Visio|Excel|Office|软件申请|申请软件|安装软件|许可证",
}
# Require a device or task AND an associated symptom. Generic words like
# 'queue', 'meeting' or 'application' alone are poor routing evidence.
CUES = [
    (
        "projector",
        r"外接屏|显示器|幕布|视频线",
        r"没画面|不亮|黑|无信号|没反应|不显示|一片空白|什么[也都]没(?:有|显示)|看不到画面",
        "HDMI 无信号",
    ),
    (
        "projector",
        r"镜像|隔空播放|接收器",
        r"列表|找不到|搜不到|看不到|连不上",
        "无线投屏 搜不到",
    ),
    ("printer", r"文件|文档|一体机|复印", r"队列|没出纸|不出纸|脱机|卡纸", "打印队列"),
    ("network", r"网页|上网|热点|公司网", r"掉线|打不开|失败|连不上|断开", "无法上网"),
    ("audio", r"通话|开会|会议|语音|说话", r"听不见|收不到|听不清|没声", "麦克风 声音"),
    (
        "software",
        r"程序|工具|办公套件|应用",
        r"安装|装个|开通|使用权|授权",
        "申请办公软件",
    ),
]


@dataclass(frozen=True)
class Evidence:
    topic: str | None
    method: str
    cosine: float | None = None
    margin: float | None = None


MODE = re.compile(
    r"(?P<cable>有线连接|HDMI|视频线|投影线)|无线投屏|无线投影|隔空播放|AirPlay", re.I
)


def projection(text):
    """Resolve only asserted modes. A negated mode does not imply its opposite."""
    modes = set()
    mentions = list(MODE.finditer(text))
    for match in mentions:
        prefix = text[: match.start()].rstrip()
        if re.search(
            r"(?:并非|不是|不用|没用|没有用|没有连接|没有接|没接|未接|不走|不通过|不用的是|没插|未使用|排除)(?:的?是|用|通过|在用|的)?$",
            prefix,
        ):
            continue
        modes.add("AV-01" if match["cable"] else "AV-02")
    return len(mentions), next(iter(modes)) if len(modes) == 1 else None


def hints(text):
    return [
        (topic, hint)
        for topic, task, symptom, hint in CUES
        if re.search(task, text) and re.search(symptom, text)
    ]


def semantic_vote(hits):
    if not hits:
        return Evidence(None, "uncertain")
    best = hits[0]
    value = best.get("cosine", 0)
    runner = max(
        (h.get("cosine", 0) for h in hits if h["topic"] != best["topic"]), default=0
    )
    gap = round(value - runner, 4)
    if value >= 0.56 and gap >= 0.05:
        return Evidence(best["topic"], "semantic", cosine=value, margin=gap)
    return Evidence(None, "uncertain", cosine=value, margin=gap)


def classify(text, *, guarded=True):
    direct = {t for t, p in MARKERS.items() if re.search(p, text, re.I)}
    pairs = hints(text)
    possible = direct | {t for t, _ in pairs}
    # Business processes share vocabulary with IT queues. Ask for clarification
    # rather than deriving a service purely from embedding similarity.
    if guarded:
        if re.search(r"网络(?:故障|报修|异常|中断|不通)", text):
            possible.add("network")
        if not direct and re.search(r"审批|差旅|报销|年假|薪资|考勤|采购单|付款", text):
            return Evidence(None, "uncertain")
    if len(possible) > 1:
        return Evidence(None, "conflict")
    if possible:
        return Evidence(next(iter(possible)), "keyword" if direct else "symptom")
    if KB.semantic:
        result = semantic_vote(KB.topic_similarities(text))
        # Generic requests for approvals resemble the software-licensing guide.
        if result.topic == "software" and not re.search(
            "软件|应用|程序|工具|套件|客户端", text
        ):
            return Evidence(None, "uncertain", result.cosine, result.margin)
        return result
    return Evidence(None, "uncertain")
