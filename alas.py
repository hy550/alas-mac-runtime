import os
import re
import threading
import time
from datetime import datetime, timedelta

import inflection
from cached_property import cached_property

from module.base.decorator import del_cached_property
from module.config.config import AzurLaneConfig, TaskEnd
from module.config.deep import deep_get, deep_set
from module.device.env import IS_MACINTOSH
from module.exception import *
from module.logger import logger
from module.notify import handle_notify


class AzurLaneAutoScript:
    stop_event: threading.Event = None

    def __init__(self, config_name='alas'):
        logger.hr('Start', level=0)
        self.config_name = config_name
        # Skip first restart
        self.is_first_task = True
        # Failure count of tasks
        # Key: str, task name, value: int, failure count
        self.failure_record = {}
        self._emulator_login_required = False
        # Used to recycle this worker process once a day during idle
        self.worker_started = datetime.now()

    @cached_property
    def config(self):
        try:
            config = AzurLaneConfig(config_name=self.config_name)
            return config
        except RequestHumanTakeover:
            logger.critical('Request human takeover')
            exit(1)
        except Exception as e:
            logger.exception(e)
            exit(1)

    @cached_property
    def device(self):
        from module.device.device import Device
        for attempt in range(2):
            try:
                return Device(config=self.config)
            except RequestHumanTakeover:
                if attempt == 0 and self.recover_bluestacks_air_connection():
                    continue
                logger.critical('Request human takeover')
                exit(1)
            except Exception as e:
                logger.exception(e)
                exit(1)

    @cached_property
    def checker(self):
        try:
            from module.server_checker import ServerChecker
            checker = ServerChecker(server=self.config.Emulator_ServerName)
            return checker
        except Exception as e:
            logger.exception(e)
            exit(1)

    def run(self, command, skip_first_screenshot=False):
        try:
            if not skip_first_screenshot:
                self.device.screenshot()
            self.__getattribute__(command)()
            return True
        except TaskEnd:
            return True
        except GameNotRunningError as e:
            logger.warning(e)
            self.config.task_call('Restart')
            return False
        except (GameStuckError, GameTooManyClickError) as e:
            logger.error(e)
            self.save_error_log()
            if self.recover_bluestacks_air():
                return False
            logger.warning(f'Game stuck, {self.device.package} will be restarted in 10 seconds')
            logger.warning('If you are playing by hand, please stop Alas')
            self.config.task_call('Restart')
            self.device.sleep(10)
            return False
        except GameBugError as e:
            logger.warning(e)
            self.save_error_log()
            if self.recover_bluestacks_air():
                return False
            logger.warning('An error has occurred in Azur Lane game client, Alas is unable to handle')
            logger.warning(f'Restarting {self.device.package} to fix it')
            self.config.task_call('Restart')
            self.device.sleep(10)
            return False
        except GamePageUnknownError:
            logger.info('Game server may be under maintenance or network may be broken, check server status now')
            self.checker.check_now()
            if self.checker.is_available():
                if IS_MACINTOSH and self.config.Error_HandleError:
                    # After emulator/WindowServer recovery the game is often still on its
                    # splash or login screen; restart it. Repeats stop at the 3-failure limit.
                    logger.error('Game page unknown')
                    self.save_error_log()
                    logger.warning(f'Game page unknown, {self.device.package} will be restarted in 10 seconds')
                    self.config.task_call('Restart')
                    self.device.sleep(10)
                    return False
                logger.critical('Game page unknown')
                self.save_error_log()
                handle_notify(
                    self.config.Error_OnePushConfig,
                    title=f"Alas <{self.config_name}> crashed",
                    content=f"<{self.config_name}> GamePageUnknownError",
                )
                exit(1)
            else:
                self.checker.wait_until_available()
                return False
        except ScriptError as e:
            logger.exception(e)
            logger.critical('This is likely to be a mistake of developers, but sometimes just random issues')
            handle_notify(
                self.config.Error_OnePushConfig,
                title=f"Alas <{self.config_name}> crashed",
                content=f"<{self.config_name}> ScriptError",
            )
            exit(1)
        except RequestHumanTakeover:
            if self.recover_bluestacks_air_connection():
                self.config.task_call('Restart')
                return False
            logger.critical('Request human takeover')
            handle_notify(
                self.config.Error_OnePushConfig,
                title=f"Alas <{self.config_name}> crashed",
                content=f"<{self.config_name}> RequestHumanTakeover",
            )
            exit(1)
        except Exception as e:
            logger.exception(e)
            self.save_error_log()
            if isinstance(e, MapDetectionError) and self.recover_bluestacks_air():
                return False
            handle_notify(
                self.config.Error_OnePushConfig,
                title=f"Alas <{self.config_name}> crashed",
                content=f"<{self.config_name}> Exception occured",
            )
            exit(1)

    def recover_bluestacks_air_connection(self):
        """Recover a supported offline macOS emulator, including during Device init."""
        if not IS_MACINTOSH or not self.config.Error_HandleError:
            return False
        from module.device.connection_attr import ConnectionAttr
        from module.device.platform.bluestacks_air import recover_disconnected_bluestacks_air
        connection = object.__new__(ConnectionAttr)
        serial = ConnectionAttr.revise_serial(str(self.config.Emulator_Serial))
        if self.uses_mumu_lifecycle():
            import subprocess
            from module.device.platform.mumu_pro import current_mumu_serial, is_mumu_pro_serial
            self.check_stop_event()
            previous_serial = serial
            try:
                serial = current_mumu_serial(serial)
                if not is_mumu_pro_serial(serial):
                    return False
            except (OSError, ValueError, KeyError, TypeError) as error:
                logger.warning(f'Cannot identify MuMu instance for recovery: {error}')
                return False
            try:
                state = subprocess.run(
                    [connection.adb_binary, '-s', serial, 'get-state'],
                    capture_output=True, text=True, check=False, timeout=5)
                if (state.returncode == 0 and state.stdout.strip() == 'device'
                        and serial == previous_serial):
                    return False
            except (OSError, subprocess.SubprocessError) as error:
                logger.warning(f'MuMu connection check failed: {getattr(error, "stderr", None) or error}')
            logger.warning('MuMu Android disconnected; waiting for emulator recovery')
            try:
                self.ensure_emulator_for_task()
            except RequestHumanTakeover:
                return False
            device = self.__dict__.get('device')
            if device is not None:
                device.release_resource()
                del_cached_property(self, 'device')
            self.is_first_task = False
            return True
        if not recover_disconnected_bluestacks_air(
                connection.adb_binary, serial, self.config.Emulator_PackageName):
            return False
        device = self.__dict__.get('device')
        if device is not None:
            device.release_resource()
            del_cached_property(self, 'device')
        return True

    def recover_bluestacks_air(self):
        """Recover supported game errors; task failure counts remain unchanged."""
        if not IS_MACINTOSH or not self.config.Error_HandleError:
            return False
        device = self.device
        if not device.is_bluestacks_air:
            return False

        from module.device.platform.bluestacks_air import restart_bluestacks_air
        if not restart_bluestacks_air(device.adb_binary, device.serial, device.package):
            logger.critical('BlueStacks Air recovery failed; request human takeover')
            exit(1)
        device.release_resource()
        del_cached_property(self, 'device')
        self.config.task_call('Restart')
        return True

    def save_error_log(self):
        """
        Save last 60 screenshots in ./log/error/<timestamp>
        Save logs to ./log/error/<timestamp>/log.txt
        """
        from module.base.utils import save_image
        from module.handler.sensitive_info import (handle_sensitive_image,
                                                   handle_sensitive_logs)
        if self.config.Error_SaveError:
            if not os.path.exists('./log/error'):
                os.mkdir('./log/error')
            folder = f'./log/error/{int(time.time() * 1000)}'
            logger.warning(f'Saving error: {folder}')
            os.mkdir(folder)
            for data in self.device.screenshot_deque:
                image_time = datetime.strftime(data['time'], '%Y-%m-%d_%H-%M-%S-%f')
                image = handle_sensitive_image(data['image'])
                save_image(image, f'{folder}/{image_time}.png')
            with open(logger.log_file, 'r', encoding='utf-8') as f:
                lines = f.readlines()
                start = 0
                for index, line in enumerate(lines):
                    line = line.strip(' \r\t\n')
                    if re.match('^═{15,}$', line):
                        start = index
                lines = lines[start - 2:]
                lines = handle_sensitive_logs(lines)
            with open(f'{folder}/log.txt', 'w', encoding='utf-8') as f:
                f.writelines(lines)

    def restart(self):
        from module.handler.login import LoginHandler
        LoginHandler(self.config, device=self.device).app_restart()

    def start(self):
        from module.handler.login import LoginHandler
        LoginHandler(self.config, device=self.device).app_start()

    def goto_main(self):
        from module.handler.login import LoginHandler
        from module.ui.ui import UI
        if self.device.app_is_running():
            logger.info('App is already running, goto main page')
            UI(self.config, device=self.device).ui_goto_main()
        else:
            logger.info('App is not running, start app and goto main page')
            LoginHandler(self.config, device=self.device).app_start()
            UI(self.config, device=self.device).ui_goto_main()

    def research(self):
        from module.research.research import RewardResearch
        RewardResearch(config=self.config, device=self.device).run()

    def commission(self):
        from module.commission.commission import RewardCommission
        RewardCommission(config=self.config, device=self.device).run()

    def tactical(self):
        from module.tactical.tactical_class import RewardTacticalClass
        RewardTacticalClass(config=self.config, device=self.device).run()

    def dorm(self):
        from module.dorm.dorm import RewardDorm
        RewardDorm(config=self.config, device=self.device).run()

    def meowfficer(self):
        from module.meowfficer.meowfficer import RewardMeowfficer
        RewardMeowfficer(config=self.config, device=self.device).run()

    def guild(self):
        from module.guild.guild_reward import RewardGuild
        RewardGuild(config=self.config, device=self.device).run()

    def reward(self):
        from module.reward.reward import Reward
        Reward(config=self.config, device=self.device).run()

    def awaken(self):
        from module.awaken.awaken import Awaken
        Awaken(config=self.config, device=self.device).run()

    def shop_frequent(self):
        from module.shop.shop_reward import RewardShop
        RewardShop(config=self.config, device=self.device).run_frequent()

    def shop_once(self):
        from module.shop.shop_reward import RewardShop
        RewardShop(config=self.config, device=self.device).run_once()

    def event_shop(self):
        from module.shop_event.shop_event import EventShop
        EventShop(config=self.config, device=self.device).run()

    def shipyard(self):
        from module.shipyard.shipyard_reward import RewardShipyard
        RewardShipyard(config=self.config, device=self.device).run()

    def gacha(self):
        from module.gacha.gacha_reward import RewardGacha
        RewardGacha(config=self.config, device=self.device).run()

    def event_gacha(self):
        from module.gacha.event_gacha import EventGacha
        EventGacha(config=self.config, device=self.device).run()

    def freebies(self):
        from module.freebies.freebies import Freebies
        Freebies(config=self.config, device=self.device).run()

    def minigame(self):
        from module.minigame.minigame import Minigame
        Minigame(config=self.config, device=self.device).run()

    def private_quarters(self):
        from module.private_quarters.private_quarters import PrivateQuarters
        PrivateQuarters(config=self.config, device=self.device).run()

    def daily(self):
        from module.daily.daily import Daily
        Daily(config=self.config, device=self.device).run()

    def hard(self):
        from module.hard.hard import CampaignHard
        CampaignHard(config=self.config, device=self.device).run()

    def exercise(self):
        from module.exercise.exercise import Exercise
        Exercise(config=self.config, device=self.device).run()

    def sos(self):
        from module.sos.sos import CampaignSos
        CampaignSos(config=self.config, device=self.device).run()

    def war_archives(self):
        from module.war_archives.war_archives import CampaignWarArchives
        CampaignWarArchives(config=self.config, device=self.device).run(
            name=self.config.Campaign_Name, folder=self.config.Campaign_Event, mode=self.config.Campaign_Mode)

    def raid_daily(self):
        from module.raid.daily import RaidDaily
        RaidDaily(config=self.config, device=self.device).run()

    def event_a(self):
        from module.event.campaign_abcd import CampaignABCD
        CampaignABCD(config=self.config, device=self.device).run()

    def event_b(self):
        from module.event.campaign_abcd import CampaignABCD
        CampaignABCD(config=self.config, device=self.device).run()

    def event_c(self):
        from module.event.campaign_abcd import CampaignABCD
        CampaignABCD(config=self.config, device=self.device).run()

    def event_d(self):
        from module.event.campaign_abcd import CampaignABCD
        CampaignABCD(config=self.config, device=self.device).run()

    def event_sp(self):
        from module.event.campaign_sp import CampaignSP
        CampaignSP(config=self.config, device=self.device).run()

    def maritime_escort(self):
        from module.event.maritime_escort import MaritimeEscort
        MaritimeEscort(config=self.config, device=self.device).run()

    def opsi_ash_assist(self):
        from module.os_ash.meta import AshBeaconAssist
        AshBeaconAssist(config=self.config, device=self.device).run()

    def opsi_ash_beacon(self):
        from module.os_ash.meta import OpsiAshBeacon
        OpsiAshBeacon(config=self.config, device=self.device).run()

    def opsi_explore(self):
        from module.campaign.os_run import OSCampaignRun
        OSCampaignRun(config=self.config, device=self.device).opsi_explore()

    def opsi_shop(self):
        from module.campaign.os_run import OSCampaignRun
        OSCampaignRun(config=self.config, device=self.device).opsi_shop()

    def opsi_voucher(self):
        from module.campaign.os_run import OSCampaignRun
        OSCampaignRun(config=self.config, device=self.device).opsi_voucher()

    def opsi_daily(self):
        from module.campaign.os_run import OSCampaignRun
        OSCampaignRun(config=self.config, device=self.device).opsi_daily()

    def opsi_obscure(self):
        from module.campaign.os_run import OSCampaignRun
        OSCampaignRun(config=self.config, device=self.device).opsi_obscure()

    def opsi_month_boss(self):
        from module.campaign.os_run import OSCampaignRun
        OSCampaignRun(config=self.config, device=self.device).opsi_month_boss()

    def opsi_abyssal(self):
        from module.campaign.os_run import OSCampaignRun
        OSCampaignRun(config=self.config, device=self.device).opsi_abyssal()

    def opsi_archive(self):
        from module.campaign.os_run import OSCampaignRun
        OSCampaignRun(config=self.config, device=self.device).opsi_archive()

    def opsi_stronghold(self):
        from module.campaign.os_run import OSCampaignRun
        OSCampaignRun(config=self.config, device=self.device).opsi_stronghold()

    def opsi_meowfficer_farming(self):
        from module.campaign.os_run import OSCampaignRun
        OSCampaignRun(config=self.config, device=self.device).opsi_meowfficer_farming()

    def opsi_hazard1_leveling(self):
        from module.campaign.os_run import OSCampaignRun
        OSCampaignRun(config=self.config, device=self.device).opsi_hazard1_leveling()

    def opsi_cross_month(self):
        from module.campaign.os_run import OSCampaignRun
        OSCampaignRun(config=self.config, device=self.device).opsi_cross_month()

    def main(self):
        from module.campaign.run import CampaignRun
        CampaignRun(config=self.config, device=self.device).run(
            name=self.config.Campaign_Name, folder=self.config.Campaign_Event, mode=self.config.Campaign_Mode)

    def main2(self):
        from module.campaign.run import CampaignRun
        CampaignRun(config=self.config, device=self.device).run(
            name=self.config.Campaign_Name, folder=self.config.Campaign_Event, mode=self.config.Campaign_Mode)

    def main3(self):
        from module.campaign.run import CampaignRun
        CampaignRun(config=self.config, device=self.device).run(
            name=self.config.Campaign_Name, folder=self.config.Campaign_Event, mode=self.config.Campaign_Mode)

    def event(self):
        from module.campaign.run import CampaignRun
        CampaignRun(config=self.config, device=self.device).run(
            name=self.config.Campaign_Name, folder=self.config.Campaign_Event, mode=self.config.Campaign_Mode)

    def event2(self):
        from module.campaign.run import CampaignRun
        CampaignRun(config=self.config, device=self.device).run(
            name=self.config.Campaign_Name, folder=self.config.Campaign_Event, mode=self.config.Campaign_Mode)

    def raid(self):
        from module.raid.run import RaidRun
        RaidRun(config=self.config, device=self.device).run()

    def hospital(self):
        from module.event_hospital.hospital import Hospital
        Hospital(config=self.config, device=self.device).run()

    def coalition(self):
        from module.coalition.coalition import Coalition
        Coalition(config=self.config, device=self.device).run()

    def coalition_sp(self):
        from module.coalition.coalition_sp import CoalitionSP
        CoalitionSP(config=self.config, device=self.device).run()

    def c72_mystery_farming(self):
        from module.campaign.run import CampaignRun
        CampaignRun(config=self.config, device=self.device).run(
            name=self.config.Campaign_Name, folder=self.config.Campaign_Event, mode=self.config.Campaign_Mode)

    def c122_medium_leveling(self):
        from module.campaign.run import CampaignRun
        CampaignRun(config=self.config, device=self.device).run(
            name=self.config.Campaign_Name, folder=self.config.Campaign_Event, mode=self.config.Campaign_Mode)

    def c124_large_leveling(self):
        from module.campaign.run import CampaignRun
        CampaignRun(config=self.config, device=self.device).run(
            name=self.config.Campaign_Name, folder=self.config.Campaign_Event, mode=self.config.Campaign_Mode)

    def gems_farming(self):
        from module.campaign.gems_farming import GemsFarming
        GemsFarming(config=self.config, device=self.device).run(
            name=self.config.Campaign_Name, folder=self.config.Campaign_Event, mode=self.config.Campaign_Mode)

    def island_production(self):
        from module.island.production import IslandProduction
        IslandProduction(config=self.config, device=self.device).run()

    def island_order(self):
        from module.island.order import IslandOrder
        IslandOrder(config=self.config, device=self.device).run()

    def island_transport(self):
        from module.island.transport import IslandTransport
        IslandTransport(config=self.config, device=self.device).run()

    def island_freebie(self):
        from module.island.freebie import IslandFreebie
        IslandFreebie(config=self.config, device=self.device).run()

    def island_collect(self):
        from module.island.collect import IslandCollect
        IslandCollect(config=self.config, device=self.device).run()

    def island_season_task(self):
        from module.island.season_task import IslandSeasonTask
        IslandSeasonTask(config=self.config, device=self.device).run()

    def island_business(self):
        from module.island.business import IslandBusiness
        IslandBusiness(config=self.config, device=self.device).run()

    def daemon(self):
        from module.daemon.daemon import AzurLaneDaemon
        AzurLaneDaemon(config=self.config, device=self.device, task="Daemon").run()

    def opsi_daemon(self):
        from module.daemon.os_daemon import AzurLaneDaemon
        AzurLaneDaemon(config=self.config, device=self.device, task="OpsiDaemon").run()

    def event_story(self):
        from module.eventstory.eventstory import EventStory
        EventStory(config=self.config, device=self.device, task="EventStory").run()

    def island_production_planner(self):
        from module.island_handler.production_planner import IslandProductionPlanner
        IslandProductionPlanner(config=self.config, device=self.device, task="IslandProductionPlanner").run()

    def azur_lane_uncensored(self):
        from module.daemon.uncensored import AzurLaneUncensored
        AzurLaneUncensored(config=self.config, device=self.device, task="AzurLaneUncensored").run()

    def benchmark(self):
        from module.daemon.benchmark import run_benchmark
        run_benchmark(config=self.config)

    def game_manager(self):
        from module.daemon.game_manager import GameManager
        GameManager(config=self.config, device=self.device, task="GameManager").run()

    def wait_until(self, future, watch_started=False, idle_restart=False):
        """
        Wait until a specific time.

        Args:
            future (datetime):
            watch_started (bool): Preserve a watcher started before emulator shutdown.
            idle_restart (bool): Emulator is closed, allow recycling this worker process.

        Returns:
            bool: True if wait finished, False if config changed.
        """
        future = future + timedelta(seconds=1)
        if IS_MACINTOSH:
            # Idle is a safe moment to restart a worker orphaned by a WindowServer crash.
            from module.device.platform.mac_awake import recover_if_session_ended
            recover_if_session_ended()
        if not watch_started:
            self.config.start_watching()
        while 1:
            if datetime.now() > future:
                return True
            if self.stop_event is not None:
                if self.stop_event.is_set():
                    logger.info("Update event detected")
                    logger.info(f"[{self.config_name}] exited. Reason: Update")
                    exit(0)
            if idle_restart:
                self.check_worker_restart()

            time.sleep(5)

            if self.config.should_reload():
                return False

    def check_worker_restart(self):
        from module.base.worker_restart import WorkerRestart, should_restart_worker
        started = getattr(self, 'worker_started', None)
        if started is not None and should_restart_worker(started):
            logger.info(f'[{self.config_name}] exited. Reason: Restart')
            raise WorkerRestart

    def check_stop_event(self):
        if self.stop_event is not None and self.stop_event.is_set():
            logger.info(f'[{self.config_name}] exited. Reason: Update')
            raise SystemExit(0)

    def uses_mumu_lifecycle(self):
        return IS_MACINTOSH and getattr(self.config, 'EmulatorInfo_Emulator', 'auto') == 'MuMuPlayer'

    def emulator_lifecycle_enabled(self):
        """Validate the host instance before allowing automatic launch or quit."""
        if self.config.Optimization_WhenTaskQueueEmpty != 'close_emulator':
            return False
        from module.device.connection_attr import ConnectionAttr
        from module.device.platform.bluestacks_air import is_bluestacks_air_serial
        serial = ConnectionAttr.revise_serial(str(self.config.Emulator_Serial))
        from module.device.platform.mumu_pro import is_mumu_pro_serial
        if self.uses_mumu_lifecycle():
            from module.device.platform.mumu_pro import current_mumu_serial
            try:
                serial = current_mumu_serial(serial)
            except (OSError, ValueError, KeyError):
                raise RequestHumanTakeover
        valid = is_mumu_pro_serial(serial) if self.uses_mumu_lifecycle() else is_bluestacks_air_serial(serial)
        if not IS_MACINTOSH or not valid:
            logger.critical('Quit Emulator requires a supported macOS emulator and its single configured instance')
            raise RequestHumanTakeover
        return True

    def close_emulator_during_wait(self):
        """Quit without creating a Device (which would connect to the emulator)."""
        from module.device.platform.bluestacks_air import stop_bluestacks_air
        device = self.__dict__.get('device')
        if device is not None:
            device.release_during_wait()
            device.release_resource()
            del_cached_property(self, 'device')
        stop = stop_bluestacks_air
        if self.uses_mumu_lifecycle():
            from module.device.platform.mumu_pro import stop_mumu_pro
            stop = stop_mumu_pro
        if not stop():
            logger.critical('Emulator could not be stopped; request human takeover')
            raise RequestHumanTakeover
        self._emulator_login_required = True

    def ensure_emulator_for_task(self):
        """Wait for Android before connecting; return whether game login is needed."""
        from module.device.connection_attr import ConnectionAttr
        from module.device.platform.bluestacks_air import ensure_bluestacks_air_running
        connection = object.__new__(ConnectionAttr)
        serial = ConnectionAttr.revise_serial(str(self.config.Emulator_Serial))
        self.check_stop_event()
        ensure = ensure_bluestacks_air_running
        if self.uses_mumu_lifecycle():
            from module.device.platform.mumu_pro import ensure_mumu_pro_running
            ensure = ensure_mumu_pro_running
        ready, started = ensure(
            connection.adb_binary, serial, self.config.Emulator_PackageName,
            stop_event=self.stop_event)
        self.check_stop_event()
        if not ready:
            logger.critical('Emulator did not become ready; request human takeover')
            raise RequestHumanTakeover
        serial_changed = False
        if self.uses_mumu_lifecycle():
            from module.device.platform.mumu_pro import current_mumu_serial
            active_serial = current_mumu_serial(serial)
            serial_changed = active_serial != self.config.Emulator_Serial
            if serial_changed:
                self.config.Emulator_Serial = active_serial
                logger.info(f'MuMu current Android address: {active_serial}')
        if started or serial_changed:
            device = self.__dict__.get('device')
            if device is not None:
                device.release_resource()
                del_cached_property(self, 'device')
        login_required = started or self._emulator_login_required
        if login_required:
            self.is_first_task = False
            self._emulator_login_required = False
        return login_required

    def get_next_task(self):
        """
        Returns:
            str: Name of the next task.
        """
        while 1:
            self.check_stop_event()
            manage_emulator = self.emulator_lifecycle_enabled()
            task = self.config.get_next(allow_empty=True) if manage_emulator else self.config.get_next()
            if task is None:
                from module.base.resource import release_resources
                self.config.start_watching()
                self.close_emulator_during_wait()
                release_resources()
                # Keep the scheduler alive with no enabled tasks. The existing
                # watcher notices configuration edits and stop requests.
                self.wait_until(datetime.now() + timedelta(seconds=60), watch_started=True, idle_restart=True)
                del_cached_property(self, 'config')
                continue
            self.config.task = task
            self.config.bind(task)

            from module.base.resource import release_resources
            if self.config.task.command != 'Alas':
                release_resources(next_task=task.command)

            if task.next_run > datetime.now():
                logger.info(f'Wait until {task.next_run} for task `{task.command}`')
                self.is_first_task = False
                method = self.config.Optimization_WhenTaskQueueEmpty
                if method == 'close_emulator':
                    logger.info('Quit emulator during wait')
                    self.config.start_watching()
                    self.close_emulator_during_wait()
                    release_resources()
                    self.wait_until(task.next_run, watch_started=True, idle_restart=True)
                    # Re-read the queue before starting anything: tasks may
                    # have been disabled or rescheduled during the wait.
                    del_cached_property(self, 'config')
                    continue
                elif method == 'close_game':
                    logger.info('Close game during wait')
                    self.device.app_stop()
                    release_resources()
                    self.device.release_during_wait()
                    if not self.wait_until(task.next_run):
                        del_cached_property(self, 'config')
                        continue
                    if task.command != 'Restart':
                        self.config.task_call('Restart')
                        del_cached_property(self, 'config')
                        continue
                elif method == 'goto_main':
                    logger.info('Goto main page during wait')
                    self.run('goto_main')
                    release_resources()
                    self.device.release_during_wait()
                    if not self.wait_until(task.next_run):
                        del_cached_property(self, 'config')
                        continue
                elif method == 'stay_there':
                    logger.info('Stay there during wait')
                    release_resources()
                    self.device.release_during_wait()
                    if not self.wait_until(task.next_run):
                        del_cached_property(self, 'config')
                        continue
                else:
                    logger.warning(f'Invalid Optimization_WhenTaskQueueEmpty: {method}, fallback to stay_there')
                    release_resources()
                    self.device.release_during_wait()
                    if not self.wait_until(task.next_run):
                        del_cached_property(self, 'config')
                        continue
            if manage_emulator and self.ensure_emulator_for_task():
                if task.command != 'Restart':
                    self.config.task_call('Restart')
                    del_cached_property(self, 'config')
                    continue
            self.check_stop_event()
            break

        AzurLaneConfig.is_hoarding_task = False
        return task.command

    def loop(self):
        if IS_MACINTOSH:
            from contextlib import ExitStack
            from module.device.platform.mac_awake import keep_awake
            with ExitStack() as stack:
                stack.enter_context(keep_awake())
                if self.uses_mumu_lifecycle():
                    from module.device.platform.mumu_pro import keep_emulator_minimized
                    stack.enter_context(keep_emulator_minimized(enabled=self.minimize_emulator_enabled))
                return self._scheduler_loop()
        return self._scheduler_loop()

    def minimize_emulator_enabled(self):
        """Read by the minimizer thread; never builds a config, only reads the cached one."""
        config = self.__dict__.get('config')
        if config is not None:
            self._minimize_emulator = bool(getattr(config, 'Optimization_MinimizeEmulatorWindow', True))
        return getattr(self, '_minimize_emulator', True)

    def _scheduler_loop(self):
        logger.set_file_logger(self.config_name)
        logger.info(f'Start scheduler loop: {self.config_name}')

        while 1:
            # Check update event from GUI
            if self.stop_event is not None:
                if self.stop_event.is_set():
                    logger.info("Update event detected")
                    logger.info(f"Alas [{self.config_name}] exited.")
                    break
            # Check game server maintenance
            self.checker.wait_until_available()
            if self.checker.is_recovered():
                # There is an accidental bug hard to reproduce
                # Sometimes, config won't be updated due to blocking
                # even though it has been changed
                # So update it once recovered
                del_cached_property(self, 'config')
                logger.info('Server or network is recovered. Restart game client')
                self.config.task_call('Restart')
            # Get task
            task = self.get_next_task()
            # Init device and change server
            _ = self.device
            self.device.config = self.config
            # Skip first restart
            if self.is_first_task and task == 'Restart':
                logger.info('Skip task `Restart` at scheduler start')
                self.config.task_delay(server_update=True)
                del_cached_property(self, 'config')
                continue

            # Run
            logger.info(f'Scheduler: Start task `{task}`')
            self.device.stuck_record_clear()
            self.device.click_record_clear()
            logger.hr(task, level=0)
            success = self.run(inflection.underscore(task))
            logger.info(f'Scheduler: End task `{task}`')
            self.is_first_task = False

            # Check failures
            failed = deep_get(self.failure_record, keys=task, default=0)
            failed = 0 if success else failed + 1
            deep_set(self.failure_record, keys=task, value=failed)
            if failed >= 3:
                logger.critical(f"Task `{task}` failed 3 or more times.")
                logger.critical("Possible reason #1: You haven't used it correctly. "
                                "Please read the help text of the options.")
                logger.critical("Possible reason #2: There is a problem with this task. "
                                "Please contact developers or try to fix it yourself.")
                logger.critical('Request human takeover')
                handle_notify(
                    self.config.Error_OnePushConfig,
                    title=f"Alas <{self.config_name}> crashed",
                    content=f"<{self.config_name}> RequestHumanTakeover\nTask `{task}` failed 3 or more times.",
                )
                exit(1)

            if success:
                del_cached_property(self, 'config')
                continue
            elif self.config.Error_HandleError:
                # self.config.task_delay(success=False)
                del_cached_property(self, 'config')
                self.checker.check_now()
                continue
            else:
                break


if __name__ == '__main__':
    alas = AzurLaneAutoScript()
    alas.loop()
