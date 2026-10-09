"""Idle policy schema tests do not start or stop an emulator."""
import json
import unittest
from pathlib import Path

from module.config.config_generated import GeneratedConfig
from module.config.config_updater import ConfigGenerator, ConfigUpdater
from module.config.utils import LANGUAGES


ROOT = Path(__file__).resolve().parents[2]


def read_json(relative_path):
    return json.loads((ROOT / relative_path).read_text(encoding='utf-8'))


class EmulatorIdleSettingTest(unittest.TestCase):
    def test_source_generates_the_runtime_choice_without_changing_default(self):
        generated = ConfigGenerator().args['Alas']['Optimization']['WhenTaskQueueEmpty']
        runtime = read_json('module/config/argument/args.json')['Alas']['Optimization']['WhenTaskQueueEmpty']
        self.assertEqual(generated, runtime)
        self.assertIn('close_emulator', runtime['option'])
        self.assertEqual(runtime['value'], 'goto_main')
        self.assertEqual(GeneratedConfig.Optimization_WhenTaskQueueEmpty, 'goto_main')
        template = read_json('config/template.json')
        self.assertEqual(template['Alas']['Optimization']['WhenTaskQueueEmpty'], 'goto_main')

    def test_saved_choice_survives_normalization(self):
        updater = ConfigUpdater()
        updater.args = read_json('module/config/argument/args.json')
        for choice in ('stay_there', 'goto_main', 'close_game', 'close_emulator'):
            with self.subTest(choice=choice):
                old = {'Alas': {'Optimization': {'WhenTaskQueueEmpty': choice}}}
                new = updater.config_update(old)
                self.assertEqual(new['Alas']['Optimization']['WhenTaskQueueEmpty'], choice)
                self.assertEqual(old['Alas']['Optimization']['WhenTaskQueueEmpty'], choice)

    def test_invalid_choice_and_template_keep_the_existing_default(self):
        updater = ConfigUpdater()
        updater.args = read_json('module/config/argument/args.json')
        invalid = {'Alas': {'Optimization': {'WhenTaskQueueEmpty': 'unsupported'}}}
        normalized = updater.config_update(invalid)
        self.assertEqual(normalized['Alas']['Optimization']['WhenTaskQueueEmpty'], 'goto_main')
        selected = {'Alas': {'Optimization': {'WhenTaskQueueEmpty': 'close_emulator'}}}
        template = updater.config_update(selected, is_template=True)
        self.assertEqual(template['Alas']['Optimization']['WhenTaskQueueEmpty'], 'goto_main')

    def test_all_locales_explain_supported_emulator_and_keep_alas_running(self):
        for language in LANGUAGES:
            with self.subTest(language=language):
                entry = read_json('module/config/i18n/{}.json'.format(language))['Optimization']['WhenTaskQueueEmpty']
                self.assertTrue(entry.get('close_emulator'))
                self.assertNotEqual(entry['close_emulator'], 'close_emulator')
                for required in ('BlueStacks Air', 'macOS', 'ALAS'):
                    self.assertIn(required, entry['help'])
                if language == 'en-US':
                    self.assertEqual(entry['close_emulator'], 'Quit Emulator')


if __name__ == '__main__':
    unittest.main()
