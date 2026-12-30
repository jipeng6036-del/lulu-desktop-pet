"""Shared decisions for autonomous behavior and reminder presentation."""


class CompanionPolicy:
    @staticmethod
    def autonomous_allowed(*, quiet_mode, mood_allowed, returning, nap_after_return,
                           settings_visible, rest_idle, menu_open):
        return (not quiet_mode and mood_allowed and not returning and not nap_after_return
                and not settings_visible and rest_idle and not menu_open)

    @staticmethod
    def reminder_clock_paused(*, paused, quiet_mode, hidden, away, session_available):
        return paused or quiet_mode or hidden or away or not session_available

    @staticmethod
    def reminder_presentation_blocked(*, interacting, settings_visible, panel_visible,
                                      menu_open, rest_idle, returning, manual_waiting,
                                      action_available, already_shown=False):
        # Browsing holds back new notices. An existing response window
        # keeps its original deadline while the controls cover it.
        browsing = settings_visible or panel_visible or menu_open
        return (interacting or (browsing and not already_shown) or not rest_idle
                or returning or manual_waiting or not action_available)
