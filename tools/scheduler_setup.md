# 盘中采集 5 分钟调度配置（Windows）

## 落地方案：脚本自循环（`--loop`）

**推荐**：脚本自循环模式，因为自动化工具最小调度粒度为小时级，无法原生每 5 分钟触发。

启动方式（工作日开盘前运行，脚本内部按交易时段自循环）：
```bat
cd /d D:\DESKTOP\007\stock-monitor-main
python tools\intraday_collect.py --loop --db market_data.db
```
- 交易时段内（09:30-11:30 / 13:00-15:00）每 `collection.interval_minutes`（默认5）分钟采集一次；
- 非交易时段自动优雅退出，并写 `intraday_collect.log`（`loop_exit` 事件）；
- 每轮采集写 `loop_cycle` 事件日志：成功/失败标的数；
- Ctrl+C / SIGTERM 优雅退出。

## 备选方案：Windows 任务计划程序（每 5 分钟触发单次）

若更习惯系统级调度，可用任务计划程序每 5 分钟调用单次脚本（脚本自带交易时段判断，非交易时段安全退出）：

1. 打开「任务计划程序」→ 创建基本任务，名称 `stock-monitor-intraday`。
2. 触发器：每天，重复任务间隔 **5 分钟**，持续无限期。
3. 操作：启动程序
   - 程序：`C:\Users\1\.workbuddy\binaries\python\versions\3.13.12\python.exe`（或你的 Python 路径）
   - 参数：`tools\intraday_collect.py --db market_data.db`
   - 起始位置：`D:\DESKTOP\007\stock-monitor-main`
4. 条件：勾选「仅在以下网络可用时」可不选；建议勾选「唤醒计算机」按需。
5. 设置：若任务已在运行 → 「不要启动新实例」（避免重复采集）。

> 注：单次模式非交易时段会快速跳过，每5分钟空跑一次但无副作用（只写一条 skip 日志）。
> 若嫌日志冗余，用推荐的 `--loop` 自循环模式更干净。

## 盘后评估（已挂载 automation）

「stock-monitor 每日盘后自动评估」工作日 16:30 自动运行，无需任务计划程序配置。

## 日志验证

- 盘中：`intraday_collect.log`（loop_cycle / loop_exit / 单次 skip 记录）
- 盘后：`auto_evaluate.log`（降级为提醒必留痕）
- 采集健康：`python tools/collection_report.py --db market_data.db`

> 以上为技术统计配置，不构成投资建议，不承诺收益或胜率，不自动下单。
