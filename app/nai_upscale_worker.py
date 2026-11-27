"""Standalone tiled super-resolution, with PNG metadata handled before/after SR."""
import argparse
import json
import math
from pathlib import Path
import sys
import tempfile

import numpy as np
from PIL import Image

import nai_metadata_tool as core
from rk_media import clean_input


def emit(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


class Upscaler:
    def __init__(self, path, tile=256, device='auto'):
        import torch
        from spandrel import ImageModelDescriptor, ModelLoader
        self.torch = torch
        if device == 'auto':
            device = 'cuda' if torch.cuda.is_available() else 'cpu'
        if device == 'cuda' and not torch.cuda.is_available():
            raise ValueError('当前 Python 环境无法使用 NVIDIA 显卡。')
        self.device, self.tile = device, tile
        self.model = ModelLoader().load_from_file(path)
        if not isinstance(self.model, ImageModelDescriptor):
            raise ValueError('该文件不是支持的图片超分模型。')
        if self.model.input_channels != 3 or self.model.output_channels != 3:
            raise ValueError('请选择 RGB 三通道超分模型。')
        self.model.to(device).eval()
        self.scale = self.model.scale

    def upscale(self, rgb, tile, progress):
        torch = self.torch
        height, width = rgb.shape[:2]
        scale = self.scale
        result = np.empty((height * scale, width * scale, 3), dtype=np.uint8)
        total = math.ceil(width / tile) * math.ceil(height / tile)
        count = 0
        # Context overlaps neighboring tiles; only the central area is kept.
        # Keeping the full output in CPU uint8 avoids a full-resolution GPU tensor.
        with torch.inference_mode():
            for top in range(0, height, tile):
                for left in range(0, width, tile):
                    bottom, right = min(top + tile, height), min(left + tile, width)
                    y0, x0 = max(0, top - 32), max(0, left - 32)
                    y1, x1 = min(height, bottom + 32), min(width, right + 32)
                    patch = torch.from_numpy(rgb[y0:y1, x0:x1].copy()).permute(2, 0, 1).unsqueeze(0)
                    patch = patch.to(device=self.device, dtype=torch.float32) / 255.0
                    prediction = self.model(patch).clamp(0, 1)
                    center = prediction[0, :, (top-y0)*scale:(bottom-y0)*scale,
                                        (left-x0)*scale:(right-x0)*scale]
                    pixels = center.permute(1, 2, 0).mul(255).round().to(torch.uint8).cpu().numpy()
                    result[top*scale:bottom*scale, left*scale:right*scale] = pixels
                    del patch, prediction, center, pixels
                    count += 1
                    if progress:
                        progress({'type': 'progress', 'tile': count, 'tiles': total})
        return result

    def process(self, source, target, config, scrub_all=False, progress=None):
        source, target = Path(source), Path(target)
        if source.resolve() == target.resolve():
            raise ValueError('不允许覆盖原图。')
        if target.exists():
            raise ValueError('输出文件已存在，未覆盖：' + str(target))
        core.validate_config(config)
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.nai-upscale-', dir=target.parent) as directory:
            clean, scaled = Path(directory) / 'clean.png', Path(directory) / 'scaled.png'
            # Scrub NAI hidden payloads before interpolation changes their signature.
            clean_input(source, clean, scrub_all)
            with Image.open(clean) as im:
                rgba = np.asarray(im.convert('RGBA'))
                color = {key: im.info[key] for key in ('icc_profile', 'dpi') if key in im.info}
            tile = self.tile
            while True:
                try:
                    rgb = self.upscale(rgba[..., :3], tile, progress)
                    break
                except self.torch.cuda.OutOfMemoryError:
                    if self.device != 'cuda' or tile <= 64:
                        raise
                    tile //= 2
                    self.torch.cuda.empty_cache()
                    if progress:
                        progress({'type': 'progress', 'message': f'显存不足，自动改用 {tile} 像素分块重试…'})
            image = Image.fromarray(rgb)
            if np.any(rgba[..., 3] != 255):
                alpha = Image.fromarray(rgba[..., 3]).resize(image.size, Image.Resampling.LANCZOS)
                image.putalpha(alpha)
            image.save(scaled, **color)
            verified = core.process(scaled, target, config)
            return {'type': 'result', 'scale': self.scale, 'size': list(image.size),
                    'output': str(target), 'verified': verified['verified']}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', required=True)
    parser.add_argument('--tile', type=int, default=256)
    parser.add_argument('--device', choices=['auto', 'cuda', 'cpu'], default='auto')
    args = parser.parse_args()
    if not 64 <= args.tile <= 1024:
        raise ValueError('分块大小应在64–1024之间。')
    upscaler = Upscaler(args.model, args.tile, args.device)
    emit({'type': 'ready', 'scale': upscaler.scale, 'device': upscaler.device,
          'architecture': str(upscaler.model.architecture.id)})
    for line in sys.stdin:
        try:
            job = json.loads(line)
            emit(upscaler.process(**job, progress=emit))
        except Exception as exc:
            emit({'type': 'error', 'error': str(exc)})


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        emit({'type': 'error', 'error': str(exc)})
        raise SystemExit(1)
