# SPDX-License-Identifier: Apache-2.0
"""Windows 시작 시 실행: 현재 사용자의 Run 키에 실행 파일 또는 'pythonw <스크립트>' 를 넣고 뺀다.

설정 앱 '시작 앱' 에서 끄면 Run 값은 남고 StartupApproved 에 첫 바이트가 홀수인 값이 생긴다
(이 PC 실측 2026-10-04: 켬 2 · 끔 3). 체크 표시는 그쪽 스위치도 따른다.

  python startup.py    자체 점검 (시험용 이름으로 실제 레지스트리를 켰다 끄고 지움)
"""
import re
import sys
import winreg
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"


def beside(script, here=None):
    """릴리스 exe 로 돌 때 스크립트 이름을 딴 옆의 exe (hud.py → hud.exe). 드라이브에서 받으면 hud-0.1.2.exe 처럼
    버전이 붙어 있으므로, hud.exe 가 없으면 hud-<버전>.exe 중 버전이 가장 높은 것."""
    here = Path(here or Path(sys.executable).parent)
    stem = Path(script).stem
    exact = here / f"{stem}.exe"
    if exact.exists():
        return exact

    def version(p):
        try:
            return tuple(int(x) for x in p.stem[len(stem) + 1:].split("."))
        except ValueError:
            return None
    found = [(v, p) for p in here.glob(f"{stem}-*.exe") if (v := version(p))]
    return max(found)[1] if found else exact


def release_exe(path, script):
    """path 가 이 도구의 릴리스 exe 이름인지 — hud.exe · hud-0.1.2.exe · 두 번 받아 붙은 'hud-0.1.2 (1).exe'.
    pythonw.exe 나 남의 exe 는 아님."""
    stem = re.escape(Path(script).stem)
    return bool(re.fullmatch(stem + r"(-[0-9.]+)?( \(\d+\))?\.exe", Path(path).name, re.IGNORECASE))


def follow(name, script):
    """릴리스 exe 가 뜰 때 부름. 시작 시 실행이 같은 도구의 다른 exe(옛 버전)를 가리키면 지금 것으로 고쳐 씀 —
    안 고치면 다음 로그인에 옛 버전이 뜨고, 옛 파일을 지우면 아무것도 안 뜸. 등록이 없거나 소스(pythonw)를
    가리키면 그대로 두고, 설정 앱에서 꺼 둔 표식(StartupApproved)도 안 건드림."""
    if not getattr(sys, "frozen", False):
        return
    new = command(script)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as k:
            old = winreg.QueryValueEx(k, name)[0].strip()
            path = old[1:-1] if len(old) > 2 and old[0] == old[-1] == '"' and old.count('"') == 2 else ""
            if old != new and release_exe(path, script) and Path(new.strip('"')).exists():
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, new)
    except OSError:
        pass  # 등록 없음 · 못 씀: 시작 시 실행이 옛것을 가리키는 채로 남을 뿐


def command(script, *, sibling=False):
    """시작할 때 부를 명령. 콘솔 창이 안 뜨게 pythonw, 나머지는 각자 저장된 설정을 따름.
    릴리스 exe 로 돌면 현재 실행 파일 그대로 — 다운로드 이름이나 복사본 이름이 바뀌어도 맞음.
    다른 도구를 설정하는 런처만 sibling=True 로 옆의 도구 exe(beside)를 찾음."""
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        return '"%s"' % (beside(script) if sibling else exe)
    w = exe.with_name("pythonw.exe")
    return '"%s" "%s"' % (w if w.exists() else exe, Path(script).resolve())


def is_on(name, script, *, sibling=False):
    """Run 값이 지금 이 스크립트를 가리키고, 설정 앱에서 꺼 두지도 않았으면 True.
    저장소 폴더를 옮겨 경로가 달라졌으면 False — 다시 켜면 새 경로로 고쳐 씀."""
    hkcu = winreg.HKEY_CURRENT_USER
    wanted = command(script, sibling=sibling)
    if getattr(sys, "frozen", False) and not Path(wanted[1:-1]).is_file():
        return False
    try:
        with winreg.OpenKey(hkcu, RUN_KEY) as k:
            if winreg.QueryValueEx(k, name)[0] != wanted:
                return False
    except OSError:
        return False
    try:
        with winreg.OpenKey(hkcu, APPROVED_KEY) as k:
            data = winreg.QueryValueEx(k, name)[0]
    except OSError:
        return True  # 설정 앱에서 손댄 적 없음
    return not (data and data[0] & 1)


def set(name, script, on, *, sibling=False):
    wanted = command(script, sibling=sibling)
    if on and getattr(sys, "frozen", False) and not Path(wanted[1:-1]).is_file():
        raise FileNotFoundError(wanted[1:-1])
    hkcu = winreg.HKEY_CURRENT_USER
    with winreg.CreateKey(hkcu, RUN_KEY) as k:
        if on:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, wanted)
        else:
            try:
                winreg.DeleteValue(k, name)
            except FileNotFoundError:
                pass
    # 설정 앱에서 꺼 둔 표식이 남아 있으면 켜도 안 뜨므로 같이 지운다. 끌 때도 지워 흔적을 안 남김
    try:
        with winreg.OpenKey(hkcu, APPROVED_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
    except OSError:
        pass


def toggle(name, script, *, sibling=False):
    """트레이 메뉴용. 레지스트리를 못 쓰면 체크가 그대로 남아 실패가 보이므로 삼킴."""
    try:
        set(name, script, not is_on(name, script, sibling=sibling), sibling=sibling)
    except OSError:
        pass


def check(script=None):
    """실제 Windows 레지스트리의 시험 전용 임시 키에서 검수; 실제 시작 앱은 전혀 건드리지 않음."""
    import tempfile
    import uuid

    global RUN_KEY, APPROVED_KEY
    name, me = "W", script or __file__
    hkcu = winreg.HKEY_CURRENT_USER
    original = RUN_KEY, APPROVED_KEY, sys.executable, getattr(sys, "frozen", None)
    base = r"Software\PlayroomStartupSelfCheck-" + uuid.uuid4().hex
    RUN_KEY, APPROVED_KEY = base + r"\Run", base + r"\Approved"

    def read():
        with winreg.OpenKey(hkcu, RUN_KEY) as k:
            return winreg.QueryValueEx(k, name)[0]

    def write(value):
        with winreg.CreateKey(hkcu, RUN_KEY) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)

    def disabled():
        with winreg.CreateKey(hkcu, APPROVED_KEY) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_BINARY, bytes([3]) + bytes(11))

    def verify():
        expected = command(me)
        if getattr(sys, "frozen", False):
            assert expected == f'"{sys.executable}"', "현재 실행 파일을 그대로 등록"
        else:
            exe = Path(sys.executable)
            w = exe.with_name("pythonw.exe")
            assert expected == f'"{w if w.exists() else exe}" "{Path(me).resolve()}"'
        set(name, me, False)
        assert not is_on(name, me)
        follow(name, me)
        assert not is_on(name, me), "처음 실행만으로 등록하지 않음"
        try:
            read()
            raise AssertionError("처음 실행만으로 Run 값을 추가하지 않음")
        except FileNotFoundError:
            pass
        toggle(name, me)
        assert read() == expected and is_on(name, me)
        disabled()
        follow(name, me)
        assert not is_on(name, me), "설정 앱의 끔 표식 유지"
        toggle(name, me)
        assert read() == expected and is_on(name, me), "직접 켜면 끔 표식을 지움"
        old = f'"{Path(sys.executable).with_name("moved.exe")}"'
        write(old)
        assert not is_on(name, me), "다른 경로는 꺼짐"
        follow(name, me)
        assert read() == old, "남의 exe 자동 등록 금지"
        toggle(name, me)
        assert read() == expected and is_on(name, me), "직접 켜면 새 경로"
        toggle(name, me)
        assert not is_on(name, me), "끔"

    try:
        # 실제 Python 혹은 현재 빌드된 EXE의 원래 경로로 검증.
        verify()
        if original[3]:
            print(f"Frozen startup target verified: {sys.executable}")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            nested = folder / "Downloads with spaces"
            nested.mkdir()
            me = folder / "weather.py"
            me.touch()
            sys.frozen = True
            for filename in ("weather-startup-preview.exe", "weather.exe", "weather-1.2.3.exe",
                             "weather-1.2.3 (1).exe", "my renamed copy (1).exe"):
                current = nested / filename
                current.touch()
                sys.executable = str(current)
                verify()
                # Explicit toggle must still use current executable with old sibling present.
                canonical = nested / "weather.exe"
                canonical.touch()
                verify()
                # Untouched source/foreign startup entries on mere launch.
                for old in (r'"C:\Python\pythonw.exe" "C:\src\weather.py"', r'"C:\Apps\chrome.exe"'):
                    write(old)
                    follow(name, me)
                    assert read() == old
                # Recognised old release migrates without clearing a disabled startup.
                write(f'"{folder / "Old" / "weather-1.0.0.exe"}"')
                disabled()
                follow(name, me)
                assert read() == command(me) and not is_on(name, me)
                toggle(name, me)
                assert is_on(name, me)
                set(name, me, False)
                if canonical != current:
                    canonical.unlink()
                current.unlink()

            # Launcher explicitly selects sibling, never its own renamed executable.
            launcher = nested / "renamed launcher.exe"
            launcher.touch()
            sys.executable = str(launcher)
            for filename in ("weather-1.2.9.exe", "weather-1.2.10.exe", "weather-unrecognized.exe"):
                (nested / filename).touch()
            assert command(me, sibling=True) == f'"{nested / "weather-1.2.10.exe"}"'
            set(name, me, True, sibling=True)
            assert is_on(name, me, sibling=True) and read() != command(me)
            canonical = nested / "weather.exe"
            canonical.touch()
            set(name, me, True, sibling=True)
            assert read() == f'"{canonical}"' and is_on(name, me, sibling=True)
            for exe in nested.glob("weather*.exe"):
                exe.unlink()
            assert not is_on(name, me, sibling=True), "없는 파일은 켜짐으로 착각하지 않음"
            try:
                set(name, me, True, sibling=True)
                raise AssertionError("없는 파일 등록 금지")
            except FileNotFoundError:
                pass
    finally:
        for key in (APPROVED_KEY, RUN_KEY, base):
            try:
                winreg.DeleteKey(hkcu, key)
            except FileNotFoundError:
                pass
        RUN_KEY, APPROVED_KEY, sys.executable = original[:3]
        if original[3] is None:
            if hasattr(sys, "frozen"):
                del sys.frozen
        else:
            sys.frozen = original[3]
    print("Startup self-check passed")


if __name__ == "__main__":
    check()
