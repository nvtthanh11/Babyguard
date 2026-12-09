# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

BASE = os.path.abspath('.')

# Chỉ lấy các tệp giao diện web sạch trong static/ (loại bỏ hoàn toàn .zip/.dmg/.pkg/.apk/.aab và static/download/)
EXCLUDED_STATIC_EXTS = {'.zip', '.dmg', '.pkg', '.apk', '.aab', '.mp4', '.bak', '.exe', '.msi'}
static_datas = []
for root, dirs, files in os.walk('static'):
    dirs[:] = [d for d in dirs if d != 'download' and not d.startswith('.')]
    for fn in files:
        if fn.startswith('.') or fn.startswith('demo_'):
            continue
        if os.path.splitext(fn)[1].lower() in EXCLUDED_STATIC_EXTS:
            continue
        full = os.path.join(root, fn)
        static_datas.append((full, root))

datas = [
    ('templates', 'templates'),
    ('music', 'music'),
    ('medical_knowledge', 'medical_knowledge'),
    ('config.example.json', '.'),
    ('clinical_guidelines.json', '.'),
    ('version.json', '.'),
    ('THIRD_PARTY_LICENSES.txt', '.'),
    ('HUONG_DAN_SU_DUNG.md', '.'),
    ('User_Guide_EN.md', '.'),
    ('models/yolox_tiny.onnx', 'models'),
    ('models/rtmpose_s.onnx', 'models'),
    ('models/face_detection_yunet.onnx', 'models'),
    ('models/face_landmarker.task', 'models'),
    ('models/depth_anything_v2_small.onnx', 'models'),
    ('models/silero_vad.onnx', 'models'),
    ('models/yamnet.onnx', 'models'),
    ('models/yamnet_class_map.csv', 'models'),
]
datas = [(src, dst) for src, dst in datas if os.path.exists(src)] + static_datas

binaries = []
for pkg in ('onnxruntime', 'mediapipe', '_sounddevice_data'):
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass
    try:
        binaries += collect_dynamic_libs(pkg)
    except Exception:
        pass

hiddenimports = [
    'uvicorn.logging',
    'uvicorn.loops',
    'uvicorn.loops.auto',
    'uvicorn.protocols',
    'uvicorn.protocols.http',
    'uvicorn.protocols.http.auto',
    'uvicorn.protocols.websockets',
    'uvicorn.protocols.websockets.auto',
    'uvicorn.lifespan',
    'uvicorn.lifespan.on',
    'multipart',
    'python_multipart',
    'app_paths',
    'rtmlib',
    'onnxruntime',
    'mediapipe',
    'sounddevice',
    'webview',
    'ptz_controller',
    'objc',
    'Cocoa',
    'WebKit',
    'Quartz',
    'scipy.signal',
    'scipy.ndimage',
    'PIL.Image',
]
try:
    hiddenimports += collect_submodules('rtmlib')
except Exception:
    pass

a = Analysis(
    ['main.py'],
    pathex=[BASE],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'torch', 'torchvision', 'torchaudio', 'ultralytics',
        'tensorflow', 'keras', 'tensorboard',
        'llvmlite', 'numba', 'pyarrow', 'pandas', 'grpc', 'Cython', 'lxml',
        'tkinter', 'pytest', 'IPython', 'jupyter', 'notebook',
        'PyQt5', 'PyQt6', 'PySide2', 'PySide6',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='BabyGuard AI',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='BabyGuard AI',
)
app = BUNDLE(
    coll,
    name='BabyGuard AI.app',
    icon='AppIcon.icns' if os.path.exists('AppIcon.icns') else None,
    bundle_identifier='site.babyguard.ai',
    info_plist={
        'CFBundleName': 'BabyGuard AI',
        'CFBundleDisplayName': 'BabyGuard AI',
        'CFBundleShortVersionString': '3.1.0',
        'CFBundleVersion': '3.1.0',
        'NSHighResolutionCapable': True,
        'LSMinimumSystemVersion': '12.0',
        'NSCameraUsageDescription': 'BabyGuard AI cần quyền truy cập Camera để giám sát tư thế ngủ, nhịp thở và an toàn cho bé 100% cục bộ.',
        'NSMicrophoneUsageDescription': 'BabyGuard AI cần quyền truy cập Micro để nhận diện tiếng khóc, ho, sặc và hỗ trợ đàm thoại 2 chiều.',
        'NSLocalNetworkUsageDescription': 'BabyGuard AI cần kết nối mạng nội bộ để xem camera trên điện thoại trong nhà.',
    },
)
