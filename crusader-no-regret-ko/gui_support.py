"""GUI adapter for the single stock-only installer."""
from pathlib import Path
from patch import installer

READY_STATES={'STOCK_READY'}
ACTIONS=('status','apply','verify','restore')


def find_game_folder():
    for folder in (installer.ROOT,installer.ROOT.parent):
        if (folder/'REGRET.EXE').is_file():return str(folder)
    return ''


def interpret_status(value):
    states={
        'STOCK_READY':('ready','순정 게임 확인','순정 게임에 직접 설치합니다. 원본 CD/ZIP 불필요.'),
        'APPLIED':('installed','한국어 패치 적용 완료','75개 리소스 해시 일치.'),
        'RECOVERABLE':('recoverable','중단된 설치 또는 복원 감지','순정 복원을 실행하십시오.')}
    return states.get(value,('error','확인 필요',value.partition(':')[2].strip() or value))


def run(action,game):
    if action not in ACTIONS:raise ValueError('Unsupported action')
    return getattr(installer,action)(game)


def report(game,state,log):
    lines=['Crusader: No Regret R82 진단 보고서',f'게임: {game}',f'상태: {state}','실제 DOS 출력 미검증','', '파일 검사:']
    try:
        for n,spec in installer.metadata()['target'].items():
            raw=installer.read(Path(game).resolve(),n)
            lines.append(n+' '+('MISSING' if raw is None else installer.sha(raw)))
    except Exception as e:lines.append(str(e))
    return '\n'.join(lines+['','작업 기록:',*log])+'\n'
