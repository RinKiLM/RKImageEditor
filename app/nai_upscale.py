"""Local subprocess bridge; the desktop GUI does not need PyTorch installed."""
import json
from pathlib import Path
import subprocess
import threading
from rk_process import popen
import tempfile
from rk_paths import BASE


def default_python():
    candidates = [Path.home() / 'ComfyUI-aki-v3/python/python.exe']
    import sys
    candidates.append(Path(sys.executable))
    return str(next((p for p in candidates if p.is_file()), candidates[-1]))


def default_model():
    return str(BASE / 'models/2x-AnimeSharpV4_RCAN.safetensors')


class UpscaleClient:
    def __init__(self, python, model, tile=256, device='auto'):
        self.log = tempfile.TemporaryFile(mode='w+b')
        self.process = None
        try:
            self.process = popen(
                [str(python), '-X', 'utf8', '-u', str(BASE / 'nai_upscale_worker.py'),
                 '--model', str(model), '--tile', str(tile), '--device', device],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log,
                text=True, encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.info = self.read()
            if self.info.get('type') != 'ready':
                raise RuntimeError(self.info.get('error', '超分模型初始化失败。'))
        except Exception:
            self.close()
            raise

    def read(self):
        line = self.process.stdout.readline()
        if not line:
            self.log.seek(0)
            detail = self.log.read().decode('utf-8', errors='replace')[-2500:]
            raise RuntimeError('超分进程退出。请检查运行环境、模型文件和可用内存。\n' + detail)
        return json.loads(line)

    def run(self, source, target, config, scrub_all=False, progress=None, stop=None):
        if stop is not None and stop.is_set():
            raise RuntimeError('超分任务已停止。')
        done = threading.Event()
        killed = threading.Event()
        watcher = None
        if stop is not None:
            def watch():
                while not done.is_set():
                    if stop.wait(0.15):
                        if not done.is_set() and self.process is not None and self.process.poll() is None:
                            killed.set()
                            try:
                                self.process.kill()
                            except OSError:
                                pass
                        return
            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
        try:
            self.process.stdin.write(json.dumps(dict(source=str(source), target=str(target),
                                                    config=config, scrub_all=scrub_all), ensure_ascii=False) + '\n')
            self.process.stdin.flush()
            while True:
                if stop is not None and stop.is_set():
                    raise RuntimeError('超分任务已停止。')
                result = self.read()
                if result.get('type') == 'progress':
                    if progress:
                        progress(result)
                elif result.get('type') == 'result':
                    return result
                else:
                    raise RuntimeError(result.get('error', '超分处理失败。'))
        except Exception:
            if killed.is_set() or (stop is not None and stop.is_set()):
                raise RuntimeError('超分任务已停止。') from None
            raise
        finally:
            done.set()
            if watcher is not None:
                watcher.join(timeout=0.5)

    def close(self):
        if self.process is not None:
            if self.process.poll() is None:
                try:
                    self.process.stdin.close()
                    self.process.wait(timeout=10)
                except (OSError, subprocess.TimeoutExpired):
                    self.process.kill()
                    self.process.wait()
            self.process.stdout.close()
            self.process = None
        self.log.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
