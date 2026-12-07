from __future__ import annotations
import os,subprocess,sys,traceback
from pathlib import Path
import tkinter as tk
from tkinter import filedialog,messagebox,ttk
import graphics_tool_core as core

PALETTE_CHOICES={
    '자동: GUMP 58~72=MISC / 기타=GAMEPAL':'AUTO',
    '인게임: GAMEPAL.PAL':'GAMEPAL.PAL',
    '메인 메뉴: MISC.PAL':'MISC.PAL',
    'MISC2.PAL':'MISC2.PAL',
    'STAR.PAL':'STAR.PAL',
    'DIFF.PAL':'DIFF.PAL',
}

class App(tk.Tk):
    def __init__(self):
        super().__init__();self.title('Crusader GUMP 그래픽 편집 도구 v1.2');self.geometry('980x720');self.minsize(820,590)
        self.game=tk.StringVar();self.work=tk.StringVar();self.preview_img=None
        self.palette_label=tk.StringVar(value=next(iter(PALETTE_CHOICES)))
        root=ttk.Frame(self,padding=10);root.pack(fill='both',expand=True)
        ttk.Label(root,text='Crusader GUMP 그래픽 편집 도구',font=('',15,'bold')).pack(anchor='w')
        ttk.Label(root,text='GUMPS.FLX를 실제 게임 팔레트 indexed PNG로 추출하고 수정 PNG를 다시 삽입합니다. 메인 메뉴와 인게임 팔레트를 따로 선택할 수 있습니다.').pack(anchor='w',pady=(3,10))
        g=ttk.LabelFrame(root,text='게임 폴더',padding=8);g.pack(fill='x')
        r=ttk.Frame(g);r.pack(fill='x');ttk.Entry(r,textvariable=self.game).pack(side='left',fill='x',expand=True);ttk.Button(r,text='선택',command=self.choose_game).pack(side='left',padx=(6,0))
        w=ttk.LabelFrame(root,text='PNG 작업 폴더',padding=8);w.pack(fill='x',pady=(8,0))
        r2=ttk.Frame(w);r2.pack(fill='x');ttk.Entry(r2,textvariable=self.work).pack(side='left',fill='x',expand=True);ttk.Button(r2,text='선택',command=self.choose_work).pack(side='left',padx=(6,0));ttk.Button(r2,text='폴더 열기',command=self.open_work).pack(side='left',padx=(4,0))
        pf=ttk.LabelFrame(root,text='추출 팔레트',padding=8);pf.pack(fill='x',pady=(8,0))
        pr=ttk.Frame(pf);pr.pack(fill='x')
        ttk.Label(pr,text='프로필:').pack(side='left')
        cb=ttk.Combobox(pr,textvariable=self.palette_label,values=list(PALETTE_CHOICES),state='readonly',width=43);cb.pack(side='left',padx=(6,10))
        ttk.Label(pr,text='권장: 자동 — GUMP 58~72는 MISC.PAL, 나머지는 GAMEPAL.PAL').pack(side='left')
        b=ttk.Frame(root);b.pack(fill='x',pady=10)
        ttk.Button(b,text='메인 메뉴 58~63 추출',command=lambda:self.extract(True)).pack(side='left')
        ttk.Button(b,text='전체 GUMP 추출',command=lambda:self.extract(False)).pack(side='left',padx=5)
        ttk.Button(b,text='수정 PNG 적용',command=self.apply).pack(side='left',padx=(14,5))
        ttk.Button(b,text='그래픽 툴 백업 복원',command=self.restore).pack(side='left')
        pan=ttk.Panedwindow(root,orient='horizontal');pan.pack(fill='both',expand=True)
        left=ttk.Frame(pan);right=ttk.Frame(pan);pan.add(left,weight=2);pan.add(right,weight=3)
        self.list=tk.Listbox(left);sb=ttk.Scrollbar(left,command=self.list.yview);self.list.configure(yscrollcommand=sb.set);self.list.pack(side='left',fill='both',expand=True);sb.pack(side='right',fill='y');self.list.bind('<<ListboxSelect>>',self.show_preview)
        self.canvas=tk.Canvas(right,background='#202020',highlightthickness=0);self.canvas.pack(fill='both',expand=True)
        self.info=tk.StringVar(value='자동 모드는 GUMP 58~72에 MISC.PAL, 그 외 GUMP에 GAMEPAL.PAL을 사용합니다.\n작업 폴더에는 사용 가능한 모든 PAL의 256색 참조 PNG도 생성됩니다. PNG 가로/세로 크기는 바꾸지 마세요.')
        ttk.Label(root,textvariable=self.info,wraplength=940).pack(anchor='w',pady=(8,0))
        self.log=tk.Text(root,height=7,wrap='word',state='disabled');self.log.pack(fill='x',pady=(8,0))
    def append(self,s):
        self.log.configure(state='normal');self.log.insert('end',s+'\n');self.log.see('end');self.log.configure(state='disabled');self.update_idletasks()
    def choose_game(self):
        p=filedialog.askdirectory(title='CRUSADER.EXE가 있는 게임 폴더')
        if p:
            self.game.set(p)
            if not self.work.get():self.work.set(str(Path(p)/'Crusader_Graphics_Work'))
    def choose_work(self):
        p=filedialog.askdirectory(title='PNG 작업 폴더')
        if p:self.work.set(p);self.refresh_list()
    def paths(self):
        gs=self.game.get().strip();ws=self.work.get().strip()
        if not gs:raise ValueError('게임 폴더를 선택하세요.')
        if not ws:raise ValueError('PNG 작업 폴더를 지정하세요.')
        g=Path(gs);w=Path(ws)
        if not g.is_dir():raise ValueError('게임 폴더를 선택하세요.')
        return g,w
    def palette_mode(self):return PALETTE_CHOICES.get(self.palette_label.get(),'AUTO')
    def extract(self,menu):
        try:
            g,w=self.paths();w.mkdir(parents=True,exist_ok=True)
            core.extract(g,w,menu_only=menu,palette_mode=self.palette_mode(),log=self.append)
            self.refresh_list();messagebox.showinfo('완료','PNG 추출이 완료되었습니다. 외부 편집기에서 수정한 뒤 “수정 PNG 적용”을 누르세요.')
        except Exception as e:messagebox.showerror('오류',str(e));self.append(traceback.format_exc())
    def apply(self):
        try:
            g,w=self.paths();r=core.apply_workspace(g,w,log=self.append);messagebox.showinfo('완료',f"수정된 프레임 {r['changed_frames']}개를 적용했습니다.")
        except Exception as e:messagebox.showerror('오류',str(e));self.append(traceback.format_exc())
    def restore(self):
        try:
            g,_=self.paths()
            if not messagebox.askyesno('복원','그래픽 툴을 처음 적용하기 직전의 GUMPS.FLX로 복원할까요?'):return
            core.restore(g,log=self.append);messagebox.showinfo('완료','그래픽 백업을 복원했습니다.')
        except Exception as e:messagebox.showerror('오류',str(e));self.append(traceback.format_exc())
    def open_work(self):
        try:
            _,w=self.paths();w.mkdir(parents=True,exist_ok=True)
            if os.name=='nt':os.startfile(str(w))
            elif sys.platform=='darwin':subprocess.Popen(['open',str(w)])
            else:subprocess.Popen(['xdg-open',str(w)])
        except Exception as e:messagebox.showerror('오류',str(e))
    def refresh_list(self):
        self.list.delete(0,'end')
        w=Path(self.work.get().strip())
        if not w.is_dir():return
        for p in core.scan_workspace(w):self.list.insert('end',p.name)
    def show_preview(self,_=None):
        sel=self.list.curselection()
        if not sel:return
        p=Path(self.work.get())/self.list.get(sel[0])
        try:
            img=tk.PhotoImage(file=str(p));self.preview_img=img
            self.canvas.delete('all');cw=max(1,self.canvas.winfo_width());ch=max(1,self.canvas.winfo_height())
            z=max(1,min(8,int(min(cw/max(1,img.width()),ch/max(1,img.height())))))
            shown=img.zoom(z,z) if z>1 else img;self.preview_img=(img,shown)
            self.canvas.create_image(cw//2,ch//2,image=shown,anchor='center')
            pal=''
            try:
                mf=Path(self.work.get())/'graphics_workspace.json'
                if mf.is_file():
                    import json
                    meta=json.loads(mf.read_text(encoding='utf-8'))
                    ent=next((e for e in meta.get('items',[]) if e.get('file')==p.name),None)
                    if ent:pal=f"  |  {ent.get('palette_file','')}"
            except Exception:pass
            self.info.set(f'{p.name}  {img.width()}x{img.height()} px{pal}  |  미리보기 {z}x  |  PNG 크기는 변경하지 마세요.')
        except Exception as e:self.info.set(f'미리보기 실패: {e}')

if __name__=='__main__':App().mainloop()
