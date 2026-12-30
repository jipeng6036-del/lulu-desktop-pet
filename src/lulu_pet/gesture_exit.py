"""Finish an interrupted gesture from the last frame the user actually saw."""
from dataclasses import dataclass

PAW_EXIT_CLIPS = {"idle_stretch": "idle-shoulder", "idle_full_stretch": "rest-stretch",
                  "idle_cheek": "idle-cheek", "break_stretch": "rest-stretch"}
# Drag restarts the 30 Hz presentation clock. Aim halfway between ticks
# four and five so timer jitter does not defer the final pose by a tick.
IDLE_PAW_DRAG_EXIT_LIMIT = .15

@dataclass
class GestureExit:
    start: float
    duration: float
    segments: tuple
    first_pose: object
    first_token: tuple
    endpoint_at: float | None = None
    first_raw: bool = False

    @property
    def end(self):
        return self.start+self.duration

    def frame(self, library, now):
        t=max(0,(now-self.start)/self.duration)
        if t==0 and self.first_pose is not None:
            return self.first_pose,self.first_token
        weights = [3 if name.startswith("gemini-nuzzle") else 1 for name, _, _ in self.segments]
        total = sum(max(1, abs(b-a)) * weight for (_, a, b), weight in zip(self.segments, weights))
        pos = min(total, t * total)
        for (name, a, b), weight in zip(self.segments, weights):
            length = max(1, abs(b-a)) * weight
            if pos<=length:
                i = a + min(abs(b-a), round(pos / weight)) * (1 if b >= a else -1)
                return library.frame(name,i/library.fps),(name,i)
            pos-=length
        name,_,b=self.segments[-1]
        return library.frame(name,b/library.fps),(name,b)

def brush_landing_segments(library, token):
    name,index=token
    if name=="pet-enter":
        # A short stroke releases the partly raised posture directly.
        return [(name,index,0)]
    if name=="brush-exit":
        return [(name,index,library.count(name)-1)]
    period=library.count(name)-1
    if period<=0:return []
    join=min(period,library.specs.get("brush-exit",{}).get("brush_join",8))
    forward=(join-index)%period
    if forward <= period/2:
        path=[(name,index,join)] if index<=join else [(name,index,period),(name,0,join)]
    else:
        path=[(name,index,join)] if index>=join else [(name,index,0),(name,period,join)]
    return path+[("brush-exit",0,library.count("brush-exit")-1)]

def interrupted_brush_segments(library, token):
    """Take the shorter continuous route back to the matching open-eyed stance."""
    name,index=token
    normal=brush_landing_segments(library,token)
    if name=="pet-enter":
        return normal
    cycle="brush" if name=="brush-exit" else name
    period=library.count(cycle)-1
    entered=library.count("pet-enter")-1
    if period<=0 or entered<=0:return normal
    join=min(period,library.specs.get("brush-exit",{}).get("brush_join",8))
    at=join if name=="brush-exit" else index
    # The last/first loop frames and the final entry frame are exact anchors.
    nearest=0 if at<=period/2 else period
    back=([(name,index,0)] if name=="brush-exit" else [])+[(cycle,at,nearest),("pet-enter",entered,0)]
    return min((normal,back),key=lambda path:sum(abs(b-a) for _,a,b in path))


def recovery_offer_segments(library, index):
    segments = [("recovery-offer", index, library.count("recovery-offer") - 1)]
    for name in ("recovery-game-release", "recovery-release"):
        if library.count(name):
            segments.append((name, 0, library.count(name) - 1))
            break
    return segments


def gesture_exit(library, previous, token, upcoming, now, first_pose):
    if not token or previous == upcoming or upcoming in {"land", "brush-exit", "recovery-ready", "recovery-tracking"}:
        return None
    if upcoming == "fetch" and previous in {"recovery-ready", "recovery-tracking"}:
        return None
    if previous == "recovery-tracking" and upcoming in {"recovery-offer", "deliver"}:
        # A cancelled pickup has already put the orange back in Lulu's
        # hands. Finishing the empty-paw release would leave it floating.
        return None
    name,index=token
    last=library.count(name)-1
    if last<1:return None

    if name == PAW_EXIT_CLIPS.get(previous):
        # The short tracks reverse in place. The full stretch has its
        # own descent and ends at rest with both eyes open.
        end = last if name == "rest-stretch" and index >= last / 2 else 0
        if index == end:
            return None
        cap = IDLE_PAW_DRAG_EXIT_LIMIT if upcoming == "lift" else .34
        return GestureExit(now, min(cap, abs(index-end) / library.fps), ((name, index, end),), first_pose, token)
    if previous in {"brush","brush-exit"}:
        if name not in {"pet-enter","pet-loop","brush","brush-exit"}:
            return None
        if upcoming=="lift":
            bank="brush-lift-loop"
            if name=="pet-enter":bank="brush-lift-entry"
            elif name=="brush-exit":bank=f"brush-lift-settle-{index//24}"
            first=(index%24)*6
            if library.count(bank)>=first+6:
                return GestureExit(now,5/library.fps,((bank,first,first+5),),first_pose,token)
        segments=interrupted_brush_segments(library,token)
    elif previous in {"pet","release","cuddle","work_cuddle"}:
        if upcoming in {"pet","release","cuddle","work_cuddle","lift"}:
            return None
        if name=="touch-relax-enter":
            segments=[(name,index,0)]
        elif name=="touch-relax-hold":
            segments=[("touch-relax-exit",0,library.count("touch-relax-exit")-1)]
        elif name in {"touch-relax-exit","touch-nuzzle"}:
            segments=[(name,index,last)]
        elif name=="cuddle-join":
            segments=[(name,index,index//4*4),("touch-relax-enter",index//4,0)]
        elif name == "gemini-nuzzle":
            # The bank stores four strengths for each authored exposure.
            exposure, strength = divmod(index, 4)
            final = last // 4
            if exposure >= final - 3 and strength == 0:
                # The eyes are already open. The entry bridge would shut
                # them again, followed by a second, unrelated release.
                return None
            if exposure >= final / 2 and exposure < final:
                # From the return stroke follow the actual film forward,
                # tapering its strength as the hand comes away.
                cells = [4*i + round(strength * (final-i) / (final-exposure))
                         for i in range(exposure, final+1)]
                return GestureExit(now, min(.55, len(cells)/library.fps),
                                   tuple((name, cell, cell) for cell in cells), first_pose, token)
            # An interruption on the way in still uses the held contact pose.
            segments = []
            for step in range(strength, -1, -1):
                cell = exposure * 4 + step
                segments.append((name, cell, cell))
            bridge = "gemini-nuzzle-release"
            if library.count(bridge) >= exposure * 4 + 4:
                segments.append((bridge, exposure * 4, exposure * 4 + 3))
            segments.append(("touch-relax-enter", library.count("touch-relax-enter") - 1, 0))
        else:return None
    elif previous in {"highfive", "contact", "rhythm-highfive", "rhythm-contact"}:
        if upcoming in {"contact", "rhythm-contact", "rhythm-highfive"}:return None
        if name=="contact":segments=[(name,index,last)]
        elif name=="highfive-enter":segments=[(name,index,0)]
        elif name=="highfive-close":segments=[(name,index,last)]
        elif name in {"highfive-loop","highfive-look"}:
            anchor = last if name == "highfive-loop" and index > last / 2 else 0
            segments=[(name,index,anchor),("highfive-close",0,library.count("highfive-close")-1)]
        else:return None
    elif previous == "happy_wiggle" and name.startswith("dance-") and name.endswith("-short"):
        segments = [(name, index, last)]
    elif previous in {"shy_glance", "work_breathe", "look_far_offer", "invite_dance"} and name in {
            "rest-look", "look-far", "dance-routine-gentle"}:
        segments = [(name, index, 0 if name == "rest-look" or index < last / 2 else last)]
    elif previous == "pouch_invite" and name == "feed-open":
        if upcoming == "feed":
            return None
        segments = [(name, index, 0)]
    elif name in {"wake", "work-nap-wake"}:
        segments = [(name, index, last)]
    elif name == "recovery-offer":
        segments = recovery_offer_segments(library, index)
    elif name in {"recovery-release", "recovery-game-release"}:
        segments = [(name, index, last)]
    elif name.startswith("notice-") and not upcoming.startswith("expression-"):
        segments = [(name, index, 0)]
    elif name.startswith(("expression-", "join-")) and not upcoming.startswith("expression-"):
        segments = []
        if name.startswith("join-"):
            anchor = index // 7 * 7 + 6
            segments.append((name, index, anchor))
            expression = "expression-" + name.rsplit("-", 1)[-1]
        else:
            expression = name
            segments.append((name, index, 0 if index < last / 2 else last))
        entry = expression.replace("expression-", "notice-", 1)
        segments.append((entry, library.count(entry) - 1, 0))
    elif previous=="proud_orange" and name=="touch-relax-exit":
        # A satisfied post-meal smile can be interrupted by choosing the brush.
        # Reopen the eyes from their actual pose before presenting the new action.
        segments=[(name,index,last)]
    elif name == "act-balance":
        # Before launch, undo the crouch. In flight, lead into the landing.
        segments = [(name, index, 0 if index <= 34 else last)]
    elif name in {"balance","friendly-wave","touch-boop"}:
        end=0 if index<last/2 else last
        segments=[(name,index,end)]
    elif name == "nest-wake" and upcoming not in {"lift", "wake"}:
        segments = [(name, index, last)]
    elif (previous == "wake" and name in {"nest-enter", "sleep-enter", "work-nap-enter"}
          and upcoming not in {"lift", "wake"}):
        # A wake interrupted the descent and is playing these frames in reverse.
        segments = [(name, index, 0)]
    elif name.startswith("act-") and previous==name[4:]:
        # Bag search, a mistaken gift and stowing already share raised-paw endpoints.
        if (previous,upcoming) in {("bag_search","wrong_item"),("wrong_item","stow"),
                                   ("tickle","belly_guard")}:
            return None
        if previous == "belly_guard" and library.count("act-belly_peek"):
            if upcoming == "belly_peek":
                return None  # The peek starts at the exact guarded pose.
            end = 0
        elif previous=="bag_search":end=0
        elif previous=="body_tap":end=0 if index < 4 else last
        elif previous in {"stow", "belly_peek"}:end=last
        else:end=0 if index<last/2 else last
        segments=[(name,index,end)]
        if previous == "wrong_item":
            if end == 0 and library.specs[name].get("baked_prop"):
                # Reversing the reveal has already returned the leaf to the pouch.
                segments.append(("act-bag_search", library.count("act-bag_search") - 1, 0))
            else:
                segments.append(("act-stow", 0, library.count("act-stow") - 1))
    else:
        return None
    segments=tuple((n,a,b) for n,a,b in segments if b>=0 and (a!=b or n=="gemini-nuzzle"))
    distance=sum(max(1,abs(b-a)) for _,a,b in segments)
    if distance == 0 or (distance < 2 and not name.startswith("nest-")):return None
    # Direct regrips take over the HWND immediately. Voluntary gestures can
    # spend longer completing a release, while their own authored clock waits.
    if previous in {"brush","brush-exit"}:
        # Normal handoffs use every authored exposure. The HWND already follows
        # a physical drag; allow only a modest acceleration for that direct grip.
        speed=library.fps*(1.25 if upcoming=="lift" else 1.)
        return GestureExit(now,distance/speed,segments,first_pose,token)
    if name == "gemini-nuzzle":
        return GestureExit(now, .68, segments, first_pose, token)
    cap = (.18 if previous == "highfive" else .25) if upcoming == "lift" else .55
    return GestureExit(now,min(cap,max(2/library.fps,distance/48)),segments,first_pose,token)
