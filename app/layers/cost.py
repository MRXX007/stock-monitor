"""做T成本模型（纯计算，无 Qt / 无下单）：按品种区分双边成本，计算净安全边际。

真实口径（v2，按金额动态计算）：
  - 佣金：max(费率×金额, 最低 5 元)，费率默认万2.5，双边计。
  - 印花税：卖出方向 0.05%（5bp），仅股票；ETF 免印花税。
  - 滑点：默认单边万2.5，双边计。
  - 税率基准日：2023-08-28（证券交易印花税减半至 0.05% 生效）。

历史口径（estimate_cost，仅兼容旧测试，实际链路不再使用）：
  - 股票 20bp / ETF 10bp 的固定估算。

硬约束：
  - 成本覆盖检查按品种分开；净边际 = 预计空间 - 双边成本；不满足不触发；
  - 本模块不产生任何交易指令，只输出成本分解与边际。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict

# 真实费率参数（保守默认值）
COMMISSION_RATE = 0.00025      # 佣金费率 万2.5
MIN_COMMISSION = 5.0           # 单笔最低佣金 5 元
STAMP_RATE = 0.0005            # 印花税 0.05%（5bp），仅卖出方向
SLIPPAGE_RATE = 0.00025        # 滑点 单边万2.5
TAX_BASIS_DATE = "2023-08-28"  # 印花税减半至 0.05% 生效日


@dataclass(frozen=True)
class CostBreakdown:
    asset_type: str = "stock"
    commission_bps: float = 0.0
    stamp_bps: float = 0.0
    slippage_bps: float = 0.0
    total_bps: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "asset_type": self.asset_type,
            "commission_bps": round(self.commission_bps, 2),
            "stamp_bps": round(self.stamp_bps, 2),
            "slippage_bps": round(self.slippage_bps, 2),
            "total_bps": round(self.total_bps, 2),
        }


def estimate_cost(asset_type: str = "stock", *, commission_bps: float = 2.5,
                  stamp_bps: float = 10.0, slippage_bps: float = 2.5) -> CostBreakdown:
    """按品种估算双边成本（bp）。

    commission_bps 为单边佣金，双边×2；stamp_bps 仅卖出方向计一次；
    slippage_bps 为单边滑点，双边×2。ETF 免印花税。
    """
    t = str(asset_type or "stock").lower()
    is_etf = t in ("etf", "fund", "指数基金", "lof")
    comm = commission_bps * 2.0
    stamp = 0.0 if is_etf else stamp_bps
    slip = slippage_bps * 2.0
    total = comm + stamp + slip
    return CostBreakdown(
        asset_type="etf" if is_etf else "stock",
        commission_bps=comm, stamp_bps=stamp, slippage_bps=slip, total_bps=total,
    )


@dataclass
class RoundTripCost:
    """按实际金额计算的双边成本（含最低佣金）。"""
    asset_type: str
    amount: float
    commission_yuan: float
    stamp_yuan: float
    slippage_yuan: float
    total_yuan: float
    total_bps: float
    total_pct: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "asset_type": self.asset_type, "amount": round(self.amount, 2),
            "commission_yuan": round(self.commission_yuan, 2),
            "stamp_yuan": round(self.stamp_yuan, 2),
            "slippage_yuan": round(self.slippage_yuan, 2),
            "total_yuan": round(self.total_yuan, 2),
            "total_bps": round(self.total_bps, 2),
            "total_pct": round(self.total_pct, 4),
            "tax_basis_date": TAX_BASIS_DATE,
        }


def calc_round_trip_cost(amount: float, asset_type: str = "stock", *,
                         commission_rate: float = COMMISSION_RATE,
                         min_commission: float = MIN_COMMISSION,
                         stamp_rate: float = STAMP_RATE,
                         slippage_rate: float = SLIPPAGE_RATE) -> RoundTripCost:
    """按金额动态计算双边成本：佣金=max(费率×金额,5元)×2；印花税仅卖出0.05%；ETF免印花税。"""
    a = max(0.0, float(amount or 0))
    t = str(asset_type or "stock").lower()
    is_etf = t in ("etf", "fund", "指数基金", "lof")
    comm = max(commission_rate * a, min_commission) * 2.0 if a > 0 else 0.0
    stamp = 0.0 if is_etf else stamp_rate * a
    slip = slippage_rate * a * 2.0
    total = comm + stamp + slip
    bps = total / a * 10000.0 if a > 0 else 0.0
    return RoundTripCost(
        asset_type="etf" if is_etf else "stock", amount=a,
        commission_yuan=comm, stamp_yuan=stamp, slippage_yuan=slip,
        total_yuan=total, total_bps=bps, total_pct=bps / 100.0,
    )


@dataclass
class CostCheck:
    asset_type: str
    expected_space_pct: float   # 预计空间（%）
    cost_bps: float             # 双边成本（bp）
    cost_pct: float             # 双边成本（%）
    net_margin_pct: float       # 净安全边际（%）= 预计空间 - 成本
    passed: bool                # 是否满足最小净边际
    min_net_margin_pct: float
    detail: str
    amount: float = 0.0
    tax_basis_date: str = TAX_BASIS_DATE

    def to_dict(self) -> Dict[str, Any]:
        return {
            "asset_type": self.asset_type,
            "expected_space_pct": round(self.expected_space_pct, 3),
            "cost_bps": round(self.cost_bps, 2),
            "cost_pct": round(self.cost_pct, 3),
            "net_margin_pct": round(self.net_margin_pct, 3),
            "passed": self.passed,
            "min_net_margin_pct": self.min_net_margin_pct,
            "amount": round(self.amount, 2),
            "tax_basis_date": self.tax_basis_date,
            "detail": self.detail,
        }


def check_net_margin(expected_space_pct: float, asset_type: str = "stock",
                     *, min_net_margin_pct: float = 0.05,
                     commission_bps: float = 2.5, stamp_bps: float = 10.0,
                     slippage_bps: float = 2.5, amount: float = 0.0) -> CostCheck:
    """净边际检查：预计空间 - 双边成本 >= 最小净边际才通过。

    amount>0：用真实动态口径（佣金 max(费率×金额,5元)、印花税卖出5bp、ETF免）；
    amount=0：用旧固定口径（兼容历史测试）。
    """
    if amount and amount > 0:
        rt = calc_round_trip_cost(amount, asset_type)
        cost_pct = rt.total_pct
        cost_bps = rt.total_bps
        atype = rt.asset_type
        detail = (f"预计空间 {expected_space_pct:.2f}% - 本次双边成本 {rt.total_yuan:.2f}元"
                  f"({cost_bps:.1f}bp，佣金含最低5元+印花税5bp+滑点) = 净边际 "
                  f"{expected_space_pct - cost_pct:.2f}%，"
                  f"{'满足' if (expected_space_pct - cost_pct) >= min_net_margin_pct else '不满足'}"
                  f"最小净边际 {min_net_margin_pct:.2f}%；税率基准 {TAX_BASIS_DATE}")
        return CostCheck(
            asset_type=atype, expected_space_pct=float(expected_space_pct),
            cost_bps=cost_bps, cost_pct=cost_pct,
            net_margin_pct=float(expected_space_pct) - cost_pct,
            passed=(float(expected_space_pct) - cost_pct) >= min_net_margin_pct,
            min_net_margin_pct=min_net_margin_pct, detail=detail,
            amount=float(amount), tax_basis_date=TAX_BASIS_DATE,
        )
    bd = estimate_cost(asset_type, commission_bps=commission_bps,
                       stamp_bps=stamp_bps, slippage_bps=slippage_bps)
    cost_pct = bd.total_bps / 100.0  # bp -> %
    net = float(expected_space_pct) - cost_pct
    passed = net >= min_net_margin_pct
    detail = (f"预计空间 {expected_space_pct:.2f}% - 双边成本 {bd.total_bps:.0f}bp"
              f"({cost_pct:.2f}%，佣金+印花税+滑点) = 净边际 {net:.2f}%，"
              f"{'满足' if passed else '不满足'}最小净边际 {min_net_margin_pct:.2f}%")
    return CostCheck(
        asset_type=bd.asset_type, expected_space_pct=float(expected_space_pct),
        cost_bps=bd.total_bps, cost_pct=cost_pct, net_margin_pct=net,
        passed=passed, min_net_margin_pct=min_net_margin_pct, detail=detail,
    )
