from importlib.metadata import distribution
from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_delvewheel_libs_directory


project = Path(SPECPATH).parent
source = project / "src" / "sayso"
web = source / "web"
build = project / "build"

python_root = Path(sys.base_prefix)
python_license = next(
    (python_root / name for name in ("LICENSE.txt", "LICENSE_PYTHON.txt")
     if (python_root / name).is_file()),
    None,
)
if python_license is None:
    raise SystemExit("The Python installation is missing its LICENSE.txt or LICENSE_PYTHON.txt.")

assets = [
    (str(project / "VERSION"), "."),
    (str(project / "THIRD-PARTY.txt"), "."),
    (str(python_license), "licenses/Python"),
    (str(Path(SPECPATH) / "notices" / "proxy-tools-LICENSE.txt"), "licenses/proxy-tools"),
    (str(build / "native" / "ChatContext.exe"), "native"),
    (str(build / "native" / "VoiceOverlay.dll"), "native"),
    (str(web / "icons"), "web/icons"),
]
assets.extend(
    (str(path), "web")
    for pattern in ("*.html", "*.css", "*.js")
    for path in sorted(web.glob(pattern))
)
for package in ("webview", "pythonnet", "clr_loader"):
    assets.extend(collect_data_files(package))
assets.extend(collect_data_files("opencc", includes=["clib/share/opencc/*.ocd2", "clib/share/opencc/t2s.json"]))
assets, libraries = collect_delvewheel_libs_directory("opencc", datas=assets)

for package in (
    "PyInstaller", "pywebview", "pythonnet", "clr-loader", "cffi",
    "bottle", "typing-extensions", "pycparser", "setuptools", "packaging", "OpenCC",
):
    metadata = distribution(package)
    assets.extend(
        (str(metadata.locate_file(file)), f"licenses/{package}/{file.parent.as_posix()}")
        for file in metadata.files or ()
        if file.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE"))
        and metadata.locate_file(file).is_file()
    )

analysis = Analysis(
    [str(source / "server.py")],
    pathex=[str(source)],
    datas=assets,
    binaries=libraries,
    hiddenimports=["webview.platforms.winforms", "webview.platforms.edgechromium"],
    excludes=[
        "PyQt5", "PyQt6", "PySide2", "PySide6", "tkinter",
        "webview.platforms.qt", "webview.platforms.gtk", "webview.platforms.cocoa",
        "webview.platforms.cef",
    ],
)
archive = PYZ(analysis.pure)
executable = EXE(
    archive, analysis.scripts, analysis.binaries, analysis.datas, [],
    name="Sayso",
    console=False,
    upx=False,
    version=str(build / "windows-version.txt"),
    icon=str(web / "icons" / "brand.ico"),
)
