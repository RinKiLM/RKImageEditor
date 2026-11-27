"""Local ComfyUI lifecycle and Qwen image-edit API adapter."""
import copy
import json
from pathlib import Path
import subprocess
from rk_process import popen
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import nai_metadata_tool as core
from rk_media import clean_input, output_path

from rk_paths import BASE


def workflow(image, prompt, resolution=1024, steps=25, seed=42, masks=False):
    graph = json.loads((BASE / 'qwen_workflow_api.json').read_text(encoding='utf-8'))
    graph['4']['inputs']['image'] = image
    graph['6']['inputs'].update(prompt=prompt, resolution=resolution)
    graph['7']['inputs'].update(steps=steps, seed=seed)
    token = uuid.uuid4().hex
    for nid, suffix in [('9','generated'), ('12','original_pixels'), ('15','mask')]:
        graph[nid]['inputs']['filename_prefix'] = f'RK/{token}_{suffix}'
    if not masks:
        for nid in ['10', '11', '12', '13', '14', '15']:
            del graph[nid]
    return graph


class ComfyBridge:
    def __init__(self, url='http://127.0.0.1:8190'):
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost') or parsed.path not in ('', '/') or parsed.username or parsed.query or parsed.fragment:
            raise ValueError('编辑服务地址仅支持本机http地址，例如 http://127.0.0.1:8190。')
        self.url = url.rstrip('/')
        self.port = parsed.port or 80
        self.process = None
        self.log = None
        self.runtime = BASE / 'runtime/comfy'

    def request(self, path, payload=None, timeout=30):
        data = None if payload is None else json.dumps(payload).encode('utf-8')
        req = urllib.request.Request(self.url + path, data=data,
                                     headers={'Content-Type': 'application/json'} if data is not None else {})
        # Ignore system proxies for loopback image transfers.
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as response:
            body = response.read()
            return json.loads(body) if body else {}

    def ensure(self, python, comfy, auto_start, progress, stop):
        try:
            self.request('/system_stats', timeout=2)
        except (OSError, urllib.error.URLError):
            if not auto_start:
                raise RuntimeError('本机编辑服务未启动。请启用自动启动，或填写已启动的ComfyUI地址。')
            comfy = Path(comfy)
            if not (comfy / 'main.py').is_file() or not Path(python).is_file():
                raise ValueError('请检查ComfyUI目录和Python运行环境。')
            self.runtime.mkdir(parents=True, exist_ok=True)
            for name in ['input', 'output', 'user', 'temp']:
                (self.runtime / name).mkdir(exist_ok=True)
            if self.process is None or self.process.poll() is not None:
                if self.log: self.log.close()
                self.log = (self.runtime / 'service.log').open('ab')
                args = [python, '-X', 'utf8', str(comfy / 'main.py'), '--listen', '127.0.0.1',
                        '--port', str(self.port), '--disable-all-custom-nodes', '--disable-auto-launch', '--offline',
                        '--reserve-vram', '1.5', '--preview-method', 'none']
                for name in ['input', 'output', 'user', 'temp']:
                    args.extend([f'--{name}-directory', str(self.runtime / name)])
                self.process = popen(args, cwd=comfy, stdout=self.log, stderr=self.log,
                                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            progress('正在启动本机Qwen编辑服务…')
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                if stop.is_set(): raise RuntimeError('已停止等待服务启动。')
                if self.process.poll() is not None:
                    raise RuntimeError('编辑服务启动失败，请查看工具目录 runtime/comfy/service.log。')
                try:
                    self.request('/system_stats', timeout=2)
                    break
                except (OSError, urllib.error.URLError):
                    stop.wait(1)
            else:
                raise RuntimeError('编辑服务启动超时，请查看本机服务日志。')
        info = self.request('/object_info/TextEncodeQwenImage21')
        if 'TextEncodeQwenImage21' not in info:
            raise RuntimeError('此ComfyUI没有Qwen Image 2.1节点，请检查运行环境。')

    def upload(self, source):
        boundary = 'RK' + uuid.uuid4().hex
        filename = uuid.uuid4().hex + '.png'
        data = (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{filename}"\r\nContent-Type: image/png\r\n\r\n'.encode()
                + Path(source).read_bytes() + f'\r\n--{boundary}--\r\n'.encode())
        req = urllib.request.Request(self.url + '/upload/image', data=data,
                                     headers={'Content-Type': 'multipart/form-data; boundary=' + boundary})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=60) as response:
            result = json.load(response)
        return '/'.join(x for x in [result.get('subfolder'), result['name']] if x)

    def cancel(self, prompt_id):
        self.request('/queue', {'delete': [prompt_id]})
        running = self.request('/queue').get('queue_running', [])
        if any(row[1] == prompt_id for row in running):
            self.request('/interrupt', {})

    def edit(self, source, folder, config, prompt, resolution=1024, steps=25, seed=42,
             masks=False, scrub_all=False, stop=None, progress=lambda text: None):
        stop = stop or threading.Event()
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.rk-edit-', dir=folder) as temp:
            cleaned = Path(temp) / 'input.png'
            clean_input(source, cleaned, scrub_all)
            if stop.is_set(): raise RuntimeError('已停止。')
            image = self.upload(cleaned)
            graph = workflow(image, prompt, resolution, steps, seed, masks)
            progress('正在提交Qwen编辑任务…')
            try:
                queued = self.request('/prompt', {'prompt': graph, 'client_id': uuid.uuid4().hex})
            except urllib.error.HTTPError as exc:
                raise RuntimeError('工作流校验失败：' + exc.read().decode('utf-8')[:2200]) from exc
            pid = queued['prompt_id']
            progress('Qwen正在编辑，首次运行需要加载模型…')
            while True:
                if stop.is_set():
                    self.cancel(pid)
                    raise RuntimeError('编辑任务已停止。')
                history = self.request('/history/' + pid)
                if pid in history:
                    result = history[pid]
                    break
                stop.wait(0.8)
            if result.get('status', {}).get('status_str') != 'success':
                errors = [m[1].get('exception_message', '') for m in result.get('status', {}).get('messages', [])
                          if m[0] == 'execution_error']
                raise RuntimeError('Qwen编辑失败：' + ('; '.join(errors) or '请检查服务日志。'))
            outputs = []
            for nid, label in [('9', 'Qwen编辑结果'), ('12', '原图像素_抠图蒙版'), ('15', '前景蒙版')]:
                for item in result.get('outputs', {}).get(nid, {}).get('images', []):
                    query = urllib.parse.urlencode(item)
                    req = urllib.request.Request(self.url + '/view?' + query)
                    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=60) as response:
                        data = response.read()
                    local = Path(temp) / f'{nid}.png'
                    local.write_bytes(data)
                    target = output_path(folder, label)
                    core.process(local, target, config)
                    outputs.append({'label': label, 'path': str(target)})
            if self.process is not None:
                self.request('/free', {'unload_models': True, 'free_memory': True})
            return outputs

    def close(self):
        # Only terminate a service that this editor started, never an external one.
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try: self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process = None
        if self.log:
            self.log.close()
            self.log = None
