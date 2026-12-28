"""Prepare sprite frames for native desktop overlays."""

from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from lulu_pet.clip_library import ClipLibrary


ALPHA_CUTOFF = 96
ALPHA_TABLE = [0 if value < ALPHA_CUTOFF else 255 for value in range(256)]
SOLID = [0]*255+[255]
PALE = [255 if i>=159 else 0 for i in range(256)]
LOW_CHROMA = [255 if i<86 else 0 for i in range(256)]
MATTE_DELTA = [max(0,min(255,(i-10)*12)) for i in range(256)]
VISIBLE = [0 if value < 16 else 255 for value in range(256)]
NEAR_OPAQUE = [0 if value < 240 else 255 for value in range(256)]
DARK_EDGE_WEIGHT = [max(0, min(255, (155 - red) * 5)) for red in range(256)]
DARK_EDGE_DELTA = [max(0, min(255, (difference - 48) * 8)) for difference in range(256)]
ENOUGH_COVERAGE = [0]*20 + [255]*236
MATTE_RADIUS = 3
# Cropping, placing and copying a tile back has a fixed cost. Require a
# meaningful reduction in blurred area for every tile we would move.
MIN_SAVED_PIXELS_PER_TILE = 2000


def resize_sprite(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Apply Pillow's premultiplied Lanczos passes while skipping empty bands."""
    target_width, target_height = size
    if image.mode != "RGBA" or image.size == size:
        return image.resize(size, Image.Resampling.LANCZOS)

    bounds = image.getbbox()
    if bounds is None:
        return image.resize(size, Image.Resampling.LANCZOS)
    left, top, right, bottom = bounds
    if ((right - left) * 10 >= image.width * 9 and
            (bottom - top) * 10 >= image.height * 9):
        return image.resize(size, Image.Resampling.LANCZOS)

    # Keep the full coordinate range on the resampled axis in each pass.
    # Pillow quantizes the horizontal premultiplied result before the vertical
    # pass. Even RGB in a rounded-to-zero alpha pixel can affect that pass.
    band = image.crop((0, top, image.width, bottom)).convert("RGBa")
    band = band.resize((target_width, band.height), Image.Resampling.LANCZOS)
    bounds = band.getbbox(alpha_only=False)
    if bounds is None:
        return Image.new("RGBA", size)
    left, _, right, _ = bounds
    columns = Image.new("RGBa", (right - left, image.height))
    columns.paste(band.crop((left, 0, right, band.height)), (0, top))
    resized = columns.resize((columns.width, target_height), Image.Resampling.LANCZOS)
    output = Image.new("RGBA", size)
    output.paste(resized.convert("RGBA"), (left, 0))
    output.info = image.info.copy()
    return output


def transform_sprite(image, size, method, data, *, smooth_edges=False):
    premultiplied = image.convert("RGBa")
    cubic = premultiplied.transform(size, method, data, resample=Image.Resampling.BICUBIC)
    if not smooth_edges:
        return cubic.convert("RGBA")

    # Cubic ringing can create dark pixels at a moving alpha boundary.
    # Keep the cubic detail only inside the opaque part of the sprite.
    linear = premultiplied.transform(size, method, data, resample=Image.Resampling.BILINEAR)
    opaque = linear.getchannel("a").filter(ImageFilter.MinFilter(3)).point(SOLID)
    return Image.composite(cubic, linear, opaque).convert("RGBA")


def _padded_box(box, padding, size):
    left,top,right,bottom=box
    return (max(0,left-padding),max(0,top-padding),
            min(size[0],right+padding),min(size[1],bottom+padding))


def _matte_mask(local, edge):
    r, g, b, _ = local.split()
    low = ImageChops.darker(ImageChops.darker(r, g), b)
    # With a binary edge, min(low, edge) is zero everywhere else. Most
    # frames only need the chroma test near a prop, or nowhere at all.
    pale = ImageChops.darker(low, edge).point(PALE)
    box = pale.getbbox()
    if not box:
        return None
    left, top, right, bottom = box
    sparse = (right-left)*(bottom-top)*2 < local.width*local.height
    if sparse:
        r, g, b, low = (channel.crop(box) for channel in (r, g, b, low))
    high = ImageChops.lighter(ImageChops.lighter(r, g), b)
    neutral = ImageChops.subtract(high, low).point(LOW_CHROMA)
    if not sparse:
        return ImageChops.multiply(pale, neutral)
    pale.paste(ImageChops.multiply(pale.crop(box), neutral), box)
    return pale


def _matte_tiles(mask, bounds):
    """Find disjoint pieces of a large rim, leaving room for the blur."""
    left, top, right, bottom = bounds
    width, height = right-left, bottom-top
    if (width*height < 36000 or
            min(left, top, mask.width-right, mask.height-bottom) < MATTE_RADIUS):
        return []
    # Bound bookkeeping for large sprites. The grid only partitions the
    # mask; it never changes sampling coordinates or image resolution.
    columns = min(5, max(1, round(width/74)))
    rows = min(6, max(1, round(height/84)))
    pieces = []
    for row in range(rows):
        for col in range(columns):
            x, y = left + col*width//columns, top + row*height//rows
            cell = x, y, left + (col+1)*width//columns, top + (row+1)*height//rows
            ink = mask.crop(cell).getbbox()
            if ink:
                pieces.append((x+ink[0], y+ink[1], x+ink[2], y+ink[3]))
    return pieces


def _matte_colors(interior, mask):
    bleed = interior.convert("RGBa").filter(ImageFilter.BoxBlur(MATTE_RADIUS)).convert("RGBA")
    valid = bleed.getchannel("A").point(ENOUGH_COVERAGE)
    excess = ImageChops.subtract(interior.getchannel("B"), bleed.getchannel("B")).point(MATTE_DELTA)
    return bleed, ImageChops.multiply(mask, ImageChops.multiply(valid, excess))


def _correct_matte(output, origin, local, core, mask, bounds):
    tiles = _matte_tiles(mask, bounds)
    pad = MATTE_RADIUS
    width = max((r-l for l, t, r, b in tiles), default=0) + 2*pad
    height = sum(b-t+2*pad for l, t, r, b in tiles)
    support = _padded_box(bounds, pad, local.size)
    saved = (support[2]-support[0])*(support[3]-support[1]) - width*height
    if len(tiles) < 2 or saved < len(tiles)*MIN_SAVED_PIXELS_PER_TILE:
        interior = local.crop(support)
        interior.putalpha(core.crop(support))
        bleed, weight = _matte_colors(interior, mask.crop(support))
        output.paste(bleed, (origin[0]+support[0], origin[1]+support[1]), weight)
        return

    # Pack the edge pieces into one blur pass. Each piece has the complete
    # neighbourhood from the original image. Only the unpadded centres are
    # written back, so even adjacent tiles blend each output pixel once.
    strip = Image.new("RGBA", (width, height))
    selected = Image.new("L", strip.size)
    destinations = []
    y = 0
    for left, top, right, bottom in tiles:
        area = left-pad, top-pad, right+pad, bottom+pad
        piece = local.crop(area)
        piece.putalpha(core.crop(area))
        strip.paste(piece, (0, y))
        selected.paste(mask.crop((left, top, right, bottom)), (pad, y+pad))
        centre = pad, y+pad, pad+right-left, y+pad+bottom-top
        destinations.append((centre, (origin[0]+left, origin[1]+top)))
        y += piece.height
    bleed, weight = _matte_colors(strip, selected)
    for centre, destination in destinations:
        output.paste(bleed.crop(centre), destination, weight.crop(centre))


def color_key_image(image: Image.Image) -> Image.Image:
    output = image.copy()
    mask = image.getchannel("A").point(ALPHA_TABLE)
    bounds = mask.getbbox()
    if bounds:
        # One transparent row/column is enough for Pillow's replicated
        # border. On large images retain the full support for tiled blurs.
        padding = MATTE_RADIUS if image.width*image.height > 100000 else 1
        region = _padded_box(bounds, padding, image.size)
        local = image.crop(region)
        solid = mask.crop(region)
        core = solid.filter(ImageFilter.BoxBlur(2)).point(SOLID)
        suspects = _matte_mask(local, ImageChops.subtract(solid, core))
        rim = suspects.getbbox() if suspects is not None else None
        if rim:
            _correct_matte(output, region, local, core, suspects, rim)
    output.putalpha(mask)
    return output


def contact_shadow(image: Image.Image, lifted=False, contact=1.0, offset=(0,0)) -> Image.Image:
    if lifted or contact <= 0:
        return image
    sx, sy = image.width/192, image.height/208
    shadow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(shadow)
    for box, color in (((51, 183, 141, 192), (195, 195, 195, 255)),
                       ((57, 185, 135, 191), (175, 175, 175, 255)),
                       ((65, 186, 127, 190), (155, 155, 155, 255))):
        scaled=[]
        for index,value in enumerate(box):
            center,scale=(96,sx) if index%2==0 else (187,sy)
            scaled.append(round((center+(value-center)*contact)*scale)+offset[index%2])
        draw.ellipse(tuple(scaled),fill=color)
    return Image.alpha_composite(shadow, image)


def _remove_dark_fringe(image: Image.Image, alpha: Image.Image) -> Image.Image:
    visible = alpha.point(VISIBLE)
    edge = ImageChops.subtract(visible, visible.filter(ImageFilter.MinFilter(3)))
    dark = image.getchannel("R").point(DARK_EDGE_WEIGHT)
    suspects = ImageChops.multiply(edge, dark)
    bounds = suspects.getbbox()
    if bounds is None:
        return image

    # Interpolated clips can carry matte color at the silhouette. Sample
    # nearby opaque fur to correct that narrow band without touching alpha.
    box = _padded_box(bounds, 5, image.size)
    interior = image.crop(box)
    core = alpha.crop(box).point(NEAR_OPAQUE).filter(ImageFilter.MinFilter(3))
    interior.putalpha(core)
    guide = interior.convert("RGBa").filter(ImageFilter.BoxBlur(4)).convert("RGBA")
    guide_red, _, guide_blue, support = guide.split()
    usable = support.point(lambda value: 255 if value >= 20 else 0)
    warm = ImageChops.subtract(guide_red, guide_blue).point(lambda value: 255 if value >= 55 else 0)
    delta = ImageChops.subtract(guide_red, image.getchannel("R").crop(box)).point(DARK_EDGE_DELTA)
    weight = ImageChops.multiply(suspects.crop(box), ImageChops.multiply(delta, ImageChops.multiply(usable, warm)))
    if weight.getbbox() is None:
        return image
    corrected = image.copy()
    corrected.paste(guide.convert("RGB"), box[:2], weight)
    corrected.putalpha(alpha)
    return corrected


def prepare_actor_frame(image: Image.Image, *, color_key: bool, contact: float = 1.0,
                        shift=(0, 0), floor_offset=(0, 0)):
    if color_key:
        image = color_key_image(image)
    if shift != (0, 0):
        canvas = Image.new("RGBA", image.size)
        canvas.paste(image, shift)
        image = canvas
    mask = image.getchannel("A")
    if not color_key:
        # Keep the hit region separate from the antialiased visual edge.
        image = _remove_dark_fringe(image, mask)
        mask = mask.point(ALPHA_TABLE)
    return mask, contact_shadow(image, contact=contact, offset=floor_offset)


class DetailLookahead:
    """Prepare a short run of unmodified detail pages away from the Tk thread."""

    LIMIT = 6

    def __init__(self, clips: ClipLibrary, sequence: tuple[str, ...], *, color_key: bool = True) -> None:
        # Each thread owns its archive handles and page cache.
        self._clips = ClipLibrary(clips.root)
        self._sequence = sequence
        self._color_key = color_key
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Lulu-detail")
        self._pending = {}

    def _prepare(self, token, size):
        image = self._clips.detail_page(*token)
        if image is None:
            return None
        return prepare_actor_frame(resize_sprite(image, size), color_key=self._color_key)

    def take(self, token, size):
        future = self._pending.pop((token, size), None)
        if future is None:
            return None
        if future.done():
            return future.result()
        # A late decode must never hold up the current Tk render.
        future.cancel()
        return None

    def request_after(self, token, size, sequence=None):
        name, index = token
        needed = []
        sequence = self._sequence if sequence is None else sequence
        for clip in sequence[sequence.index(name):]:
            count = self._clips.count(clip)
            if type(count) is not int:
                continue
            start = index + 1 if clip == name else 0
            stop = min(start + self.LIMIT - len(needed), count)
            needed.extend(((clip, frame), size) for frame in range(start, stop))
            if len(needed) == self.LIMIT:
                break
        for key in self._pending.keys() - set(needed):
            self._pending.pop(key).cancel()
        for key in needed:
            if key not in self._pending:
                self._pending[key] = self._executor.submit(self._prepare, *key)

    def clear(self):
        for future in self._pending.values():
            future.cancel()
        self._pending.clear()

    def close(self):
        self.clear()
        self._executor.shutdown(wait=True, cancel_futures=True)
        self._clips.close()
