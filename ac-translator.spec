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
    excludes=["tkinter", "pytest", "setuptools"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ACTranslator", console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="ACTranslator", upx=False)

# 配布物に同梱する部品のライセンス文を集める
import shutil
import sys
from importlib.metadata import distribution

licenses = os.path.join(DISTPATH, "ACTranslator", "licenses")
shutil.rmtree(licenses, ignore_errors=True)
shutil.copytree("licenses", licenses)
shutil.copy("LICENSE", os.path.join(DISTPATH, "ACTranslator", "LICENSE.txt"))
shutil.copy(os.path.join(sys.base_prefix, "LICENSE.txt"), os.path.join(licenses, "Python.txt"))
for name in (
    "httpx", "httpcore", "h11", "anyio", "idna", "certifi", "keyring", "jaraco.classes", "jaraco.context",
    "jaraco.functools", "more-itertools", "pywin32-ctypes", "typing_extensions", "pyinstaller",
):
    dist = distribution(name)
    found = [p for p in dist.files if p.name.upper().startswith(("LICENSE", "COPYING", "NOTICE"))]
    if not found:
        raise SystemExit(f"{name} のライセンス文が見つかりません。")
    for p in found:
        shutil.copy(p.locate(), os.path.join(licenses, f"{name}-{p.name}"))
