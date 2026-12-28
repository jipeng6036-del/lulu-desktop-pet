"""Native EXE acceptance with process-bound input, real screen captures and isolated profiles."""

import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from PIL import ImageGrab


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from lulu_pet.preferences import load_preferences
from lulu_pet.version import QA_WINDOW_TITLE

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.DWORD, ctypes.POINTER(ctypes.c_ulong)]
user32.SetProcessDpiAwarenessContext.argtypes = [wintypes.HANDLE]
user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                   ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = (("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)))


class INPUTUNION(ctypes.Union):
    _fields_ = (("mi", MOUSEINPUT),)


class INPUT(ctypes.Structure):
    _fields_ = (("type", wintypes.DWORD), ("union", INPUTUNION))


def enable_dpi():
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except OSError:
        pass


def process_path(pid):
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return str(Path(buffer.value).resolve())
        return None
    finally:
        kernel32.CloseHandle(handle)


def windows_for(pid, title=None):
    found = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(handle, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value != pid or not user32.IsWindowVisible(handle):
            return True
        length = user32.GetWindowTextLengthW(handle)
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, buffer, length + 1)
        if title is None or title in buffer.value:
            rect = wintypes.RECT()
            user32.GetWindowRect(handle, ctypes.byref(rect))
            found.append({"hwnd": handle, "title": buffer.value,
                          "rect": [rect.left, rect.top, rect.right, rect.bottom]})
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return found


EXPECTED_PID = None


def target_window(process, exe, title):
    global EXPECTED_PID
    if process.poll() is not None:
        raise RuntimeError("Test EXE exited before native input")
    if process_path(process.pid) != str(exe.resolve()):
        raise RuntimeError("Test process path does not match the candidate EXE")
    matches = windows_for(process.pid, title)
    if len(matches) != 1:
        raise RuntimeError(f"Expected one {title!r} window for test PID {process.pid}, got {matches}")
    EXPECTED_PID = process.pid
    return matches[0]


def optional_window(process, exe, title):
    try:
        return target_window(process, exe, title)
    except RuntimeError as error:
        if "Expected one" in str(error) and "got []" in str(error):
            return None
        raise


def client_origin(window):
    point = wintypes.POINT(0, 0)
    if not user32.ClientToScreen(window["hwnd"], ctypes.byref(point)):
        raise RuntimeError("ClientToScreen failed")
    rect = wintypes.RECT()
    if not user32.GetClientRect(window["hwnd"], ctypes.byref(rect)):
        raise RuntimeError("GetClientRect failed")
    return point.x, point.y, rect.right - rect.left, rect.bottom - rect.top


def send_mouse(x, y, flags=0):
    if flags & 0x0002 and EXPECTED_PID is not None:
        owner = wintypes.DWORD()
        handle = user32.WindowFromPoint(wintypes.POINT(x, y))
        user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value != EXPECTED_PID:
            raise RuntimeError(f"Mouse-down target belongs to PID {owner.value}, expected {EXPECTED_PID}")
    if not user32.SetCursorPos(x, y):
        raise RuntimeError("SetCursorPos failed")
    actual = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(actual)) or (actual.x, actual.y) != (x, y):
        raise RuntimeError(f"Cursor readback is {(actual.x, actual.y)}, expected {(x, y)}")
    if flags:
        user32.mouse_event(flags, 0, 0, 0, None)


def click(x, y):
    send_mouse(x, y)
    time.sleep(0.04)
    send_mouse(x, y, 0x0002)
    time.sleep(0.07)
    send_mouse(x, y, 0x0004)
    time.sleep(0.12)


def drag(points):
    start = points[0]
    send_mouse(*start)
    time.sleep(0.05)
    send_mouse(*start, 0x0002)
    time.sleep(0.12)
    for point in points[1:]:
        send_mouse(*point)
        time.sleep(0.055)


def release(point):
    send_mouse(*point, 0x0004)
    time.sleep(0.2)


def capture(path, rect=None):
    image = ImageGrab.grab(bbox=rect, all_screens=True) if rect else ImageGrab.grab(all_screens=True)
    image.save(path)
    return str(path)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def wait_action(path, action, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        states = read_json(path).get("qa_states", [])
        if states and states[-1].get("action") == action:
            return states[-1]
        time.sleep(0.05)
    raise TimeoutError(f"Action {action!r} was not observed in the real EXE diagnostics")


def completed_drag_capture(inputs):
    """A tap or a release from a later gesture cannot witness a completed drag."""
    pressed = held = False
    for item in inputs:
        event = item.get("event")
        if event == "4":
            pressed, held = True, False
        elif pressed and event == "6" and item.get("dragging") is True:
            held |= item.get("grabbed") is True or item.get("native_capture") is True
        elif event == "5":
            if (held and item.get("outcome") == "released"
                    and item.get("dragging") is False and item.get("grabbed") is False
                    and item.get("native_capture") is False):
                return True
            pressed = held = False
    return False


def reactions(exe, work, work_mode=False):
    work.mkdir(parents=True)
    diagnostic = work / "runtime.json"
    environment = isolated_environment(work / "profile")
    command = [str(exe), "--qa-window", "--smoke-ms", "90000", "--diagnostics", str(diagnostic)]
    if work_mode:
        command.append("--qa-work-mode")
    process = subprocess.Popen(command, cwd=work, env=environment, creationflags=subprocess.CREATE_NO_WINDOW)
    events = []
    try:
        deadline = time.monotonic() + 30
        while not read_json(diagnostic).get("ui", {}).get("ready"):
            if time.monotonic() > deadline:
                raise TimeoutError("QA window did not become ready")
            time.sleep(0.1)
        pet = target_window(process, exe, QA_WINDOW_TITLE)
        if not user32.SetWindowPos(pet["hwnd"], 0, 500, 120, 0, 0, 0x0015):
            raise RuntimeError("Could not move the QA window away from the formal pet")
        time.sleep(0.3)
        pet = target_window(process, exe, QA_WINDOW_TITLE)
        x, y, width, height = client_origin(pet)
        point = lambda nx, ny: (round(x + nx * width), round(y + ny * height))
        capture(work / "initial.png", pet["rect"])

        pouch = point(0.32, 0.70)
        click(*pouch)
        events.append({"native": "pouch click", "point": pouch})
        wait_action(diagnostic, "proud_orange", 8)
        pet = target_window(process, exe, QA_WINDOW_TITLE)
        capture(work / "proud.png", pet["rect"])
        time.sleep(0.15)
        capture(work / "proud-02.png", pet["rect"])
        wait_action(diagnostic, "none", 3)

        head = point(0.50, 0.27)
        send_mouse(*head)
        time.sleep(0.05)
        send_mouse(*head, 0x0002)
        time.sleep(0.16)
        for offset in (9, -9):
            send_mouse(head[0] + offset, head[1])
            time.sleep(0.14)
        release((head[0] - 9, head[1]))
        events.append({"native": "two gentle head strokes and release", "point": head})
        wait_action(diagnostic, "happy_wiggle", 5)
        time.sleep(1.1)
        pet = target_window(process, exe, QA_WINDOW_TITLE)
        for index in range(8):
            capture(work / ("happy.png" if index == 0 else f"happy-{index + 1:02d}.png"), pet["rect"])
            time.sleep(0.05)
        wait_action(diagnostic, "none", 3)

        send_mouse(*head)
        time.sleep(0.05)
        send_mouse(*head, 0x0002)
        time.sleep(0.16)
        for offset in (9, -9, 9, -9, 9, -9):
            send_mouse(head[0] + offset, head[1])
            time.sleep(0.14)
        release((head[0] - 9, head[1]))
        events.append({"native": "six gentle head strokes and release", "point": head})
        wait_action(diagnostic, "shy_glance", 5)
        pet = target_window(process, exe, QA_WINDOW_TITLE)
        capture(work / "shy.png", pet["rect"])
        time.sleep(0.15)
        capture(work / "shy-02.png", pet["rect"])
        time.sleep(0.15)
        capture(work / "shy-03.png", pet["rect"])

        x, y, width, height = client_origin(pet)
        start = (round(x + width * 0.50), round(y + height * 0.27))
        end = (start[0] + 120, start[1] + 80)
        points = [(start[0] + round(120 * step / 8), start[1] + round(80 * step / 8)) for step in range(9)]
        drag(points)
        capture(work / "drag-interrupt.png")
        release(end)
        events.append({"native": "drag shy reaction and release", "start": start, "end": end})
        time.sleep(0.8)
        capture(work / "after-drag.png")

        data = read_json(diagnostic)
        states = data.get("qa_states", [])
        actions = [state.get("action") for state in states]
        inputs = data.get("qa_inputs", [])
        positions = [item.get("position") for item in inputs]
        checks = {
            "work_mode_active": not work_mode or bool(states) and all(state.get("work_mode") for state in states),
            "immediate_manual_feedback": not work_mode or "cuddle" not in actions,
            "feed_observed": "feed" in actions,
            "happy_observed": "happy_wiggle" in actions,
            "proud_observed": "proud_orange" in actions,
            "shy_observed": "shy_glance" in actions,
            "native_press_motion_release": all(any(item.get("event") == event for item in inputs)
                                                for event in ("4", "6", "5")),
            "drag_grabbed_and_released": completed_drag_capture(inputs),
            "window_moved": len(set(map(tuple, positions))) > 1,
            "screen_captures": all((work / name).is_file() for name in
                                   ("initial.png", "happy.png", "proud.png", "shy.png", "drag-interrupt.png", "after-drag.png")),
        }
        report = {"mode": "reactions", "exe": str(exe), "exe_sha256": hashlib.sha256(exe.read_bytes()).hexdigest(),
                  "pid": process.pid, "events": events, "checks": checks, "actions": actions,
                  "native_input_count": len(inputs), "ok": all(checks.values())}
        (work / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=10)


def isolated_environment(profile):
    profile.mkdir(parents=True, exist_ok=True)
    environment = {key: value for key, value in os.environ.items() if key.upper() in {
        "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "APPDATA", "USERPROFILE", "COMSPEC",
        "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS"}}
    environment["PATH"] = str(Path(os.environ["SYSTEMROOT"]) / "System32")
    environment["LOCALAPPDATA"] = str(profile.resolve())
    return environment


def reminders(exe, work, only=None, commands=None):
    work.mkdir(parents=True)
    profile = work / "profile"
    preferences_dir = profile / "LuluPet"
    preferences_dir.mkdir(parents=True)
    settings = json.loads((ROOT / "tests/fixtures/settings-v35.json").read_text(encoding="utf-8"))
    settings.update({"quiet_mode": False, "work_mode": False, "chase_enabled": False, "break_minutes": 0,
                     "position": [1200, 650], "interaction_frequency": "quiet",
                     "water_enabled": only in (None, "water"), "toilet_enabled": only in (None, "toilet")})
    settings["behavior"] = {"preferred": "touch", "less": "play", "reduced_motion": False, "speech_enabled": False}
    settings["life_reminders"].update({"water_enabled": only in (None, "water"), "water_minutes": 1,
                                       "toilet_enabled": only in (None, "toilet"), "toilet_minutes": 1,
                                       "schedule_enabled": False, "weekdays_only": False,
                                       "private_toilet": False, "standard_window": False,
                                       "display_size": "prominent", "display_position": "top_center"})
    settings_path = preferences_dir / "settings.json"
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    load_preferences(settings_path)
    diagnostic = work / "runtime.json"
    process = subprocess.Popen([str(exe), "--diagnostics", str(diagnostic)], cwd=work,
                               env=isolated_environment(profile), creationflags=subprocess.CREATE_NO_WINDOW)
    report = {"mode": "reminders", "exe": str(exe), "exe_sha256": hashlib.sha256(exe.read_bytes()).hexdigest(),
              "pid": process.pid, "profile": str(profile), "events": [], "errors": [], "ok": False}
    try:
        ready_deadline = time.monotonic() + 30
        while not read_json(diagnostic).get("ui", {}).get("ready"):
            if time.monotonic() > ready_deadline or process.poll() is not None:
                raise TimeoutError("Normal reminder EXE did not become ready")
            time.sleep(0.1)
        pet = target_window(process, exe, "水豚噜噜")
        if not user32.SetWindowPos(pet["hwnd"], 0, 1200, 650, 0, 0, 0x0015):
            raise RuntimeError("Could not place the isolated reminder pet")
        deadline = time.monotonic() + 90
        prompt = None
        while time.monotonic() < deadline:
            prompt = optional_window(process, exe, "噜噜生活提醒")
            if prompt:
                break
            time.sleep(0.25)
        if prompt is None:
            raise TimeoutError("Real one-minute reminder did not appear within 90 seconds")
        pet = target_window(process, exe, "水豚噜噜")
        capture(work / "desktop-ready.png")
        capture(work / "prompt-ready.png", prompt["rect"])
        capture(work / "pet-ready.png", pet["rect"])
        report["prompt_rect"] = prompt["rect"]
        report["pet_rect"] = pet["rect"]
        report["foreground_at_prompt"] = user32.GetForegroundWindow()
        report["status"] = "awaiting-native-commands"
        (work / "state.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if commands is not None:
            (work / "command-01.json").write_bytes(commands.read_bytes())

        finished = False
        for index in range(1, 13):
            command_path = work / f"command-{index:02d}.json"
            deadline = time.monotonic() + 300
            while not command_path.exists() and time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError("Reminder EXE exited while awaiting native commands")
                time.sleep(0.1)
            if not command_path.exists():
                raise TimeoutError("Native command file did not arrive")
            command = json.loads(command_path.read_text(encoding="utf-8"))
            for action in command.get("actions", []):
                target_window(process, exe, "水豚噜噜")
                operation = action.get("op")
                if operation == "click":
                    before = user32.GetForegroundWindow()
                    click(*action["point"])
                    time.sleep(action.get("wait", 0.6))
                    event = {"op": "click", "name": action.get("name"), "point": action["point"],
                             "foreground_before": before, "foreground_after": user32.GetForegroundWindow()}
                elif operation == "capture":
                    event = {"op": "capture", "name": action.get("name")}
                elif operation == "finish":
                    finished = True
                    event = {"op": "finish", "name": action.get("name")}
                else:
                    raise ValueError(f"Unknown native operation: {operation}")
                capture(work / f"desktop-{index:02d}-{len(report['events']):02d}.png")
                prompt_now = optional_window(process, exe, "噜噜生活提醒")
                if prompt_now:
                    capture(work / f"prompt-{index:02d}-{len(report['events']):02d}.png", prompt_now["rect"])
                current_settings = read_json(settings_path)
                event["reminder_visible"] = prompt_now is not None
                event["reminder_state"] = current_settings.get("reminder_state")
                event["bond"] = current_settings.get("bond")
                report["events"].append(event)
                (work / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                if finished:
                    break
            if finished:
                break
        report["status"] = "finished" if finished else "missing-finish"
        report["ok"] = finished and not report["errors"]
        (work / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    except Exception as error:
        report["errors"].append(str(error))
        report["status"] = "failed"
        (work / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        raise
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=10)
        report["test_process_closed"] = process.poll() is not None
        (work / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--mode", choices=("reactions", "reminders"), required=True)
    parser.add_argument("--only", choices=("water", "toilet"))
    parser.add_argument("--commands", type=Path)
    parser.add_argument("--work-mode", action="store_true")
    args = parser.parse_args()
    exe = args.exe.resolve(strict=True)
    work = args.work.resolve()
    if work.exists():
        raise FileExistsError("Use a fresh native QA work directory")
    enable_dpi()
    if args.mode == "reactions":
        return reactions(exe, work, args.work_mode)
    return reminders(exe, work, args.only, args.commands.resolve(strict=True) if args.commands else None)


if __name__ == "__main__":
    raise SystemExit(main())
