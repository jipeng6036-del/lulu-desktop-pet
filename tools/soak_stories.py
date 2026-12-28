"""Real-clock isolated Tk soak; scripted story responses, no native input."""

import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import sys
import time
import tkinter as tk
import traceback

if __package__:
    from .benchmark_lulu import memory_mib
else:
    from benchmark_lulu import memory_mib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from lulu_pet.companion import Action
from lulu_pet.displays import enable_dpi_awareness
from lulu_pet.ground_game import GroundPhase
from lulu_pet.life_reminders import ReminderOptions
from lulu_pet.pet_window import PetWindow
from lulu_pet.preferences import load_preferences
from lulu_pet.reminder_window import ReminderWindow
from lulu_pet.speech import SpeechBubble
from lulu_pet.session_presence import SessionPresence
from lulu_pet.window_styles import set_noactivate


def episode_due_for_evaluation(action, game_active, seconds):
    # A reminder may legitimately start near the episode boundary. Still bound liveness.
    return seconds >= 20 and ((action == Action.NONE and not game_active) or seconds >= 35)


def accept_visible_gift(pet):
    """Exercise the main sprite's exposed-fruit hit area, just like a click."""
    game = pet.fetch_game
    if (not game or game.mode != "gift" or game.phase != GroundPhase.WAIT or not pet.gift_region):
        return False
    left, top, width, height = pet.gift_region
    x, y = left + width//2, top + height//2
    if not pet._gift_at(x, y):
        return False
    event = SimpleNamespace(x_root=pet.label.winfo_rootx()+x, y_root=pet.label.winfo_rooty()+y)
    claimed = pet._on_press(event) == "break"
    pet._on_release(event)
    return claimed and game.success and game.phase == GroundPhase.BACK


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--work-feel", action="store_true")
    args = parser.parse_args()
    folder = args.output.parent / (args.output.stem+"-profile")
    folder.mkdir(parents=True, exist_ok=False)
    enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    root.attributes("-alpha", 0)
    errors = []
    root.report_callback_exception = lambda *error: errors.append("".join(traceback.format_exception(*error)))
    pet = PetWindow(root, ROOT / "assets/lulu", settings_path=folder / "settings.json")
    root.attributes("-alpha", 0)
    set_noactivate(root)
    root.deiconify()
    pet.state = replace(pet.state, work_mode=True, quiet_mode=False)
    pet._apply_behavior(replace(pet.preferences.behavior, speech_enabled=True))
    pet.life.model.configure(ReminderOptions(water_minutes=1, toilet_minutes=2), time.monotonic())
    pet.life.presence = SessionPresence(lambda: True)
    pet.life.prompt = ReminderWindow(root, pet.life.respond)
    pet.life.prompt.window.attributes("-alpha", 0)
    pet.speech_window = SpeechBubble(root, pet._hide_speech)
    pet.speech_window.window.attributes("-alpha", 0)
    original_begin = pet._begin_fetch

    def begin_game(*args, **kwargs):
        original_begin(*args, **kwargs)
        toy = pet.toy_window
        if toy is not None and not getattr(toy, "soak_wrapped", False):
            original_show = toy.show
            toy.show = lambda position, angle=0, opacity=1, **kw: original_show(position, angle, 0, **kw)
            set_noactivate(toy.window)
            toy.soak_wrapped = True

    pet._begin_fetch = begin_game
    start, cpu = time.monotonic(), time.process_time()
    report = {"boundary": __doc__, "status": "running", "errors": errors, "episodes": [], "samples": [],
              "speech_events": [], "reminder_responses": [],
              "source_sha256": {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in (ROOT / "src").rglob("*.py")}}
    original_emit = pet.speech.emit

    def emit(event, now, **kwargs):
        accepted = original_emit(event, now, **kwargs)
        if accepted:
            report["speech_events"].append({"event": event, "seconds": now-start})
        return accepted

    pet.speech.emit = emit
    kinds = ("cup_reply", "cup_timeout", "cup_interrupt", "gift_reply", "gift_timeout")
    if args.work_feel:
        kinds += ('work_cycle', 'work_touch', 'meal_carry')
    current, next_start = None, start+3
    seen = set()

    def save():
        args.output.write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")

    def snapshot():
        report["samples"].append({"seconds": time.monotonic()-start, "memory_mib": memory_mib(),
            "windows": sum(isinstance(w, tk.Toplevel) for w in root.winfo_children()),
            "timers": len(root.tk.call("after", "info")), "clip_cache": len(pet.animator.clips.cache),
            "photo_cache": len(pet.photo_cache), "speech_tokens": len(pet.speech.seen)})
        save()
        if not pet.closed:
            root.after(30000, snapshot)

    def watch():
        nonlocal current, next_start
        now = time.monotonic()
        if pet.life.prompt.visible and pet.speech_window.visible:
            errors.append("Bubble overlaps reminder")
        if not pet.preferences.behavior.speech_enabled and pet.speech_window.visible:
            errors.append("Disabled speech is visible")
        model = pet.life.model
        if model.pending and model.presented_at is not None and model.offer_token not in seen:
            seen.add(model.offer_token)
            for kind in tuple(model.pending):
                accepted = pet.life.respond(kind, "done" if kind == "water" else "skip", model.offer_token)
                report["reminder_responses"].append({"kind": kind, "accepted": accepted})
        if current:
            name = current["kind"]
            age = now-current["started"]
            if not current["responded"]:
                if name == "cup_reply" and pet.companion.action == Action.CUP_WAIT:
                    s = pet.render_scale
                    event = SimpleNamespace(x_root=pet.label.winfo_rootx()+108*s, y_root=pet.label.winfo_rooty()+139*s)
                    pet._on_press(event)
                    pet._on_release(event)
                    current["responded"] = True
                elif name == "cup_interrupt" and age >= 2:
                    pet._pat_from_menu()
                    current["responded"] = True
                elif name == "gift_reply":
                    current["responded"] = accept_visible_gift(pet)
                elif name == 'work_cycle' and age >= 6:
                    pet.work_var.set(False)
                    pet._toggle_work()
                    current['responded'] = True
                elif name in {'work_touch', 'meal_carry'}:
                    s = pet.render_scale
                    if not current.get('pressed') and age >= (4 if name == 'work_touch' else 1):
                        x, y = (96, 75) if name == 'work_touch' else (112, 160)
                        event = SimpleNamespace(x_root=pet.label.winfo_rootx()+x*s,
                                                y_root=pet.label.winfo_rooty()+y*s)
                        current['pointer'] = [event.x_root, event.y_root]
                        pet._on_press(event)
                        if name == 'meal_carry':
                            event = SimpleNamespace(x_root=event.x_root+35*s, y_root=event.y_root+15*s)
                            current['pointer'] = [event.x_root, event.y_root]
                            pet._on_drag(event)
                        current['pressed'] = True
                    if current.get('pressed') and age >= (6 if name == 'work_touch' else 4):
                        pet._on_release(SimpleNamespace(x_root=current['pointer'][0], y_root=current['pointer'][1]))
                        current['responded'] = True
            if episode_due_for_evaluation(pet.companion.action, pet.fetch_game is not None, age):
                current["ended_idle"] = pet.fetch_game is None and pet.companion.action == Action.NONE
                current['finished_after_seconds'] = age
                current['final_action'] = pet.companion.action.value
                current['reminder_pending_at_finish'] = list(model.pending)
                if not current['ended_idle']:
                    errors.append(f"Episode did not settle within 35 seconds: {name}/{pet.companion.action.value}")
                report["episodes"].append(current)
                current = None
                pet.state = replace(pet.state, work_mode=True)
                pet.work_var.set(True)
        elif (now >= next_start and not model.pending and not pet.life.away and pet.fetch_game is None
              and pet.companion.action == Action.NONE):
            index = len(report["episodes"])
            name = kinds[index % len(kinds)]
            pet._apply_behavior(replace(pet.preferences.behavior, speech_enabled=index % 6 != 5))
            if name.startswith('work_'):
                pet.state = replace(pet.state, work_mode=False)
                pet.work_var.set(True)
                pet._toggle_work()
            elif name == 'meal_carry':
                pet._feed_from_menu()
            elif name.startswith('cup'):
                pet._start_cup_story()
            else:
                pet._start_gift_story()
            current = {"kind": name, "started": now, "responded": False}
            next_start = now+25
        if not pet.closed:
            root.after(100, watch)

    def finish():
        snapshot()
        report["elapsed_seconds"] = time.monotonic()-start
        report["cpu_one_core_percent"] = 100*(time.process_time()-cpu)/report["elapsed_seconds"]
        expected = pet.preferences.behavior
        pet.close()
        report["roundtrip"] = load_preferences(folder / "settings.json").behavior == expected
        report["temp_files"] = [p.name for p in folder.glob(".lulu-*.tmp")]
        report["status"] = "completed"
        warm = [row["memory_mib"] for row in report["samples"] if row["seconds"] >= min(300, args.seconds/3)]
        report["warm_memory_range_mib"] = [min(warm), max(warm)]
        report["ok"] = (not errors and report["roundtrip"] and not report["temp_files"]
                        and set(row["kind"] for row in report["episodes"]) == set(kinds)
                        and all(row["ended_idle"] for row in report["episodes"])
                        and all(row["responded"] for row in report["episodes"] if row["kind"] not in {'cup_timeout', 'gift_timeout'})
                        and len(report["speech_events"]) >= 5
                        and all(row["windows"] <= 3 and row["clip_cache"] <= 2 and row["photo_cache"] <= 32
                                and row["speech_tokens"] <= 32 for row in report["samples"]))
        save()

    save()
    root.after(100, watch)
    root.after(1000, snapshot)
    root.after(args.seconds*1000, finish)
    root.mainloop()
    print(json.dumps({key: report[key] for key in ("status", "elapsed_seconds", "ok", "errors", "warm_memory_range_mib")}, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
