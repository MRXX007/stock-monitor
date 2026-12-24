# 学习小助手（stock-monitor）

[![Build Windows EXE](https://github.com/MRXX007/stock-monitor/actions/workflows/build.yml/badge.svg)](https://github.com/MRXX007/stock-monitor/actions/workflows/build.yml)

一个基于 PySide6 的轻量级 A 股盯盘桌面工具：多数据源热备、自选股分组、分时/日 K、热力图、任务栏滚动条、悬浮模式、全局快捷键，以及带反馈闭环的量化买卖点提醒。

> 本项目仅用于技术学习与研究，不构成投资建议。详见文末免责声明。

## 功能概览

- **三模式共存**：窗口模式、悬浮模式、任务栏滚动模式可同时勾选；托盘单击按规则显隐面板，学习模式快捷键统一显隐所有已勾选模式。
- **行情面板**：自选股列表、指数栏、分时图、日 K（滚轮缩放/拖动）、板块热力图、底部要闻滚动条。
- **数据层**：东方财富 / 腾讯 / 同花顺 / 新浪多源热备与测速切换；分时均价使用官方累计均价，异常时按成交额/量重建 VWAP。
- **智能算法 v4**：在 v3 的可解释推荐之上新增**领先预警层**——用价格加速度、放量滞涨、分钟上影线等先于价格转向的特征，在 watch（提前观察）/ trigger（较强领先）两级发布，且价格已跌下来后不再补报顶部风险；确认信号仍保留但确认根数、平滑与间隔均已下调以减少滞后。v3 的交易分钟评估、相对基准收益、真实 IC/IR 与版本化影子策略全部保留。
- **v5 在线学习闭环**：对全部自选股（不依赖提醒开关）采集领先特征样本，写入本地 `samples.db`（保留 90 天）；跟踪 10 个交易分钟后用真实后续价格打标；每 5 分钟做一次增量学习（SGD），样本外 AUC / 准确率退化时自动回滚到历史最佳或禁用模型。这样系统能随运行积累更新，但**不能保证胜率单调上升**。
- **重要说明**：真实数据实测样本外 AUC 低于 0.52，模型默认禁用，领先信号由规则分驱动；端到端模拟中的高 AUC 来自人工构造的可学规律，不代表真实市场。不承诺胜率或收益。
- **电脑端整合**：标题栏「推荐与领先预警」看板集中展示横截面 Top-N 推荐、贴近高低点的 watch/trigger 预警与在线学习状态；统计面板新增真实 IC/IR、分位单调性与回滚提示。原有三模式、自选分组、分时/日 K、热力图、要闻、阈值与异动提醒、托盘与快捷键全部保留。
- **分场景多因子框架**：四大类因子底座（趋势动量/资金流/估值分位代理/情绪波动）、按场景夏普动态权重的打分器（输出 -100~+100 连续分与分档仓位）、独立风控护栏（一票否决）；含成本回测报告年化/夏普/卡玛/回撤/换手/分市场状态。真实数据实测该框架仍无稳定正 alpha（见 DEVELOPMENT_LOG 第 62 轮）。
- **算法体检与纪律引擎**：内置回测/诊断模块，用真实历史数据检验信号的 IC、胜率、盈亏比、期望与最大回撤（实测信号预测力弱，见 DEVELOPMENT_LOG 第 61 轮）；新增纪律引擎，用固定风险预算法、追高拦截、冷静期、连亏熔断、每日交易上限等规则，帮助克服追涨杀跌等常见错误。**信号与规则仅供参考，不构成投资建议**。
- **本地 API 服务（P5）**：可选开启，把行情/推荐/领先预警/反馈/策略版本封装为版本化 REST 接口，桌面端与手机端共用同一份算法结果；带 token 鉴权与限流，仅绑定本机。新增 `/v1/discipline` 查询纪律状态。
- **交互**：长按拖动排序、分组独立增删、同股多组、右键录入/移除任务栏滚动股票、非模态设置/统计/推荐窗口、全局透明度。

## 界面预览

| 主窗口（自选 / 分时 / 热力图） | 设置 |
|---|---|
| ![主窗口](docs/screenshots/01_main.png) | ![设置](docs/screenshots/02_settings.png) |

| 算法提醒与优化统计 | 悬浮模式面板 |
|---|---|
| ![算法统计](docs/screenshots/03_signal_stats.png) | ![悬浮面板](docs/screenshots/04_float_panel.png) |

任务栏滚动模式（嵌入 Windows 任务栏）：

![任务栏滚动](docs/screenshots/05_taskbar_ticker.png)

> 截图为界面演示，行情数据来自公开接口，不构成投资建议。

## 快速开始

环境：Windows 10/11，Python 3.9+。

**Qt 绑定说明**：`app/qt_compat.py` 按优先级依次支持 **PySide6 → PyQt5 → PyQt6**。
- 长期优先 **PySide6**（`requirements.txt` 声明，LGPL，PyInstaller 打包配置按此验证）。
- **PyQt6 为当前开发/验收环境适配**（本机已装 PyQt6 6.12.1，通过枚举别名补丁兼容）。
- 三者 API 有差异（信号/枚举作用域/资源模块位置），如更换绑定请先跑 `QT_QPA_PLATFORM=offscreen python tools/ui_smoke.py` 与 `python -m unittest tests.test_qt_compat`。

```bash
pip install -r requirements.txt
copy config.example.json config.json
python main.py
```

Windows 用户也可直接双击 `run.bat` 启动源码模式。

## 打包 EXE

```bash
python -m PyInstaller build.spec --clean --noconfirm
```

产物为 `dist/学习小助手.exe` + `dist/_internal/`，两者必须保持同目录；打包脚本不会提交到仓库。

### 在线构建（GitHub Actions）

仓库已配置 `.github/workflows/build.yml`：

- 在 Actions 页面手动触发 **Build Windows EXE**，会在 Windows 运行器上安装依赖、执行 PyInstaller，并把 `stock-monitor-win64.zip` 作为 Artifact 提供下载。
- 推送 `v*` 标签（如 `v1.0.0`）时，除 Artifact 外还会把压缩包自动附加到对应 GitHub Release。
- 在线构建无需本地安装 PyInstaller；EXE 未签名，首次运行可能触发 Windows Defender 提示。

## 目录结构

```
main.py                 程序入口
app/
  core/                 配置、主题、数据模型、总线、快捷键、交易日历、策略版本
  data/                 行情数据源与多源热备
  quant/                买卖点算法、领先预警、样本库、增量学习、在线模型、推荐排序、解释、校准、度量、反馈优化、预警引擎
  ui/                   主窗口、图表、悬浮面板、任务栏滚动条、托盘
tests/                  算法层回归测试（标准库 unittest）
tools/profile_cli.py    策略版本启用 / 回滚命令行工具
build.spec              PyInstaller 单目录打包配置
config.example.json     示例配置（复制为 config.json 后使用）
docs/DEVELOPMENT_LOG.md 开发迭代记录
```

## 配置说明

- `config.json` 为本地运行配置，含个人自选股/预警，已在 `.gitignore` 中排除。
- 首次运行请复制 `config.example.json` 为 `config.json`。
- 量化参数位于 `quant` 段：`min_factors`（最少独立因子族数）、`regime_filter`（趋势过滤）、`buy_threshold`/`sell_threshold`、`weights`、`take_profit_pct`/`stop_loss_pct` 等。
- v3 新增：`benchmark`（相对收益基准，默认沪深300）、`market_gate`（弱市买入降权）、`score_ema_alpha`（分数平滑）、`holidays`（交易日历节假日）、`min_amount`/`limit_pct`/`max_recommendations`（推荐过滤与排序）、`apply_optimization_to_config`（默认 false，优化不改写用户配置）。
- 自动优化产物写入 `strategy_profile.json`，默认处于影子状态；用 `python tools/profile_cli.py list` 查看，`activate` 启用，`rollback` 回到基线。
- v4 新增 `leading_enabled`（领先预警总开关）；`confirm_bars=1`、`score_ema_alpha=0.75`、`min_gap_minutes=4` 用于降低确认信号滞后。领先预警经 `leading_signal_detected` 总线事件发布，不生成交易指令。
- v5 新增 `sample_enabled` / `sample_threshold` / `sample_interval_minutes` / `outcome_horizon_minutes` / `outcome_target_pct` / `learn_enabled`。数据文件 `samples.db`、`learner_up_risk.json`、`learner_down_risk.json` 均保存在 EXE 同目录，删除即清空学习状态。
- P5 服务：`service_enabled` / `service_port` / `service_token`。独立启动：`python tools/serve.py --port 8765 --token 你的密钥`；也可在桌面端开启随应用启动。接口：`/health`（免鉴权）、`/v1/state`、`/v1/quotes`、`/v1/recommendations`、`/v1/leading`、`/v1/feedback`、`/v1/profile`、`/v1/notifications`（静默提醒队列）。鉴权头 `X-Auth-Token`，默认仅绑定 127.0.0.1。
- **研究模式**：设置页「刷新与数据」中的「研究模式（显示推荐/信号/回测）」开关对应顶层 `research_mode_enabled`（默认关闭）；开启后标题栏统计按钮可打开研究统计面板，推荐看板附加「研究回测」分区。`research_fixed_params` 控制研究参数是否锁定。这两个键与 `service_*` 顶层键会自动从旧版 `quant` 段提升兼容。
- **推荐与领先预警看板**：标题栏「推荐与领先预警」按钮打开非模态看板，始终展示横截面推荐、领先预警、在线学习状态三段，并附加产品五分区（仓位纪律/波段参考/分时T辅助/事件雷达）；无信号时显示空态而非空白。
- **分时悬浮文字**：跟随全局透明度，拖动标题栏透明度滑块时实时同步（含隐藏状态）。
- **右键菜单透明度**：主菜单与所有二级/三级子菜单均跟随全局透明度（悬浮面板的菜单跟随面板自身透明度）。
- **热力图悬浮文字**：所在窗口失活或被其他软件覆盖时不弹出悬浮文字，避免浮层穿透到别的软件上方。
- **看板关闭方式**：设置、算法统计、技术面参考看板等统一用标题栏右上角「×」关闭，移除了底部的"关闭"按钮；ESC 仍可关闭。
- **技术看板原因/结论**：每条信号明确显示「股票名称（代码）」+「结论」（算法方向判断，红色）+「原因」（触发的技术依据，蓝色）；领先预警会从行情缓存补上股票名称。
- **日内均价**：均价异常时优先用真实成交额/(成交量×100)重建 VWAP；并识别"均价被现价填充"的错误（科创板等接口常见，数量级正常但与真实VWAP明显不同），用真实成交均价重建，避免均价线与价格线重合。
- **图表悬浮**：分时悬浮文字 14px 自动换行；日K/月K等K线悬浮显示开高低收、涨跌幅、量能与成交额。
- **热力图三档切换**：面板顶部「行业 / 概念 / 美股」三档；已取消「自选」档与「＋」添加入口（不再支持往热力图添加自定义标的）。
- **美股概念板块热力图**：美股档显示 48 个概念/主题板块，覆盖半导体（费城半导体/半导体ETF）、AI与机器人（人工智能/机器人与AI/AI与机器人）、云计算/网络安全/5G、金融科技/移动支付、生物科技/基因科技、光伏/风电/锂电/储能/铀业、航天国防/太空探索、稀土/黄金/铜矿、游戏电竞/量子计算/碳中和等，全部经新浪真实行情验证，不再用大行业。
- **A股概念仅行业细分**：概念档先取全量再过滤，仅保留行业细分领域（减速器、空心杯电机、固态电池、稀土永磁、CRO、工业母机、光通信、创新药等），剔除昨日涨停/社保重仓/海南自贸区/特斯拉概念/科创板做市股/周期股等非行业概念。
- **自选支持三类指数**：自选股「＋ 添加」与指数栏「＋ 添加指数」均可添加**板块指数**（东财 `bk.1036` 半导体 / 中证 `zs.H30184` 半导体，含快捷预设与全量在线检索）、**大盘指数**（`sh.000001` 上证指数 / `sh.000300` 沪深300 / `sz.399006` 创业板指）和**环球各国指数**（`int_dji` 道琼斯 / `int_dax` 德国DAX30 / `int_fchi` 法国CAC40 / `int_nikkei` 日经225 / `int_hangseng` 恒生指数 / `int_twii` 中国台湾加权等 20 个），也支持美股个股与期货。中文名称、代码均可直接输入；热力图本身不再提供自定义添加。
- **全球指数面板**：指数栏右键「＋ 添加指数」可添加板块/大盘/环球指数与期货；预设快捷列表 + 名称/代码检索，上限可在设置中调至 20 个。
- **美股股票面板**：自选股「＋ 添加」可添加美股个股（苹果/英伟达/特斯拉等），支持中文名称、裸代码（AAPL）或新浪代码（gb_aapl）；与 A 股混排显示，红涨绿跌一致。
- **全球行情口径**：美股涨跌幅取新浪 `gb_` 字段2、涨跌额取字段4，昨收用「现价−涨跌额」反推（字段5非昨收，避免算错）；期货 `hf_` 后缀必须大写，涨跌幅按昨收计算；环球指数新浪优先、东财 `100.*` 与腾讯兜底，板块指数走东财 `90.BKxxxx`。分时/日K暂不支持全球标的，点击会给出明确提示。
- **盘前零现价防护**：开盘前/停牌时部分源返回现价 0 并算出 -100% 假跌幅；解析层与多源合并层均拒绝零现价快照，自动回退到有效的最近收盘价。
- **批量删除**：自选股面板支持 Ctrl/Shift 多选，右键「批量删除选中的 N 只」从当前分组移除。
- **二级面板**：主窗最小化时设置/统计/技术看板一并隐藏，恢复时自动显示；技术看板四角圆角裁切。
- 回归验证：`python -m unittest discover -s tests -v`（无需安装 pytest）。
- 东财搜索接口公开 token 可通过环境变量 `EASTMONEY_SEARCH_TOKEN` 覆盖。

## 数据源与时效

行情来自公开接口（东方财富、腾讯、同花顺、新浪），延迟约数秒，非交易时段返回最近收盘数据。分时数据已统一为“每分钟增量”口径，避免累计量被误当作分钟量导致量比/OBV 失真。

## 参与贡献

欢迎提交 Issue / PR。提交前请运行 `python -m compileall -q app`，并确保不提交 `config.json`、`feedback.json` 与任何个人数据。

## 免责声明

> **免责声明**：以上内容基于公开数据和量化分析，仅供参考，不构成投资建议。市场有风险，投资需谨慎。任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，必要时咨询持牌专业机构。过往表现不预示未来收益。
