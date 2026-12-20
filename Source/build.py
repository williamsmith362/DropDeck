"""Build the native DropDeck app and its XPC helper entirely from the included sources."""
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DECK = ROOT / "DropDeck"
UPSTREAM = ROOT / "boringNotch"
HELPER = ROOT / "BoringNotchXPCHelper"
MEDIA = ROOT / "mediaremote-adapter"
VENDOR = ROOT / "Vendor"
BUNDLE_ID = "org.dropdeck.preview"


def run(*command, env=None):
    try:
        subprocess.run(command, env=env, check=True)
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"{command[0]} failed with exit code {error.returncode}") from None


def sign(path):
    run("codesign", "--force", "--sign", "-", "--timestamp=none", path)


def write_plist(path, info):
    path.write_bytes(plistlib.dumps(info))


def copy_file(src, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    dest.chmod(0o755 if src.stat().st_mode & 0o111 else 0o644)


def library(build, swift, name, package, subfolder=""):
    sources = sorted((VENDOR / package / "Sources" / subfolder).rglob("*.swift"))
    if not sources:
        raise SystemExit("Missing sources for " + name)
    if name == "KeyboardShortcuts":
        # This build ships the shortcut translations inside the application.
        bundle = build / "Localization.swift"
        bundle.write_text("import Foundation\nextension Bundle { static var module: Bundle { .main } }\n")
        sources.append(bundle)
    output = build / ("lib" + name + ".a")
    print("Compiling", name, flush=True)
    run(*swift, "-parse-as-library", "-emit-module", "-emit-module-path", build / (name + ".swiftmodule"),
        "-emit-library", "-static", "-module-name", name, "-o", output, *sources)
    return output


def build_helper(swift, contents):
    name = "BoringNotchXPCHelper"
    bundle = contents / "XPCServices" / (name + ".xpc")
    executable = bundle / "Contents/MacOS" / name
    executable.parent.mkdir(parents=True)
    info = plistlib.loads((HELPER / "Info.plist").read_bytes())
    info.update(CFBundleIdentifier=BUNDLE_ID + "." + name, CFBundleName=name,
                CFBundleExecutable=name, CFBundlePackageType="XPC!", CFBundleVersion="320",
                CFBundleShortVersionString="3.2.0", LSMinimumSystemVersion="14.0")
    write_plist(bundle / "Contents/Info.plist", info)
    run(*swift, "-module-name", name, *sorted(HELPER.glob("*.swift")), "-o", executable)
    sign(bundle)


def copy_media(contents):
    # Reconstruct Apple's versioned framework layout even with ZIP tools that flatten symlinks.
    framework = contents / "Frameworks/MediaRemoteAdapter.framework"
    version = framework / "Versions/A"
    for part in ("MediaRemoteAdapter", "Resources/Info.plist"):
        copy_file(MEDIA / framework.name / "Versions/A" / part, version / part)
    (version / "MediaRemoteAdapter").chmod(0o755)
    (framework / "Versions/Current").symlink_to("A")
    for part in ("Resources", "MediaRemoteAdapter"):
        (framework / part).symlink_to("Versions/Current/" + part)
    sign(framework)
    for item in ("mediaremote-adapter.pl", "MediaRemoteAdapterTestClient"):
        dest = contents / "Resources" / item
        copy_file(MEDIA / item, dest)
        dest.chmod(0o755)
    sign(contents / "Resources/MediaRemoteAdapterTestClient")


def copy_resources(build, contents):
    resources = contents / "Resources"
    resources.mkdir()
    copy_file(DECK / "Resources/Info.plist", contents / "Info.plist")
    for name in ("engine.py", "DropDeck.icns"):
        copy_file(DECK / "Resources" / name, resources / name)
    # Create inert shelf examples without distributing real apps or archives.
    examples = resources / "Examples"
    examples.mkdir()
    with zipfile.ZipFile(examples / "Notch Preview Sample.ipa", "w") as archive:
        info = dict(CFBundleDisplayName="Notch Preview Sample", CFBundleExecutable="Sample",
                    CFBundleIdentifier="example.notch.sample")
        archive.writestr("Payload/Sample.app/Info.plist", plistlib.dumps(info))
        archive.writestr("Payload/Sample.app/Sample", b"Preview only. This file is not executable.")
    with zipfile.ZipFile(examples / "Archive - DropDeck.zip", "w") as archive:
        archive.writestr("README.txt", "Sample archive for the DropDeck shelf.")
    copy_file(UPSTREAM / "boring.m4a", resources / "boring.m4a")
    for name in ("LICENSE", "THIRD_PARTY_LICENSES", "CHANGES.txt"):
        copy_file((ROOT.parent if name == "LICENSE" else ROOT) / name, resources / name)
    for folder in VENDOR.iterdir():
        for license_file in folder.glob("*"):
            if license_file.name.lower() == "license":
                copy_file(license_file, resources / "Licenses" / (folder.name + ".txt"))
    translations = VENDOR / "keyboardshortcuts/Sources/KeyboardShortcuts/Localization"
    for file in translations.glob("*.lproj/Localizable.strings"):
        copy_file(file, resources / file.parent.name / file.name)
    # Use Xcode's asset compiler without changing the user's selected toolchain.
    xcode = Path("/Applications/Xcode.app/Contents/Developer")
    env = os.environ.copy()
    if xcode.is_dir():
        env["DEVELOPER_DIR"] = str(xcode)
    run("xcrun", "actool", UPSTREAM / "Assets.xcassets", "--compile", resources,
        "--platform", "macosx", "--minimum-deployment-target", "14.0",
        "--output-partial-info-plist", build / "Assets.plist", env=env)
    strings = UPSTREAM / "Localizable.xcstrings"
    if strings.is_file():
        # The bundled catalog uses plain string units. Merge its entries with
        # KeyboardShortcuts, which also loads Localizable.strings from Bundle.main.
        tables = {}
        catalog = json.loads(strings.read_text(encoding="utf-8"))
        for key, entry in catalog["strings"].items():
            for locale, record in entry.get("localizations", {}).items():
                value = record.get("stringUnit", {}).get("value")
                if value is not None:
                    tables.setdefault(locale, {})[key] = value
        for locale, table in tables.items():
            dest = resources / (locale + ".lproj") / "Localizable.strings"
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                raw = subprocess.check_output(["/usr/bin/plutil", "-convert", "binary1", "-o", "-", dest])
                table = {**plistlib.loads(raw), **table}
            dest.write_bytes(plistlib.dumps(table, fmt=plistlib.FMT_BINARY))


def build_app(build):
    os.chdir(ROOT)
    build.mkdir(parents=True, exist_ok=True)
    clt = Path("/Library/Developer/CommandLineTools")
    if (clt / "usr/bin/swiftc").exists():
        os.environ["DEVELOPER_DIR"] = str(clt)
    else:
        os.environ["DEVELOPER_DIR"] = "/Applications/Xcode.app/Contents/Developer"
    os.environ["CLANG_MODULE_CACHE_PATH"] = str(build / "Modules")
    swift = ["xcrun", "swiftc", "-swift-version", "5", "-target", platform.machine() + "-apple-macosx14.0",
             "-module-cache-path", build / "Modules", "-whole-module-optimization", "-O", "-suppress-warnings"]
    app = build / "DropDeck Preview.app"
    contents = app / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    print("Preparing artwork and system controls…", flush=True)
    copy_resources(build, contents)
    copy_media(contents)
    build_helper(swift, contents)
    libraries = [
        library(build, swift, "Defaults", "defaults", "Defaults"),
        library(build, swift, "KeyboardShortcuts", "keyboardshortcuts"),
        library(build, swift, "LaunchAtLogin", "launchatlogin-modern"),
        library(build, swift, "SwiftUIIntrospect", "swiftui-introspect"),
        library(build, swift, "AsyncXPCConnection", "asyncxpcconnection"),
        library(build, swift, "MacroVisionKit", "macrovisionkit"),
        library(build, swift, "SkyLightWindow", "skylightwindow"),
        library(build, swift, "Lottie", "lottie"),
    ]
    print("Building the notch and IPA installer…", flush=True)
    run("xcrun", "clang", "-fobjc-arc", "-fblocks", "-O2", "-Wno-deprecated-declarations",
        "-mmacosx-version-min=14.0", "-c", DECK / "DDSigner.m", "-o", build / "DDSigner.o")
    sources = sorted(UPSTREAM.rglob("*.swift")) + sorted(DECK.glob("*.swift"))
    run(*swift, "-parse-as-library", "-module-name", "DropDeck", "-I", build,
        "-import-objc-header", DECK / "DDSigner.h", *sources, *libraries, build / "DDSigner.o",
        "-framework", "Cocoa", "-framework", "CoreGraphics", "-framework", "Security",
        "-framework", "ServiceManagement", "-framework", "QuartzCore", "-framework", "IOKit", "-o", contents / "MacOS/DropDeckPreview")
    sign(app)
    run("codesign", "--verify", "--deep", "--strict", app)
    print("Built and verified", app, flush=True)


if __name__ == "__main__":
    build_app(Path(sys.argv[1]).resolve())
