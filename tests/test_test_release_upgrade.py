import hashlib
import zipfile

import pytest

from scripts.build_test_release import build_upgrade_archive, windows_version


@pytest.mark.parametrize('exe_name', ('AtelierOS.exe', 'ScriptToolbox-Test.exe'))
def test_upgrade_only_replaces_program_files(tmp_path, exe_name):
    package = tmp_path / 'package'
    (package / '_internal/pythonnet/runtime').mkdir(parents=True)
    (package / exe_name).write_bytes(b'new-exe')
    (package / '_internal/app.bin').write_bytes(b'new-code')
    (package / '_internal/pythonnet/runtime/bridge.dll').write_bytes(b'dependency')
    (package / 'runtime').mkdir()
    (package / 'runtime/private.json').write_bytes(b'not-for-distribution')
    archive = tmp_path / 'upgrade.zip'
    digest = build_upgrade_archive(package, archive, '0.4.0.1')
    assert digest == hashlib.sha256(archive.read_bytes()).hexdigest()
    target = tmp_path / 'installed'
    protected = ['runtime/projects.json', 'runtime/connections.json',
                 'runtime/workflows/custom.json', 'runtime/webview_storage/state',
                 'output/media.png', '.env']
    for name in protected:
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'synthetic-user-data')
    (target / exe_name).write_bytes(b'old-exe')
    with zipfile.ZipFile(archive) as bundle:
        assert bundle.testzip() is None
        assert all(name == exe_name or name == '升级说明.txt'
                   or name.startswith('_internal/') for name in bundle.namelist())
        assert 'runtime/private.json' not in bundle.namelist()
        instructions = bundle.read('升级说明.txt').decode('utf-8-sig')
        assert f'仅复制 {exe_name} 和完整 _internal' in instructions
        bundle.extractall(target)
    assert (target / exe_name).read_bytes() == b'new-exe'
    assert (target / '_internal/app.bin').read_bytes() == b'new-code'
    assert all((target / name).read_bytes() == b'synthetic-user-data' for name in protected)
    with pytest.raises(FileExistsError):
        build_upgrade_archive(package, archive, '0.4.0.1')


def test_upgrade_prefers_atelieros_when_both_executables_exist(tmp_path):
    (tmp_path / '_internal').mkdir()
    (tmp_path / 'AtelierOS.exe').write_bytes(b'atelier-os-exe')
    (tmp_path / 'ScriptToolbox-Test.exe').write_bytes(b'legacy-exe')
    archive = tmp_path / 'upgrade.zip'
    build_upgrade_archive(tmp_path, archive, '0.4.0.1')
    with zipfile.ZipFile(archive) as bundle:
        assert bundle.read('AtelierOS.exe') == b'atelier-os-exe'
        assert 'ScriptToolbox-Test.exe' not in bundle.namelist()


def test_upgrade_rejects_internal_user_profile(tmp_path):
    (tmp_path / '_internal/runtime').mkdir(parents=True)
    (tmp_path / 'ScriptToolbox-Test.exe').write_bytes(b'exe')
    (tmp_path / '_internal/runtime/config.env').write_bytes(b'synthetic')
    with pytest.raises(ValueError, match='用户数据'):
        build_upgrade_archive(tmp_path, tmp_path / 'bad.zip', '0.4.0.1')
    assert not (tmp_path / 'bad.zip').exists()


def test_product_version_is_synchronised():
    from pathlib import Path
    import json
    from src.runtime import APP_VERSION

    root = Path(__file__).resolve().parents[1]
    branded = APP_VERSION.endswith('ly')
    parts = tuple(int(value) for value in APP_VERSION.removesuffix('ly').split('.'))
    assert len(parts) in (3, 4)
    assert windows_version(APP_VERSION) == parts + (0,) * (4-len(parts))
    suffix = ([f'hotfix.{parts[3]}'] if len(parts) == 4 else []) + (['ly'] if branded else [])
    npm_version = '.'.join(map(str, parts[:3])) + ('-' + '.'.join(suffix) if suffix else '')
    assert f"'v{APP_VERSION}'" in (root / 'frontend/src/lib/appInfo.ts').read_text(encoding='utf-8')
    for base in (root, root / 'frontend'):
        package = json.loads((base / 'package.json').read_text(encoding='utf-8'))
        lock = json.loads((base / 'package-lock.json').read_text(encoding='utf-8'))
        assert package['version'] == lock['version'] == lock['packages']['']['version'] == npm_version


@pytest.mark.parametrize('product,expected',[
    ('0.4.0.7',(0,4,0,7)),('0.4.1',(0,4,1,0)),('0.5.0',(0,5,0,0)),
])
def test_windows_product_versions_keep_hotfix_and_reset_higher_segments(product,expected):
    assert windows_version(product)==expected

def test_upgrade_instructions_distinguish_deployment_from_startup_and_rollback(tmp_path):
    (tmp_path / '_internal/pythonnet/runtime').mkdir(parents=True)
    (tmp_path / 'ScriptToolbox-Test.exe').write_bytes(b'synthetic-exe')
    (tmp_path / '_internal/pythonnet/runtime/dependency.dll').write_bytes(b'synthetic-dependency')
    archive = tmp_path / 'instructions.zip'
    build_upgrade_archive(tmp_path, archive, '0.4.8')
    with zipfile.ZipFile(archive) as bundle:
        instructions = bundle.read('升级说明.txt').decode('utf-8-sig')
    for required in ('0.4.6格式合成数据', '整个安装目录', '外部素材', '同一Windows用户',
                     '完整 _internal', '不要镜像清理', 'data-reset.json', 'webview_storage',
                     '原始索引备份', '勿运行半更新程序', '不承诺所有文件字节不变',
                     '尚未启动', '已启动/保存/新增数据后', '不要用旧runtime覆盖'):
        assert required in instructions
