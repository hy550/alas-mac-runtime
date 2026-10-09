"""Recorded defeat regression; no emulator or game interaction."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image

from module.combat.auto_search_combat import AutoSearchCombat
from module.exception import CampaignEnd


FRAME = Path(__file__).parent / 'fixtures' / 'defeat_cn.png'


class OfflineWatchdog(Exception):
    pass


def make_combat(image=None, server='cn'):
    combat = object.__new__(AutoSearchCombat)
    combat.config = SimpleNamespace(SERVER=server, Submarine_Fleet=False,
                                   Fleet_Fleet1Mode='combat_auto', Fleet_Fleet2Mode='combat_auto')
    combat.interval_timer = {}
    combat.device = Mock()
    combat.device.image = np.array(Image.open(FRAME).convert('RGB')) if image is None else image
    combat.at_menu = False
    combat.device.click.side_effect = lambda button: setattr(combat, 'at_menu', True)
    combat.is_in_auto_search_menu = lambda: combat.at_menu
    combat._handle_auto_search_menu_missing = lambda: False
    combat.is_auto_search_running = lambda: False
    combat.is_combat_executing = Mock(return_value=False)
    for name in ['handle_combat_automation_confirm', 'handle_story_skip', 'handle_vote_popup',
                 'handle_submarine_call', 'handle_combat_auto', 'handle_combat_manual',
                 'handle_popup_confirm', 'handle_urgent_commission', 'handle_guild_popup_cancel',
                 'handle_mission_popup_ack', 'handle_get_ship', 'auto_search_combat_end',
                 'handle_auto_search_map_option']:
        setattr(combat, name, Mock(return_value=False))
    for name in ['submarine_call_reset', 'combat_auto_reset', 'combat_manual_reset']:
        setattr(combat, name, Mock())
    return combat


def test_execute_dismisses_recorded_defeat_before_watchdog():
    combat = make_combat()
    combat.is_combat_executing.side_effect = [True, False, False, False, False]
    loops = [0]

    def bounded_loop():
        loops[0] += 1
        if loops[0] == 1:
            yield combat.device.image  # Loading has ended, battle UI was seen.
            return
        for _ in range(4):
            yield combat.device.image
        raise OfflineWatchdog('Unrecognized defeat remained in combat execute')

    combat.loop = bounded_loop
    with pytest.raises(CampaignEnd):
        combat.auto_search_combat_execute(emotion_reduce=False, fleet_index=1)
    assert combat.device.click.call_count == 1
    assert combat.device.click.call_args.args[0].name == 'AUTO_SEARCH_DEFEAT_CONFIRM'
    assert combat.device.screenshot_interval_set.call_args.args == ()


def test_status_dismisses_defeat_without_low_emotion_confirmation_flag():
    combat = make_combat()
    combat._auto_search_status_confirm = False

    def bounded_loop():
        for _ in range(4):
            yield combat.device.image
        raise OfflineWatchdog('Defeat remained in combat status')

    combat.loop = bounded_loop
    with pytest.raises(CampaignEnd):
        combat.auto_search_combat_status()
    assert combat.device.click.call_count == 1


@pytest.mark.parametrize('missing', ['skill', 'close', 'both'])
def test_partial_prompt_is_not_clicked(missing):
    combat = make_combat()
    if missing in ['skill', 'both']:
        combat.device.image[275:400, 715:840] = 0
    if missing in ['close', 'both']:
        combat.device.image[585:650, 570:690] = 0
    assert not combat.handle_auto_search_defeat()
    combat.device.click.assert_not_called()


@pytest.mark.parametrize('server', ['en', 'jp', 'tw'])
def test_unvalidated_servers_keep_existing_behavior(server):
    combat = make_combat(server=server)
    assert not combat.handle_auto_search_defeat()
    combat.device.click.assert_not_called()


def test_click_interval_prevents_repeated_clicks_on_delayed_prompt():
    combat = make_combat()
    assert combat.handle_auto_search_defeat()
    assert not combat.handle_auto_search_defeat()
    assert combat.device.click.call_count == 1


@pytest.mark.parametrize('shift,gain', [(0, 1.0), (3, 0.8), (-3, 1.15)])
def test_small_position_and_brightness_changes_still_match(shift, gain):
    combat = make_combat()
    combat.device.image = np.roll(np.clip(combat.device.image.astype(float) * gain, 0, 255)
                                .astype(np.uint8), shift, axis=0)
    assert combat.handle_auto_search_defeat()
    x1, y1, x2, y2 = combat.device.click.call_args.args[0].button
    assert 516 <= x1 < x2 <= 742
    assert 590 <= y1 < y2 <= 642


@pytest.mark.parametrize('name', ['recorded_map_0.png', 'recorded_map_1.png'])
def test_recorded_map_regions_are_not_clicked(name):
    image = np.array(Image.open(FRAME.parent / name).convert('RGB'))
    combat = make_combat(image=image)
    assert not combat.handle_auto_search_defeat()
    combat.device.click.assert_not_called()


def test_existing_victory_still_exits_execute_without_clicking_defeat():
    image = np.array(Image.open('assets/cn/combat/BATTLE_STATUS_S.png').convert('RGB'))
    combat = make_combat(image=image)
    combat.is_combat_executing.side_effect = [True, False]
    combat.loop = lambda: iter([combat.device.image])
    combat.auto_search_combat_execute(emotion_reduce=False, fleet_index=1)
    combat.device.click.assert_not_called()
    assert combat.device.screenshot_interval_set.call_args.args == ()
