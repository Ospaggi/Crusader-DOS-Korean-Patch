"""Exercise the actual Tkinter window using a temporary copy of stock core files."""
import importlib.machinery
import importlib.util
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from patch import installer as p
from manuscript import ManuscriptWindow


def audit(stock):
    loader=importlib.machinery.SourceFileLoader('gui',str(ROOT/'gui.pyw'))
    spec=importlib.util.spec_from_loader(loader.name,loader);gui=importlib.util.module_from_spec(spec);loader.exec_module(gui)
    with tempfile.TemporaryDirectory() as td:
        g=Path(td)
        for n in p.CORE:
            q=g/n;q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes((stock/n).read_bytes())
        with patch.object(gui.api,'find_game_folder',return_value=''),patch.object(gui.messagebox,'askyesno',return_value=True),patch.object(gui.messagebox,'showerror',side_effect=AssertionError('GUI error dialog')):
            win=gui.PatchWindow();win.withdraw()
            try:
                win.game.set(str(g))
                def action(a,state):
                    win.btn[a].invoke();limit=time.monotonic()+15
                    while win.busy and time.monotonic()<limit:
                        win.update();time.sleep(.01)
                    assert not win.busy and win.state==state,(a,win.state,win.log)
                action('status','STOCK_READY');action('apply','APPLIED');action('verify','APPLIED')
                m=ManuscriptWindow(win);m.withdraw();win.update();assert len(m.rows)==1392;assert len(m.tree.get_children())==1392
                m.search.set('뱅크스');win.update();assert len(m.tree.get_children())>0
                m.tree.selection_set(m.tree.get_children()[0]);m.show();m.destroy()
                (g/p.CORE[0]).write_bytes((stock/p.CORE[0]).read_bytes());action('status','RECOVERABLE');action('restore','')
                action('status','STOCK_READY');assert not (g/p.BACKUP).exists()
                print('Actual Tkinter status/apply/verify/manuscript/recovery/restore PASS')
            finally:win.destroy()

if __name__=='__main__':audit(Path(sys.argv[1]))
