"""Real-clock, zero-opacity Tk soak with isolated settings and scripted responses.

This exercises rendering, persistence and widget lifetime without native mouse input
or visible notifications. It does not replace visual, focus, or lock-screen QA.
"""

import argparse
from dataclasses import replace
import gc
import hashlib
import json
from pathlib import Path
import sys
import time
import tkinter as tk
from weakref import WeakSet

from benchmark_lulu import memory_mib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from lulu_pet.companion import Action, begin
from lulu_pet.displays import enable_dpi_awareness
from lulu_pet.life_reminders import ReminderOptions
from lulu_pet.pet_window import PetWindow
from lulu_pet.preferences import load_preferences
from lulu_pet.reminder_window import ReminderWindow
from lulu_pet.session_presence import SessionPresence
from lulu_pet.window_styles import set_noactivate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=3600)
    parser.add_argument("--exercise-settings", action="store_true")
    args = parser.parse_args()
    folder = args.output.parent / (args.output.stem + "-profile")
    folder.mkdir(parents=True, exist_ok=False)
    enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    root.attributes("-alpha", 0)
    errors = []
    root.report_callback_exception = lambda *values: errors.append(str(values))
    pet = PetWindow(root, ROOT / "assets/lulu", settings_path=folder / "settings.json")
    root.attributes("-alpha", 0)
    set_noactivate(root)
    root.deiconify()
    pet.state = replace(pet.state, work_mode=True, quiet_mode=False)
    pet.companion = begin(pet.companion, Action.NONE, time.monotonic())
    pet.life.model.configure(ReminderOptions(water_minutes=1, toilet_minutes=2), time.monotonic())
    pet.life.presence = SessionPresence(lambda: True)
    pet.life.prompt = ReminderWindow(root, pet.life.respond)
    pet.life.prompt.window.attributes("-alpha", 0)
    source_hashes = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in (ROOT / "src").rglob("*.py")}
    start, cpu = time.monotonic(), time.process_time()
    report = {"boundary": __doc__, "source_sha256": source_hashes, "events": [], "samples": [],
              "errors": errors, "status": "running", "requested_seconds": args.seconds,
              "settings_cycles": [], "exercise_settings": args.exercise_settings}
    seen = set()
    editors = WeakSet()
    frame_count = 0
    original = pet._show_current_frame

    def paint():
        nonlocal frame_count
        original()
        frame_count += 1
    pet._show_current_frame = paint

    def save():
        args.output.write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")

    def snapshot():
        report["samples"].append({"seconds": round(time.monotonic()-start, 2), "memory_mib": memory_mib(),
                                  "frames": frame_count, "clip_cache": len(pet.animator.clips.cache),
                                  "photo_cache": len(pet.photo_cache), "photo_cache_bytes": pet.photo_cache_bytes,
                                  "image_count": len(root.tk.call("image", "names")),
                                  "editor_count": len(editors),
                                  "variable_count": len(root.tk.splitlist(root.tk.call("info", "globals", "PY_VAR*"))),
                                  "font_count": len(root.tk.splitlist(root.tk.call("font", "names"))),
                                  "timer_count": len(root.tk.call("after", "info")),
                                  "top_levels": sum(isinstance(w, tk.Toplevel) for w in root.winfo_children())})
        save()
        if not pet.closed:
            root.after(30000, snapshot)

    def respond(token, mode):
        if token != pet.life.model.offer_token:
            errors.append("Offer token changed before scripted response")
            return
        for kind in tuple(pet.life.model.pending):
            response = ("done", "later", "skip")[mode % 3]
            accepted = pet.life.respond(kind, response, token)
            report["events"].append({"token": token, "kind": kind, "response": response, "accepted": accepted})
        if pet.life.away:
            root.after(5000, pet.life.return_from_away)
        save()

    def watch():
        model = pet.life.model
        if model.pending and model.presented_at is not None and model.offer_token not in seen:
            token = model.offer_token
            seen.add(token)
            mode = len(seen) % 4
            if mode == 3:
                report["events"].append({"token": token, "response": "ignore"})
            else:
                root.after(2000, lambda t=token, m=mode: respond(t, m))
        if not pet.closed:
            root.after(250, watch)

    def exercise_settings():
        if pet.closed:
            return
        if not pet.life.model.pending and not pet.life.away and pet.companion.action == Action.NONE:
            pet._open_settings("companion")
            settings = pet.settings_window
            editors.add(settings)
            settings.window.attributes("-alpha", 0)
            settings.reduced_var.set(not pet.preferences.behavior.reduced_motion)
            settings.apply()
            before = pet.life.model.snapshot(time.monotonic(), time.time())
            opened = pet.life.open_preview()
            if opened:
                pet.life.preview.prompt.window.attributes("-alpha", 0)
                for kind in ("water", "toilet", "rest"):
                    pet.life.preview.prompt.buttons[kind, "done"].invoke()
            settings.close()
            pet.life.close_preview()
            loaded = load_preferences(folder / "settings.json")
            report["settings_cycles"].append({"seconds": time.monotonic()-start, "preview": opened,
                "behavior_roundtrip": loaded.behavior == pet.preferences.behavior,
                "away": pet.life.away, "pending": list(pet.life.model.pending),
                "due_before": before.water_due,
                "top_levels_after_close": sum(isinstance(w, tk.Toplevel) for w in root.winfo_children())})
            save()
        root.after(15000, exercise_settings)

    def finish():
        gc.collect()
        snapshot()
        report["retained_editors"] = len(editors)
        report["elapsed_seconds"] = time.monotonic()-start
        report["cpu_one_core_percent"] = 100*(time.process_time()-cpu)/report["elapsed_seconds"]
        report["offers"] = len(seen)
        pet.close()
        loaded = load_preferences(folder / "settings.json")
        report["settings_roundtrip"] = loaded.life_reminders == ReminderOptions(water_minutes=1, toilet_minutes=2)
        report["temp_files"] = [p.name for p in folder.glob(".lulu-*.tmp")]
        report["status"] = "completed"
        warmed = [sample["memory_mib"] for sample in report["samples"] if sample["seconds"] >= min(300, args.seconds/3)]
        report["warm_memory_range_mib"] = [min(warmed), max(warmed)] if warmed else None
        report["ok"] = (not errors and not editors and report["settings_roundtrip"] and not report["temp_files"]
                        and len(seen) >= max(1, args.seconds//600) and all(e.get("accepted", True) for e in report["events"])
                        and all(s["clip_cache"] <= 2 and s["photo_cache"] <= 32 and s["top_levels"] <= (3 if args.exercise_settings else 1)
                                for s in report["samples"]))
        if args.exercise_settings:
            report["ok"] = report["ok"] and sum(row["preview"] for row in report["settings_cycles"]) >= 5 and all(
                row["behavior_roundtrip"] and not row["away"] and not row["pending"] and row["top_levels_after_close"] <= 1
                for row in report["settings_cycles"])
        save()

    save()
    root.after(1000, snapshot)
    root.after(250, watch)
    if args.exercise_settings:
        root.after(15000, exercise_settings)
    root.after(args.seconds*1000, finish)
    root.mainloop()
    print(json.dumps({key: value for key, value in report.items() if key not in {"events", "samples", "source_sha256"}}, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
