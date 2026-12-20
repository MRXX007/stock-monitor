"""策略版本管理命令行工具（无需 Qt）。

用法（在项目根目录执行）：
  python tools/profile_cli.py list        查看当前版本与历史
  python tools/profile_cli.py show        查看当前版本详细参数
  python tools/profile_cli.py activate    启用影子版本（使其参与信号计算）
  python tools/profile_cli.py rollback    停用优化版本，回到 config.json 基线参数

优化器只产出 shadow 版本，不会自动生效；必须显式 activate。
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.strategy_profile import load_profile, profile_path, set_status


def _fmt(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def main(argv=None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    cmd = args[0] if args else "list"
    path = profile_path()
    prof = load_profile(path)
    if cmd == "list":
        if not prof.get("version"):
            print("尚无优化版本（当前使用 config.json 基线参数）")
        else:
            print(f"当前版本 v{prof['version']}  状态={prof.get('status')}  生成于 {prof.get('created_at')}")
            print(f"样本={prof.get('metrics', {}).get('samples')} "
                  f"IC={prof.get('metrics', {}).get('ic')} IR={prof.get('metrics', {}).get('ir')}")
            for h in prof.get("history") or []:
                print(f"  历史 v{h.get('version')} {h.get('status')} {h.get('created_at')}")
            print(f"文件：{path}")
        return 0
    if cmd == "show":
        print(_fmt(prof))
        return 0
    if cmd == "activate":
        if not prof.get("version"):
            print("没有可启用的影子版本")
            return 1
        print("已启用" if set_status(prof["version"], "active", path) else "启用失败")
        return 0
    if cmd == "rollback":
        if not prof.get("version"):
            print("当前已是基线参数")
            return 0
        print("已回滚到基线" if set_status(prof["version"], "inactive", path) else "回滚失败")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
