# 学习小助手（stock-monitor）

[![Build Windows EXE](https://github.com/MRXX007/stock-monitor/actions/workflows/build.yml/badge.svg)](https://github.com/MRXX007/stock-monitor/actions/workflows/build.yml)

一个基于 PySide6 的轻量级 A 股盯盘桌面工具：多数据源热备、自选股分组、分时/日 K、热力图、任务栏滚动条、悬浮模式、全局快捷键，以及带反馈闭环的量化买卖点提醒。

> 本项目仅用于技术学习与研究，不构成投资建议。详见文末免责声明。

## 功能概览

- **三模式共存**：窗口模式、悬浮模式、任务栏滚动模式可同时勾选；托盘单击按规则显隐面板，学习模式快捷键统一显隐所有已勾选模式。
- **行情面板**：自选股列表、指数栏、分时图、日 K（滚轮缩放/拖动）、板块热力图、底部要闻滚动条。
- **数据层**：东方财富 / 腾讯 / 同花顺 / 新浪多源热备与测速切换；分时均价使用官方累计均价，异常时按成交额/量重建 VWAP。
- **智能算法 v2**：趋势（EMA12/26/60 + ADX 代理）、位置（日内高低区间）、波动率（ATR）、12 因子共振、最小确认因子数、动态止盈止损、反馈闭环（IC/IR + 近期胜率）自动优化权重与阈值。
- **交互**：长按拖动排序、分组独立增删、同股多组、右键录入/移除任务栏滚动股票、非模态设置/统计窗口、全局透明度。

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
  core/                 配置、主题、数据模型、总线、快捷键
  data/                 行情数据源与多源热备
  quant/                买卖点算法、预警引擎、反馈优化
  ui/                   主窗口、图表、悬浮面板、任务栏滚动条、托盘
build.spec              PyInstaller 单目录打包配置
config.example.json     示例配置（复制为 config.json 后使用）
docs/DEVELOPMENT_LOG.md 开发迭代记录
```

## 配置说明

- `config.json` 为本地运行配置，含个人自选股/预警，已在 `.gitignore` 中排除。
- 首次运行请复制 `config.example.json` 为 `config.json`。
- 量化参数位于 `quant` 段：`min_factors`（最少确认因子数）、`regime_filter`（趋势过滤）、`buy_threshold`/`sell_threshold`、`weights`、`take_profit_pct`/`stop_loss_pct` 等。
- 东财搜索接口公开 token 可通过环境变量 `EASTMONEY_SEARCH_TOKEN` 覆盖。

## 数据源与时效

行情来自公开接口（东方财富、腾讯、同花顺、新浪），延迟约数秒，非交易时段返回最近收盘数据。分时数据已统一为“每分钟增量”口径，避免累计量被误当作分钟量导致量比/OBV 失真。

## 参与贡献

欢迎提交 Issue / PR。提交前请运行 `python -m compileall -q app`，并确保不提交 `config.json`、`feedback.json` 与任何个人数据。

## 免责声明

> **免责声明**：以上内容基于公开数据和量化分析，仅供参考，不构成投资建议。市场有风险，投资需谨慎。任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，必要时咨询持牌专业机构。过往表现不预示未来收益。
