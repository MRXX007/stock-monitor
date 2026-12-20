# 交易时段真实运行验证清单（用户本地执行）

> 本会话（2026-12-21 00:45 周一凌晨）为非交易时段，无法代替做真实多轮验证。
> 请在**工作日交易时段（09:30-11:30 / 13:00-15:00）**按下面步骤运行并回传结果。

## 一、启动（二选一）

**方案A · 脚本自循环（推荐，精确5分钟）**
```bat
cd /d D:\DESKTOP\007\stock-monitor-main
python tools\intraday_collect.py --loop --db market_data.db
```
保持进程运行；收盘后（15:00 后）脚本自动优雅退出。

**方案B · 单次手动（验证一轮链路）**
```bat
python tools\intraday_collect.py --db market_data.db
```

## 二、验证项（逐项记录 PASS/FAIL）

| 项 | 检查方法 | 预期 |
|---|---|---|
| 进程存活 | 任务管理器看 python.exe 持续运行 | 交易时段内不退出 |
| 连续多轮 | `grep loop_cycle intraday_collect.log` | 每5分钟一条，时间戳连续 |
| 日志增长 | 对比启动前后 `intraday_collect.log` 行数 | 随时间增长 |
| 采集成功 | `grep '"success":' intraday_collect.log` | 每轮 success=标的数 |
| 异常重试 | 看日志中 failed/error 是否记录 | 失败留痕，不静默 |
| paper 产出 | 看 `paper.jsonl` 是否有新行 | 有底仓且信号触发时写入 |
| 未触发原因 | 看 `hint_diagnostics.jsonl` 分类分布 | 净边际不足/单边/无底仓/次数上限/断流/信号未触发 |
| 优雅退出 | 收盘后日志 `loop_exit` | 非交易时段自动退出 |

## 三、未触发原因统计（若 paper.jsonl 无新行）

```bat
python - <<'PY'
import json
from collections import Counter
rows=[json.loads(x) for x in open('hint_diagnostics.jsonl',encoding='utf-8') if x.strip()]
print('评估次数',len(rows))
print('分类分布',dict(Counter(r['category'] for r in rows)))
print('触发次数',sum(1 for r in rows if r['enabled']))
PY
```
- 若分类集中在"净边际不足" → 成本控制生效，不放宽准入；
- 若"单边行情"多 → 当日趋势强，做T纪律正确禁用；
- 若"无底仓"多 → 未配置测试底仓（见下），合规默认不提示；
- **任何情况下不为了产出放宽准入或调信号参数**。

## 四、测试底仓配置（仅测试，非真实交易）

在 `config.json` 的 `collection` 段加（**仅测试用虚拟股数，非真实持仓**）：
```json
"base_shares": { "600519.SH": 10000 }
```
> 明确：这是纸面测试配置，不代表真实持仓，不自动下单。

## 五、回传材料

1. `tools/intraday_collect.log`（或项目根目录 `intraday_collect.log`）末尾 50 行
2. `paper.jsonl` 内容（若为空也说明）
3. `hint_diagnostics.jsonl` 分类统计
4. `desktop_acceptance.log` + `desktop_shot.png`（桌面验收）

## 六、红线
本验证仅技术统计与纸面记录，不构成投资建议、不承诺收益或胜率、不自动下单。
做T需有底仓且卖的是已有底仓（T+1）；样本不足30笔不做胜率结论。
