"""Portable AtelierOS desktop. No developer profile is loaded."""
import ctypes
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import socket
import sys
import threading
import time
from urllib.request import urlopen


def wait_for_backend(thread,url,epoch,server=None):
    for _ in range(100):
        state=None
        try:
            with urlopen(url+'/health',timeout=.5) as response:state=json.load(response)
        except (OSError,ValueError):pass
        if isinstance(state,dict):
            if state.get('application')!='script-toolbox' or state.get('data_reset_epoch')!=epoch:
                raise RuntimeError('端口对应的程序或数据目录不属于当前 AtelierOS 实例，未连接其他实例')
            if thread.is_alive() and (server is None or getattr(server,'started',False)):return
        if not thread.is_alive():raise RuntimeError('后台启动失败，请查看runtime/logs/desktop.log')
        time.sleep(.2)
    raise RuntimeError('后台启动超时，请查看runtime/logs/desktop.log')


def stop_backend(server,thread):
    server.should_exit=True
    if thread.ident is None:return
    thread.join(timeout=5)
    if thread.is_alive():
        logging.error('Backend shutdown exceeded grace period; requesting server exit')
        server.force_exit=True;thread.join(timeout=2)
        if thread.is_alive():raise RuntimeError('后台尚未完成退出，任务记录已保留；重新打开前请先确认原进程结束')


def create_backend_server(app,port):
    import uvicorn
    # Windows connection resets can otherwise leave wait_closed() pending forever.
    return uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=port,log_level='info',
        loop='asyncio',http='h11',ws='none',reload=False,log_config=None,timeout_graceful_shutdown=3))


def main():
    bundle = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    home = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else bundle / 'work/test-desktop'
    data = home / 'runtime'
    data.mkdir(parents=True, exist_ok=True)
    try:(data / 'logs').mkdir(exist_ok=True)
    except OSError:sys.stderr.write('Desktop log directory unavailable; application continues.\n')
    from src.utils.bounded_log import BoundedLogStream
    stream = BoundedLogStream(data / 'logs/desktop.log',fallback=sys.stderr)
    sys.stdout = sys.stderr = stream
    # A clean test desktop must not silently acquire the computer's provider keys.
    from src.provider_environment import clear_provider_environment
    from src.runtime import APP_NAME, APP_VERSION
    clear_provider_environment(os.environ)
    port = 17671
    os.environ.update(ATELIEROS_DATA_DIR=str(data), SCRIPT_TOOLBOX_DATA_DIR=str(data),
        LUMENX_DATA_DIR=str(data),
        LUMENX_LOG_DIR=str(data / 'logs'), SCRIPT_TOOLBOX_BACKEND_PORT=str(port),
        SCRIPT_TOOLBOX_FRONTEND_PORT=str(port), SCRIPT_TOOLBOX_PRELOAD_DEMUCS='false',
        SCRIPT_TOOLBOX_NO_MODEL_DOWNLOAD='1')
    os.chdir(data)
    if not (data / 'data-reset.json').exists():
        (data / 'data-reset.json').write_text(json.dumps({'epoch': hashlib.sha256(os.urandom(32)).hexdigest()}), encoding='utf-8')
    if not (data / 'workflows').exists():
        shutil.copytree(bundle / 'workflow-seed', data / 'workflows')
    try:
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', port))
    except OSError:
        ctypes.windll.user32.MessageBoxW(None, 'AtelierOS 端口17671已占用，请先关闭已经打开的实例。', 'AtelierOS', 0x10)
        return
    # Shell identity is process-local; API APP_ID and data epochs stay unchanged.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('AtelierOS.Desktop.' + APP_VERSION)
    icon = bundle / 'branding/app-icon.ico'
    if not icon.is_file():
        raise FileNotFoundError('AtelierOS 窗口图标缺失，请完整解压整包')
    import webview
    # pywebview disables downloads by default, including attachment responses.
    webview.settings['ALLOW_DOWNLOADS'] = True
    from starlette.staticfiles import StaticFiles
    from src.apps.comic_gen.api import app
    app.mount('/static', StaticFiles(directory=str(bundle / 'static'), html=True), name='test_static')
    server = create_backend_server(app,port)
    thread = threading.Thread(target=server.run, daemon=True, name='atelier-os-backend')
    try:
        thread.start()
        url=f'http://127.0.0.1:{port}'
        epoch=json.loads((data/'data-reset.json').read_text(encoding='utf-8')).get('epoch')
        if not isinstance(epoch,str) or not epoch:raise RuntimeError('AtelierOS 数据目录标识无效，请保留数据并恢复标识')
        wait_for_backend(thread,url,epoch,server)
        from src.desktop_display import DesktopDisplay
        display=DesktopDisplay()
        display._window=webview.create_window(f'{APP_NAME} {APP_VERSION}', url + '/static/index.html',
            width=1440,height=940,min_size=(960,640),js_api=display)
        webview.start(gui='edgechromium',private_mode=False,storage_path=str(data/'webview_storage'),icon=str(icon))
    finally:stop_backend(server,thread)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        logging.exception('Desktop startup failed')
        ctypes.windll.user32.MessageBoxW(None, str(error) + '\n详细信息见 runtime/logs/desktop.log', 'AtelierOS', 0x10)
