"""Original SVG icons, rendered as vectors at the widget's actual DPI."""
from pathlib import Path
from functools import lru_cache
from PySide6.QtCore import QByteArray
from PySide6.QtGui import QIcon
from PySide6.QtSvg import QSvgRenderer

from rk_paths import BASE
ROOT=BASE/'assets/icons'

@lru_cache(maxsize=128)
def renderer(name,color='#eeeeee'):
    path=ROOT/(name+'.svg')
    if not path.is_file():path=ROOT/'plus.svg'
    return QSvgRenderer(QByteArray(path.read_bytes().replace(b'#eeeeee',color.encode('ascii'))))

def draw_icon(painter,name,rect,color='#eeeeee'):
    renderer(name,color).render(painter,rect)

def app_icon():return QIcon(str(BASE/'assets/app.ico'))

def button_icon(text):
    for words,name in [(['导入','选择PNG','粘贴'],'import'),(['文件夹','目录','输出位置','打开输出','浏览'],'folder'),
                       (['对比'],'compare'),(['恢复','更新','复位','刷新','随机'],'reset'),(['预设','载入','保存','导出'],'save'),
                       (['开始编辑','生成超分','运行批处理','生成视频','运行反推','完整播放','发送'],'play'),(['停止'],'stop'),
                       (['查看原图','最新结果'],'eye'),(['添加'],'plus'),(['元数据'],'metadata')]:
        if any(word in text for word in words):return name
    return None
