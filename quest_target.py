"""Read-only target checks shared by the Quest 2 RAM installer and its tests."""
import re


def fastboot_value(run, serial, key):
    rc, output = run(['fastboot', '-s', serial, 'getvar', key], 15)
    values = re.findall(r'^(?:\(bootloader\) )?' + re.escape(key) + r':[ \t]*(\S+)[ \t]*$',
                        output, re.MULTILINE)
    if rc or len(values) != 1 or 'FAILED' in output:
        raise ValueError(f'Cannot verify fastboot {key}: {output}')
    return values[0]


def userdata_size(run, serial, image_size):
    for key, expected in [('product', 'hollywood'), ('unlocked', 'yes'), ('current-slot', 'a')]:
        if fastboot_value(run, serial, key) != expected:
            raise ValueError(f'Expected {key}={expected}')
    value = fastboot_value(run, serial, 'partition-size:userdata')
    if not re.fullmatch(r'0[xX][0-9a-fA-F]+|[0-9]+', value):
        raise ValueError(f'Invalid userdata size: {value}')
    size = int(value, 16 if value.lower().startswith('0x') else 10)
    if size < image_size or size % 512:
        raise ValueError(f'Invalid userdata capacity: {size} bytes')
    return size


def verify_rescue(serial, cmdline, discovery, expected_bytes):
    serials = [arg for arg in cmdline.split() if arg.startswith('androidboot.serialno=')]
    if serials != ['androidboot.serialno=' + serial]:
        raise ValueError('RAM rescue serial does not match fastboot target')
    matches = [line for line in discovery.splitlines() if line.startswith('FOUND ')]
    if len(matches) != 1:
        raise ValueError(f'Expected exactly one userdata partition: {matches}')
    _, name, sectors, dev, path = matches[0].split()
    if not re.fullmatch(r'sd[a-z]+[0-9]+', name) or not re.fullmatch(r'[0-9]+:[0-9]+', dev):
        raise ValueError('Invalid userdata block device')
    if not path.startswith('/sys/devices/') or 'usb' in path.lower() or not path.endswith('/' + name):
        raise ValueError(f'Invalid internal userdata path: {path}')
    if int(sectors) * 512 != expected_bytes:
        raise ValueError(f'userdata size mismatch: {sectors} sectors vs {expected_bytes} bytes')
    return name, dev, path
