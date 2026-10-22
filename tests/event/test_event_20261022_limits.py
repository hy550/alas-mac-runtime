"""Regression checks for the event's one-per-day SP entry."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

import numpy as np
from PIL import Image

from module.config.config import TaskEnd
from module.campaign.campaign_base import CampaignBase as ParentCampaign
from campaign.event_20261022_cn import campaign_base


class SpDailyEntryTests(unittest.TestCase):
    def test_ex_uses_the_event_sp_page_and_ex_tab(self):
        campaign = object.__new__(campaign_base.CampaignBase)
        campaign.config = SimpleNamespace(MAP_CHAPTER_SWITCH_20241219=True)
        campaign.ui_goto_sp = Mock()
        campaign.campaign_ensure_mode_20241219 = Mock()
        campaign.campaign_ensure_aside_20241219 = Mock()
        campaign.campaign_ensure_chapter = Mock()
        self.assertTrue(campaign.campaign_set_chapter_20241219('ex_ex', '1'))
        campaign.ui_goto_sp.assert_called_once()
        campaign.campaign_ensure_aside_20241219.assert_called_once_with('ex')

    def test_recorded_exhausted_sp_counter(self):
        frame = Path(__file__).parent / 'fixtures' / 'event_20261022_sp_exhausted.png'
        image = np.array(Image.open(frame).convert('RGB'))
        self.assertEqual(campaign_base.OCR_SP_REMAIN.ocr(image), (0, 1, 1))

    def test_exhausted_sp_delays_until_reset_before_entering(self):
        campaign = object.__new__(campaign_base.CampaignBase)
        campaign.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
        campaign.config = SimpleNamespace(task_delay=Mock(), task_stop=Mock(side_effect=TaskEnd))
        with patch.object(ParentCampaign, 'ensure_campaign_ui', return_value=True), \
                patch.object(campaign_base.OCR_SP_REMAIN, 'ocr', return_value=(0, 1, 1)):
            with self.assertRaises(TaskEnd):
                campaign.ensure_campaign_ui('sp')
        campaign.config.task_delay.assert_called_once_with(server_update=True)

    def test_available_or_unreadable_counter_does_not_skip_sp(self):
        for counter in [(1, 0, 1), (0, 0, 0)]:
            campaign = object.__new__(campaign_base.CampaignBase)
            campaign.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
            campaign.config = SimpleNamespace(task_delay=Mock(), task_stop=Mock())
            with patch.object(ParentCampaign, 'ensure_campaign_ui', return_value=True), \
                    patch.object(campaign_base.OCR_SP_REMAIN, 'ocr', return_value=counter):
                self.assertTrue(campaign.ensure_campaign_ui('sp'))
            campaign.config.task_stop.assert_not_called()
