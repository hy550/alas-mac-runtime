import cv2

from module.campaign.campaign_base import CampaignBase as CampaignBase_
from module.logger import logger
from module.ocr.ocr import DigitCounter


class SpRemainingCounter(DigitCounter):
    def pre_process(self, image):
        # Available attempts are white; the exhausted zero is red.
        return cv2.convertScaleAbs(255 - image[:, :, 0], alpha=255.0 / self.threshold)


OCR_SP_REMAIN = SpRemainingCounter((800, 362, 840, 389), threshold=200, name='SP_REMAIN')


class CampaignBase(CampaignBase_):
    def ensure_campaign_ui(self, name, mode='normal', skip_first_screenshot=True):
        result = super().ensure_campaign_ui(name, mode, skip_first_screenshot)
        if name.lower() == 'sp':
            current, _, total = OCR_SP_REMAIN.ocr(self.device.image)
            if total == 1 and current == 0:
                logger.info('SP daily entry already used; waiting for server reset')
                self.config.task_delay(server_update=True)
                self.config.task_stop('SP daily entry already used')
        return result

    def campaign_set_chapter_20241219(self, chapter, stage, mode='combat'):
        if self.config.MAP_CHAPTER_SWITCH_20241219:
            if chapter in ['t']:
                self.ui_goto_sp()
                self.campaign_ensure_mode_20241219('combat')
                if stage in ['1', '2', '3']:
                    self.campaign_ensure_aside_20241219('part1')
                elif stage in ['4', '5', '6']:
                    self.campaign_ensure_aside_20241219('part2')
                else:
                    logger.warning(f'Stage {chapter}{stage} is not in event_20261022')
                self.campaign_ensure_chapter(chapter)
                return True
            if chapter in ['ex_sp']:
                self.ui_goto_sp()
                self.campaign_ensure_mode_20241219('combat')
                self.campaign_ensure_aside_20241219('sp')
                self.campaign_ensure_chapter(chapter)
                return True
            if chapter == 'ex_ex':
                self.ui_goto_sp()
                self.campaign_ensure_mode_20241219('combat')
                self.campaign_ensure_aside_20241219('ex')
                self.campaign_ensure_chapter(chapter)
                return True
        return super().campaign_set_chapter_20241219(chapter, stage, mode)
