"""October 2026 Tempesta support; no emulator interaction."""
import ast
import importlib
import unittest
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[2]
EVENT = 'event_20261022_cn'


class EventSupportTests(unittest.TestCase):
    def test_recorded_t4_frame_detects_the_new_special_enemies(self):
        import numpy as np
        from PIL import Image
        from module.config.config import AzurLaneConfig
        from module.map_detection.view import View
        module = importlib.import_module('campaign.' + EVENT + '.t4')
        config = AzurLaneConfig('template').merge(module.Config())
        frame = Path(__file__).parent / 'fixtures' / 'event_20261022_t4.png'
        view = View(config)
        view.load(np.array(Image.open(frame).convert('RGB')))
        view.predict()
        self.assertEqual(len(view.select(is_siren=True)), 2)
        self.assertGreaterEqual(len(view.select(is_fleet=True)), 1)

    def test_sp_enemies_do_not_move(self):
        # chapter_template[2070041] has is_ai=0, unlike the six T stages.
        module = importlib.import_module('campaign.' + EVENT + '.sp')
        self.assertFalse(module.Config.MAP_HAS_MOVABLE_ENEMY)
        self.assertTrue(module.Config.MAP_IS_ONE_TIME_STAGE)

    def test_stage_names_resolve_to_available_maps(self):
        # Exercise the actual resolver without importing the device/OCR stack.
        source = ast.parse((ROOT / 'module/campaign/run.py').read_text())
        cls = next(n for n in source.body if isinstance(n, ast.ClassDef) and n.name == 'CampaignRun')
        method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == 'handle_stage_name')
        namespace = {'to_map_file_name': lambda name: name.lower()}
        exec(compile(ast.Module(body=[method], type_ignores=[]), '<stage-resolver>', 'exec'), namespace)
        runner = SimpleNamespace(config=SimpleNamespace(task=SimpleNamespace(command='Event'), STAGE_LOOP_ALIAS={}))
        for requested, expected in [('T1', 't1'), ('T6', 't6'), ('SP', 'sp'), ('SP1', 't1'), ('A1', 't1'), ('D3', 't6'), ('EX', 'extra'), ('EXTRA', 'extra')]:
            with self.subTest(requested=requested):
                self.assertEqual(namespace['handle_stage_name'](runner, requested, EVENT), (expected, EVENT))

    def test_all_combat_maps_load_and_have_reachable_spawn_and_boss_cells(self):
        for stage in ['t1', 't2', 't3', 't4', 't5', 't6', 'sp', 'extra']:
            with self.subTest(stage=stage):
                module = importlib.import_module('campaign.' + EVENT + '.' + stage)
                grid = module.MAP
                tokens = grid.map_data.split()
                self.assertIn('SP', tokens)
                self.assertIn('MB', tokens)
                self.assertEqual(len(tokens), (grid.shape[0] + 1) * (grid.shape[1] + 1))
                self.assertTrue(any(row.get('boss') for row in grid.spawn_data))
                self.assertTrue(module.Config.MAP_CHAPTER_SWITCH_20241219)
                self.assertIs(module.Campaign.MAP, grid)
                # A transposed grid or an isolated island must not strand either fleet.
                cells = dict(grid._parse_text(grid.map_data))
                for spawn, value in cells.items():
                    if value != 'SP':
                        continue
                    seen = {spawn}
                    pending = [spawn]
                    while pending:
                        x, y = pending.pop()
                        for cell in [(x-1, y), (x+1, y), (x, y-1), (x, y+1)]:
                            if cell not in seen and cells.get(cell, '++') != '++':
                                seen.add(cell)
                                pending.append(cell)
                    self.assertTrue(any(cells[cell] == 'MB' for cell in seen))

    def test_chinese_event_option_is_registered(self):
        import json
        args = json.loads((ROOT / 'module/config/argument/args.json').read_text())
        for task in ['Event', 'Event2', 'EventA', 'EventB', 'EventC', 'EventD', 'EventSp']:
            self.assertIn(EVENT, args[task]['Campaign']['Event']['option_cn'])


if __name__ == '__main__':
    unittest.main()
