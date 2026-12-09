import logging
import mimetypes
import os
import sys
import threading
import time
from datetime import datetime


# 创建一个同时写入文件和控制台的类
class TeeOutput:
    def __init__(self, file_path, original_stream):
        self.file = open(file_path, 'a', encoding='utf-8')
        self.original = original_stream

    def write(self, message):
        self.file.write(message)
        self.file.flush()
        self.original.write(message)
        self.original.flush()

    def flush(self):
        self.file.flush()
        self.original.flush()

    def isatty(self):
        # 返回原始流的 isatty 状态
        return self.original.isatty() if hasattr(self.original, 'isatty') else False


def start_backend_and_wait(server, *, timeout=15.0):
    """Run Uvicorn in the background and wait for it to accept connections."""
    stopped = threading.Event()
    failure = None

    def run_server():
        nonlocal failure
        try:
            server.run()
        except (Exception, SystemExit) as exc:
            failure = exc
        finally:
            stopped.set()

    server_thread = threading.Thread(target=run_server, name="desktop-backend", daemon=True)
    deadline = time.monotonic() + timeout
    server_thread.start()
    while True:
        if stopped.is_set() or not server_thread.is_alive():
            if failure is not None:
                raise RuntimeError(f"Uvicorn failed during startup ({failure!r})") from failure
            raise RuntimeError("Uvicorn exited before the backend was ready")
        if server.started:
            return server_thread
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            server.should_exit = True
            raise TimeoutError(f"Backend did not become ready within {timeout:g} seconds")
        stopped.wait(min(remaining, 0.05))


def shutdown_desktop_runtime(server, server_thread, stop_agents_fn, *, timeout=3.0) -> None:
    try:
        if server is not None:
            server.should_exit = True
    except Exception:
        pass

    try:
        if server_thread is not None and server_thread.is_alive():
            server_thread.join(timeout=timeout)
    except Exception:
        pass

    try:
        if callable(stop_agents_fn):
            stop_agents_fn()
    except Exception:
        pass


def open_webview(port, *, on_close=None):
    import webview
    from src.runtime import APP_NAME, get_data_dir

    # 在 Windows 平台上检查并安装 WebView2 Runtime
    if sys.platform == 'win32':
        try:
            from src.utils.webview2_installer import ensure_webview2_runtime
            if not ensure_webview2_runtime():
                print("警告: WebView2 Runtime 未安装或安装失败")
                print("应用可能无法正常运行，请手动安装 Edge WebView2 Runtime")
                print("下载地址: https://developer.microsoft.com/microsoft-edge/webview2/")
                time.sleep(5)  # 给用户时间阅读提示
        except Exception as e:
            print(f"检查 WebView2 Runtime 时出错: {e}")
            print("将尝试继续启动...")

    # 创建 pywebview 窗口
    window = webview.create_window(
        title=APP_NAME,
        url=f"http://127.0.0.1:{port}/static/index.html?timestamp={datetime.now().timestamp()}",
        width=1280,
        height=800,
        resizable=True,
        fullscreen=False,
        min_size=(800, 600)
    )

    # 启动 webview(阻塞式调用)
    if sys.platform == 'win32':
        # gui='edgechromium': 使用 Edge Chromium 引擎(Windows 推荐),替代已弃用的 MSHTML
        webview.start(
            gui='edgechromium',
            private_mode=False,
            storage_path=str(get_data_dir() / "webview_storage")
        )
    else:
        # private_mode=False: 禁用隐私模式,允许保存 cookies 和 localStorage
        # storage_path: 指定持久化存储路径,确保 localStorage 数据不会丢失
        webview.start(
            private_mode=False,
            storage_path=str(get_data_dir() / "webview_storage")
        )

    try:
        if callable(on_close):
            on_close()
    except Exception:
        pass

    # WebView 关闭后，退出整个进程
    os._exit(0)


def main():
    frozen = getattr(sys, 'frozen', False)
    if frozen:
        application_path = sys._MEIPASS
        resources_path = os.path.join(os.path.dirname(os.path.dirname(application_path)), 'Resources')
        if os.path.exists(resources_path) and resources_path not in sys.path:
            sys.path.insert(0, resources_path)
        if application_path not in sys.path:
            sys.path.insert(0, application_path)
    else:
        application_path = os.path.dirname(os.path.abspath(__file__))

    from src.runtime import DEFAULT_BACKEND_PORT, prepare_runtime

    host = "127.0.0.1"
    try:
        data_dir = prepare_runtime()
        os.chdir(data_dir if frozen else application_path)
        log_file = str(data_dir / "logs" / "app.log")
        console_log = str(data_dir / "logs" / "console.log")
        sys.stdout = TeeOutput(console_log, sys.stdout)
        sys.stderr = TeeOutput(console_log, sys.stderr)

        static_dir = os.path.join(application_path, "static")
        if not os.path.isdir(static_dir):
            raise FileNotFoundError(f"Static directory is missing: {static_dir}")

        import uvicorn
        from starlette.staticfiles import StaticFiles
        from src.apps.comic_gen.api import app
        from src.utils import setup_logging

        mimetypes.add_type('text/css', '.css')
        mimetypes.add_type('application/javascript', '.js')
        setup_logging(log_file=log_file)
        app.mount("/static", StaticFiles(directory=static_dir, html=True), name="static")

        # Pass the app object so startup also works with obfuscated builds.
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=DEFAULT_BACKEND_PORT, log_level="info"))
        server_thread = start_backend_and_wait(server)
    except Exception as exc:
        logging.getLogger(__name__).error("Desktop backend startup failed on %s:%s: %s", host, DEFAULT_BACKEND_PORT, exc)
        sys.exit(1)

    def _stop_agents():
        from src.apps.agent_host import api as agent_host_api

        agent_host_api.runtime.stop_all()

    open_webview(
        DEFAULT_BACKEND_PORT,
        on_close=lambda: shutdown_desktop_runtime(server, server_thread, _stop_agents),
    )


if __name__ == "__main__":
    main()
