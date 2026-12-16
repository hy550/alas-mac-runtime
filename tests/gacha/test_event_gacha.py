"""Event Gacha: name reading and budget logic; no emulator or game interaction.

event_pool.png and get_ship.png are frames of a recorded CN build (2.2:1 phone
video), scaled and cropped to 1280x720. The *_live.png fixtures are screenshots
of the first live run on 2026-12-16 (CN, MuMu, 1280x720).
"""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

import module.gacha.event_gacha as event_gacha
from module.base.timer import Timer
from module.config.server import set_server
from module.exception import ScriptError
from module.gacha.event_gacha import EventGacha, NameOcr, StripOcr
from module.gacha.assets import BUILD_FINISH_RESULTS
from module.gacha.pickup import (find_pickup_labels, find_pickup_stamps, find_pickup_strip, find_result_names,
                                 find_ship_name_area, has_toast, labels_with_stamp, merge_pickup_names,
                                 name_in_text, normalize_name, parse_names, same_name, strip_names,
                                 substring_distance)

FIXTURES = Path(__file__).parent / 'fixtures'
PICKUP = ['安德烈亚·多利亚', '戈里齐亚', '阿蒂利奥·雷戈洛']


def load(name):
    return np.array(Image.open(FIXTURES / name).convert('RGB'))


@pytest.fixture(autouse=True)
def cn_server():
    set_server('cn')


"""
Names
"""


def test_normalize_name_drops_punctuation():
    assert normalize_name('阿蒂利奥·雷戈洛') == '阿蒂利奥雷戈洛'
    assert normalize_name(' u-81 ') == 'U81'
    assert normalize_name('―:·') == ''


def test_substring_distance_finds_best_part():
    assert substring_distance('戈里齐亚', '舰名戈里齐亚') == (0, 2, 6)
    assert substring_distance('戈里齐亚', '戈里亚')[0] == 1
    assert substring_distance('戈里齐亚', '')[0] == 4


@pytest.mark.parametrize('name, text, expected', [
    ('安德烈亚·多利亚', '―安德烈亚多利亚', True),
    # One wrong character in a long name is accepted
    ('安德烈亚·多利亚', '安德列亚·多利亚', True),
    ('阿蒂利奥·雷戈洛', '阿蒂利奥:雷戈', True),
    ('阿蒂利奥·雷戈洛', '戈里齐亚', False),
    # Short names must match exactly
    ('小天城', '天城', False),
    ('天城', '天域', False),
    ('大凤(μ兵装)', '大凤', False),
    ('戈里齐亚', '', False),
    ('', '戈里齐亚', False),
])
def test_name_in_text(name, text, expected):
    assert name_in_text(name, text) is expected


def test_same_name_rejects_longer_names_that_contain_it():
    assert same_name('阿蒂利奥·雷戈洛', '阿蒂利奥雷戈洛')
    assert same_name('安德烈亚:多利亚', '安德烈亚·多利亚')
    assert not same_name('戈里齐亚', '阿蒂利奥雷戈洛、戈里齐亚')
    assert not same_name('天城', '小天城')


def test_parse_names_accepts_all_separators_and_drops_duplicates():
    assert parse_names('戈里齐亚, 安德烈亚·多利亚，戈里齐亚、 ;\n阿蒂利奥·雷戈洛') == \
           ['戈里齐亚', '安德烈亚·多利亚', '阿蒂利奥·雷戈洛']
    assert parse_names('') == []
    assert parse_names(None) == []


def test_strip_names():
    assert strip_names('阿蒂利奥·雷戈洛、戈里齐亚等角色 建造概率UP!') == ['阿蒂利奥·雷戈洛', '戈里齐亚']
    assert strip_names('戈里齐亚角色建造概率UP!') == ['戈里齐亚']
    assert strip_names('no such format') == []


def test_merge_prefers_clean_line_and_keeps_ships_only_on_labels():
    names = merge_pickup_names(['安烈亚:多利亚', '戈里齐亚', '阿蒂利奥:雷戈'], '阿蒂利奥·雷戈洛、戈里齐亚等角色建造概率UP!')
    assert names == ['安烈亚·多利亚', '戈里齐亚', '阿蒂利奥·雷戈洛']
    # A ship whose label was not found still comes from the line
    assert merge_pickup_names(['戈里齐亚'], '阿蒂利奥·雷戈洛、戈里齐亚等角色') == ['戈里齐亚', '阿蒂利奥·雷戈洛']
    assert merge_pickup_names([], '') == []


"""
Images
"""


def test_event_pool_page_is_read():
    image = load('event_pool.png')
    labels = find_pickup_labels(image)
    # A piece of the banner border is found too, its text is dropped later
    assert len(labels) >= 3
    texts = [NameOcr(area).ocr(image) for area in labels]
    strip = find_pickup_strip(image)
    assert strip is not None
    strip_text = StripOcr(strip).ocr(image)
    assert strip_names(strip_text) == ['阿蒂利奥雷戈洛', '戈里齐亚']
    names = merge_pickup_names(texts, strip_text)
    assert len(names) == 3
    for expected, name in zip(PICKUP, names):
        assert same_name(expected, name)


def test_live_event_pool_page_is_read():
    """
    The label of 卡萨尔 touches the big `UP!` letters, and 克莱蒙梭·META is on
    the banner without a PICKUP stamp because it is not in the pool.
    """
    image = load('event_pool_live.png')
    labels = find_pickup_labels(image)
    assert [NameOcr(area).ocr(image) for area in labels] == ['卡萨尔', '克莱蒙梭·META', '诺曼底', '乔治·莱格']
    stamps = find_pickup_stamps(image)
    assert len(stamps) == 3
    stamped = labels_with_stamp(labels, stamps)
    assert [NameOcr(area).ocr(image) for area in stamped] == ['卡萨尔', '诺曼底', '乔治·莱格']
    # The orange line is about something else in this event
    strip = find_pickup_strip(image)
    assert strip is not None
    assert strip_names(StripOcr(strip).ocr(image)) == []


def test_labels_are_all_kept_when_no_stamp_is_found():
    labels = [(10, 10, 100, 34), (200, 10, 300, 34)]
    assert labels_with_stamp(labels, []) == labels
    assert labels_with_stamp(labels, [(90, 0)]) == [labels[0]]
    assert labels_with_stamp(labels, [(900, 500)]) == []


def test_live_ship_name_is_read():
    image = load('get_ship_live.png')
    assert NameOcr(find_ship_name_area(image)).ocr(image) == '福煦'
    assert has_toast(image)


def test_live_result_page_is_read():
    image = load('results_live.png')
    assert BUILD_FINISH_RESULTS.match(image, offset=(20, 150))
    areas = find_result_names(image, title_top=BUILD_FINISH_RESULTS.button[1])
    names = [NameOcr(area).ocr(image) for area in areas]
    # Upper row is under two notices in this screenshot
    assert has_toast(image)
    for expected in ['卡萨尔', '苏维埃贝拉罗斯', '芝加哥', '内华达']:
        assert expected in names
    assert not has_toast(load('event_pool_live.png'))


def test_no_label_on_other_pages():
    assert find_pickup_labels(load('get_ship.png')) == []
    assert find_pickup_strip(load('get_ship.png')) is None
    black = np.zeros((720, 1280, 3), dtype=np.uint8)
    assert find_pickup_labels(black) == []
    assert find_pickup_strip(black) is None


@pytest.mark.parametrize('shift', [-150, 0, 120])
def test_ship_name_is_read_wherever_the_panel_is(shift):
    image = np.roll(load('get_ship.png'), shift, axis=1)
    area = find_ship_name_area(image)
    assert area[2] - area[0] < 800
    text = NameOcr(area).ocr(image)
    assert name_in_text('安德烈亚·多利亚', text)
    assert not name_in_text('戈里齐亚', text)


"""
Task
"""


class FakeConfig:
    def __init__(self, **kwargs):
        self.EventGacha_Pool = 'event'
        self.EventGacha_Amount = 30
        self.EventGacha_BatchSize = 10
        self.EventGacha_UseTicket = True
        self.EventGacha_UseDrill = True
        self.EventGacha_PickupShips = ''
        self.EventGacha_ObtainedShips = ''
        self.EventGacha_Spent = 0
        self.EventGacha_DetectedShips = ''
        self.Scheduler_Enable = True
        self.delays = []
        for key, value in kwargs.items():
            setattr(self, key, value)

    @contextmanager
    def multi_set(self):
        yield

    def task_delay(self, **kwargs):
        self.delays.append(kwargs)


class FakeGacha(EventGacha):
    """
    EventGacha with the game replaced by a list of ships that builds give.
    """

    def __init__(self, config, builds=(), queued=(), detected=PICKUP, open_pool=True, resources=1000):
        self.config = config
        self.device = SimpleNamespace(image=None)
        self.builds = list(builds)
        self.queue = list(queued)
        self.detected = list(detected)
        self.open_pool = open_pool
        self.resources = resources
        self.submits = []
        self.reads = 0

    def ui_goto_gacha(self):
        pass

    def gacha_flush_queue(self, skip_first_screenshot=True):
        for ship in self.queue:
            self.ship_record(ship)
        self.queue = []

    def gacha_goto_pool(self, target_pool):
        if target_pool == 'wishing_well' and not self.open_pool:
            raise ScriptError('not configured')
        return target_pool if self.open_pool else 'light'

    def pickup_read(self, skip_first_screenshot=True):
        self.reads += 1
        return list(self.detected)

    def gacha_build_count(self, pool, count):
        count = min(count, self.resources)
        self.resources -= count
        return count

    def gacha_prep(self, target, skip_first_screenshot=True):
        self.submits.append(target)
        self.queue = [self.builds.pop(0) if self.builds else '罗利' for _ in range(target)]
        return True

    def gacha_submit(self, skip_first_screenshot=True):
        pass


@pytest.fixture(autouse=True)
def no_screen_ocr(monkeypatch):
    digit = SimpleNamespace(ocr=lambda image: 0)
    monkeypatch.setattr(event_gacha, 'OCR_COIN', digit)
    monkeypatch.setattr(event_gacha, 'OCR_BUILD_CUBE_COUNT', digit)


def test_stops_when_every_rate_up_ship_is_obtained():
    builds = ['罗利'] * 4 + ['戈里齐亚'] + ['罗利'] * 7 + ['―安德烈亚多利亚', '阿蒂利奥:雷戈洛', '戈里齐亚']
    config = FakeConfig(EventGacha_Amount=100)
    task = FakeGacha(config, builds=builds)
    task.run()
    # Two batches, not the whole budget
    assert task.submits == [10, 10]
    assert config.EventGacha_Spent == 20
    assert parse_names(config.EventGacha_PickupShips) == PICKUP
    assert sorted(parse_names(config.EventGacha_ObtainedShips)) == sorted(PICKUP)
    assert config.Scheduler_Enable is False


def test_stops_when_budget_is_spent():
    config = FakeConfig(EventGacha_Amount=25)
    task = FakeGacha(config, builds=['罗利'] * 8 + ['戈里齐亚'])
    task.run()
    assert task.submits == [10, 10, 5]
    assert config.EventGacha_Spent == 25
    assert parse_names(config.EventGacha_ObtainedShips) == ['戈里齐亚']
    assert config.Scheduler_Enable is False


def test_small_batches_stop_right_after_the_last_ship():
    config = FakeConfig(EventGacha_Amount=50, EventGacha_BatchSize=1, EventGacha_PickupShips='戈里齐亚')
    task = FakeGacha(config, builds=['罗利', '罗利', '戈里齐亚'])
    task.run()
    assert task.submits == [1, 1, 1]
    assert config.EventGacha_Spent == 3
    assert config.Scheduler_Enable is False


def test_budget_zero_only_reads_ships():
    config = FakeConfig(EventGacha_Amount=0)
    task = FakeGacha(config)
    task.run()
    assert task.submits == []
    assert parse_names(config.EventGacha_PickupShips) == PICKUP
    assert config.EventGacha_Spent == 0
    assert config.Scheduler_Enable is False


def test_progress_continues_after_restart():
    config = FakeConfig(EventGacha_Amount=30, EventGacha_Spent=20,
                        EventGacha_PickupShips=', '.join(PICKUP), EventGacha_DetectedShips=', '.join(PICKUP),
                        EventGacha_ObtainedShips='戈里齐亚, 安德烈亚·多利亚')
    # Orders of the run that was interrupted are still in the queue
    task = FakeGacha(config, queued=['罗利', '阿蒂利奥雷戈洛'])
    task.run()
    assert task.submits == []
    assert config.EventGacha_Spent == 20
    assert sorted(parse_names(config.EventGacha_ObtainedShips)) == sorted(PICKUP)
    assert config.Scheduler_Enable is False

    config = FakeConfig(EventGacha_Amount=30, EventGacha_Spent=20,
                        EventGacha_PickupShips=', '.join(PICKUP), EventGacha_DetectedShips=', '.join(PICKUP))
    task = FakeGacha(config)
    task.run()
    assert task.submits == [10]
    assert config.EventGacha_Spent == 30


def test_edited_names_are_kept_for_the_same_event():
    config = FakeConfig(EventGacha_PickupShips='戈里齐亚', EventGacha_DetectedShips=', '.join(PICKUP),
                        EventGacha_Spent=10, EventGacha_Amount=20)
    task = FakeGacha(config, builds=['戈里齐亚'])
    task.run()
    assert config.EventGacha_PickupShips == '戈里齐亚'
    assert task.submits == [10]
    assert config.EventGacha_Spent == 20
    assert config.Scheduler_Enable is False


def test_new_event_starts_a_new_record():
    config = FakeConfig(EventGacha_PickupShips='旧船甲, 旧船乙', EventGacha_DetectedShips='旧船甲, 旧船乙',
                        EventGacha_ObtainedShips='旧船甲', EventGacha_Spent=30, EventGacha_Amount=30)
    task = FakeGacha(config, builds=['罗利'] * 30)
    task.run()
    assert parse_names(config.EventGacha_PickupShips) == PICKUP
    assert config.EventGacha_ObtainedShips == ''
    assert task.submits == [10, 10, 10]
    assert config.EventGacha_Spent == 30


def test_nothing_is_built_when_ships_are_unknown():
    config = FakeConfig(EventGacha_Amount=30)
    task = FakeGacha(config, detected=[])
    task.run()
    assert task.submits == []
    assert config.EventGacha_Spent == 0
    assert config.Scheduler_Enable is False


def test_closed_event_pool_waits_without_building():
    config = FakeConfig(EventGacha_Amount=30)
    task = FakeGacha(config, open_pool=False)
    task.run()
    assert task.submits == []
    assert config.Scheduler_Enable is True
    assert config.delays == [{'server_update': True}]


def test_out_of_resources_keeps_task_enabled():
    config = FakeConfig(EventGacha_Amount=30)
    task = FakeGacha(config, resources=4)
    task.run()
    assert task.submits == [4]
    assert config.EventGacha_Spent == 4
    assert config.Scheduler_Enable is True


def test_without_drill_one_batch_per_run_and_ships_are_read_next_run():
    config = FakeConfig(EventGacha_Amount=20, EventGacha_UseDrill=False, EventGacha_PickupShips='戈里齐亚')
    task = FakeGacha(config, builds=['戈里齐亚'])
    task.run()
    assert task.submits == [10]
    assert config.EventGacha_ObtainedShips == ''
    assert config.Scheduler_Enable is True
    # Next run finishes the queue first
    task.submits = []
    task.run()
    assert task.submits == []
    assert config.EventGacha_ObtainedShips == '戈里齐亚'
    assert config.Scheduler_Enable is False


def test_wishing_well_uses_typed_names_and_never_reads_the_page():
    config = FakeConfig(EventGacha_Pool='wishing_well', EventGacha_PickupShips='信浓', EventGacha_Amount=40)
    task = FakeGacha(config, builds=['罗利'] * 12 + ['信浓'])
    task.run()
    assert task.reads == 0
    assert task.submits == [10, 10]
    assert config.Scheduler_Enable is False

    config = FakeConfig(EventGacha_Pool='wishing_well', EventGacha_Amount=20)
    task = FakeGacha(config)
    task.run()
    assert task.submits == [10, 10]

    config = FakeConfig(EventGacha_Pool='wishing_well', EventGacha_Amount=20)
    task = FakeGacha(config, open_pool=False)
    task.run()
    assert task.submits == []
    assert config.Scheduler_Enable is False


class ScreenGacha(EventGacha):
    """
    EventGacha fed with a scripted sequence of screens.
    """

    def __init__(self, config):
        self.config = config
        self.screen = None
        self.result_frames = []
        self.clicks = []
        self.device = SimpleNamespace(image=None, click=self.clicks.append, sleep=lambda t: None,
                                      screenshot=self.next_frame)
        self.record_load()

    def next_frame(self):
        if len(self.result_frames) > 1:
            self.result_frames.pop(0)

    def appear(self, button, offset=0, interval=0, **kwargs):
        if button is BUILD_FINISH_RESULTS:
            return bool(self.result_frames)
        return self.screen is not None

    def ship_name_read(self):
        return self.screen

    def results_read(self):
        return list(self.result_frames[0][0])

    def debug_save(self, name):
        pass


@pytest.fixture
def toast_from_frames(monkeypatch):
    monkeypatch.setattr(event_gacha, 'has_toast', lambda image: image)


def test_ship_on_screen_is_read_before_skipping():
    config = FakeConfig(EventGacha_PickupShips=', '.join(PICKUP))
    task = ScreenGacha(config)

    task.screen = None
    assert task.gacha_handle_get_ship() is False
    # Name still fading in, then stable
    task.screen = '戈里'
    assert task.gacha_handle_get_ship() is True
    task.screen = '戈里齐亚'
    assert task.gacha_handle_get_ship() is True
    assert task.clicks == []
    assert task.gacha_handle_get_ship() is True
    assert len(task.clicks) == 1
    assert task.ships_seen == ['戈里齐亚']
    assert config.EventGacha_ObtainedShips == '戈里齐亚'
    # Still the same screen, not recorded twice
    assert task.gacha_handle_get_ship() is True
    assert task.ships_seen == ['戈里齐亚']
    # The next ship replaces it without a frame in between
    task.screen = '阿蒂利奥·雷戈洛'
    task.gacha_handle_get_ship()
    task.gacha_handle_get_ship()
    assert task.ships_seen == ['戈里齐亚', '阿蒂利奥·雷戈洛']
    assert sorted(parse_names(config.EventGacha_ObtainedShips)) == ['戈里齐亚', '阿蒂利奥·雷戈洛']


def test_unreadable_name_does_not_block_forever():
    config = FakeConfig(EventGacha_PickupShips=', '.join(PICKUP))
    task = ScreenGacha(config)
    task.screen = ''
    assert task.gacha_handle_get_ship() is True
    assert task.clicks == []
    task._ship_name_timer = Timer(0).start()
    assert task.gacha_handle_get_ship() is True
    assert len(task.clicks) == 1
    assert config.EventGacha_ObtainedShips == ''


def test_result_page_waits_for_notices_and_marks_every_ship(toast_from_frames):
    config = FakeConfig(EventGacha_PickupShips=', '.join(PICKUP))
    task = ScreenGacha(config)
    lower = ['罗利', '戈里齐亚']
    full = ['安德烈亚多利亚', '内华达'] + lower
    # (names readable, notice on screen)
    task.result_frames = [(lower, True), (lower, True), (full, False), (full, False)]
    for frame in list(task.result_frames):
        task.device.image = frame[1]
    task.device.image = True

    def screenshot():
        task.next_frame()
        task.device.image = task.result_frames[0][1]

    task.device.screenshot = screenshot
    task.gacha_handle_results()
    assert task.results_seen == full
    assert sorted(parse_names(config.EventGacha_ObtainedShips)) == ['安德烈亚·多利亚', '戈里齐亚']
    # Reading does not click, the caller closes the page
    assert task.clicks == []
