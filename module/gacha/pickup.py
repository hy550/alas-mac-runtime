"""
Read ship names for the Event Gacha task.

Two places are read with the general Chinese OCR model:
- the event pool page, where every rate-up ship has a blue name label on the
  banner and an orange line below the banner names some of them;
- the ship obtained screen, where the name is on a fixed line of a dark panel.

Names from both places come from the same OCR model, so they are compared
with a small tolerance for misread characters instead of exact equality.
The functions in this file only take images and strings, they do not touch
the device.
"""
import re

import cv2
import numpy as np

# Banner of the event pool, with some margin. Top bars, the cost panel on the
# right and the pool tabs at the bottom are outside.
BANNER_AREA = (130, 150, 975, 598)
# Row band of the ship name on the ship obtained screen, and the widest
# horizontal range the name panel can take.
SHIP_NAME_BAND = (120, 548, 1075, 592)

NAME_SEPARATOR = re.compile(r'[,，、;；/\n]+')


def normalize_name(name):
    """
    Keep letters, digits and CJK characters only, in upper case.
    `阿蒂利奥·雷戈洛` -> `阿蒂利奥雷戈洛`
    """
    return re.sub(r'[\W_]+', '', str(name)).upper()


def parse_names(text):
    """
    Args:
        text (str): Names joined with `,` `，` `、` `;` or new lines.

    Returns:
        list[str]: Names without blanks or duplicates, order kept.
    """
    out = []
    for name in NAME_SEPARATOR.split(str(text or '')):
        name = name.strip()
        if normalize_name(name) and not any(same_name(name, other) for other in out):
            out.append(name)
    return out


def join_names(names):
    return ', '.join(names)


def allowed_errors(length):
    """
    How many misread characters are accepted for a name of `length` characters.
    Short names must match exactly, or `天城` would match `小天城`.
    """
    if length <= 3:
        return 0
    if length <= 6:
        return 1
    return 2


def substring_distance(pattern, text):
    """
    Smallest edit distance between `pattern` and any substring of `text`.

    Returns:
        tuple(int, int, int): distance, start and end of the best substring.
    """
    m = len(pattern)
    # Each cell is (distance, start index in text)
    prev = [(i, 0) for i in range(m + 1)]
    best = (m, 0, 0)
    for j, char in enumerate(text, start=1):
        curr = [(0, j)]
        for i in range(1, m + 1):
            cost = 0 if pattern[i - 1] == char else 1
            curr.append(min(
                (prev[i - 1][0] + cost, prev[i - 1][1]),
                (prev[i][0] + 1, prev[i][1]),
                (curr[i - 1][0] + 1, curr[i - 1][1]),
            ))
        if curr[m][0] < best[0]:
            best = (curr[m][0], curr[m][1], j)
        prev = curr
    return best


def name_in_text(name, text):
    """
    Whether ship `name` is written somewhere in OCR result `text`,
    allowing a few misread characters in long names.
    """
    name = normalize_name(name)
    text = normalize_name(text)
    if not name or not text:
        return False
    distance, _, _ = substring_distance(name, text)
    return distance <= allowed_errors(len(name))


def same_name(a, b):
    """
    Whether two readings are the same ship name.
    """
    a = normalize_name(a)
    b = normalize_name(b)
    if not a or not b:
        return False
    if abs(len(a) - len(b)) > allowed_errors(max(len(a), len(b))):
        return False
    short, long = sorted([a, b], key=len)
    distance, _, _ = substring_distance(long, short)
    return distance <= allowed_errors(len(long))


def _runs(flags, min_length, max_gap=0):
    """
    Args:
        flags (np.ndarray): 1D bool array.

    Returns:
        list[tuple(int, int)]: (start, end) of runs of True, end excluded.
    """
    runs = []
    start = None
    gap = 0
    for index, flag in enumerate(list(flags) + [False] * (max_gap + 1)):
        if flag:
            if start is None:
                start = index
            gap = 0
        elif start is not None:
            gap += 1
            if gap > max_gap:
                end = index - gap + 1
                if end - start >= min_length:
                    runs.append((start, end))
                start = None
    return runs


def find_pickup_labels(image, area=BANNER_AREA):
    """
    Find the blue name labels of rate-up ships on the event pool banner.
    A label is a blue box about 23px high with white text. Their positions
    change with every event, so they are searched by color and shape.

    Args:
        image (np.ndarray): Screenshot, RGB, 1280x720.
        area (tuple): Area to search in.

    Returns:
        list[tuple]: Areas (x1, y1, x2, y2) of the labels, from left to right.
    """
    x0, y0, x1, y1 = area
    hsv = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_RGB2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    blue = (h >= 92) & (h <= 112) & (s >= 45) & (v >= 140)
    white = (s < 70) & (v >= 190)
    # Text is white on blue, fill it so that a label is one solid box
    solid = cv2.morphologyEx(blue.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 9), np.uint8))
    # Keep solid boxes only. Other blue things on the banner, like the big
    # `UP!` letters right below a label, would join with the label otherwise.
    solid = cv2.morphologyEx(solid, cv2.MORPH_OPEN, np.ones((13, 36), np.uint8))
    count, _, stats, _ = cv2.connectedComponentsWithStats(solid, connectivity=8)
    labels = []
    for index in range(1, count):
        x, y, width, height, _ = stats[index]
        if not (15 <= height <= 34 and 45 <= width <= 340 and width >= height * 2.2):
            continue
        box_blue = blue[y:y + height, x:x + width]
        box_white = white[y:y + height, x:x + width]
        # A filled box of blue with white text on it
        if (box_blue | box_white).mean() < 0.85:
            continue
        if box_blue.mean() < 0.35 or not 0.04 <= box_white.mean() <= 0.6:
            continue
        # Text does not touch the upper and lower border of the box
        if box_blue[1:3].mean() < 0.8 or box_blue[-3:-1].mean() < 0.8:
            continue
        labels.append((x0 + x, y0 + y, x0 + x + width, y0 + y + height))
    return sorted(labels)


def find_pickup_stamps(image, area=BANNER_AREA):
    """
    Find the red round `PICKUP` stamps on the event pool banner.

    Returns:
        list[tuple]: Centers (x, y) of the stamps.
    """
    x0, y0, x1, y1 = area
    hsv = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_RGB2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    red = ((h <= 9) | (h >= 172)) & (s >= 150) & (v >= 190)
    mask = cv2.morphologyEx(red.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    stamps = []
    for index in range(1, count):
        x, y, width, height, pixels = stats[index]
        # The ring of a stamp is seen as thin arcs, the text across cuts it
        if not (15 <= width <= 50 and 15 <= height <= 50 and pixels <= width * height * 0.4):
            continue
        center = (x0 + x + width / 2, y0 + y + height / 2)
        for i, (other, n) in enumerate(stamps):
            if abs(other[0] - center[0]) <= 40 and abs(other[1] - center[1]) <= 40:
                stamps[i] = (((other[0] * n + center[0]) / (n + 1), (other[1] * n + center[1]) / (n + 1)), n + 1)
                break
        else:
            stamps.append((center, 1))
    return [(int(center[0]), int(center[1])) for center, _ in stamps]


def labels_with_stamp(labels, stamps, max_distance=140):
    """
    The banner may also show a ship that is not built, such as a META ship,
    whose label has no `PICKUP` stamp. Keep the labels that a stamp belongs to.

    Args:
        labels (list[tuple]): Result of find_pickup_labels()
        stamps (list[tuple]): Result of find_pickup_stamps()

    Returns:
        list[tuple]: All labels if no stamp was found.
    """
    if not stamps:
        return list(labels)
    keep = set()
    for stamp in stamps:
        def distance(label):
            return ((label[0] + label[2]) / 2 - stamp[0]) ** 2 + ((label[1] + label[3]) / 2 - stamp[1]) ** 2

        nearest = min(labels, key=distance, default=None)
        if nearest is not None and distance(nearest) <= max_distance ** 2:
            keep.add(nearest)
    return [label for label in labels if label in keep]


def find_pickup_strip(image, area=BANNER_AREA):
    """
    Find the text of the orange line below the banner, such as
    `阿蒂利奥·雷戈洛、戈里齐亚等角色 建造概率UP!`

    Returns:
        tuple: Area (x1, y1, x2, y2) of the text, or None if not found.
    """
    x0, y0, x1, y1 = area
    region = image[y0:y1, x0:x1]
    hsv = cv2.cvtColor(region, cv2.COLOR_RGB2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    orange = (h >= 8) & (h <= 24) & (s >= 100) & (v >= 150)
    rows = _runs(orange.mean(axis=1) > 0.4, min_length=20, max_gap=1)
    rows = [run for run in rows if run[1] - run[0] <= 60]
    if not rows:
        return None
    top, bottom = rows[-1]
    cols = _runs(orange[top:bottom].mean(axis=0) > 0.4, min_length=200, max_gap=40)
    if not cols:
        return None
    left, right = max(cols, key=lambda run: run[1] - run[0])
    # Text is white, so it has less color than the orange around it
    white = s[top:bottom, left:right] < np.median(s[top:bottom, left:right]) * 0.65
    text_rows = _runs(white.mean(axis=1) > 0.01, min_length=10, max_gap=1)
    text_cols = _runs(white.mean(axis=0) > 0.05, min_length=1, max_gap=10)
    # The line starts with a thin white bar, which is not text
    if text_cols and text_cols[0][1] - text_cols[0][0] <= 8:
        text_cols = text_cols[1:]
    if not text_rows or not text_cols:
        return None
    text_top, text_bottom = max(text_rows, key=lambda run: run[1] - run[0])
    text_left, text_right = text_cols[0]
    for run in text_cols[1:]:
        # Ends at the first wide gap, the info button is further right
        if run[0] - text_right > 45:
            break
        text_right = run[1]
    return (
        x0 + left + max(text_left - 4, 0), y0 + top + max(text_top - 3, 0),
        x0 + left + min(text_right + 4, right - left), y0 + top + min(text_bottom + 3, bottom - top),
    )


def strip_text_image(image):
    """
    Prepare a crop of the orange line for OCR: black text on white.
    The text is told from the background by its lack of color, which also
    works when the white is not clean.

    Args:
        image (np.ndarray): Crop of the screenshot, RGB.

    Returns:
        np.ndarray: Shape (height, width), uint8.
    """
    saturation = cv2.cvtColor(image, cv2.COLOR_RGB2HSV)[:, :, 1].astype(np.float32)
    background = max(float(np.median(saturation)), 1.0)
    text = min(float(np.percentile(saturation, 2)), background * 0.5)
    out = (saturation - text) / max(background * 0.9 - text, 1.0) * 255
    return np.clip(out, 0, 255).astype(np.uint8)


def find_ship_name_area(image, band=SHIP_NAME_BAND):
    """
    Find the name line on the ship obtained screen. The name is white text on
    a dark panel at a fixed height. The panel is searched by color because
    everything outside of it is ship artwork.

    Returns:
        tuple: Area (x1, y1, x2, y2) to OCR. The whole band if the panel is not found.
    """
    x0, y0, x1, y1 = band
    region = image[y0:y1, x0:x1]
    high = region.max(axis=2).astype(np.int16)
    dark = high < 90
    # White text and its gray edges have no color, artwork mostly has
    gray = (high - region.min(axis=2)) < 40
    columns = ((dark | gray).mean(axis=0) > 0.9) & (dark.mean(axis=0) > 0.45)
    runs = _runs(columns, min_length=300, max_gap=6)
    if not runs:
        return band
    left, right = max(runs, key=lambda run: run[1] - run[0])
    return x0 + left, y0, x0 + right, y1


def strip_names(text):
    """
    Args:
        text (str): OCR result of the orange line,
            `阿蒂利奥·雷戈洛、戈里齐亚等角色 建造概率UP!`

    Returns:
        list[str]: Names listed in it. Empty if the line has an unknown format.
    """
    text = str(text)
    for keyword in ['等角色', '等', '角色', '建造概率']:
        if keyword in text:
            text = text[:text.index(keyword)]
            break
    else:
        return []
    names = [name.strip(' .·:：') for name in NAME_SEPARATOR.split(text)]
    return [name for name in names if 2 <= len(normalize_name(name)) <= 12]


def merge_pickup_names(label_texts, strip_text):
    """
    Combine both readings of the event pool page into one list of rate-up ships.
    Labels are small and partly covered by the PICKUP stamp, the orange line is
    clean but names only some ships. So a label that is also written in the
    orange line takes the spelling from there.

    Args:
        label_texts (list[str]): OCR results of the name labels.
        strip_text (str): OCR result of the orange line.

    Returns:
        list[str]:
    """
    strip_text = str(strip_text or '')
    candidates = strip_names(strip_text)
    names = []
    for label in label_texts:
        # The dot in names is often read as a colon
        label = re.sub(r'[:：]', '·', label).strip(' .·')
        if len(normalize_name(label)) < 2:
            continue
        for candidate in candidates:
            if same_name(label, candidate):
                if normalize_name(label) != normalize_name(candidate):
                    label = candidate
                break
        if not any(same_name(label, name) for name in names):
            names.append(label)
    for candidate in candidates:
        if not any(same_name(candidate, name) for name in names):
            names.append(candidate)
    return names


# Names on the result page that lists every ship of a batch. Rows are placed
# relative to the title `获得角色`, which moves with the number of rows.
RESULT_NAME_ROWS = (230, 461)
RESULT_NAME_HEIGHT = 23
RESULT_NAME_X = (150, 1130)


def find_result_names(image, title_top):
    """
    Find the ship names on the result page of a batch of build orders.
    Each ship is a card with its name in white on a dark bar.

    Args:
        image (np.ndarray): Screenshot, RGB, 1280x720.
        title_top (int): Upper border of the title `获得角色`, where
            BUILD_FINISH_RESULTS was matched.

    Returns:
        list[tuple]: Area (x1, y1, x2, y2) of each name, row by row.
    """
    areas = []
    x0, x1 = RESULT_NAME_X
    for row in RESULT_NAME_ROWS:
        y0 = title_top + row
        y1 = y0 + RESULT_NAME_HEIGHT
        if y1 > image.shape[0]:
            continue
        white = image[y0:y1, x0:x1].min(axis=2) > 185
        # Names of neighbouring cards are at least a card border apart
        for left, right in _runs(white.sum(axis=0) >= 2, min_length=10, max_gap=14):
            areas.append((x0 + max(left - 4, 0), y0, x0 + min(right + 4, x1 - x0), y1))
    return areas


def has_toast(image):
    """
    Whether a `获得重巡 —绯` notice is on screen. It is written in green
    on a dark bar across the screen and may cover the names of the result page.
    """
    region = image[130:600, 200:1080].astype(np.int16)
    r, g, b = region[:, :, 0], region[:, :, 1], region[:, :, 2]
    green = (g > 190) & (g - r > 40) & (g - b > 80)
    # Text of a notice is one line, green in ship artwork is spread out
    rows = green.sum(axis=1)
    return bool(_runs(rows >= 12, min_length=12, max_gap=2))
