"""Closing a pet must not leave Tk finalizers for a later decoder thread."""

import gc
import sys
import tkinter as tk
import unittest
from unittest.mock import patch
from weakref import ref

from lulu_pet.displays import DesktopRegion, Display, Rect
from lulu_pet.game_window import GameCard
from lulu_pet.movement import Point
from lulu_pet.pet_window import PetWindow
from lulu_pet.session_presence import SessionPresence
from test_desktop_window_v3 import ASSETS


class WindowLifetimeTests(unittest.TestCase):
    def setUp(self):
        if gc.isenabled():
            gc.disable()
            self.addCleanup(gc.enable)
        # On failure, keep any deferred Tcl destruction on this thread.
        self.addCleanup(gc.collect)

    def closed_window(self, exercise):
        root = tk.Tk()
        root.withdraw()
        area = Rect(0, 0, 1707, 1067)
        region = DesktopRegion((Display("main", area, area, 1, True),))
        pet = PetWindow(root, ASSETS, display_provider=lambda: region)
        pet.life.presence = SessionPresence(lambda: True)
        refs = dict(root=ref(root), pet=ref(pet), image=ref(pet.display_frame),
                    variable=ref(pet.work_var), keys=ref(pet.game_keys), life=ref(pet.life))
        try:
            for job in (pet.frame_job, pet.motion_job, pet.state_job):
                root.after_cancel(job)
            root.deiconify()
            root.update_idletasks()
            exercise(pet, refs)
        finally:
            pet.close()
        return refs

    def check_release(self, exercise):
        refs = self.closed_window(exercise)
        self.assertEqual([name for name, get in refs.items() if get() is not None], [])

    def test_idle_pet_and_its_escape_watch(self):
        self.check_release(lambda pet, refs: None)

    def test_a_game_card_can_close_itself_without_retaining_its_fonts_or_labels(self):
        def exercise(pet, refs):
            for settle in (False, True):
                card = GameCard(pet.root, Rect(0, 0, 1200, 850), Rect(400, 340, 192, 208), stable_layout=True)
                card.show("示范 · 2 拍", "先看掌心", (("结束", card.close),))
                if settle:
                    pet.root.update()
                widgets = (ref(card), ref(card.window), ref(card.heading), ref(card.body_font))
                card.controls.winfo_children()[0].invoke()
                del card
                pet.root.update()
                self.assertFalse(any(get() is not None for get in widgets))

        self.check_release(exercise)

    def test_each_settings_page_releases_even_while_the_pet_keeps_running(self):
        def exercise(pet, refs):
            for escape in (False, True):
                pet._open_settings("appearance")
                pet.root.update_idletasks()
                editor = pet.settings_window
                editor.select_page("companion")
                editor.guide.toggle()
                editor.record.toggle()
                editor.select_page("reminders")
                pet.root.update_idletasks()
                self.assertTrue(pet.life.open_preview())
                widgets = {name: ref(page) for name, page in editor.pages.items()}
                widgets["guide"] = ref(editor.guide)
                if editor.guide.photo is not None:
                    widgets["illustration"] = ref(editor.guide.photo)
                widgets.update(form=ref(editor.window), record=ref(editor.record), editor=ref(editor),
                               panel=ref(editor.reminders), size=ref(editor.size_var),
                               image=ref(editor.preview_image), status=ref(editor.reminders.preview_status),
                               preview=ref(pet.life.preview), prompt=ref(pet.life.preview.prompt))
                editor.close(escape=escape)
                del editor
                pet.root.update_idletasks()
                self.assertEqual([name for name, get in widgets.items() if get() is not None], [])

        self.check_release(exercise)

    def test_exit_before_the_queued_settings_destroy_runs(self):
        def exercise(pet, refs):
            pet._open_settings("reminders")
            editor = pet.settings_window
            refs.update(form=ref(editor.window), panel=ref(editor.reminders), editor=ref(editor))
            editor.close(escape=True)
            self.assertTrue(editor.window.winfo_exists())

        self.check_release(exercise)

    def test_a_tray_shutdown_error_does_not_skip_open_editor_cleanup(self):
        class RetiredTray:
            ready = True

            def stop(self):
                raise OSError("lost native tray window")

        def exercise(pet, refs):
            pet.tray = RetiredTray()
            pet._open_settings()
            refs["editor"] = ref(pet.settings_window)
            with self.assertLogs("lulu_pet.pet_window", level="WARNING"):
                pet.close()
            self.assertIsNone(pet.settings_window)

        self.check_release(exercise)

    def test_a_failed_settings_layout_cannot_leave_hidden_editors_or_traces(self):
        def exercise(pet, refs):
            def fail(editor, *args):
                refs.update(editor=ref(editor), panel=ref(editor.reminders))
                raise tk.TclError("monitor removed during layout")

            before = set(pet.root.winfo_children())
            with patch("lulu_pet.settings_window.SettingsWindow._fit", fail):
                with self.assertLogs("lulu_pet.pet_window", level="WARNING"):
                    self.assertEqual(pet._settings_shortcut(None), "break")
                    pet.life.open_panel()
            self.assertEqual(set(pet.root.winfo_children()), before)
            self.assertIsNone(pet.settings_window)
            self.assertIsNone(pet.life.panel)
            self.assertIsNone(refs["panel"]())
            pet._open_settings()
            self.assertIsNotNone(pet.settings_window)

        self.check_release(exercise)

    def test_close_while_an_orange_is_fading(self):
        def exercise(pet, refs):
            pet._start_fetch()
            toy = pet.toy_window
            refs["toy"] = ref(toy)
            toy.retire()
            self.assertTrue(toy.retiring)

        self.check_release(exercise)

    @unittest.skipUnless(sys.platform == "win32", "Windows subclass procedures")
    def test_native_hit_and_key_handlers_release_their_owners_and_callbacks(self):
        def exercise(pet, refs):
            pet.game_keys.begin_game()
            pet._start_fetch("gift")
            refs.update(gift=ref(pet.gift_activation), repeat=ref(pet.game_keys._repeat_guard))

        self.check_release(exercise)

    def test_closing_the_basket_and_precision_games_releases_overlays(self):
        def exercise(pet, refs):
            pet._start_fetch("basket")
            refs.update(basket=ref(pet.hoop_window), score=ref(pet.game_card))
            pet._cancel_fetch()
            pet._start_fetch("precision")
            refs.update(lane=ref(pet.roll_target_window), toy=ref(pet.precision_toy), card=ref(pet.game_card))

        self.check_release(exercise)

    def test_nest_and_rest_callbacks_release_the_pet(self):
        def exercise(pet, refs):
            pet.nest_enabled = True
            pet.nest_position = Point(500, 400)
            pet._sync_nest_window()
            pet._start_rest_now()
            refs.update(nest=ref(pet.nest_window), rest=ref(pet.rest_window))

        self.check_release(exercise)
