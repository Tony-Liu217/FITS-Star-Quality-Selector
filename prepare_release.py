"""Build lean release archives: Standalone EXE ZIP + optional QuickLook Full Bundle ZIP."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as md
import json
from pathlib import Path
import shutil
import sys
import zipfile

from fits_quality import VERSION

QUICKLOOK_VERSION = '4.6.0'
QUICKLOOK_INSTALLER = f'QuickLook-{QUICKLOOK_VERSION}.exe'
QUICKLOOK_URL = f'https://github.com/QL-Win/QuickLook/releases/tag/{QUICKLOOK_VERSION}'

PLUGIN_VERSION = '1.3.1'
PLUGIN_FILE = f'QuickLook.Plugin.FitsViewer.{PLUGIN_VERSION}.qlplugin'
PLUGIN_URL = f'https://github.com/Tony-Liu217/QuickLook.Plugin.FitsViewer-QuickDelete/releases/tag/{PLUGIN_VERSION}'

REPO_URL = 'https://github.com/Tony-Liu217/FITS-Star-Quality-Selector'

THIRD_PARTY_PACKAGES = [
    'numpy', 'scipy', 'astropy', 'sep', 'pyerfa', 'astropy-iers-data',
    'PyYAML', 'packaging', 'typing_extensions', 'setuptools', 'pyinstaller',
]


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def collect_third_party_licenses(dest_dir: Path) -> dict[str, str]:
    """Copy only required LICENSE/COPYING/AUTHORS notices (no bulky METADATA dumps)."""
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    versions: dict[str, str] = {}
    for package in THIRD_PARTY_PACKAGES:
        dist = md.distribution(package)
        versions[package] = dist.version
        folder = dest_dir / f'{package}-{dist.version}'
        copied = 0
        for rel in dist.files or []:
            rel_path = Path(str(rel))
            if any(word in rel_path.name.upper() for word in ('LICENSE', 'COPYING', 'AUTHORS')):
                origin = Path(dist.locate_file(rel))
                if origin.is_file():
                    folder.mkdir(parents=True, exist_ok=True)
                    target = folder / rel_path.name
                    if target.exists() and target.read_bytes() != origin.read_bytes():
                        target = folder / f'{rel_path.parent.name}_{rel_path.name}'
                    shutil.copyfile(origin, target)
                    copied += 1
        if copied == 0:
            # Fallback: preserve license field from distribution metadata when no file shipped.
            meta_text = dist.read_text('METADATA') or ''
            summary_lines = [
                line for line in meta_text.splitlines()
                if line.startswith(('Name:', 'Version:', 'License:', 'Home-page:', 'Author:'))
            ]
            if summary_lines:
                folder.mkdir(parents=True, exist_ok=True)
                (folder / 'LICENSE_INFO.txt').write_text('\n'.join(summary_lines) + '\n', encoding='utf-8')
    python_license = Path(sys.base_prefix) / 'LICENSE.txt'
    if python_license.is_file():
        shutil.copyfile(python_license, dest_dir / 'Python-LICENSE.txt')
    for component in ('tcl8.6', 'tk8.6'):
        license_path = Path(sys.base_prefix) / 'tcl' / component / 'license.terms'
        if license_path.is_file():
            shutil.copyfile(license_path, dest_dir / f'{component}-LICENSE.txt')
    (dest_dir / '组件版本清单.json').write_text(
        json.dumps(versions, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )
    return versions


def standalone_notice_text(exe_sha: str) -> str:
    return (
        f'FITS 星点筛选器 v{VERSION}（纯主程序版）开源协议与版权声明\n'
        '============================================================\n\n'
        '1. 主程序：FITS 星点筛选器 (FITS-Star-Quality-Selector)\n'
        f'   - 版本：v{VERSION}\n'
        '   - 协议：GNU General Public License v3.0 (GPL-3.0)，全文见同目录 LICENSE_FITS星点筛选器_GPL-3.0.txt\n'
        f'   - 完整源码仓库：{REPO_URL}\n'
        f'   - FITS星点筛选器.exe SHA-256：{exe_sha}\n\n'
        '2. 第三方开源依赖\n'
        '   - 主程序内嵌 Python 运行时及科学计算库（含 SEP [LGPL-3.0]、Astropy / NumPy / SciPy [BSD]、\n'
        '     PyInstaller [GPL-2.0 with Bootloader Exception] 等），各组件许可声明见「主程序第三方依赖许可/」。\n\n'
        '3. 免责声明\n'
        '   - 本软件按「现状（AS IS）」免费提供，不提供任何明示或暗示的担保。处理珍贵素材前建议先用副本测试。\n'
    )


def bundle_notice_text(exe_sha: str, standalone_sha: str, ql_sha: str, plugin_sha: str) -> str:
    return (
        f'FITS 星点筛选器 v{VERSION} + QuickLook 完整套装 · 开源协议与版权声明\n'
        '========================================================================\n\n'
        '本套装将三个独立的开源软件聚合打包，方便天文摄影用户一站式安装使用。各组件保持其原有开源协议与版权归属：\n\n'
        '1. 主程序：FITS 星点筛选器 (FITS-Star-Quality-Selector)\n'
        f'   - 文件：01_主程序_FITS星点筛选器_v{VERSION}.zip（内含 FITS星点筛选器.exe）\n'
        '   - 协议：GPL-3.0（全文见 LICENSE_FITS星点筛选器_GPL-3.0.txt）\n'
        f'   - 源码仓库：{REPO_URL}\n'
        f'   - 主程序 ZIP SHA-256：{standalone_sha}\n'
        f'   - 主程序 EXE SHA-256：{exe_sha}\n'
        '   - 内嵌 Python 及 SEP（LGPL-3.0）等第三方依赖许可见「主程序第三方依赖许可/」。\n\n'
        '2. 空格预览本体：QuickLook for Windows（官方未修改原版系统安装程序）\n'
        f'   - 文件：02_QuickLook安装程序_{QUICKLOOK_VERSION}.exe（原文件名：{QUICKLOOK_INSTALLER}）\n'
        '   - 原作者与版权：QL-Win / QuickLook Contributors\n'
        '   - 协议：GPL-3.0（全文见 LICENSE_QuickLook_GPL-3.0.txt）\n'
        f'   - 官方发布页与对应版本完整源码：{QUICKLOOK_URL}\n'
        f'   - 安装程序 SHA-256：{ql_sha}\n'
        '   - 声明：本安装包为官方未做任何修改的原版安装文件，仅作合法再分发。\n\n'
        '3. FITS 预览插件：QuickLook.Plugin.FitsViewer-QuickDelete（修改衍生版）\n'
        f'   - 文件：03_魔改FITS预览插件_QuickDelete_{PLUGIN_VERSION}.qlplugin（原文件名：{PLUGIN_FILE}）\n'
        '   - 上游原作者与版权：Copyright (C) 2021 Siyu Zhang (https://github.com/siyu6974/QuickLook.Plugin.FitsViewer)\n'
        '   - 协议：GNU Lesser General Public License v2.1 or later (LGPL-2.1+，全文见 LICENSE_FitsViewer插件_LGPL-2.1.txt)\n'
        '   - 衍生修改说明（修改者 Tony-Liu217，2026-12）：\n'
        '     * 新增在 FITS 图像解码后立即释放文件句柄，支持预览状态下直接在资源管理器按 Delete 键删除坏帧；\n'
        '     * 修复中文/非 ASCII 路径预览问题。\n'
        f'   - 修改后完整可构建源码与发布页：{PLUGIN_URL}\n'
        f'   - 插件 SHA-256：{plugin_sha}\n\n'
        '4. 免责声明\n'
        '   - 以上全部开源软件均按「现状（AS IS）」免费提供，不提供任何明示或暗示担保。\n'
        '   - 使用 Delete 快捷键删片前，请务必先用照片副本熟悉操作。\n'
    )


def add_tree_to_zip(zf: zipfile.ZipFile, src_dir: Path, arc_prefix: str) -> None:
    for path in sorted(src_dir.rglob('*')):
        if path.is_file() and not path.is_symlink():
            rel = path.relative_to(src_dir).as_posix()
            zf.write(path, f'{arc_prefix}/{rel}', compress_type=zipfile.ZIP_DEFLATED)


def build_releases(assets_dir: Path | None = None) -> None:
    source = Path(__file__).resolve().parent
    workspace = source.parent
    exe_path = workspace / f'FITS星点筛选器_v{VERSION}' / 'FITS星点筛选器.exe'
    if not exe_path.is_file():
        sys.exit(f'Build the executable first: {exe_path}')

    install_pdf = source / 'docs' / 'install_guide.pdf'
    if not install_pdf.is_file():
        sys.exit(f'Compile install_guide.pdf first: {install_pdf}')

    gpl_license = source / 'LICENSE'
    if not gpl_license.is_file():
        sys.exit(f'Missing repository LICENSE: {gpl_license}')

    out_dir = workspace / f'release_v{VERSION}'
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    staging = out_dir / '_staging'
    third_party_dir = staging / '主程序第三方依赖许可'
    collect_third_party_licenses(third_party_dir)

    exe_sha = sha256_of(exe_path)

    # ------------------------------------------------------------------
    # Package 1: Standalone (主程序纯版 ZIP)
    # ------------------------------------------------------------------
    standalone_zip = out_dir / f'FITS-Star-Quality-Selector_v{VERSION}_win64_Standalone.zip'
    standalone_root = f'FITS星点筛选器_v{VERSION}'
    with zipfile.ZipFile(standalone_zip, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.write(exe_path, f'{standalone_root}/FITS星点筛选器.exe', compress_type=zipfile.ZIP_DEFLATED)
        zf.write(install_pdf, f'{standalone_root}/安装指南.pdf', compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr(
            f'{standalone_root}/开源协议与版权声明/开源协议与免责声明.txt',
            standalone_notice_text(exe_sha).encode('utf-8-sig'),
        )
        zf.write(gpl_license, f'{standalone_root}/开源协议与版权声明/LICENSE_FITS星点筛选器_GPL-3.0.txt')
        add_tree_to_zip(zf, third_party_dir, f'{standalone_root}/开源协议与版权声明/主程序第三方依赖许可')

    with zipfile.ZipFile(standalone_zip) as zf:
        assert zf.testzip() is None
        assert hashlib.sha256(zf.read(f'{standalone_root}/FITS星点筛选器.exe')).hexdigest() == exe_sha

    standalone_sha = sha256_of(standalone_zip)
    checksums = [f'{standalone_sha}  {standalone_zip.name}']
    print(f'[OK] Standalone ZIP: {standalone_zip} ({standalone_zip.stat().st_size / 1024 / 1024:.2f} MB)')

    # ------------------------------------------------------------------
    # Package 2: Full Bundle (纯主程序 ZIP + QuickLook 4.6.0 安装版 + 魔改插件 + 安装指南 + 协议声明)
    # ------------------------------------------------------------------
    assets_dir = assets_dir or (workspace / f'_release_assets_v{VERSION}')
    ql_exe = assets_dir / QUICKLOOK_INSTALLER
    plugin_file = assets_dir / PLUGIN_FILE
    ql_license = assets_dir / 'LICENSE_QuickLook_GPL-3.0.txt'
    plugin_license = assets_dir / 'LICENSE_FitsViewer_LGPL-2.1.txt'

    if all(p.is_file() for p in (ql_exe, plugin_file, ql_license, plugin_license)):
        ql_sha = sha256_of(ql_exe)
        plugin_sha = sha256_of(plugin_file)
        bundle_zip = out_dir / f'FITS-Star-Quality-Selector_v{VERSION}_win64_WithQuickLook_Bundle.zip'
        bundle_root = f'FITS星点筛选器_v{VERSION}_含QuickLook完整套装'
        with zipfile.ZipFile(bundle_zip, 'w') as zf:
            zf.write(install_pdf, f'{bundle_root}/00_安装指南（先看我）.pdf', compress_type=zipfile.ZIP_DEFLATED)
            # Store already-compressed binaries cleanly for fast extraction
            zf.write(
                standalone_zip,
                f'{bundle_root}/01_主程序_FITS星点筛选器_v{VERSION}.zip',
                compress_type=zipfile.ZIP_STORED,
            )
            zf.write(
                ql_exe,
                f'{bundle_root}/02_QuickLook安装程序_{QUICKLOOK_VERSION}.exe',
                compress_type=zipfile.ZIP_STORED,
            )
            zf.write(
                plugin_file,
                f'{bundle_root}/03_魔改FITS预览插件_QuickDelete_{PLUGIN_VERSION}.qlplugin',
                compress_type=zipfile.ZIP_STORED,
            )
            zf.writestr(
                f'{bundle_root}/04_开源协议与版权声明/开源协议与免责声明.txt',
                bundle_notice_text(exe_sha, standalone_sha, ql_sha, plugin_sha).encode('utf-8-sig'),
                compress_type=zipfile.ZIP_DEFLATED,
            )
            zf.write(
                gpl_license,
                f'{bundle_root}/04_开源协议与版权声明/LICENSE_FITS星点筛选器_GPL-3.0.txt',
                compress_type=zipfile.ZIP_DEFLATED,
            )
            zf.write(
                ql_license,
                f'{bundle_root}/04_开源协议与版权声明/LICENSE_QuickLook_GPL-3.0.txt',
                compress_type=zipfile.ZIP_DEFLATED,
            )
            zf.write(
                plugin_license,
                f'{bundle_root}/04_开源协议与版权声明/LICENSE_FitsViewer插件_LGPL-2.1.txt',
                compress_type=zipfile.ZIP_DEFLATED,
            )
            add_tree_to_zip(zf, third_party_dir, f'{bundle_root}/04_开源协议与版权声明/主程序第三方依赖许可')

        with zipfile.ZipFile(bundle_zip) as zf:
            assert zf.testzip() is None

        bundle_sha = sha256_of(bundle_zip)
        checksums.append(f'{bundle_sha}  {bundle_zip.name}')
        print(f'[OK] Full Bundle ZIP: {bundle_zip} ({bundle_zip.stat().st_size / 1024 / 1024:.2f} MB)')
    else:
        print(f'[INFO] QuickLook bundle assets not found in {assets_dir}; built Standalone ZIP only.')

    shutil.rmtree(staging)
    sums_path = out_dir / 'SHA256SUMS.txt'
    sums_path.write_text('\n'.join(checksums) + '\n', encoding='utf-8')
    print(f'[OK] Checksums written to {sums_path}:\n' + sums_path.read_text(encoding='utf-8'))


def main() -> int:
    parser = argparse.ArgumentParser(description='Build clean Standalone and WithQuickLook Bundle release archives.')
    parser.add_argument('--assets-dir', type=Path, default=None, help='Directory containing QuickLook installer & plugin.')
    args = parser.parse_args()
    build_releases(args.assets_dir)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
