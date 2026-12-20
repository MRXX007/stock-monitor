"""事件引擎（纯计算，无 I/O / 无 Qt）：重磅消息/事件层，优先级高于其它所有层。

硬规则：
  - 消息出现 ≠ 买点；只做风险警报 / 降频 / 观察，不产生主动买入。
  - 风险类（黑天鹅/监管/ST/减持/暴雷）→ 禁止加仓，提示减仓或暂停做T。
  - 政策/行业利好 → 先检查高开/涨停/放量兑现，不追高；只提示回踩或同板块未启动。
  - 传闻 → 仅观察。
  - 事件必须记录发布时间、来源、可信度、关联标的/板块、是否已定价，防未来函数。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

# 事件分类
RISK = "risk"           # 黑天鹅/监管/ST/减持/暴雷
POLICY = "policy"       # 政策/行业利好
RUMOR = "rumor"         # 传闻
NEUTRAL = "neutral"

# 定价状态三态
PRICED = "priced"       # 已定价（高开/涨停/放量已兑现）
UNPRICED = "unpriced"   # 未定价
PENDING = "pending"     # 待确认

# 公告细分类型（业绩/减持/立案/中标/合同等），用于映射个股/板块与动作
ANNOUNCEMENT_TYPES: Dict[str, Tuple[str, ...]] = {
    "业绩": ("业绩预增", "业绩预减", "业绩快报", "年报", "季报", "中报", "净利润"),
    "减持": ("减持", "清仓减持", "股东减持", "大宗减持"),
    "立案": ("立案", "立案调查", "被调查", "稽查"),
    "中标": ("中标", "中选", "中标公告", "project中标"),
    "合同": ("合同", "框架协议", "重大合同", "战略合作"),
}

# 分类关键词（透明可审计）
KEYWORDS: Dict[str, Tuple[str, ...]] = {
    RISK: ("黑天鹅", "立案", "调查", "退市", "ST", "减持", "暴雷", "业绩巨亏",
           "财务造假", "监管处罚", "稽查", "冻结", "质押爆仓", "重大诉讼"),
    POLICY: ("降准", "降息", "减税", "补贴", "政策利好", "产业规划", "专项债",
             "行业振兴", "准入放开", "采购招标", "中标", "合同", "中标公告"),
    RUMOR: ("传闻", "据传", "网传", "消息称", "疑似", "或将", "有望"),
}


def classify_announcement(title: str) -> str:
    """公告细分类型映射（业绩/减持/立案/中标/合同）；无匹配返回空串。"""
    text = str(title or "")
    for atype, kws in ANNOUNCEMENT_TYPES.items():
        if any(k in text for k in kws):
            return atype
    return ""


def detect_version(title: str) -> str:
    """检测事件版本：升级/辟谣/落地/原始。用于去重时保留不同版本。"""
    text = str(title or "")
    for vkind, kws in VERSION_KEYWORDS.items():
        if any(k in text for k in kws):
            return vkind
    return "original"

# 可信度按来源分级（1-5）
SOURCE_CREDIBILITY = {
    "证监会": 5, "交易所": 5, "央行": 5, "国务院": 5, "财政部": 5,
    "公司公告": 5, "东财公告": 5, "官方": 5,
    "证券时报": 4, "上证报": 4, "财联社": 4, "新华社": 4,
    "东财快讯": 3, "新浪财经": 3, "自媒体": 1, "未知": 1,
}


@dataclass
class MarketEvent:
    event_id: str
    publish_ts: float          # 发布时间（Unix），用于对齐防未来函数
    title: str
    source: str
    category: str = NEUTRAL
    credibility: int = 1       # 1-5
    related: List[str] = field(default_factory=list)   # 关联股票/板块
    priced_in: bool = False    # 是否已定价（高开/涨停/放量后为 True）
    announcement_type: str = ""  # 业绩/减持/立案/中标/合同
    priced_state: str = PENDING  # 已定价/未定价/待确认
    collected_ts: float = 0.0    # 采集时间（publish_ts 缺失时兜底）
    version_kind: str = "original"  # original / upgrade / refute / landed / clarify
    note: str = ""

    def effective_ts(self) -> float:
        """事件对齐时间：优先发布时间，采集时间仅兜底。"""
        return float(self.publish_ts or 0) or float(self.collected_ts or 0)


# 版本升级关键词：即使同标题同窗口也保留（升级/辟谣/落地/澄清版本）
VERSION_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "upgrade": ("升级", "确认", "正式", "获批", "落地实施"),
    "refute": ("辟谣", "澄清", "不实", "否认", "撤回"),
    "landed": ("落地", "签约", "已完成", "实施完毕"),
}


def classify_event(title: str, source: str = "未知") -> Tuple[str, int]:
    """返回 (分类, 可信度)。传闻优先判定，避免被利好关键词覆盖。"""
    text = str(title or "")
    if any(k in text for k in KEYWORDS[RUMOR]):
        return RUMOR, min(2, SOURCE_CREDIBILITY.get(str(source), 1))
    for cat in (RISK, POLICY):
        if any(k in text for k in KEYWORDS[cat]):
            return cat, SOURCE_CREDIBILITY.get(str(source), 1)
    return NEUTRAL, SOURCE_CREDIBILITY.get(str(source), 1)


@dataclass
class EventAction:
    event_id: str
    priority: int              # 1 最高
    action: str                # block_add / reduce / pause_t / watch / no_chase
    title: str
    reason: str
    message: str               # 面向用户的提示（无买卖字样）
    applies_to: List[str] = field(default_factory=list)
    announcement_type: str = ""
    priced_state: str = ""
    version_kind: str = "original"
    effective_ts: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id, "priority": self.priority,
            "action": self.action, "title": self.title,
            "reason": self.reason, "message": self.message,
            "applies_to": list(self.applies_to),
            "announcement_type": self.announcement_type,
            "priced_state": self.priced_state,
            "version_kind": self.version_kind,
            "effective_ts": self.effective_ts,
            "disclaimer": "事件提示，不构成投资建议",
        }


class EventEngine:
    """事件仲裁器：输出对其它层的约束，优先级最高。"""

    def __init__(self, min_credibility: int = 3, delay_buffer_sec: float = 0.0):
        self.min_credibility = min_credibility
        self.delay_buffer_sec = max(0.0, float(delay_buffer_sec))  # 防未来函数缓冲
        self._events: Dict[str, MarketEvent] = {}

    def ingest(self, event: MarketEvent) -> MarketEvent:
        """录入事件并自动补全分类/可信度/公告类型。"""
        cat, cred = classify_event(event.title, event.source)
        event.category = cat
        event.credibility = max(event.credibility, cred)
        if not event.announcement_type:
            event.announcement_type = classify_announcement(event.title)
        self._events[event.event_id] = event
        return event

    def mark_priced_in(self, event_id: str, high_open_pct: float = 0.0,
                       volume_ratio: float = 1.0, limit_up: bool = False) -> bool:
        """检查高开/涨停/放量兑现：已定价则不再提示机会。"""
        e = self._events.get(event_id)
        if not e:
            return False
        if limit_up or high_open_pct >= 3.0 or volume_ratio >= 2.0:
            e.priced_in = True
            e.priced_state = PRICED
        else:
            e.priced_state = UNPRICED
        return e.priced_in

    def evaluate(self, event_id: str, as_of_ts: float) -> List[EventAction]:
        """事件→约束动作。发布时间+缓冲晚于 as_of 的事件不参与（防未来函数）。

        时间对齐用 effective_ts()：优先 publish_ts，缺失时用 collected_ts 兜底。
        delay_buffer_sec 为延迟缓冲，进一步防止卡在发布瞬间的未来函数。
        """
        e = self._events.get(event_id)
        if not e or e.effective_ts() + self.delay_buffer_sec > as_of_ts:
            return []
        if e.credibility < self.min_credibility:
            return []
        out: List[EventAction] = []
        if e.category == RISK:
            out.append(EventAction(
                event_id, 1, "block_add", "风险事件警报",
                f"分类={e.category} 可信度={e.credibility}",
                "风险事件：禁止加仓、暂停做T；提示按仓位纪律降低敞口或转入观察；"
                "不抄底、不摊平；具体决策请独立判断",
                list(e.related),
            ))
        elif e.category == POLICY:
            if e.priced_in:
                out.append(EventAction(
                    event_id, 2, "no_chase", "利好可能已兑现",
                    f"定价状态={e.priced_state}；高开/涨停/放量已反映预期",
                    "利好已被定价：不追高；观察回踩或同板块未启动标的，不直接追入",
                    list(e.related),
                ))
            else:
                # 操作级提示（非自动信号）：看竞价量/看是否一字板/等回踩/加入候选池
                state_note = ("待确认" if e.priced_state == PENDING else "未定价")
                out.append(EventAction(
                    event_id, 3, "watch", "政策/行业事件观察",
                    f"分类={e.category} 可信度={e.credibility} 定价状态={state_note}"
                    + (f" 公告类型={e.announcement_type}" if e.announcement_type else ""),
                    "消息出现不等于机会：观察竞价量、看是否一字板、等回踩确认；"
                    "可加入候选池跟踪；不追高；纪律提示非交易信号",
                    list(e.related),
                ))
        elif e.category == RUMOR:
            out.append(EventAction(
                event_id, 4, "watch", "传闻仅观察",
                "可信度低，未经证实",
                "传闻类消息仅作观察，不据此调整仓位",
                list(e.related),
            ))
        for a in out:
            a.announcement_type = e.announcement_type
            a.priced_state = e.priced_state
            a.version_kind = e.version_kind
            a.effective_ts = e.effective_ts()
        return out

    def evaluate_all(self, as_of_ts: float) -> List[EventAction]:
        acts = [a for eid in self._events for a in self.evaluate(eid, as_of_ts)]
        acts.sort(key=lambda a: a.priority)
        return acts

    # ---------- 降噪与优先级（v2）----------
    def ingest_dedup(self, event: MarketEvent, window_sec: int = 300) -> Tuple[MarketEvent, bool]:
        """降噪录入：同源同标题同版本在窗口内视为重复；返回 (事件, 是否新增)。

        - 300秒去重保留不同版本：升级/辟谣/落地/澄清即使同标题也保留。
        - 传闻类可信度封顶 2，不因来源升级为可操作事件。
        - publish_ts 缺失时用 collected_ts 兜底。
        """
        cat, cred = classify_event(event.title, event.source)
        if cat == RUMOR:
            cred = min(2, cred)
        vkind = detect_version(event.title)
        event.version_kind = vkind
        eff = event.effective_ts()
        for existing in self._events.values():
            same_window = abs(existing.effective_ts() - eff) <= window_sec
            if (existing.source == event.source and existing.title == event.title
                    and same_window and existing.version_kind == vkind):
                return existing, False  # 同版本重复，丢弃
        event.category = cat
        event.credibility = max(event.credibility, cred)
        self._events[event.event_id] = event
        return event, True

    def deduplicate(self) -> int:
        """批量去重：同源同标题仅保留最早一条，返回移除数量。"""
        keep: Dict[Tuple[str, str], MarketEvent] = {}
        removed = 0
        for eid, ev in sorted(self._events.items(), key=lambda kv: kv[1].publish_ts):
            key = (ev.source, ev.title)
            if key in keep:
                del self._events[eid]
                removed += 1
            else:
                keep[key] = ev
        return removed

    @staticmethod
    def action_table() -> List[Dict[str, Any]]:
        """事件分级动作表（透明可审计，供 UI 与文档展示）。

        硬约束：任何类别都不产生"买入"类动作；冲突时风控优先。
        """
        return [
            {"category": RISK, "priority": 1, "allow": ["提示减仓/观察", "暂停做T", "禁止加仓"],
             "deny": ["抄底", "加仓", "做T"], "note": "最高优先级，覆盖其它层"},
            {"category": POLICY, "priority": 2, "allow": ["进观察池", "候选过滤", "回踩/同板块未启动提示"],
             "deny": ["追高", "一字板追入", "直接生成可操作提示"],
             "note": "先检查高开/竞价量/板块联动/一字板判断是否已定价"},
            {"category": RUMOR, "priority": 4, "allow": ["仅观察"],
             "deny": ["调整仓位", "做T", "进候选池"], "note": "可信度封顶2，不升级为可操作"},
            {"category": NEUTRAL, "priority": 5, "allow": ["仅记录"],
             "deny": ["任何仓位动作"], "note": "无动作"},
        ]

    @staticmethod
    def ensure_no_buy(message: str) -> bool:
        """硬校验：提示文案不得含主动买入/追高字样。"""
        banned = ("买入", "买点", "加仓买入", "追高买入", "必涨", "满仓干")
        return not any(w in str(message) for w in banned)

    def status(self) -> Dict[str, Any]:
        return {
            "events": len(self._events),
            "by_category": {c: sum(1 for e in self._events.values() if e.category == c)
                            for c in (RISK, POLICY, RUMOR, NEUTRAL)},
            "priced_in": sum(1 for e in self._events.values() if e.priced_in),
            "action_table": self.action_table(),
        }
