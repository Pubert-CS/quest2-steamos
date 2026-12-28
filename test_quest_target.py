import unittest

from quest_target import userdata_size, verify_rescue


class TargetTests(unittest.TestCase):
    serial = 'TEST123'
    cmdline = 'androidboot.serialno=TEST123 androidboot.slot_suffix=_a'
    size = 0x1C13A63000
    path = '/sys/devices/platform/soc/1d84000.ufshc/host0/block/sda/sda9'

    def discover(self, size):
        return f'FOUND sda9 {size // 512} 8:9 {self.path}'

    def fastboot(self, value, **overrides):
        variables = {'product': 'hollywood', 'current-slot': 'a', 'unlocked': 'yes',
                     'partition-size:userdata': value, **overrides}

        def run(args, timeout):
            self.assertEqual(args[:-1], ['fastboot', '-s', self.serial, 'getvar'])
            key = args[-1]
            return 0, f'{key}:  {variables[key]}\nFinished. Total time: 0.001s'

        return userdata_size(run, self.serial, 10 << 30)

    def test_multiple_capacities(self):
        for size in (0x1C11263000, self.size, 60 << 30):
            for value in (hex(size), str(size)):
                expected = self.fastboot(value)
                self.assertEqual(verify_rescue(self.serial, self.cmdline, self.discover(size), expected),
                                 ('sda9', '8:9', self.path))

    def test_invalid_fastboot(self):
        for value in ('', '0x0', '0x123g', '1', str(self.size + 1),
                      '0x1234\npartition-size:userdata: 0x5678'):
            with self.assertRaises(ValueError):
                self.fastboot(value)
        for bad in ({'product': 'other'}, {'current-slot': 'b'}, {'unlocked': 'no'}):
            with self.assertRaises(ValueError):
                self.fastboot(hex(self.size), **bad)

    def test_wrong_target(self):
        line = self.discover(self.size)
        for discovery in ('', line + '\n' + line, line.replace('host0', 'usb1'),
                          self.discover(self.size - 512), line.replace('8:9', 'invalid')):
            with self.assertRaises(ValueError):
                verify_rescue(self.serial, self.cmdline, discovery, self.size)
        for cmdline in ('', self.cmdline + ' androidboot.serialno=OTHER',
                        self.cmdline.replace('TEST123', 'TEST1234')):
            with self.assertRaises(ValueError):
                verify_rescue(self.serial, cmdline, line, self.size)
