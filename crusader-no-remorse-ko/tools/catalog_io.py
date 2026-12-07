from __future__ import annotations
import csv
from pathlib import Path
_INT_FIELDS={'offset','max_bytes','class','gump','x0','y0','x1','y1'}
_BOOL_FIELDS={'meaningful'}
def _parse_bool(v:str):
 s=str(v).strip().lower()
 if s in ('1','true','yes','y','on'):return True
 if s in ('0','false','no','n','off',''):return False
 raise ValueError(f'invalid boolean value: {v!r}')
def load_catalog(path:Path|str)->dict:
 path=Path(path)
 with path.open('r',encoding='utf-8-sig',newline='') as f:
  reader=csv.DictReader(f)
  if reader.fieldnames is None:raise ValueError(f'CSV header missing: {path}')
  entries=[]
  for rowno,row in enumerate(reader,start=2):
   e={}
   for k,v in row.items():
    if k is None:continue
    v='' if v is None else v
    if k in _INT_FIELDS:
     if str(v).strip()=='':continue
     try:e[k]=int(str(v).strip(),0)
     except ValueError as ex:raise ValueError(f'{path.name}:{rowno}: invalid integer {k}={v!r}') from ex
    elif k in _BOOL_FIELDS:e[k]=_parse_bool(v)
    elif k=='frame' and str(v)=='':e[k]=None
    else:e[k]=v
   coords=[e.pop(k,None) for k in ('x0','y0','x1','y1')]
   if all(v is not None for v in coords):e['region']=coords
   entries.append(e)
 return {'entries':entries}
def save_catalog(path:Path|str,data:dict)->None:
 path=Path(path);entries=list(data.get('entries',[]));name=path.name.lower()
 if name=='exe_items_ui_ko.csv':fields=['kind','id','offset','max_bytes','en','ko']
 elif name=='usecode_ko.csv':fields=['kind','id','class','offset','max_bytes','meaningful','en','ko']
 elif name=='gumps_ko.csv':fields=['kind','id','gump','mode','x0','y0','x1','y1','en','ko']
 elif name=='fmv_ko.csv':fields=['kind','id','file','frame','en','ko']
 elif name=='glossary_ko.csv':fields=['section','en','ko','note']
 else:
  fields=[]
  for e in entries:
   for k in e:
    if k=='region':
     for c in ('x0','y0','x1','y1'):
      if c not in fields:fields.append(c)
    elif k not in fields:fields.append(k)
 path.parent.mkdir(parents=True,exist_ok=True)
 with path.open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore',lineterminator='\n');w.writeheader()
  for e0 in entries:
   e=dict(e0);reg=e.pop('region',None)
   if reg is not None and len(reg)==4:e.update(dict(zip(('x0','y0','x1','y1'),reg)))
   for k in _BOOL_FIELDS:
    if k in e:e[k]='true' if bool(e[k]) else 'false'
   w.writerow(e)
