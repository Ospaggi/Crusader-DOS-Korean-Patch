"""One-click R82 GUI: bundled translated IFF installer."""
from __future__ import annotations
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk, font as tkfont

import gui_support as api


class PatchWindow(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('Crusader: No Regret | R82')
        self.geometry('850x645')
        self.minsize(740, 570)
        self.base_font=tkfont.Font(self,family='Malgun Gothic',size=10)
        self.heading_font=tkfont.Font(self,family='Malgun Gothic',size=18,weight='bold')
        self.status_font=tkfont.Font(self,family='Malgun Gothic',size=14,weight='bold')
        self.button_font=tkfont.Font(self,family='Malgun Gothic',size=11,weight='bold')
        self.option_add('*Font', self.base_font)
        self.game=tk.StringVar(value=api.find_game_folder())
        self.status_var=tk.StringVar(value='게임 폴더를 지정한 뒤 [상태 확인]을 누르세요.')
        self.detail_var=tk.StringVar(value='순정 게임 전용 · 순정 상태로 복원')
        self.state=''
        self.busy=False
        self.items:queue.Queue=queue.Queue()
        self.log=[]
        self._make_ui()
        self.game.trace_add("write", self._path_changed)
        self.after(120,self._poll)
        self.protocol('WM_DELETE_WINDOW',self._on_close)
        if self.game.get():self.after(300,lambda:self._start('status'))

    def _make_ui(self):
        self.configure(background='#f3f5f8')
        style=ttk.Style(self)
        if 'clam' in style.theme_names():style.theme_use('clam')
        style.configure('TFrame',background='#f3f5f8')
        style.configure('TLabel',background='#f3f5f8',foreground='#26344a')
        style.configure('TLabelframe',background='#f3f5f8')
        style.configure('TLabelframe.Label',background='#f3f5f8',foreground='#26344a')
        style.configure('Title.TLabel',font=self.heading_font,background='#f3f5f8',foreground='#102038')
        style.configure('Note.TLabel',background='#f3f5f8',foreground='#46556b')
        style.configure('Status.TLabel',font=self.status_font,background='#f3f5f8',foreground='#1e5d82')
        style.configure('StatusDetail.TLabel',background='#f3f5f8',foreground='#35465e')
        style.configure('Primary.TButton',font=self.button_font,padding=(12,9))
        style.configure('Task.TButton',padding=(8,8))
        style.configure('TButton',padding=(7,5))
        outer=ttk.Frame(self,padding=(24,20,24,16))
        outer.pack(fill='both',expand=True)
        ttk.Label(outer,text='크루세이더: 노 리그렛 한국어 패치',style='Title.TLabel').pack(anchor='w')
        ttk.Label(outer,text='R82  ·  한국어 IFF 72개 내장  ·  원본 ZIP 불필요',style='Note.TLabel').pack(anchor='w',pady=(4,19))

        paths=ttk.LabelFrame(outer,text='1  게임 설치 폴더',padding=(12,12))
        paths.pack(fill='x',pady=(0,12))
        ttk.Label(paths,text='게임 설치 폴더').grid(row=0,column=0,sticky='w',pady=5)
        self.entry_game=ttk.Entry(paths,textvariable=self.game)
        self.entry_game.grid(row=0,column=1,sticky='ew',padx=10)
        ttk.Button(paths,text='폴더 선택',command=self._choose_game).grid(row=0,column=2)
        paths.columnconfigure(1,weight=1)
        ttk.Label(paths,text='한국어 자막 IFF 72개가 포함되어 있습니다. 원본 CD 또는 Regret.zip에서 IFF를 추출할 필요가 없습니다.',
                  foreground='#596478',wraplength=735).grid(row=1,column=0,columnspan=3,sticky='w',pady=(8,0))

        self.status_frame=ttk.LabelFrame(outer,text='2  상태 및 작업',padding=12)
        self.status_frame.pack(fill='x',pady=(0,12))
        self.status_label=ttk.Label(self.status_frame,textvariable=self.status_var,style='Status.TLabel')
        self.status_label.pack(anchor='w')
        ttk.Label(self.status_frame,textvariable=self.detail_var,style='StatusDetail.TLabel',wraplength=750).pack(anchor='w',pady=(3,14))
        buttons=ttk.Frame(self.status_frame)
        buttons.pack(fill='x')
        self.btn={}
        for action,label,style_name in (
            ('status','상태 확인','Task.TButton'),
            ('apply','R82 한국어 패치 적용','Primary.TButton'),
            ('verify','설치 검사','Task.TButton'),
            ('restore','순정 복원','Task.TButton'),
        ):
            b=ttk.Button(buttons,text=label,style=style_name,command=lambda a=action:self._start(a))
            b.pack(side='left',padx=(0,7))
            self.btn[action]=b
        self.progress=ttk.Progressbar(self.status_frame,mode='indeterminate')
        self.progress.pack(fill='x',pady=(13,0))
        self.progress.pack_forget()
        self._update_buttons()

        logbox=ttk.LabelFrame(outer,text='3  처리 결과',padding=(12,9))
        logbox.pack(fill='both',expand=True)
        log_row=ttk.Frame(logbox)
        log_row.pack(fill='both',expand=True)
        self.text=tk.Text(log_row,wrap='word',height=8,background='#fff',relief='flat',state='disabled',font=('Consolas',9))
        self.text.pack(side='left',fill='both',expand=True)
        sc=ttk.Scrollbar(log_row,orient='vertical',command=self.text.yview)
        sc.pack(side='right',fill='y');self.text.configure(yscrollcommand=sc.set)
        footer=ttk.Frame(logbox)
        footer.pack(fill='x',pady=(9,0))
        ttk.Button(footer,text='전체 번역 자료',command=self._open_manuscript).pack(side='left')
        ttk.Button(footer,text='진단 보고서 저장',command=self._save_report).pack(side='right')
        ttk.Button(footer,text='기록 지우기',command=self._clear_log).pack(side='right',padx=(0,7))
        ttk.Label(outer,text='주의: R82는 순정 게임 전용 시험판입니다. 실제 DOS 실기 전체 플레이는 여전히 미검증입니다.',
                  style='Note.TLabel',wraplength=785).pack(anchor='w',pady=(14,0))
        self._write_log('R82: 순정 게임 전용, IFF 72개 내장.')

    def _open_manuscript(self):
        try:
            from manuscript import ManuscriptWindow
            ManuscriptWindow(self)
        except Exception as e:
            messagebox.showerror("번역 자료 오류",str(e),parent=self)

    def _path_changed(self, *_):
        if not self.busy:
            self.state=""
            self.status_var.set("게임 경로 변경 — 상태를 다시 확인하세요.")
            self._update_buttons()

    def _choose_game(self):
        if self.busy:return
        chosen=filedialog.askdirectory(title='REGRET.EXE가 있는 게임 설치 폴더를 선택하세요',initialdir=self.game.get() or str(Path.home()))
        if chosen:
            self.game.set(chosen);self.state='';self._update_buttons();self._start('status')

    def _write_log(self, msg):
        from datetime import datetime
        entry=f'[{datetime.now().strftime("%H:%M:%S")}] {msg}'
        self.log.append(entry)
        self.text.configure(state='normal');self.text.insert('end',entry+'\n');self.text.see('end');self.text.configure(state='disabled')

    def _clear_log(self):
        if self.busy:return
        self.log=[];self.text.configure(state='normal');self.text.delete('1.0','end');self.text.configure(state='disabled')

    def _update_buttons(self):
        allowed={'status':bool(self.game.get()),'apply':self.state in api.READY_STATES,
                 'verify':self.state=='APPLIED','restore':self.state in ('APPLIED','RECOVERABLE')}
        for entry in (self.entry_game,):
            entry.configure(state="disabled" if self.busy else "normal")
        for action,b in self.btn.items():
            b.configure(state='normal' if allowed[action] and not self.busy else 'disabled')

    def _start(self,action):
        if self.busy:return
        game=self.game.get().strip().strip('"')
        if not game:
            messagebox.showwarning('게임 폴더 필요','REGRET.EXE가 있는 게임 폴더를 먼저 선택하세요.',parent=self)
            return
        if action=='apply':
            if self.state not in api.READY_STATES:
                messagebox.showwarning('상태 확인 필요','먼저 [상태 확인]을 눌러 설치 가능한 버전인지 검사하세요.',parent=self)
                return
            if not messagebox.askyesno('R82 패치 적용',
                 f'현재 확인된 상태: {self.state}\n\n한국어 IFF 72개를 포함한 패치를 설치합니다. 원본 CD/ZIP은 필요하지 않습니다.\n실제 DOS 출력은 미검증이며 화면 깨짐/멈춤 가능성이 있습니다.\n게임을 종료하고 백업이 있는 복사본에서 시험하십시오.\n순정 파일을 백업합니다.\n기존 안정판이 아닙니다. 오류가 있으면 복원하십시오.\n게임 폴더: {game}\n\n계속하시겠습니까?',
                 icon='warning',parent=self):return
        if action=='restore':
            if self.state not in ('APPLIED','RECOVERABLE'):return
            if not messagebox.askyesno('적용 전 상태로 복원',
                 f'R82를 제거하고 순정 상태로 복원합니다.\n게임 폴더: {game}\n\n계속하시겠습니까?',
                 icon='warning',parent=self):return
        self.busy=True;self._update_buttons()
        self.status_var.set('파일 처리 중…')
        self.detail_var.set('작업이 끝날 때까지 이 창을 닫지 마세요.')
        self.progress.pack(fill='x',pady=(13,0));self.progress.start(13)
        self._write_log({'status':'상태 확인','apply':'R82 패치 적용','verify':'무결성 검사','restore':'정확한 복원'}[action]+' 시작')
        def worker():
            try:
                out=api.run(action,game)
                self.items.put((action,True,out,game))
            except Exception as e:
                self.items.put((action,False,f'{type(e).__name__}: {e}',game))
        threading.Thread(target=worker,daemon=False,name='NoRegret-R82-integrated').start()

    def _poll(self):
        try:
            while True:
                action,success,result,game=self.items.get_nowait()
                if action=='status':
                    self.state=str(result) if success else ''
                elif success:
                    self.state='APPLIED' if action in ('apply','verify') else ''
                else:
                    self.state=''
                self.busy=False;self.progress.stop();self.progress.pack_forget()
                if success:
                    self._write_log(f'{action.upper()} 성공: {result}')
                    if action=='restore':
                        self.status_var.set('복원 완료')
                        self.detail_var.set('순정 상태로 복원했습니다. [상태 확인]으로 다시 검사할 수 있습니다.')
                    elif action=='status':
                        category,label,detail=api.interpret_status(str(result))
                        self.status_var.set(label);self.detail_var.set(detail)
                    else:
                        self.status_var.set('R82 무결성 검증 완료' if action=='verify' else 'R82 설치 완료')
                        self.detail_var.set('75개 파일 SHA 검증 완료. DOS 화면 출력은 미검증입니다.')
                else:
                    self._write_log('실패: '+str(result))
                    self.status_var.set('작업 실패 — 원인을 확인하세요')
                    self.detail_var.set(str(result)[:380])
                    messagebox.showerror('패치 작업 오류',str(result),parent=self)
                self._update_buttons()
        except queue.Empty:
            pass
        self.after(125,self._poll)

    def _save_report(self):
        if self.busy:
            messagebox.showinfo('처리 중','현재 작업이 끝난 다음 보고서를 저장하세요.',parent=self)
            return
        target=filedialog.asksaveasfilename(title='진단 보고서 저장',defaultextension='.txt',
                initialfile='NoRegret_R82_진단보고서.txt',filetypes=[('텍스트 파일','*.txt')],parent=self)
        if not target:return
        try:
            content=api.report(self.game.get(),self.state,self.log)
            Path(target).write_text(content,encoding='utf-8-sig')
            self._write_log('진단 보고서 저장: '+target)
        except OSError as e:
            messagebox.showerror('저장 실패',str(e),parent=self)

    def _on_close(self):
        if self.busy:
            messagebox.showwarning('작업 진행 중','파일 작업이 끝난 뒤 창을 닫아 주세요.',parent=self)
            return
        self.destroy()


if __name__=='__main__':
    PatchWindow().mainloop()
