#!/usr/bin/env python3
"""Exercise the APK launcher without a headset or Android container."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from q2apps import apk


class Launcher(unittest.TestCase):
    def test_abi(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'test.apk'
            with zipfile.ZipFile(path, 'w') as z:
                z.writestr('AndroidManifest.xml', b'')
                z.writestr('lib/x86/libmain.so', b'')
            with self.assertRaises(ValueError):
                apk.inspect_apk(path)
            with zipfile.ZipFile(path, 'a') as z:
                z.writestr('lib/arm64-v8a/libmain.so', b'')
            apk.inspect_apk(path)

    def run_game(self, name='lepton-dev'):
        apk.launch(name, Path('game with spaces.apk'), 'com.SoloDev.Ok/com.unity3d.player.UnityPlayerActivity')

    @patch.object(apk, 'podman')
    def test_no_container_or_wrong_session(self, call):
        call.return_value = 'other\nlepton-game'
        with self.assertRaises(ValueError):
            self.run_game()
        call.assert_called_once_with('ps', '--format', '{{.Names}}')

    @patch.object(apk, 'podman')
    def test_booting(self, call):
        call.side_effect = ['lepton-dev', '0']
        with self.assertRaises(RuntimeError):
            self.run_game()
        self.assertEqual(call.call_count, 2)

    @patch.object(apk, 'podman')
    def test_failed_install_cleans_up_without_launching(self, call):
        call.side_effect = ['lepton-dev', '1', '', '', 'Failure', '']
        with self.assertRaises(RuntimeError):
            self.run_game()
        self.assertEqual(call.call_args.args[2], '/system/bin/rm')

    @patch.object(apk, 'podman')
    def test_launch(self, call):
        call.side_effect = ['lepton-dev', '1', '', '', 'Success', '', 'Status: ok']
        self.run_game()
        calls = [c.args for c in call.call_args_list]
        self.assertEqual(calls[2][-1], 'lepton-dev:' + calls[4][-1])
        self.assertEqual(calls[4][-1], calls[5][-1])
        self.assertEqual(calls[-1][2:6], ('/system/bin/am', 'start', '-W', '-n'))


if __name__ == '__main__':
    unittest.main()
