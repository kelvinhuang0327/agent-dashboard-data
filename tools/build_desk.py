"""Build an on-demand Mac app, linked to the current trusted checkout and interpreter."""
import argparse
import hashlib
import plistlib
import subprocess
import sys
from pathlib import Path


def build_id(root: Path) -> str:
    """Fingerprint app and served UI sources without embedding local paths."""
    hasher = hashlib.sha256()
    files = sorted(path for path in (root / "tools").iterdir()
                   if path.is_file() and path.suffix in {".py", ".js", ".html", ".swift"})
    for path in files:
        name = path.name
        hasher.update(name.encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(path.read_bytes())
        hasher.update(b"\0")
    return "local-" + hasher.hexdigest()[:16]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new .app path outside the repository")
    parser.add_argument("--register", type=Path, help="optional existing private local verification register")
    parser.add_argument("--trial", type=Path, help="open only an existing isolated, synthetic trial")
    parser.add_argument("--preview-home", type=Path, help="isolated private directory for a local preview")
    args = parser.parse_args()
    app = args.output.resolve()
    root = Path(__file__).resolve().parents[1]
    if app.suffix != ".app" or root in app.parents or app.exists():
        parser.error("choose a new .app path outside the repository")
    binary = app / "Contents/MacOS/DecisionDesk"
    info = dict(CFBundleExecutable=binary.name, CFBundleName="任務與裁定", CFBundlePackageType="APPL",
                CFBundleIdentifier="local.agentdashboard.DecisionDesk", CFBundleVersion="1",
                NSHighResolutionCapable=True,
                DeskBuildID=build_id(root), DeskRoot=str(root), DeskPython=sys.executable)
    if args.preview_home:
        preview = args.preview_home.resolve()
        if not preview.is_dir() or root in preview.parents:
            parser.error("preview home must be an existing separate directory")
        info.update(DeskPreviewHome=str(preview), CFBundleIdentifier="local.agentdashboard.PreviewDesk",
                    CFBundleName="任務與裁定預覽")
    if args.trial:
        folder = args.trial.resolve()
        if args.register or root in folder.parents or not (folder / "trial.json").is_file():
            parser.error("trial requires a separate existing test directory and no real register")
        info.update(DeskTrial=str(folder), CFBundleIdentifier="local.agentdashboard.TrialDesk",
                    CFBundleName="總管試送")
    if args.register:
        reg = args.register.resolve()
        if not reg.is_file() or root in reg.parents:
            parser.error("register must be a private file outside the repository")
        info["DeskRegister"] = str(reg)
    binary.parent.mkdir(parents=True)
    subprocess.run([sys.executable, "-B", "-m", "tools.desk_native", "--build"], cwd=root, check=True)
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    subprocess.run(["/usr/bin/swiftc", "-swift-version", "5", "-parse-as-library", str(root / "tools/Desk.swift"),
                    "-o", str(binary)], check=True)
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(app)], check=True)
    print(app)


if __name__ == "__main__":
    main()
