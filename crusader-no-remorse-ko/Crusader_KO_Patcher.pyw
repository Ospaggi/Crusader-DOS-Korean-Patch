from __future__ import annotations
import queue, threading, traceback
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import patch_core

class App(tk.Tk):
    def __init__(self):
        super().__init__(); self.title(f'Crusader: No Remorse 한국어 패처 v{patch_core.VERSION}'); self.geometry('800x590'); self.minsize(720,520)
        self.q=queue.Queue(); self.path=tk.StringVar()
        frm=ttk.Frame(self,padding=12); frm.pack(fill='both',expand=True)
        ttk.Label(frm,text=f'Crusader: No Remorse 한국어 패처 v{patch_core.VERSION}',font=('',15,'bold')).pack(anchor='w')
        ttk.Label(frm,text='CRUSADER.EXE가 있는 게임 폴더를 선택하세요. DOSBox 파일은 수정하지 않습니다.').pack(anchor='w',pady=(3,10))
        g=ttk.LabelFrame(frm,text='게임 폴더',padding=8); g.pack(fill='x')
        row=ttk.Frame(g); row.pack(fill='x')
        ttk.Entry(row,textvariable=self.path).pack(side='left',fill='x',expand=True)
        ttk.Button(row,text='폴더 선택',command=self.choose_game).pack(side='left',padx=(8,0))
        ttk.Label(frm,text='한국어 자막은 자동 생성됩니다. 원본 FLICS 폴더 또는 CD/ISO 선택은 필요 없습니다.').pack(anchor='w',pady=(8,0))
        btn=ttk.Frame(frm); btn.pack(fill='x',pady=12)
        self.apply_btn=ttk.Button(btn,text='한국어 패치 적용',command=lambda:self.run('apply')); self.apply_btn.pack(side='left')
        self.restore_btn=ttk.Button(btn,text='원본 복원',command=lambda:self.run('restore')); self.restore_btn.pack(side='left',padx=8)
        self.export_btn=ttk.Button(btn,text='패치 파일 배포 ZIP 만들기',command=self.export_distribution); self.export_btn.pack(side='left',padx=(0,8))
        self.audit_btn=ttk.Button(btn,text='자막/컴퓨터 진단',command=lambda:self.run('audit')); self.audit_btn.pack(side='left',padx=(0,8))
        ttk.Button(btn,text='번역 편집기 열기',command=self.open_editor).pack(side='left')
        ttk.Button(btn,text='그래픽 툴 열기',command=self.open_graphics).pack(side='left',padx=(8,0))
        self.pb=ttk.Progressbar(frm,mode='indeterminate'); self.pb.pack(fill='x')
        self.log=tk.Text(frm,height=18,wrap='word',state='disabled'); self.log.pack(fill='both',expand=True,pady=(10,0))
        self.append('지원 기준: CD v1.23 및 검증된 디지털판(NE 145). 파일 해시로 자동 선택\n')
        self.append('v0.10.78: Steam/GOG 계열 첨부 디지털판 대응. 동일 해시 판본만 허용하며 실제 DOS 재생은 미검증입니다.\n')
        self.append('메뉴 PNG는 원본 GUMP별 실제 팔레트에 맞춥니다. 58~72는 MISC.PAL, 그 외 제공 GUMP는 GAMEPAL.PAL을 사용합니다. 퀵로드/퀵세이브·확인창 GAMEPAL 텍스트는 순정 palette-index ramp로 고정해 디더링 색 깨짐을 막고, 그 외 프레임만 팔레트 밖 RGB에 적응형 Floyd-Steinberg를 적용합니다. 기존 gumps_ko.csv/자동 메뉴 글자 렌더링은 사용하지 않습니다.\n')
        self.append('기본 번역에 필요한 모든 글리프는 최종 픽셀 크기의 내장 래스터로 제공됩니다. 번역 품질 때문에 새 글자가 필요하면 동일한 원본 폰트/래스터 방식으로 패치 자산을 확장하며, 사용자 PC에 Galmuri/MonaS 설치는 필요하지 않습니다.\n')
        self.append('적용 완료 전 EXE/USECODE/FONTS/GUMPS/FLICS 구조를 실제 생성 결과에서 다시 검증하고, 검증 실패 시 기존 복원 경로로 중단합니다.\n')
        self.append('FMV 영상은 기존 CD/ISO에서 읽고 자막만 게임 폴더\\FLICS에서 읽습니다. 별도의 순정 FLICS TXT 준비가 필요 없으며 ISO/CD는 수정하지 않습니다.\n')
        self.append('이미 v0.10.x 패치가 적용된 게임이면 검증된 이전/동일 버전 백업을 자동 복구한 뒤 최신 버전을 적용합니다.\n')
        self.after(100,self.poll)
    def choose_game(self):
        p=filedialog.askdirectory(title='CRUSADER.EXE가 있는 게임 폴더 선택')
        if p:self.path.set(p)
    def append(self,s):
        self.log.configure(state='normal'); self.log.insert('end',s); self.log.see('end'); self.log.configure(state='disabled')
    def setbusy(self,b):
        self.apply_btn.configure(state='disabled' if b else 'normal'); self.restore_btn.configure(state='disabled' if b else 'normal'); self.export_btn.configure(state='disabled' if b else 'normal'); self.audit_btn.configure(state='disabled' if b else 'normal')
        if b:self.pb.start(12)
        else:self.pb.stop()
    def run(self,op):
        selected=self.path.get().strip()
        if not selected: messagebox.showerror('오류','게임 폴더를 먼저 선택하세요.'); return
        p=Path(selected)
        if not p.is_dir(): messagebox.showerror('오류','게임 폴더를 먼저 선택하세요.'); return
        self.setbusy(True); self.append(f'\n[{op}] 게임: {p}\n')
        def worker():
            try:
                if op=='apply': patch_core.apply(p,log=lambda x:self.q.put(('log',x+'\n')))
                elif op=='audit':
                    import json
                    self.q.put(('log',json.dumps(patch_core.diagnostic_status(p),ensure_ascii=False,indent=2)+'\n'))
                else: patch_core.restore(p,log=lambda x:self.q.put(('log',x+'\n')))
                self.q.put(('ok',op))
            except Exception as e:self.q.put(('err',f'{e}\n\n{traceback.format_exc()}'))
        threading.Thread(target=worker,daemon=True).start()
    def poll(self):
        try:
            while True:
                typ,val=self.q.get_nowait()
                if typ=='log':self.append(val)
                elif typ=='ok':
                    self.setbusy(False); messagebox.showinfo('완료','패치 적용이 완료되었습니다.' if val=='apply' else ('정적 진단을 마쳤습니다. 로그를 확인하세요. 실기 영상 재생은 별도 확인이 필요합니다.' if val=='audit' else '원본 복원이 완료되었습니다.'))
                elif typ=='export_ok':
                    self.setbusy(False); messagebox.showinfo('완료',f'패치된 파일만 포함한 배포용 ZIP을 만들었습니다.\n\n{val}\n\nCRUSADER.CFG, SAVEGAME, 백업, 원본 게임 파일은 포함하지 않습니다.')
                elif typ=='err':
                    self.setbusy(False); self.append(val+'\n'); messagebox.showerror('오류',val.split('\n')[0])
        except queue.Empty: pass
        self.after(100,self.poll)
    def export_distribution(self):
        selected=self.path.get().strip()
        if not selected: messagebox.showerror('오류','게임 폴더를 먼저 선택하세요.'); return
        p=Path(selected)
        if not p.is_dir():
            messagebox.showerror('오류','게임 폴더를 먼저 선택하세요.'); return
        out=filedialog.asksaveasfilename(title='패치된 파일만 배포용 ZIP으로 저장',
            defaultextension='.zip', filetypes=[('ZIP archive','*.zip')],
            initialfile=patch_core.DISTRIBUTION_DEFAULT_NAME.replace('_PATCHED_FILES', '_'+(patch_core.classify_install_core(p)['profile'] or 'unknown')+'_PATCHED_FILES'))
        if not out:return
        self.setbusy(True); self.append(f'\n[export] 게임: {p}\n배포 ZIP: {out}\n')
        def worker():
            try:
                made=patch_core.export_patched_files(p,Path(out),log=lambda x:self.q.put(('log',x+'\n')))
                self.q.put(('export_ok',str(made)))
            except Exception as e:self.q.put(('err',f'{e}\n\n{traceback.format_exc()}'))
        threading.Thread(target=worker,daemon=True).start()

    def open_editor(self):
        import subprocess,sys
        subprocess.Popen([sys.executable,str(Path(__file__).with_name('Crusader_KO_Translation_Editor.pyw'))])
    def open_graphics(self):
        import subprocess,sys
        subprocess.Popen([sys.executable,str(Path(__file__).with_name('Crusader_Graphics_Tool.pyw'))])
if __name__=='__main__':
    import sys
    if '--self-test' in sys.argv:
        print(f'Crusader KO Patcher startup self-test PASS / core {patch_core.VERSION}')
    else:
        try:
            App().mainloop()
        except Exception:
            err=Path(__file__).with_name('PATCHER_STARTUP_ERROR.log')
            try:
                err.write_text(traceback.format_exc(),encoding='utf-8')
            except Exception:
                pass
            try:
                messagebox.showerror('패처 시작 오류',f'패처를 시작하지 못했습니다.\n\n오류 로그: {err}')
            except Exception:
                pass
            raise
