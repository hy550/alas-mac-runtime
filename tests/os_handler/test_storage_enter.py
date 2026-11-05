"""Recorded OpsiVoucher storage_enter regressions; no emulator or game interaction."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image

from module.config.server import set_server
from module.os.assets import GLOBE_GOTO_MAP
from module.os_handler.assets import OPERATION_INFO_CHECK, STORAGE_ENTER
from module.os_handler.storage import StorageHandler

FIXTURES = Path(__file__).parent / 'fixtures'


def load(name):
    return np.array(Image.open(FIXTURES / name).convert('RGB'))


MAP = load('storage_map_cn.png')
OPERATION_INFO = load('storage_operation_info_cn.png')
GLOBE = load('storage_globe_cn.png')
STORAGE = 'storage'


def sliding(shift):
    """Map frame whose bottom buttons are still sliding in from the right."""
    image = MAP.copy()
    image[620:, shift:] = MAP[620:, :-shift]
    return image


class OfflineWatchdog(Exception):
    pass


@pytest.fixture(autouse=True)
def cn_server():
    set_server('cn')
    for button in [STORAGE_ENTER, OPERATION_INFO_CHECK, GLOBE_GOTO_MAP]:
        button.clear_offset()


def make_handler(frames):
    handler = object.__new__(StorageHandler)
    handler.config = SimpleNamespace(SERVER='cn')
    handler.interval_timer = {}
    handler.device = Mock()
    handler.device.image = frames[0]
    handler.wait_os_map_buttons = Mock()
    handler.handle_map_event = Mock(return_value=False)
    handler.handle_info_bar = Mock()
    handler.is_in_storage = lambda: handler.device.image is STORAGE
    handler.clicks = []

    def click(button):
        handler.clicks.append((button.name, button.button))

    handler.device.click.side_effect = click

    def loop():
        for frame in frames:
            handler.device.image = frame
            yield frame
        raise OfflineWatchdog('storage_enter did not reach storage')

    handler.loop = loop
    return handler


def test_waits_for_map_buttons_and_clicks_settled_storage():
    handler = make_handler([sliding(160), sliding(60), MAP, MAP, STORAGE])
    handler.storage_enter()

    handler.wait_os_map_buttons.assert_called_once()
    assert len(handler.clicks) == 1
    name, button = handler.clicks[0]
    assert name == 'STORAGE_ENTER'
    # 储物舱 is at x=616-726 in the recorded map, 情报 starts at x=763
    assert 600 < button[0] < 640


def test_never_clicks_while_buttons_slide():
    handler = make_handler([sliding(160), sliding(120), sliding(80), sliding(40)])
    with pytest.raises(OfflineWatchdog):
        handler.storage_enter()
    assert handler.clicks == []


def test_closes_operation_info_popup_from_misclick():
    handler = make_handler([OPERATION_INFO, MAP, MAP, STORAGE])
    handler.storage_enter()

    assert [name for name, _ in handler.clicks] == ['OPERATION_INFO_CHECK', 'STORAGE_ENTER']
    # Close button of the popup
    assert 1060 < handler.clicks[0][1][0] < 1110


def test_returns_to_map_from_globe_misclick():
    handler = make_handler([GLOBE, MAP, MAP, STORAGE])
    handler.storage_enter()

    assert [name for name, _ in handler.clicks] == ['GLOBE_GOTO_MAP', 'STORAGE_ENTER']


def test_storage_module_resolves_new_assets():
    # storage.py takes its buttons from star imports; a fresh process must see the new asset
    import module.os_handler.storage as storage
    assert storage.OPERATION_INFO_CHECK is OPERATION_INFO_CHECK
    assert storage.GLOBE_GOTO_MAP is GLOBE_GOTO_MAP
