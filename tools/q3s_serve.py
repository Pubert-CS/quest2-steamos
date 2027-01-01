#!/usr/bin/env python3
"""Serves a SteamOS disk image to a Quest 3S over its USB cable (quest3s/q3nbd.c is the other end).

    q3s_serve.py <rootfs.img>

The image is only read. What the headset writes goes into <rootfs.img>.changes next to it, so SteamOS keeps its settings
and nothing is written to the headset's own storage. Delete that file to start over with a fresh SteamOS.
The headset's whole log goes to quest3s/logs/<date>-steamos/kernel.log while it runs.

Looks for the headset on every network link of this PC until it answers. When the connection ends it connects again, and the
headset goes on where it was; it stops when the headset stays away for 100 s (the headset itself gives up after 90).
Needs no administrator rights: Windows gives every link an IPv6 address by itself, and the PC is the one that connects.
"""
import mmap
import os
import socket
import struct
import sys
import threading
import time

# from the fixed MAC address 02:51:33:53:00:01 that quest3s/init-ramtest gives the headset
GONE = 100
HEADSET, PORT = 'fe80::51:33ff:fe53:1', 10809
REQUEST, REPLY = struct.Struct('>IIQQI'), struct.Struct('>IIQ')
READ, WRITE, DISCONNECT, FLUSH = 0, 1, 2, 3
EIO, EINVAL = 5, 22
BLOCK = 4096


class Disk:
    """The image plus the changes: a file of records, 8 bytes block number + the block. A block has one record."""
    RECORD = 8 + BLOCK

    def __init__(self, path, size=0):
        with open(path, 'rb') as f:
            self.size = max(size, os.fstat(f.fileno()).st_size)   # behind the end of the image: zeros
            self.image = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        open(path + '.changes', 'ab').close()
        self.changes = open(path + '.changes', 'r+b', buffering=0)   # what was confirmed survives the end of this program
        only_one(self.changes)
        self.where = {}
        # a record that was cut off (PC switched off) was never confirmed to the headset by a flush: it is overwritten
        self.count = os.path.getsize(path + '.changes') // self.RECORD
        for n in range(self.count):
            self.changes.seek(n * self.RECORD)
            self.where[struct.unpack('>Q', self.changes.read(8))[0]] = n

    def valid(self, offset, length):
        return offset % BLOCK == 0 and length % BLOCK == 0 and offset + length <= self.size

    def read(self, offset, length):
        data = self.image[offset:offset + length].ljust(length, b'\0')
        changed = [b for b in range(offset // BLOCK, (offset + length) // BLOCK) if b in self.where] if self.where else []
        if changed:
            data = bytearray(data)
            for b in changed:
                self.changes.seek(self.where[b] * self.RECORD + 8)
                at = b * BLOCK - offset
                data[at:at + BLOCK] = self.changes.read(BLOCK)
        return data

    def write(self, offset, data):
        for at in range(0, len(data), BLOCK):
            b = (offset + at) // BLOCK
            n = self.where.get(b, self.count)
            self.changes.seek(n * self.RECORD)
            if self.changes.write(struct.pack('>Q', b) + data[at:at + BLOCK]) != self.RECORD:
                raise OSError('the disk of this PC is full')
            if n == self.count:
                self.where[b] = n
                self.count += 1

    def flush(self):
        os.fsync(self.changes.fileno())


def only_one(f):
    """Two of these programs with one disk would destroy it. The locked byte is far behind the data, so others can still read."""
    try:
        if os.name == 'nt':
            import msvcrt
            f.seek(1 << 40)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit('this disk is already being served by another q3s_serve.py')


def answer(disk, link):
    """Handles one request; False when the headset is done."""
    header = receive(link, REQUEST.size)
    if not header:
        return False
    magic, kind, handle, offset, length = REQUEST.unpack(header)
    if magic != 0x25609513:
        raise ValueError(f'not an NBD request: {header.hex()}')
    kind &= 0xffff
    if kind == DISCONNECT:
        return False
    written = receive(link, length) if kind == WRITE else b''
    if written is None:
        return False
    error, data = 0, b''
    if kind == FLUSH:
        disk.flush()
    elif kind not in (READ, WRITE):
        error = EINVAL
    elif not disk.valid(offset, length):
        error = EIO
    elif kind == READ:
        data = disk.read(offset, length)
    else:
        try:
            disk.write(offset, written)
        except OSError as e:   # the PC's disk is full
            print(e, flush=True)
            error = EIO
    link.sendall(REPLY.pack(0x67446698, error, handle) + data)
    return True


def receive(link, count):
    data = bytearray()
    while len(data) < count:
        part = link.recv(count - len(data))
        if not part:
            return None
        data += part
    return data


def log_line(record):
    """One line of /dev/kmsg as dmesg shows it: b'6,1234,5678901,-;text' -> b'[    5.678901] text'; b'' for a record's extra fields."""
    head, found, text = record.partition(b';')
    if not found or record.startswith(b' '):
        return b''
    return b'[%12.6f] %s\n' % (int(head.split(b',')[2]) / 1e6, text)


def save_log(link, path):
    if not link:
        return
    with open(path, 'wb', buffering=0) as f, link, link.makefile('rb') as records:
        try:
            for record in records:
                f.write(log_line(record.rstrip(b'\n')))
        except OSError:   # the headset restarted
            pass


def find(port=PORT, seconds=float('inf')):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for index, _ in socket.if_nameindex():
            link = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            link.settimeout(0.3)
            try:
                link.connect((HEADSET, port, 0, index))
            except OSError:
                link.close()
                continue
            link.settimeout(None)
            link.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            link.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            for option, value in ('TCP_KEEPIDLE', 3), ('TCP_KEEPINTVL', 1), ('TCP_KEEPCNT', 4):
                if hasattr(socket, option):
                    link.setsockopt(socket.IPPROTO_TCP, getattr(socket, option), value)
            return link
        time.sleep(0.5)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    disk = Disk(sys.argv[1], 32 << 30)   # SteamOS's image has 10 GB, too little for games; steamos-root.sh lets it use the rest
    print(f'{disk.count * BLOCK >> 20} MiB of changes, waiting for the headset', flush=True)
    link, times = find(), 0
    logs = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'quest3s', 'logs', time.strftime('%Y-%m-%d-%H%M-steamos'))
    os.makedirs(logs, exist_ok=True)
    print('log:', logs, flush=True)
    while link:
        times += 1
        print(f'{time.strftime("%X")} connected', flush=True)
        log = os.path.join(logs, f'kernel{"" if times == 1 else -times}.log')   # a new connection starts with the whole log again
        threading.Thread(target=lambda path=log: save_log(find(PORT + 1, GONE), path), daemon=True).start()
        try:
            link.sendall(b'Q3SDISK1' + struct.pack('>Q', disk.size))
            while answer(disk, link):
                pass
        except OSError as e:   # reset, or nothing heard from the headset any more
            print(e, flush=True)
        link.close()
        disk.flush()
        print(f'{time.strftime("%X")} connection ended, {disk.count * BLOCK >> 20} MiB of changes', flush=True)
        link = find(seconds=GONE)
    print(f'{time.strftime("%X")} the headset is gone', flush=True)


if __name__ == '__main__':
    main()
