#!/usr/bin/env python3
"""vrmem.py: exact patching, fail-safe swaps and no repeated reads/copies of the SteamVR binaries."""
import os,struct,sys,tempfile,unittest
from pathlib import Path
from unittest import mock
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'q2apps'))
import vrmem
def elf(words,address=0x1000):
    code=struct.pack('<%dI'%len(words),*words)
    return (b'\x7fELF'.ljust(32,b'\0')+struct.pack('<QQIHHH',64,0,0,64,56,1)).ljust(64,b'\0')+struct.pack('<IIQQQQQQ',1,5,120,address,address,len(code),len(code),4096)+code
class Vrmem(unittest.TestCase):
    def setUp(self):
        self.dir=Path(tempfile.mkdtemp());self.addCleanup(self._clean);self.off=self.dir/'off'
        self.old=elf([0x52A20002,7]);self.new=elf([0x52A08002,7])
        (self.dir/'lib').write_bytes(self.old)
        self.files={'lib':(vrmem.digest(self.old),[(0x1000,0x52A20002,0x52A08002)])}
    def _clean(self):
        import shutil;shutil.rmtree(self.dir,ignore_errors=True)
    def apply(self):
        with mock.patch.object(vrmem,'FILES',self.files):return vrmem.apply(self.dir,self.off)
    def test_patched_is_exact_and_does_not_mutate_input(self):
        out=vrmem.patched(self.old,[(0x1000,0x52A20002,0x52A08002)])
        self.assertEqual(out,self.new);self.assertIsInstance(out,bytearray)
        self.assertEqual(self.old,elf([0x52A20002,7]))
        with self.assertRaises(ValueError):vrmem.patched(self.old,[(0x1000,0x52A20003,0x52A08002)])
        with self.assertRaises(ValueError):vrmem.patched(self.old,[(0x2000,1,2)])
    def test_patch_copies_only_the_backup(self):
        with mock.patch.object(vrmem.shutil,'copy2',wraps=vrmem.shutil.copy2) as copy2:
            self.assertEqual(self.apply(),['lib']);self.assertEqual(copy2.call_count,1)
        self.assertEqual((self.dir/'lib').read_bytes(),self.new)
        self.assertEqual((self.dir/'lib.q2orig').read_bytes(),self.old)
        self.assertFalse((self.dir/'lib.q2new').exists())
    def test_restore_reads_backup_once_without_hashing_or_recopying(self):
        self.assertEqual(self.apply(),['lib']);self.off.touch()
        real_read=Path.read_bytes;reads=[]
        def counted(path):
            reads.append(path.name);return real_read(path)
        with mock.patch.object(Path,'read_bytes',counted), \
             mock.patch.object(vrmem,'digest',side_effect=AssertionError('hashed')), \
             mock.patch.object(vrmem.shutil,'copy2',side_effect=AssertionError('copied')):
            self.assertEqual(self.apply(),['lib original'])
        self.assertEqual(reads,['lib','lib.q2orig'])
        self.assertEqual((self.dir/'lib').read_bytes(),self.old)
        self.assertEqual((self.dir/'lib.q2orig').read_bytes(),self.old)
    def test_restore_without_backup_does_nothing(self):
        self.assertEqual(self.apply(),['lib']);self.off.touch();(self.dir/'lib.q2orig').unlink()
        with mock.patch.object(vrmem,'digest',side_effect=AssertionError('hashed')), \
             mock.patch.object(vrmem.shutil,'copy2',side_effect=AssertionError('copied')):
            self.assertEqual(self.apply(),[])
        self.assertEqual((self.dir/'lib').read_bytes(),self.new)
    def test_restore_rejects_changed_file_and_bad_backup(self):
        self.assertEqual(self.apply(),['lib']);self.off.touch()
        lib=self.dir/'lib';changed=bytearray(self.new);changed[-1]^=1;lib.write_bytes(changed)
        self.assertEqual(self.apply(),[]);self.assertEqual(lib.read_bytes(),changed)
        lib.write_bytes(self.new);(self.dir/'lib.q2orig').write_bytes(b'not an elf')
        with mock.patch('sys.stdout'):self.assertEqual(self.apply(),[])
        self.assertEqual(lib.read_bytes(),self.new)
        self.assertEqual((self.dir/'lib.q2orig').read_bytes(),b'not an elf')
        self.assertFalse((self.dir/'lib.q2new').exists())
    def test_failed_swap_keeps_target_and_removes_temp(self):
        with mock.patch.object(vrmem.os,'replace',side_effect=OSError('disk full')), mock.patch('sys.stdout'):
            self.assertEqual(self.apply(),[])
        self.assertEqual((self.dir/'lib').read_bytes(),self.old)
        self.assertFalse((self.dir/'lib.q2new').exists())
    def test_swap_truncates_stale_temp_without_copying_source(self):
        like=self.dir/'like';like.write_bytes(b'metadata source')
        target=self.dir/'target';target.write_bytes(b'target')
        (self.dir/'target.q2new').write_bytes(b'x'*10000)
        if os.name!='nt':
            os.chmod(like,0o751);mode=os.stat(like).st_mode&0o7777
        with mock.patch.object(vrmem.shutil,'copy2',side_effect=AssertionError('copied')):
            vrmem.swap(target,b'short',like)
        self.assertEqual(target.read_bytes(),b'short')
        self.assertEqual(like.read_bytes(),b'metadata source')
        if os.name!='nt':self.assertEqual(os.stat(target).st_mode&0o7777,mode)
        self.assertFalse((self.dir/'target.q2new').exists())
if __name__=='__main__':unittest.main()
