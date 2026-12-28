from copy import deepcopy
from dataclasses import replace
from datetime import datetime
import gc
import unittest
from unittest.mock import patch
from weakref import ref

import test_desktop_window_v3 as desktop_tests
import test_life_controller as life_tests
from lulu_pet.companion import Action, Companion


class ReminderPreviewTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWindowV3Tests.setUp
    tearDown = desktop_tests.DesktopWindowV3Tests.tearDown
    prepare = life_tests.LifeControllerTests.prepare
    tick = life_tests.LifeControllerTests.tick

    def replay(self, preview=False, close_at_due=False):
        life = self.prepare()
        self.window.state = replace(self.window.state, quiet_mode=False, work_mode=False, paused=False)
        self.window.companion = Companion.new(0)
        self.tick(30)
        self.tick(59)
        with patch.object(self.window, "_persist_preferences") as save:
            if preview:
                with patch("lulu_pet.life_controller.time.monotonic", return_value=59):
                    self.assertTrue(life.open_preview())
                view = life.preview
                if close_at_due:
                    life.close_preview()
            self.tick(60)
            self.tick(62)
            if preview:
                self.assertTrue(view.closed)
                self.assertIsNone(life.preview)
            return (deepcopy(life.model.__dict__), self.window.bond, life.away,
                    deepcopy(self.window.rest_session.__dict__), self.window.nest_phase,
                    self.window.companion, save.call_count)

    def test_preview_is_preempted_by_real_due_without_changing_production_state(self):
        baseline = self.replay()
        self.assertEqual(self.replay(preview=True), baseline)
        self.assertEqual(self.replay(preview=True, close_at_due=True), baseline)

    def test_pending_offer_cannot_be_replaced_by_preview(self):
        life = self.prepare()
        self.tick(30)
        self.tick(60)
        before = deepcopy(life.model.__dict__)
        self.assertFalse(life.open_preview())
        self.assertEqual(life.model.__dict__, before)

    def test_three_size_choices_preview_the_draft_before_apply(self):
        life = self.prepare()
        with patch("lulu_pet.life_controller.time.monotonic", return_value=10):
            life.open_panel()
            self.window.companion = Companion.new(0)
            panel = life.panel
            original = life.model.options
            panel.water_minutes.set("")  # A partially typed field must not block a size preview.
            panel.private.set(True)
            panel.display_position.set("右上角")
            previous = None
            for key in ("compact", "large", "prominent"):
                panel.size_buttons[key].invoke()
                self.assertIsNotNone(life.preview)
                self.assertEqual(life.preview.prompt.display_size, key)
                self.assertEqual(life.preview.prompt.display_position, "top_right")
                self.assertTrue(life.preview.private)
                self.assertEqual(life.model.options, original)
                if previous is not None:
                    self.assertTrue(previous.closed)
                previous = life.preview
            self.window.settings_window.close()
            self.assertTrue(previous.closed)
            self.assertEqual(life.model.options, original)

    def test_manual_takeover_closes_preview_and_cancels_its_timer(self):
        life = self.prepare()
        with patch("lulu_pet.life_controller.time.monotonic", return_value=10):
            self.assertTrue(life.open_preview())
        view = life.preview
        timer = view.job
        life.on_manual_interaction(11)
        self.assertTrue(view.closed)
        self.assertNotIn(timer, self.root.tk.call("after", "info"))
        self.assertFalse(view.respond("water", "done", 1))

    def test_preview_releases_bound_callbacks_and_art_without_waiting_for_cycle_collection(self):
        life = self.prepare()
        interp = self.root.tk
        def resources():
            return (len(interp.call("image", "names")), len(interp.call("font", "names")))

        gc.collect()
        baseline = resources()
        enabled = gc.isenabled()
        gc.disable()
        try:
            for response in ("close", "done", "timer"):
                with patch("lulu_pet.life_controller.time.monotonic", return_value=10):
                    self.assertTrue(life.open_preview())
                view = life.preview
                old, prompt = ref(view), ref(view.prompt)
                if response == "done":
                    for kind in view.pending:
                        view.prompt.buttons[kind, "done"].invoke()
                elif response == "timer":
                    callback = interp.call("after", "info", view.job)[0]
                    interp.call(callback)
                else:
                    view.close()
                self.assertTrue(view.closed)
                self.assertIsNone(life.preview)
                self.assertFalse(view.prompt.clips.cache)
                self.assertFalse(view.prompt.clips._page_archives)
                del view
                self.assertIsNone(old())
                self.assertIsNone(prompt())
                self.assertEqual(resources(), baseline)
        finally:
            if enabled:
                gc.enable()

    def test_settings_close_cleans_preview_and_does_not_mark_done(self):
        life = self.prepare()
        with patch("lulu_pet.life_controller.time.monotonic", return_value=10):
            life.open_panel()
            self.window.companion = Companion.new(0)
            self.assertTrue(life.open_preview())
        view = life.preview
        snapshot = deepcopy(life.model.__dict__)
        self.window.settings_window.close()
        self.assertTrue(view.closed)
        self.assertEqual(life.model.__dict__, snapshot)

    def test_status_distinguishes_freeze_from_presentation_delay(self):
        life = self.prepare()
        life.open_panel()
        life.refresh_panel(10, self.wall+10, datetime(2026, 10, 23, 12))
        self.assertIn("计时继续", life.panel.status.get())
        self.window.state = replace(self.window.state, quiet_mode=True)
        life.refresh_panel(10, self.wall+10, datetime(2026, 10, 23, 12))
        self.assertIn("暂停", life.panel.status.get())
        life.away = True
        life.refresh_panel(10, self.wall+10, datetime(2026, 10, 23, 12))
        self.assertIn("回来", life.panel.status.get())
        self.assertEqual(str(life.panel.back_button.cget("state")), "normal")
