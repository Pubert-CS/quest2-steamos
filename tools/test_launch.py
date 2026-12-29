#!/usr/bin/env python3
"""The launch progress of panel.py, the memory change of vrmem.py and q2fdm (foveation), without a headset."""
import ast,os,shutil,struct,subprocess,sys,tempfile,time,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'q2apps'))
import vrmem
tree=ast.parse((ROOT/'q2apps/panel.py').read_text(encoding='utf8'))   # panel.py itself needs cairo and SteamVR
space={'Path':Path,'time':time}
exec(compile(ast.Module([n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Launch'],[]),'panel.py','exec'),space)
class Progress(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory();self.addCleanup(self.dir.cleanup);d=Path(self.dir.name)
        self.unit,self.error=d/'unit',d/'error';self.g=space['Launch'](self.unit,self.error)
    def test_closes(self):
        g=self.g;g.start('Game',100,0)
        self.assertEqual(g.step(106,0,False),(False,'Starting Game, 5 s'))
        self.unit.mkdir();g.step(107,0,False)
        self.assertEqual(g.step(108,77,False),(True,None))   # there, nothing drawn yet
        self.assertFalse(g.step(108.6,77,False)[0])
        self.assertEqual(g.step(109.2,77,True),(True,''))
        self.assertEqual(g.step(110,77,True),(False,None))
    def test_other_game_open(self):
        g=self.g;g.start('Game',100,55);self.unit.mkdir()
        self.assertFalse(g.step(101,55,True)[0]);self.assertTrue(g.step(102,56,True)[0])
    def test_started_elsewhere(self):
        g=self.g;self.assertEqual(g.step(100,0,False),(False,None));self.unit.mkdir()
        g.step(101,0,False);self.assertIn('Starting the app',g.step(102,0,False)[1])
        self.assertTrue(g.step(103,9,True)[0]);self.assertEqual(g.step(104,9,True),(False,None))
    def test_failures(self):
        g=self.g;g.start('Game',100,0);self.unit.mkdir();g.step(101,0,False);self.unit.rmdir()
        self.assertEqual(g.step(102,0,False),(False,'Game closed before it was ready'))
        self.error.write_text('old');os.utime(self.error,(1,1));g.start('Game',100,0)
        self.assertIn('Starting',g.step(101,0,False)[1])
        self.error.write_text('Steam is not running')
        os.utime(self.error,(time.time()+1,)*2);self.assertEqual(g.step(102,0,False),(False,'Steam is not running'))
        self.error.unlink();g.start('Game',100,0);self.assertEqual(g.step(146,0,False),(False,'Game did not start'))
def elf(words,address=0x1000):
    code=struct.pack('<%dI'%len(words),*words)
    return (b'\x7fELF'.ljust(32,b'\0')+struct.pack('<QQIHHH',64,0,0,64,56,1)).ljust(64,b'\0')+struct.pack('<IIQQQQQQ',1,5,120,address,address,len(code),len(code),4096)+code
class Memory(unittest.TestCase):
    def test_exact_only(self):
        data=elf([0x52A20002,0x94000001]);edits=[(0x1000,0x52A20002,0x52A08002),(0x1004,None,7)]
        self.assertEqual(vrmem.patched(data,edits),elf([0x52A08002,7]))
        for bad in ([0x52A20003,0x94000001],[0x52A20002,0xD503201F]):
            with self.assertRaises(ValueError):vrmem.patched(elf(bad),edits)
        with self.assertRaises(ValueError):vrmem.patched(data,[(0x2000,0,0)])
    def test_apply_and_back(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);old=elf([1,2]);(d/'lib').write_bytes(old);keep=vrmem.FILES
            try:
                vrmem.FILES={'lib':(vrmem.digest(old),[(0x1000,1,9)]),'gone':('0',[])}
                self.assertEqual(vrmem.apply(d,d/'off'),['lib']);self.assertEqual((d/'lib').read_bytes(),elf([9,2]))
                self.assertEqual(vrmem.apply(d,d/'off'),[])
                (d/'off').touch();self.assertEqual(vrmem.apply(d,d/'off'),['lib original']);self.assertEqual((d/'lib').read_bytes(),old)
                (d/'off').unlink();(d/'lib').write_bytes(old+b'x');self.assertEqual(vrmem.apply(d,d/'off'),[])   # another version
            finally:vrmem.FILES=keep
@unittest.skipUnless(os.name=='posix' and shutil.which('sh'),'needs a Linux shell')
class Foveation(unittest.TestCase):
    def start(self,*args,layer=True,**env):
        """what a game gets: layers, FDM_DEBUG, FOVE_LEVEL, off switch, its own arguments; and what the log says"""
        text=(ROOT.parent/'image/src/init/init').read_text(encoding='utf8').split("<<'Q2FDM'\n")[1].split('\nQ2FDM\n')[0]
        with tempfile.TemporaryDirectory() as d:
            for a in ('/var/log/q2/','/usr/share/vulkan/explicit_layer.d/'):self.assertIn(a,text);text=text.replace(a,d+'/')
            if layer:(Path(d)/'VkLayer_VALVE_fdm_injection.json').touch()
            game=['sh','-c','echo "$VK_INSTANCE_LAYERS|$FDM_DEBUG|$FOVE_LEVEL|$DISABLE_VULKAN_FDM_INJECTION_LAYER|$1"; exit 7','game','an argument']
            r=subprocess.run(['sh','-c',text,'q2fdm',*args,*game],env={'PATH':os.environ['PATH'],**env},stdout=subprocess.PIPE,text=True)
            self.assertEqual(r.returncode,7);return r.stdout.strip().split('|'),(Path(d)/'proton-fix.txt').read_text().strip()
    def test_levels(self):
        both='VK_LAYER_VALVE_rpo:VK_LAYER_VALVE_fdm_injection'
        for args,level in (((),'lo'),(('lo',),'lo'),(('med',),'med'),(('hi',),'hi')):
            got,log=self.start(*args,SteamGameId='620980',DISABLE_VULKAN_FDM_INJECTION_LAYER='1')
            self.assertEqual(got,[both,'enable,disable_offsets',level,'','an argument']);self.assertTrue(log.endswith('game 620980: '+level))
        self.assertEqual(self.start('lo',VK_INSTANCE_LAYERS='x')[0][0],'x:'+both)
        got,log=self.start('lo',layer=False);self.assertEqual(got,['','','','','an argument']);self.assertIn('not possible',log)
if __name__=='__main__':unittest.main()
