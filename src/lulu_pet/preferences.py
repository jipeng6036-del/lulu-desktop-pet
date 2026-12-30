"""Local-only window position and interaction preferences."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import asdict, dataclass, fields
from datetime import date
from pathlib import Path

from lulu_pet.movement import Point
from lulu_pet.displays import Rect
from lulu_pet.bond import Bond
from lulu_pet.behavior_options import BehaviorOptions
from lulu_pet.life_reminders import ReminderOptions, ReminderSnapshot
from lulu_pet.version import PROFILE_DIRECTORY


@dataclass(frozen=True)
class Preferences:
    position: Point | None = None
    chase_enabled: bool = True
    quiet_mode: bool = False
    bond: Bond = Bond()
    work_mode: bool = False
    break_minutes: int = 0
    size_percent: int = 100
    preferred_display: str | None = None
    confine_screen: bool = True
    allow_throw: bool = False
    coordinate_space: str = "native"
    nest_position: Point | None = None
    nest_enabled: bool = False
    nest_anchor: Point | None = None
    nest_display: str | None = None
    interaction_frequency: str = "occasional"
    rest_minutes: int = 2
    last_greeting_day: str | None = None
    nest_color: str = "mint"
    life_reminders: ReminderOptions = ReminderOptions()
    reminder_state: ReminderSnapshot = ReminderSnapshot()
    behavior: BehaviorOptions = BehaviorOptions()
    # Needed only while an old origin-only nest awaits its missing screen.
    nest_source_percent: int | None = None
    # The desktop origin of a monitor can change between launches.
    nest_work_area: Rect | None = None


class PreferencesError(ValueError):
    pass


def default_preferences_path() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support" / PROFILE_DIRECTORY / "settings.json"
    local = Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else Path.home() / "AppData" / "Local"
    return local / PROFILE_DIRECTORY / "settings.json"


def seed_preview_profile(path: Path) -> None:
    """Inherit saved choices on the preview's first normal launch, under its instance lock."""
    if path.exists():
        return
    formal = path.parent.parent / "LuluPet" / "settings.json"
    if formal.is_file():
        save_preferences(path, load_preferences(formal))


def load_preferences(path: Path) -> Preferences:
    try:
        _, payload = _read_document(path)
    except FileNotFoundError:
        return Preferences()
    except OSError as error:
        raise PreferencesError(f"Cannot read preferences: {error}") from error
    return _parse_preferences(payload)


def _read_document(path):
    with path.open("rb") as stream:
        raw = stream.read(65536 + 1)
    if len(raw) > 65536:
        raise PreferencesError("Preferences exceed 64 KiB")
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError) as error:
        raise PreferencesError("Preferences must contain valid UTF-8 JSON") from error
    if not isinstance(payload, dict) or type(payload.get("version")) is not int or payload["version"] not in (1, 2, 3):
        raise PreferencesError("Unsupported preferences schema")
    return raw, payload


def _parse_preferences(payload):
    try:
        life_reminders = ReminderOptions.from_dict(payload.get("life_reminders"))
        reminder_state = ReminderSnapshot.from_dict(payload.get("reminder_state"))
        behavior = BehaviorOptions.from_dict(payload.get("behavior"))
    except (ValueError, OverflowError) as error:
        raise PreferencesError(str(error)) from error
    chase = payload.get("chase_enabled", True)
    quiet = payload.get("quiet_mode", False)
    work = payload.get("work_mode", False)
    interval = payload.get("break_minutes", 0)
    rest_minutes = payload.get("rest_minutes", 2)
    greeting_day = payload.get("last_greeting_day")
    if greeting_day is not None:
        try:
            if type(greeting_day) is not str or date.fromisoformat(greeting_day).isoformat() != greeting_day:
                raise ValueError
        except ValueError as error:
            raise PreferencesError("Greeting day must be an ISO calendar date") from error
    if type(rest_minutes) is not int or not 1 <= rest_minutes <= 30:
        raise PreferencesError("Rest duration must be 1 to 30 minutes")
    percent=payload.get("size_percent",100)
    display=payload.get("preferred_display")
    confined=payload.get("confine_screen",True)
    throwable=payload.get("allow_throw",False)
    coordinates=payload.get("coordinate_space","legacy" if payload["version"]<3 else "native")
    nest_enabled = payload.get("nest_enabled", False)
    nest_color = payload.get("nest_color", "mint")
    if nest_color not in ("mint", "blue", "pink"):
        raise PreferencesError("Unsupported cushion color")
    nest_position = payload.get("nest_position")
    frequency = payload.get("interaction_frequency", "occasional")
    if frequency not in ("quiet", "occasional", "lively"):
        raise PreferencesError("Unsupported interaction frequency")
    nest_anchor = payload.get("nest_anchor")
    if nest_anchor is not None:
        if (not isinstance(nest_anchor, list) or len(nest_anchor) != 2
                or any(type(value) is not int or abs(value) > 1000000 for value in nest_anchor)):
            raise PreferencesError("Nest anchor must contain two integer coordinates")
        nest_anchor = Point(*nest_anchor)
    nest_percent = payload.get("nest_source_percent")
    if nest_percent is not None and (type(nest_percent) is not int or not 60 <= nest_percent <= 140):
        raise PreferencesError("Original nest size must be an integer percentage between 60 and 140")
    nest_area = payload.get("nest_work_area")
    if nest_area is not None:
        if (not isinstance(nest_area, list) or len(nest_area) != 4
                or any(type(v) is not int or abs(v) > 1_000_000 for v in nest_area)
                or nest_area[2] <= 0 or nest_area[3] <= 0):
            raise PreferencesError("Nest work area must have an integer origin and positive dimensions")
        nest_area = Rect(*nest_area)
    nest_display = payload.get("nest_display")
    if nest_display is not None and (not isinstance(nest_display, str) or not 1 <= len(nest_display) <= 128):
        raise PreferencesError("Invalid nest display")
    if type(nest_enabled) is not bool:
        raise PreferencesError("Nest mode must be a boolean")
    if nest_position is not None:
        if (not isinstance(nest_position, list) or len(nest_position) != 2
                or any(type(value) is not int or abs(value) > 1000000 for value in nest_position)):
            raise PreferencesError("Nest position must contain two integer coordinates")
        nest_position = Point(*nest_position)
    if type(chase) is not bool or type(quiet) is not bool or type(work) is not bool:
        raise PreferencesError("Interaction modes must be booleans")
    if type(interval) is not int or not 0 <= interval <= 180:
        raise PreferencesError("Break interval must be 0 to 180 minutes")
    if type(percent) is not int or not 60 <= percent <= 140:
        raise PreferencesError("Size must be an integer percentage between 60 and 140")
    if display is not None and (not isinstance(display,str) or not 1 <= len(display) <= 128):
        raise PreferencesError("Invalid display identifier")
    if type(confined) is not bool or type(throwable) is not bool or coordinates not in ("legacy","native"):
        raise PreferencesError("Invalid desktop options")
    position = payload.get("position")
    if position is not None:
        if (not isinstance(position, list) or len(position) != 2
                or any(type(value) is not int or abs(value) > 1000000 for value in position)):
            raise PreferencesError("Position must contain two integer coordinates")
        position = Point(*position)
    counts = payload.get("bond", {})
    if not isinstance(counts, dict):
        raise PreferencesError("Familiarity must be an object")
    values = {field.name: counts.get(field.name, 0) for field in fields(Bond)}
    if any(type(value) is not int or not 0 <= value <= 1_000_000 for value in values.values()):
        raise PreferencesError("Familiarity counts must be bounded nonnegative integers")
    return Preferences(position=position, chase_enabled=chase, quiet_mode=quiet, bond=Bond(**values),
                       work_mode=work, break_minutes=interval,size_percent=percent,preferred_display=display,
                       confine_screen=confined,allow_throw=throwable,coordinate_space=coordinates,
                       nest_position=nest_position,nest_enabled=nest_enabled,
                       nest_anchor=nest_anchor,nest_display=nest_display,interaction_frequency=frequency,
                       rest_minutes=rest_minutes,last_greeting_day=greeting_day,nest_color=nest_color,
                       life_reminders=life_reminders,reminder_state=reminder_state,behavior=behavior,
                       nest_source_percent=nest_percent, nest_work_area=nest_area)


def save_preferences(path: Path, preferences: Preferences) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    reminder_state = asdict(preferences.reminder_state)
    for name in ("look_far_due", "move_due", "meal_calendar", "work_end_calendar"):
        if reminder_state[name] is None:
            del reminder_state[name]
    payload = {"version": 3, "position": None if preferences.position is None
               else [preferences.position.x, preferences.position.y],
               "chase_enabled": preferences.chase_enabled, "quiet_mode": preferences.quiet_mode,
               "work_mode": preferences.work_mode, "break_minutes": preferences.break_minutes,
               "size_percent":preferences.size_percent,"preferred_display":preferences.preferred_display,
               "confine_screen":preferences.confine_screen,"allow_throw":preferences.allow_throw,
               "coordinate_space":preferences.coordinate_space,
               "nest_position": None if preferences.nest_position is None else [preferences.nest_position.x, preferences.nest_position.y],
               "nest_enabled": preferences.nest_enabled,
               "nest_color": preferences.nest_color,
               "nest_anchor": None if preferences.nest_anchor is None else [preferences.nest_anchor.x, preferences.nest_anchor.y],
               "nest_display": preferences.nest_display,
               "interaction_frequency": preferences.interaction_frequency,
               "rest_minutes": preferences.rest_minutes,
               "last_greeting_day": preferences.last_greeting_day,
               "life_reminders": asdict(preferences.life_reminders),
               "reminder_state": reminder_state,
               "behavior": asdict(preferences.behavior),
               "bond": asdict(preferences.bond)}
    if preferences.nest_source_percent is not None:
        payload["nest_source_percent"] = preferences.nest_source_percent
    area = preferences.nest_work_area
    if area is not None:
        payload["nest_work_area"] = [area.x, area.y, area.width, area.height]
    if path.is_file():
        # Do not replace a truncated or newer profile with the fallback
        # defaults. Validate the same bytes used for migration backups.
        original, original_payload = _read_document(path)
        _parse_preferences(original_payload)
        legacy_version = original_payload["version"]
        if legacy_version in (1,2) or legacy_version == 3 and "nest_position" not in original_payload:
            try:
                with path.with_name(path.stem + f".v{legacy_version}-backup.json").open("xb") as backup:
                    backup.write(original)
            except FileExistsError:
                pass
        if legacy_version == 3 and "interaction_frequency" not in original_payload:
            try:
                with path.with_name(path.stem + ".before-v3.2-backup.json").open("xb") as backup:
                    backup.write(original)
            except FileExistsError:
                pass
        if legacy_version == 3 and "rest_minutes" not in original_payload:
            try:
                with path.with_name(path.stem + ".before-v3.3-backup.json").open("xb") as backup:
                    backup.write(original)
            except FileExistsError:
                pass
        if legacy_version in (1, 2, 3) and "life_reminders" not in original_payload:
            try:
                with path.with_name(path.stem + ".before-v3.4-backup.json").open("xb") as backup:
                    backup.write(original)
            except FileExistsError:
                pass
        if legacy_version in (1, 2, 3) and "behavior" not in original_payload:
            try:
                with path.with_name(path.stem + ".before-v3.5-backup.json").open("xb") as backup:
                    backup.write(original)
            except FileExistsError:
                pass
        if (legacy_version in (1, 2, 3) and
                ("behavior" not in original_payload or isinstance(original_payload["behavior"], dict)
                 and "speech_enabled" not in original_payload["behavior"])):
            try:
                with path.with_name(path.stem + ".before-v3.6-backup.json").open("xb") as backup:
                    backup.write(original)
            except FileExistsError:
                pass
        if (legacy_version in (1, 2, 3) and isinstance(original_payload.get("life_reminders"), dict)
                and any(name not in original_payload["life_reminders"] for name in ("display_size", "display_position"))):
            try:
                with path.with_name(path.stem + ".before-v3.10-backup.json").open("xb") as backup:
                    backup.write(original)
            except FileExistsError:
                pass
        if (legacy_version in (1, 2, 3) and isinstance(original_payload.get("life_reminders"), dict)
                and "look_far_enabled" not in original_payload["life_reminders"]):
            try:
                with path.with_name(path.stem + ".before-v3.12-backup.json").open("xb") as backup:
                    backup.write(original)
            except FileExistsError:
                pass
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix=".lulu-", suffix=".tmp",
                                         dir=path.parent, delete=False) as output:
            temp_path = Path(output.name)
            json.dump(payload, output, ensure_ascii=True, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
