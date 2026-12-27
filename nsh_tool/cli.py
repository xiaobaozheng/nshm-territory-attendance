from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .pipeline import BuildConfig, run_build


def _path_list(values: list[str] | None) -> list[Path]:
    return [Path(value).expanduser().resolve() for value in (values or [])]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nsh-tool",
        description="逆水寒领地战成员对比工具：原生战报 CSV/截图 + 成员名单 → Excel。",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    build = subparsers.add_parser("build", help="生成 Excel 分析报表")
    build.add_argument("--club", default="", help="目标俱乐部名称，例如：地狱之吻")
    build.add_argument("--week", default="", help="战报周期/周次，例如：2026-W52 或 上期")
    build.add_argument("--date", default="", help="报表日期 YYYY-MM-DD；默认为今天")
    build.add_argument(
        "--battle-csv",
        nargs="*",
        default=[],
        help="游戏原生导出的战报 CSV；支持多个文件/多个帮会分段",
    )
    build.add_argument(
        "--member-screens",
        nargs="*",
        default=[],
        help="成员管理截图，可一次传多张滚动截图",
    )
    build.add_argument(
        "--battle-screens",
        nargs="*",
        default=[],
        help="战报榜单截图（兜底；不会据此判定未参战）",
    )
    build.add_argument(
        "--roster",
        default="",
        help="可选：成员名单 CSV/XLSX；有表头即可",
    )
    build.add_argument(
        "--corrections",
        default="",
        help="可选：OCR 校正 CSV（kind,image,row,column,value）",
    )
    build.add_argument(
        "--aliases",
        default="",
        help="可选：姓名别名 CSV（alias,target）",
    )
    build.add_argument(
        "--assume-roster-complete",
        action="store_true",
        help="没有识别到“成员：N/...”页脚时，仍认为成员截图已覆盖全名单",
    )
    build.add_argument(
        "--no-cache",
        action="store_true",
        help="禁用 OCR 缓存",
    )
    build.add_argument(
        "--audit-json",
        default="",
        help="可选：写出识别/匹配审计 JSON",
    )
    build.add_argument(
        "--out",
        required=True,
        help="输出 Excel 路径，例如 outputs/领地战分析.xlsx",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command != "build":
        parser.print_help()
        return 2

    try:
        config = BuildConfig(
            output=Path(args.out).expanduser().resolve(),
            club=args.club,
            week=args.week,
            report_date=args.date,
            member_screenshots=_path_list(args.member_screens),
            battle_screenshots=_path_list(args.battle_screens),
            battle_csvs=_path_list(args.battle_csv),
            roster_file=Path(args.roster).expanduser().resolve()
            if args.roster
            else None,
            corrections_file=Path(args.corrections).expanduser().resolve()
            if args.corrections
            else None,
            aliases_file=Path(args.aliases).expanduser().resolve()
            if args.aliases
            else None,
            cache_dir=None
            if args.no_cache
            else (Path(__file__).resolve().parents[1] / "work" / "ocr_cache"),
            assume_roster_complete=args.assume_roster_complete,
            audit_json=Path(args.audit_json).expanduser().resolve()
            if args.audit_json
            else None,
        )
        result = run_build(config, progress=lambda message: print(f"[工具] {message}"))
    except Exception as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1

    print("")
    print(f"已生成：{result.output}")
    print(
        f"成员 {result.member_count} 人；战报角色 {result.war_row_count} 行；"
        f"战报完整={result.analysis.battle_complete}；名单完整={result.analysis.roster_complete}"
    )
    if result.warnings:
        print(f"导入提示 {len(result.warnings)} 条，详见 Excel 的“数据质量”页。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
