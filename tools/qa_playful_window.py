"""Visible production UI with phase logging, no real preferences or fake rewards."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
import tkinter as tk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from lulu_pet.pet_window import PetWindow


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--start-game", action="store_true")
    parser.add_argument("--hold-ready", action="store_true")
    parser.add_argument("--lifetime-ms", type=int, default=600000)
    parser.add_argument("--title", default="Lulu Playful QA")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    log = args.output / "events.jsonl"
    root = tk.Tk()
    window = PetWindow(root, Path(__file__).resolve().parents[1] / "assets" / "lulu")
    root.overrideredirect(False)
    root.wm_attributes("-transparentcolor", "")
    root.title(args.title)
    root.geometry("+650+360")
    original = window._show_current_frame
    previous = None
    held_round = None

    def write(kind: str, **fields) -> None:
        with log.open("a", encoding="utf-8") as output:
            output.write(json.dumps({"kind": kind, "at": time.monotonic(), **fields}) + "\n")

    def render() -> None:
        nonlocal previous, held_round
        original()
        phase = window.fetch_game.phase.value if window.fetch_game is not None else "none"
        if args.hold_ready and phase == "ready" and held_round is not window.fetch_game:
            held_round = window.fetch_game
            window.paused_var.set(True)
            window._toggle_paused()
            write("qa-hold", note="Production pause used while observing; grabbing toy resumes normally")
        current = window.companion.action.value, phase, window.drag_active, window.state.work_mode
        if current != previous:
            previous = current
            write("phase", action=current[0], phase=phase,
                  pet=[root.winfo_x(), root.winfo_y()], games=window.bond.games,
                  dragging=window.drag_active, work_mode=window.state.work_mode)
        if window.toy_window is not None and not hasattr(window.toy_window, "_qa_bound"):
            window.toy_window._qa_bound = True
            for event_name in ("<ButtonPress-1>", "<B1-Motion>", "<ButtonRelease-1>"):
                window.toy_window.label.bind(event_name, lambda event: write(
                    "toy-input", event=str(event.type), point=[event.x_root, event.y_root],
                    phase=window.fetch_game.phase.value if window.fetch_game else "none"), add="+")

    window._show_current_frame = render
    games, modes = window.games_menu, window.modes_menu
    game_index = next(i for i in range(games.index("end") + 1)
                      if games.type(i) == "command" and games.entrycget(i, "label") == "玩丢橘子")
    work_index = next(i for i in range(modes.index("end") + 1)
                      if modes.type(i) == "checkbutton" and modes.entrycget(i, "label") == "陪我工作")

    def start_game(_event=None):
        window._sync_games_menu()
        games.invoke(game_index)

    root.bind("<F6>", start_game)
    root.bind("<F7>", lambda event: modes.invoke(work_index))
    for event_name in ("<ButtonPress-1>", "<B1-Motion>", "<ButtonRelease-1>"):
        window.label.bind(event_name, lambda event: write(
            "pet-input", event=str(event.type), point=[event.x_root, event.y_root],
            dragging=window.drag_active, position=[root.winfo_x(), root.winfo_y()],
            **window.capture_diagnostics()), add="+")
    if args.start_game:
        root.after(500, start_game)
    root.after(args.lifetime_ms, window.close)
    root.mainloop()


if __name__ == "__main__":
    main()
