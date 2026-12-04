"""Verify and launch a Lulu release ZIP through macOS LaunchServices."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import plistlib
import posixpath
import signal
import stat
import subprocess
import tempfile
from zipfile import BadZipFile, ZipFile


BUNDLE_NAME = "Lulu.app"
BUNDLE_ID = "local.lulu.desktoppet"
CPU_TYPES = {0x01000007: "x86_64", 0x0100000C: "arm64"}
THIN_HEADERS = {
    b"\xfe\xed\xfa\xce": "big", b"\xce\xfa\xed\xfe": "little",
    b"\xfe\xed\xfa\xcf": "big", b"\xcf\xfa\xed\xfe": "little",
}
FAT_HEADERS = {
    b"\xca\xfe\xba\xbe": ("big", 20), b"\xbe\xba\xfe\xca": ("little", 20),
    b"\xca\xfe\xba\xbf": ("big", 32), b"\xbf\xba\xfe\xca": ("little", 32),
}
SMOKE_SESSIONS = {
    "desktop": (1800,),
    "orange_fetch": (28000, "--qa-window", "--try-fetch"),
    "cup_story": (9000, "--qa-window", "--try-cup-story"),
}


def clean_environment() -> dict[str, str]:
    allowed = {"HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL"}
    environment = {key: value for key, value in os.environ.items() if key in allowed}
    environment["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    return environment


def run(command, *, timeout=60, check=True):
    return subprocess.run(command, env=clean_environment(), check=check, timeout=timeout,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def extract_bundle(archive: Path, directory: Path) -> Path:
    """Check archive paths before asking ditto to preserve native bundle links."""
    members = set()
    links = set()
    with ZipFile(archive) as zipped:
        for member in zipped.infolist():
            path = PurePosixPath(member.filename)
            if (path.is_absolute() or ".." in path.parts or "\\" in member.filename
                    or not path.parts or path.parts[0] not in {BUNDLE_NAME, "__MACOSX"}):
                raise ValueError(f"Unexpected ZIP path {member.filename!r}")
            if path in members:
                raise ValueError(f"Duplicate ZIP path {member.filename!r}")
            if {part.casefold() for part in path.parts} & {".git", ".venv", ".env", "settings.json"}:
                raise ValueError(f"Local project state in ZIP path {member.filename!r}")
            members.add(path)
            if stat.S_ISLNK(member.external_attr >> 16):
                target = zipped.read(member).decode("utf-8")
                resolved = PurePosixPath(posixpath.normpath(str(path.parent / target)))
                if not target or not resolved.is_relative_to(BUNDLE_NAME):
                    raise ValueError(f"ZIP link leaves the bundle at {member.filename!r}")
                links.add(path)
        if any(any(parent in links for parent in path.parents) for path in members):
            raise ValueError("ZIP contains members beneath a symbolic link")
        corrupt = zipped.testzip()
        if corrupt:
            raise ValueError(f"ZIP checksum failed for {corrupt!r}")

    run(["/usr/bin/ditto", "-x", "-k", str(archive), str(directory)])
    bundle = directory / BUNDLE_NAME
    if not bundle.is_dir() or bundle.is_symlink():
        raise ValueError(f"ZIP must contain {BUNDLE_NAME}")
    for path in bundle.rglob("*"):
        if path.is_symlink() and not path.resolve(strict=True).is_relative_to(bundle):
            raise ValueError(f"Extracted link leaves the bundle at {path.relative_to(bundle)}")
    return bundle


def macho_architectures(path: Path) -> list[str]:
    """Read native Mach-O CPU types without an Xcode dependency."""
    with path.open("rb") as stream:
        magic = stream.read(4)
        if magic in THIN_HEADERS:
            cpu_types = [int.from_bytes(stream.read(4), THIN_HEADERS[magic])]
        elif magic in FAT_HEADERS:
            byte_order, record_size = FAT_HEADERS[magic]
            count = int.from_bytes(stream.read(4), byte_order)
            records = stream.read(count * record_size) if 1 <= count <= 32 else b""
            if not records or len(records) != count * record_size:
                return []
            cpu_types = [int.from_bytes(records[i:i + 4], byte_order)
                         for i in range(0, len(records), record_size)]
        else:
            return []
    return sorted({CPU_TYPES.get(cpu, f"cpu-{cpu:#x}") for cpu in cpu_types})


def inspect_native_code(bundle: Path, executable: Path, architecture: str) -> dict:
    native_files = {}
    for path in (bundle / "Contents").rglob("*"):
        if path.is_file() and not path.is_symlink():
            architectures = macho_architectures(path)
            if architectures:
                native_files[str(path.relative_to(bundle))] = architectures
    executable_architectures = native_files.get(str(executable.relative_to(bundle)), [])
    incompatible = {path: arches for path, arches in native_files.items()
                    if architecture not in arches}
    return {"executable_architectures": executable_architectures,
            "native_file_count": len(native_files), "incompatible_native_files": incompatible,
            "ok": executable_architectures == [architecture] and not incompatible}


def stop_timed_out_smoke(executable: Path) -> None:
    processes = run(["/bin/ps", "-axo", "pid=,command="], check=False)
    for line in processes.stdout.splitlines():
        pid, _, command = line.strip().partition(" ")
        if pid.isdecimal() and command.lstrip().startswith(f"{executable} "):
            try:
                os.kill(int(pid), signal.SIGTERM)
            except ProcessLookupError:
                pass


def smoke_session(bundle: Path, executable: Path, work: Path, name: str,
                  args: tuple, version: str, architecture: str, clips: set[str]) -> dict:
    duration, *flags = args
    diagnostic_path = work / f"{name}.json"
    stderr_path = work / f"{name}.stderr"
    stderr_path.touch()
    command = ["/usr/bin/open", "-n", "-W", "-g", "--stderr", str(stderr_path), str(bundle),
               "--args", "--smoke-ms", str(duration), "--diagnostics", str(diagnostic_path), *flags]
    try:
        result = run(command, timeout=55, check=False)
        launch_status, launch_log = result.returncode, result.stderr
    except subprocess.TimeoutExpired:
        stop_timed_out_smoke(executable)
        launch_status, launch_log = None, "Timed out waiting for the LaunchServices app to close."

    diagnostic = json.loads(diagnostic_path.read_text(encoding="utf-8")) if diagnostic_path.is_file() else {}
    stderr = stderr_path.read_text(encoding="utf-8", errors="replace")
    decoded = diagnostic.get("clips_decoded", [])
    ui = diagnostic.get("ui", {})
    modules = diagnostic.get("module_paths", {})
    python_paths = [*modules.values(), *diagnostic.get("sys_path", [])]
    resource_root = diagnostic.get("resource_root")
    states = diagnostic.get("qa_states", [])
    checks = {
        "launchservices_completed": launch_status == 0,
        "clean_shutdown": ui.get("clean_shutdown") is True,
        "no_python_crash": not any(marker in stderr for marker in (
            "Traceback (most recent call last)", "Fatal Python error", "Exception in Tkinter callback"
        )),
        "version_matches": diagnostic.get("version") == version,
        "runtime_architecture_matches": diagnostic.get("architecture") == architecture,
        "frozen": diagnostic.get("frozen") is True,
        "running_bundle_executable": diagnostic.get("executable") == str(executable),
        "assets_present": (diagnostic.get("assets_present") is True and bool(resource_root)
                           and Path(resource_root).resolve().is_relative_to(bundle)),
        "python_paths_in_bundle": (bool(python_paths) and all(Path(path).resolve().is_relative_to(bundle)
                                                              for path in python_paths)),
        "tcl_tk_in_bundle": all(ui.get(key) and Path(ui[key]).is_dir()
                                and Path(ui[key]).resolve().is_relative_to(bundle)
                                for key in ("tcl_library", "tk_library")),
        "tcl_tk_8_6": all(str(ui.get(key)).startswith("8.6.") for key in ("tcl_patchlevel", "tk_patchlevel")),
        "aqua_window_ready": (ui.get("ready") is True and ui.get("windowing_system") == "aqua"
                              and ui.get("display_count", 0) > 0
                              and len(ui.get("size", [])) == 2 and min(ui["size"]) > 1),
        "cocoa_status_item_ready": ui.get("tray_visible") is True and ui.get("tray_backend") == "cocoa",
        "pymunk_ready": diagnostic.get("physics_ready") is True,
        "all_clips_decoded": set(decoded) == clips and len(decoded) == len(clips)
                             and ui.get("dense_clips") == len(clips),
    }
    if name == "orange_fetch":
        played = [state for state in states if state.get("game_mode") == "fetch"]
        phases = {state.get("game_phase") for state in played}
        checks["orange_fetch_completed"] = {"ready", "flight", "chase", "pickup", "carry", "deliver"} <= phases
    elif name == "cup_story":
        checks["cup_story_progressed"] = {"story-cup-enter", "story-cup-steady", "story-cup-wait"} <= {
            state.get("action") for state in states}
        checks["cup_story_speech_visible"] = any(state.get("bubble_visible") and state.get("speech")
                                                 for state in states)
    return {"ok": all(checks.values()), "checks": checks, "launch_exit_code": launch_status,
            "launch_stderr": launch_log, "application_stderr": stderr, "diagnostics": diagnostic}


def verify(archive: Path, output: Path, architecture: str) -> dict:
    if platform.system() != "Darwin":
        raise ValueError("Run this verifier on macOS in a graphical login session")
    if archive == output:
        raise ValueError("The JSON report path must differ from the release ZIP")
    with archive.open("rb") as stream:
        archive_sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    report = {"archive": str(archive), "archive_sha256": archive_sha256,
              "target_architecture": architecture, "verifier_architecture": platform.machine(),
              "macos_version": platform.mac_ver()[0], "ok": False}
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="lulu-verification-") as folder:
            work = Path(folder).resolve()
            bundle = extract_bundle(archive, work)
            contents = bundle / "Contents"
            plist = plistlib.loads((contents / "Info.plist").read_bytes())
            version = plist["LuluVersion"]
            executable = contents / "MacOS" / "Lulu"
            if (plist.get("CFBundleExecutable") != executable.name or plist.get("CFBundleIdentifier") != BUNDLE_ID
                    or plist.get("LSUIElement") is not True or not os.access(executable, os.X_OK)):
                raise ValueError("Lulu.app metadata or its executable is invalid")
            report["version"] = version
            report["bundle_identifier"] = plist["CFBundleIdentifier"]
            report["minimum_macos"] = plist.get("LSMinimumSystemVersion")
            report["native_code"] = inspect_native_code(bundle, executable, architecture)
            signature = run(["/usr/bin/codesign", "--verify", "--deep", "--strict", "--verbose=2", str(bundle)],
                            check=False)
            identity = run(["/usr/bin/codesign", "-d", "--verbose=4", str(bundle)], check=False)
            report["codesign"] = {"ok": signature.returncode == 0,
                                  "verification": signature.stderr, "identity": identity.stderr}
            if not report["native_code"]["ok"] or not report["codesign"]["ok"]:
                raise ValueError("Bundle architecture or code signature verification failed")
            manifest = contents / "Resources" / "assets" / "lulu" / "clips" / "manifest.json"
            clips = set(json.loads(manifest.read_text(encoding="utf-8"))["clips"])
            if not clips:
                raise ValueError("Bundled clip manifest is empty")
            report["expected_clips"] = len(clips)
            report["sessions"] = {
                name: smoke_session(bundle, executable, work, name, args, version, architecture, clips)
                for name, args in SMOKE_SESSIONS.items()
            }
            report["ok"] = all(session["ok"] for session in report["sessions"].values())
    except (OSError, KeyError, ValueError, RuntimeError, BadZipFile, subprocess.SubprocessError) as error:
        report["error"] = str(error)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="Write a JSON verification report here.")
    parser.add_argument("--arch", choices=sorted(CPU_TYPES.values()), default=platform.machine(),
                        help="Expected package architecture. Defaults to the verifier's architecture.")
    args = parser.parse_args()
    report = verify(args.archive.resolve(), args.output.resolve(), args.arch)
    for name, session in report.get("sessions", {}).items():
        failed = [check for check, ok in session["checks"].items() if not ok]
        print(f"{name}: {'PASS' if not failed else ', '.join(failed)}")
    if "error" in report:
        print(report["error"])
    print(args.output.resolve())
    raise SystemExit(0 if report["ok"] else 1)
