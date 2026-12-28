"""Own-window native input target; no user settings and no input injection."""

import argparse
import json
from pathlib import Path
import sys
import time
import tkinter as tk
from dataclasses import replace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from lulu_pet.displays import enable_dpi_awareness
from lulu_pet.pet_window import PetWindow
from lulu_pet.movement import Point
from lulu_pet.tray_bridge import TrayBridge
from lulu_pet.companion import Action, begin
from lulu_pet.pet_state import PetMood


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    enable_dpi_awareness()
    host = tk.Tk()
    host.title("Lulu release input target")
    host.geometry("1100x1000+540+180")
    host.configure(bg="#202326")
    pet_root = tk.Toplevel(host)
    pet = PetWindow(pet_root, ROOT / "assets/lulu")
    pet_root.overrideredirect(False)
    pet_root.title("Lulu development native QA")
    pet._place(Point(580, 300))
    pet.home_position = Point(580, 300)
    pet.tray = TrayBridge(ROOT / "assets/lulu/idle/frame_001.png")
    pet.tray.start()
    report = {"boundary": __doc__, "events": [], "underlay_clicks": 0, "errors": []}
    status = tk.StringVar(value="Ready")

    def save():
        report["state"] = {"observation": pet.observation, "hidden": pet.hidden,
                           "action": pet.companion.action.value, "nest_phase": pet.nest_phase,
                           "position": [pet_root.winfo_x(), pet_root.winfo_y()], "tray_ready": pet.tray.ready,
                           "frequency": pet.interaction_frequency, "size_percent": pet.size_percent,
                           "game_phase": pet.fetch_game.phase.value if pet.fetch_game else None,
                           "game_round": pet.fetch_game.round_index if pet.fetch_game else None,
                           "games_awarded": pet.bond.games}
        report["state"].update(rest_phase=pet.rest_session.phase.value,
                               rest_controls=bool(pet.rest_window and pet.rest_window.visible),
                               dance_active=pet.dance_session is not None,
                               clip=pet.animator.dense_token,
                               dances=pet.bond.dances, work_sessions=pet.bond.work_sessions)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    def underlay():
        report["underlay_clicks"] += 1
        status.set(f"Underlay clicks: {report['underlay_clicks']}")
        save()

    target = tk.Button(host, text="Click-through target", command=underlay, bg="#202326", fg="white")
    target.place(x=20, y=20, width=360, height=400)
    panel = tk.Frame(host)
    panel.place(x=410, y=20, width=370, height=555)

    def command(name, callback):
        def run():
            callback()
            report["events"].append({"command": name, "at": time.monotonic()})
            save()
        tk.Button(panel, text=name, command=run).pack(fill="x", pady=3)

    command("Settings", pet._open_settings)
    command("Dance", lambda: pet._play_from_menu(Action.DANCE))
    command("Rest together", pet._start_rest_now)
    def invite_rest():
        now = time.monotonic()
        pet._show_interaction(now)
        pet.companion = begin(pet.companion, Action.NONE, now)
        pet.state = replace(pet.state, work_mode=True, quiet_mode=False, mood=PetMood.IDLE)
        pet.happy_until = 0
        pet.work_buddy = replace(pet.work_buddy, break_minutes=1, next_break_at=now)
    command("Invite rest", invite_rest)
    command("High five", pet._highfive_from_menu)
    command("Set nest here", pet._set_nest)
    command("Rest in nest", pet._rest_from_menu)
    command("Roll orange", lambda: pet._start_fetch("roll"))
    command("Pass orange", lambda: pet._start_fetch("pass"))
    command("Observation", lambda: pet._set_observation(True))
    command("Restore via tray queue", lambda: pet.tray.commands.put("restore"))
    command("Size 60%", lambda: pet._apply_desktop_options(60,pet.display_id,True,False))
    command("Size 140%", lambda: pet._apply_desktop_options(140,pet.display_id,True,False))
    tk.Label(panel, textvariable=status).pack()
    mirrors = []
    for index, color in enumerate(("white", "black", "#202326")):
        label = tk.Label(host, bg=color, bd=0, highlightthickness=0)
        label.place(x=20 + index * 350, y=620, width=330, height=340)
        mirrors.append(label)

    def log(event):
        report["events"].append({"event": str(event.type), "point": [event.x_root, event.y_root],
                                 "dragging": pet.drag_active, "action": pet.companion.action.value,
                                 **pet.capture_diagnostics()})
        save()
    for event in ("<ButtonPress-1>", "<B1-Motion>", "<ButtonRelease-1>"):
        pet.label.bind(event, log, add="+")
    def error(*items):
        report["errors"].append(str(items))
        save()
    host.report_callback_exception = error
    def close():
        save()
        pet.close()
        host.destroy()
    host.protocol("WM_DELETE_WINDOW", close)
    def tick():
        from PIL import Image, ImageTk
        image = ImageTk.getimage(pet.display_frame)
        image.thumbnail((320, 320), Image.Resampling.LANCZOS)
        host.mirror_photo = ImageTk.PhotoImage(image, master=host)
        for label in mirrors:
            label.configure(image=host.mirror_photo)
        save()
        host.after(500, tick)
    host.after(500, tick)
    host.after(480000, close)
    host.mainloop()


if __name__ == "__main__":
    main()
