"""Windowed executable entry point, with optional noninteractive diagnostics."""
import os
import sys
from pathlib import Path

def diagnostic(folder):
    os.environ['QT_QPA_PLATFORM']='offscreen'
    from rk_launcher import run  # Makes all application imports visible to the packager.
    from rk_studio import StudioWindow,configure_app
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from rk_paths import BASE
    import json
    output=Path(folder);output.mkdir(parents=True,exist_ok=True)
    app=QApplication([]);configure_app(app)
    class TestWindow(StudioWindow):
        def save_settings(self):pass
        def save_history(self):pass
    window=TestWindow(False);window.show();QTest.qWait(300)
    assert not window.windowIcon().isNull()
    assert len(window.models)>=5
    window.editor.inspector.set_expanded(False);QTest.qWait(300)
    assert window.editor.inspector.width()==44
    window.editor.inspector.set_expanded(True);QTest.qWait(300)
    window.grab().save(str(output/'app_preview.png'))
    result={'ok':True,'frozen':bool(getattr(sys,'frozen',False)),'base':str(BASE),
            'models':len(window.models),'title':window.windowTitle(),
            'python_backend':window.default_python,'icon':str(BASE/'assets/app.ico')}
    from rk_qwen import workflow
    assert len(workflow('fixture.png','测试',masks=False))==9
    result['qwen_workflow']=True
    assert 'prompts' in window.features
    from rk_prompts import inspect_image,TAGGER
    from PIL import Image,PngImagePlugin
    fixture=output/'prompt_fixture.png';metadata=PngImagePlugin.PngInfo();metadata.add_text('Software','NovelAI');metadata.add_itxt('Comment',json.dumps({'prompt':'1girl, blue_hair','uc':'lowres'}))
    Image.new('RGB',(96,80),(90,140,210)).save(fixture,pnginfo=metadata)
    assert inspect_image(fixture)['records'][0]['prompt']=='1girl, blue_hair'
    window.navigate('prompts');window.prompts.canvas.set_image(str(fixture));window.prompts.image=str(fixture)
    window.prompts.accept_result({'kind':'prompt_tools','source':str(fixture),'report':inspect_image(fixture)})
    QTest.qWait(350);window.grab().save(str(output/'prompt_preview.png'));result['prompt_metadata']=True
    from rk_prompt_compare import compare_tags
    assert window.prompts.method.count()==4
    wd={'tags':['1girl','blue_hair']}
    compared=[{'id':'fixture','label':'API fixture','status':'ok','result':{'tags':['1girl','smile'],'caption':'A smiling character.'}}]
    comparison={'kind':'prompt_comparison','baseline':wd,'models':compared,'stopped':False,'analysis':compare_tags(wd,compared)}
    assert comparison['analysis']['common']==['1girl']
    window.prompts.accept_result({'kind':'prompt_tools','source':str(fixture),'report':comparison})
    QTest.qWait(150);window.grab().save(str(output/'prompt_comparison_preview.png'));result['prompt_comparison']=True
    assert 'chat' in window.features and len(window.chat.presets)>=3
    window.navigate('chat');window.chat.set_source(str(fixture))
    QTest.qWait(200);window.grab().save(str(output/'chat_workspace_preview.png'));result['creative_assistant']=True
    assert 'comic' in window.features and window.comic.book is not None and window.comic.page is not None
    window.navigate('comic')
    QTest.qWait(200);window.grab().save(str(output/'comic_studio_preview.png'));result['comic_studio']=True
    from rk_wan import native_graph
    graph=native_graph({'profile':'5b','width':256,'height':256,'frames':9,'steps':4},'fixture.png')
    assert graph['7']['class_type']=='Wan22ImageToVideoLatent' and 'video' in window.features
    gif=output/'video_preview_fixture.gif';Image.new('RGB',(96,80),'blue').save(gif,save_all=True,append_images=[Image.new('RGB',(96,80),'green')],duration=150,loop=0)
    window.navigate('video');window.video.preview.show_entry({'preview':str(gif),'width':96,'height':80});window.video.view.setCurrentIndex(1)
    QTest.qWait(200);assert window.video.preview.animation.isValid();window.grab().save(str(output/'video_workspace_preview.png'));result['video_workspace']=True
    from rk_minimax import minimax_graph
    assert minimax_graph({'width':256,'height':256,'frames':22})['113']['class_type']=='MMH3UltimateUpscale'
    window.video.mode.setCurrentIndex(window.video.mode.findData('minimax'));QTest.qWait(200)
    assert window.video.minimax.isVisible();window.grab().save(str(output/'minimax_workspace_preview.png'));result['minimax_workspace']=True
    refs=window.video.minimax.references;refs.add_image({'path':str(fixture),'description':'人物五官参考','enabled':True});refs.update_labels();window.video.view.setCurrentIndex(window.video.minimax.reference_tab)
    QTest.qWait(200);assert window.video.view.isTabVisible(window.video.minimax.reference_tab);window.grab().save(str(output/'minimax_references_preview.png'));result['minimax_references']=True
    if '--check-prompts' in sys.argv:
        from rk_prompts import run_local
        inferred=run_local(fixture,window.default_python)
        assert inferred['tags'];result['local_prompt_tagger']=inferred['tags']
    if '--check-backend' in sys.argv:
        from PIL import Image
        from nai_upscale import UpscaleClient
        import nai_metadata_tool as core
        source=output/'input.png';target=output/'upscaled.png'
        Image.new('RGBA',(96,80),(65,110,175,180)).save(source)
        with UpscaleClient(window.default_python,window.models[0]['path'],128) as client:
            client.run(source,target,{'Description':'RK桌面应用验证'})
        report=core.inspect(target)
        assert report['size']==[192,160] and not report['hidden']
        assert report['png_text']=={'Description':'RK桌面应用验证'}
        result['actual_upscale']=report['size']
    window.close();(output/'app_diagnostic.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf-8')
    return 0

def main():
    from rk_paths import BASE
    if sys.platform=='win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('RinKi.RKImageEditor')
    if '--self-test' in sys.argv:
        index=sys.argv.index('--self-test');folder=sys.argv[index+1]
        try:return diagnostic(folder)
        except Exception:
            import traceback
            output=Path(folder);output.mkdir(parents=True,exist_ok=True)
            (output/'diagnostic_error.log').write_text(traceback.format_exc(),'utf-8')
            return 1
    runtime=BASE/'runtime';runtime.mkdir(exist_ok=True)
    log=(runtime/'app.log').open('a',encoding='utf-8',buffering=1)
    if sys.stdout is None:sys.stdout=log
    if sys.stderr is None:sys.stderr=log
    import traceback
    def report(kind,value,tb):
        traceback.print_exception(kind,value,tb,file=log)
        if sys.platform=='win32':
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,'启动或运行遇到问题，请查看：\n'+str(runtime/'app.log'),'RK图像编辑器',0x10)
    sys.excepthook=report
    from rk_launcher import run
    return run()

if __name__=='__main__':raise SystemExit(main())
