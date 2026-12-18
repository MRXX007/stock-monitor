# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 构建配置：单文件 EXE，无控制台，轻量快速。

体积/启动优化：
  - 不使用 collect_submodules 全量收集 Qt 子模块，改由 PySide6 官方 hook
    按实际 import 精确打包，显著减小体积。
  - excludes 排除所有未使用的重型模块。
  - upx 压缩（本机有 upx 时生效）。
"""
block_cipher = None

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[],          # PySide6 hook 自动发现，避免全量收集膨胀
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'matplotlib', 'numpy', 'pandas', 'scipy', 'PIL', 'cv2',
        'PyQt5', 'tkinter', 'IPython', 'jupyter', 'pytest',
        'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets',
        'PySide6.Qt3DCore', 'PySide6.Qt3DRender', 'PySide6.Qt3DInput',
        'PySide6.QtMultimedia', 'PySide6.QtMultimediaWidgets',
        'PySide6.QtQuick', 'PySide6.QtQuick3D', 'PySide6.QtQuickWidgets',
        'PySide6.QtQml', 'PySide6.QtCharts', 'PySide6.QtDataVisualization',
        'PySide6.QtNetworkAuth', 'PySide6.QtBluetooth', 'PySide6.QtNfc',
        'PySide6.QtPositioning', 'PySide6.QtSensors', 'PySide6.QtSerialPort',
        'PySide6.QtSql', 'PySide6.QtTest', 'PySide6.QtWebChannel',
        'PySide6.QtWebSockets', 'PySide6.QtDesigner', 'PySide6.QtHelp',
        'PySide6.QtOpenGL', 'PySide6.QtOpenGLWidgets', 'PySide6.QtPdf',
        'PySide6.QtPdfWidgets', 'PySide6.QtRemoteObjects', 'PySide6.QtScxml',
        'PySide6.QtStateMachine', 'PySide6.QtSvg', 'PySide6.QtSvgWidgets',
        'PySide6.QtTextToSpeech', 'PySide6.QtUiTools', 'PySide6.QtVoice',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# PySide6 官方 hook 会把整套 Qt 运行时都带进来，excludes 只挡 Python 模块，
# 挡不住 DLL/插件。这里按文件名裁剪应用未使用的 Qt 模块，单文件体积可降 30% 左右。
_DROP_EXACT = {
    'PySide6\\Qt6Pdf.dll', 'PySide6\\Qt6Qml.dll', 'PySide6\\Qt6QmlMeta.dll',
    'PySide6\\Qt6QmlModels.dll', 'PySide6\\Qt6QmlWorkerScript.dll',
    'PySide6\\Qt6Quick.dll', 'PySide6\\Qt6Svg.dll',
    'PySide6\\Qt6VirtualKeyboard.dll', 'PySide6\\Qt6OpenGL.dll',
    'PySide6\\opengl32sw.dll',
    'PySide6\\plugins\\generic\\qtuiotouchplugin.dll',
    'PySide6\\plugins\\iconengines\\qsvgicon.dll',
    'PySide6\\plugins\\imageformats\\qgif.dll',
    'PySide6\\plugins\\imageformats\\qicns.dll',
    'PySide6\\plugins\\imageformats\\qico.dll',
    'PySide6\\plugins\\imageformats\\qjpeg.dll',
    'PySide6\\plugins\\imageformats\\qpdf.dll',
    'PySide6\\plugins\\imageformats\\qsvg.dll',
    'PySide6\\plugins\\imageformats\\qtga.dll',
    'PySide6\\plugins\\imageformats\\qtiff.dll',
    'PySide6\\plugins\\imageformats\\qwbmp.dll',
    'PySide6\\plugins\\imageformats\\qwebp.dll',
    'PySide6\\plugins\\networkinformation\\qnetworklistmanager.dll',
    'PySide6\\plugins\\platforminputcontexts\\qtvirtualkeyboardplugin.dll',
    'PySide6\\plugins\\platforms\\qdirect2d.dll',
    'PySide6\\plugins\\platforms\\qminimal.dll',
    'PySide6\\plugins\\platforms\\qoffscreen.dll',
}
a.binaries = [
    b for b in a.binaries
    if str(b[0]).replace('/', '\\') not in _DROP_EXACT
]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='学习小助手',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)

# GitHub Actions 在线构建：直接输出到 dist 根目录（exe 与 _internal 同级），
# 便于工作流压缩为 stock-monitor-win64.zip；本地构建仍输出到 dist/学习小助手/ 暂存目录。
import os as _os
_coll_name = '.' if _os.environ.get('GITHUB_ACTIONS') == 'true' else '学习小助手'
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    name=_coll_name,
)
