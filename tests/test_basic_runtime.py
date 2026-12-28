"""Verify the real Windows source fallback without third-party site packages."""

from importlib.util import find_spec
from pathlib import Path
import subprocess
import sys
from unittest import TestCase, main, skipUnless


ROOT = Path(__file__).resolve().parents[1]


@skipUnless(sys.platform == "win32", "The basic Tk runtime targets Windows")
class BasicRuntimeTests(TestCase):
    def run_probe(self, mode, *, physics=False):
        flags = ["-I"] if physics else ["-I", "-S"]
        result = subprocess.run([sys.executable, *flags, str(Path(__file__).resolve()), mode],
                                cwd=ROOT, capture_output=True, text=True, errors="replace", timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tk-only complete", result.stdout)
        self.assertNotIn("ttk::ThemeChanged", result.stderr)

    def test_settings_reminders_and_rest_keep_working_without_pillow(self):
        self.run_probe("--tk-only")

    def test_chase_walk_to_nest_and_precision_roll_keep_their_timers(self):
        self.run_probe("--tk-play")

    def test_immediate_rest_window_teardown_leaves_no_delayed_theme_event(self):
        self.run_probe("--tk-teardown")

    @skipUnless(find_spec("pymunk"), "Requires the optional physics engine")
    def test_ground_shadow_and_hoop_when_only_pillow_is_missing(self):
        self.run_probe("--tk-physics", physics=True)


def probe():
    import importlib.util
    import tkinter as tk

    sys.path.insert(0, str(ROOT / "src"))
    assert importlib.util.find_spec("PIL") is None
    from lulu_pet.companion import Action, begin
    from lulu_pet.pet_window import PetWindow
    from lulu_pet.rest_session import RestPhase
    from lulu_pet.session_presence import SessionPresence

    root = tk.Tk()
    root.withdraw()
    errors = []
    root.report_callback_exception = lambda *args: errors.append(str(args))
    pet = PetWindow(root, ROOT / "assets" / "lulu")
    pet.life.presence = SessionPresence(lambda: True)
    root.deiconify()
    root.update()
    try:
        assert pet.animator is None
        assert pet.display_frame is pet.source_frame
        pet._open_settings()
        root.update()
        settings = pet.settings_window
        assert settings.preview_sprite is None
        assert settings.size_preview.find_all()
        pet.life.open_panel()
        root.update()
        assert settings.window.winfo_viewable()
        assert pet.life.open_preview()
        preview = pet.life.preview
        root.update()
        preview.prompt.buttons["water", "done"].invoke()
        assert "water" not in preview.pending
        settings.close()
        assert pet.life.preview is None

        pet._start_rest_now()
        root.update()
        assert pet.rest_session.phase == RestPhase.RESTING
        assert pet.rest_window.visible
        pet.rest_window.buttons[0].invoke()
        assert pet.rest_session.suspended_at is not None
        pet.rest_window.buttons[0].invoke()
        assert pet.rest_session.suspended_at is None
        pet.rest_window.buttons[1].invoke()
        assert pet.rest_session.phase == RestPhase.IDLE
        root.after_cancel(pet.state_job)
        pet._advance_state()
        assert pet.state_job in root.tk.call("after", "info")
        pet.companion = begin(pet.companion, Action.NONE, pet._now())
        pet._feed_from_menu()
        assert pet.companion.action == Action.FEED
        root.update()
        assert not errors, errors
    finally:
        pet.close()


def teardown_probe():
    import tkinter as tk

    sys.path.insert(0, str(ROOT / "src"))
    from lulu_pet.rest_window import RestWindow

    root = tk.Tk()
    root.withdraw()
    rest = RestWindow(root, lambda choice: None)
    rest.close()
    root.destroy()
    # A pending ttk theme notification from the deleted interpreter is
    # reported by Tcl itself on the next loop, outside Python's callbacks.
    next_root = tk.Tk()
    next_root.withdraw()
    next_root.update()
    next_root.destroy()


def play_probe(physics):
    import tkinter as tk

    sys.path.insert(0, str(ROOT / "src"))
    if physics:
        # Keep the real physics engine and simulate a missing imaging package.
        sys.modules["PIL"] = None
    assert find_spec("PIL") is None
    from lulu_pet.displays import DesktopRegion, Display, Rect
    from lulu_pet.movement import Point
    from lulu_pet.pet_state import PetMood
    from lulu_pet.pet_window import GAME_CHOICES, PetWindow
    from lulu_pet.precision_roll import RollPhase

    area = Rect(0, 0, 1600, 900)
    region = DesktopRegion((Display("main", area, area, 1, True),))
    for case in (("roll", "pass", "basket") if physics else ("chase", "nest", "precision")):
        root = tk.Tk()
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda *args: errors.append(str(args))
        pet = PetWindow(root, ROOT / "assets" / "lulu", display_provider=lambda: region)
        try:
            assert pet.animator is None
            root.deiconify()
            root.update()
            for job in (pet.state_job, pet.motion_job, pet.frame_job):
                root.after_cancel(job)
            if case == "chase":
                pet._sync_interaction_menu()
                pet.interaction_menu.invoke(pet.chase_menu_index)
                assert pet.state.mood == PetMood.CHASE
            elif case == "nest":
                pet._set_nest()
                pet._place(Point(640, 480))
                root.update_idletasks()
                pet._rest_from_menu()
                assert pet.nest_phase == "going"
            else:
                pet._sync_games_menu()
                index = next(i for i, (mode, _) in enumerate(GAME_CHOICES) if mode == case)
                pet.games_menu.invoke(index)
                assert not errors and pet.game_busy, (case, errors)
            pet._advance_motion()
            pet._advance_frame()
            root.update_idletasks()
            jobs = root.tk.call("after", "info")
            assert pet.motion_job in jobs and pet.frame_job in jobs
            if case == "precision":
                game = pet.precision_game
                target = pet.roll_target_window
                assert target.window.winfo_viewable() and len(target.label.find_all()) == 2
                for power in (.25, 1, .77):
                    start = game.ball_position
                    assert pet._grab_precision(start)
                    x = start.x-round(game.lane.direction*game.lane.pull_limit*power)
                    pet._release_precision(Point(x, start.y))
                    pet._advance_precision(game.phase_at+2)
                    assert game.phase == RollPhase.FEEDBACK
                    assert len(target.label.find_all()) == 2
                    pet._advance_precision(game.phase_at+2)
                assert game.phase == RollPhase.RESULTS and game.results == (False, False, True)
                assert not target.window.winfo_viewable()
            elif case in ("pass", "roll"):
                assert pet.toy_window.shadow.winfo_viewable()
            elif case == "basket":
                assert pet.hoop_window.window.winfo_viewable()
            if pet.game_busy:
                pet._cancel_fetch(restore=False)
                assert not pet.game_busy
            assert not errors, (case, errors)
        finally:
            pet.close()


if __name__ == "__main__":
    if "--tk-only" in sys.argv:
        probe()
    elif "--tk-teardown" in sys.argv:
        teardown_probe()
    elif "--tk-play" in sys.argv or "--tk-physics" in sys.argv:
        play_probe("--tk-physics" in sys.argv)
    else:
        main()
    print("tk-only complete")
