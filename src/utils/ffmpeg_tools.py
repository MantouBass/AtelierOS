"""Explicit user actions for the project-local video merger dependency."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import uuid

from fastapi import HTTPException
from pydantic import BaseModel, Field
from ..runtime import get_data_dir
from .system_check import get_ffmpeg_path

_lock = threading.Lock()


class FFmpegSettings(BaseModel):
    path: str = Field(default='', max_length=2048)


def install_routes(app):
    @app.get('/system/tools/ffmpeg')
    def read_ffmpeg():
        # File discovery only. No subprocess probe when opening settings.
        return {'path': get_ffmpeg_path(), 'directory': str(get_data_dir() / 'tools')}

    @app.put('/system/tools/ffmpeg')
    def save_ffmpeg(form: FFmpegSettings):
        value = form.path.strip().strip('"')
        if value:
            candidate = Path(value)
            if not candidate.is_absolute() or not candidate.is_file() or candidate.name.lower() not in ('ffmpeg.exe', 'ffmpeg'):
                raise HTTPException(400, '请填写已有 ffmpeg.exe 的完整文件路径，或清空以自动查找')
        directory = get_data_dir() / 'tools'
        directory.mkdir(parents=True, exist_ok=True)
        temp = directory / ('ffmpeg.' + uuid.uuid4().hex + '.tmp')
        try:
            temp.write_text(json.dumps({'path': value}, ensure_ascii=False), encoding='utf-8')
            os.replace(temp, directory / 'ffmpeg.json')
        finally:
            temp.unlink(missing_ok=True)
        return read_ffmpeg()

    @app.post('/system/tools/ffmpeg/install')
    def install_ffmpeg():
        if not _lock.acquire(blocking=False):
            raise HTTPException(409, '项目合并组件正在安装，请等待当前操作完成')
        try:
            if get_ffmpeg_path():
                return read_ffmpeg()
            target = get_data_dir() / 'tools' / 'python'
            target.mkdir(parents=True, exist_ok=True)
            # A pinned binary wheel, no source build, dependencies or global install.
            # Runs only after the user clicks install; never during startup/merge.
            result = subprocess.run([sys.executable, '-m', 'pip', '--isolated', 'install', '--disable-pip-version-check', '--no-input', '--no-deps', '--only-binary=:all:', '--target', str(target), 'imageio-ffmpeg==0.6.0'], capture_output=True, timeout=240, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if result.returncode or not get_ffmpeg_path():
                raise HTTPException(400, '合并组件未安装成功，请检查下载网络，或填写已有 ffmpeg.exe 路径。没有运行合并或修改项目素材。')
            return read_ffmpeg()
        except subprocess.TimeoutExpired:
            raise HTTPException(408, '下载合并组件超时，请稍后手动重试或填写已有 FFmpeg 路径') from None
        except OSError:
            raise HTTPException(400, '无法安装项目组件，请确认本项目 Python/pip 可用或填写已有 FFmpeg 路径') from None
        finally:
            _lock.release()
