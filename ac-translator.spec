# -*- mode: python ; coding: utf-8 -*-
import os

# ビルドは出力先を作り直すので、そこにある利用者のデータを消さないようにする
if os.path.exists(os.path.join(DISTPATH, "ACTranslator", "data")):
    raise SystemExit("dist/ACTranslator/data があります。退避してからビルドしてください。")

a = Analysis(
    ["src/ac_translator/__main__.py"],
    pathex=["src"],
    # keyring はバックエンドを実行時に探すので明示する
    hiddenimports=["keyring.backends.Windows", "win32ctypes.core"],
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ACTranslator", console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="ACTranslator", upx=False)
