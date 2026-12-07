import argparse
from pathlib import Path
import patch_core

p=argparse.ArgumentParser()
p.add_argument('action',choices=['apply','restore','verify','status','export','audit'])
p.add_argument('game_folder')
p.add_argument('--output',default=None,help='export action output ZIP path')
a=p.parse_args(); root=Path(a.game_folder)
if a.action=='apply': patch_core.apply(root)
elif a.action=='restore': patch_core.restore(root)
elif a.action=='verify': print(patch_core.verify_game(root,allow_patched=True))
elif a.action=='audit': print(patch_core.diagnostic_status(root))
elif a.action=='export': print(patch_core.export_patched_files(root,Path(a.output) if a.output else None))
else: print(patch_core.status(root))
