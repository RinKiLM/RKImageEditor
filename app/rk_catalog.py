from pathlib import Path

from rk_paths import BASE
MODELS = [
    ('2x-AnimeSharpV4_RCAN.safetensors', 'AnimeSharp V4 · 2倍 · 动漫'),
    ('RealESRGAN_x2plus.pth', 'Real-ESRGAN · 2倍 · 通用'),
    ('RealESRGAN_x4plus_anime_6B.pth', 'Real-ESRGAN Anime 6B · 4倍 · 动漫'),
    ('realesr-general-x4v3.pth', 'Real-ESRGAN General V3 · 4倍 · 轻量通用'),
    ('4x_Alchemy.pth', 'Alchemy · 4倍 · 彩色插画'),
]

PRESETS = {
    '抠图 · 保留人物去文字': {'mask': True, 'prompt': '从<image1>中提取全部主要前景人物，保留原有位置、相对大小、姿势、表情、相互遮挡关系和原始画风。保留完整发丝、手指、鞋子、裙摆、蕾丝、花冠、饰品、细绳、飘带以及服装图案，尤其不要把浅色衣服和高光当背景。删除所有背景、背景星光、漂浮装饰、文字、Logo、宣传标题和版权行。人物之间、手臂内侧、腿间、发丝和飘带之间原本露出的背景空隙也透明。若文字压在人物上，只修复被文字遮住的局部。输出带真实Alpha通道的透明PNG，保持原构图，不移动、裁切、合并、新增人物，不补画被遮挡的肢体，不生成白底或棋盘格。'},
    '抠图 · 保留人物与标题': {'mask': True, 'prompt': '从<image1>中提取全部主要人物和完整的主标题徽标，保留原位置、大小和相互遮挡关系。保留全部人物的发丝、服装、手指、鞋子、飘带和饰品，保护浅色衣服。主标题徽标作为一个完整设计元素保留：包括文字、Logo本体、外框、内部色块与装饰，不改字、不重排、不将徽标内部白色或彩色区域挖空。仅去掉它们以外的背景纹理、光斑、背景装饰和独立版权说明。人物之间和人物与徽标之间原本露出的背景空隙透明。输出真实透明Alpha的PNG，保持原画布构图，不重新居中、不裁切、不增加内容。'},
    '提取 · 指定主体': {'mask': True, 'prompt': '从<image1>中仅提取【在这里填写要保留的主体，例如：左侧橙色长发少女】。保留该主体原有的位置、大小、姿势、表情、颜色、线条以及附属服装、饰品和手持物；不要重画或补出原本不可见的部分。删除其他人物、所有背景、无关装饰和文字。主体内部原本露出背景的空隙透明。输出真实透明Alpha的PNG，保持原画布比例，不生成白底或棋盘格。'},
    '风格 · 波普艺术': {'mask': False, 'prompt': '将<image1>转化为波普艺术风格插画。使用鲜明的有限色板、高对比纯色色块、清晰粗线条、适度的印刷网点和复古丝网印刷质感。保持原有所有人物的身份特征、人数、发型、表情、姿势、服装轮廓与画面构图，不新增人物或无关文字。色彩可大胆重组，但面部和手部结构保持清晰，原有标题内容保持一致。'},
    '风格 · 黑白': {'mask': False, 'prompt': '将<image1>转换为精细黑白插画，仅使用黑色、白色和灰阶。保持所有人物的面部、眼睛、发型、姿势、服装、细节、文字内容和原始构图。用清晰线条与层次分明的灰阶表现原有明暗，不增加网点、文字、人物或其他内容，不改变物体形状，不裁切。'},
    '提取 · 黑白线稿': {'mask': False, 'prompt': '提取<image1>的干净黑白线稿，白色背景，清晰连续的黑色轮廓线和必要的内部结构线。保留全部人物的面部、眼睛、头发、手指、服装褶皱、饰品和原有构图。去掉彩色填充、灰阶大色块和背景纹理，不重设计人物、不增加细节、不合并或遗漏人物。'},
    '编辑 · 自定义操作': {'mask': False, 'prompt': '编辑<image1>：【在这里填写具体操作，例如：只把左侧人物的上衣改成深蓝色】。保持其他区域、人物身份、面部、姿势、画风及构图不变。只执行明确要求的修改，不添加额外文字或物体。'},
}


def model_entries(custom=()):
    result = [{'label': label, 'path': str(BASE / 'models' / filename)} for filename, label in MODELS]
    known = {str(Path(x['path']).resolve()).casefold() for x in result}
    for path in custom:
        p = Path(path)
        if str(p.resolve()).casefold() not in known:
            result.append({'label': p.stem, 'path': str(p)})
            known.add(str(p.resolve()).casefold())
    return [x for x in result if Path(x['path']).is_file()]
