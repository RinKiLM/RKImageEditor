"""Shared image input and metadata policy for RK image operations."""
from pathlib import Path
from PIL import Image, ImageOps
import nai_metadata_tool as core

IMAGE_TYPES = [('图片', '*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff'), ('所有文件', '*.*')]


def clean_input(source, target, scrub_all=False):
    source, target = Path(source), Path(target)
    if source.suffix.lower() == '.png':
        return core.process(source, target, {}, scrub_all)
    with Image.open(source) as im:
        if getattr(im, 'is_animated', False):
            raise ValueError('目前仅处理静态图片。')
        if im.mode.startswith('I') or im.mode == 'F':
            raise ValueError('暂不处理高位深图片，请先转换成8位PNG。')
        im = ImageOps.exif_transpose(im)
        rgba = im.convert('RGBA')
        color = {key: im.info[key] for key in ('icc_profile', 'dpi') if key in im.info}
        rgba.save(target, **color)


def output_path(folder, label):
    import uuid
    from datetime import datetime
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    safe = ''.join(c if c.isalnum() or c in '-_' else '_' for c in label)[:90]
    return folder / f'image_{datetime.now():%Y%m%d_%H%M%S}_{safe}_{uuid.uuid4().hex[:6]}.png'
