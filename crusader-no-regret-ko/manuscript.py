"""Read-only current translation catalog."""
from pathlib import Path
import csv
import tkinter as tk
from tkinter import ttk


def load():
    with (Path(__file__).resolve().parent/'data'/'translations.csv').open(encoding='utf-8',newline='') as f:
        rows=list(csv.DictReader(f))
    if len(rows)!=1392 or len({r['id'] for r in rows})!=1392:
        raise ValueError('번역 자료 수량 또는 ID가 일치하지 않습니다.')
    return rows

class ManuscriptWindow(tk.Toplevel):
    def __init__(self,parent):
        super().__init__(parent);self.title('전체 한국어화 자료 · 읽기 전용');self.geometry('1080x735');self.minsize(800,600)
        self.rows=load();self.search=tk.StringVar();self.filter=tk.StringVar(value='전체')
        outer=ttk.Frame(self,padding=14);outer.pack(fill='both',expand=True)
        ttk.Label(outer,text='전체 번역 원고 및 출력 검증 후보',font=('Malgun Gothic',15,'bold')).pack(anchor='w')
        ttk.Label(outer,text='현재 설치 데이터 588건 및 FMV 804건. DOS 실기 미검증.',wraplength=950).pack(anchor='w',pady=(4,10))
        bar=ttk.Frame(outer);bar.pack(fill='x');ttk.Label(bar,text='검색').pack(side='left');ttk.Entry(bar,textvariable=self.search).pack(side='left',fill='x',expand=True,padx=7)
        ttk.Combobox(bar,textvariable=self.filter,state='readonly',width=22,values=('전체','출력 미검증','내부 식별자','빈 타이밍')).pack(side='left')
        self.count=tk.StringVar();ttk.Label(bar,textvariable=self.count).pack(side='right',padx=8)
        frame=ttk.Frame(outer);frame.pack(fill='both',expand=True,pady=8)
        self.tree=ttk.Treeview(frame,columns=('id','category','status','draft'),show='headings',height=10)
        for key,label,w in [('id','ID',130),('category','구분',150),('status','검토 상태',150),('draft','한국어 원고',480)]:self.tree.heading(key,text=label);self.tree.column(key,width=w,stretch=key=='draft')
        self.tree.pack(side='left',fill='both',expand=True);sc=ttk.Scrollbar(frame,orient='vertical',command=self.tree.yview);sc.pack(side='right',fill='y');self.tree.configure(yscrollcommand=sc.set)
        self.text=tk.Text(outer,height=15,wrap='word',state='disabled');self.text.pack(fill='both',expand=True)
        self.tree.bind('<<TreeviewSelect>>',self.show);self.search.trace_add('write',lambda *_:self.refresh());self.filter.trace_add('write',lambda *_:self.refresh());self.refresh()
    def refresh(self):
        self.tree.delete(*self.tree.get_children());query=self.search.get().casefold();choice=self.filter.get();n=0
        for i,row in enumerate(self.rows):
            if choice!='전체' and row['status']!=choice:continue
            if query and query not in ' '.join(row.values()).casefold():continue
            self.tree.insert('','end',iid=str(i),values=(row['id'],row['category'],row['status'],row['current'].replace('^',' / ')));n+=1
        self.count.set(f'{n:,}건');self.text.configure(state='normal');self.text.delete('1.0','end');self.text.configure(state='disabled')
    def show(self,_=None):
        selection=self.tree.selection()
        if not selection:return
        r=self.rows[int(selection[0])];s=f"{r['id']}  |  {r['status']}\n\n[원문]\n{r['english'].replace('^',chr(10))}\n\n[현재 설치 데이터]\n{r['current'].replace('^',chr(10))}\n\n[자막 프레임]\n{r['frame']}\n\n※ 실제 DOS 출력은 미검증입니다."
        self.text.configure(state='normal');self.text.delete('1.0','end');self.text.insert('1.0',s);self.text.configure(state='disabled')
