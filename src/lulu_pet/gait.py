"""Select authored turn and stride poses without resetting the feet on a reversal."""
from math import hypot, tau
from lulu_pet.clip_library import ClipLibrary, PAGE_CACHE_LIMIT
from lulu_pet.desktop_image import ALPHA_TABLE

TURN_FRAMES=13
PHASES=18
LEVELS=5

# Stable contact spans in the two authored walks. On crossed or airborne
# frames the lowest alpha pixel can belong to a different foot entirely.
STROLL_CONTACTS = {
    "gait-left": ((0, 3, 56, 105), (9, 14, 91, 136)),
    "gait-right": ((0, 6, 48, 116), (9, 12, 95, 144)),
}


def gait_index(yaw, phase, stride=None):
    yaw=min(1.0,abs(yaw))
    if yaw<=.68:
        return round((TURN_FRAMES-1)*yaw/.68)
    level=round((yaw-.68)/.32*LEVELS)
    if stride is not None:
        level = max(1, min(level, round(stride * LEVELS)))
    elif level==0:
        return TURN_FRAMES-1
    return TURN_FRAMES+(level-1)*PHASES+round(phase/tau*PHASES)%PHASES


class GaitPlayer:
    def __init__(self,root,prefix="gait"):
        # Two stride levels in each direction survive a quick reversal.
        # Empty-handed motion shares at most 72 base poses (about 11 MiB).
        pages = 4*PHASES if prefix == "gait" else PAGE_CACHE_LIMIT
        self.clips = ClipLibrary(root, cache_limit=2, compact=True, page_cache_limit=pages)
        self.prefix=prefix
        self.yaw=0.0
        self.phase=0.0
        self.last_at=None
        self.neutral_at=0.0
        self.was_walking=False
        self.keep_pages_until = None
        self.hit_targets = None
        self.last_token = None
        self.clear_contact()

    def clear_contact(self):
        self.contact_key=None
        self.contact_origin=None
        self.last_plant_position=None
        self.pelvis=(0.,0.)
        self.plant_at=None

    def stroll_foot_patch(self, token, image, window_x):
        name, index = token
        if index >= TURN_FRAMES:
            phase = (index-TURN_FRAMES) % PHASES
            for first, last, left, right in STROLL_CONTACTS.get(name, ()):
                if not first <= phase <= last:
                    continue
                band = image.crop((left, 182, right, 188)).getchannel("A").point(ALPHA_TABLE)
                box = band.getbbox()
                if box is None:
                    break
                x = left + (box[0]+box[2]-1)/2
                key = ("stroll", name, first)
                if self.contact_key != key:
                    self.clear_contact()
                    self.contact_key = key
                    self.contact_origin = window_x+x, 182
                    return None
                dx = max(-6., min(6., self.contact_origin[0]-window_x-x))
                if abs(dx) < .1:
                    return None
                return (x, 182), (dx, 0), (14, 9), (34, 31)
        self.clear_contact()
        return None

    def planted_offset(self, token, position, now):
        name,index=token
        spec = self.clips.specs.get(name, {})
        soles = spec.get("soles", [])
        if index<TURN_FRAMES or index>=len(soles):
            self.clear_contact()
            return None
        phase=(index-TURN_FRAMES)%PHASES
        left = name.endswith("left")
        exchanges = spec.get("support_exchanges", (9, 17) if left else (0, 9))
        start, end = exchanges
        stance = int(not start <= phase < end)
        key=(name,stance)
        x,y=soles[index]
        scene=(position[0]+x,position[1]+y)
        previous=self.last_plant_position
        dt=min(.1,max(0.,now-self.plant_at)) if self.plant_at is not None else 0.
        if self.contact_key!=key:
            self.contact_key=key
            # Choose the footprint near the middle of the contact arc.
            # Use the filmed shoe's own backstroke plus the actual travel
            # direction, including on diagonal returns.
            end_phase = ((end if stance == 0 else start) - 1) % PHASES
            travel=((end_phase-phase)%PHASES)/PHASES*self.cycle_distances[int(not left)]
            end_x,end_y=soles[index-phase+end_phase]
            mx,my=(0.,0.) if previous is None else (position[0]-previous[0],position[1]-previous[1])
            norm=hypot(mx,my)
            ux,uy=(mx/norm,my/norm) if norm>.08 else ((-1 if left else 1),0.)
            ox=max(-12,min(12,.5*(ux*travel+end_x-x)))
            oy=max(-12,min(12,.5*(uy*travel+end_y-y)))
            self.contact_origin=(scene[0]+ox,scene[1]+oy)
        self.plant_at=now
        self.last_plant_position=position
        limit = 10 if "support_exchanges" in spec else 18
        dx=max(-limit,min(limit,self.contact_origin[0]-scene[0]))
        dy=max(-limit,min(limit,self.contact_origin[1]-scene[1]))
        # The pelvis follows gradually when support switches between feet.
        px,py=self.pelvis
        change=dt*60
        px+=max(-change,min(change,.45*dx-px))
        py+=max(-change,min(change,.45*dy-py))
        self.pelvis=(px,py)
        return (x,y),(dx,dy)

    def warm(self):
        return all(self.clips.frame(self.prefix+"-"+side,0) is not None for side in ("left","right"))

    @property
    def cycle_distances(self):
        values = []
        for key in (self.prefix+"-left",self.prefix+"-right"):
            raw = self.clips.specs.get(key,{}).get("cycle_distance",50)
            values.append(float(raw) if isinstance(raw,(float,int)) and 24<=raw<=100 else 50.0)
        return tuple(values)

    def begin_settle(self, now):
        if self.last_at is None or abs(self.yaw) < .025:
            return None
        if self.was_walking:
            self.neutral_at = now + abs(self.yaw) / 3.5
            self.was_walking = False
        return self.neutral_at if now < self.neutral_at else None

    def sample(self,ambient,now):
        self.hit_targets = None
        self.last_token = None
        walking=ambient is not None and ambient.walking
        if walking:
            self.keep_pages_until = now + 2
            self.neutral_at = 0.0
            self.yaw=ambient.facing
            self.phase=ambient.step_phase
            self.was_walking=True
        elif self.last_at is None or abs(self.yaw)<.025:
            if self.keep_pages_until is not None and now >= self.keep_pages_until:
                self.clips.trim_pages(PAGE_CACHE_LIMIT)
                self.keep_pages_until = None
            self.last_at=None
            self.was_walking=False
            return None
        else:
            self.begin_settle(now)
            dt=max(0.0,min(.1,now-self.last_at))
            self.yaw-=max(-3.5*dt,min(3.5*dt,self.yaw))
        self.last_at=now
        clip=self.prefix+("-left" if self.yaw<0 else "-right")
        index = gait_index(self.yaw, self.phase, ambient.travel_stride if walking else None)
        frame = self.clips.frame(clip,index/self.clips.fps)
        if frame is not None:
            self.last_token = (clip, index)
            self.hit_targets = self.clips.hit_targets(self.last_token)
        return frame
