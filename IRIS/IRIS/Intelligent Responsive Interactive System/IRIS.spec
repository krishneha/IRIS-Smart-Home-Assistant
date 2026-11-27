# IRIS.spec — PyInstaller build spec.
#
# Build it (on Windows, in a cmd/powershell prompt, inside this folder):
#     pip install -r requirements.txt
#     pip install pyinstaller
#     pyinstaller IRIS.spec
#
# The finished app appears at:  dist\IRIS\IRIS.exe
# Copy the WHOLE "dist\IRIS" folder when you move it to another PC — not
# just the .exe — it needs the other files PyInstaller put next to it.

block_cipher = None

a = Analysis(
    ['iris.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('devices.example.json', '.'),
        ('devices.json', '.'),
        ('fire_config.example.json', '.'),
        ('web', 'web'),          # PWA frontend, in case server.py is bundled alongside
        ('iot', 'iot'),
    ],
    hiddenimports=[
        # These are the modules PyInstaller's static analysis most commonly
        # misses for this exact dependency set — added explicitly so the
        # built .exe doesn't silently fail at runtime with an ImportError
        # that never showed up while running from source.
        'scipy.io.wavfile',
        'scipy._cyutility',
        'sounddevice',
        '_sounddevice_data',
        'speech_recognition',
        'edge_tts',
        'pygame',
        'pyttsx3',
        'pyttsx3.drivers',
        'pyttsx3.drivers.sapi5',
        'playsound',
        'openai',
        'paho.mqtt.client',
        'websocket',
        'requests',
        'serial',
        'iris_core',
        'iot.controller',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='IRIS',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,          # no black terminal window behind the GUI
    icon='iris_icon.ico',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='IRIS',
)
