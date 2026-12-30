"""Contextual weighted habits, with bounded recent memory and injectable randomness."""

import json
from pathlib import Path
import random

from lulu_pet.companion import Action, IDLE_PERFORMANCES
from lulu_pet.behavior_options import BehaviorOptions
from lulu_pet.pouch_invite import RETRY_AFTER


DEFAULTS={
    "idle":{"bag":4,"hat":3,"wave":2,"highfive":2},
    "story":{"hat_tilt":4,"bag_search":3,"nuzzle":2,"invite_play":1,"highfive":1,"balance":2,
             "story-cup-enter":1,"story-gift-invite":1},
    "work":{"work_breathe":6,"work_nap":2,"work_stretch":2},
    "solitary":{"idle_look":4,"idle_doze":3,"idle_pouch":3,"idle_stretch":3,"idle_cheek":3,"bag":2,"hat":2},
    "work-idle":{"idle_look":5,"idle_doze":4,"work_breathe":5,"work_nap":1,"work_stretch":2},
    "post-fetch":{"bag":4,"work_breathe":5,"hat":1},
    "post-meal":{"work_breathe":5,"hat":2,"wave":1},
}

FAMILIES = {
    "tidy": {Action.BAG, Action.HAT, Action.HAT_TILT, Action.BAG_SEARCH, Action.WRONG_ITEM, Action.STOW,
             Action.CUP_ENTER, Action.POUCH_INVITE},
    "touch": {Action.WAVE, Action.HIGHFIVE, Action.NUZZLE},
    "play": {Action.INVITE_PLAY, Action.BALANCE, Action.GIFT_INVITE},
    "dance": {Action.INVITE_DANCE, Action.DANCE},
    "calm": {Action.WORK_BREATHE, Action.WORK_NAP, Action.WORK_STRETCH} | IDLE_PERFORMANCES,
}


def action_family(action):
    return next((name for name, actions in FAMILIES.items() if action in actions), action.value)


class ActionDirector:
    def __init__(self,asset_root: Path,rng=None,options=None):
        self.rng=rng or random.Random()
        self.recent=[]
        self.last_used={}
        self.context_name="idle"
        self.context_until=0.0
        self.pools=DEFAULTS
        self.options = options or BehaviorOptions()
        try:
            data=json.loads((asset_root/"behavior.json").read_text(encoding="utf-8"))
            if isinstance(data,dict) and data.get("version")==1 and isinstance(data.get("pools"),dict):self.pools=data["pools"]
        except (OSError,ValueError):
            pass

    def context(self,name,now):
        self.context_name=name
        self.context_until=now+60

    def context_at(self,now):
        return self.context_name if now<self.context_until else "idle"

    def remember(self,action,now):
        if action == Action.NONE:
            return
        self.recent=(self.recent+[action])[-4:]
        self.last_used[action]=now

    def shift_clock(self,delta):
        self.context_until+=delta
        self.last_used={key:value+delta for key,value in self.last_used.items()}

    def choose(self,mode,now,favorite="pet",*,new_idle_first=False,allow_pouch=False):
        if mode=="idle" and self.context_at(now)!="idle":mode=self.context_at(now)
        fallback=DEFAULTS.get(mode,DEFAULTS["idle"])
        raw=self.pools.get(mode,fallback)
        if not isinstance(raw,dict):raw=fallback
        weights={Action(key):float(value) for key,value in raw.items()
                 if key in fallback and type(value) in (int,float) and 0<value<=100}
        if not weights:weights={Action(k):float(v) for k,v in fallback.items()}
        if mode=="story":
            if (allow_pouch and not self.options.reduced_motion and favorite != "work"
                    and now-self.last_used.get(Action.POUCH_INVITE, float("-inf")) >= RETRY_AFTER):
                weights[Action.POUCH_INVITE] = 2
            preferred={"pet":Action.NUZZLE,"highfive":Action.HIGHFIVE,"fetch":Action.INVITE_PLAY}.get(favorite)
            if favorite == "dance":
                weights[Action.INVITE_DANCE] = 3
            elif favorite == "work":
                weights = {Action.WORK_BREATHE: 6, Action.WORK_STRETCH: 1}
            if preferred in weights:weights[preferred]+=2
        if mode in {"idle", "story"} and not (mode == "story" and favorite == "work"):
            if mode == "story" and self.options.preferred == "dance":
                weights.setdefault(Action.INVITE_DANCE, 1)
            if mode == "story" and self.options.preferred == "calm":
                weights.setdefault(Action.WORK_BREATHE, 1)
            weights = {action: value * (1.75 if action_family(action) == self.options.preferred else
                                        0.4 if action_family(action) == self.options.less else 1)
                       for action, value in weights.items()}
        if self.options.reduced_motion:
            weights = {action: value for action, value in weights.items()
                       if action not in {Action.INVITE_PLAY, Action.INVITE_DANCE, Action.BALANCE,
                                         Action.CUP_ENTER, Action.GIFT_INVITE} | IDLE_PERFORMANCES}
        if not weights:
            weights = {Action.WORK_BREATHE: 1, Action.WORK_STRETCH: 1}
        if new_idle_first:
            new_idle = {action: value for action, value in weights.items() if action in IDLE_PERFORMANCES}
            if new_idle:
                weights = new_idle
        recent_limit = {"work": 1, "work-idle": 4}.get(mode, 2)
        excluded=self.recent[-recent_limit:]
        available={key:value for key,value in weights.items() if key not in excluded}
        if not available:available=weights
        if self.recent:
            different = {key: value for key, value in available.items()
                         if action_family(key) != action_family(self.recent[-1])}
            if different:
                available = different
        cooled={key:value for key,value in available.items() if now-self.last_used.get(key,float("-inf"))>=70}
        if cooled:available=cooled
        names=list(available)
        return self.rng.choices(names,weights=[available[name] for name in names],k=1)[0]
