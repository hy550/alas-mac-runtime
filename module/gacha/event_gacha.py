import os

import module.config.server as server
from module.base.timer import Timer
from module.base.utils import crop, save_image
from module.campaign.campaign_status import OCR_COIN
from module.combat.assets import GET_SHIP
from module.exception import ScriptError
from module.gacha.assets import *
from module.gacha.gacha_reward import (GACHA_BATCH_LIMIT, OCR_BUILD_CUBE_COUNT, OCR_BUILD_TICKET_COUNT, RewardGacha)
from module.gacha.pickup import (find_pickup_labels, find_pickup_stamps, find_pickup_strip, find_result_names,
                                 find_ship_name_area, has_toast, join_names, labels_with_stamp, merge_pickup_names,
                                 name_in_text, normalize_name, parse_names, same_name, strip_text_image)
from module.handler.assets import STORY_SKIP
from module.logger import logger
from module.ocr.ocr import Ocr

EVENT_GACHA_POOLS = ['event', 'wishing_well']
# Screenshots kept for checking how names were read, overwritten on every run
DEBUG_FOLDER = './log/event_gacha'
DEBUG_SHIP_IMAGES = 3


def ocr_lang():
    """
    General text model of the current server.
    """
    return {'jp': 'jp', 'tw': 'tw'}.get(server.server, 'cnocr')


class NameOcr(Ocr):
    """
    White text on a darker background, such as ship names.
    """
    SHOW_LOG = False

    def __init__(self, buttons, name='NAME'):
        super().__init__(buttons, lang=ocr_lang(), letter=(255, 255, 255), threshold=128, name=name)

    def after_process(self, result):
        return str(result).strip(' -―—_.·:：|丨')


class StripOcr(NameOcr):
    """
    Orange line below the event banner.
    """

    def pre_process(self, image):
        return strip_text_image(image)


class EventGacha(RewardGacha):
    """
    Build in the event pool or the wishing well until every rate-up ship is
    obtained or the budget is spent.
    Progress is kept in config, so a restart continues where it stopped:
        EventGacha_PickupShips    Rate-up ships to get
        EventGacha_ObtainedShips  Those already obtained
        EventGacha_Spent          Build orders submitted so far
        EventGacha_DetectedShips  Last reading of the event pool page
    """
    pickup_ships = []
    obtained_ships = []
    # Names read on ship obtained screens in this run
    ships_seen = []
    # Name of the ship on screen once it is recorded
    _ship_recorded = ''
    _ship_name_last = ''
    _ship_name_timer = None
    _debug_ship_count = 0
    _debug_result_count = 0
    _ship_skip_timer = None
    # Names read on result pages in this run
    results_seen = []

    """
    Record
    """

    def record_load(self):
        self.pickup_ships = parse_names(self.config.EventGacha_PickupShips)
        self.obtained_ships = [
            name for name in parse_names(self.config.EventGacha_ObtainedShips)
            if any(same_name(name, pickup) for pickup in self.pickup_ships)
        ]
        self.ships_seen = []
        self._ship_recorded = ''
        self._ship_name_last = ''
        self._ship_name_timer = Timer(2)
        self._ship_skip_timer = Timer(1)
        self._debug_ship_count = 0
        self._debug_result_count = 0
        self.results_seen = []
        logger.attr('PickupShips', join_names(self.pickup_ships))
        logger.attr('ObtainedShips', join_names(self.obtained_ships))
        logger.attr('Spent', self.spent)

    @property
    def spent(self):
        try:
            return max(int(self.config.EventGacha_Spent), 0)
        except (TypeError, ValueError):
            return 0

    @property
    def budget(self):
        try:
            return max(int(self.config.EventGacha_Amount), 0)
        except (TypeError, ValueError):
            return 0

    def pickup_missing(self):
        """
        Returns:
            list[str]: Rate-up ships not obtained yet.
        """
        return [
            pickup for pickup in self.pickup_ships
            if not any(same_name(pickup, name) for name in self.obtained_ships)
        ]

    def is_all_obtained(self):
        return bool(self.pickup_ships) and not self.pickup_missing()

    def ship_record(self, text, seen=True):
        """
        Record a ship that was read on screen, mark the rate-up ship it matches.

        Args:
            text (str): OCR result of a ship name.
            seen (bool): False if this ship may have been recorded before,
                then it is only used for marking.

        Returns:
            str: Name of the rate-up ship that got marked, or empty string.
        """
        if seen:
            self.ships_seen.append(text)
        for pickup in self.pickup_ships:
            if not name_in_text(pickup, text):
                continue
            if pickup in self.obtained_ships:
                if seen:
                    logger.info(f'Rate-up ship again: {pickup}')
                return ''
            self.obtained_ships.append(pickup)
            self.config.EventGacha_ObtainedShips = join_names(self.obtained_ships)
            logger.hr(f'Rate-up ship obtained: {pickup}', level=2)
            logger.info(f'Still missing: {join_names(self.pickup_missing()) or "none"}')
            return pickup
        return ''

    """
    Read screen
    """

    def debug_save(self, name):
        """
        Keep a screenshot for checking how names were read. Never fails the task.
        """
        try:
            os.makedirs(DEBUG_FOLDER, exist_ok=True)
            save_image(self.device.image, os.path.join(DEBUG_FOLDER, f'{name}.png'))
        except Exception as e:
            logger.warning(f'Failed to save {name} screenshot: {e}')

    def pickup_read_once(self):
        """
        Returns:
            list[str]: Rate-up ships written on the event pool page.
        """
        image = self.device.image
        labels = find_pickup_labels(image)
        # Ships without a PICKUP stamp are on the banner but not in the pool
        stamped = labels_with_stamp(labels, find_pickup_stamps(image))
        if len(stamped) < len(labels):
            dropped = [NameOcr(area, name='PICKUP_LABEL').ocr(image) for area in labels if area not in stamped]
            logger.info(f'Labels without PICKUP stamp are left out: {dropped}')
        label_texts = [NameOcr(area, name='PICKUP_LABEL').ocr(image) for area in stamped]
        # META ships are never built
        label_texts = [text for text in label_texts if 'META' not in text.upper()]
        strip = find_pickup_strip(image)
        strip_text = StripOcr(strip, name='PICKUP_STRIP').ocr(image) if strip else ''
        logger.attr('PickupLabels', label_texts)
        logger.attr('PickupStrip', strip_text)
        return merge_pickup_names(label_texts, strip_text)

    def pickup_read(self, skip_first_screenshot=True):
        """
        Read rate-up ships until two readings in a row agree,
        because the page may still be loading.

        Returns:
            list[str]: May be empty if nothing can be read.

        Pages:
            in: page_build, event pool
        """
        logger.hr('Read rate-up ships')
        readings = []
        for _ in range(4):
            if skip_first_screenshot:
                skip_first_screenshot = False
            else:
                self.device.sleep(0.5)
                self.device.screenshot()
            names = self.pickup_read_once()
            if names and readings and [normalize_name(n) for n in names] == [normalize_name(n) for n in readings[-1]]:
                break
            readings.append(names)
        self.debug_save('event_pool')
        names = max(readings, key=len) if not names else names
        logger.attr('DetectedShips', join_names(names))
        return names

    def pickup_update(self, detected):
        """
        Bring the record in line with what the event pool page shows now.

        Args:
            detected (list[str]): Result of pickup_read()

        Returns:
            bool: If the record was reset because the event pool has changed.
        """
        last = parse_names(self.config.EventGacha_DetectedShips)
        reset = False
        if detected:
            # Compared with the last reading, not with PickupShips, which the user may have edited
            if last and not any(same_name(new, old) for new in detected for old in last):
                logger.warning(f'Event pool has changed: [{join_names(last)}] -> [{join_names(detected)}], '
                               f'start a new record')
                reset = True
            with self.config.multi_set():
                self.config.EventGacha_DetectedShips = join_names(detected)
                if reset:
                    self.config.EventGacha_PickupShips = join_names(detected)
                    self.config.EventGacha_ObtainedShips = ''
                    self.config.EventGacha_Spent = 0
                elif not self.pickup_ships:
                    self.config.EventGacha_PickupShips = join_names(detected)
        else:
            logger.warning('No rate-up ship can be read from the event pool page')

        if reset or not self.pickup_ships:
            self.pickup_ships = list(detected)
        if reset:
            self.obtained_ships = []
        return reset

    def ship_name_read(self):
        """
        Returns:
            str: Name line of the ship obtained screen.

        Pages:
            in: GET_SHIP
        """
        image = self.device.image
        area = find_ship_name_area(image)
        return NameOcr(area, name='SHIP_NAME').ocr(image)

    def gacha_handle_get_ship(self):
        """
        Read the ship on screen, then skip to the result page like Gacha does.
        The result page lists every ship of the batch and is read in
        gacha_handle_results(). Ships are not clicked through one by one:
        the screen of the next ship replaces this one without a frame in
        between, so a click meant for this ship can close a ship unread.
        """
        if not self.appear(GET_SHIP, offset=(20, 20)):
            self._ship_recorded = ''
            self._ship_name_last = ''
            self._ship_name_timer.clear()
            return False

        self._ship_name_timer.start()
        text = self.ship_name_read()
        # Same reading twice, the name has finished fading in
        stable = bool(normalize_name(text)) and text == self._ship_name_last
        self._ship_name_last = text
        if stable and not same_name(text, self._ship_recorded or ''):
            if self._debug_ship_count < DEBUG_SHIP_IMAGES:
                self._debug_ship_count += 1
                self.debug_save(f'get_ship_{self._debug_ship_count}')
            logger.attr('ShipObtained', text)
            self.ship_record(text)
            self._ship_recorded = text
        if not self._ship_recorded and not self._ship_name_timer.reached():
            return True

        if self._ship_skip_timer.reached():
            self._ship_skip_timer.reset()
            self.device.click(STORY_SKIP)  # Fast forward for multiple orders
        return True

    def results_read(self):
        """
        Returns:
            list[str]: Ship names on the result page of a batch.

        Pages:
            in: BUILD_FINISH_RESULTS, matched just before
        """
        image = self.device.image
        areas = find_result_names(image, title_top=BUILD_FINISH_RESULTS.button[1])
        names = [NameOcr(area, name='RESULT_NAME').ocr(image) for area in areas]
        return [name for name in names if normalize_name(name)]

    def gacha_handle_results(self):
        """
        Read every ship of the batch from the result page before it is closed.
        Notices of the last ships cover the upper row for a few seconds,
        so wait for them to go and for two readings to agree.
        """
        timeout = Timer(8).start()
        last = None
        names = []
        while 1:
            names = self.results_read()
            # Mark at once, whatever is readable now is a ship that was built
            for name in names:
                self.ship_record(name, seen=False)
            if names and names == last and not has_toast(self.device.image):
                break
            if timeout.reached():
                logger.warning('Result page did not settle, use the last reading')
                break
            last = names
            self.device.sleep(0.3)
            self.device.screenshot()
            if not self.appear(BUILD_FINISH_RESULTS, offset=(20, 150)):
                break
        if self._debug_result_count < DEBUG_SHIP_IMAGES:
            self._debug_result_count += 1
            self.debug_save(f'results_{self._debug_result_count}')
        logger.attr('BatchResult', names)
        self.results_seen += names

    """
    Build
    """

    def gacha_build_count(self, pool, count):
        """
        Args:
            pool (str): 'event' or 'wishing_well'
            count (int): Build orders wanted.

        Returns:
            int: Build orders that tickets or cubes and coins are enough for.

        Pages:
            in: page_build, at the pool
        """
        self.build_ticket_count = 0
        if pool == 'event' and self.config.EventGacha_UseTicket:
            if self.appear(BUILD_TICKET_CHECK, offset=(30, 30)):
                self.build_ticket_count = OCR_BUILD_TICKET_COUNT.ocr(self.device.image)
            else:
                logger.info('Build ticket not detected, use cubes and coins')
        if self.build_ticket_count > 0:
            # Tickets and cubes can't be mixed in one submission
            return min(count, self.build_ticket_count)
        return self.gacha_calculate(count, gold_cost=1500, cube_cost=2)

    def gacha_run(self):
        """
        Returns:
            bool: True if nothing is left to do, the rate-up ships are all
                obtained or the budget is spent.

        Pages:
            in: any
            out: page_build
        """
        pool = self.config.EventGacha_Pool
        if pool not in EVENT_GACHA_POOLS:
            logger.warning(f'Unknown pool "{pool}", use event')
            pool = 'event'
        use_drill = self.config.EventGacha_UseDrill
        batch_size = min(max(int(self.config.EventGacha_BatchSize), 1), GACHA_BATCH_LIMIT)
        logger.attr('Pool', pool)
        logger.attr('Budget', self.budget)
        self.record_load()

        self.ui_goto_gacha()
        # Orders left from an earlier run are finished here, their ships count too
        self.gacha_flush_queue()

        checked = False
        # Budget in batches of 1 at most, plus the first check
        for _ in range(self.budget + 2):
            # Coins are not shown in the wishing well, read them before going there
            self.build_coin_count = OCR_COIN.ocr(self.device.image)
            self.build_cube_count = OCR_BUILD_CUBE_COUNT.ocr(self.device.image)
            try:
                actual_pool = self.gacha_goto_pool(pool)
            except ScriptError as e:
                logger.error(e)
                logger.error('Choose the ships of the wishing well in game, then enable Event Gacha again')
                return True
            if actual_pool != pool:
                logger.warning(f'Pool "{pool}" is not open now, nothing is built')
                return False

            if not checked:
                checked = True
                if pool == 'event':
                    self.pickup_update(self.pickup_read())
                    if not self.pickup_ships:
                        logger.error('Rate-up ships are unknown, nothing is built. '
                                     'Type their names in Event Gacha > Rate-up Ships and enable the task again')
                        return True
                elif not self.pickup_ships:
                    logger.info('No rate-up ships given for the wishing well, build until the budget is spent')
                logger.attr('PickupShips', join_names(self.pickup_ships))

            if self.is_all_obtained():
                logger.info(f'All rate-up ships obtained: {join_names(self.pickup_ships)}')
                return True
            remain = self.budget - self.spent
            logger.info(f'Budget: {self.spent}/{self.budget} spent, missing: {join_names(self.pickup_missing())}')
            if remain <= 0:
                if self.budget:
                    logger.info('Budget is spent')
                else:
                    logger.info('Budget is 0, rate-up ships were read and nothing is built')
                return True
            count = self.gacha_build_count(pool, min(batch_size, remain))
            if count <= 0:
                logger.warning('Not enough tickets, cubes or coins to go on')
                return False
            if not self.gacha_prep(count):
                logger.warning('Unable to prepare build orders')
                return False
            self.gacha_submit()
            self.config.EventGacha_Spent = self.spent + count
            logger.info(f'Submitted {count} build orders')

            if not use_drill:
                logger.info('Use Drill is off, the orders are finished and read on the next run')
                return False
            self.gacha_flush_queue()

        logger.warning('Event Gacha did not end within its budget loop')
        return False

    def run(self):
        """
        Pages:
            in: Any page
            out: page_build
        """
        finished = self.gacha_run()
        if self.results_seen:
            logger.info(f'Ships on result pages in this run ({len(self.results_seen)}): '
                        f'{join_names(self.results_seen)}')
        logger.attr('PickupShips', join_names(self.pickup_ships))
        logger.attr('ObtainedShips', join_names(self.obtained_ships))
        logger.attr('Spent', f'{self.spent}/{self.budget}')
        if finished:
            logger.info('Event Gacha finished, task disabled')
            self.config.Scheduler_Enable = False
        self.config.task_delay(server_update=True)
