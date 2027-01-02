# sysmon

**English** · [한국어](#korean)

CPU and memory in the Windows taskbar or macOS menu bar. Six themes, Python standard library only. One warning mark above 70%, two above 90%. Windows can also show disk and network activity.

## Use

Double-click [sysmon.bat](sysmon.bat) to start or stop it. If its files changed since it started (after a `git pull`, say), the `.bat` swaps in the new code instead of stopping it. Hovering the mouse over it fades it so the taskbar buttons underneath show through. A small bar-chart icon sits in the notification area; hover it for memory in GB. Its menu picks how memory is shown — percent (`MEM 22%`), amount (`MEM 14.2/63.9G`) or both (`MEM 14.2/63.9G 22%`) — and the **theme**, both kept in `%LOCALAPPDATA%\playroom\sysmon.json`. **Show disk and network** (off by default) adds a second column to the left: `DSK 34%`, the busiest disk's active time, coloured like CPU, and `↓1.2M ↑85K`, bytes per second received and sent by the busiest network adapter. It also starts it with Windows (same as [usage-hud](../usage-hud/#hud)) and exits.

- **Slate** (default) shows horizontal meters and a short CPU history in the combined view. **Folio** emphasizes large digits. **Orbit** uses rings.
- **Trace** plots recent CPU and memory samples. **Index** splits the panel into two colored areas. **Relay** uses segmented meters and fixed-width digits. Old theme keys fall back to Slate. Existing memory and I/O choices are retained. New settings show both percentage and capacity.

`python sysmon.py --stop` closes it, `python sysmon.py --check` runs the self-check.

## macOS

Python 3.9 or later, no additional packages. Each theme has a compact single-row menu bar layout. Click the item to choose a theme, memory format or Start at login. Settings live in `~/Library/Application Support/playroom/sysmon.json`. Login uses a LaunchAgent in `~/Library/LaunchAgents`.

Double-click [sysmon.command](sysmon.command) in Finder to start or stop it; the Terminal window it opens closes itself. From a terminal:

```bash
python3 sysmon.py --toggle
```

`--toggle` detaches it from the terminal. It keeps updating while its menu is open.

- CPU is the share of non-idle ticks from `host_statistics` (`HOST_CPU_LOAD_INFO`) a second apart
- Memory is Activity Monitor's *Memory Used*: app memory (anonymous pages minus purgeable) + wired + compressed, out of `hw.memsize`. File cache is left out, otherwise a Mac always looks nearly full. The self-check compares it with `vm_stat`
- The width is reserved using the total memory capacity, so changing readings do not move the item.
- If the notch hides the item, choose percentage only or free up menu bar space.

## Cost

It wakes ten times a second to handle messages and measures once a second.

## How it works

- CPU is the share of non-idle time between two `GetSystemTimes` calls a second apart; memory is `dwMemoryLoad` from `GlobalMemoryStatusEx`. Both matched the performance counters and WMI when checked
- Disk and network come from the performance counters through `pdh.dll`, added by their English names so they work on any Windows language. Disk is 100 − `\PhysicalDisk(*)\% Idle Time` for the busiest disk (Task Manager's *Active time*). Network is `\Network Interface(*)\Bytes Received/sec` and `Bytes Sent/sec` of the one busiest adapter, not the sum: with a Hyper-V virtual switch the same traffic also shows up on `vEthernet`. Speeds are in 1024-byte units, at most four characters (`8.5K`, `512K`, `1.2M`). The counters are opened only while the column is on. Not on macOS
- A click-through [surface](../shared/surface.py) displays a BGRA buffer with GDI text. Only the painted rectangle is visible.
- Every second it re-reads where the notification area (`TrayNotifyWnd`) starts, so it follows when tray icons come and go, and re-asserts topmost because clicking the taskbar brings it to the front — unless [layers](../layers/) is running, which then keeps the order
- When a full-screen app is running (`SHQueryUserNotificationState`: busy, Direct3D full screen or presentation mode) it hides, since the taskbar is gone too
- [sysmon_themes.py](sysmon_themes.py) draws all six themes. At a 48 px taskbar height the widget is 220 × 37 px, plus 112 px on the left when I/O is enabled.
- Not handled: an auto-hiding taskbar, a taskbar on the side or top, and monitors other than the primary one

---

## Korean

[English](#sysmon) · **한국어**

작업 표시줄 알림 아이콘 왼쪽에 CPU와 메모리 사용량을 표시한다. 70% 초과 시 경고 표시 한 개, 90% 초과 시 두 개가 나타난다. Windows와 macOS 모두 파이썬 표준 라이브러리만 사용한다.

### 쓰는 법

[sysmon.bat](sysmon.bat) 을 더블클릭하면 켜지고, 다시 누르면 꺼짐. 켠 뒤로 파일이 바뀌었으면(`git pull` 등) 끄는 대신 새 코드로 갈아 끼움. 마우스를 올리면 흐려져 밑의 작업 표시줄 단추가 비쳐 보임. 알림 영역에 작은 막대그래프 아이콘이 뜸. 마우스를 올리면 메모리를 GB 로 보여 줌. 메뉴에서 메모리를 퍼센트(`MEM 22%`)·용량(`MEM 14.2/63.9G`)·둘 다(`MEM 14.2/63.9G 22%`) 중 어떻게 보일지와 **테마** 를 고르고(둘 다 `%LOCALAPPDATA%\playroom\sysmon.json` 에 남음), 윈도우 시작 시 실행([usage-hud](../usage-hud/#hud-1) 와 같음)을 켜고 끝냄. **디스크·네트워크 보기**(기본은 꺼짐)를 켜면 왼쪽에 칸이 하나 더 섬: `DSK 34%` 는 가장 바쁜 디스크의 활성 시간이고 CPU 와 같은 색 문턱을 씀. `↓1.2M ↑85K` 는 가장 바쁜 네트워크 어댑터가 1초에 받고 보내는 바이트임.

- **Slate**(기본)는 수평 막대와 CPU 기록을 함께 표시한다. CPU 기록은 메모리 ‘둘 다’ 모드에서 보인다. **Folio**는 큰 숫자, **Orbit**은 원형 게이지를 쓴다.
- **Trace**는 최근 CPU·메모리 추이를, **Index**는 색으로 구분한 영역을, **Relay**는 분절 막대와 고정폭 숫자를 쓴다. 이전 테마는 Slate로 열리며 기존 메모리·디스크·네트워크 선택은 유지한다. 새 설정은 퍼센트와 용량을 함께 표시한다.

`python sysmon.py --stop` 으로 끄고, `python sysmon.py --check` 로 자체 점검을 돌림.

### 맥

파이썬 3.9 이상에서 실행한다. 메뉴 막대에 여섯 테마의 한 줄 축약형을 표시한다. 클릭하면 테마와 메모리 표시 방식을 고를 수 있다. 설정은 `~/Library/Application Support/playroom/sysmon.json`에 저장하고, 로그인 시 실행은 `~/Library/LaunchAgents`를 사용한다.

Finder 에서 [sysmon.command](sysmon.command) 를 더블클릭하면 켜지고 다시 누르면 꺼짐. 그때 열리는 터미널 창은 저절로 닫힘. 터미널에서는 이렇게 함.

```bash
python3 sysmon.py --toggle
```

`--toggle` 은 터미널과 떼어 띄움. 메뉴를 연 동안에도 숫자가 바뀜.

- CPU 는 1초 간격으로 읽은 `host_statistics`(`HOST_CPU_LOAD_INFO`) 틱에서 쉬지 않은 틱의 비율임
- 메모리는 활동 모니터의 *사용한 메모리* 와 같은 셈임. 앱 메모리(익명 쪽 − 지울 수 있는 쪽) + 와이어드 + 압축을 `hw.memsize` 로 나눔. 파일 캐시는 뺌 — 넣으면 맥은 늘 거의 꽉 차 보임. 자체 점검이 `vm_stat` 과 견줌
- 전체 메모리 용량을 기준으로 공간을 확보해 수치가 변해도 폭을 유지한다.
- 노치 옆 공간이 부족하면 다른 메뉴 항목을 줄이거나 퍼센트만 표시한다.

### 비용

메시지를 처리하려고 1초에 열 번 깨고, 재는 것은 1초에 한 번임.

### 어떻게 도는지

- CPU 는 1초 간격으로 부른 `GetSystemTimes` 두 번 사이에서 쉬지 않은 시간의 비율이고, 메모리는 `GlobalMemoryStatusEx` 의 `dwMemoryLoad` 임. 성능 카운터·WMI 값과 맞는 것을 봤음
- 디스크·네트워크는 `pdh.dll` 로 성능 카운터를 읽음. 영어 이름으로 더해서 윈도우 언어와 상관없이 됨. 디스크는 가장 바쁜 디스크의 100 − `\PhysicalDisk(*)\% Idle Time`(작업 관리자의 *활성 시간*)임. 네트워크는 `\Network Interface(*)\Bytes Received/sec`·`Bytes Sent/sec` 중 가장 바쁜 어댑터 하나의 값이고 다 더하지 않음 — Hyper-V 가상 스위치가 있으면 같은 트래픽이 `vEthernet` 에도 한 번 더 잡힘. 속도는 1024 단위로 네 글자 안(`8.5K`·`512K`·`1.2M`). 카운터는 칸을 켠 동안만 엶. 맥에는 없음
- 클릭이 통과되는 [창](../shared/surface.py)에 BGRA 버퍼와 GDI 글자를 합성하고 그린 범위만 표시한다.
- 1초마다 알림 영역(`TrayNotifyWnd`)이 어디서 시작하는지 다시 읽어 트레이 아이콘이 늘거나 줄면 따라감. 작업 표시줄을 누르면 그쪽이 앞으로 오므로 맨 위도 1초마다 다시 잡음. [layers](../layers/) 가 떠 있으면 순서는 그쪽에 맡김
- 전체 화면 앱이 돌면(`SHQueryUserNotificationState` 가 바쁨·Direct3D 전체 화면·발표 모드) 작업 표시줄도 사라지므로 같이 숨음
- [sysmon_themes.py](sysmon_themes.py)가 여섯 테마를 그린다. 48px 작업 표시줄 기준 220×37px이며 디스크·네트워크를 켜면 왼쪽에 112px를 추가한다.
- 안 따지는 것: 자동 숨기기 작업 표시줄, 옆이나 위에 둔 작업 표시줄, 주 모니터가 아닌 모니터

### 동작 확인 방법

- `sysmon` 폴더에서 `python sysmon.py --check` (맥은 `python3 sysmon.py --check`) 실행 후 `자체 점검 통과` 확인. Windows에서는 성능 카운터를 읽을 수 있어야 한다.
- `sysmon.bat` 또는 `sysmon.command` 실행 후 테마 메뉴에 6종만 있는지, 메모리 표시 방식 전환과 1초 갱신이 되는지 확인한다. Windows에서는 IO를 켜도 CPU 영역의 오른쪽 경계가 유지되어야 한다.
