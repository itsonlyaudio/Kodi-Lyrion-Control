import colorsys
import hashlib
import io
import json
import math
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs


COMMON_PATH = xbmcaddon.Addon("script.lyrion.common").getAddonInfo("path")
LOG_PREFIX = "Lyrion"
LOGO_PATH = ""


PLAYLIST_CONTROL_ID = 300
REFRESH_CONTROL_ID = 104
ACTION_NAV_BACK = 92
ACTION_PLAYER_PLAYPAUSE = 229
REPEAT_CONTROL_ID = 107
SHUFFLE_CONTROL_ID = 109
PLAYLIST_PAGE_SIZE = 100
GUI_SOUND_MODE_SETTING = "audiooutput.guisoundmode"
PROGRESS_LEFT = 60 + 190
TIME_LABEL_LEFT = 60 + 50
TIME_LABEL_RIGHT = 60 + 1750
TIME_DIGIT_ADVANCE = 17.2
TIME_COLON_ADVANCE = 9.1
TIME_MINUS_ADVANCE = 9.8
TIME_TEXT_MARGIN = 4
TIME_BAR_GAP = 20
PROGRESS_TOP = 35 + 850
PROGRESS_WIDTH = 1420
PROGRESS_HEIGHT = 14
VOLUME_LEFT = 60 + 1330
VOLUME_TRACK_TOP = 35 + 28
VOLUME_WIDTH = 200
VOLUME_TRACK_HEIGHT = 6
VOLUME_DOT_SIZE = 20
VOLUME_DOT_TOP = 35 + 31 - VOLUME_DOT_SIZE // 2
WINDOW_ID = 11000
REFRESH_OWNER_PROPERTY = "NowPlayingRefreshOwner"
MAX_ARTWORK_BYTES = 20 * 1024 * 1024
BLUR_SOURCE_SIZE = (480, 270)
BLUR_RADIUS = 18
COVER_CORNER_RADIUS_RATIO = 22 / 650
BACKDROP_SIZE = (960, 540)
COVER_MAX_SIZE = 800
PREFETCH_AHEAD = 3
CACHE_KEEP_COVERS = 100
ACCENT_DEFAULT = "FFFFB092"
ACCENT_GREY_COVER = "FF1976D2"
ACCENT_VALUE = 0.8235
ACCENT_MAX_SATURATION = 0.8
PROGRESS_TRACK_ALPHA = "40"


def play_pause_icon(mode):
    if mode == "play":
        return "icon-play-active.png"
    if mode in ("pause", "paused"):
        return "icon-pause-active.png"
    return "icon-play.png"


def format_time(value):
    try:
        seconds = max(0, int(float(value)))
    except (TypeError, ValueError, OverflowError):
        seconds = 0
    return "{}:{:02d}".format(seconds // 60, seconds % 60)


def format_playlist_time(value):
    seconds = max(0, int(value))
    hours, remainder = divmod(seconds, 3600)
    if hours:
        minutes, seconds = divmod(remainder, 60)
        return "{}:{:02d}:{:02d}".format(hours, minutes, seconds)
    return format_time(seconds)


def get_playlist(data):
    playlist = data.get("playlist_loop", [])
    if isinstance(playlist, dict):
        playlist = list(playlist.values())
    if not isinstance(playlist, list):
        return []
    return [item for item in playlist if isinstance(item, dict)]


def playlist_item_label(track, is_current):
    title = track.get("title") or "Unknown title"
    artist = track.get("artist") or ""
    if is_current:
        title = "[B]{}[/B]".format(title)
        artist = "[B]{}[/B]".format(artist) if artist else ""
    return "{}  -  {}".format(title, artist) if artist else title


class SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file_handle, code, message, headers, url):
        redirected = super().redirect_request(
            request, file_handle, code, message, headers, url
        )
        if redirected is not None:
            original = urllib.parse.urlsplit(request.full_url)
            destination = urllib.parse.urlsplit(url)
            if (original.scheme, original.netloc) != (
                destination.scheme,
                destination.netloc,
            ):
                redirected.remove_header("Authorization")
        return redirected


def is_grey(rgb):
    return (
        abs(rgb[0] - rgb[1]) < 2
        and abs(rgb[0] - rgb[2]) < 2
        and abs(rgb[1] - rgb[2]) < 2
    )


class ColorBox:
    def __init__(self, ranges, points):
        self.ranges = ranges
        self.points = points
        self._count = None
        self._volume = None

    def count(self):
        if self._count is None:
            self._count = sum(point[3] for point in self.points)
        return self._count

    def volume(self):
        if not self._volume:
            r1, r2, g1, g2, b1, b2 = self.ranges
            self._volume = (r2 - r1 + 1) * (g2 - g1 + 1) * (b2 - b1 + 1)
        return self._volume

    def average(self):
        step = 8
        total = red = green = blue = 0
        for point_r, point_g, point_b, population in self.points:
            total += population
            red += population * (point_r + 0.5) * step
            green += population * (point_g + 0.5) * step
            blue += population * (point_b + 0.5) * step
        if total:
            return (int(red / total), int(green / total), int(blue / total))
        r1, r2, g1, g2, b1, b2 = self.ranges
        return (
            int(step * (r1 + r2 + 1) / 2),
            int(step * (g1 + g2 + 1) / 2),
            int(step * (b1 + b2 + 1) / 2),
        )


def split_color_box(box):
    r1, r2, g1, g2, b1, b2 = box.ranges
    extents = (r2 - r1 + 1, g2 - g1 + 1, b2 - b1 + 1)
    if box.count() == 1:
        return [ColorBox(list(box.ranges), box.points)]
    axis = 0 if max(extents) == extents[0] else 1 if max(extents) == extents[1] else 2
    low, high = box.ranges[axis * 2], box.ranges[axis * 2 + 1]
    population_by_slice = {}
    for point in box.points:
        population_by_slice[point[axis]] = (
            population_by_slice.get(point[axis], 0) + point[3]
        )
    cumulative = {}
    total = 0
    for position in range(low, high + 1):
        total += population_by_slice.get(position, 0)
        cumulative[position] = total
    for position in range(low, high + 1):
        if cumulative[position] <= total / 2:
            continue
        left = position - low
        right = high - position
        if right >= left:
            cut = min(high - 1, int(position + right / 2))
        else:
            cut = max(low, int(position - 1 - left / 2))
        while not cumulative.get(cut):
            cut += 1
        remaining = total - cumulative[cut]
        while not remaining and cumulative.get(cut - 1):
            cut -= 1
            remaining = total - cumulative[cut]
        first, second = list(box.ranges), list(box.ranges)
        first[axis * 2 + 1] = cut
        second[axis * 2] = cut + 1
        return [
            ColorBox(first, [p for p in box.points if p[axis] <= cut]),
            ColorBox(second, [p for p in box.points if p[axis] > cut]),
        ]
    return []


def split_color_boxes(boxes, key, target):
    colors = 1
    iterations = 0
    while iterations < 1000:
        boxes.sort(key=key)
        box = boxes.pop()
        if not box.count():
            boxes.append(box)
            iterations += 1
            continue
        parts = split_color_box(box)
        if not parts:
            return
        boxes.extend(parts)
        colors += len(parts) - 1
        if colors >= target:
            return
        iterations += 1


def quantize_colors(points, max_colors):
    if not points:
        return []
    low = [min(point[channel] for point in points) for channel in range(3)]
    high = [max(point[channel] for point in points) for channel in range(3)]
    boxes = [
        ColorBox(
            [low[0], high[0], low[1], high[1], low[2], high[2]],
            points,
        )
    ]
    split_color_boxes(boxes, lambda box: box.count(), 0.75 * max_colors)
    split_color_boxes(
        boxes, lambda box: box.count() * box.volume(), max_colors - len(boxes)
    )
    boxes.sort(key=lambda box: box.count() * box.volume(), reverse=True)
    return [(box.average(), box.count()) for box in boxes]


def sampled_color_histogram(image):
    from PIL import Image, ImageChops

    data = image.tobytes()
    channels = []
    for offset in range(3):
        samples = data[offset::15]
        channels.append(Image.frombytes("L", (len(samples), 1), samples))
    bright = [channel.point(lambda value: 255 if value > 250 else 0) for channel in channels]
    near_white = ImageChops.darker(ImageChops.darker(bright[0], bright[1]), bright[2])
    binned = Image.merge(
        "RGB", [channel.point(lambda value: value >> 3) for channel in channels]
    )
    binned.paste((255, 255, 255), mask=near_white)
    return [
        (color[0], color[1], color[2], count)
        for count, color in binned.getcolors(32769)
        if color != (255, 255, 255)
    ]


VIBRANT_SWATCHES = (
    ("Vibrant", (0.5, 0.3, 0.7), (0.35, 1.0)),
    ("LightVibrant", (0.74, 0.55, 1.0), (0.35, 1.0)),
    ("DarkVibrant", (0.26, 0.0, 0.45), (0.35, 1.0)),
    ("Muted", (0.5, 0.3, 0.7), (0.0, 0.4)),
    ("LightMuted", (0.74, 0.55, 1.0), (0.0, 0.4)),
    ("DarkMuted", (0.26, 0.0, 0.45), (0.0, 0.4)),
)
VIBRANT_PREFERENCE = (
    "Vibrant", "LightVibrant", "Muted", "LightMuted", "DarkVibrant", "DarkMuted"
)


def pick_accent_color(image):
    # Mirrors LMS-Material: Vibrant swatches of the cover, sampling every fifth
    # pixel, taking the first swatch in each range, then fixing brightness.
    points = sampled_color_histogram(image)
    sample = image.copy()
    sample.thumbnail((64, 64))
    sample_data = sample.tobytes()
    average = [
        math.sqrt(sum(value * value for value in sample_data[channel::3])
                  / (len(sample_data) / 3))
        for channel in range(3)
    ]

    swatches = quantize_colors(points, 64)
    taken = set()
    chosen = {}
    for name, (_, min_luma, max_luma), (min_saturation, max_saturation) in VIBRANT_SWATCHES:
        for index, (rgb, population) in enumerate(swatches):
            _, luma, saturation = colorsys.rgb_to_hls(
                rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0
            )
            if (
                index not in taken
                and min_saturation <= saturation <= max_saturation
                and min_luma <= luma <= max_luma
            ):
                taken.add(index)
                chosen[name] = (rgb, population)
                break
    swatch = next(
        (
            chosen[name][0]
            for name in VIBRANT_PREFERENCE
            if name in chosen and chosen[name][1] > 0
        ),
        None,
    )
    if swatch is None or is_grey(average) or is_grey(swatch):
        return ACCENT_GREY_COVER
    hue, saturation, _ = colorsys.rgb_to_hsv(
        swatch[0] / 255.0, swatch[1] / 255.0, swatch[2] / 255.0
    )
    red, green, blue = colorsys.hsv_to_rgb(
        hue, min(saturation, ACCENT_MAX_SATURATION), ACCENT_VALUE
    )
    return "FF{:02X}{:02X}{:02X}".format(
        round(red * 255), round(green * 255), round(blue * 255)
    )


def read_accent_color(path):
    try:
        with open(path, "r") as handle:
            value = handle.read().strip()
        if len(value) == 8:
            int(value, 16)
            return value.upper()
    except (OSError, ValueError):
        pass
    return ACCENT_DEFAULT


def rounded_corner_mask(Image, ImageDraw, size, radius):
    mask = Image.new("L", size, 255)
    if radius <= 0:
        return mask
    supersample = 4
    circle = Image.new("L", (2 * radius * supersample,) * 2, 0)
    ImageDraw.Draw(circle).ellipse(
        (0, 0, circle.width - 1, circle.height - 1), fill=255
    )
    circle = circle.resize(
        (2 * radius, 2 * radius), getattr(Image, "Resampling", Image).LANCZOS
    )
    corner = circle.crop((0, 0, radius, radius))
    flip_x = getattr(Image, "Transpose", Image).FLIP_LEFT_RIGHT
    flip_y = getattr(Image, "Transpose", Image).FLIP_TOP_BOTTOM
    width, height = size
    mask.paste(corner, (0, 0))
    mask.paste(corner.transpose(flip_x), (width - radius, 0))
    mask.paste(corner.transpose(flip_y), (0, height - radius))
    mask.paste(corner.transpose(flip_x).transpose(flip_y), (width - radius, height - radius))
    return mask


def prune_artwork_cache(cache_dir, keep=CACHE_KEEP_COVERS):
    groups = {}
    try:
        names = os.listdir(cache_dir)
    except OSError:
        return
    for name in names:
        path = os.path.join(cache_dir, name)
        try:
            modified = os.path.getmtime(path)
        except OSError:
            continue
        group = groups.setdefault(name[:64], [0.0, []])
        group[0] = max(group[0], modified)
        group[1].append(path)
    for _, paths in sorted(groups.values(), key=lambda g: g[0], reverse=True)[keep:]:
        for path in paths:
            try:
                os.remove(path)
            except OSError:
                pass


def sized_artwork_url(url):
    for suffix in ("/image.jpg", "/cover.jpg"):
        if url.endswith(suffix):
            return url[:-len(".jpg")] + "_1024x1024_f"
    return url


def create_blurred_artwork(source_url, target_path, cover_path, accent_path, server_url, auth_header):
    from PIL import Image, ImageDraw, ImageFilter

    source = urllib.parse.urlsplit(source_url)
    server = urllib.parse.urlsplit(server_url)
    if source.scheme not in ("http", "https"):
        raise RuntimeError("Artwork URL must use HTTP or HTTPS.")
    headers = {}
    if auth_header and (source.scheme, source.netloc) == (server.scheme, server.netloc):
        headers["Authorization"] = auth_header
    opener = urllib.request.build_opener(SameOriginRedirectHandler())

    def download(url):
        request = urllib.request.Request(url, headers=headers)
        with opener.open(request, timeout=10) as response:
            data = response.read(MAX_ARTWORK_BYTES + 1)
        if len(data) > MAX_ARTWORK_BYTES:
            raise RuntimeError("Artwork image exceeds the 20 MB processing limit.")
        return data

    sized_url = sized_artwork_url(source_url)
    try:
        image_data = download(sized_url)
    except (urllib.error.URLError, TimeoutError):
        if sized_url == source_url:
            raise
        image_data = download(source_url)

    try:
        with Image.open(io.BytesIO(image_data)) as source_image:
            if source_image.width * source_image.height > 40000000:
                raise RuntimeError("Artwork image dimensions are too large to process.")
            image = source_image.convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise RuntimeError("The artwork image could not be decoded.") from exc
    accent = pick_accent_color(image)
    cover = image.convert("RGBA")
    cover.thumbnail(
        (COVER_MAX_SIZE, COVER_MAX_SIZE),
        getattr(Image, "Resampling", Image).LANCZOS,
    )
    cover.putalpha(
        rounded_corner_mask(
            Image, ImageDraw, cover.size,
            round(min(cover.size) * COVER_CORNER_RADIUS_RATIO),
        )
    )
    cover_temporary_path = cover_path + ".tmp"
    cover.save(cover_temporary_path, format="PNG", compress_level=3)
    os.replace(cover_temporary_path, cover_path)
    image.thumbnail(
        BLUR_SOURCE_SIZE,
        getattr(Image, "Resampling", Image).LANCZOS,
    )
    image = image.filter(ImageFilter.GaussianBlur(BLUR_RADIUS))
    image = image.resize(
        BACKDROP_SIZE,
        getattr(Image, "Resampling", Image).BILINEAR,
    )
    temporary_path = target_path + ".tmp"
    image.save(temporary_path, format="JPEG", quality=85)
    os.replace(temporary_path, target_path)
    with open(accent_path + ".tmp", "w") as handle:
        handle.write(accent)
    os.replace(accent_path + ".tmp", accent_path)
    return accent


class RoundedBar:
    def __init__(self, window, left, top, height, skin_path):
        self.left = left
        self.top = top
        self.radius = height // 2
        self.left_cap = xbmcgui.ControlImage(
            left, top, self.radius, height, skin_path + "/bar-cap-left.png"
        )
        self.middle = xbmcgui.ControlImage(
            left + self.radius - 1, top, 1, height, skin_path + "/bar.png"
        )
        self.right_cap = xbmcgui.ControlImage(
            left, top, self.radius, height, skin_path + "/bar-cap-right.png"
        )
        self.parts = (self.left_cap, self.middle, self.right_cap)
        self.width = 0
        for part in self.parts:
            window.addControl(part)
        self.set_width(0)

    def set_color(self, color):
        for part in self.parts:
            part.setColorDiffuse(color)

    def set_width(self, width):
        self.set_span(self.left, width)

    def set_span(self, left, width):
        previous_left, previous_right = self.left, self.left + self.width
        self.left = left
        if width <= 0 or (left != previous_left and self.width > 0):
            for part in reversed(self.parts):
                part.setVisible(False)
            self.width = 0
            if width <= 0:
                return
            previous_right = left
        width = max(width, 2 * self.radius)
        self.left_cap.setPosition(left, self.top)
        self.left_cap.setVisible(True)
        # Kodi can draw a frame between control updates, so keep the middle
        # reaching at least as far as the right cap after every single step.
        if left + width >= previous_right:
            self.update_middle(left, width)
            self.update_right_cap(left, width)
        else:
            self.update_right_cap(left, width)
            self.update_middle(left, width)
        self.width = width

    def update_middle(self, left, width):
        inner_width = width - 2 * self.radius
        if inner_width > 0:
            self.middle.setPosition(left + self.radius - 1, self.top)
            self.middle.setWidth(inner_width + 2)
            self.middle.setVisible(True)
        else:
            self.middle.setVisible(False)

    def update_right_cap(self, left, width):
        self.right_cap.setPosition(left + width - self.radius, self.top)
        self.right_cap.setVisible(True)


def estimate_time_width(text):
    advance = 0.0
    for char in text:
        if char.isdigit():
            advance += TIME_DIGIT_ADVANCE
        elif char == ":":
            advance += TIME_COLON_ADVANCE
        elif char == "-":
            advance += TIME_MINUS_ADVANCE
    return advance + TIME_TEXT_MARGIN


def kodi_jsonrpc(method, params):
    request = {
        "jsonrpc": "2.0",
        "method": method,
        "params": params,
        "id": 1,
    }
    try:
        response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    except (TypeError, ValueError, RuntimeError) as exc:
        raise RuntimeError("Kodi JSON-RPC {} request failed: {}.".format(method, exc)) from exc
    if not isinstance(response, dict):
        raise RuntimeError("Kodi returned an invalid JSON-RPC response for {}.".format(method))
    if "error" in response:
        raise RuntimeError(
            "Kodi JSON-RPC {} failed: {}.".format(method, response["error"])
        )
    return response.get("result")


class NowPlayingWindow(xbmcgui.WindowXML):
    def onInit(self):
        self.client = None
        self.original_gui_sound_mode = None
        self.player_window_id = None
        self.refresh_stop = threading.Event()
        self.refresh_thread = None
        self.refresh_owner_token = uuid.uuid4().hex
        self.kodi_window = xbmcgui.Window(10000)
        self.refresh_dispatch_count = 0
        self.refresh_click_count = 0
        self.playlist_items = []
        self.current_playlist_index = None
        self.playlist_tracks = {}
        self.playlist_content_timestamp = None
        self.playlist_start = 0
        self.playlist_total = 0
        self.playlist_summary_timestamp = None
        self.playlist_summary_loaded = False
        self.last_volume_warning_at = 0.0
        self.blur_artwork_url = None
        self.blur_completed_url = None
        self.blur_lock = threading.Lock()
        self.blur_queue = []
        self.blur_active_url = None
        self.blur_worker_running = False
        self.blur_failed = {}
        self.blur_known = set()
        self.setProperty("PlaylistVisible", "false")
        self.setProperty("RepeatMode", "0")
        self.setProperty("ShuffleMode", "0")
        self.setProperty("Logo", LOGO_PATH)
        skin_path = "{}/resources/skins/Default/1080i".format(
            COMMON_PATH
        )
        self.progress_track = RoundedBar(
            self, PROGRESS_LEFT, PROGRESS_TOP, PROGRESS_HEIGHT, skin_path
        )
        self.progress_track.set_span(PROGRESS_LEFT, PROGRESS_WIDTH)
        self.progress_track.set_color(PROGRESS_TRACK_ALPHA + ACCENT_DEFAULT[2:])
        self.progress_fill = RoundedBar(
            self, PROGRESS_LEFT, PROGRESS_TOP, PROGRESS_HEIGHT, skin_path
        )
        self.progress_fill.set_color(ACCENT_DEFAULT)
        self.progress_span = (PROGRESS_LEFT, PROGRESS_WIDTH)
        self.volume_track = xbmcgui.ControlImage(
            VOLUME_LEFT,
            VOLUME_TRACK_TOP,
            VOLUME_WIDTH,
            VOLUME_TRACK_HEIGHT,
            skin_path + "/bar.png",
        )
        self.volume_fill = xbmcgui.ControlImage(
            VOLUME_LEFT,
            VOLUME_TRACK_TOP,
            1,
            VOLUME_TRACK_HEIGHT,
            skin_path + "/bar.png",
        )
        self.volume_dot = xbmcgui.ControlImage(
            VOLUME_LEFT,
            VOLUME_DOT_TOP,
            VOLUME_DOT_SIZE,
            VOLUME_DOT_SIZE,
            skin_path + "/volume-dot.png",
        )
        self.addControl(self.volume_track)
        self.addControl(self.volume_fill)
        self.addControl(self.volume_dot)
        self.volume_track.setColorDiffuse(PROGRESS_TRACK_ALPHA + ACCENT_DEFAULT[2:])
        self.volume_fill.setColorDiffuse(ACCENT_DEFAULT)
        self.volume_dot.setColorDiffuse(ACCENT_DEFAULT)
        self.volume_fill_width = 0
        self.set_volume_display(None)
        previous_owner = self.kodi_window.getProperty(REFRESH_OWNER_PROPERTY)
        self.kodi_window.setProperty(
            REFRESH_OWNER_PROPERTY, self.refresh_owner_token
        )
        if previous_owner:
            xbmc.log(
                LOG_PREFIX + ": replacing refresh owner {}.".format(previous_owner[:8]),
                xbmc.LOGWARNING,
            )
        xbmc.log(
            LOG_PREFIX + ": claimed refresh ownership {}.".format(
                self.refresh_owner_token[:8]
            ),
            xbmc.LOGINFO,
        )
        try:
            self.player_window_id = self.get_active_window_id()
        except RuntimeError as exc:
            self.player_window_id = None
            xbmc.log(
                LOG_PREFIX + ": could not identify the player window during initialization: "
                "{}.".format(exc),
                xbmc.LOGWARNING,
            )
        if self.player_window_id is None:
            xbmc.log(
                LOG_PREFIX + ": could not identify the player window during initialization; "
                "GUI sounds will remain muted until the window closes.",
                xbmc.LOGWARNING,
            )
        else:
            xbmc.log(
                LOG_PREFIX + ": identified active player window ID {}.".format(
                    self.player_window_id
                ),
                xbmc.LOGINFO,
            )
        self.mute_gui_sounds()
        try:
            self.client = self.make_client()
            self.refresh_status()
            self.start_refresh_loop()
        except (RuntimeError, ValueError) as exc:
            self.setProperty("Error", str(exc))

    def onClick(self, control_id):
        if control_id != 105 and not self.is_refresh_owner():
            return
        if control_id == 105:
            self.exit_addon()
            return
        if control_id == 106:
            self.toggle_playlist()
            return
        if control_id == 108:
            self.set_playlist_visible(False)
            return
        if self.client is None:
            xbmc.log(
                LOG_PREFIX + ": ignored control {} because no server connection is available.".format(
                    control_id
                ),
                xbmc.LOGWARNING,
            )
            return
        if control_id == 100:
            self.send_command("playlist", "index", "-1")
        elif control_id == 101:
            if self.getProperty("Mode").lower() == "play":
                self.send_command("pause", "1")
            else:
                self.send_command("play")
        elif control_id == 103:
            self.send_command("playlist", "index", "+1")
        elif control_id == REPEAT_CONTROL_ID:
            self.cycle_playlist_mode("repeat")
        elif control_id == SHUFFLE_CONTROL_ID:
            self.cycle_playlist_mode("shuffle")
        elif control_id == REFRESH_CONTROL_ID:
            self.refresh_click_count += 1
            if self.refresh_click_count == 1 or self.refresh_click_count % 10 == 0:
                xbmc.log(
                    LOG_PREFIX + ": refresh control received click #{}.".format(
                        self.refresh_click_count
                    ),
                    xbmc.LOGINFO,
                )
            self.refresh_status()
        elif control_id == PLAYLIST_CONTROL_ID:
            list_control = self.getControl(PLAYLIST_CONTROL_ID)
            item = list_control.getSelectedItem()
            if item is not None:
                try:
                    index = int(item.getProperty("playlist_index"))
                    self.send_command("playlist", "index", str(index))
                except ValueError:
                    self.setProperty("Error", "Could not select that playlist track.")

    def get_playlist_mode(self, data, mode, state_property):
        state = self.getProperty(state_property) or "0"
        keys = (
            "playlist {}".format(mode),
            "playlist_{}".format(mode),
            "_playlist_{}".format(mode),
        )
        value = next((data[key] for key in keys if key in data), state)
        try:
            mode_value = int(value)
        except (TypeError, ValueError, OverflowError):
            mode_value = -1
        if mode_value not in (0, 1, 2):
            xbmc.log(
                LOG_PREFIX + ": ignoring invalid playlist {} mode {!r}.".format(
                    mode, value
                ),
                xbmc.LOGWARNING,
            )
            return int(state)
        return mode_value

    def set_playlist_mode_icon(self, mode, state):
        state_property = "RepeatMode" if mode == "repeat" else "ShuffleMode"
        self.setProperty(state_property, str(state))
        icon_directory = "{}/resources/skins/Default/1080i".format(
            COMMON_PATH
        )
        icons = (
            ("repeat-off.png", "repeat-one.png", "repeat-all.png")
            if mode == "repeat"
            else ("shuffle-off.png", "shuffle-tracks.png", "shuffle-releases.png")
        )
        icon_property = "RepeatIcon" if mode == "repeat" else "ShuffleIcon"
        self.setProperty(
            icon_property,
            "{}/{}".format(icon_directory, icons[state]),
        )

    def cycle_playlist_mode(self, mode):
        state_property = "RepeatMode" if mode == "repeat" else "ShuffleMode"
        current_state = int(self.getProperty(state_property) or "0")
        next_state = (
            (current_state + 1) % 3
            if mode == "repeat"
            else (0 if current_state else 1)
        )
        if self.send_command("playlist", mode, str(next_state)):
            self.set_playlist_mode_icon(mode, next_state)

    def onAction(self, action):
        action_id = action.getId()
        if action_id not in (9, 10, ACTION_NAV_BACK) and not self.is_refresh_owner():
            return
        if action_id in (1, 2) and self.getFocusId() == PLAYLIST_CONTROL_ID:
            self.setFocusId(106)
        elif action_id in (3, 4) and self.getFocusId() == PLAYLIST_CONTROL_ID:
            control = self.getControl(PLAYLIST_CONTROL_ID)
            selected_position = control.getSelectedPosition()
            if action_id == 3 and selected_position == 0:
                if self.playlist_tracks and min(self.playlist_tracks) > 0:
                    self.load_playlist_page("previous")
            elif action_id == 4 and selected_position == len(self.playlist_items) - 1:
                if (
                    self.playlist_tracks
                    and max(self.playlist_tracks) + 1 < self.playlist_total
                ):
                    self.load_playlist_page("next")
        elif action_id == 14:
            self.onClick(103)
        elif action_id == 15:
            self.onClick(100)
        elif action_id == 12:
            self.send_command("pause", "1")
        elif action_id == 79:
            self.send_command("play")
        elif action_id == ACTION_PLAYER_PLAYPAUSE:
            self.onClick(101)
        elif action_id == 88:
            self.change_lyrion_volume("+5")
        elif action_id == 89:
            self.change_lyrion_volume("-5")
        elif action_id in (9, 10, ACTION_NAV_BACK):
            if self.getProperty("PlaylistVisible").lower() == "true":
                self.set_playlist_visible(False)
            else:
                self.exit_addon()

    def toggle_playlist(self):
        visible = self.getProperty("PlaylistVisible").lower() == "true"
        self.set_playlist_visible(not visible)

    def set_playlist_visible(self, visible):
        self.setProperty("PlaylistVisible", "true" if visible else "false")
        if not visible:
            self.playlist_summary_loaded = False
        self.setFocusId(PLAYLIST_CONTROL_ID if visible else 106)

    def artwork_cache_dir(self):
        cache_dir = xbmcvfs.translatePath(
            "special://profile/addon_data/script.lyrion.common/blurred-artwork"
        )
        if not xbmcvfs.exists(cache_dir) and not xbmcvfs.mkdirs(cache_dir):
            raise RuntimeError("Could not create the blurred artwork cache.")
        return cache_dir

    def artwork_cache_paths(self, artwork_url):
        cache_dir = self.artwork_cache_dir()
        image_key = hashlib.sha256(artwork_url.encode("utf-8")).hexdigest()
        return (
            os.path.join(cache_dir, image_key + ".jpg"),
            os.path.join(cache_dir, image_key + "-cover.png"),
            os.path.join(cache_dir, image_key + "-accent-v3.txt"),
        )

    def artwork_is_cached(self, paths):
        return all(xbmcvfs.exists(path) for path in paths)

    def update_blurred_artwork(self, artwork_url):
        if artwork_url != self.blur_artwork_url:
            self.blur_artwork_url = artwork_url
            self.blur_completed_url = None

        if not artwork_url:
            self.set_artwork("", "", ACCENT_DEFAULT)
            return
        if artwork_url == self.blur_completed_url:
            return

        image_path, cover_path, accent_path = paths = self.artwork_cache_paths(
            artwork_url
        )
        if self.artwork_is_cached(paths):
            self.blur_completed_url = artwork_url
            self.set_artwork(cover_path, image_path, read_accent_color(accent_path))
            try:
                os.utime(accent_path, None)
            except OSError:
                pass
            return

        with self.blur_lock:
            failed = artwork_url in self.blur_failed
        if failed:
            self.blur_completed_url = artwork_url
            self.set_artwork(artwork_url, "", ACCENT_DEFAULT)
            return
        self.queue_artwork(artwork_url, first=True)

    def prefetch_artwork(self, artwork_urls):
        for artwork_url in artwork_urls:
            if not artwork_url or artwork_url in self.blur_known:
                continue
            self.blur_known.add(artwork_url)
            if not self.artwork_is_cached(self.artwork_cache_paths(artwork_url)):
                self.queue_artwork(artwork_url, first=False)

    def queue_artwork(self, artwork_url, first):
        with self.blur_lock:
            if artwork_url in self.blur_failed or artwork_url == self.blur_active_url:
                return
            if artwork_url in self.blur_queue:
                if not first:
                    return
                self.blur_queue.remove(artwork_url)
            if first:
                self.blur_queue.insert(0, artwork_url)
            else:
                self.blur_queue.append(artwork_url)
            if self.blur_worker_running:
                return
            self.blur_worker_running = True
        threading.Thread(
            target=self.artwork_worker, name="NowPlayingArtworkBlur", daemon=True
        ).start()

    def set_artwork(self, artwork, backdrop_path, accent):
        self.setProperty("Artwork", artwork)
        self.setProperty("BlurredArtwork", backdrop_path)
        rgb = accent[2:]
        self.progress_track.set_color(PROGRESS_TRACK_ALPHA + rgb)
        self.progress_fill.set_color("FF" + rgb)
        self.volume_track.setColorDiffuse(PROGRESS_TRACK_ALPHA + rgb)
        self.volume_fill.setColorDiffuse("FF" + rgb)
        self.volume_dot.setColorDiffuse("FF" + rgb)

    def artwork_worker(self):
        try:
            prune_artwork_cache(self.artwork_cache_dir())
        except (OSError, RuntimeError):
            pass
        while True:
            with self.blur_lock:
                if not self.blur_queue:
                    self.blur_active_url = None
                    self.blur_worker_running = False
                    return
                artwork_url = self.blur_queue.pop(0)
                self.blur_active_url = artwork_url
            try:
                image_path, cover_path, accent_path = self.artwork_cache_paths(
                    artwork_url
                )
                create_blurred_artwork(
                    artwork_url,
                    image_path,
                    cover_path,
                    accent_path,
                    self.client.base_url,
                    self.client.auth_header,
                )
            except Exception as exc:
                with self.blur_lock:
                    self.blur_failed[artwork_url] = exc
                xbmc.log(
                    LOG_PREFIX + ": could not create blurred artwork: {}".format(exc),
                    xbmc.LOGWARNING,
                )
            if artwork_url == self.blur_artwork_url:
                xbmc.executebuiltin(
                    "SendClick({},{})".format(WINDOW_ID, REFRESH_CONTROL_ID)
                )

    def change_lyrion_volume(self, change):
        if self.client is None:
            message = "Cannot change volume because no server connection is available."
            self.setProperty("Error", message)
            xbmc.log(LOG_PREFIX + ": " + message, xbmc.LOGWARNING)
            return
        try:
            self.client.command("mixer", "volume", change)
            xbmc.log(
                LOG_PREFIX + ": sent volume change {}.".format(change),
                xbmc.LOGINFO,
            )
            self.setProperty("Error", "")
        except (RuntimeError, ValueError) as exc:
            self.setProperty("Error", str(exc))
            xbmc.log(
                LOG_PREFIX + ": volume change {} failed: {}".format(change, exc),
                xbmc.LOGERROR,
            )

    def exit_addon(self):
        xbmc.log(LOG_PREFIX + ": Exit control activated.", xbmc.LOGINFO)
        self.restore_gui_sounds()
        self.release_refresh_ownership()
        xbmc.executebuiltin("ReplaceWindow(Home)")

    def mute_gui_sounds(self):
        try:
            response = kodi_jsonrpc(
                "Settings.GetSettingValue",
                {"setting": GUI_SOUND_MODE_SETTING},
            )
            original_mode = response.get("value") if isinstance(response, dict) else None
            if not isinstance(original_mode, int) or original_mode not in (0, 1, 2):
                raise RuntimeError("Kodi returned an invalid GUI sound mode.")
            if original_mode != 0:
                result = kodi_jsonrpc(
                    "Settings.SetSettingValue",
                    {"setting": GUI_SOUND_MODE_SETTING, "value": 0},
                )
                if result is not True:
                    raise RuntimeError("Kodi did not accept the GUI sound setting change.")
                self.original_gui_sound_mode = original_mode
        except RuntimeError as exc:
            xbmc.log(
                LOG_PREFIX + ": could not mute Kodi GUI sounds: {}".format(exc),
                xbmc.LOGWARNING,
            )

    def restore_gui_sounds(self):
        if self.original_gui_sound_mode is None:
            return
        original_mode = self.original_gui_sound_mode
        try:
            result = kodi_jsonrpc(
                "Settings.SetSettingValue",
                {
                    "setting": GUI_SOUND_MODE_SETTING,
                    "value": original_mode,
                },
            )
            if result is not True:
                raise RuntimeError("Kodi did not accept the GUI sound setting restore.")
            self.original_gui_sound_mode = None
            xbmc.log(LOG_PREFIX + ": restored Kodi GUI sound mode {}.".format(original_mode), xbmc.LOGINFO)
        except RuntimeError as exc:
            xbmc.log(
                LOG_PREFIX + ": could not restore Kodi GUI sounds: {}".format(exc),
                xbmc.LOGERROR,
            )

    def get_active_window_id(self):
        response = kodi_jsonrpc(
            "GUI.GetProperties",
            {"properties": ["currentwindow"]},
        )
        active_window = (
            response.get("currentwindow") if isinstance(response, dict) else None
        )
        if not isinstance(active_window, dict):
            raise RuntimeError("Kodi did not return the active window.")
        try:
            return int(active_window["id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("Kodi returned an invalid active window ID.") from exc

    def onClose(self):
        self.stop_refresh_loop()
        self.release_refresh_ownership()
        self.restore_gui_sounds()

    def is_refresh_owner(self):
        return (
            self.kodi_window.getProperty(REFRESH_OWNER_PROPERTY)
            == self.refresh_owner_token
        )

    def release_refresh_ownership(self):
        if self.is_refresh_owner():
            self.kodi_window.clearProperty(REFRESH_OWNER_PROPERTY)

    def start_refresh_loop(self):
        if self.refresh_thread is not None and self.refresh_thread.is_alive():
            return
        self.refresh_stop.clear()
        self.refresh_thread = threading.Thread(
            target=self.refresh_loop,
            name="NowPlayingRefresh",
            daemon=True,
        )
        self.refresh_thread.start()
        xbmc.log(LOG_PREFIX + ": automatic refresh loop started.", xbmc.LOGINFO)

    def refresh_loop(self):
        next_refresh = time.monotonic() + 1.0
        while not self.refresh_stop.is_set():
            xbmc.sleep(50)
            if self.refresh_stop.is_set():
                break
            if not self.is_refresh_owner():
                xbmc.log(
                    LOG_PREFIX + ": stopping refresh loop after ownership was transferred.",
                    xbmc.LOGINFO,
                )
                self.refresh_stop.set()
                break
            if time.monotonic() < next_refresh:
                continue
            window_is_active = self.player_window_id is None
            if self.player_window_id is not None:
                try:
                    window_is_active = (
                        self.get_active_window_id() == self.player_window_id
                    )
                except RuntimeError as exc:
                    xbmc.log(
                        LOG_PREFIX + ": could not identify the active Kodi window: {}".format(
                            exc
                        ),
                        xbmc.LOGWARNING,
                    )
            if not window_is_active:
                self.restore_gui_sounds()
            elif self.original_gui_sound_mode is None:
                self.mute_gui_sounds()
            try:
                xbmc.executebuiltin(
                    "SendClick({},{})".format(WINDOW_ID, REFRESH_CONTROL_ID),
                    True,
                )
                self.refresh_dispatch_count += 1
                if (
                    self.refresh_dispatch_count == 1
                    or self.refresh_dispatch_count % 10 == 0
                ):
                    xbmc.log(
                        LOG_PREFIX + ": dispatched refresh click #{}.".format(
                            self.refresh_dispatch_count
                        ),
                        xbmc.LOGINFO,
                    )
            except RuntimeError as exc:
                xbmc.log(
                    LOG_PREFIX + ": automatic refresh click failed: {}".format(exc),
                    xbmc.LOGERROR,
                )
            next_refresh = time.monotonic() + 1.0

    def stop_refresh_loop(self):
        self.refresh_stop.set()

    def send_command(self, *command):
        if self.client is None:
            message = "Cannot send a command because no server connection is available."
            self.setProperty("Error", message)
            xbmc.log(LOG_PREFIX + ": " + message, xbmc.LOGWARNING)
            return False
        try:
            self.client.command(*command)
            self.setProperty("Error", "")
            return True
        except (RuntimeError, ValueError) as exc:
            self.setProperty("Error", str(exc))
            xbmc.log(LOG_PREFIX + ": command failed: {}".format(exc), xbmc.LOGWARNING)
            return False

    def refresh_status(self):
        if self.client is None:
            return
        try:
            data = self.client.status(self.playlist_start)
            if not isinstance(data, dict):
                raise RuntimeError(
                    "The server returned an unexpected status response."
                )
            try:
                current_index = int(data.get("playlist_cur_index", -1))
            except (TypeError, ValueError):
                current_index = -1
            if (
                current_index >= 0
                and current_index not in self.playlist_tracks
                and (
                    current_index < self.playlist_start
                    or current_index >= self.playlist_start + len(get_playlist(data))
                )
            ):
                try:
                    total = max(
                        0, int(data.get("playlist_tracks", current_index + 1))
                    )
                except (TypeError, ValueError):
                    total = current_index + 1
                start = max(
                    0,
                    min(
                        current_index - PLAYLIST_PAGE_SIZE // 2,
                        max(0, total - PLAYLIST_PAGE_SIZE),
                    ),
                )
                data = self.client.status(start)
                if not isinstance(data, dict):
                    raise RuntimeError(
                        "The server returned an unexpected status response."
                    )
                self.playlist_tracks.clear()
                self.playlist_start = start
            self.update_ui(data)
            try:
                volume = self.client.volume()
            except RuntimeError as exc:
                self.set_volume_display(None)
                now = time.monotonic()
                if now - self.last_volume_warning_at >= 60:
                    xbmc.log(
                        LOG_PREFIX + ": could not read current volume: {}".format(exc),
                        xbmc.LOGWARNING,
                    )
                    self.last_volume_warning_at = now
            else:
                self.set_volume_display(volume)
            self.setProperty("Error", "")
        except (RuntimeError, ValueError) as exc:
            self.setProperty("Error", str(exc))
            xbmc.log(
                LOG_PREFIX + ": playback refresh failed: {}".format(exc),
                xbmc.LOGWARNING,
            )

    def set_progress_span(self):
        left = (
            TIME_LABEL_LEFT
            + estimate_time_width(self.getProperty("Position"))
            + TIME_BAR_GAP
        )
        right = (
            TIME_LABEL_RIGHT
            - estimate_time_width(self.getProperty("Duration"))
            - TIME_BAR_GAP
        )
        span = (round(left), round(right - left))
        if span == self.progress_span:
            return
        self.progress_span = span
        self.progress_track.set_span(*span)
        self.progress_fill.set_span(span[0], self.progress_fill.width)

    def set_volume_display(self, volume):
        if volume is None:
            self.setProperty("Volume", "")
            self.volume_dot.setVisible(False)
            self.volume_fill.setVisible(False)
            self.volume_fill_width = 0
            return
        self.setProperty("Volume", "{}%".format(volume))
        fill_width = round(VOLUME_WIDTH * volume / 100.0)
        dot_left = VOLUME_LEFT + fill_width - VOLUME_DOT_SIZE // 2
        # Kodi can draw between control updates: keep the fill and dot touching.
        if fill_width >= self.volume_fill_width:
            self.update_volume_fill(fill_width)
            self.volume_dot.setPosition(dot_left, VOLUME_DOT_TOP)
        else:
            self.volume_dot.setPosition(dot_left, VOLUME_DOT_TOP)
            self.update_volume_fill(fill_width)
        self.volume_dot.setVisible(True)
        self.volume_fill_width = fill_width

    def update_volume_fill(self, fill_width):
        if fill_width > 0:
            self.volume_fill.setWidth(fill_width)
            self.volume_fill.setVisible(True)
        else:
            self.volume_fill.setVisible(False)

    def load_playlist_page(self, direction):
        if self.client is None or not self.playlist_tracks or self.playlist_total <= 0:
            return
        if direction == "previous":
            first_index = min(self.playlist_tracks)
            if first_index <= 0:
                return
            start = max(0, first_index - PLAYLIST_PAGE_SIZE)
            count = first_index - start
        else:
            last_index = max(self.playlist_tracks)
            start = last_index + 1
            if start >= self.playlist_total:
                return
            count = min(PLAYLIST_PAGE_SIZE, self.playlist_total - start)

        try:
            data = self.client.status(start, count)
            page_tracks = get_playlist(data)
            if direction == "previous":
                target_index = start + len(page_tracks) - 1
            else:
                target_index = start
            self.update_ui(data, selection_index=target_index)
            self.playlist_start = min(self.playlist_tracks)
        except (RuntimeError, ValueError) as exc:
            self.setProperty("Error", str(exc))
            xbmc.log(
                LOG_PREFIX + ": could not load the {} playlist page: {}".format(
                    direction, exc
                ),
                xbmc.LOGWARNING,
            )

    def update_ui(self, data, selection_index=None):
        if not isinstance(data, dict):
            raise RuntimeError("The server returned an unexpected status response.")
        playlist = get_playlist(data)
        try:
            page_start = max(0, int(data.get("_playlist_start", self.playlist_start)))
        except (TypeError, ValueError):
            page_start = self.playlist_start
        content_timestamp = data.get("playlist_timestamp")
        if content_timestamp != self.playlist_content_timestamp:
            self.playlist_tracks.clear()
            self.playlist_content_timestamp = content_timestamp
        for offset, track in enumerate(playlist):
            self.playlist_tracks[page_start + offset] = track
        try:
            current_index = int(data.get("playlist_cur_index", -1))
        except (TypeError, ValueError):
            current_index = -1
        current = self.playlist_tracks.get(current_index, {})
        title = current.get("title") or "Nothing playing"
        artist = current.get("artist") or ""
        album = current.get("album") or ""
        mode = data.get("mode", "stop")
        try:
            position = max(0.0, float(data.get("time", 0)))
        except (TypeError, ValueError, OverflowError):
            position = 0.0
        try:
            duration = max(0.0, float(current.get("duration", data.get("duration", 0))))
        except (TypeError, ValueError, OverflowError):
            duration = 0.0
        progress = min(100.0, position * 100.0 / duration) if duration else 0.0

        self.setProperty("Title", str(title))
        self.setProperty("Artist", str(artist))
        self.setProperty("Album", str(album))
        library_name = str(self.client.library_name or "").strip()
        player_name = str(self.client.player_name or "").strip()
        if library_name and player_name:
            header = "{} playing on {}".format(library_name, player_name)
        else:
            header = library_name or player_name
        self.setProperty("Header", header)
        try:
            self.playlist_total = max(
                0, int(data.get("playlist_tracks", len(self.playlist_tracks)))
            )
        except (TypeError, ValueError):
            self.playlist_total = len(self.playlist_tracks)
        for index in [index for index in self.playlist_tracks if index >= self.playlist_total]:
            del self.playlist_tracks[index]
        if self.playlist_start >= self.playlist_total:
            self.playlist_start = 0
        if self.playlist_total == 0:
            self.setProperty("PlaylistSummary", "0 tracks · 0:00")
            self.playlist_summary_timestamp = content_timestamp
            self.playlist_summary_loaded = True
        elif (
            self.getProperty("PlaylistVisible").lower() == "true"
            and (
                not self.playlist_summary_loaded
                or content_timestamp != self.playlist_summary_timestamp
            )
        ):
            try:
                total_duration = self.client.playlist_duration(self.playlist_total)
            except RuntimeError as exc:
                self.setProperty(
                    "PlaylistSummary",
                    "{} {} · time unavailable".format(
                        self.playlist_total,
                        "track" if self.playlist_total == 1 else "tracks",
                    ),
                )
                xbmc.log(
                    LOG_PREFIX + ": could not calculate playlist total time: {}".format(exc),
                    xbmc.LOGWARNING,
                )
            else:
                self.setProperty(
                    "PlaylistSummary",
                    "{} {} · {}".format(
                        self.playlist_total,
                        "track" if self.playlist_total == 1 else "tracks",
                        format_playlist_time(total_duration),
                    ),
                )
            self.playlist_summary_timestamp = content_timestamp
            self.playlist_summary_loaded = True
        playlist_position = (
            "{} of {}".format(current_index + 1, self.playlist_total)
            if 0 <= current_index < self.playlist_total
            else ""
        )
        self.setProperty("PlaylistPosition", playlist_position)
        repeat_mode = self.get_playlist_mode(data, "repeat", "RepeatMode")
        shuffle_mode = self.get_playlist_mode(data, "shuffle", "ShuffleMode")
        self.set_playlist_mode_icon("repeat", repeat_mode)
        self.set_playlist_mode_icon("shuffle", shuffle_mode)
        self.setProperty("Mode", str(mode))
        mode = str(mode).lower()
        self.setProperty(
            "PlayPauseIcon",
            "{}/resources/skins/Default/1080i/{}".format(
                COMMON_PATH, play_pause_icon(mode)
            ),
        )
        self.setProperty("Position", format_time(position))
        self.setProperty("Duration", format_time(duration))
        self.set_progress_span()
        self.progress_fill.set_width(
            round(self.progress_span[1] * progress / 100.0) if duration > 0 else 0
        )
        artwork_url = self.client.artwork_url(current)
        self.update_blurred_artwork(artwork_url)
        self.prefetch_artwork(
            [
                self.client.artwork_url(self.playlist_tracks[index])
                for index in range(current_index + 1, current_index + 1 + PREFETCH_AHEAD)
                if index in self.playlist_tracks
            ]
        )
        visible_tracks = sorted(self.playlist_tracks.items())
        snapshot = [
            (index, str(track.get("title", "Unknown title")),
             str(track.get("artist", "")),
             str(track.get("album", "")))
            for index, track in visible_tracks
        ]
        playlist_changed = snapshot != self.playlist_items
        current_track_changed = current_index != self.current_playlist_index
        selected_index = None
        control = self.getControl(PLAYLIST_CONTROL_ID)
        try:
            selected_item = control.getSelectedItem()
            if selected_item is not None:
                selected_index = int(selected_item.getProperty("playlist_index"))
        except (RuntimeError, TypeError, ValueError):
            pass
        if playlist_changed:
            can_append = (
                current_index == self.current_playlist_index
                and len(snapshot) > len(self.playlist_items)
                and snapshot[:len(self.playlist_items)] == self.playlist_items
            )
            if not can_append:
                control.reset()
            tracks_to_add = (
                visible_tracks[len(self.playlist_items):]
                if can_append
                else visible_tracks
            )
            for index, track in tracks_to_add:
                item = xbmcgui.ListItem(
                    label=playlist_item_label(track, index == current_index)
                )
                item.setProperty("playlist_index", str(index))
                control.addItem(item)
            self.playlist_items = snapshot
        elif current_track_changed:
            positions = {
                index: position for position, (index, _) in enumerate(visible_tracks)
            }
            for index in {self.current_playlist_index, current_index}:
                if index in positions:
                    control.getListItem(positions[index]).setLabel(
                        playlist_item_label(
                            self.playlist_tracks[index], index == current_index
                        )
                    )
        if selection_index is not None:
            target_index = selection_index
        elif current_track_changed:
            target_index = current_index
        else:
            target_index = selected_index
        if target_index not in self.playlist_tracks:
            target_index = current_index
        if (
            playlist_changed
            or current_track_changed
            or selection_index is not None
        ) and (
            target_index in self.playlist_tracks
        ):
            control.selectItem(
                next(
                    position for position, (index, _) in enumerate(visible_tracks)
                    if index == target_index
                )
            )
        self.current_playlist_index = current_index


def run_player(make_client, logo_path, log_prefix):
    global LOG_PREFIX, LOGO_PATH
    LOG_PREFIX = log_prefix
    LOGO_PATH = logo_path
    window = NowPlayingWindow(
        "NowPlaying.xml",
        COMMON_PATH,
        "Default",
        "1080i",
    )
    window.make_client = make_client
    window.doModal()
    del window
