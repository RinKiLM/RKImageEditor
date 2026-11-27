"""Offline PNG metadata replacement tool. Python 3.10+, Pillow, NumPy."""
from __future__ import annotations
import argparse
import collections
from datetime import datetime
import gzip
import io
import json
from pathlib import Path
import struct
import sys
import zlib

try:
    import numpy as np
    from PIL import Image
except ImportError:
    raise SystemExit('缺少依赖。请运行：py -m pip install Pillow numpy')

SIGNATURE = b'\x89PNG\r\n\x1a\n'
# Keep only pixel interpretation / color management chunks. Unknown private
# chunks, EXIF, text, timestamps, thumbnails, and trailing bytes are dropped.
KEEP = {b'IHDR', b'PLTE', b'IDAT', b'IEND', b'tRNS', b'cHRM', b'gAMA',
        b'iCCP', b'sBIT', b'sRGB', b'cICP', b'mDCV', b'cLLI', b'bKGD', b'pHYs'}
MAX_METADATA = 16 * 1024 * 1024
MAGICS = {'alpha': (b'stealth_pnginfo', b'stealth_pngcomp'),
          'rgb': (b'stealth_rgbinfo', b'stealth_rgbcomp')}


def chunks(data):
    if not data.startswith(SIGNATURE):
        raise ValueError('仅支持 PNG 文件。')
    result, pos = [], 8
    while pos + 12 <= len(data):
        size = struct.unpack_from('>I', data, pos)[0]
        end = pos + 12 + size
        if end > len(data):
            raise ValueError('PNG 数据块不完整。')
        kind, payload = data[pos + 4:pos + 8], data[pos + 8:end - 4]
        crc = struct.unpack_from('>I', data, end - 4)[0]
        if zlib.crc32(kind + payload) & 0xffffffff != crc:
            raise ValueError('PNG CRC 校验失败。')
        result.append((kind, payload))
        pos = end
        if kind == b'IEND':
            break
    if not result or result[0][0] != b'IHDR' or result[-1][0] != b'IEND':
        raise ValueError('PNG 缺少 IHDR / IEND。')
    if any(k == b'acTL' for k, _ in result):
        raise ValueError('暂不处理 APNG 动画，避免丢失帧。')
    if any(k[0] & 32 == 0 and k not in KEEP for k, _ in result):
        raise ValueError('存在不支持的关键 PNG 数据块。')
    return result


def pack_chunk(kind, payload):
    return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind + payload) & 0xffffffff)


def validate_config(config):
    if not isinstance(config, dict):
        raise ValueError('元数据 JSON 必须是对象，例如 {"Comment":"个人声明"}。')
    for key in config:
        if not isinstance(key, str):
            raise ValueError('字段名必须是字符串。')
        try:
            raw = key.encode('latin-1')
        except UnicodeEncodeError:
            raise ValueError('PNG 字段名请使用英文；字段值可以用中文。')
        if not 1 <= len(raw) <= 79 or any(c < 32 or 127 <= c <= 160 for c in raw) or key.strip() != key or '  ' in key:
            raise ValueError(f'不合法的 PNG 字段名：{key!r}')
    if len(json.dumps(config, ensure_ascii=False).encode('utf-8')) > MAX_METADATA:
        raise ValueError('自定义元数据过大。')
    return config


def text_chunks(config):
    for key, value in validate_config(config).items():
        if not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        # iTXt supports Unicode; no compression, empty language/translated key.
        yield b'iTXt', key.encode('latin-1') + b'\0\0\0\0\0' + value.encode('utf-8')


def bitstream(array, channel):
    values = array[:, :, 3].T.reshape(-1) if channel == 'alpha' else array[:, :, :3].transpose(1, 0, 2).reshape(-1)
    return np.packbits(values & 1).tobytes(), values.size


def hidden_info(array):
    result = {}
    for channel in ('alpha', 'rgb'):
        stream, capacity = bitstream(array, channel)
        magic = stream[:len(MAGICS[channel][0])]
        if magic not in MAGICS[channel]:
            continue
        item = {'signature': magic.decode()}
        result[channel] = item
        start = len(magic) + 4
        try:
            bits = int.from_bytes(stream[len(magic):start], 'big')
            if bits % 8 or bits > capacity - start * 8:
                raise ValueError('隐藏数据长度异常')
            payload = stream[start:start + bits // 8]
            if magic.endswith(b'comp'):
                with gzip.GzipFile(fileobj=io.BytesIO(payload)) as f:
                    payload = f.read(MAX_METADATA + 1)
            if len(payload) > MAX_METADATA:
                raise ValueError('隐藏元数据过大')
            value = payload.decode('utf-8')
            try:
                value = json.loads(value)
                if isinstance(value, dict) and isinstance(value.get('Comment'), str):
                    try:
                        value['Comment'] = json.loads(value['Comment'])
                    except ValueError:
                        pass
            except ValueError:
                pass
            item.update(payload_bytes=bits // 8, metadata=value)
        except Exception as exc:
            item['error'] = str(exc)
    return result


def read_png(path):
    data = Path(path).read_bytes()
    parts = chunks(data)
    # Pillow cannot round-trip 16-bit RGB(A) without reducing precision.
    if parts[0][1][8] == 16:
        raise ValueError('暂不处理 16 位 PNG，避免降低位深。')
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        text = dict(getattr(im, 'text', {}))
        array = np.array(im.convert('RGBA'))
    return parts, array, text


def inspect(path):
    parts, array, text = read_png(path)
    return {'size': [array.shape[1], array.shape[0]], 'png_text': text,
            'chunks': dict(collections.Counter(k.decode('ascii') for k, _ in parts)),
            'hidden': hidden_info(array)}


def scrub(array, channels):
    result = array.copy()
    if 'alpha' in channels:
        original = result[:, :, 3].copy()
        result[:, :, 3] &= 254
        # Collapse 254/255 to fully opaque; collapse 0/1 to fully transparent.
        # All other pairs collapse to the even value. Every change is <= 1.
        result[:, :, 3][original >= 254] = 255
    if 'rgb' in channels:
        result[:, :, :3] &= 254
    return result


def process(source, destination, config, scrub_all=False):
    source, destination = Path(source), Path(destination)
    if source.resolve() == destination.resolve():
        raise ValueError('不允许覆盖原图。请选择新输出目录。')
    validate_config(config)
    parts, original, _ = read_png(source)
    hidden = hidden_info(original)
    channels = {'alpha', 'rgb'} if scrub_all else set(hidden)
    expected = scrub(original, channels)
    if channels:
        buffer = io.BytesIO()
        Image.fromarray(expected).save(buffer, format='PNG', compress_level=6)
        new_parts = chunks(buffer.getvalue())
        idats = [(k, v) for k, v in new_parts if k == b'IDAT']
        # Color type is now RGBA; preserve compatible color interpretation data.
        skip = {b'IHDR', b'PLTE', b'tRNS', b'IDAT', b'IEND', b'bKGD', b'sBIT'}
        parts = [new_parts[0]] + [(k, v) for k, v in parts if k in KEEP and k not in skip] + idats + [(b'IEND', b'')]
    else:
        # No pixel decoding/re-encoding: IDAT and original pixel format stay exact.
        parts = [(k, v) for k, v in parts if k in KEEP]
    output = bytearray(SIGNATURE)
    for kind, payload in parts:
        if kind == b'IEND':
            for key, value in text_chunks(config):
                output.extend(pack_chunk(key, value))
        output.extend(pack_chunk(kind, payload))
    # Verify decoded pixels, allowed chunks, replacement text and both hidden streams.
    with Image.open(io.BytesIO(output)) as im:
        im.load()
        actual = np.array(im.convert('RGBA'))
        actual_text = dict(im.text)
    wanted_text = {key: value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
                   for key, value in config.items()}
    if not np.array_equal(actual, expected) or actual_text != wanted_text or hidden_info(actual):
        raise ValueError('输出验证失败，未写入文件。')
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation avoids overwriting files, including accidental name collisions.
    try:
        with destination.open('xb') as f:
            f.write(output)
    except FileExistsError:
        raise ValueError(f'输出文件已存在，未覆盖：{destination}')
    return {'hidden_removed': list(hidden), 'channels_scrubbed': sorted(channels),
            'max_channel_change': int(np.abs(actual.astype(np.int16) - original.astype(np.int16)).max()),
            'output': str(destination), 'verified': True}


def default_config():
    return {'Title': 'Shared image', 'Description': '生成参数不公开。',
            'Software': '', 'Source': '',
            'Comment': {'prompt': '', 'uc': '', 'seed': 0, 'steps': 0, 'sampler': '', 'model_name': '',
                        'statement': '仅供欣赏，未经许可请勿转载。'}}


def gather(inputs, recursive=False, exclude_dirs=()):
    seen, result = set(), []
    excluded = [Path(p).resolve() for p in exclude_dirs]
    for name in inputs:
        path = Path(name)
        candidates = sorted(path.rglob('*') if recursive else path.iterdir()) if path.is_dir() else [path]
        for item in candidates:
            if any(item.resolve().is_relative_to(p) for p in excluded):
                continue
            if item.is_file() and item.suffix.lower() == '.png' and item.resolve() not in seen:
                seen.add(item.resolve())
                result.append(item)
    return result


def parse_date(value):
    """Accept date strings only, never a generation duration or numeric seed."""
    if not isinstance(value, str):
        return None
    for fmt in (None, '%Y:%m:%d %H:%M:%S', '%Y-%m-%d %H:%M:%S', '%Y/%m/%d %H:%M:%S'):
        try:
            date = datetime.fromisoformat(value.strip().replace('Z', '+00:00')) if fmt is None else datetime.strptime(value.strip(), fmt)
            if 1990 <= date.year <= 2200:
                return date.timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def image_time(path, mode='modified'):
    path = Path(path)
    stat = path.stat()
    if mode == 'created':
        birth = getattr(stat, 'st_birthtime', None)
        if birth is None and sys.platform == 'win32':
            birth = stat.st_ctime
        if birth is not None:
            return birth, '文件创建时间'
        return stat.st_mtime, '修改时间（无创建时间）'
    if mode == 'metadata':
        try:
            with Image.open(path) as im:
                im.load()
                text = {str(k).lower(): v for k, v in getattr(im, 'text', {}).items()}
                # NAI's "Generation time" is elapsed seconds, NOT a date.
                for key in ('date:original', 'creation time', 'creation_time', 'date:create', 'datetimeoriginal', 'created_at'):
                    stamp = parse_date(text.get(key))
                    if stamp is not None:
                        return stamp, '图片日期字段'
                exif = im.getexif()
                original = exif.get_ifd(34665).get(36867) if 34665 in exif else None
                stamp = parse_date(original or exif.get(36867))
                if stamp is not None:
                    return stamp, 'EXIF 拍摄日期'
        except Exception:
            pass
        return stat.st_mtime, '修改时间（无生成日期）'
    return stat.st_mtime, '文件修改时间'


def make_plan(files, output_dir, sort='modified', descending=False,
              prefix='image_', start=1, digits=4, rename=True, source_root=None):
    if sort not in ('modified', 'created', 'metadata', 'name'):
        raise ValueError('不支持的排序方式。')
    if start < 0 or not 1 <= digits <= 12:
        raise ValueError('起始编号须 >= 0，编号位数须在 1–12 之间。')
    if any(c in '<>:"/\\|?*' or ord(c) < 32 for c in prefix):
        raise ValueError('文件名前缀含有 Windows 不允许的字符。')
    rows = []
    for file in files:
        stamp, origin = image_time(file, sort if sort != 'name' else 'modified')
        rows.append({'source': Path(file), 'timestamp': stamp, 'time_source': origin})
    rows.sort(key=lambda r: ((str(r['source']).casefold(),) if sort == 'name' else
                            (r['timestamp'], str(r['source']).casefold())), reverse=descending)
    used = set()
    for index, row in enumerate(rows, start):
        stem = f'{prefix}{index:0{digits}d}' if rename else row['source'].stem
        if not stem or len(stem) > 180:
            raise ValueError('输出文件名为空或太长，请缩短前缀。')
        relative = row['source'].resolve().relative_to(Path(source_root).resolve()) if source_root else Path(row['source'].name)
        destination = Path(output_dir) / relative.parent
        target = destination / f'{stem}.png'
        suffix = 2
        while target.exists() or str(target).casefold() in used:
            target = destination / f'{stem}_{suffix}.png'
            suffix += 1
        used.add(str(target).casefold())
        row.update(number=index, target=target, display_source=str(relative), display_target=str(target.relative_to(output_dir)))
    return rows


def batch(files, output_dir, config, scrub_all=False, **naming):
    for row in make_plan(files, output_dir, **naming):
        file, target = row['source'], row['target']
        try:
            yield file, process(file, target, config, scrub_all), None
        except Exception as exc:
            yield file, None, str(exc)


def gui():
    from rk_launcher import run
    run()


def main():
    if len(sys.argv) == 1 or sys.argv[1:] == ['--gui']:
        gui()
        return
    parser = argparse.ArgumentParser(description='离线批量替换 PNG 元数据，并清除已识别的 stealth 隐藏副本。')
    sub = parser.add_subparsers(dest='command', required=True)
    peek = sub.add_parser('inspect', help='查看原始元数据（可能包含私人提示词）')
    peek.add_argument('input')
    clean = sub.add_parser('clean', help='清除并写入指定元数据')
    clean.add_argument('inputs', nargs='+')
    clean.add_argument('-o', '--output', required=True)
    clean.add_argument('-r', '--recursive', action='store_true')
    clean.add_argument('--sort', choices=['modified', 'created', 'metadata', 'name'], default='modified')
    clean.add_argument('--descending', action='store_true', help='按时间从新到旧编号')
    clean.add_argument('--prefix', default='image_', help='编号前缀')
    clean.add_argument('--start', type=int, default=1)
    clean.add_argument('--digits', type=int, default=4)
    clean.add_argument('--keep-names', action='store_true', help='保留原文件名，可能含提示词')
    presets = clean.add_mutually_exclusive_group()
    presets.add_argument('--config', help='完整替换内容的 JSON 文件')
    presets.add_argument('--statement', help='只写入个人声明至 Description 和 Comment')
    presets.add_argument('--defaults', action='store_true', help='写入空生成参数与默认声明')
    clean.add_argument('--scrub-all', action='store_true', help='无论标记是否存在都清理 Alpha/RGB 最低位')
    args = parser.parse_args()
    if args.command == 'inspect':
        print(json.dumps(inspect(args.input), ensure_ascii=False, indent=2))
        return
    config = {}
    if args.config:
        config = json.loads(Path(args.config).read_text(encoding='utf-8-sig'))
    elif args.statement is not None:
        config = {'Description': args.statement, 'Comment': args.statement}
    elif args.defaults:
        config = default_config()
    validate_config(config)
    output_path = Path(args.output).resolve()
    if any(Path(p).is_dir() and Path(p).resolve() == output_path for p in args.inputs):
        raise ValueError('输出目录不能与输入目录相同。')
    files = gather(args.inputs, args.recursive, exclude_dirs=[output_path])
    if not files:
        raise ValueError('未找到 PNG 图片。')
    failed = 0
    for source, result, error in batch(files, args.output, config, args.scrub_all,
                                     sort=args.sort, descending=args.descending, prefix=args.prefix,
                                     start=args.start, digits=args.digits, rename=not args.keep_names):
        if error:
            failed += 1
            print(f'ERROR {source.name}: {error}', file=sys.stderr)
        else:
            print(json.dumps(result, ensure_ascii=False))
    if failed:
        raise SystemExit(1)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'错误：{exc}', file=sys.stderr)
        raise SystemExit(1)
