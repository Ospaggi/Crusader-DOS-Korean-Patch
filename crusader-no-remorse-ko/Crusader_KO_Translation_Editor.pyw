from __future__ import annotations
import sys, zipfile
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

BASE=Path(__file__).resolve().parent
TDIR=BASE/'translations'
TOOLS=BASE/'tools'
sys.path.insert(0,str(TOOLS))
from catalog_io import load_catalog, save_catalog
CATALOGS={
 '컴퓨터/자료/임무 (USECODE)':TDIR/'usecode_ko.csv',
 '아이템/UI (EXE)':TDIR/'exe_items_ui_ko.csv',
 'FMV 자막':TDIR/'fmv_ko.csv',
}

def dbcs_len(text:str)->int:
    """v0.10.71 custom DBCS byte length: ASCII=1, every non-ASCII glyph=2."""
    return sum(1 if ord(ch)<0x80 else 2 for ch in text)

class Editor(tk.Tk):
 def __init__(self):
  super().__init__(); self.title('Crusader 한국어 번역 편집기 v0.10.71'); self.geometry('1180x780'); self.minsize(900,640)
  self.data=None; self.path=None; self.current=None
  self.filter=tk.StringVar(); self.catalog=tk.StringVar(value=next(iter(CATALOGS)))
  self.only_meaningful=tk.BooleanVar(value=False); self.only_untranslated=tk.BooleanVar(value=False); self.stats=tk.StringVar()
  top=ttk.Frame(self,padding=8); top.pack(fill='x')
  ttk.Label(top,text='분류:').pack(side='left')
  cb=ttk.Combobox(top,textvariable=self.catalog,values=list(CATALOGS),state='readonly',width=26); cb.pack(side='left',padx=(4,8)); cb.bind('<<ComboboxSelected>>',lambda _ : self.open(CATALOGS[self.catalog.get()]))
  ttk.Button(top,text='다른 CSV 열기',command=lambda:self.open()).pack(side='left')
  ttk.Button(top,text='저장',command=self.save).pack(side='left',padx=4)
  ttk.Button(top,text='다음 미번역',command=self.next_untranslated).pack(side='left',padx=(8,0))
  ttk.Button(top,text='FMV TXT 폴더 가져오기',command=self.import_flics).pack(side='left',padx=(8,0))
  ttk.Button(top,text='FMV ZIP 가져오기',command=self.import_flics_zip).pack(side='left',padx=(4,0))
  search=ttk.Frame(self,padding=(8,0,8,8)); search.pack(fill='x')
  ttk.Label(search,text='검색:').pack(side='left'); ttk.Entry(search,textvariable=self.filter).pack(side='left',fill='x',expand=True,padx=(4,8))
  ttk.Checkbutton(search,text='meaningful만',variable=self.only_meaningful,command=self.refresh).pack(side='left',padx=4)
  ttk.Checkbutton(search,text='미번역만',variable=self.only_untranslated,command=self.refresh).pack(side='left',padx=4)
  ttk.Label(search,textvariable=self.stats).pack(side='right',padx=(12,0))
  self.filter.trace_add('write',lambda *_:self.refresh())

  pan=ttk.Panedwindow(self,orient='horizontal');pan.pack(fill='both',expand=True,padx=8,pady=(0,8))
  left=ttk.Frame(pan);right=ttk.Frame(pan);pan.add(left,weight=2);pan.add(right,weight=3)
  self.tree=ttk.Treeview(left,columns=('kind','id','status','loc'),show='headings',selectmode='browse')
  specs=[('kind','종류',100),('id','ID',145),('status','상태',70),('loc','위치',125)]
  for c,t,w in specs:self.tree.heading(c,text=t);self.tree.column(c,width=w,anchor='w')
  sb=ttk.Scrollbar(left,command=self.tree.yview);self.tree.configure(yscrollcommand=sb.set);self.tree.pack(side='left',fill='both',expand=True);sb.pack(side='right',fill='y');self.tree.bind('<<TreeviewSelect>>',self.select)

  ttk.Label(right,text='원문').pack(anchor='w'); self.en=tk.Text(right,height=12,wrap='word');self.en.pack(fill='x');self.en.configure(state='disabled')
  ttk.Label(right,text='한국어 번역').pack(anchor='w',pady=(10,0)); self.ko=tk.Text(right,height=17,wrap='word',undo=True);self.ko.pack(fill='both',expand=True)
  self.note=tk.StringVar(); ttk.Label(right,textvariable=self.note,wraplength=650).pack(anchor='w',pady=6)
  ttk.Label(right,text='※ USECODE/EXE 번역은 패처 적용 시 실제 게임 데이터에 들어갑니다. 고정 슬롯은 v0.10.71 DBCS 바이트 길이를 초과하면 저장하지 않습니다. FMV는 선택한 원본 FLICS를 읽어 게임 폴더/FLICS에 로컬 자막 사본을 생성합니다. 원본 FLICS는 수정하지 않습니다.',wraplength=650).pack(anchor='w',pady=(2,0))
  self.open(CATALOGS[self.catalog.get()])

 def commit(self):
  if self.data is None or self.current is None:return
  ents=self.data.get('entries',[])
  if 0<=self.current<len(ents): ents[self.current]['ko']=self.ko.get('1.0','end-1c')

 def open(self,path=None):
  self.commit()
  if path is None:path=filedialog.askopenfilename(initialdir=TDIR,filetypes=[('CSV','*.csv'),('모든 파일','*.*')])
  if not path:return
  try:
   self.data=load_catalog(Path(path)); self.path=Path(path); self.current=None; self.refresh(); self.title(f'Crusader 한국어 번역 편집기 v0.10.71 - {self.path.name}')
  except Exception as e:messagebox.showerror('오류',str(e))

 def fixed_overflow(self):
  if not self.data:return []
  bad=[]
  for e in self.data.get('entries',[]):
   ko=str(e.get('ko',''))
   if not ko or 'max_bytes' not in e:continue
   used=dbcs_len(ko); cap=int(e['max_bytes'])
   if used>cap:bad.append((e.get('id','?'),used,cap))
  return bad

 def save(self):
  if not self.data or not self.path:return
  self.commit(); bad=self.fixed_overflow()
  if bad:
   head='\n'.join(f'{i}: {used}/{cap} bytes' for i,used,cap in bad[:12])
   messagebox.showerror('길이 초과',f'고정 슬롯보다 긴 번역이 {len(bad)}개 있습니다.\n\n{head}\n\n번역을 줄인 뒤 다시 저장하세요.');return
  save_catalog(self.path,self.data); self.refresh(); messagebox.showinfo('저장','UTF-8 CSV로 저장했습니다.')

 def import_flics(self):
  folder=filedialog.askdirectory(title='CD의 FLICS 폴더 선택')
  if not folder:return
  root=Path(folder); files=sorted(root.rglob('*.TXT'))+sorted(root.rglob('*.txt'))
  # Windows filesystems are case-insensitive; remove duplicate paths collected by both globs.
  files=list(dict.fromkeys(files))
  if not files:
   messagebox.showerror('FMV 가져오기','선택한 폴더에서 *.TXT를 찾지 못했습니다.');return
  target=CATALOGS['FMV 자막']
  try:
   old=load_catalog(target) if target.is_file() else {'entries':[]}
  except Exception: old={'entries':[]}
  oldko={str(e.get('id')):str(e.get('ko','')) for e in old.get('entries',[])}
  entries=[]
  for fp in files:
   try: text=fp.read_bytes().decode('latin1')
   except Exception: continue
   frame=None; seq=0; rel=fp.relative_to(root).as_posix()
   for raw in text.splitlines():
    line=raw.strip('\ufeff')
    s=line.strip()
    if not s:continue
    if s.lower().startswith('@frame'):
     parts=s.split(None,1)
     frame=parts[1].strip() if len(parts)>1 else ''
     continue
    if s.startswith('@'):continue
    ident=f'{rel}:{frame if frame is not None else "?"}:{seq}'
    entries.append({'kind':'fmv','id':ident,'file':rel,'frame':frame,'en':line,'ko':oldko.get(ident,'')})
    seq+=1
  data={'format':1,'kind':'fmv','font_family':'MonaS10','source_status':f'Imported from user-selected FLICS folder: {len(files)} TXT files / {len(entries)} text lines','entries':entries}
  save_catalog(target,data)
  self.catalog.set('FMV 자막');self.open(target)
  messagebox.showinfo('FMV 가져오기',f'{len(files)}개 TXT에서 {len(entries)}개 문장을 가져왔습니다.\n기존과 같은 ID의 한국어 번역은 유지했습니다.')

 def import_flics_zip(self):
  path=filedialog.askopenfilename(title='FLICS ZIP 선택',filetypes=[('ZIP','*.zip'),('모든 파일','*.*')])
  if not path:return
  target=CATALOGS['FMV 자막']
  try:
   old=load_catalog(target) if target.is_file() else {'entries':[]}
  except Exception: old={'entries':[]}
  oldko={str(e.get('id')):str(e.get('ko','')) for e in old.get('entries',[])}
  entries=[]
  try:
   with zipfile.ZipFile(path,'r') as z:
    names=sorted([n for n in z.namelist() if not n.endswith('/') and n.lower().endswith('.txt')],key=str.upper)
    for name in names:
     text=z.read(name).decode('latin1'); frame=None; seq=0; rel=Path(name).name
     for raw in text.splitlines():
      line=raw.strip('\ufeff'); ss=line.strip()
      if not ss:continue
      if ss.lower().startswith('@frame'):
       parts=ss.split(None,1); frame=parts[1].strip() if len(parts)>1 else ''; continue
      if ss.startswith('@'):continue
      ident=f'{rel}:{frame if frame is not None else "?"}:{seq}'
      entries.append({'kind':'fmv','id':ident,'file':rel,'frame':frame,'en':line,'ko':oldko.get(ident,'')}); seq+=1
  except Exception as e:
   messagebox.showerror('FMV ZIP 가져오기',str(e));return
  data={'entries':entries}; save_catalog(target,data)
  self.catalog.set('FMV 자막');self.open(target)
  messagebox.showinfo('FMV ZIP 가져오기',f'{len(names)}개 TXT에서 {len(entries)}개 문장을 가져왔습니다.\n기존과 같은 ID의 한국어 번역은 유지했습니다.')

 def _loc(self,e):
  if 'class' in e:return f"class {e.get('class')} +{e.get('offset','?')}"
  if 'offset' in e:return f"0x{int(e.get('offset',0)):X}"
  if 'gump' in e:return f"GUMP {e.get('gump')}"
  if 'file' in e:
   fr=e.get('frame'); return f"{e.get('file')} @ {fr}" if fr is not None else str(e.get('file'))
  return ''

 def refresh(self):
  if not self.data:return
  self.commit(); q=self.filter.get().casefold(); self.tree.delete(*self.tree.get_children())
  ents=self.data.get('entries',[]); translated=0; shown=0
  for i,e in enumerate(ents):
   ko=str(e.get('ko','')); done=bool(ko.strip()); translated+=done
   if self.only_meaningful.get() and e.get('meaningful') is False:continue
   if self.only_untranslated.get() and done:continue
   hay=' '.join([str(e.get('en','')),ko,str(e.get('id','')),str(e.get('class','')),str(e.get('file',''))]).casefold()
   if q and q not in hay:continue
   shown+=1; status='완료' if done else '미번역'
   self.tree.insert('', 'end', iid=str(i),values=(e.get('kind',self.data.get('kind','')),e.get('id',i),status,self._loc(e)))
  self.stats.set(f'전체 {len(ents)} / 번역 {translated} / 표시 {shown}')

 def select(self,_=None):
  self.commit();sel=self.tree.selection()
  if not sel:return
  i=int(sel[0]);self.current=i;e=self.data['entries'][i]
  self.en.configure(state='normal');self.en.delete('1.0','end');self.en.insert('1.0',e.get('en',''));self.en.configure(state='disabled')
  self.ko.delete('1.0','end');self.ko.insert('1.0',e.get('ko',''))
  meta={k:v for k,v in e.items() if k not in ('en','ko')}
  if 'max_bytes' in e:
   ko=str(e.get('ko','')); meta['encoded_bytes']=f'{dbcs_len(ko)}/{int(e["max_bytes"])}'
  self.note.set(' | '.join(f'{k}={v}' for k,v in meta.items()))

 def next_untranslated(self):
  if not self.data:return
  self.commit(); ents=self.data.get('entries',[]); start=(self.current+1 if self.current is not None else 0)
  for j in list(range(start,len(ents)))+list(range(0,start)):
   if not str(ents[j].get('ko','')).strip():
    iid=str(j)
    if not self.tree.exists(iid): self.only_untranslated.set(False); self.only_meaningful.set(False); self.filter.set(''); self.refresh()
    self.tree.selection_set(iid); self.tree.focus(iid); self.tree.see(iid); self.select(); return
  messagebox.showinfo('완료','현재 카탈로그에는 미번역 항목이 없습니다.')

if __name__=='__main__':Editor().mainloop()
