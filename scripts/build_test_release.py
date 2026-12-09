"""Build a clean Windows test ZIP without changing developer data or API settings."""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def windows_version(version):
    """Map numeric product versions (optionally branded ly) to legal PE numbers."""
    match = re.fullmatch(r'([0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?)(?:ly)?', version)
    if not match:
        raise ValueError('Expected a three- or four-part product version, optionally suffixed ly')
    parts = tuple(int(part) for part in match[1].split('.'))
    if any(part > 65535 for part in parts):
        raise ValueError('Windows version components must fit unsigned 16-bit values')
    return parts + (0,) * (4 - len(parts))


def inside(path):
    path = path.resolve()
    if path == ROOT or ROOT not in path.parents:
        raise ValueError('Packaging path must be below the workspace: ' + str(path))
    return path


def scrub(value):
    # The build and migration paths must use identical redaction rules.
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from src.export_safety import redact_credentials
    return redact_credentials(value)


def seed_workflows(source, target):
    """Copy only hash-pinned factory definitions, never an installed profile."""
    source, target = Path(source), Path(target)
    if source.is_symlink() or (source.stat().st_file_attributes & 0x400 if os.name == 'nt' else False):
        raise ValueError('Factory workflow source cannot be a link')
    manifest_path = source / '_manifest.json'
    if manifest_path.is_symlink():
        raise ValueError('Factory manifest cannot be a link')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    expected = manifest.get('files', {})
    if (not isinstance(expected, dict) or '_catalog.json' not in expected
            or len(expected) < 2 or any(name != '_catalog.json' and not re.fullmatch(r'wf_[a-zA-Z0-9_-]+\.json', name) for name in expected)):
        raise ValueError('Factory workflow manifest is missing definitions')
    if {p.name for p in source.iterdir()} != set(expected) | {'_manifest.json'}:
        raise ValueError('Factory workflow manifest does not match source files')
    prepared = {}
    for name, digest in expected.items():
        path = source / name
        if path.is_symlink() or not path.resolve().is_relative_to(source.resolve()) or (path.stat().st_file_attributes & 0x400 if os.name == 'nt' else False):
            raise ValueError('Factory workflow cannot be a link')
        body = path.read_bytes()
        if hashlib.sha256(body).hexdigest() != digest:
            raise ValueError('Factory workflow hash mismatch: ' + name)
        original = json.loads(body)
        clean = scrub(original)
        validate_factory_value(clean)
        prepared[name] = clean
    target.mkdir(parents=True)
    for name, clean in prepared.items():
        (target / name).write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding='utf-8')
    return len(prepared) - 1


def validate_factory_value(value):
    """Factory seeds cannot carry endpoints, local paths or literal media inputs."""
    if isinstance(value, dict):
        if 'class_type' in value:
            content_fields = {'text', 'prompt', 'negative_prompt', 'caption'}
            if 'string' in str(value['class_type']).lower():
                content_fields.add('value')
            if any(key in content_fields and isinstance(item, str) and item
                   for key, item in value.get('inputs', {}).items()):
                raise ValueError('Factory workflow contains a prompt default')
        for key, item in value.items():
            if (key.lower() in {'image', 'audio', 'video', 'image_path', 'audio_path', 'video_path'}
                    and isinstance(item, str) and item not in ('', 'None')):
                raise ValueError('Factory workflow contains a media default')
            validate_factory_value(item)
    elif isinstance(value, list):
        for item in value:
            validate_factory_value(item)
    elif isinstance(value, str) and re.search(r'(?i)https?://|file:|[a-z]:[\\/]|\\\\|/(?:users|home)/|(?:\d{1,3}\.){3}\d{1,3}', value):
        raise ValueError('Factory workflow contains an address or local path')


def run(command, env, log, *, cwd=ROOT):
    print('Running: ' + str(command[0]) + ' ' + ' '.join(map(str, command[1:3])), flush=True)
    with log.open('w', encoding='utf-8') as stream:
        result = subprocess.run(command, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f'Build command failed ({result.returncode}); see {log}')


def build_upgrade_archive(package, archive, version):
    """Package only application files; never read or distribute an installed profile."""
    package, archive = Path(package), Path(archive)
    exe = package / 'AtelierOS.exe'
    if not exe.is_file():
        exe = package / 'ScriptToolbox-Test.exe'
    internal = package / '_internal'
    if not exe.is_file() or not internal.is_dir():
        raise ValueError('完整程序目录必须包含 EXE 和 _internal')
    files = [exe]
    for path in sorted(internal.rglob('*')):
        relative = path.relative_to(internal)
        if path.is_symlink() or not path.resolve().is_relative_to(internal.resolve()):
            raise ValueError('升级资源不能包含外部链接')
        # pythonnet/runtime is a dependency, not an application profile.
        if relative.parts[0].lower() in {'runtime', 'output', '.env', 'config.env', 'connections.json'}:
            raise ValueError('升级资源包含用户数据')
        if path.is_file():
            files.append(path)
    instructions = (
        f'AtelierOS {version} 保数据手动离线升级包\n'
        '适用于 EXE 和 runtime 位于同一目录的便携版。本次验收针对0.4.6格式合成数据，'
        '不等于已验收您的真实项目、密钥或外部路径。\n\n'
        '1. 先等待所有生成任务正常结束，再正常退出程序并确认原进程结束。不要强杀其他实例。\n'
        '2. 更新前离线备份当前实际使用的整个安装目录及关联外部素材；'
        '11月5日初始私人ZIP不能替代最新备份。备份由用户操作，本包不自动复制资料。\n'
        '3. 保持同一电脑、同一Windows用户和原安装位置，才能沿用原DPAPI密钥及外部路径；'
        '不保证换电脑/用户后API密钥仍可解密。\n'
        f'4. 将本 ZIP 完整解压到临时目录，仅复制 {exe.name} 和完整 _internal '
        '到原安装目录，合并覆盖同名文件。不要删除原目录、先卸载或只复制EXE；'
        '不要镜像清理/同步删除其他文件。_internal/pythonnet/runtime是程序依赖，须一起复制。\n'
        '5. 保留整个原runtime（含output、data-reset.json、webview_storage、项目/系列、'
        '工作流/Skill、API配置/保险库、任务/历史/草稿），以及顶层output、原始索引备份、'
        '其他用户文件和外部素材。包内workflow-seed为出厂资源，不覆盖runtime/workflows。\n'
        '6. 若复制中断、文件占用或复制失败，请保持软件关闭，完整重复制上述两项后再启动，'
        '勿运行半更新程序。不要手改真实epoch、索引、任务或事务状态绕过报错。\n'
        f'7. 确认原数据标识/WebView与原页面匹配、无未完成事务后，从原目录启动 {exe.name}，'
        f'核对界面{version}、项目/系列、媒体、选片、工作流和配置。'
        '若标识缺失/冲突或出现异常初始化提示，先停止核实，不要继续保存或清理资料。\n'
        '8. 更新复制阶段不覆盖用户资料；正常启动后仍可能写日志/WebView、'
        '迁移旧台词或恢复中断状态，不承诺所有文件字节不变，不自动重新提交生成任务。\n'
        '9. 新程序尚未启动时，关闭软件后可恢复同一备份的旧EXE和完整_internal；'
        '已启动/保存/新增数据后，不保证仅换回0.4.6程序即可无损回退。'
        '不要用旧runtime覆盖更新后的数据；具体数据恢复须另行确认并保护新增内容。\n'
        '本包不是自动更新器，不实施真实实例升级。新安装请使用 AtelierOS 空白整包。\n'
    )
    with zipfile.ZipFile(archive, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as output:
        for path in files:
            output.write(path, path.relative_to(package))
        output.writestr('升级说明.txt', instructions.encode('utf-8-sig'))
    with archive.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    archive.with_suffix('.sha256').write_text(digest + '  ' + archive.name + '\n', encoding='ascii')
    return digest

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--test-only', action='store_true', help='Do not create an upgrade archive')
    args = parser.parse_args()
    if sys.platform != 'win32':
        raise RuntimeError('This package targets Windows x64')
    from src.runtime import APP_NAME, APP_VERSION
    version = windows_version(APP_VERSION)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    work = inside(ROOT / 'work' / ('test-release-' + stamp))
    work.mkdir(parents=True)
    seed = work / 'workflow-seed'
    factory = ROOT / 'resources/workflow-seed'
    count = seed_workflows(factory, seed)
    icon = ROOT / 'resources/windows/app-icon.ico'
    if not icon.is_file():
        raise FileNotFoundError('Missing Windows release icon: ' + str(icon))
    (work / 'factory-input.json').write_text((factory / '_manifest.json').read_text(encoding='utf-8'), encoding='utf-8')
    backup = None
    # Developer runtime/output are never reset when packaging. Only workflow
    # definitions are copied; the distributable starts with its own empty data.
    env = dict(os.environ)
    from src.provider_environment import clear_provider_environment
    clear_provider_environment(env)
    isolated = work / 'build-runtime'
    isolated.mkdir()
    temp = work / 'temp'
    temp.mkdir()
    env.update(ATELIEROS_DATA_DIR=str(isolated), SCRIPT_TOOLBOX_DATA_DIR=str(isolated),
        LUMENX_DATA_DIR=str(isolated),
        LUMENX_LOG_DIR=str(isolated / 'logs'), SCRIPT_TOOLBOX_PRELOAD_DEMUCS='false',
        SCRIPT_TOOLBOX_NO_MODEL_DOWNLOAD='1', NEXT_TELEMETRY_DISABLED='1',
        NEXT_PUBLIC_API_URL='http://127.0.0.1:17671', NEXT_PUBLIC_BACKEND_PORT='17671',
        SCRIPT_TOOLBOX_NEXT_DIST_DIR=os.path.relpath(work / 'static', ROOT / 'frontend'),
        TEMP=str(temp), TMP=str(temp), PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    run(['node', str(ROOT / 'frontend/scripts/lint-with-baseline.mjs')], env, work / 'frontend-lint.log')
    run(['node', str(ROOT / 'frontend/scripts/run-next-build.mjs')], env, work / 'frontend-build.log')
    sources = []
    datas = [(str(work / 'static'), 'static'), (str(seed), 'workflow-seed'),
             (str(icon), 'branding'), (str(ROOT / 'LICENSE'), '.')]
    # This bundled Python's ssl.py loads a public certificate file beside its
    # __file__. PyInstaller freezes ssl.py but does not discover that PEM read.
    ssl_cert = Path(sys.base_prefix) / 'Lib/codex-rejected-cas.pem'
    if ssl_cert.is_file():
        datas.append((str(ssl_cert), '.'))
    for path in (ROOT / 'src').rglob('*'):
        if not path.is_file() or any(part in {'__pycache__', 'tests', '.git', 'vendor'} for part in path.parts) or path.name.startswith('test_'):
            continue
        if path.suffix == '.py':
            parts = list(path.relative_to(ROOT).with_suffix('').parts)
            if parts[-1] == '__init__':
                parts.pop()
            sources.append('.'.join(parts))
        elif path.suffix.lower() in {'.json', '.yaml', '.yml', '.md', '.txt', '.js', '.css', '.png', '.jpg', '.svg', '.html'}:
            datas.append((str(path), str(path.parent.relative_to(ROOT))))
    binaries = []
    for directory in (ROOT / 'bin', ROOT / '.venv/Lib/site-packages/imageio_ffmpeg/binaries'):
        candidates = list(directory.glob('*ffmpeg*.exe'))
        if candidates:
            tools = work / 'toolchain'
            tools.mkdir(exist_ok=True)
            shutil.copy2(candidates[0], tools / 'ffmpeg.exe')
            binaries.append((str(tools / 'ffmpeg.exe'), 'bin'))
            break
    spec = work / 'AtelierOS.spec'
    version_file = work / 'windows-version.txt'
    version_file.write_text(
        'VSVersionInfo(ffi=FixedFileInfo('
        f'filevers={version!r},prodvers={version!r},mask=0x3f,flags=0,OS=0x40004,fileType=0x1,subtype=0,date=(0,0)),kids=['
        'StringFileInfo([StringTable("040904B0",['
        f'StringStruct("FileDescription",{APP_NAME!r}),'
        f'StringStruct("FileVersion",{APP_VERSION!r}),'
        f'StringStruct("ProductName",{APP_NAME!r}),'
        f'StringStruct("ProductVersion",{APP_VERSION!r}),'
        'StringStruct("InternalName","AtelierOS"),StringStruct("OriginalFilename","AtelierOS.exe")])]),'
        'VarFileInfo([VarStruct("Translation",[1033,1200])])])', encoding='utf-8')
    spec.write_text('from PyInstaller.utils.hooks import collect_all\n'
        f'datas={datas!r}\nbinaries={binaries!r}\nhiddenimports={sources!r}\n'
        'for package in ["webview", "uvicorn", "pydantic", "clr_loader", "pythonnet"]:\n'
        '    d,b,h=collect_all(package);datas+=d;binaries+=b;hiddenimports+=h\n'
        f'a=Analysis([{str(ROOT / "scripts/test_desktop.py")!r}],pathex=[{str(ROOT)!r}],datas=datas,binaries=binaries,hiddenimports=hiddenimports,excludes=["torch","torchaudio","demucs","tensorflow","transformers","matplotlib","pytest","IPython","tkinter","src.vendor"],noarchive=False)\n'
        'pyz=PYZ(a.pure)\n'
        f'exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name="AtelierOS",console=False,upx=False,version={str(version_file)!r},icon={str(icon)!r})\n'
        'coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=False,name="AtelierOS")\n', encoding='utf-8')
    dist = work / 'dist'
    run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--workpath', str(work / 'pyinstaller'), '--distpath', str(dist), str(spec)], env, work / 'desktop-build.log', cwd=isolated)
    package = dist / 'AtelierOS'
    readme = (
        f'{APP_NAME} {APP_VERSION}\n\n'
        '将 ZIP 完整解压到独立文件夹，再双击 AtelierOS.exe。不要单独复制 EXE 或覆盖已有安装目录。\n'
        '本整包用于空白新安装，首次启动后，用户数据保存在 EXE 同目录的 runtime/ 中。\n'
        '本包仅预置 ComfyUI API 工作流。请在应用内配置供应商和 ComfyUI 地址。\n'
        '运行需要 Windows Edge WebView2 Runtime，使用本地端口 17671。启动前请关闭已打开的实例。\n'
        '如遇启动问题，请查看 runtime/logs/desktop.log。\n'
    )
    (package / '使用说明.txt').write_text(readme, encoding='utf-8-sig')
    release = inside(ROOT / 'releases')
    release.mkdir(exist_ok=True)
    delivered = inside(release / (f'AtelierOS-{APP_VERSION}-win64-' + stamp))
    if delivered.exists():
        raise RuntimeError('Refusing to overwrite an existing test desktop folder')
    # A new top-level folder avoids accidentally reusing the previous test's
    # runtime/output on extraction. Never reset any existing data directory.
    package.rename(delivered)
    package = delivered
    for name in ('runtime', 'output', '.env', 'config.env', 'connections.json'):
        if (package / name).exists():
            raise RuntimeError('User data must not be included in a blank test package: ' + name)
    archive = release / f'AtelierOS-{APP_VERSION}-win64-{stamp}.zip'
    with zipfile.ZipFile(archive, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as output:
        for path in sorted(package.rglob('*')):
            if path.is_file():
                output.write(path, path.relative_to(package.parent))
    with archive.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    archive.with_suffix('.sha256').write_text(digest + '  ' + archive.name + '\n', encoding='ascii')
    upgrade = None if args.test_only else release / f'ScriptToolbox-{APP_VERSION}-upgrade-{stamp}.zip'
    upgrade_digest = build_upgrade_archive(package, upgrade, APP_VERSION) if upgrade else None
    (work / 'result.json').write_text(json.dumps({'version': APP_VERSION, 'archive': str(archive), 'folder': str(package),
        'backup': str(backup) if backup else None, 'workflows': count, 'sha256': digest,
        'upgrade': str(upgrade) if upgrade else None, 'upgrade_sha256': upgrade_digest}, ensure_ascii=False, indent=2), encoding='utf-8')
    if upgrade:
        print('Upgrade ZIP: ' + str(upgrade), flush=True)
    print('Test ZIP: ' + str(archive), flush=True)
    print('Desktop folder: ' + str(package), flush=True)
    print('Preserved workflows: ' + str(count), flush=True)


if __name__ == '__main__':
    main()
