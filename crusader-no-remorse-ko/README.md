# Crusader: No Remorse 한국어 패치

Crusader: No Remorse의 비공식 한국어 패치입니다.

## 지원 판본

- CD판 v1.23
- Steam/GOG 계열 디지털판: 제공된 NE 145세그먼트 설치본과 핵심 파일 SHA-256이 일치하는 판본

판본은 자동 판별합니다. 다른 해시나 혼합 판본은 거부합니다. 디지털판은 정적 설치 검증을 통과했으며 실제 DOSBox 재생은 미검증입니다.

## 설치

1. Python 3.10 이상(Tkinter 포함)을 설치합니다.
2. 저장소를 다운로드하고 `run_patcher.bat`를 실행합니다.
3. `CRUSADER.EXE`, `STATIC`, `USECODE`가 있는 게임 폴더를 선택하고 적용합니다.
4. 기존 CD/DOSBox/Steam/GOG 실행 방법으로 게임을 시작합니다.

Steam에서는 라이브러리의 설치 파일 찾아보기로 게임 폴더를 찾을 수 있습니다.
GOG도 게임이 실제로 설치된 폴더를 선택합니다. 원본 FLICS TXT는 필요하지 않습니다.
원본 CD/ISO 또는 `GAME.BIN`, DOSBox 설정 및 저장 파일은 그대로 유지합니다.

## 기능

- FMV 자막, Computer/DataLink, 임무, 아이템 및 메뉴 한국어화
- GUI 패처, 번역 편집기, GUMP 그래픽 도구
- 원본 백업/복원 및 판본별 검증·배포 ZIP 생성

```sh
python patch_cli.py status "게임폴더"
python patch_cli.py apply "게임폴더"
python patch_cli.py verify "게임폴더"
python patch_cli.py restore "게임폴더"
```

## 개발

```sh
python -m unittest discover -s tests -v
python Crusader_KO_Patcher.pyw --self-test
```

실기 FMV 정지/끊김은 아직 미해결입니다. No Regret는 지원하지 않습니다.
자세한 판본 해시와 테스트는 [QA](docs/QA.txt)를 참고하세요.

## 라이선스

자체 코드: [MIT](LICENSE). 글꼴 및 원작 기반 자산은
[별도 권리 고지](THIRD_PARTY_NOTICES.md)를 따릅니다. 원본 게임은 포함하지 않습니다.
