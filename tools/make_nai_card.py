#!/usr/bin/env python3
"""Validate an RK storyboard card (.json / .md / .txt) and build a verified NovelAI V5 import PNG."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
APP_DIR = ROOT_DIR / 'app'
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from rk_comic_layout import load_all_templates  # noqa: E402
from rk_nai_card import parse_external_storyboard_file, write_nai_png  # noqa: E402


def _collect_warnings(parsed: dict) -> list[str]:
    warnings: list[str] = []
    layout = parsed.get('layout')
    recipe = parsed.get('recipe')
    if recipe is None:
        return warnings
    base_prompt = str(recipe.get('base_prompt') or '').strip()
    if len(base_prompt) < 20:
        warnings.append('base_prompt 较短，请确认场景/画风主干提示词完整。')
    characters = recipe.get('characters') or []
    if not characters:
        warnings.append('characters 角色槽为空（若为纯风景可忽略）。')
    if layout is not None and not layout.get('panels'):
        warnings.append('layout.panels 为空，未检测到有效分格。')
    return warnings


def build_card(
    input_path: Path,
    output_path: Path | None = None,
    *,
    validate_only: bool = False,
    seed: int | None = None,
) -> dict:
    templates = load_all_templates()
    parsed = parse_external_storyboard_file(input_path, templates=templates)
    layout = parsed.get('layout')
    recipe = parsed.get('recipe')
    effective_layout = parsed.get('effective_layout')

    if validate_only:
        if layout is None and recipe is None:
            raise ValueError('未检测到可解析的 rk_storyboard_card_v1 / rk_comic_layout_v1 / nai-json 内容。')
    else:
        if recipe is None:
            raise ValueError('未检测到有效的 NAI 配方（需要 base_prompt / characters 等字段），无法生成 PNG 分镜卡。')

    warnings = _collect_warnings(parsed)
    result = {
        'ok': True,
        'input': str(input_path.resolve()),
        'png': None,
        'verified': False,
        'has_layout': layout is not None,
        'layout_name': layout.get('name') if isinstance(layout, dict) else None,
        'panel_count': int(layout.get('panel_count') or 0) if isinstance(layout, dict) else 0,
        'character_count': len(recipe.get('characters') or []) if isinstance(recipe, dict) else 0,
        'width': int(recipe.get('width') or 0) if isinstance(recipe, dict) else 0,
        'height': int(recipe.get('height') or 0) if isinstance(recipe, dict) else 0,
        'summary': parsed.get('summary') or '',
        'warnings': warnings,
    }

    if not validate_only:
        target = output_path if output_path is not None else input_path.with_suffix('.png')
        written = write_nai_png(recipe, destination=target, seed=seed, layout=effective_layout)
        result['png'] = str(Path(written['path']).resolve())
        result['verified'] = bool(written.get('verified'))

    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description='校验 RK 分镜卡文件（.json/.md/.txt）并生成可直接拖入 NovelAI 官网的元数据 PNG 分镜卡。',
    )
    parser.add_argument('input', help='输入分镜卡文件路径（推荐 rk_storyboard_card_v1 格式的 .json）')
    parser.add_argument('-o', '--output', default=None, help='输出 PNG 路径（默认与输入文件同目录同名 .png）')
    parser.add_argument('--validate-only', action='store_true', help='仅校验格式，不生成 PNG 文件')
    parser.add_argument('--seed', type=int, default=None, help='可选：固定写入元数据的 seed 整数')
    args = parser.parse_args(argv)

    input_path = Path(args.input)
    output_path = Path(args.output) if args.output else None
    try:
        report = build_card(
            input_path,
            output_path,
            validate_only=args.validate_only,
            seed=args.seed,
        )
    except Exception as exc:
        err = {
            'ok': False,
            'input': str(input_path),
            'error': str(exc),
        }
        print(json.dumps(err, ensure_ascii=False, indent=2))
        return 1

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
